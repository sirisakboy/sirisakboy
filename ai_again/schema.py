# -*- coding: utf-8 -*-
"""
schema.py — โครงสร้างข้อมูลกลาง (JSON 4 ชั้นความจำ)
===================================================
ไฟล์นี้เก็บ "พิมพ์เขียว" ของข้อมูลทั้งหมด + ตัวจัดรูปแบบให้เข้ากัน
ถ้าไฟล์ JSON เก่าขาด field ใหม่ ๆ ฟังก์ชัน normalize_* จะเติมให้อัตโนมัติ
(อ่านง่าย ไม่พังเวลาเปิดไฟล์ด้วยมือไปแก้)

ชั้นที่ 1 memory.json      แชทล่าสุด 20 ข้อความ + สถานะที่กำลังรอคำตอบ
ชั้นที่ 2 knowledge.json   คลังความรู้ถาวร (สอนแล้วไม่หาย)
ชั้นที่ 3 skills.json      สกิล/ขั้นตอนการทำงาน
ชั้นที่ 4 user.json        โปรไฟล์และรสนิยมของพี่บอย
"""

from __future__ import annotations

import config as C

SCHEMA_VERSION = 2


# ---------------------------------------------------------------
# 1) memory.json — ความจำระยะสั้น
# ---------------------------------------------------------------
def new_memory() -> dict:
    return {
        "app": C.APP_NAME,
        "version": SCHEMA_VERSION,
        "created": C.stamp(),
        "updated": C.stamp(),
        "max_messages": C.MAX_CHAT_MEMORY,
        "messages": [],        # [{"role": "owner"|"ai", "text": ..., "time": ...}]
        "pending": None,       # งานที่ค้างรอคำตอบจากพี่บอย
        "last_answer_id": None,  # ความรู้ที่เพิ่งตอบไป (ใช้รับคำชม/คำยืนยัน)
        "sessions": 0,
        "total_messages": 0,
    }


# ---------------------------------------------------------------
# 2) knowledge.json — คลังความรู้ถาวร
# ---------------------------------------------------------------
def new_knowledge() -> dict:
    return {
        "app": C.APP_NAME,
        "version": SCHEMA_VERSION,
        "created": C.stamp(),
        "updated": C.stamp(),
        "items": [],
    }


def new_knowledge_item(
    topic: str,
    answer: str,
    source: str = "manual",
    taught_by: str = C.OWNER_NAME,
    confidence: int = 100,
    question: str = "",
    tags: list[str] | None = None,
    item_id: str = "",
) -> dict:
    return {
        "id": item_id,
        "topic": topic.strip(),
        "question": (question or "").strip(),
        "answer": answer.strip(),
        "source": source,
        "taught_by": taught_by,
        "time": C.stamp(),
        "updated": C.stamp(),
        "confidence": int(max(0, min(100, confidence))),
        "tags": list(tags or []),
        "hits": 0,
        "last_used": None,
    }


# ---------------------------------------------------------------
# 3) skills.json — สกิล/ขั้นตอน
# ---------------------------------------------------------------
def new_skills() -> dict:
    return {
        "app": C.APP_NAME,
        "version": SCHEMA_VERSION,
        "created": C.stamp(),
        "updated": C.stamp(),
        "items": [],
    }


def new_skill_item(
    skill_name: str,
    steps: list[str],
    examples: list[str] | None = None,
    source: str = "manual",
    taught_by: str = C.OWNER_NAME,
    confidence: int = 100,
    item_id: str = "",
) -> dict:
    return {
        "id": item_id,
        "skill_name": skill_name.strip(),
        "steps": [s.strip() for s in steps if str(s).strip()],
        "examples": list(examples or []),
        "source": source,
        "taught_by": taught_by,
        "time": C.stamp(),
        "updated": C.stamp(),
        "confidence": int(max(0, min(100, confidence))),
        "uses": 0,
        "last_used": None,
    }


# ---------------------------------------------------------------
# 4) user.json — โปรไฟล์พี่บอย
# ---------------------------------------------------------------
def new_user() -> dict:
    return {
        "app": C.APP_NAME,
        "version": SCHEMA_VERSION,
        "created": C.stamp(),
        "updated": C.stamp(),
        "name": C.OWNER_NAME,
        "full_name": C.OWNER_FULL,
        "nickname": "ช่างบอย",
        "studio": C.STUDIO,
        "location": C.LOCATION,
        "languages": ["ไทย", "อีสาน"],
        "style": {
            "tone": "กันเอง สนุก มั่นใจ จริงใจ",
            "call_owner": C.SIGN,
            "reply_style": "ตอบลูกค้าแบบพี่น้อง ไม่เป็นทางการ",
        },
        "likes": ["เพลงลูกทุ่ง", "งานซ่อมมอเตอร์ไซค์", "งานช่างของจริง"],
        "preferences": [
            "พี่บอยชอบตอบลูกค้าแบบกันเอง",
            "พี่บอยชอบเพลงลูกทุ่ง",
            "พี่บอยถนัดงานซ่อมมอไซค์",
        ],
        "facts": [
            "เจ้าของคือพี่บอย (ศิริศักดิ์ ขะชะ) จาก Motorboy Studio ประเทศไทย",
            "สื่อสารได้ทั้งภาษาไทยและภาษาอีสาน",
        ],
        "contact": {
            "email": "sirisakkhacha@gmail.com",
            "facebook": "Sirisak Khacha",
            "instagram": "@zirisak.boy",
            "github": "sirisakboy",
        },
        "counters": {"knowledge_taught": 0, "skills_taught": 0, "unknown_asked": 0},
    }


