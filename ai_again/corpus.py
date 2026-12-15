# -*- coding: utf-8 -*-
"""
corpus.py — คลังข้อมูลดิบ (Corpus / Knowledge Vault)
=====================================================
ช่วง "สร้างฐานข้อมูล" สิ่งที่พี่บอยมีจริงคือ **ไฟล์ดิบ** — โน้ตเก่า คู่มือ PDF
ประวัติงานซ่อม รูปอะไหล่ รายการราคา ไฟล์พวกนี้ยังไม่ใช่ "ความรู้" ที่ AI ตอบได้
ต้องผ่านการอ่าน → แตกเป็นเรื่อง → ให้เจ้าของตรวจ

โมดูลนี้ทำ 3 อย่าง:
1. scan_directory()   สำรวจว่ามีไฟล์อะไรบ้าง แยก "อ่านได้ทันที" / "ต้องแปลงก่อน"
2. ingest_batch()     อ่านทีละชุด บันทึกทุกไฟล์ที่อ่านแล้วลง manifest
                      (อ่านซ้ำไม่ทำซ้ำ, ไฟล์ไหนพังก็ไม่ทำให้ทั้งชุดหยุด)
3. status()           สรุปว่าฐานข้อมูลโตแค่ไหน อะไรยังค้าง

ทำไมต้องมี manifest: ในอีก 6 เดือนพี่บอยจะจำไม่ได้ว่าอ่านไฟล์ไหนไปแล้ว
manifest เก็บ sha256 ของไฟล์ → รู้ทันทีว่าไฟล์ไหนเปลี่ยน ไฟล์ไหนซ้ำ ไฟล์ไหนยังไม่เคยอ่าน

ใช้ stdlib ล้วน รองรับ .txt .md .text .log .csv (อ่านได้ตอนนี้)
ไฟล์อื่น (PDF/DOCX/รูป) → บอกตรง ๆ ว่าต้องแปลงก่อน ห้ามเดาเนื้อหา
"""

from __future__ import annotations

import hashlib
import os

import config as C
import ingester
import learner
import storage

MANIFEST_NAME = "corpus_manifest.json"

import codescan

# ชนิดที่อ่านได้ = เอกสาร + โค้ดทุกชนิด (เว็บ/แอพ/มือถือ)
READABLE_EXT = (
    ".txt", ".md", ".markdown", ".text", ".log", ".csv", ".tsv",
) + codescan.CODE_EXT
SKIP_DIRS = codescan.SKIP_DIRS
SKIP_FILES = codescan.SKIP_FILES

# ชนิดที่พบบ่อยแต่ยังอ่านตรงไม่ได้ (บอกวิธีแปลงให้)
NEEDS_CONVERSION = {
    ".pdf": "PDF — แปลงเป็น .txt ก่อน (เช่น `pdftotext file.pdf file.txt` ใน Termux: pkg install poppler)",
    ".docx": "Word — เปิดแล้ว Save As เป็น .txt หรือ .md",
    ".doc": "Word รุ่นเก่า — เปิดแล้ว Save As เป็น .txt",
    ".xlsx": "Excel — Save As เป็น .csv",
    ".xls": "Excel รุ่นเก่า — Save As เป็น .csv",
    ".jpg": "รูปภาพ — ยังอ่านข้อความในรูปไม่ได้ (ต้องต่อ OCR ก่อน)",
    ".jpeg": "รูปภาพ — ยังอ่านข้อความในรูปไม่ได้ (ต้องต่อ OCR ก่อน)",
    ".png": "รูปภาพ — ยังอ่านข้อความในรูปไม่ได้ (ต้องต่อ OCR ก่อน)",
    ".mp3": "เสียง — ต้องถอดเสียงเป็นข้อความก่อน",
    ".m4a": "เสียง — ต้องถอดเสียงเป็นข้อความก่อน",
    ".wav": "เสียง — ต้องถอดเสียงเป็นข้อความก่อน",
}

MAX_BYTES = 2 * 1024 * 1024  # เท่ากับ ingester


# ==============================================================
# 1) manifest — ทะเบียนไฟล์ที่เคยอ่าน
# ==============================================================
def _manifest_path() -> str:
    return os.path.join(C.MEMORY_DIR, MANIFEST_NAME)


