# -*- coding: utf-8 -*-
"""
future.py — ช่องทางอนาคต (Placeholders ที่ต่อ API ได้ทันที)
==========================================================
ตอนนี้ AI Again ยังไม่ต่อ API ภายนอก (ตามกฎ: stdlib ล้วน รันใน Termux ได้)
แต่เตรียม "ช่องเสียบ" ไว้ครบ เพื่อให้พี่บอยต่อ API ทีหลังได้โดยไม่ต้องรื้อโค้ด

หลักการออกแบบ:
- ทุกฟังก์ชันคืน dict {ok, status, ...} เหมือนโมดูลอื่น
- status = "not_configured" แปลว่ายังไม่ได้ต่อ API (ไม่ใช่ error)
- เมื่อจะต่อจริง: ใส่ URL + key ทาง environment variable แล้วเขียนโค้ด
  ในช่อง "# >>> ต่อ API ที่นี่" — ส่วนที่เหลือของโปรแกรมไม่ต้องแก้

Environment variables ที่เตรียมไว้:
  AI_AGAIN_IMAGE_API    URL ของ API วาดรูป
  AI_AGAIN_IMAGE_KEY    คีย์ของ API วาดรูป
  AI_AGAIN_MUSIC_API    URL ของ API แต่งเพลง
  AI_AGAIN_MUSIC_KEY    คีย์ของ API แต่งเพลง
  AI_AGAIN_FB_TOKEN     token เพจ Facebook (สำหรับอ่านข้อความเพจ)
"""

from __future__ import annotations

import os
import re

import config as C

# ---------------------------------------------------------------
# 1) วาดรูป
# ---------------------------------------------------------------
def draw_image(prompt: str, style: str = "realistic") -> dict:
    """
    [อนาคต] วาดรูปจากคำอธิบาย
    ตอนนี้: คืนสถานะ "พร้อมต่อ API" + prompt ที่จัดรูปแบบแล้ว (เอาไปใช้ต่อได้เลย)
    """
    prompt = str(prompt or "").strip()
    if not prompt:
        return {"ok": False, "status": "empty", "message": "ยังไม่ได้บอกว่าจะวาดอะไรครับพี่"}

    api_url = os.environ.get("AI_AGAIN_IMAGE_API")
    # >>> ต่อ API ที่นี่ <<<
    # ตัวอย่างการต่อ (เมื่อมี API แล้ว):
    #   payload = json.dumps({"prompt": prompt, "style": style}).encode()
    #   req = urllib.request.Request(api_url, data=payload, headers={...})
    #   with urllib.request.urlopen(req, timeout=60) as resp:
    #       data = json.load(resp)
    #   return {"ok": True, "status": "done", "url": data["url"], "prompt": prompt}
    if not api_url:
        return {
            "ok": True,
            "status": "not_configured",
            "message": "พร้อมต่อ API วาดรูปครับพี่ (ยังไม่ได้ตั้ง AI_AGAIN_IMAGE_API)",
            "prompt": prompt,
            "style": style,
            "hint": "ตั้งค่า: export AI_AGAIN_IMAGE_API=... แล้วเรียก draw_image() อีกครั้ง",
        }
    return {
        "ok": False,
        "status": "not_implemented",
        "message": "ตั้งค่า API แล้ว แต่ยังไม่ได้เขียนตัวเรียก — ดูช่อง '# >>> ต่อ API ที่นี่' ใน future.py",
        "prompt": prompt,
    }


# ---------------------------------------------------------------
# 2) แต่งเพลง
# ---------------------------------------------------------------
def make_music(prompt: str, genre: str = "ลูกทุ่ง", mood: str = "สนุก") -> dict:
    """
    [อนาคต] แต่งเพลง/เขียนเนื้อเพลง
    ตอนนี้: สร้าง "โครงเพลง" (structure) ให้ก่อน — ใช้ได้จริงแม้ยังไม่ต่อ API
    และเป็นประโยชน์กับพี่บอย (แนวกึ่งลูกทุ่ง-อีสาน ตามรสนิยมที่บันทึกไว้)
    """
    topic = str(prompt or "").strip()
    if not topic:
        return {"ok": False, "status": "empty", "message": "ยังไม่ได้บอกว่าจะแต่งเพลงเรื่องอะไรครับพี่"}

    api_url = os.environ.get("AI_AGAIN_MUSIC_API")
    # >>> ต่อ API ที่นี่ <<<
    if api_url:
        return {
            "ok": False,
            "status": "not_implemented",
            "message": "ตั้งค่า API แล้ว แต่ยังไม่ได้เขียนตัวเรียก — ดูช่อง '# >>> ต่อ API ที่นี่' ใน future.py",
            "prompt": topic,
        }

    structure = [
        {"section": "Intro", "hint": "ดนตรีนำ 4-8 ห้อง (พิณ/แคน/กีตาร์โปร่ง)"},
        {"section": "Verse 1", "hint": f"เล่าเรื่อง “{topic}” แบบตรงไปตรงมา 4 บรรทัด"},
        {"section": "Chorus", "hint": "ท่อนฮุกจำง่าย พูดถึงแก่นของเรื่องซ้ำ ๆ"},
        {"section": "Verse 2", "hint": "ขยายเรื่อง เพิ่มรายละเอียด/ภาพจำ"},
        {"section": "Chorus", "hint": "ท่อนฮุกเดิม"},
        {"section": "Bridge", "hint": "พลิกอารมณ์ (เศร้า→สู้, หรือกลับกัน)"},
        {"section": "Outro", "hint": "จบแบบค้างใจ หรือประโยคทอง"},
    ]
    rhyme_hint = _rhyme_scaffold(topic)
    return {
        "ok": True,
        "status": "not_configured",
        "message": "พร้อมต่อ API แต่งเพลงครับพี่ (ยังไม่ได้ตั้ง AI_AGAIN_MUSIC_API)",
        "title_ideas": _title_ideas(topic),
        "genre": genre,
        "mood": mood,
        "structure": structure,
        "sample_lines": rhyme_hint,
        "hint": "ตั้งค่า: export AI_AGAIN_MUSIC_API=... เพื่อให้ AI แต่งเนื้อเต็ม",
    }