# ---------------------------------------------------------------
# 5) normalize — เติม field ที่ขาดให้ไฟล์เก่า/ไฟล์ที่มือแก้
# ---------------------------------------------------------------
def _as_int(value, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def normalize_memory(doc: dict) -> dict:
    base = new_memory()
    if not isinstance(doc, dict):
        return base
    base.update({k: v for k, v in doc.items() if k in base})
    if not isinstance(base.get("messages"), list):
        base["messages"] = []
    base["max_messages"] = _as_int(base.get("max_messages"), C.MAX_CHAT_MEMORY) or C.MAX_CHAT_MEMORY
    base["sessions"] = _as_int(base.get("sessions"))
    base["total_messages"] = _as_int(base.get("total_messages"))
    if base.get("pending") is not None and not isinstance(base["pending"], dict):
        base["pending"] = None
    return base


def normalize_knowledge_item(item: dict, index: int = 0) -> dict:
    item = dict(item or {})
    item["id"] = str(item.get("id") or f"K-{index + 1:04d}")
    item["topic"] = str(item.get("topic") or "").strip()
    item["question"] = str(item.get("question") or "").strip()
    item["answer"] = str(item.get("answer") or "").strip()
    item["source"] = str(item.get("source") or "manual")
    item["taught_by"] = str(item.get("taught_by") or C.OWNER_NAME)
    item["time"] = str(item.get("time") or C.stamp())
    item["updated"] = str(item.get("updated") or item["time"])
    item["confidence"] = max(0, min(100, _as_int(item.get("confidence"), 70)))
    tags = item.get("tags")
    item["tags"] = [str(t) for t in tags] if isinstance(tags, list) else []
    item["hits"] = _as_int(item.get("hits"))
    item["last_used"] = item.get("last_used")
    return item


def normalize_knowledge(doc: dict) -> dict:
    base = new_knowledge()
    if not isinstance(doc, dict):
        return base
    base.update({k: v for k, v in doc.items() if k in base})
    items = base.get("items")
    if not isinstance(items, list):
        items = []
    base["items"] = [normalize_knowledge_item(it, i) for i, it in enumerate(items) if isinstance(it, dict)]
    return base


def normalize_skill_item(item: dict, index: int = 0) -> dict:
    item = dict(item or {})
    item["id"] = str(item.get("id") or f"S-{index + 1:03d}")
    item["skill_name"] = str(item.get("skill_name") or "").strip()
    steps = item.get("steps")
    if isinstance(steps, str):
        steps = [steps]
    item["steps"] = [str(s).strip() for s in (steps or []) if str(s).strip()]
    examples = item.get("examples")
    item["examples"] = [str(e) for e in examples] if isinstance(examples, list) else []
    item["source"] = str(item.get("source") or "manual")
    item["taught_by"] = str(item.get("taught_by") or C.OWNER_NAME)
    item["time"] = str(item.get("time") or C.stamp())
    item["updated"] = str(item.get("updated") or item["time"])
    item["confidence"] = max(0, min(100, _as_int(item.get("confidence"), 70)))
    item["uses"] = _as_int(item.get("uses"))
    item["last_used"] = item.get("last_used")
    return item


def normalize_skills(doc: dict) -> dict:
    base = new_skills()
    if not isinstance(doc, dict):
        return base
    base.update({k: v for k, v in doc.items() if k in base})
    items = base.get("items")
    if not isinstance(items, list):
        items = []
    base["items"] = [normalize_skill_item(it, i) for i, it in enumerate(items) if isinstance(it, dict)]
    return base


def normalize_user(doc: dict) -> dict:
    base = new_user()
    if not isinstance(doc, dict):
        return base
    for key, value in doc.items():
        if key in base and isinstance(base[key], dict) and isinstance(value, dict):
            base[key].update(value)
        elif key in base and isinstance(base[key], list) and isinstance(value, list):
            base[key] = value
        elif key in base:
            base[key] = value
    base["updated"] = C.stamp()
    return base