def load_manifest() -> dict:
    """อ่านทะเบียนไฟล์ (สร้างใหม่ถ้ายังไม่มี)"""
    path = _manifest_path()
    try:
        import json

        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and isinstance(data.get("files"), list):
            return data
    except (OSError, ValueError):
        pass
    return {"version": 1, "created": C.stamp(), "updated": C.stamp(), "files": []}


def save_manifest(manifest: dict) -> None:
    """บันทึกทะเบียนแบบ atomic"""
    manifest["updated"] = C.stamp()
    storage.save_json(_manifest_path(), manifest)


def file_fingerprint(path: str) -> str:
    """
    คำนวณ sha256 ของเนื้อหาไฟล์ (อ่านทีละก้อน ไม่กิน RAM)
    ใช้ตรวจว่าไฟล์เปลี่ยนไหมโดยไม่ต้องอ่านทั้งไฟล์ซ้ำ
    """
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


def find_in_manifest(manifest: dict, path: str) -> dict | None:
    target = os.path.abspath(path)
    for entry in manifest["files"]:
        if entry.get("path") == target:
            return entry
    return None


# ==============================================================
# 2) สำรวจโฟลเดอร์ (ยังไม่อ่าน)
# ==============================================================
def is_dot_config(name: str) -> bool:
    """ไฟล์ตั้งค่าที่ขึ้นต้นด้วยจุด (.env.example, .gitignore) — ควรอ่าน"""
    return name.lower() in (".env.example", ".dev.vars.example", ".gitignore",
                            ".gitattributes", ".nvmrc", ".editorconfig")


def scan_directory(directory: str, recursive: bool = True) -> dict:
    """
    สำรวจโฟลเดอร์ว่ามีอะไร
    คืน {"readable": [...], "needs_conversion": [...], "skipped": [...], "total_bytes": n}
    """
    directory = os.path.expanduser(str(directory or "").strip().strip("'\""))
    if not directory:
        return {"ok": False, "error": "ยังไม่ได้บอกโฟลเดอร์ครับ"}
    if not os.path.isdir(directory):
        return {"ok": False, "error": f"ไม่พบโฟลเดอร์: {directory}"}

    readable: list[dict] = []
    needs_conversion: list[dict] = []
    skipped: list[dict] = []
    total_bytes = 0

    walker = os.walk(directory) if recursive else [(directory, [], os.listdir(directory))]
    for root, dirs, files in walker:
        # ข้ามโฟลเดอร์ซ่อน/ขยะ
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS)
        for name in sorted(files):
            if name.startswith(".") and not is_dot_config(name):
                continue
            if name in SKIP_FILES:
                continue
            path = os.path.join(root, name)
            if not os.path.isfile(path):
                continue
            ext = os.path.splitext(name)[1].lower()
            try:
                size = os.path.getsize(path)
            except OSError:
                size = 0
            entry = {"path": path, "name": name, "ext": ext, "size": size}

            if ext in READABLE_EXT and size <= MAX_BYTES:
                readable.append(entry)
                total_bytes += size
            elif ext in READABLE_EXT:
                entry["reason"] = f"ใหญ่เกิน {MAX_BYTES // 1024} KB"
                skipped.append(entry)
            elif ext in NEEDS_CONVERSION:
                entry["reason"] = NEEDS_CONVERSION[ext]
                needs_conversion.append(entry)
            else:
                entry["reason"] = "ชนิดไฟล์นี้ยังไม่รองรับ"
                skipped.append(entry)

    return {
        "ok": True,
        "directory": directory,
        "readable": readable,
        "needs_conversion": needs_conversion,
        "skipped": skipped,
        "total_bytes": total_bytes,
    }


