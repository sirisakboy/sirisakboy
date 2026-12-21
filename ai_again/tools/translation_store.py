# -*- coding: utf-8 -*-
"""Indexed, local JSONL store for Thai/English translation pairs.

``index.json`` maps exact Thai source text to one JSONL path relative to
``data/translation``. Thai lookups open the indexed file; reverse English
lookups scan only the unique files referenced by the index. Generic records use
alphabetic ``th_a``, ``th_b`` ... shards, while routed records use named topic
files; all shards are capped at 1,000 rows. Raw translation attempts are
appended to one dated JSONL file per day, with full files rolling forward.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import stat
import tempfile
from pathlib import Path
from typing import Any, Iterator, Mapping

from tools import time_utils
from tools.translation_context import (
    TranslationContextError,
    normalize_dir as _normalize_dir,
    normalize_topic as _normalize_topic,
)
from tools.translation_filter import PASS_SCORE, filter_english_to_th, filter_translation

_DEFAULT_DATA_DIR = Path(__file__).resolve().parents[1] / "data" / "translation"
DATA_DIR = _DEFAULT_DATA_DIR
INDEX_PATH = DATA_DIR / "index.json"
LOG_DIR = DATA_DIR / "logs"
MAX_LINES_PER_FILE = 1000
MAX_DAILY_LOG_LINES = 1000
CATEGORIES = frozenset({"th", "en", "tech", "general", "slang"})
_TOPIC_BASE_FILES = {
    "tech_pcx160": "tech/tech_pcx160.jsonl",
    "tech_honda": "tech/tech_honda.jsonl",
    "slang_thai": "slang/slang_thai.jsonl",
}


class TranslationStoreError(RuntimeError):
    """Safe storage error with no user text or file contents in its message."""


def _log_directory() -> Path:
    """Honor a patched data directory unless LOG_DIR was explicitly overridden."""
    configured = Path(LOG_DIR)
    if configured == _DEFAULT_DATA_DIR / "logs" and Path(DATA_DIR) != _DEFAULT_DATA_DIR:
        return Path(DATA_DIR) / "logs"
    return configured


def _atomic_write(path: Path, text: str) -> None:
    """Replace a text file atomically and clean up a temporary file on failure."""
    temporary_path: Path | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            prefix=f".{path.name}.",
            suffix=".tmp",
            dir=path.parent,
            delete=False,
        ) as stream:
            temporary_path = Path(stream.name)
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_path, path)
        temporary_path = None
    except OSError:
        raise TranslationStoreError("store_unavailable") from None
    finally:
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass


def _valid_relative_path(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    candidate = Path(value)
    if (
        candidate.is_absolute()
        or ".." in candidate.parts
        or len(candidate.parts) != 2
        or candidate.parts[0] not in CATEGORIES
        or candidate.suffix.casefold() != ".jsonl"
    ):
        return None
    return candidate.as_posix()


def _record_path(relative_path: str) -> Path:
    normalized = _valid_relative_path(relative_path)
    if normalized is None:
        raise TranslationStoreError("invalid_index_path")
    path = DATA_DIR / normalized
    try:
        if path.is_symlink():
            raise TranslationStoreError("record_path_rejected")
        path.resolve(strict=False).relative_to(DATA_DIR.resolve())
    except TranslationStoreError:
        raise
    except (OSError, ValueError):
        raise TranslationStoreError("record_path_rejected") from None
    return path


def normalize_topic(topic: str) -> str:
    """Return one canonical topic token (including ``tech`` → ``tech_pcx160``)."""
    try:
        return _normalize_topic(topic)
    except TranslationContextError:
        raise TranslationStoreError("invalid_topic") from None


def normalize_dir(direction: str = "th2en") -> str:
    """Return a canonical translation direction token."""
    try:
        return _normalize_dir(direction)
    except TranslationContextError:
        raise TranslationStoreError("invalid_direction") from None


def _topic_from_path(relative_path: str) -> str:
    """Infer a legacy topic from its category and named shard filename."""
    parts = Path(relative_path).parts
    if len(parts) != 2:
        return "general"
    category, filename = parts
    stem = Path(filename).stem.casefold()
    if category == "tech":
        if stem.startswith("tech_honda"):
            return "tech_honda"
        # The generic legacy ``tech`` topic is canonicalized to PCX160.
        return "tech_pcx160"
    if category == "slang":
        return "slang_thai"
    if category in {"general", "th", "en"}:
        return "general"
    return category


def _row_topic(row: Mapping[str, Any], relative_path: str) -> str:
    value = row.get("topic")
    try:
        if isinstance(value, str) and value.strip():
            return normalize_topic(value)
    except TranslationStoreError:
        pass

    # The legacy PCX shard contains a few meanings whose topic differs from
    # the filename. Keep those meanings distinct when assigning a topic to old
    # rows instead of letting the shard path silently change their meaning.
    thai = row.get("th")
    english = row.get("en")
    if isinstance(thai, str) and isinstance(english, str) and Path(relative_path).parts[0] == "tech":
        normalized_english = _normalized_legacy_english(english)
        thai_text = thai.strip()
        if thai_text == "กล่อง" and normalized_english == "box":
            return "general"
        if thai_text == "ตัดรอบ" and normalized_english == "cut round":
            return "general"
        if "ตัดรอบ" in thai_text and normalized_english.startswith("rev limiter"):
            return "tech_pcx160"
    return normalize_topic(_topic_from_path(relative_path))


def _row_dir(row: Mapping[str, Any]) -> str:
    """Read a row's direction, treating pre-direction-schema rows as Thai→English."""
    value = row.get("dir", row.get("direction", "th2en"))
    try:
        return normalize_dir(value)
    except TranslationStoreError:
        return "th2en"


def _normalized_legacy_english(text: str) -> str:
    return " ".join(text.strip().casefold().split())


