# -*- coding: utf-8 -*-
"""Filter dated raw translation logs into named, indexed topic JSONL files."""

from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path
from typing import Any

from tools import time_utils, translation_store
from tools.translation_filter import filter_english_to_th, filter_translation

LOG_DIR = translation_store.LOG_DIR
ARCHIVE_DIR = LOG_DIR / "archive"
LOG_FILE_RE = re.compile(r"^logs_(\d{4}-\d{2}-\d{2})\.jsonl$")
TOPIC_TARGETS = {
    "tech_pcx160": ("tech", "tech/tech_pcx160.jsonl"),
    "tech_honda": ("tech", "tech/tech_honda.jsonl"),
    "slang_thai": ("slang", "slang/slang_thai.jsonl"),
    "general_chat": ("general", "general/general_chat.jsonl"),
}
TOPICS = frozenset(TOPIC_TARGETS)


class LogFilterError(RuntimeError):
    """Safe error for reading or filtering raw translation logs."""


def _date_token(value: dt.date | dt.datetime | str | None) -> str:
    if value is None:
        parsed = dt.date.fromisoformat(time_utils.get_log_date())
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
            raise LogFilterError("invalid_log_date") from None
    else:
        raise LogFilterError("invalid_log_date")
    return parsed.isoformat()


def _raw_path(date: dt.date | dt.datetime | str | None) -> Path:
    token = _date_token(date)
    path = LOG_DIR / time_utils.get_log_filename(token)
    if LOG_DIR.is_symlink() or path.is_symlink():
        raise LogFilterError("log_path_rejected")
    try:
        path.resolve(strict=False).relative_to(LOG_DIR.resolve())
    except (OSError, RuntimeError, ValueError):
        raise LogFilterError("log_path_rejected") from None
    return path


def read_daily_log(
    date: dt.date | dt.datetime | str | None = None,
    *,
    limit: int = translation_store.MAX_DAILY_LOG_LINES,
) -> dict[str, Any]:
    """Read (never modify) a bounded number of raw JSONL lines for one date."""
    token = _date_token(date)
    try:
        bounded_limit = int(limit)
    except (TypeError, ValueError):
        raise LogFilterError("invalid_log_limit") from None
    if isinstance(limit, bool) or bounded_limit < 1 or bounded_limit > 5000:
        raise LogFilterError("invalid_log_limit")
    path = _raw_path(token)
    result: dict[str, Any] = {
        "date": token,
        "file": path.name,
        "lines": [],
        "total_lines": 0,
        "truncated": False,
        "error": None,
    }
    if not path.is_file():
        result["error"] = "log_missing"
        return result
    try:
        with path.open("r", encoding="utf-8", newline="") as stream:
            for line in stream:
                if not line.strip():
                    continue
                result["total_lines"] += 1
                if len(result["lines"]) < bounded_limit:
                    result["lines"].append(line.rstrip("\r\n"))
    except (OSError, UnicodeError):
        raise LogFilterError("log_read_failed") from None
    result["truncated"] = result["total_lines"] > len(result["lines"])
    return result


def daily_log_stats() -> list[dict[str, Any]]:
    """Return bounded-file line counts for active daily raw LOGs only."""
    if LOG_DIR.is_symlink() or not LOG_DIR.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    try:
        for path in sorted(LOG_DIR.iterdir(), key=lambda item: item.name):
            match = LOG_FILE_RE.fullmatch(path.name)
            if not match or path.is_symlink() or not path.is_file():
                continue
            token = match.group(1)
            try:
                dt.date.fromisoformat(token)
            except ValueError:
                continue
            with path.open("rb") as stream:
                line_count = sum(1 for _line in stream)
            if line_count >= translation_store.MAX_DAILY_LOG_LINES:
                status = "full"
            elif line_count >= translation_store.MAX_DAILY_LOG_LINES - 100:
                status = "near_full"
            else:
                status = "ok"
            rows.append({
                "path": path.name,
                "line_count": line_count,
                "limit": translation_store.MAX_DAILY_LOG_LINES,
                "remaining": max(0, translation_store.MAX_DAILY_LOG_LINES - line_count),
                "status": status,
            })
    except OSError:
        raise LogFilterError("log_read_failed") from None
    return rows


def append_raw_log(
    th_text: str,
    en_text_raw_from_aws: str,
    en_text_final: str,
    status: str,
    *,
    created_at: str | None = None,
    direction: str = "th_to_en",
) -> Path:
    """Append a daily raw-log row, optionally marking an English→Thai result."""
    logged_date: dt.date | None = None
    if created_at:
        token = created_at.strip() if isinstance(created_at, str) else ""
        try:
            logged_date = dt.date.fromisoformat(token)
        except (TypeError, ValueError):
            try:
                timestamp = dt.datetime.fromisoformat(token.replace("Z", "+00:00"))
                if timestamp.tzinfo is None:
                    timestamp = timestamp.replace(tzinfo=dt.timezone.utc)
                logged_date = timestamp.astimezone(dt.timezone.utc).date()
            except (TypeError, ValueError):
                logged_date = None

    state, separator, inline_reason = str(status or "").partition(":")
    state = state.strip().casefold()
    if state not in {"pass", "fail"}:
        state, inline_reason = "fail", "invalid_status"
        separator = ":"
    reason = inline_reason.strip() if separator else ""
    try:
        return translation_store.append_log(
            th_text,
            en_text_raw_from_aws,
            en_text_final,
            state,
            reason,
            date=logged_date,
            direction=direction,
        )
    except translation_store.TranslationStoreError as exc:
        raise LogFilterError(str(exc)) from None