# ==============================================================
# 3) อ่านทีละชุด (batch ingest)
# ==============================================================
def ingest_batch(
    db: dict,
    directory: str,
    source: str = "file",
    force: bool = False,
    limit: int = 50,
) -> dict:
    """
    อ่านทุกไฟล์ที่อ่านได้ในโฟลเดอร์ → เก็บเป็นความรู้
    - ไฟล์ที่เคยอ่านแล้วและไม่เปลี่ยน → ข้าม (ประหยัดเวลา)
    - force=True → อ่านซ้ำทั้งหมด
    - limit   → จำกัดจำนวนไฟล์ต่อรอบ (กันมือถือค้าง)
    คืนสรุปผลละเอียด
    """
    scan = scan_directory(directory)
    if not scan.get("ok"):
        return {"ok": False, "error": scan.get("error", "สแกนไม่สำเร็จ")}

    manifest = load_manifest()
    files = scan["readable"][: max(1, limit)]

    learned_files: list[dict] = []
    failed: list[dict] = []
    unchanged = 0
    total_items = 0
    total_skipped_chunks = 0

    for entry in files:
        path = entry["path"]
        try:
            fingerprint = file_fingerprint(path)
        except OSError as exc:
            failed.append({"name": entry["name"], "error": f"อ่านไฟล์ไม่ได้: {exc}"})
            continue

        known = find_in_manifest(manifest, path)
        if known and known.get("sha256") == fingerprint and not force:
            unchanged += 1
            continue

        result = ingester.learn_from_file(db, path, source=source, autosave=False)
        if not result.get("ok"):
            failed.append({"name": entry["name"], "error": result.get("error", "อ่านไม่ได้")})
            continue

        saved = result.get("saved", [])
        total_items += len(saved)
        total_skipped_chunks += result.get("skipped", 0)
        learned_files.append(
            {
                "name": entry["name"],
                "path": path,
                "items": len(saved),
                "topics": [i["topic"] for i in saved[:5]],
            }
        )

        record = {
            "path": os.path.abspath(path),
            "name": entry["name"],
            "sha256": fingerprint,
            "bytes": entry["size"],
            "items": len(saved),
            "source": source,
            "read_at": C.stamp(),
        }
        if known:
            known.update(record)
        else:
            manifest["files"].append(record)

    if total_items:
        storage.save_knowledge(db["knowledge"])
    save_manifest(manifest)

    return {
        "ok": True,
        "directory": scan["directory"],
        "files_read": len(learned_files),
        "items_learned": total_items,
        "unchanged": unchanged,
        "failed": failed,
        "skipped_chunks": total_skipped_chunks,
        "learned": learned_files,
        "needs_conversion": scan["needs_conversion"],
        "not_readable": scan["skipped"],
        "manifest_count": len(manifest["files"]),
    }


# ==============================================================
# 4) สรุปสถานะฐานข้อมูล
# ==============================================================
def status(db: dict) -> dict:
    """สรุปว่าฐานข้อมูลโตแค่ไหน (ใช้ใน /คลัง และ /status)"""
    manifest = load_manifest()
    items = db["knowledge"].get("items", [])
    skills = db["skills"].get("items", [])

    by_source: dict[str, int] = {}
    for item in items:
        key = item.get("source", "manual")
        by_source[key] = by_source.get(key, 0) + 1

    low_confidence = [i for i in items if int(i.get("confidence", 0)) < 80]
    never_used = [i for i in items if int(i.get("hits", 0)) == 0]

    return {
        "files_ingested": len(manifest["files"]),
        "items": len(items),
        "skills": len(skills),
        "by_source": by_source,
        "low_confidence": len(low_confidence),
        "never_used": len(never_used),
        "last_file_read": max(
            (f.get("read_at", "") for f in manifest["files"]), default=""
        ),
    }


def review_queue(db: dict, limit: int = 15) -> list[dict]:
    """
    รายการที่ "ควรตรวจ" — ความรู้ที่ความมั่นใจต่ำ หรือยังไม่เคยถูกใช้เลย
    (ช่วงสร้างฐานข้อมูล สิ่งสำคัญคือคุณภาพ ไม่ใช่จำนวน)
    """
    items = list(db["knowledge"].get("items", []))
    suspicious = [
        i for i in items
        if int(i.get("confidence", 0)) < 80 or len(str(i.get("answer", ""))) < 20
    ]
    suspicious.sort(key=lambda i: (int(i.get("confidence", 0)), str(i.get("time", ""))))
    return suspicious[:limit]