def _is_approved(row: Mapping[str, Any]) -> bool:
    """Read the approval flag independently from the numeric ``ok`` counter."""
    if "approved" in row:
        return row.get("approved") in (1, True)
    return row.get("ok") == 1


def _clamped_score(value: Any, default: int = 0) -> int:
    try:
        return max(0, min(100, int(value)))
    except (TypeError, ValueError):
        return default


def _nonnegative_int(value: Any, default: int = 0) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


def _score_counts(score: int) -> tuple[int, int, int]:
    """Seed the smallest integer ok/use ratio that represents a legacy score."""
    score = max(0, min(100, int(score)))
    if score == 0:
        return 1, 0, 1
    for use_count in range(1, 101):
        ok_count = round(score * use_count / 100)
        if ok_count > 0 and round(ok_count * 100 / use_count) == score:
            return use_count, ok_count, use_count - ok_count
    return 100, score, 100 - score


def _row_metrics(row: Mapping[str, Any]) -> dict[str, int | bool]:
    """Return canonical counters and calculate score strictly as ``ok / use``.

    Historical JSONL used ``ok`` as a binary approval flag and stored ``score``
    separately. New rows keep approval in ``approved`` and use ``ok``/``fail``
    as outcome counters. The conversion below preserves legacy scores while
    making every migrated row conform to the same ratio.
    """
    approved = _is_approved(row)
    if "approved" in row or "fail" in row:
        use_count = _nonnegative_int(row.get("use", 0))
        ok_count = _nonnegative_int(row.get("ok", 0))
        fail_count = _nonnegative_int(row.get("fail", 0))
        use_count = max(use_count, ok_count + fail_count)
        if use_count == 0:
            use_count, ok_count, fail_count = (1, 1, 0) if approved else (1, 0, 1)
    else:
        legacy_score = _clamped_score(row.get("score", 100 if approved else 0), 100 if approved else 0)
        legacy_use = _nonnegative_int(row.get("use", 0))
        if approved:
            seeded_use, _seeded_ok, _seeded_fail = _score_counts(legacy_score)
            use_count = max(legacy_use, seeded_use)
            ok_count = round(legacy_score * use_count / 100)
            fail_count = use_count - ok_count
        else:
            use_count = max(1, legacy_use)
            ok_count = 0
            fail_count = use_count
    score = round(ok_count * 100 / use_count) if use_count else 0
    return {
        "use": use_count,
        "ok": ok_count,
        "fail": fail_count,
        "approved": approved,
        "score": max(0, min(100, score)),
    }


def _record_with_metrics(row: Mapping[str, Any], relative_path: str) -> dict[str, Any]:
    """Return a non-mutating canonical record view for reads and topic listings."""
    output = dict(row)
    output["topic"] = _row_topic(row, relative_path)
    output["dir"] = _row_dir(row)
    output.update(_row_metrics(row))
    return output


_REVERSE_INDEX_PREFIX = "en2th::"


def _index_key(topic: str, direction: str = "th2en") -> str:
    topic_key = normalize_topic(topic)
    direction_key = normalize_dir(direction)
    return topic_key if direction_key == "th2en" else f"{_REVERSE_INDEX_PREFIX}{topic_key}"


def _split_index_key(value: object) -> tuple[str, str]:
    """Read a legacy topic key or the reserved English→Thai composite key."""
    if not isinstance(value, str):
        raise TranslationStoreError("invalid_index")
    if value.startswith(_REVERSE_INDEX_PREFIX):
        return normalize_topic(value[len(_REVERSE_INDEX_PREFIX):]), "en2th"
    return normalize_topic(value), "th2en"


def _iter_index_pairs(
    index: Mapping[str, Mapping[str, str]],
) -> Iterator[tuple[str, str, str, str]]:
    for thai, topics in index.items():
        for index_topic, relative_path in topics.items():
            try:
                topic, direction = _split_index_key(index_topic)
            except TranslationStoreError:
                continue
            yield thai, topic, direction, relative_path


def load_index() -> dict[str, dict[str, str]]:
    """Load the ``Thai text -> topic -> JSONL path`` pair index.

    A legacy ``Thai text -> path`` index is accepted during migration; its topic
    is inferred from the matching row and its path so lookups remain available
    before startup finishes adding explicit topic fields to the records.
    """
    try:
        if INDEX_PATH.is_symlink() or not INDEX_PATH.is_file():
            return {}
        payload = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}
    if not isinstance(payload, dict):
        return {}

    index: dict[str, dict[str, str]] = {}
    legacy_rows_by_path: dict[str, list[dict[str, Any]]] = {}
    for thai, value in payload.items():
        if not isinstance(thai, str) or not thai:
            continue
        pairs: dict[str, str] = {}
        if isinstance(value, str):
            relative_path = _valid_relative_path(value)
            if relative_path is not None:
                if relative_path not in legacy_rows_by_path:
                    try:
                        legacy_rows_by_path[relative_path] = _read_rows(_record_path(relative_path))
                    except TranslationStoreError:
                        legacy_rows_by_path[relative_path] = []
                row_topics = {
                    (_row_topic(row, relative_path), _row_dir(row))
                    for row in legacy_rows_by_path[relative_path]
                    if row.get("th") == thai and _is_approved(row)
                }
                if not row_topics:
                    row_topics.add((_topic_from_path(relative_path), "th2en"))
                for topic, direction in row_topics:
                    pairs[_index_key(topic, direction)] = relative_path
        elif isinstance(value, dict):
            for raw_topic, raw_path in value.items():
                try:
                    topic, direction = _split_index_key(raw_topic)
                except TranslationStoreError:
                    continue
                relative_path = _valid_relative_path(raw_path)
                if relative_path is not None:
                    pairs[_index_key(topic, direction)] = relative_path
        if pairs:
            index[thai] = pairs
    return index


