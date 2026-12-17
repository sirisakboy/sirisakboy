# -*- coding: utf-8 -*-
"""
config.py — ค่าคงที่กลางของ RCMB v2.0.0
========================================
ทุกอย่างที่ "ตั้งค่าได้" ของ RCMB อยู่ที่นี่ที่เดียว
- ชื่อเจ้าของ, ชื่อสตูดิโอ, คำลงท้าย
- ตำแหน่งไฟล์ JSON ทั้ง 4 ชั้นความจำ และคลังภาษาอีสานแยก
- ตัวช่วยเรื่องเวลา (ไทย/พ.ศ.)
- ค่าความมั่นใจเริ่มต้นของแต่ละช่องทางการเรียนรู้

ใช้ Python stdlib ล้วน รันได้ใน Termux Android ครับ
"""

from __future__ import annotations

import datetime as dt
import os
import re

# ---------------------------------------------------------------
# 1) ตัวตนของ AI และเจ้าของ
# ---------------------------------------------------------------
APP_NAME = "RCMB"
APP_TITLE = "=== RCMB v2.0.0 — ULTRATHINK Learning Assistant ==="
VERSION = "2.0.0"

AI_NAME = "RCMB"
OWNER_NAME = "พี่บอย"                       # วิธีเรียกเจ้าของ (ใช้ในบทสนทนา)
OWNER_FULL = "Sirisak Khacha (ศิริศักดิ์ ขะชะ)"
OWNER_ALIASES = ("พี่บอย", "ช่างบอย", "บอย", "sirisak", "ศิริศักดิ์")
STUDIO = "Motorboy Studio"
LOCATION = "Thailand"
SIGN = "ครับพี่"                            # คำลงท้ายประจำตัว AI

# ---------------------------------------------------------------
# 2) ตำแหน่งที่เก็บข้อมูล (JSON ทั้งหมดอยู่ใน memory/)
#    เปลี่ยนที่เก็บได้ด้วย environment variable: AI_AGAIN_MEMORY
# ---------------------------------------------------------------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MEMORY_DIR = os.path.abspath(
    os.environ.get("AI_AGAIN_MEMORY") or os.path.join(BASE_DIR, "memory")
)

MEMORY_PATH = os.path.join(MEMORY_DIR, "memory.json")
KNOWLEDGE_PATH = os.path.join(MEMORY_DIR, "knowledge.json")
SKILLS_PATH = os.path.join(MEMORY_DIR, "skills.json")
USER_PATH = os.path.join(MEMORY_DIR, "user.json")
BACKUP_PATH = os.path.join(MEMORY_DIR, "knowledge_backup.txt")

# ชั้นความจำที่ 1: เก็บแชทล่าสุดกี่ข้อความ
MAX_CHAT_MEMORY = 20

# ---------------------------------------------------------------
# 3) นโยบายความมั่นใจ (confidence 0-100) ของแต่ละช่องทาง
#    คนสอนเอง = 100, อ่านจากไฟล์ = 80, แชทคุยกัน = 70,
#    ค่า facebook_page เก็บไว้รองรับข้อมูลเก่าเท่านั้น — ช่องทางนี้ปิดใช้งานแล้ว
# ---------------------------------------------------------------
CONFIDENCE_BY_SOURCE = {
    "manual": 100,        # พิมพ์ /สอน เอง
    "chat": 70,           # เรียนรู้จากบทสนทนา ("จำไว้ว่า", "อันนี้ถูก")
    "file": 80,           # อ่านจากไฟล์ .txt / .md
    "facebook_page": 60,  # ค่า legacy สำหรับอ่านข้อมูลเก่า; การสอน source นี้ถูกปิด
    "voice_note": 60,     # ถอดเสียง (อนาคต)
    "web": 50,            # ข้อมูลจากเว็บ (อนาคต)
    "google_search": 35,  # snippets จาก Google Search — อัตโนมัติ/ความมั่นใจต่ำ
    "test": 50,           # ใช้ใน unit test
}

SOURCE_LABEL_TH = {
    "manual": "พี่บอยสอนเอง",
    "chat": "คุยกันในแชท",
    "file": "อ่านจากไฟล์",
    "facebook_page": "ข้อมูลเดิมจากเพจ (ช่องทางปิดแล้ว)",
    "voice_note": "ข้อความเสียง",
    "web": "ข้อมูลจากเว็บ",
    "google_search": "Google Search snippets (บันทึกอัตโนมัติ)",
    "test": "ชุดทดสอบ",
}

# คำที่ใช้ยืนยันว่าความรู้นั้นถูก (ใช้เป็นสัญญาณเรียนรู้)
CONFIRM_WORDS = (
    "อันนี้ถูก", "อันนี้ถูกต้อง", "ถูกต้อง", "ใช่เลย", "ใช่แล้ว", "ใช่ครับ",
    "แม่นเลย", "เก่งมาก", "ดีมาก", "สุดยอด", "ถูก", "ok", "โอเค",
)

# คำที่สั่งให้จำทันที
REMEMBER_WORDS = ("จำไว้ว่า", "จำไว้นะ", "จำไว้", "จดไว้ว่า", "จดไว้", "บันทึกไว้ว่า", "จำให้ดี")

# คำบอกลา
FAREWELL_WORDS = ("ลาก่อน", "บาย", "ไปก่อน", "ฝันดี", "เจอกันใหม่", "bye", "goodbye")

# คำทักทาย
GREETING_WORDS = (
    "สวัสดี", "หวัดดี", "ดีจ้า", "ดีครับ", "ดีค่ะ", "ฮัลโหล", "hello", "hi",
    "เป็นไง", "สบายดี", "ตื่นหรือยัง", "มากี่โมง", "อยู่ไหม",
)

