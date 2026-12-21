# -*- coding: utf-8 -*-
"""Local v2 JSONL cache and append-only raw LOG for Thai/English translations.

New cache records live in one safe ``{topic}.v2.jsonl`` file per topic and are
indexed by Thai text, topic, and direction. Legacy category-local v1 shards
remain readable but are never modified. Raw attempts are appended to dated LOG
v2 files; full files roll forward without rewriting earlier days.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import os
import re
import stat
import tempfile
import unicodedata
import uuid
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
CACHE_V2_FIELDS = (
    "th", "pivot", "en", "topic", "dir", "src", "score", "use", "ok", "fail",
    "teach_th", "teach_en", "read_easy", "alias",
)
LOG_V2_FIELDS = (
    "th", "en_raw_from_aws", "en_final", "topic", "dir", "pivot", "provider",
    "requester", "status", "reason", "fail_stage", "score", "log_date_utc",
    "display_time", "log_id",
)
V2_FILE_SUFFIX = ".v2.jsonl"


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
    """Accept safe v2 topic files and legacy category-local v1 shards."""
    if not isinstance(value, str) or not value.strip():
        return None
    candidate = Path(value)
    if (
        candidate.is_absolute()
        or ".." in candidate.parts
        or candidate.as_posix() != value
        or candidate.suffix.casefold() != ".jsonl"
    ):
        return None
    if len(candidate.parts) == 1:
        if not re.fullmatch(r"[A-Za-z0-9._-]+\.v2(?:_\d+)?\.jsonl", candidate.name):
            return None
        return candidate.as_posix()
    if len(candidate.parts) == 2 and candidate.parts[0] in CATEGORIES:
        return candidate.as_posix()
    return None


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
    """Return a canonical user-defined topic label without an allowlist."""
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


def _normalized_term_key(term: object) -> str:
    if not isinstance(term, str) or any(unicodedata.category(char) == "Cs" for char in term):
        raise TranslationStoreError("invalid_term")
    value = unicodedata.normalize("NFC", " ".join(term.split()).strip()).casefold()
    if not value:
        raise TranslationStoreError("invalid_term")
    return value


def _upper_snake(value: str) -> str:
    """Convert arbitrary Unicode text into a readable ASCII UPPER_SNAKE_CASE token."""
    decomposed = unicodedata.normalize("NFKD", value)
    ascii_text = decomposed.encode("ascii", "ignore").decode("ascii")
    words = re.findall(r"[A-Za-z0-9]+", ascii_text.upper())
    return "_".join(words)[:96].strip("_")


def generate_pivot(term: str, topic: str = "general", english: str | None = None) -> str:
    """Generate a readable, dynamic UPPER_SNAKE_CASE pivot candidate.

    The preferred label comes from the translation, while a digest fallback
    ensures Thai-only terms and other non-Latin vocabulary never yield an
    empty pivot. Topic uniqueness is enforced by :func:`pivot_for_term` and
    :func:`save`, not by a hard-coded pivot catalogue.
    """
    term_key = _normalized_term_key(term)
    topic_key = normalize_topic(topic)
    label = _upper_snake(english or term_key)
    if not label:
        digest = hashlib.sha256(f"{topic_key}\0{term_key}".encode("utf-8")).hexdigest()[:10]
        label = f"TERM_{digest.upper()}"
    elif label[0].isdigit():
        label = f"TERM_{label}"
    return label


def _unique_pivot_for_term(term: str, topic: str, english: str | None = None) -> str:
    """Reuse a term's existing pivot or allocate a unique readable candidate."""
    term_key = _normalized_term_key(term)
    topic_key = normalize_topic(topic)
    used_by_other_terms: set[str] = set()
    existing_for_term: set[str] = set()
    for path, row in _iter_v2_records(topic=topic_key):
        del path
        row_term = row.get("th")
        pivot = row.get("pivot")
        if (
            not isinstance(row_term, str)
            or not isinstance(pivot, str)
            or not re.fullmatch(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*", pivot)
        ):
            continue
        if _normalized_term_key(row_term) == term_key:
            existing_for_term.add(pivot)
        else:
            used_by_other_terms.add(pivot)

    reusable = sorted(existing_for_term - used_by_other_terms)
    if reusable:
        return reusable[0]

    base = generate_pivot(term, topic_key, english)
    candidate = base
    if candidate in used_by_other_terms:
        suffix = hashlib.sha256(f"{topic_key}\0{term_key}".encode("utf-8")).hexdigest()[:8].upper()
        candidate = f"{base}_{suffix}"
        counter = 2
        while candidate in used_by_other_terms:
            candidate = f"{base}_{suffix}_{counter}"
            counter += 1
    return candidate


def pivot_for_term(term: str, topic: str = "general", english: str | None = None) -> str:
    """Return one non-empty unique pivot for a term/topic without approval."""
    if not isinstance(term, str) or not term.strip():
        raise TranslationStoreError("invalid_term")
    return _unique_pivot_for_term(term.strip(), normalize_topic(topic), english)


def _topic_from_path(relative_path: str) -> str:
    """Infer only a fallback label when a legacy row has no explicit topic."""
    parts = Path(relative_path).parts
    if len(parts) == 1:
        name = Path(parts[0]).name
        stem = re.sub(r"\.v2(?:_\d+)?\.jsonl$", "", name, flags=re.IGNORECASE)
        return normalize_topic(stem or "general")
    if len(parts) != 2:
        return "general"
    category, filename = parts
    stem = Path(filename).stem.casefold()
    if stem.startswith("th_"):
        return normalize_topic(category)
    return normalize_topic(stem or category)


def _row_topic(row: Mapping[str, Any], relative_path: str) -> str:
    """Use an explicit row topic; infer from the shard only for legacy rows."""
    value = row.get("topic")
    try:
        if isinstance(value, str) and value.strip():
            return normalize_topic(value)
    except TranslationStoreError:
        pass
    return normalize_topic(_topic_from_path(relative_path))


def _row_dir(row: Mapping[str, Any]) -> str:
    """Read a row's direction, treating pre-direction-schema rows as Thai→English."""
    value = row.get("dir", row.get("direction", "th2en"))
    try:
        return normalize_dir(value)
    except TranslationStoreError:
        return "th2en"


def _is_v2_cache_row(row: Mapping[str, Any]) -> bool:
    return all(field in row for field in CACHE_V2_FIELDS) and "approved" not in row


def _is_approved(row: Mapping[str, Any]) -> bool:
    """Read approval without confusing v2 usage counters with a boolean flag."""
    if "approved" in row:
        return row.get("approved") in (1, True)
    if _is_v2_cache_row(row):
        return bool(str(row.get("en", "")).strip()) and _clamped_score(row.get("score"), 0) >= PASS_SCORE
    return row.get("ok") in (1, True)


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
    pivot = row.get("pivot")
    if isinstance(pivot, str) and pivot:
        output["pivot"] = pivot
    elif isinstance(row.get("th"), str) and row["th"].strip():
        try:
            output["pivot"] = generate_pivot(row["th"], output["topic"])
        except TranslationStoreError:
            pass
    return output


_REVERSE_INDEX_PREFIX = "en2th::"
_ESCAPED_TOPIC_PREFIX = "topic64::"


def _index_key(topic: str, direction: str = "th2en") -> str:
    topic_key = normalize_topic(topic)
    direction_key = normalize_dir(direction)
    if direction_key == "en2th":
        return f"{_REVERSE_INDEX_PREFIX}{topic_key}"
    if topic_key.startswith((_REVERSE_INDEX_PREFIX, _ESCAPED_TOPIC_PREFIX)):
        encoded = base64.urlsafe_b64encode(topic_key.encode("utf-8")).decode("ascii").rstrip("=")
        return f"{_ESCAPED_TOPIC_PREFIX}{encoded}"
    return topic_key


def _split_index_key(value: object) -> tuple[str, str]:
    """Read legacy topic keys and unambiguously encoded direction/topic keys."""
    if not isinstance(value, str):
        raise TranslationStoreError("invalid_index")
    if value.startswith(_ESCAPED_TOPIC_PREFIX):
        payload = value[len(_ESCAPED_TOPIC_PREFIX):]
        try:
            padding = "=" * (-len(payload) % 4)
            decoded = base64.b64decode(payload + padding, altchars=b"-_", validate=True).decode("utf-8")
        except (ValueError, UnicodeError):
            raise TranslationStoreError("invalid_index") from None
        return normalize_topic(decoded), "th2en"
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
    """Yield safe direct legacy JSONL shards for one category."""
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


def _is_v2_relative_path(relative_path: str) -> bool:
    return len(Path(relative_path).parts) == 1 and bool(
        re.fullmatch(r"[A-Za-z0-9._-]+\.v2(?:_\d+)?\.jsonl", Path(relative_path).name)
    )


def _iter_cache_files() -> Iterator[tuple[str, Path]]:
    """Yield topic-v2 files first and legacy v1 files read-only."""
    data_dir = Path(DATA_DIR)
    if data_dir.is_symlink() or not data_dir.is_dir():
        return
    for path in sorted(data_dir.iterdir(), key=lambda item: item.name):
        if not _is_v2_relative_path(path.name) or path.is_symlink() or not path.is_file():
            continue
        relative = _valid_relative_path(path.name)
        if relative is not None:
            yield relative, _record_path(relative)
    for category in sorted(CATEGORIES):
        yield from _category_files(category)


def _iter_v2_records(topic: str | None = None) -> Iterator[tuple[str, dict[str, Any]]]:
    """Yield v2 rows only, optionally constrained to one normalized topic."""
    topic_key = normalize_topic(topic) if topic is not None else None
    for relative_path, path in _iter_cache_files():
        if not _is_v2_relative_path(relative_path):
            continue
        for row in _read_rows(path):
            if topic_key is None or _row_topic(row, relative_path) == topic_key:
                yield relative_path, row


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


def _teaching_fields(thai: str, english: str, topic: str) -> tuple[str, str, str]:
    """Build non-empty, plain-language notes tied to this topic and pair."""
    context = topic.strip() or "general"
    thai_note = f"หัวข้อ {context}: {thai} หมายถึง {english}".strip()
    english_note = f"In {context}, {thai} means {english}.".strip()
    easy_reading = f"Easy meaning: {english}.".strip()
    return thai_note, english_note, easy_reading


def _alias_values(value: Any) -> list[str]:
    if isinstance(value, str):
        candidates = [value]
    elif isinstance(value, list):
        candidates = [item for item in value if isinstance(item, str)]
    else:
        candidates = []
    result: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        clean = candidate.strip()
        key = clean.casefold()
        if clean and key not in seen:
            seen.add(key)
            result.append(clean)
    return result


def _cache_v2_row(
    *,
    thai: str,
    pivot: str,
    english: str,
    topic: str,
    direction: str,
    source: str,
    score: int,
    use: int,
    ok: int,
    fail: int,
    alias: Any = None,
) -> dict[str, Any]:
    teach_th, teach_en, read_easy = _teaching_fields(thai, english, topic)
    row = {
        "th": thai,
        "pivot": pivot,
        "en": english,
        "topic": topic,
        "dir": direction,
        "src": source,
        "score": max(0, min(100, int(score))),
        "use": max(0, int(use)),
        "ok": max(0, int(ok)),
        "fail": max(0, int(fail)),
        "teach_th": teach_th,
        "teach_en": teach_en,
        "read_easy": read_easy,
        "alias": _alias_values(alias),
    }
    if not _valid_cache_v2_row(row):
        raise TranslationStoreError("invalid_record_schema")
    return row


def _valid_cache_v2_row(row: Mapping[str, Any]) -> bool:
    if set(row) != set(CACHE_V2_FIELDS):
        return False
    for field in (
        "th", "pivot", "en", "topic", "dir", "src", "teach_th", "teach_en", "read_easy"
    ):
        value = row.get(field)
        if not isinstance(value, str) or not value.strip():
            return False
    if not re.fullmatch(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*", str(row.get("pivot", ""))):
        return False
    for field in ("score", "use", "ok", "fail"):
        value = row.get(field)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return False
    if row.get("score", 101) > 100:
        return False
    if not isinstance(row.get("alias"), list) or any(
        not isinstance(alias, str) or not alias.strip() for alias in row.get("alias", [])
    ):
        return False
    try:
        normalize_topic(row.get("topic"))
        normalize_dir(row.get("dir"))
    except TranslationStoreError:
        return False
    return True


def _write_rows(path: Path, rows: list[dict[str, Any]]) -> None:
    try:
        relative_path = path.relative_to(Path(DATA_DIR)).as_posix()
    except (OSError, ValueError):
        raise TranslationStoreError("record_path_rejected") from None
    if not _is_v2_relative_path(relative_path):
        raise TranslationStoreError("v1_read_only")
    if len(rows) > MAX_LINES_PER_FILE:
        raise TranslationStoreError("file_line_limit_exceeded")
    if _is_v2_relative_path(relative_path) and any(
        not isinstance(row, Mapping) or not _valid_cache_v2_row(row)
        for row in rows
    ):
        raise TranslationStoreError("invalid_record_schema")
    try:
        content = "".join(
            json.dumps(
                {field: row[field] for field in CACHE_V2_FIELDS}
                if _is_v2_relative_path(relative_path) else row,
                ensure_ascii=False,
                separators=(",", ":"),
            ) + "\n"
            for row in rows
        )
    except (TypeError, ValueError):
        raise TranslationStoreError("invalid_record") from None
    _atomic_write(path, content)


def migrate_topics() -> dict[str, int | bool]:
    """Rebuild the pair index without ever modifying read-only v1 cache files."""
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
        tuple[str, str, str], list[tuple[tuple[int, int, int, str], str]]
    ] = {}
    for relative_path, file_path in _iter_cache_files():
        result["files_scanned"] = int(result["files_scanned"]) + 1
        for row in _read_rows(file_path):
            thai = row.get("th")
            if not isinstance(thai, str) or not thai or not _is_approved(row):
                continue
            topic = _row_topic(row, relative_path)
            direction = _row_dir(row)
            rank = (
                0 if _is_v2_relative_path(relative_path) else 1,
                0 if row.get("src") == "manual" else 1,
                -_row_score(row),
                relative_path,
            )
            candidates.setdefault((thai, topic, direction), []).append((rank, relative_path))

    new_index: dict[str, dict[str, str]] = {}
    for (thai, topic, direction), options in candidates.items():
        _rank, relative_path = min(options, key=lambda item: item[0])
        _index_set(new_index, thai, topic, relative_path, direction)

    result["index_pairs"] = sum(len(topics) for topics in new_index.values())
    raw_index: Any = None
    try:
        if INDEX_PATH.is_file() and not INDEX_PATH.is_symlink():
            raw_index = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raw_index = None
    if new_index != old_index or raw_index != new_index:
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
    direction: str = "th2en",
    topic: str = "general",
    pivot: str = "",
    provider: str = "aws",
    requester: str = "user",
    fail_stage: str = "",
    score: int | None = None,
    log_id: str | None = None,
) -> Path:
    """Append one exact-schema LOG v2 row; never rewrite an existing LOG."""
    if not all(isinstance(value, str) for value in (th, en_raw, en_final, status)):
        raise TranslationStoreError("invalid_log_record")
    if reason is None:
        reason = ""
    if not isinstance(reason, str):
        raise TranslationStoreError("invalid_log_record")
    if any(len(value) > 20_000 for value in (th, en_raw, en_final)):
        raise TranslationStoreError("log_text_too_large")

    try:
        topic_key = normalize_topic(topic)
        direction_key = normalize_dir(direction)
    except TranslationStoreError:
        raise TranslationStoreError("invalid_log_record") from None
    state, separator, inline_reason = status.strip().partition(":")
    state = state.casefold()
    if not state or len(state) > 64 or any(unicodedata.category(char)[0] == "C" for char in state):
        raise TranslationStoreError("invalid_log_status")
    reason_text = (reason.strip() or (inline_reason.strip() if separator else ""))[:1000]
    provider_text = provider.strip() if isinstance(provider, str) else ""
    requester_text = requester.strip() if isinstance(requester, str) else ""
    fail_text = fail_stage.strip() if isinstance(fail_stage, str) else ""
    if not provider_text or len(provider_text) > 80 or not requester_text or len(requester_text) > 200:
        raise TranslationStoreError("invalid_log_record")
    if len(fail_text) > 80:
        raise TranslationStoreError("invalid_log_record")
    try:
        score_value = max(0, min(100, int(score))) if score is not None else (
            PASS_SCORE if state in {"pass", "cache_hit"} else 0
        )
    except (TypeError, ValueError):
        raise TranslationStoreError("invalid_log_record") from None
    if isinstance(score, bool):
        raise TranslationStoreError("invalid_log_record")
    if log_id is None:
        log_id_value = uuid.uuid4().hex
    elif isinstance(log_id, str) and 1 <= len(log_id) <= 128 and not any(
        unicodedata.category(char)[0] == "C" for char in log_id
    ):
        log_id_value = log_id
    else:
        raise TranslationStoreError("invalid_log_record")
    pivot_value = pivot.strip() if isinstance(pivot, str) else ""
    if not pivot_value:
        pivot_value = pivot_for_term(th, topic_key) if th.strip() else "UNKNOWN"
    if len(pivot_value) > 160:
        raise TranslationStoreError("invalid_log_record")

    target_date = _normalize_log_date(date)
    while True:
        target_path = _daily_log_path(target_date)
        if _daily_log_line_count(target_path) < MAX_DAILY_LOG_LINES:
            break
        target_date += dt.timedelta(days=1)

    utc_now = dt.datetime.now(dt.timezone.utc)
    display_now = time_utils.get_display_now_bangkok()
    row = {
        "th": th,
        "en_raw_from_aws": en_raw,
        "en_final": en_final,
        "topic": topic_key,
        "dir": direction_key,
        "pivot": pivot_value,
        "provider": provider_text,
        "requester": requester_text,
        "status": state,
        "reason": reason_text,
        "fail_stage": fail_text,
        "score": score_value,
        "log_date_utc": f"{target_date.isoformat()}T{utc_now.strftime('%H:%M:%S')}Z",
        "display_time": display_now.strftime("%Y-%m-%d %H:%M:%S %Z"),
        "log_id": log_id_value,
    }
    if tuple(row) != LOG_V2_FIELDS:
        raise TranslationStoreError("invalid_log_schema")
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
        relative = name if base.parent == Path(".") else f"{base.parent.as_posix()}/{name}"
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