def save_index(index: Mapping[str, Any] | None = None) -> None:
    """Persist the pair index; legacy flat maps are accepted and upgraded."""
    data = load_index() if index is None else dict(index)
    safe_index: dict[str, dict[str, str]] = {}
    for thai, raw_topics in data.items():
        if not isinstance(thai, str) or not thai:
            raise TranslationStoreError("invalid_index")
        if isinstance(raw_topics, str):
            normalized_path = _valid_relative_path(raw_topics)
            if normalized_path is None:
                raise TranslationStoreError("invalid_index")
            topics: Mapping[str, Any] = {
                _index_key(_topic_from_path(normalized_path), "th2en"): normalized_path
            }
        elif isinstance(raw_topics, Mapping):
            topics = raw_topics
        else:
            raise TranslationStoreError("invalid_index")

        safe_topics: dict[str, str] = {}
        for raw_topic, raw_path in topics.items():
            try:
                topic, direction = _split_index_key(raw_topic)
                index_topic = _index_key(topic, direction)
            except TranslationStoreError:
                raise TranslationStoreError("invalid_index") from None
            normalized_path = _valid_relative_path(raw_path)
            if normalized_path is None:
                raise TranslationStoreError("invalid_index")
            safe_topics[index_topic] = normalized_path
        if safe_topics:
            safe_index[thai] = dict(sorted(safe_topics.items()))

    safe_index = dict(sorted(safe_index.items()))
    try:
        if INDEX_PATH.is_symlink():
            raise TranslationStoreError("index_path_rejected")
        serialized = json.dumps(safe_index, ensure_ascii=False, indent=2) + "\n"
        _atomic_write(INDEX_PATH, serialized)
    except TranslationStoreError:
        raise
    except (OSError, TypeError, ValueError):
        raise TranslationStoreError("store_unavailable") from None


def _index_set(
    index: dict[str, dict[str, str]],
    thai: str,
    topic: str,
    path: str,
    direction: str = "th2en",
) -> None:
    index.setdefault(thai, {})[_index_key(topic, direction)] = path


def _index_remove(
    index: dict[str, dict[str, str]],
    thai: str,
    topic: str,
    direction: str = "th2en",
) -> None:
    topics = index.get(thai)
    if topics is None:
        return
    topics.pop(_index_key(topic, direction), None)
    if not topics:
        index.pop(thai, None)


def _category_files(category: str) -> Iterator[tuple[str, Path]]:
    """Yield safe direct JSONL shards for one translation category."""
    if category not in CATEGORIES:
        return
    directory = Path(DATA_DIR) / category
    if directory.is_symlink() or not directory.is_dir():
        return
    for path in sorted(directory.iterdir(), key=lambda item: item.name):
        if path.suffix.casefold() != ".jsonl" or path.is_symlink() or not path.is_file():
            continue
        relative = _valid_relative_path(path.relative_to(DATA_DIR).as_posix())
        if relative is not None:
            yield relative, _record_path(relative)


def _read_rows(path: Path) -> list[dict[str, Any]]:
    """Read JSONL records from one already-indexed/chosen file only."""
    if not path.exists():
        return []
    if path.is_symlink():
        raise TranslationStoreError("record_path_rejected")
    rows: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8") as stream:
            for line in stream:
                if not line.strip():
                    continue
                row = json.loads(line)
                if isinstance(row, dict):
                    rows.append(row)
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise TranslationStoreError("record_unavailable") from None
    return rows


def _write_rows(path: Path, rows: list[dict[str, Any]]) -> None:
    if len(rows) > MAX_LINES_PER_FILE:
        raise TranslationStoreError("file_line_limit_exceeded")
    try:
        content = "".join(
            json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
            for row in rows
        )
    except (TypeError, ValueError):
        raise TranslationStoreError("invalid_record") from None
    _atomic_write(path, content)


