# -*- coding: utf-8 -*-
"""
isan.py — คลังเรียนรู้คำและวลีภาษาอีสานจากเจ้าของ
====================================================

เก็บเฉพาะคำแปล/บริบทที่เจ้าของสอนเอง ไม่มีพจนานุกรมตั้งต้นและไม่เดาคำแปล
การค้นหาใช้ข้อความตรงตัวหลังจัด Unicode/ช่องว่าง ไม่ใช้ fuzzy matching
เพื่อไม่ให้คำที่สะกดหรือมีวรรณยุกต์ต่างกันถูกจับเป็นคำเดียวกันโดยพลการ

ข้อมูลอยู่ใน memory/isan.json แยกจาก knowledge.json และไม่ถูกส่งซิงค์ขึ้นคลาวด์
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from typing import Any

import config as C
import storage

SCHEMA_VERSION = 1


class IsanDataError(RuntimeError):
    """ข้อมูลคลังภาษาอีสานเสียหรือไม่ตรง schema — ห้ามเขียนทับอัตโนมัติ"""


def _clean_text(value: Any) -> str:
    """จัด Unicode และช่องว่าง โดยเก็บตัวสะกด/วรรณยุกต์ตามที่เจ้าของสอน"""
    text = unicodedata.normalize("NFC", str(value or ""))
    return " ".join(text.split())


def normalize_phrase(value: Any) -> str:
    """ใช้เทียบข้อความตรงตัว ไม่ลบวรรณยุกต์หรือเครื่องหมายในภาษา"""
    return _clean_text(value).casefold()


def _path(memory_dir: str | os.PathLike[str] | None = None) -> str:
    root = os.path.abspath(os.path.expanduser(str(memory_dir or C.MEMORY_DIR)))
    return os.path.join(root, "isan.json")


def _new_lexicon() -> dict[str, Any]:
    """สร้างโครง JSON ว่าง — ไม่ใส่คำหรือคำแปลที่ไม่ได้รับการยืนยัน"""
    return {
        "app": "AI AGAIN v2 — คลังภาษาอีสาน",
        "version": SCHEMA_VERSION,
        "created": C.stamp(),
        "updated": C.stamp(),
        "entries": [],
    }


def load(memory_dir: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """อ่านคลังโดยไม่สร้างไฟล์ใหม่ และไม่ซ่อมหรือเขียนทับไฟล์ที่ผิดรูปแบบ"""
    path = _path(memory_dir)
    if not os.path.exists(path):
        return _new_lexicon()

    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (json.JSONDecodeError, UnicodeDecodeError, OSError) as exc:
        raise IsanDataError(
            f"อ่าน {os.path.basename(path)} ไม่ได้ — เก็บไฟล์เดิมไว้ก่อน ห้ามเขียนทับ"
        ) from exc

    if not isinstance(data, dict) or data.get("version") != SCHEMA_VERSION:
        raise IsanDataError(f"รูปแบบ {os.path.basename(path)} ไม่รองรับ — ยังไม่ได้แก้ไฟล์")
    entries = data.get("entries")
    if not isinstance(entries, list):
        raise IsanDataError(f"ฟิลด์ entries ใน {os.path.basename(path)} ไม่ใช่รายการ — ยังไม่ได้แก้ไฟล์")

    normalized: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(entries, 1):
        if not isinstance(raw, dict):
            raise IsanDataError(f"รายการที่ {index} ใน {os.path.basename(path)} เสีย — ยังไม่ได้แก้ไฟล์")
        item = dict(raw)
        item["id"] = _clean_text(item.get("id"))
        item["phrase"] = _clean_text(item.get("phrase"))
        item["meaning_th"] = _clean_text(item.get("meaning_th"))
        item["region"] = _clean_text(item.get("region"))
        item["context"] = _clean_text(item.get("context"))
        if not item["id"] or not item["phrase"] or not item["meaning_th"]:
            raise IsanDataError(f"รายการที่ {index} ขาด id/phrase/meaning_th — ยังไม่ได้แก้ไฟล์")
        if item["id"].casefold() in seen_ids:
            raise IsanDataError(f"รหัส {item['id']} ซ้ำใน {os.path.basename(path)} — ยังไม่ได้แก้ไฟล์")
        seen_ids.add(item["id"].casefold())
        normalized.append(item)

    result = dict(data)
    result["entries"] = normalized
    return result


def _save(data: dict[str, Any], memory_dir: str | os.PathLike[str] | None = None) -> None:
    """บันทึกด้วย atomic JSON writer และ backup ของ storage.py"""
    data["updated"] = C.stamp()
    storage.save_json(_path(memory_dir), data)


def _next_id(entries: list[dict[str, Any]]) -> str:
    """สร้างรหัสใหม่โดยดูเลขสูงสุดที่มีอยู่"""
    pattern = re.compile(r"^IS-(\d+)$", re.I)
    highest = 0
    for entry in entries:
        match = pattern.match(str(entry.get("id", "")))
        if match:
            highest = max(highest, int(match.group(1)))
    return f"IS-{highest + 1:04d}"


def teach(
    phrase: str,
    meaning_th: str,
    region: str = "",
    context: str = "",
    memory_dir: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """บันทึกคู่คำที่เจ้าของสอน โดยไม่เดาคำแปลและไม่ทับคำตอบเดิมเงียบ ๆ"""
    phrase_clean = _clean_text(phrase)
    meaning_clean = _clean_text(meaning_th)
    region_clean = _clean_text(region)
    context_clean = _clean_text(context)
    if not phrase_clean or not meaning_clean:
        return {"ok": False, "status": "invalid", "error": "ต้องมีทั้งคำ/วลีและความหมายภาษาไทย"}

    data = load(memory_dir)
    phrase_key = normalize_phrase(phrase_clean)
    region_key = normalize_phrase(region_clean)
    context_key = normalize_phrase(context_clean)
    same_phrase = [
        item for item in data["entries"]
        if normalize_phrase(item["phrase"]) == phrase_key
    ]
    same_variant = [
        item for item in same_phrase
        if normalize_phrase(item.get("region", "")) == region_key
        and normalize_phrase(item.get("context", "")) == context_key
    ]

    if len(same_variant) > 1:
        return {
            "ok": False,
            "status": "ambiguous",
            "entries": same_variant,
            "error": "พบรายการซ้ำหลายรายการในไฟล์ — ยังไม่ได้เปลี่ยนข้อมูล",
        }
    if same_variant:
        existing = same_variant[0]
        if normalize_phrase(existing["meaning_th"]) == normalize_phrase(meaning_clean):
            return {"ok": True, "status": "unchanged", "entry": existing}
        return {
            "ok": False,
            "status": "conflict",
            "entry": existing,
            "error": "คำนี้มีความหมายเดิมอยู่แล้ว จึงไม่ทับเงียบ ๆ — ใช้ /ลืม อีสาน [รหัส] ก่อนสอนใหม่",
        }

    if same_phrase and not (region_clean or context_clean):
        return {
            "ok": False,
            "status": "needs_context",
            "entries": same_phrase,
            "error": "มีคำสะกดเดียวกันหลายรายการ กรุณาระบุ | พื้นที่=... หรือ | บริบท=...",
        }

    now = C.stamp()
    entry = {
        "id": _next_id(data["entries"]),
        "phrase": phrase_clean,
        "meaning_th": meaning_clean,
        "region": region_clean,
        "context": context_clean,
        "source": "owner_taught",
        "confidence": 100,
        "created": now,
        "updated": now,
    }
    data["entries"].append(entry)
    _save(data, memory_dir)
    return {"ok": True, "status": "created", "entry": entry}


def lookup(
    phrase: str,
    region: str = "",
    context: str = "",
    memory_dir: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """ค้นหาคำ/วลีตรงตัวเท่านั้น; ถ้าหลายความหมายให้ถามหาบริบทเพิ่ม"""
    phrase_key = normalize_phrase(phrase)
    if not phrase_key:
        return {"ok": False, "status": "invalid", "matches": []}

    data = load(memory_dir)
    matches = [
        item for item in data["entries"]
        if normalize_phrase(item["phrase"]) == phrase_key
    ]
    region_key = normalize_phrase(region)
    context_key = normalize_phrase(context)
    if region_key:
        matches = [item for item in matches if normalize_phrase(item.get("region", "")) == region_key]
    if context_key:
        matches = [item for item in matches if normalize_phrase(item.get("context", "")) == context_key]

    if not matches:
        return {"ok": False, "status": "not_found", "matches": []}
    if len(matches) > 1:
        return {"ok": False, "status": "ambiguous", "matches": matches}
    return {"ok": True, "status": "found", "entry": matches[0], "matches": matches}


def search(query: str, memory_dir: str | os.PathLike[str] | None = None) -> list[dict[str, Any]]:
    """ค้น substring ในคำ/ความหมาย/บริบทเพื่อช่วยดูรายการ ไม่ใช้แทนการแปล"""
    needle = normalize_phrase(query)
    if not needle:
        return []
    data = load(memory_dir)
    fields = ("phrase", "meaning_th", "region", "context")
    return [
        item for item in data["entries"]
        if any(needle in normalize_phrase(item.get(field, "")) for field in fields)
    ]


def forget(target: str, memory_dir: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """ลบเฉพาะเมื่อสั่งผ่าน /ลืม และตรงกับรหัสหรือวลีแบบเป๊ะ"""
    value = _clean_text(target)
    if not value:
        return {"ok": False, "status": "invalid", "entries": []}

    data = load(memory_dir)
    if re.fullmatch(r"IS-\d+", value, re.I):
        matches = [item for item in data["entries"] if item["id"].casefold() == value.casefold()]
    else:
        key = normalize_phrase(value)
        matches = [item for item in data["entries"] if normalize_phrase(item["phrase"]) == key]

    if not matches:
        return {"ok": False, "status": "not_found", "entries": []}
    if len(matches) > 1:
        return {"ok": False, "status": "ambiguous", "entries": matches}

    removed = matches[0]
    data["entries"] = [item for item in data["entries"] if item["id"] != removed["id"]]
    _save(data, memory_dir)
    return {"ok": True, "status": "forgotten", "entry": removed}


def count(memory_dir: str | os.PathLike[str] | None = None) -> int:
    """คืนจำนวนรายการที่สอนได้ โดยไม่แตะไฟล์ถ้ายังไม่มีคลัง"""
    return len(load(memory_dir)["entries"])
