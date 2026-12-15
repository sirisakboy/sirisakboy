# -*- coding: utf-8 -*-
"""
maintenance.py — ล้างเฉพาะไฟล์ชั่วคราวที่ AI Again สร้างเอง
=============================================================
ไม่เรียก rm/rmtree และไม่รับ path จากผู้ใช้:
- เฉพาะชื่อ .tmp ที่โมดูล AI Again ใช้เขียน JSON แบบ atomic
- เฉพาะ .osiris-*.tmp ในโฟลเดอร์ cache ที่ตั้งค่าไว้
- เฉพาะ .pyc ใน __pycache__ ของ AI Again
- เฉพาะไฟล์ปกติ ไม่ตาม symlink, ไม่ลบโฟลเดอร์, .bak หรือ .broken-*
- ต้องเก่ากว่าอย่างน้อยหนึ่งชั่วโมง เพื่อไม่แตะไฟล์ที่กำลังเขียน
"""

from __future__ import annotations

import os
import re
import stat
import time

import config as C

MANUAL_MIN_AGE_SECONDS = 60 * 60
STARTUP_MIN_AGE_SECONDS = 24 * 60 * 60

# Exact atomic temp names used under AI_AGAIN_MEMORY. Deliberately not a broad *.tmp glob.
_MEMORY_TEMP_NAMES = frozenset({
    "memory.json.tmp",
    "knowledge.json.tmp",
    "skills.json.tmp",
    "user.json.tmp",
    "isan.json.tmp",
    "corpus_manifest.json.tmp",
    "fix_cases.json.tmp",
    "sync_queue.json.tmp",
    "shell_history.json.tmp",
})
_OSIRIS_TEMP_NAME = re.compile(r"\.osiris-[A-Za-z0-9_-]{1,64}\.tmp\Z")


def _minimum_age(value: object) -> int:
    """Never permit this cleaner to touch a temp file newer than one hour."""
    try:
        requested = int(float(value))
    except (TypeError, ValueError, OverflowError):
        requested = MANUAL_MIN_AGE_SECONDS
    return max(MANUAL_MIN_AGE_SECONDS, requested)


def _osiris_cache_dir() -> str | None:
    """Use the configured OSIRIS cache location without duplicating its env parsing."""
    try:
        import osiris

        return os.path.dirname(os.path.abspath(os.fspath(osiris.OSIRIS_CACHE_PATH)))
    except (ImportError, OSError, TypeError, ValueError):
        return None


def _directory_specs() -> list[tuple[str, str]]:
    specs = [
        (os.path.abspath(os.path.expanduser(C.MEMORY_DIR)), "AI Again JSON temp"),
        (os.path.join(os.path.abspath(C.BASE_DIR), "__pycache__"), "Python bytecode"),
    ]
    cache_dir = _osiris_cache_dir()
    if cache_dir:
        specs.append((cache_dir, "OSIRIS atomic temp"))
    return list(dict.fromkeys(specs))


def _matches_name(category: str, name: str) -> bool:
    if category == "AI Again JSON temp":
        return name in _MEMORY_TEMP_NAMES
    if category == "OSIRIS atomic temp":
        return _OSIRIS_TEMP_NAME.fullmatch(name) is not None
    if category == "Python bytecode":
        return name.endswith(".pyc") and name != ".pyc"
    return False


def _safe_directory(directory: str) -> bool:
    """Do not scan a missing directory, a symlink, root, or a non-directory."""
    normalized = os.path.abspath(directory)
    if normalized == os.path.abspath(os.sep):
        return False
    try:
        info = os.lstat(normalized)
    except OSError:
        return False
    return stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode)


def _inspect(directory: str, category: str, name: str, cutoff: float, now: float) -> dict | None:
    if not _matches_name(category, name) or not _safe_directory(directory):
        return None
    path = os.path.join(directory, name)
    try:
        info = os.lstat(path)
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode):
        return None
    # Avoid unlinking a hard-linked file that may also be referenced elsewhere.
    if getattr(info, "st_nlink", 1) != 1:
        return None
    if hasattr(os, "getuid") and getattr(info, "st_uid", os.getuid()) != os.getuid():
        return None
    age_seconds = now - info.st_mtime
    if age_seconds < 0 or info.st_mtime > cutoff:
        return None
    return {
        "name": name,
        "category": category,
        "size_bytes": int(info.st_size),
        "age_seconds": int(age_seconds),
        "_path": path,
        "_directory": directory,
        "_device": int(info.st_dev),
        "_inode": int(info.st_ino),
    }