def migrate_topics() -> dict[str, int | bool]:
    """Add missing topic fields and upgrade the legacy Thai-only index in place.

    Every existing JSONL row is retained. Topics are inferred from the current
    shard path only when absent/invalid, and approved rows are indexed by the
    ``(Thai text, topic)`` pair. Re-running this migration is idempotent.
    """
    result: dict[str, int | bool] = {
        "files_scanned": 0,
        "files_updated": 0,
        "records_updated": 0,
        "index_pairs": 0,
        "index_updated": False,
    }
    data_dir = Path(DATA_DIR)
    if data_dir.is_symlink() or not data_dir.is_dir():
        return result

    old_index = load_index()
    candidates: dict[
        tuple[str, str, str], list[tuple[tuple[int, int, str, str], str]]
    ] = {}
    source_updates: dict[str, tuple[Path, list[dict[str, Any]]]] = {}
    pending_moves: list[tuple[str, dict[str, Any], str, str]] = []
    updated_files: set[str] = set()

    def add_candidate(row: Mapping[str, Any], relative_path: str) -> None:
        thai_value = row.get("th")
        topic_value = row.get("topic")
        direction_value = row.get("dir", "th2en")
        if not _is_approved(row) or not isinstance(thai_value, str) or not thai_value:
            return
        rank = (
            -_row_score(row),
            0 if row.get("src") == "manual" else 1,
            str(direction_value),
            relative_path,
        )
        candidates.setdefault(
            (thai_value, str(topic_value), str(direction_value)), []
        ).append((rank, relative_path))

    for category in sorted(CATEGORIES):
        for relative_path, path in _category_files(category):
            rows = _read_rows(path)
            kept_rows: list[dict[str, Any]] = []
            changed = False
            shard_topic = _topic_shard_label(relative_path)
            result["files_scanned"] = int(result["files_scanned"]) + 1
            for row in rows:
                canonical = _record_with_metrics(row, relative_path)
                topic = str(canonical["topic"])
                if shard_topic is not None and topic != shard_topic:
                    # Preserve the original meaning in its correct shard, while
                    # retaining a non-approved redirect in the named source file.
                    # This keeps every line/topic label in the topic shard aligned
                    # without silently promoting or overwriting the other meaning.
                    pending_moves.append((topic, canonical, relative_path, shard_topic))
                    redirect = dict(canonical)
                    use_count = max(1, int(redirect["use"]))
                    redirect.update({
                        "topic": shard_topic,
                        "en": f"ดูที่ {topic}",
                        "src": "alias",
                        "approved": False,
                        "score": 0,
                        "use": use_count,
                        "ok": 0,
                        "fail": use_count,
                        "alias_to": "",
                    })
                    kept_rows.append(redirect)
                    result["records_updated"] = int(result["records_updated"]) + 1
                    changed = True
                    continue
                if row != canonical:
                    result["records_updated"] = int(result["records_updated"]) + 1
                    changed = True
                kept_rows.append(canonical)
                add_candidate(canonical, relative_path)
            if changed:
                source_updates[relative_path] = (path, kept_rows)

    # Stage destination rows before removing them from old named shards. If a
    # destination write fails, the source copy is still intact for retry. A
    # destination may itself have been scanned earlier, so merge with its
    # canonicalized pending rows instead of overwriting them afterward.
    destination_updates: dict[str, tuple[Path, list[dict[str, Any]]]] = {}
    for topic, row, source_relative, shard_topic in pending_moves:
        target_path, target_relative = _topic_file_for_migration(topic)
        if target_relative in destination_updates:
            target_rows = destination_updates[target_relative][1]
        elif target_relative in source_updates:
            target_rows = source_updates[target_relative][1]
        else:
            target_rows = _read_rows(target_path)
        duplicate = next((
            existing for existing in target_rows
            if (
                existing.get("th") == row.get("th")
                and _row_topic(existing, target_relative) == topic
                and _row_dir(existing) == row.get("dir")
                and existing.get("en") == row.get("en")
            )
        ), None)
        if duplicate is None:
            if len(target_rows) >= MAX_LINES_PER_FILE:
                target_path, target_relative = _topic_file_for_migration(topic)
                target_rows = _read_rows(target_path)
            target_rows.append(row)
            destination_updates[target_relative] = (target_path, target_rows)
        source_update = source_updates.get(source_relative)
        if source_update is not None:
            for redirect in source_update[1]:
                if (
                    redirect.get("th") == row.get("th")
                    and redirect.get("topic") == shard_topic
                    and redirect.get("dir") == row.get("dir")
                    and redirect.get("src") == "alias"
                    and redirect.get("alias_to") == ""
                ):
                    redirect["alias_to"] = target_relative
                    break
        add_candidate(row, target_relative)

    for relative_path, (path, rows) in destination_updates.items():
        _write_rows(path, rows)
        updated_files.add(relative_path)
    for relative_path, (path, rows) in source_updates.items():
        if relative_path in destination_updates:
            continue
        _write_rows(path, rows)
        updated_files.add(relative_path)
    result["files_updated"] = len(updated_files)

    # Rebuild only from approved rows found on disk so stale or alias-only
    # index entries cannot shadow the migrated (Thai, topic, direction) pairs.
    new_index: dict[str, dict[str, str]] = {}
    for (thai, topic, direction), pair_candidates in candidates.items():
        _rank, relative_path = min(pair_candidates, key=lambda item: item[0])
        _index_set(new_index, thai, topic, relative_path, direction)

    result["index_pairs"] = sum(len(topics) for topics in new_index.values())
    raw_index: Any = None
    try:
        if INDEX_PATH.is_file() and not INDEX_PATH.is_symlink():
            raw_index = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raw_index = None
    was_legacy = isinstance(raw_index, dict) and any(
        isinstance(value, str) for value in raw_index.values()
    )
    index_needs_write = (
        new_index != old_index
        or was_legacy
        or (raw_index is not None and raw_index != new_index)
        or (raw_index is None and bool(new_index))
    )
    if index_needs_write:
        save_index(new_index)
        result["index_updated"] = True
    return result


def _normalize_log_date(value: dt.date | dt.datetime | str | None) -> dt.date:
    """Resolve a log date without permitting writes to a past day's file."""
    today = dt.date.fromisoformat(time_utils.get_log_date())
    if value is None:
        parsed = today
    elif isinstance(value, dt.datetime):
        utc_value = (
            value.replace(tzinfo=dt.timezone.utc)
            if value.tzinfo is None
            else value.astimezone(dt.timezone.utc)
        )
        parsed = utc_value.date()
    elif isinstance(value, dt.date):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = dt.date.fromisoformat(value.strip())
        except ValueError:
            raise TranslationStoreError("invalid_log_date") from None
    else:
        raise TranslationStoreError("invalid_log_date")
    if parsed < today:
        raise TranslationStoreError("old_log_date_rejected")
    return parsed


def _daily_log_path(log_date: dt.date) -> Path:
    directory = _log_directory()
    if directory.is_symlink():
        raise TranslationStoreError("log_path_rejected")
    path = directory / time_utils.get_log_filename(log_date.isoformat())
    if path.is_symlink():
        raise TranslationStoreError("log_path_rejected")
    try:
        path.resolve(strict=False).relative_to(directory.resolve())
    except (OSError, RuntimeError, ValueError):
        raise TranslationStoreError("log_path_rejected") from None
    return path


def _daily_log_line_count(path: Path) -> int:
    if path.is_symlink():
        raise TranslationStoreError("log_path_rejected")
    if not path.exists():
        return 0
    if not path.is_file():
        raise TranslationStoreError("log_path_rejected")
    try:
        with path.open("rb") as stream:
            return sum(1 for _line in stream)
    except OSError:
        raise TranslationStoreError("log_unavailable") from None


