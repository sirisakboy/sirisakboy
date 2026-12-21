# -*- coding: utf-8 -*-
"""Run old raw-log filtering once at the beginning of each RCMB process session."""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from typing import Any

from tools import dropbox_sync, log_filter, time_utils, translation_store

_LOG_NAME_RE = re.compile(r"^logs_(\d{4}-\d{2}-\d{2})\.jsonl$")
_SESSION_STARTED = False
_LAST_EXPIRED_ARCHIVE_BYTES = 0
_LAST_EXPIRED_ARCHIVE_FILES = 0


def cleanup_expired_archives(*, now: float | None = None) -> dict[str, int]:
    """Compatibility no-op: dated raw LOGs and their legacy archives are retained."""
    del now  # Retention is intentionally disabled: old-day LOGs must never be deleted.
    global _LAST_EXPIRED_ARCHIVE_BYTES, _LAST_EXPIRED_ARCHIVE_FILES
    _LAST_EXPIRED_ARCHIVE_BYTES = 0
    _LAST_EXPIRED_ARCHIVE_FILES = 0
    return {"deleted_bytes": 0, "deleted_files": 0}


def _old_raw_log_dates(today: dt.date) -> list[str]:
    log_dir = log_filter.LOG_DIR
    if log_dir.is_symlink() or not log_dir.is_dir():
        return []
    dates: list[str] = []
    try:
        for path in log_dir.iterdir():
            match = _LOG_NAME_RE.fullmatch(path.name)
            if not match or path.is_symlink() or not path.is_file():
                continue
            token = match.group(1)
            try:
                parsed = dt.date.fromisoformat(token)
            except ValueError:
                continue
            if parsed < today:
                dates.append(token)
    except OSError:
        return []
    return sorted(dates)


def _format_summary(result: dict[str, Any]) -> str:
    if result.get("complete"):
        return (
            f"คัดกรอง {result.get('file', 'LOG')} เสร็จ: "
            f"pass {result.get('moved_pass', 0)}, fail {result.get('moved_fail', 0)}; "
            "บันทึกเฉพาะผลผ่านลงไฟล์เรื่อง และคง LOG วันเดิมไว้"
        )
    return "คัดกรองไม่ครบ ห้ามลบ — LOG วันเดิมยังอยู่"


def _sync_dropbox_snapshot(*, is_process_start: bool) -> tuple[dict[str, Any], str]:
    """Back up approved cache once per process; cloud failures stay optional."""
    if not is_process_start:
        return {"status": "skipped", "reason": "already_started"}, ""
    try:
        result = dropbox_sync.sync_cache_snapshot()
    except Exception:  # noqa: BLE001 — Dropbox must never prevent local startup
        result = {"status": "failed", "reason": "sync_failed"}
    if not isinstance(result, dict):
        result = {"status": "failed", "reason": "sync_failed"}
    try:
        summary = dropbox_sync.format_sync_result(result)
    except Exception:  # noqa: BLE001 — malformed status text must not block startup
        result = {"status": "failed", "reason": "sync_failed"}
        summary = "สำรอง translation cache ไป Dropbox ไม่สำเร็จ; ข้อมูลในเครื่องยังอยู่ครบ"
    return result, summary