def _scan(min_age_seconds: object = MANUAL_MIN_AGE_SECONDS, now: float | None = None) -> tuple[list[dict], int]:
    minimum_age = _minimum_age(min_age_seconds)
    current = time.time() if now is None else float(now)
    cutoff = current - minimum_age
    found: dict[str, dict] = {}

    for directory, category in _directory_specs():
        if not _safe_directory(directory):
            continue
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    candidate = _inspect(directory, category, entry.name, cutoff, current)
                    if candidate is not None:
                        found[candidate["_path"]] = candidate
        except OSError:
            continue

    items = sorted(found.values(), key=lambda item: (item["category"], item["name"]))
    return items, minimum_age


def list_stale_artifacts(
    min_age_seconds: object = MANUAL_MIN_AGE_SECONDS,
    now: float | None = None,
) -> dict:
    """Preview eligible stale generated files. Does not change the filesystem."""
    items, minimum_age = _scan(min_age_seconds=min_age_seconds, now=now)
    return {
        "items": [
            {key: item[key] for key in ("name", "category", "size_bytes", "age_seconds")}
            for item in items
        ],
        "count": len(items),
        "total_bytes": sum(item["size_bytes"] for item in items),
        "min_age_seconds": minimum_age,
    }


def cleanup_stale_artifacts(
    min_age_seconds: object = STARTUP_MIN_AGE_SECONDS,
    now: float | None = None,
) -> dict:
    """Unlink only revalidated stale files from the strict generated-file allowlist."""
    items, minimum_age = _scan(min_age_seconds=min_age_seconds, now=now)
    current = time.time() if now is None else float(now)
    cutoff = current - minimum_age
    removed: list[dict] = []
    skipped = 0

    for item in items:
        # Re-check type, age, owner, and inode immediately before unlinking.
        fresh = _inspect(item["_directory"], item["category"], item["name"], cutoff, current)
        if fresh is None or (fresh["_device"], fresh["_inode"]) != (item["_device"], item["_inode"]):
            skipped += 1
            continue
        try:
            os.unlink(fresh["_path"])
        except OSError:
            skipped += 1
            continue
        removed.append({
            key: fresh[key] for key in ("name", "category", "size_bytes", "age_seconds")
        })

    return {
        "removed": removed,
        "removed_count": len(removed),
        "removed_bytes": sum(item["size_bytes"] for item in removed),
        "skipped_count": skipped,
        "min_age_seconds": minimum_age,
    }


def format_size(size_bytes: int) -> str:
    value = max(0, int(size_bytes))
    if value < 1024:
        return f"{value} B"
    if value < 1024 * 1024:
        return f"{value / 1024:.1f} KB"
    return f"{value / (1024 * 1024):.1f} MB"


def format_age(age_seconds: int) -> str:
    hours = max(0, int(age_seconds)) // 3600
    if hours < 24:
        return f"{hours} ชม."
    days, remainder = divmod(hours, 24)
    return f"{days} วัน {remainder} ชม." if remainder else f"{days} วัน"


def preview_text() -> str:
    """Thai-language dry-run report for the /cleanup command."""
    report = list_stale_artifacts()
    minimum_hours = report["min_age_seconds"] // 3600
    if not report["items"]:
        return (
            f"🧹 ไม่พบไฟล์ชั่วคราวที่ AI Again สร้างและเก่ากว่า {minimum_hours} ชั่วโมงครับพี่\n"
            "   คำสั่งนี้ไม่แตะ knowledge, skills, chat memory, OSIRIS cache, .bak หรือ .broken-*"
        )

    lines = [
        f"🧹 ตรวจพบไฟล์ชั่วคราวของ AI Again {report['count']} ไฟล์ "
        f"({format_size(report['total_bytes'])}, เก่ากว่า {minimum_hours} ชม.)",
    ]
    for item in report["items"][:20]:
        lines.append(
            f"   • {item['name']} — {format_size(item['size_bytes'])} — เก่า {format_age(item['age_seconds'])}"
        )
    if report["count"] > 20:
        lines.append(f"   • และอีก {report['count'] - 20} ไฟล์")
    lines.extend([
        "   พิมพ์ /cleanup ยืนยัน เพื่อลบเฉพาะไฟล์ชั่วคราวที่แสดงข้างต้นครับ",
        "   ไม่แตะ knowledge, skills, chat memory, OSIRIS cache, .bak หรือ .broken-*",
    ])
    return "\n".join(lines)