def append_log(
    th: str,
    en_raw: str,
    en_final: str,
    status: str,
    reason: str = "",
    *,
    date: dt.date | dt.datetime | str | None = None,
    direction: str = "th_to_en",
) -> Path:
    """Append one translation result to its date-only raw log file.

    Thai→English rows keep the legacy schema. English→Thai rows also carry
    ``direction='en_to_th'`` so later filtering can validate the returned Thai.
    Each file is capped at 1,000 JSONL rows (the centre of the requested
    1,000 ± 100 range). Once full, the next record goes to the next date's
    file; existing past-date files are never selected or modified.
    """
    if not all(isinstance(value, str) for value in (th, en_raw, en_final, status)):
        raise TranslationStoreError("invalid_log_record")
    if reason is None:
        reason = ""
    if not isinstance(reason, str):
        raise TranslationStoreError("invalid_log_record")
    if any(len(value) > 20_000 for value in (th, en_raw, en_final)):
        raise TranslationStoreError("log_text_too_large")

    status_token, separator, inline_reason = status.strip().partition(":")
    status_token = status_token.casefold()
    if status_token not in {"pass", "fail"}:
        raise TranslationStoreError("invalid_log_status")
    reason_text = reason.strip() or (inline_reason.strip() if separator else "")
    direction_token = str(direction or "").strip().casefold()
    if direction_token not in {"th_to_en", "en_to_th"}:
        raise TranslationStoreError("invalid_log_direction")

    target_date = _normalize_log_date(date)
    while True:
        target_path = _daily_log_path(target_date)
        if _daily_log_line_count(target_path) < MAX_DAILY_LOG_LINES:
            break
        target_date += dt.timedelta(days=1)

    row = {
        "date": target_date.isoformat(),
        "th": th,
        "en_raw": en_raw,
        "en_final": en_final,
        "status": status_token,
        "reason": reason_text,
    }
    if direction_token == "en_to_th":
        row["direction"] = direction_token
    try:
        encoded = (json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        directory = _log_directory()
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        if directory.is_symlink():
            raise TranslationStoreError("log_path_rejected")
        target_path = _daily_log_path(target_date)
        flags = os.O_APPEND | os.O_CREAT | os.O_WRONLY
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        descriptor = os.open(target_path, flags, 0o600)
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise TranslationStoreError("log_path_rejected")
            if hasattr(os, "fchmod"):
                os.fchmod(descriptor, 0o600)
            remaining = memoryview(encoded)
            while remaining:
                written = os.write(descriptor, remaining)
                if written <= 0:
                    raise OSError("short log write")
                remaining = remaining[written:]
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    except TranslationStoreError:
        raise
    except (OSError, UnicodeError, TypeError, ValueError):
        raise TranslationStoreError("log_write_failed") from None
    return target_path


def _sequence_name(number: int) -> str:
    """Convert 0, 1, ... to a, b, ... z, aa, ab, ..."""
    value = int(number) + 1
    letters: list[str] = []
    while value:
        value, remainder = divmod(value - 1, 26)
        letters.append(chr(ord("a") + remainder))
    return "".join(reversed(letters))


def _line_count(path: Path) -> int:
    if not path.exists():
        return 0
    if path.is_symlink():
        raise TranslationStoreError("record_path_rejected")
    try:
        with path.open("rb") as stream:
            return sum(1 for _line in stream)
    except OSError:
        raise TranslationStoreError("record_unavailable") from None


def _next_shard(category: str) -> tuple[Path, str]:
    """Find the first available/non-full th_a, th_b, ... shard in a category."""
    if category not in CATEGORIES:
        raise TranslationStoreError("invalid_category")
    number = 0
    while True:
        filename = f"th_{_sequence_name(number)}.jsonl"
        relative = f"{category}/{filename}"
        path = _record_path(relative)
        if not path.exists() or _line_count(path) < MAX_LINES_PER_FILE:
            return path, relative
        number += 1


def _next_topic_file(topic_relative: str) -> tuple[Path, str]:
    """Find a topic-specific file or numeric continuation below the line cap."""
    normalized = _valid_relative_path(topic_relative)
    if normalized is None:
        raise TranslationStoreError("invalid_topic_file")
    base = Path(normalized)
    number = 1
    while True:
        name = base.name if number == 1 else f"{base.stem}_{number}{base.suffix}"
        relative = f"{base.parent.as_posix()}/{name}"
        path = _record_path(relative)
        if not path.exists() or _line_count(path) < MAX_LINES_PER_FILE:
            return path, relative
        number += 1


def _is_topic_file_family(relative_path: str, topic_relative: str) -> bool:
    current = Path(relative_path)
    base = Path(topic_relative)
    if current.parent != base.parent or current.suffix.casefold() != base.suffix.casefold():
        return False
    if current.stem == base.stem:
        return True
    prefix = f"{base.stem}_"
    suffix = current.stem.removeprefix(prefix)
    return current.stem.startswith(prefix) and suffix.isdigit()


def _topic_shard_label(relative_path: str) -> str | None:
    """Return the topic encoded by a named shard, not a generic th_a shard."""
    path = Path(relative_path)
    if len(path.parts) != 2:
        return None
    category, stem = path.parts[0], path.stem
    if category == "tech":
        for topic, base in _TOPIC_BASE_FILES.items():
            if Path(base).parts[0] == category and _is_topic_file_family(relative_path, base):
                return topic
        if stem == "tech" or stem.startswith("tech_"):
            raw = stem
            suffix = raw.rsplit("_", 1)
            if len(suffix) == 2 and suffix[1].isdigit():
                raw = suffix[0]
            return normalize_topic(raw)
    if category == "slang" and stem.startswith("slang_"):
        raw = stem
        suffix = raw.rsplit("_", 1)
        if len(suffix) == 2 and suffix[1].isdigit():
            raw = suffix[0]
        return normalize_topic(raw)
    return None


def _topic_file_for_migration(topic: str) -> tuple[Path, str]:
    """Choose an existing topic family or generic category shard for a move."""
    category = _category_for_topic(topic)
    base = _TOPIC_BASE_FILES.get(topic)
    if base is None and category == "tech":
        base = f"tech/{topic}.jsonl"
    if base is None and category == "slang":
        base = f"slang/{topic}.jsonl"
    return _next_topic_file(base) if base is not None else _next_shard(category)


def mark_topic_alias(
    thai: str,
    source_topic: str,
    target_path: str,
    *,
    alias_text: str = "ดูที่ slang",
    direction: str = "th2en",
) -> bool:
    """Keep an old topic row as a non-approved redirect without deleting it."""
    topic_key = normalize_topic(source_topic)
    direction_key = normalize_dir(direction)
    normalized_target = _valid_relative_path(target_path)
    if normalized_target is None:
        raise TranslationStoreError("invalid_topic_file")
    index = load_index()
    relative_path = index.get(thai, {}).get(_index_key(topic_key, direction_key))
    if relative_path is None:
        return False
    path = _record_path(relative_path)
    rows = _read_rows(path)
    found = False
    for row_number, row in enumerate(rows):
        if (
            row.get("th") != thai
            or _row_topic(row, relative_path) != topic_key
            or _row_dir(row) != direction_key
        ):
            continue
        redirect = _record_with_metrics(row, relative_path)
        use_count = max(1, int(redirect["use"]))
        redirect.update({
            "topic": topic_key,
            "dir": direction_key,
            "en": alias_text,
            "src": "alias",
            "approved": False,
            "score": 0,
            "use": use_count,
            "ok": 0,
            "fail": use_count,
            "alias_to": normalized_target,
        })
        rows[row_number] = redirect
        found = True
        break
    if not found:
        return False
    _write_rows(path, rows)
    _index_remove(index, thai, topic_key, direction_key)
    save_index(index)
    return True


def _make_record(
    thai: str,
    english: str,
    topic: str,
    source: str,
    score: int,
    direction: str = "th2en",
) -> dict[str, Any]:
    use_count, ok_count, fail_count = _score_counts(score)
    calculated_score = round(ok_count * 100 / use_count) if use_count else 0
    return {
        "th": thai,
        "en": english,
        "topic": normalize_topic(topic),
        "dir": normalize_dir(direction),
        "src": source,
        "approved": True,
        "score": calculated_score,
        "use": use_count,
        "ok": ok_count,
        "fail": fail_count,
    }


def _row_score(row: Mapping[str, Any]) -> int:
    return int(_row_metrics(row)["score"])


def _indexed_candidates(
    *,
    thai_text: str | None = None,
    english_key: str | None = None,
    direction: str = "th2en",
) -> list[tuple[Any, ...]]:
    """Collect approved rows reachable through the topic/direction pair index."""
    direction_key = normalize_dir(direction)
    index = load_index()
    rows_by_path: dict[str, list[dict[str, Any]]] = {}
    candidates: list[tuple[Any, ...]] = []
    for thai, topic, indexed_direction, relative_path in _iter_index_pairs(index):
        if indexed_direction != direction_key or (thai_text is not None and thai != thai_text):
            continue
        if relative_path not in rows_by_path:
            rows_by_path[relative_path] = _read_rows(_record_path(relative_path))
        rows = rows_by_path[relative_path]
        for row_number, row in enumerate(rows):
            if (
                row.get("th") != thai
                or not _is_approved(row)
                or _row_topic(row, relative_path) != topic
                or _row_dir(row) != direction_key
            ):
                continue
            english = row.get("en")
            if english_key is not None and (
                not isinstance(english, str)
                or _normalized_english_key(english) != english_key
            ):
                continue
            rank = (
                -_row_score(row),
                0 if row.get("src") == "manual" else 1,
                topic,
                thai,
                relative_path,
            )
            candidates.append((
                rank,
                thai,
                topic,
                direction_key,
                relative_path,
                _record_path(relative_path),
                rows,
                row_number,
                row,
            ))
    return candidates


def _touch_candidate(
    candidate: tuple[Any, ...],
    *,
    requested_topic: str,
    requested_dir: str,
) -> dict[str, Any]:
    _rank, thai, topic, direction, relative_path, path, rows, row_number, row = candidate
    updated = _record_with_metrics(row, relative_path)
    updated["use"] = int(updated["use"]) + 1
    # A cache hit is a successful use; update both counters before deriving
    # score so the persisted percentage can never lag behind its numerator.
    updated["ok"] = int(updated["ok"]) + 1
    updated["score"] = round(int(updated["ok"]) * 100 / int(updated["use"]))
    updated["topic"] = topic
    updated["dir"] = direction
    rows[row_number] = updated
    _write_rows(path, rows)

    result = dict(updated)
    if topic != requested_topic:
        result.update({
            "topic_fallback": True,
            "requested_topic": requested_topic,
            "warning": "ใช้ความหมายจาก topic อื่นแทน",
        })
    result.setdefault("dir", requested_dir)
    return result


def get(
    th_text: str,
    topic: str = "general",
    dir: str = "th2en",
) -> dict[str, Any] | None:
    """Look up the requested topic/direction first, falling back only within it."""
    if not isinstance(th_text, str) or not th_text.strip():
        return None
    try:
        requested_topic = normalize_topic(topic)
        requested_dir = normalize_dir(dir)
    except TranslationStoreError:
        return None
    thai = th_text.strip()
    candidates = _indexed_candidates(thai_text=thai, direction=requested_dir)
    exact = [candidate for candidate in candidates if candidate[2] == requested_topic]
    selected = min(exact or candidates, key=lambda candidate: candidate[0], default=None)
    if selected is None:
        return None
    return _touch_candidate(
        selected,
        requested_topic=requested_topic,
        requested_dir=requested_dir,
    )


def _normalized_english_key(text: str) -> str:
    return " ".join(str(text or "").strip().casefold().split())


def get_by_english(
    en_text: str,
    topic: str = "general",
    dir: str = "en2th",
) -> dict[str, Any] | None:
    """Reverse-lookup English→Thai cache rows without crossing directions."""
    if not isinstance(en_text, str) or not en_text.strip():
        return None
    try:
        requested_topic = normalize_topic(topic)
        requested_dir = normalize_dir(dir)
    except TranslationStoreError:
        return None
    candidates = _indexed_candidates(
        english_key=_normalized_english_key(en_text),
        direction=requested_dir,
    )
    exact = [candidate for candidate in candidates if candidate[2] == requested_topic]
    selected = min(exact or candidates, key=lambda candidate: candidate[0], default=None)
    if selected is None:
        return None
    return _touch_candidate(
        selected,
        requested_topic=requested_topic,
        requested_dir=requested_dir,
    )


def get_all_topics(th_text: str) -> list[dict[str, Any]]:
    """Return every topic/direction row for Thai text, including aliases.

    Unlike :func:`get`, this inspection helper never increments usage counters
    and scans the bounded topic shards so unindexed, non-approved redirects are
    visible. Rows from both direction sets include their own ``dir`` field.
    """
    if not isinstance(th_text, str) or not th_text.strip():
        return []
    thai = th_text.strip()
    selected: dict[tuple[str, str], tuple[tuple[int, int, str], dict[str, Any]]] = {}
    for category in sorted(CATEGORIES):
        for relative_path, path in _category_files(category):
            for row in _read_rows(path):
                if row.get("th") != thai:
                    continue
                record = _record_with_metrics(row, relative_path)
                row_dir = str(record["dir"])
                key = (str(record["topic"]), row_dir)
                rank = (
                    0 if record["approved"] else 1,
                    -int(record["score"]),
                    relative_path,
                )
                current = selected.get(key)
                if current is None or rank < current[0]:
                    selected[key] = (rank, record)
    return [
        selected[key][1]
        for key in sorted(selected, key=lambda item: (item[0], item[1]))
    ]


def iter_indexed_records() -> Iterator[tuple[str, dict[str, Any]]]:
    """Yield approved indexed rows with canonical topic and direction fields."""
    index = load_index()
    rows_by_path: dict[str, list[dict[str, Any]]] = {}
    for thai, topic, direction, relative_path in _iter_index_pairs(index):
        if relative_path not in rows_by_path:
            rows_by_path[relative_path] = _read_rows(_record_path(relative_path))
        for row in rows_by_path[relative_path]:
            if (
                row.get("th") == thai
                and _is_approved(row)
                and _row_topic(row, relative_path) == topic
                and _row_dir(row) == direction
            ):
                record = _record_with_metrics(row, relative_path)
                record["topic"] = topic
                record["dir"] = direction
                yield relative_path, record


def _find_topic_record(
    thai: str,
    topic: str,
    direction: str = "th2en",
) -> tuple[str, Path, list[dict[str, Any]], int, dict[str, Any]] | None:
    """Find an existing row for the exact ``(Thai text, topic)`` pair.

    Scan all topic shards so an unindexed legacy row or alias is updated in
    place instead of creating a second line for the same pair.
    """
    direction_key = normalize_dir(direction)
    matches: list[
        tuple[tuple[int, int, int, str, int], str, Path, list[dict[str, Any]], int, dict[str, Any]]
    ] = []
    for category in sorted(CATEGORIES):
        for relative_path, path in _category_files(category):
            rows = _read_rows(path)
            for row_number, row in enumerate(rows):
                if (
                    row.get("th") != thai
                    or _row_topic(row, relative_path) != topic
                    or _row_dir(row) != direction_key
                ):
                    continue
                rank = (
                    0 if _is_approved(row) else 1,
                    -_row_score(row),
                    0 if row.get("src") == "manual" else 1,
                    relative_path,
                    row_number,
                )
                matches.append((rank, relative_path, path, rows, row_number, row))
    if not matches:
        return None
    _rank, relative_path, path, rows, row_number, row = min(matches, key=lambda item: item[0])
    return relative_path, path, rows, row_number, row


def _category_for_topic(topic: str) -> str:
    if topic.startswith("tech_") or topic == "tech":
        return "tech"
    if topic.startswith("slang_") or topic == "slang":
        return "slang"
    if topic in {"th", "en"}:
        return topic
    return "general"


def save(
    th: str,
    en: str,
    topic: str,
    src: str,
    score: int,
    *,
    category: str | None = None,
    topic_file: str | None = None,
    dir: str = "th2en",
) -> dict[str, Any]:
    """Upsert one approved ``(Thai text, topic, direction)`` record.

    The direction participates in the key: saving an English→Thai translation
    never replaces its Thai→English counterpart. Existing manual entries keep
    precedence over later automatic translations.
    """
    if not all(isinstance(value, str) for value in (th, en, topic, src)):
        raise TranslationStoreError("invalid_record")
    thai = th.strip()
    english = en.strip()
    source = src.strip().casefold()
    topic_key = normalize_topic(topic)
    direction_key = normalize_dir(dir)
    if not thai or not english or not source or len(thai) > 20_000 or len(english) > 20_000:
        raise TranslationStoreError("invalid_record")

    if topic_file is not None:
        topic_relative = _valid_relative_path(os.fspath(topic_file))
        if topic_relative is None:
            raise TranslationStoreError("invalid_topic_file")
        topic_category = Path(topic_relative).parts[0]
        if category is not None and category != topic_category:
            raise TranslationStoreError("invalid_topic_file")
        category = topic_category
    else:
        topic_relative = None
    if category is None:
        category = _category_for_topic(topic_key)
    if category not in CATEGORIES:
        raise TranslationStoreError("invalid_category")
    if topic_relative is None:
        default_topic_file = _TOPIC_BASE_FILES.get(topic_key)
        if default_topic_file is not None and Path(default_topic_file).parts[0] == category:
            topic_relative = default_topic_file

    try:
        input_score = int(score)
    except (TypeError, ValueError):
        raise TranslationStoreError("invalid_score") from None
    if source == "manual":
        final_score = 100
        final_english = english
    else:
        if direction_key == "en2th":
            passed, reason, final_english = filter_english_to_th(
                english,
                thai,
                topic=topic_key,
                dir=direction_key,
            )
        else:
            passed, reason, final_english = filter_translation(
                thai,
                english,
                topic=topic_key,
                dir=direction_key,
            )
        if not passed:
            raise TranslationStoreError(f"translation_rejected:{reason}")
        final_english = final_english.strip()
        if source == "aws":
            final_score = PASS_SCORE
        elif 0 <= input_score <= 100:
            final_score = input_score
        else:
            raise TranslationStoreError("invalid_score")

    existing = _find_topic_record(thai, topic_key, direction_key)
    existing_relative: str | None = None
    existing_path: Path | None = None
    existing_rows: list[dict[str, Any]] = []
    existing_position: int | None = None
    existing_row: dict[str, Any] | None = None
    if existing is not None:
        existing_relative, existing_path, existing_rows, existing_position, existing_row = existing

    preserve_manual = bool(
        existing_row
        and _is_approved(existing_row)
        and existing_row.get("src") == "manual"
        and source != "manual"
    )
    if preserve_manual and existing_row is not None and existing_relative is not None:
        record = _record_with_metrics(existing_row, existing_relative)
        target_path = existing_path
        target_relative = existing_relative
        rows = existing_rows
    else:
        if existing_row is not None and existing_relative is not None:
            previous = _record_with_metrics(existing_row, existing_relative)
            use_count = int(previous["use"]) + 1
            ok_count = int(previous["ok"]) + 1
            fail_count = int(previous["fail"])
            if existing_path is None or existing_position is None:
                raise TranslationStoreError("record_unavailable")
            target_path = existing_path
            target_relative = existing_relative
            rows = existing_rows
        else:
            use_count, ok_count, fail_count = _score_counts(final_score)
            target_path = Path()
            target_relative = ""
            rows = []
        record = {
            "th": thai,
            "en": final_english,
            "topic": topic_key,
            "dir": direction_key,
            "src": "manual" if preserve_manual else source,
            "approved": True,
            "use": use_count,
            "ok": ok_count,
            "fail": fail_count,
        }
        record["score"] = round(ok_count * 100 / use_count) if use_count else 0

        if existing_row is not None and existing_path is not None and existing_position is not None:
            rows[existing_position] = record
        else:
            if topic_relative is not None:
                target_path, target_relative = _next_topic_file(topic_relative)
            else:
                target_path, target_relative = _next_shard(category)
            rows = _read_rows(target_path)
            if len(rows) >= MAX_LINES_PER_FILE:
                if topic_relative is not None:
                    target_path, target_relative = _next_topic_file(topic_relative)
                else:
                    target_path, target_relative = _next_shard(category)
                rows = _read_rows(target_path)
            duplicate_position = next((
                number for number, row in enumerate(rows)
                if (
                    row.get("th") == thai
                    and _row_topic(row, target_relative) == topic_key
                    and _row_dir(row) == direction_key
                )
            ), None)
            if duplicate_position is None:
                rows.append(record)
            else:
                duplicate = _record_with_metrics(rows[duplicate_position], target_relative)
                record["use"] = int(duplicate["use"]) + 1
                record["ok"] = int(duplicate["ok"]) + 1
                record["fail"] = int(duplicate["fail"])
                record["score"] = round(record["ok"] * 100 / record["use"])
                rows[duplicate_position] = record

    if target_path is not None:
        if len(rows) > MAX_LINES_PER_FILE:
            raise TranslationStoreError("file_line_limit_exceeded")
        _write_rows(target_path, rows)
        index = load_index()
        _index_set(index, thai, topic_key, target_relative, direction_key)
        save_index(index)
    return record

def get_stats() -> dict[str, int]:
    """Summarize approved indexed ``(Thai text, topic)`` pairs and cache hits."""
    translation_count = 0
    use_count = 0
    seen: set[tuple[str, str, str]] = set()
    for _relative_path, row in iter_indexed_records():
        key = (
            str(row.get("th", "")),
            str(row.get("topic", "general")),
            str(row.get("dir", "th2en")),
        )
        if key in seen:
            continue
        seen.add(key)
        translation_count += 1
        try:
            use_count += max(0, int(row.get("use", 0)))
        except (TypeError, ValueError):
            continue
    return {
        "translation_count": translation_count,
        "db_use_count": use_count,
        "aws_saved_count": use_count,
    }


def get_file_stats() -> list[dict[str, Any]]:
    """Return line counts and capacity status for every local translation shard."""
    data_dir = Path(DATA_DIR)
    if data_dir.is_symlink() or not data_dir.is_dir():
        return []
    try:
        root = data_dir.resolve(strict=True)
        files: list[dict[str, Any]] = []
        for category in sorted(CATEGORIES):
            directory = data_dir / category
            if directory.is_symlink() or not directory.is_dir():
                continue
            for path in sorted(directory.iterdir(), key=lambda item: item.name):
                if path.suffix.casefold() != ".jsonl" or path.is_symlink() or not path.is_file():
                    continue
                try:
                    relative = path.resolve(strict=True).relative_to(root).as_posix()
                except (OSError, RuntimeError, ValueError):
                    raise TranslationStoreError("record_path_rejected") from None
                line_count = _line_count(path)
                if line_count >= MAX_LINES_PER_FILE:
                    status = "full"
                elif line_count >= MAX_LINES_PER_FILE - 100:
                    status = "near_full"
                else:
                    status = "ok"
                files.append({
                    "path": relative,
                    "line_count": line_count,
                    "limit": MAX_LINES_PER_FILE,
                    "remaining": max(0, MAX_LINES_PER_FILE - line_count),
                    "status": status,
                })
        return files
    except TranslationStoreError:
        raise
    except OSError:
        raise TranslationStoreError("record_unavailable") from None