def _title_ideas(topic: str) -> list[str]:
    """เสนอชื่อเพลงจากหัวข้อ"""
    short = C.one_line(topic, 24)
    return [
        f"คิดถึง{short}",
        f"{short}ในใจพี่",
        f"ฮักแท้ที่{short}",
        f"บ่ลืม{short}",
    ]


def _rhyme_scaffold(topic: str) -> list[str]:
    """ตัวอย่างโครงกลอนให้พี่บอยต่อยอด (ไม่ใช่เนื้อเพลงสำเร็จ)"""
    return [
        f"   (ตัวอย่างบรรทัดเปิด — ปรับได้ตามใจพี่)",
        f"   ตั้งแต่{ C.one_line(topic, 20) }เข้ามาในชีวิต",
        "   พี่ก็รู้ว่าฮักนี้มันจริง",
        "   …",
    ]


# ---------------------------------------------------------------
# 3) เพจ Facebook (อ่านข้อความลูกค้า)
# ---------------------------------------------------------------
def facebook_readiness() -> dict:
    """
    [อนาคต] ตรวจความพร้อมของช่องทางเพจ Facebook
    ใช้ร่วมกับ ingester.learn_from_facebook()
    """
    token = os.environ.get("AI_AGAIN_FB_TOKEN")
    return {
        "ok": True,
        "status": "ready" if token else "not_configured",
        "message": (
            "มี token เพจแล้ว — ต่อ webhook ได้เลยครับพี่"
            if token
            else "ยังไม่มี token เพจ (ตั้ง AI_AGAIN_FB_TOKEN) "
                 "แต่ฟังก์ชัน ingester.learn_from_facebook() ใช้งานได้แล้ว"
        ),
    }


# ---------------------------------------------------------------
# 4) เสียง (Whisper / Speech-to-text)
# ---------------------------------------------------------------
def voice_readiness() -> dict:
    """
    [อนาคต] ตรวจความพร้อมของช่องทางเสียง
    ใช้ร่วมกับ ingester.learn_from_voice()
    """
    has_ffmpeg = _which("ffmpeg")
    return {
        "ok": True,
        "status": "partial",
        "message": (
            "ต่อเสียงได้ครับ: ถอดเสียงเป็นข้อความก่อน "
            "(ใช้ ingester.learn_from_voice) — "
            + ("พบ ffmpeg แล้ว" if has_ffmpeg else "ยังไม่พบ ffmpeg (ต้องแปลงไฟล์เสียงก่อน)")
        ),
    }


def _which(program: str) -> bool:
    """ตรวจว่ามีโปรแกรมในเครื่องไหม (ไม่เรียก shell)"""
    from shutil import which

    return which(program) is not None


# ---------------------------------------------------------------
# 5) สรุปสถานะทุกช่องทาง (ใช้ใน /status)
# ---------------------------------------------------------------
def channel_status() -> list[dict]:
    """รายการช่องทางทั้งหมด + สถานะว่าพร้อมแค่ไหน"""
    return [
        {"channel": "แชทเทอร์มินัล (Termux)", "status": "พร้อมใช้", "ready": True},
        {"channel": "ไฟล์ .txt / .md", "status": "พร้อมใช้", "ready": True},
        {"channel": "เพจ Facebook", "status": facebook_readiness()["status"], "ready": facebook_readiness()["status"] == "ready"},
        {"channel": "ข้อความเสียง", "status": voice_readiness()["status"], "ready": False},
        {"channel": "วาดรูป", "status": "not_configured" if not os.environ.get("AI_AGAIN_IMAGE_API") else "ready", "ready": bool(os.environ.get("AI_AGAIN_IMAGE_API"))},
        {"channel": "แต่งเพลง", "status": "not_configured" if not os.environ.get("AI_AGAIN_MUSIC_API") else "ready", "ready": bool(os.environ.get("AI_AGAIN_MUSIC_API"))},
    ]