def _topic_base_file(topic: str, category: str | None = None) -> str:
    """Return a safe ``{topic}.v2.jsonl`` path without a topic registry."""
    del category  # retained only for callers using the former category API
    topic_key = normalize_topic(topic)
    if re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,79}", topic_key):
        return f"{topic_key}.v2.jsonl"
    slug = re.sub(r"[^a-z0-9]+", "_", topic_key).strip("_")[:48].rstrip("_") or "topic"
    digest = hashlib.sha256(topic_key.encode("utf-8")).hexdigest()[:12]
    return f"{slug}_{digest}.v2.jsonl"


def mark_topic_alias(
    thai: str,
    source_topic: str,
    target_path: str,
    *,
    alias_text: str = "",
    direction: str = "th2en",
) -> bool:
    """Compatibility no-op: v1 is immutable and v2 has no redirect field."""
    del thai, source_topic, target_path, alias_text, direction
    return False


def _make_record(
    thai: str,
    english: str,
    topic: str,
    source: str,
    score: int,
    direction: str = "th2en",
) -> dict[str, Any]:
    topic_key = normalize_topic(topic)
    direction_key = normalize_dir(direction)
    use_count, ok_count, fail_count = _score_counts(score)
    calculated_score = round(ok_count * 100 / use_count) if use_count else 0
    return _cache_v2_row(
        thai=thai,
        pivot=_unique_pivot_for_term(thai, topic_key, english),
        english=english,
        topic=topic_key,
        direction=direction_key,
        source=source,
        score=calculated_score,
        use=use_count,
        ok=ok_count,
        fail=fail_count,
    )