def _text_field(row: dict[str, Any], names: tuple[str, ...]) -> str:
    for name in names:
        value = row.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def classify_topic(thai: str, english: str, *, metadata: dict[str, Any] | None = None) -> str:
    """Prefer an explicit record topic, then apply the established keyword rules."""
    if not isinstance(thai, str) or not isinstance(english, str):
        return "general_chat"
    if isinstance(metadata, dict):
        explicit_topic = metadata.get("topic")
        if isinstance(explicit_topic, str):
            try:
                normalized_topic = translation_store.normalize_topic(explicit_topic)
            except translation_store.TranslationStoreError:
                normalized_topic = ""
            if normalized_topic == "general":
                return "general_chat"
            if normalized_topic in TOPIC_TARGETS:
                return normalized_topic

    extra_english = ""
    if isinstance(metadata, dict):
        extra_english = _text_field(metadata, ("en_final", "en_fixed"))
    combined = f"{thai} {english} {extra_english}".casefold()
    pcx160_markers = ("pcx160", "k1zg", "ecu")
    has_specific_pcx160 = any(keyword in combined for keyword in pcx160_markers)
    generic_box = (
        thai.strip().casefold() == "กล่อง"
        and " ".join(f"{english} {extra_english}".strip().casefold().split()) == "box"
        and not has_specific_pcx160
    )

    # The more specific PCX160 rule comes before broad Honda and generic-tech
    # routing. ``กล่อง = box`` is a general dictionary meaning, not an ECU.
    if has_specific_pcx160 or ("กล่อง" in combined and not generic_box):
        return "tech_pcx160"
    if any(keyword in combined for keyword in ("honda", "pcx", "click")):
        return "tech_honda"
    if "ตัดรอบ" in combined:
        return "tech_pcx160"
    if any(keyword in combined for keyword in ("555", "ขำ", "จัดเลย")):
        return "slang_thai"
    return "general_chat"


def reclassify_indexed_topics() -> dict[str, int]:
    """Route stale approved tech rows to slang without deleting their old rows."""
    result = {"checked": 0, "moved": 0, "aliases": 0, "errors": 0}
    try:
        records = list(translation_store.iter_indexed_records())
        for relative_path, row in records:
            if Path(relative_path).parts[0] != "tech":
                continue
            thai = _text_field(row, ("th",))
            english = _text_field(row, ("en",))
            source_topic = str(row.get("topic") or "tech")
            classification_metadata = dict(row)
            classification_metadata.pop("topic", None)
            if (
                not thai
                or not english
                or source_topic.startswith("slang")
                or classify_topic(thai, english, metadata=classification_metadata) != "slang_thai"
            ):
                continue
            result["checked"] += 1
            source = row.get("src")
            source = source.strip().casefold() if isinstance(source, str) else "aws"
            if source not in {"manual", "aws"}:
                source = "aws"
            try:
                score = max(0, min(100, int(row.get("score", 80))))
            except (TypeError, ValueError):
                score = 80
            direction = translation_store.normalize_dir(str(row.get("dir", "th2en")))
            category, topic_file = TOPIC_TARGETS["slang_thai"]
            try:
                translation_store.save(
                    thai,
                    english,
                    "slang_thai",
                    source,
                    score,
                    category=category,
                    topic_file=topic_file,
                    dir=direction,
                )
                target_key = "slang_thai" if direction == "th2en" else "en2th::slang_thai"
                target_path = translation_store.load_index().get(thai, {}).get(target_key)
                if target_path is None:
                    result["errors"] += 1
                    continue
                if translation_store.mark_topic_alias(
                    thai,
                    source_topic,
                    target_path,
                    alias_text="ดูที่ slang",
                    direction=direction,
                ):
                    result["aliases"] += 1
                result["moved"] += 1
            except translation_store.TranslationStoreError:
                result["errors"] += 1
    except translation_store.TranslationStoreError:
        raise LogFilterError("topic_scan_failed") from None
    return result


def _count_reason(result: dict[str, Any], reason: str) -> None:
    reasons = result["reasons"]
    reasons[reason] = reasons.get(reason, 0) + 1