def on_session_start(*, force: bool = False, emit: bool = True) -> dict[str, Any]:
    """Filter old daily logs once per session while keeping every source LOG intact.

    ``force=True`` is used by the explicit ``session-start`` command to rescan
    after the automatic startup pass. The optional ``emit`` flag lets the CLI
    command display the returned message exactly once.
    """
    global _SESSION_STARTED
    is_process_start = not _SESSION_STARTED
    if _SESSION_STARTED and not force:
        return {
            "skipped": True,
            "files_processed": 0,
            "results": [],
            "message": "",
            "dropbox_sync": {"status": "skipped", "reason": "already_started"},
            "expired_archive_deleted_bytes": _LAST_EXPIRED_ARCHIVE_BYTES,
            "expired_archive_deleted_files": _LAST_EXPIRED_ARCHIVE_FILES,
        }

    _SESSION_STARTED = True
    cleanup_result = cleanup_expired_archives()
    topic_migration: dict[str, int | bool] = {
        "files_scanned": 0,
        "files_updated": 0,
        "records_updated": 0,
        "index_pairs": 0,
        "index_updated": False,
    }
    topic_reclassification = {"checked": 0, "moved": 0, "aliases": 0, "errors": 0}
    try:
        topic_migration = translation_store.migrate_topics()
    except translation_store.TranslationStoreError:
        topic_migration["errors"] = 1
    try:
        topic_reclassification = log_filter.reclassify_indexed_topics()
    except log_filter.LogFilterError:
        topic_reclassification["errors"] = 1
    utc_today = dt.date.fromisoformat(time_utils.get_log_date())
    dates = _old_raw_log_dates(utc_today)
    results: list[dict[str, Any]] = []
    topic_message = ""
    if topic_reclassification["moved"]:
        topic_message = (
            f"จัดหมวดคู่แปลเดิม {topic_reclassification['moved']} รายการ"
            f"; เพิ่ม alias {topic_reclassification['aliases']} รายการ"
        )
    elif topic_reclassification["errors"]:
        topic_message = "จัดหมวดคู่แปลเดิมไม่สำเร็จ; จะลองใหม่ในครั้งถัดไป"
    migration_message = ""
    if topic_migration.get("records_updated") or topic_migration.get("index_updated"):
        migration_message = (
            f"เติม topic ให้คู่แปล {topic_migration.get('records_updated', 0)} รายการ; "
            f"index ใช้คู่ (th, topic) รวม {topic_migration.get('index_pairs', 0)} รายการ"
        )
    elif topic_migration.get("errors"):
        migration_message = "อัปเดต topic/index ไม่สำเร็จ; จะลองใหม่ในครั้งถัดไป"
    if not dates:
        sync_result, sync_message = _sync_dropbox_snapshot(is_process_start=is_process_start)
        messages = [part for part in (migration_message, topic_message) if part]
        messages.append("ไม่มี LOG เก่าค้าง เริ่มงานได้เลย")
        if sync_message:
            messages.append(sync_message)
        message = "\n".join(messages)
        if emit:
            print(message)
        return {
            "skipped": False,
            "files_processed": 0,
            "results": results,
            "message": message,
            "dropbox_sync": sync_result,
            "topic_migration": topic_migration,
            "topic_reclassification": topic_reclassification,
            "expired_archive_deleted_bytes": cleanup_result["deleted_bytes"],
            "expired_archive_deleted_files": cleanup_result["deleted_files"],
        }

    if migration_message and emit:
        print(migration_message)
    if topic_message and emit:
        print(topic_message)
    for token in dates:
        try:
            result = log_filter.filter_daily_log(token, emit=False)
        except Exception:  # noqa: BLE001 - keep the raw source log if any step fails
            result = {
                "date": token,
                "file": f"logs_{token}.jsonl",
                "log_dib": 0,
                "moved_pass": 0,
                "moved_fail": 0,
                "complete": False,
                "archived": False,
                "error": "filter_failed",
            }
        results.append(result)
        message = _format_summary(result)
        if emit:
            print(message)

    sync_result, sync_message = _sync_dropbox_snapshot(is_process_start=is_process_start)
    summaries = [_format_summary(result) for result in results]
    if topic_message:
        summaries.insert(0, topic_message)
    if migration_message:
        summaries.insert(0, migration_message)
    if sync_message:
        summaries.append(sync_message)
        if emit:
            print(sync_message)
    message = "\n".join(summaries)
    return {
        "skipped": False,
        "files_processed": len(results),
        "results": results,
        "message": message,
        "dropbox_sync": sync_result,
        "topic_migration": topic_migration,
        "topic_reclassification": topic_reclassification,
        "expired_archive_deleted_bytes": cleanup_result["deleted_bytes"],
        "expired_archive_deleted_files": cleanup_result["deleted_files"],
    }


def archive_stats() -> dict[str, int]:
    """Return legacy archive size; old LOG files are no longer expired or deleted."""
    result = log_filter.archive_stats()
    result["expired_deleted_bytes"] = _LAST_EXPIRED_ARCHIVE_BYTES
    result["expired_deleted_files"] = _LAST_EXPIRED_ARCHIVE_FILES
    return result