def _row_score(row: Mapping[str, Any]) -> int:
    return int(_row_metrics(row)["score"])


def _indexed_candidates(
    *,
    thai_text: str | None = None,
    english_key: str | None = None,
    direction: str = "th2en",
) -> list[tuple[Any, ...]]:
    """Collect approved rows from v2 caches and legacy v1 read-only files."""
    direction_key = normalize_dir(direction)
    candidates: list[tuple[Any, ...]] = []
    for relative_path, path in _iter_cache_files():
        rows = _read_rows(path)
        for row_number, row in enumerate(rows):
            thai = row.get("th")
            if not isinstance(thai, str) or (thai_text is not None and thai != thai_text):
                continue
            if not _is_approved(row) or _row_dir(row) != direction_key:
                continue
            topic = _row_topic(row, relative_path)
            english = row.get("en")
            if english_key is not None and (
                not isinstance(english, str)
                or _normalized_english_key(english) != english_key
            ):
                continue
            rank = (
                -_row_score(row),
                0 if row.get("src") == "manual" else 1,
                0 if _is_v2_relative_path(relative_path) else 1,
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
                path,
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
    updated["ok"] = int(updated["ok"]) + 1
    updated["score"] = round(int(updated["ok"]) * 100 / int(updated["use"]))
    updated["topic"] = topic
    updated["dir"] = direction

    if _is_v2_relative_path(relative_path):
        rows[row_number] = _cache_v2_row(
            thai=str(updated["th"]),
            pivot=str(updated["pivot"]),
            english=str(updated["en"]),
            topic=topic,
            direction=direction,
            source=str(updated.get("src", "aws")),
            score=int(updated["score"]),
            use=int(updated["use"]),
            ok=int(updated["ok"]),
            fail=int(updated["fail"]),
            alias=updated.get("alias"),
        )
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
    """Look up exact topic/direction first, then fall back within the direction."""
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


def get_exact(
    th_text: str,
    topic: str = "general",
    dir: str = "th2en",
) -> dict[str, Any] | None:
    """Look up only the exact Thai/topic/direction triple, without fallback."""
    if not isinstance(th_text, str) or not th_text.strip():
        return None
    try:
        requested_topic = normalize_topic(topic)
        requested_dir = normalize_dir(dir)
    except TranslationStoreError:
        return None
    candidates = _indexed_candidates(thai_text=th_text.strip(), direction=requested_dir)
    exact = [candidate for candidate in candidates if candidate[2] == requested_topic]
    selected = min(exact, key=lambda candidate: candidate[0], default=None)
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


def get_by_english_exact(
    en_text: str,
    topic: str = "general",
    dir: str = "en2th",
) -> dict[str, Any] | None:
    """Reverse-lookup only the requested topic and direction."""
    if not isinstance(en_text, str) or not en_text.strip():
        return None
    try:
        requested_topic = normalize_topic(topic)
        requested_dir = normalize_dir(dir)
    except TranslationStoreError:
        return None
    candidates = _indexed_candidates(
        english_key=_normalized_english_key(en_text), direction=requested_dir
    )
    exact = [candidate for candidate in candidates if candidate[2] == requested_topic]
    selected = min(exact, key=lambda candidate: candidate[0], default=None)
    if selected is None:
        return None
    return _touch_candidate(
        selected,
        requested_topic=requested_topic,
        requested_dir=requested_dir,
    )


def get_all_topics(th_text: str | None = None) -> list[Any]:
    """Return all database topics, or legacy per-term rows when a term is passed.

    The no-argument API is the global topic catalogue derived from records on
    disk; it does not consult or constrain itself to any registered list. The
    optional ``th_text`` spelling remains for read-only compatibility.
    """
    if th_text is None:
        topics: set[str] = set()
        for relative_path, path in _iter_cache_files():
            for row in _read_rows(path):
                try:
                    topics.add(_row_topic(row, relative_path))
                except TranslationStoreError:
                    continue
        return sorted(topics)
    if not isinstance(th_text, str) or not th_text.strip():
        return []
    thai = th_text.strip()
    selected: dict[tuple[str, str], tuple[tuple[int, int, str], dict[str, Any]]] = {}
    for relative_path, path in _iter_cache_files():
        for row in _read_rows(path):
            if row.get("th") != thai:
                continue
            record = _record_with_metrics(row, relative_path)
            key = (str(record["topic"]), str(record["dir"]))
            rank = (
                0 if record["approved"] else 1,
                -int(record["score"]),
                0 if _is_v2_relative_path(relative_path) else 1,
            )
            current = selected.get(key)
            if current is None or rank < current[0]:
                selected[key] = (rank, record)
    return [
        selected[key][1]
        for key in sorted(selected, key=lambda item: (item[0], item[1]))
    ]


def iter_indexed_records() -> Iterator[tuple[str, dict[str, Any]]]:
    """Yield one approved best row per ``(Thai, topic, direction)`` pair."""
    selected: dict[
        tuple[str, str, str], tuple[tuple[int, int, int, str], str, dict[str, Any]]
    ] = {}
    for relative_path, path in _iter_cache_files():
        for row in _read_rows(path):
            thai = row.get("th")
            if not isinstance(thai, str) or not thai or not _is_approved(row):
                continue
            topic = _row_topic(row, relative_path)
            direction = _row_dir(row)
            record = _record_with_metrics(row, relative_path)
            key = (thai, topic, direction)
            rank = (
                0 if row.get("src") == "manual" else 1,
                -int(record["score"]),
                0 if _is_v2_relative_path(relative_path) else 1,
                relative_path,
            )
            current = selected.get(key)
            if current is None or rank < current[0]:
                selected[key] = (rank, relative_path, record)
    for key in sorted(selected):
        _rank, relative_path, record = selected[key]
        yield relative_path, record


def _find_topic_record(
    thai: str,
    topic: str,
    direction: str = "th2en",
) -> tuple[str, Path, list[dict[str, Any]], int, dict[str, Any]] | None:
    """Find the best exact row; v1 rows are returned for comparison only."""
    direction_key = normalize_dir(direction)
    topic_key = normalize_topic(topic)
    matches: list[
        tuple[tuple[int, int, int, str, int], str, Path, list[dict[str, Any]], int, dict[str, Any]]
    ] = []
    for relative_path, path in _iter_cache_files():
        rows = _read_rows(path)
        for row_number, row in enumerate(rows):
            if (
                row.get("th") != thai
                or _row_topic(row, relative_path) != topic_key
                or _row_dir(row) != direction_key
            ):
                continue
            rank = (
                0 if _is_v2_relative_path(relative_path) else 1,
                0 if _is_approved(row) else 1,
                -_row_score(row),
                relative_path,
                row_number,
            )
            matches.append((rank, relative_path, path, rows, row_number, row))
    if not matches:
        return None
    _rank, relative_path, path, rows, row_number, row = min(matches, key=lambda item: item[0])
    return relative_path, path, rows, row_number, row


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
    """Filter and upsert one exact-schema v2 cache row.

    ``category`` and ``topic_file`` remain accepted for source compatibility,
    but all new writes use the deterministic ``{topic}.v2.jsonl`` filename.
    Legacy v1 rows are consulted for comparison/history and are never changed.
    """
    del category, topic_file
    if not all(isinstance(value, str) for value in (th, en, topic, src)):
        raise TranslationStoreError("invalid_record")
    thai = th.strip()
    english = en.strip()
    source = src.strip().casefold()
    topic_key = normalize_topic(topic)
    direction_key = normalize_dir(dir)
    if not thai or not english or not source or len(thai) > 20_000 or len(english) > 20_000:
        raise TranslationStoreError("invalid_record")

    try:
        input_score = int(score)
    except (TypeError, ValueError):
        raise TranslationStoreError("invalid_score") from None
    if isinstance(score, bool) or not 0 <= input_score <= 100:
        raise TranslationStoreError("invalid_score")

    if source == "manual":
        final_english = english
        final_score = 100
    else:
        if direction_key == "en2th":
            passed, reason, canonical_english = filter_english_to_th(
                english, thai, topic=topic_key, dir=direction_key
            )
        else:
            passed, reason, canonical_english = filter_translation(
                thai, english, topic=topic_key, dir=direction_key
            )
        if not passed:
            raise TranslationStoreError(f"translation_rejected:{reason}")
        final_english = canonical_english.strip()
        final_score = PASS_SCORE if source == "aws" else input_score
        if final_score < PASS_SCORE:
            raise TranslationStoreError("score_below_threshold")

    existing = _find_topic_record(thai, topic_key, direction_key)
    existing_relative = existing[0] if existing is not None else None
    existing_path = existing[1] if existing is not None else None
    existing_rows = existing[2] if existing is not None else []
    existing_position = existing[3] if existing is not None else None
    existing_row = existing[4] if existing is not None else None

    prior = _record_with_metrics(existing_row, existing_relative) if (
        existing_row is not None and existing_relative is not None
    ) else None
    preserve_manual = bool(
        prior
        and prior.get("src") == "manual"
        and source != "manual"
    )
    if preserve_manual and prior is not None:
        final_english = str(prior.get("en", final_english))
        final_score = int(prior.get("score", 100))
        stored_source = "manual"
    else:
        stored_source = source

    if prior is not None:
        use_count = int(prior["use"]) + 1
        ok_count = int(prior["ok"]) + 1
        fail_count = int(prior["fail"])
    else:
        use_count, ok_count, fail_count = _score_counts(final_score)
    final_score = round(ok_count * 100 / use_count) if use_count else 0

    alias_values = _alias_values(existing_row.get("alias") if existing_row else None)
    previous_english = str(existing_row.get("en", "")).strip() if existing_row else ""
    incoming_values = [previous_english]
    if preserve_manual and english.casefold() != final_english.casefold():
        incoming_values.append(english)
    alias_values = _alias_values(alias_values + incoming_values)
    alias_values = [value for value in alias_values if value.casefold() != final_english.casefold()]

    pivot = _unique_pivot_for_term(thai, topic_key, final_english)
    if prior is not None:
        old_pivot = existing_row.get("pivot") if existing_row else None
        if isinstance(old_pivot, str) and re.fullmatch(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*", old_pivot):
            pivot = old_pivot

    cache_row = _cache_v2_row(
        thai=thai,
        pivot=pivot,
        english=final_english,
        topic=topic_key,
        direction=direction_key,
        source=stored_source,
        score=final_score,
        use=use_count,
        ok=ok_count,
        fail=fail_count,
        alias=alias_values,
    )

    if existing_relative is not None and _is_v2_relative_path(existing_relative):
        target_relative = existing_relative
        target_path = existing_path
        rows = existing_rows
        if existing_position is None or target_path is None:
            raise TranslationStoreError("record_unavailable")
        rows[existing_position] = cache_row
    else:
        topic_relative = _topic_base_file(topic_key)
        target_path, target_relative = _next_topic_file(topic_relative)
        rows = _read_rows(target_path)
        duplicate_position = next((
            number for number, row in enumerate(rows)
            if row.get("pivot") == pivot
            and _row_topic(row, target_relative) == topic_key
            and _row_dir(row) == direction_key
        ), None)
        if duplicate_position is None:
            rows.append(cache_row)
        else:
            duplicate = _record_with_metrics(rows[duplicate_position], target_relative)
            alias_values = _alias_values(
                _alias_values(duplicate.get("alias"))
                + _alias_values(cache_row.get("alias"))
                + [str(duplicate.get("en", ""))]
            )
            alias_values = [value for value in alias_values if value.casefold() != final_english.casefold()]
            cache_row = _cache_v2_row(
                thai=thai,
                pivot=pivot,
                english=final_english,
                topic=topic_key,
                direction=direction_key,
                source=stored_source,
                score=final_score,
                use=int(duplicate["use"]) + 1,
                ok=int(duplicate["ok"]) + 1,
                fail=int(duplicate["fail"]),
                alias=alias_values,
            )
            rows[duplicate_position] = cache_row

    if target_path is None:
        raise TranslationStoreError("record_unavailable")
    _write_rows(target_path, rows)
    index = load_index()
    _index_set(index, thai, topic_key, target_relative, direction_key)
    save_index(index)
    return dict(cache_row)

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
    """Return line counts and capacity status for v2 and read-only v1 files."""
    data_dir = Path(DATA_DIR)
    if data_dir.is_symlink() or not data_dir.is_dir():
        return []
    try:
        files: list[dict[str, Any]] = []
        for relative_path, path in _iter_cache_files():
            line_count = _line_count(path)
            if line_count >= MAX_LINES_PER_FILE:
                status = "full"
            elif line_count >= MAX_LINES_PER_FILE - 100:
                status = "near_full"
            else:
                status = "ok"
            files.append({
                "path": relative_path,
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