# ---------------------------------------------------------------
# 4) ตัวช่วยเรื่องเวลา
# ---------------------------------------------------------------
THAI_MONTHS = (
    "ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.",
    "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค.",
)

THAI_DAYS = ("จันทร์", "อังคาร", "พุธ", "พฤหัสบดี", "ศุกร์", "เสาร์", "อาทิตย์")


def now() -> dt.datetime:
    """เวลาปัจจุบัน (timezone ของเครื่อง)"""
    return dt.datetime.now().astimezone()


def stamp() -> str:
    """เวลาแบบ ISO สำหรับบันทึกในไฟล์ JSON เช่น 2026-12-12T14:30:05+07:00"""
    return now().replace(microsecond=0).isoformat()


def today_iso() -> str:
    """วันที่วันนี้ รูปแบบ YYYY-MM-DD (ใช้สรุปสิ่งที่เรียนรู้วันนี้)"""
    return dt.date.today().isoformat()


def parse_time(text: str | None) -> dt.datetime | None:
    """แปลงสตริงเวลา ISO กลับเป็น datetime (คืน None ถ้าแปลงไม่ได้)"""
    if not text:
        return None
    try:
        value = dt.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    if value.tzinfo is None:
        value = value.astimezone()
    return value


def thai_date(value) -> str:
    """แสดงวันที่แบบไทย+พ.ศ. เช่น 12 ธ.ค. 2569"""
    moment = parse_time(value) if isinstance(value, str) else value
    if moment is None:
        return "ไม่ทราบเวลา"
    return f"{moment.day} {THAI_MONTHS[moment.month - 1]} {moment.year + 543}"


def thai_datetime(value) -> str:
    """แสดงวันและเวลาแบบไทย เช่น 12 ธ.ค. 2569 14:30 น."""
    moment = parse_time(value) if isinstance(value, str) else value
    if moment is None:
        return "ไม่ทราบเวลา"
    return f"{thai_date(moment)} {moment.strftime('%H:%M')} น."


def age_text(value) -> str:
    """บอกว่าเหตุการณ์นั้นนานแค่ไหนแล้ว เช่น '3 วันที่แล้ว', 'เมื่อสักครู่'"""
    moment = parse_time(value) if isinstance(value, str) else value
    if moment is None:
        return "ไม่ทราบเวลา"
    delta = now() - moment
    seconds = int(delta.total_seconds())
    if seconds < 0:
        return "เมื่อสักครู่"
    if seconds < 90:
        return "เมื่อสักครู่"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} นาทีที่แล้ว"
    hours = minutes // 60
    if hours < 24:
        return f"{hours} ชั่วโมงที่แล้ว"
    days = hours // 24
    if days == 1:
        return "เมื่อวาน"
    if days < 30:
        return f"{days} วันที่แล้ว"
    months = days // 30
    if months < 12:
        return f"{months} เดือนที่แล้ว"
    return f"{days // 365} ปีที่แล้ว"


# ---------------------------------------------------------------
# 5) ตัวช่วยเรื่องข้อความไทย
# ---------------------------------------------------------------
_THAI_RANGE = "\u0e00-\u0e7f"


def normalize(text: str) -> str:
    """
    ทำข้อความเป็นรูปเดียวกันเพื่อใช้ค้นหา/เทียบ:
    ตัวเล็กทั้งหมด, ตัดอักขระแปลกออก, ยุบช่องว่าง
    """
    if not text:
        return ""
    low = str(text).lower()
    cleaned = re.sub(rf"[^{_THAI_RANGE}a-z0-9\s]", " ", low)
    return re.sub(r"\s+", " ", cleaned).strip()


def one_line(text: str, limit: int = 80) -> str:
    """ตัดข้อความยาวให้อยู่ในบรรทัดเดียว (ใช้แสดงผลในเทอร์มินัล)"""
    flat = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(flat) <= limit:
        return flat
    return flat[: max(1, limit - 1)].rstrip() + "…"


_INLINE_STEP = re.compile(r"(?:^|\s)(\d{1,2})\s*[\.\)]\s*")


def prettify_answer(text: str) -> str:
    """
    จัดคำตอบให้อ่านง่ายบนมือถือ:
    "1.ถ่ายน้ำมัน 2.เปลี่ยนกรอง 3.เติมใหม่" → แยกบรรทัดละขั้นตอน
    ถ้าเป็นข้อความธรรมดา (ไม่มีเลขขั้นตอน) คืนค่าเดิม
    """
    raw = str(text or "")
    if not raw.strip():
        return raw

    # ต้องเป็นข้อความบรรทัดเดียว และมีเลขขั้นตอนอย่างน้อย 2 จุด
    if "\n" in raw.strip():
        return raw

    markers = _INLINE_STEP.findall(raw)
    if len(markers) < 2:
        return raw

    pieces = _INLINE_STEP.split(raw.strip())
    # pieces = [คำนำ, เลข, เนื้อ, เลข, เนื้อ, ...]
    lead = pieces[0].strip()
    lines: list[str] = [lead] if lead else []
    for index in range(1, len(pieces), 2):
        number = pieces[index]
        content = pieces[index + 1].strip() if index + 1 < len(pieces) else ""
        if content:
            lines.append(f"{number}. {content}")
    return "\n".join(lines) if len(lines) >= 2 else raw


def ensure_memory_dir() -> str:
    """สร้างโฟลเดอร์เก็บข้อมูลถ้ายังไม่มี"""
    os.makedirs(MEMORY_DIR, exist_ok=True)
    return MEMORY_DIR