def filter_daily_log(
    date: dt.date | dt.datetime | str | None = None,
    *,
    emit: bool = True,
) -> dict[str, Any]:
    """Read a dated raw LOG line by line, save passing rows by topic, keep the LOG.

    Failed or malformed rows remain only in the dated raw LOG. This function
    never moves, truncates, or deletes a daily LOG, including old-date files.
    """
    token = _date_token(date)
    raw_path = _raw_path(token)
    result: dict[str, Any] = {
        "date": token,
        "file": raw_path.name,
        "log_dib": 0,
        "moved_pass": 0,
        "moved_fail": 0,
        "save_failures": 0,
        "complete": False,
        "counts_complete": False,
        "raw_retained": False,
        "raw_bytes": 0,
        "topic_counts": {topic: 0 for topic in TOPICS},
        "reasons": {},
    }
    if not raw_path.is_file():
        result["error"] = "log_missing"
        if emit:
            print(f"ไม่พบไฟล์ LOG {raw_path.name}")
        return result

    try:
        result["raw_bytes"] = raw_path.stat().st_size
        with raw_path.open("r", encoding="utf-8") as stream:
            for line in stream:
                if not line.strip():
                    continue
                result["log_dib"] += 1
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    result["moved_fail"] += 1
                    _count_reason(result, "invalid_json")
                    continue
                if not isinstance(row, dict):
                    result["moved_fail"] += 1
                    _count_reason(result, "invalid_record")
                    continue

                thai = _text_field(row, ("th", "th_text", "source_text"))
                english = _text_field(row, (
                    "en_raw", "en_text_raw_from_aws", "en", "aws_translation", "translated_text",
                    "translatedText", "en_text", "en_final", "en_fixed",
                ))
                if not thai or not english:
                    result["moved_fail"] += 1
                    _count_reason(result, "missing_translation")
                    continue

                direction = str(row.get("direction", row.get("dir", "th_to_en"))).strip().casefold()
                try:
                    direction_key = translation_store.normalize_dir(direction)
                except translation_store.TranslationStoreError:
                    direction_key = ""
                topic = classify_topic(thai, english, metadata=row)
                try:
                    topic_key = translation_store.normalize_topic(topic)
                except translation_store.TranslationStoreError:
                    topic_key = ""
                if direction_key == "en2th":
                    passed, reason, fixed_english = filter_english_to_th(
                        english,
                        thai,
                        topic=topic_key,
                        dir=direction_key,
                    )
                elif direction_key == "th2en":
                    passed, reason, fixed_english = filter_translation(
                        thai,
                        english,
                        topic=topic_key,
                        dir=direction_key,
                    )
                else:
                    passed, reason, fixed_english = False, "invalid_direction", english
                if not passed:
                    result["moved_fail"] += 1
                    _count_reason(result, reason)
                    continue

                category, topic_file = TOPIC_TARGETS[topic]
                source = row.get("src") or row.get("source") or "aws"
                source = source.strip().casefold() if isinstance(source, str) else "aws"
                try:
                    translation_store.save(
                        thai,
                        fixed_english,
                        topic_key,
                        source,
                        80,
                        category=category,
                        topic_file=topic_file,
                        dir=direction_key,
                    )
                except translation_store.TranslationStoreError as exc:
                    result["save_failures"] += 1
                    _count_reason(result, str(exc))
                    continue
                result["moved_pass"] += 1
                result["topic_counts"][topic] += 1
    except (OSError, UnicodeError):
        result["error"] = "log_read_failed"
        result["raw_retained"] = raw_path.is_file()
        if emit:
            print("คัดกรองไม่ครบ ห้ามลบ — LOG วันเดิมยังอยู่")
        return result

    counts_complete = result["moved_pass"] + result["moved_fail"] == result["log_dib"]
    result["counts_complete"] = counts_complete
    result["complete"] = counts_complete and result["save_failures"] == 0
    result["raw_retained"] = raw_path.is_file()
    if not result["complete"]:
        result.setdefault("error", "topic_save_incomplete")
        if emit:
            print("คัดกรองไม่ครบ ห้ามลบ — LOG วันเดิมยังอยู่")
    elif emit:
        print(
            f"คัดกรอง {raw_path.name} เสร็จ: pass {result['moved_pass']}, "
            f"fail {result['moved_fail']}; บันทึกผลผ่านลงไฟล์เรื่องแล้ว "
            "และคง LOG วันเดิมไว้"
        )
    return result


def archive_stats() -> dict[str, int]:
    """Report legacy archive files and their size without following symlinks."""
    if ARCHIVE_DIR.is_symlink() or not ARCHIVE_DIR.is_dir():
        return {"archive_files": 0, "archive_bytes": 0}
    total_bytes = 0
    count = 0
    try:
        for path in ARCHIVE_DIR.iterdir():
            if not LOG_FILE_RE.fullmatch(path.name) or path.is_symlink() or not path.is_file():
                continue
            count += 1
            total_bytes += path.stat().st_size
    except OSError:
        raise LogFilterError("archive_unavailable") from None
    return {"archive_files": count, "archive_bytes": total_bytes}
