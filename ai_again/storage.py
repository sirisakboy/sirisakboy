# -*- coding: utf-8 -*-
"""
storage.py — ชั้นอ่าน/เขียนไฟล์ JSON อย่างปลอดภัย
=================================================
ทำไมต้องมี:
- เขียนไฟล์ JSON ตรง ๆ แล้วไฟดับ/มือถือดับ → ไฟล์เสีย ความรู้หายหมด
  วิธีแก้: เขียนลงไฟล์ชั่วคราวก่อน แล้ว os.replace ทับ (atomic) + เก็บ .bak
- เปิด RCMB สองหน้าต่างพร้อมกัน (เช่น Termux + อนาคตมีเพจ)
  วิธีแก้: ใช้ lock file กันเขียนชนกัน
- ถ้าไฟล์เสียจริง ๆ: กู้จาก .bak ก่อน ถ้ากู้ไม่ได้ให้ย้ายไฟล์เสียเก็บไว้
  (ห้ามลบเงียบ ๆ) แล้วเริ่มไฟล์ใหม่ พร้อมบอกเจ้าของ
"""

from __future__ import annotations

import errno
import json
import os
import shutil
import sys
import threading
import time
from typing import Any

import config as C
import schema

# lock ภายในโปรเซส (กัน thread เขียนชนกัน)
_THREAD_LOCK = threading.RLock()

# lock ข้ามโปรเซส (กันสองหน้าต่างเขียนทับกัน)
_LOCK_NAME = ".lock"
_LOCK_STALE_SECONDS = 60 * 60 * 6  # 6 ชั่วโมงถือว่า lock ค้าง (ตรวจ PID ก่อนลบ)
_LOCK_OWNED_PATH: str | None = None


class StorageError(RuntimeError):
    """ข้อผิดพลาดระดับไฟล์ ที่ผู้ใช้ควรรู้"""


# ---------------------------------------------------------------
# 1) lock file ข้ามโปรเซส
# ---------------------------------------------------------------
def _lock_pid(path: str) -> int | None:
    """อ่าน PID จาก lock file; ไฟล์เสีย/เก่าจะคืน None"""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            first = fh.readline().strip()
        return int(first)
    except (OSError, ValueError):
        return None


def _pid_is_running(pid: int | None) -> bool:
    """ตรวจว่า PID ยังมีชีวิตอยู่หรือไม่ (POSIX/Termux)"""
    if not pid or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError as exc:
        return exc.errno != errno.ESRCH


def acquire_lock() -> bool:
    """จองสิทธิ์เขียนข้อมูล คืน True ถ้าจองได้"""
    global _LOCK_OWNED_PATH
    C.ensure_memory_dir()
    path = os.path.join(C.MEMORY_DIR, _LOCK_NAME)

    if _LOCK_OWNED_PATH:
        if _LOCK_OWNED_PATH != path:
            return False  # ห้ามโปรเซสเดียวถือ lock คนละโฟลเดอร์พร้อมกัน
        if _lock_pid(path) == os.getpid():
            return False  # จองซ้ำไม่ได้ แม้โปรเซสนี้จะเป็นเจ้าของอยู่แล้ว
        # ไฟล์ถูกลบหรือถูกแทนที่โดยโปรเซสอื่น — เลิกอ้างสิทธิ์เดิม
        _LOCK_OWNED_PATH = None

    try:
        if os.path.exists(path):
            age = time.time() - os.path.getmtime(path)
            owner_pid = _lock_pid(path)
            # ห้ามลบ lock ของโปรเซสที่ยังทำงาน แม้เปิดเกิน 6 ชั่วโมง
            if age > _LOCK_STALE_SECONDS and not _pid_is_running(owner_pid):
                os.remove(path)
            else:
                return False

        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(f"{os.getpid()}\n{C.stamp()}\n")
            fh.flush()
            os.fsync(fh.fileno())
        _LOCK_OWNED_PATH = path
        return True
    except FileExistsError:
        return False
    except OSError:
        return False


def release_lock() -> None:
    """ปลดเฉพาะ lock ที่โปรเซสนี้ถืออยู่ ห้ามลบ lock ของโปรเซสอื่น"""
    global _LOCK_OWNED_PATH
    path = _LOCK_OWNED_PATH
    if not path:
        return
    try:
        if _lock_pid(path) == os.getpid():
            os.remove(path)
    except OSError:
        pass
    finally:
        _LOCK_OWNED_PATH = None


def lock_owner() -> str:
    """อ่านว่าใครถือ lock อยู่ (ไว้บอกผู้ใช้)"""
    path = os.path.join(C.MEMORY_DIR, _LOCK_NAME)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            lines = [ln.strip() for ln in fh if ln.strip()]
        if len(lines) >= 2:
            return f"pid {lines[0]} เริ่ม {lines[1]}"
    except OSError:
        pass
    return "ไม่ทราบ"


# ---------------------------------------------------------------
# 2) อ่าน/เขียน JSON แบบ atomic
# ---------------------------------------------------------------
def _quarantine(path: str) -> str:
    """ย้ายไฟล์เสียไปเก็บ (ไม่ลบทิ้ง) แล้วคืน path ใหม่"""
    broken = f"{path}.broken-{time.strftime('%Y%m%d-%H%M%S')}"
    try:
        shutil.move(path, broken)
    except OSError:
        broken = path
    return broken


def load_json(path: str, factory) -> dict:
    """
    อ่านไฟล์ JSON แล้ว normalize ให้ครบ field
    - ไฟล์ไม่มี → คืนค่าเริ่มต้น (factory) แล้วเขียนลงดิสก์เลย
    - ไฟล์เสีย → ลองกู้จาก .bak → ไม่ได้ก็ย้ายไฟล์เสียเก็บ แล้วเริ่มใหม่
    """
    with _THREAD_LOCK:
        if not os.path.exists(path):
            data = factory()
            try:
                save_json(path, data)
            except StorageError:
                pass
            return data

        try:
            with open(path, "r", encoding="utf-8") as fh:
                return json.load(fh)  # ให้ผู้เรียก normalize เอง
        except (json.JSONDecodeError, UnicodeDecodeError, OSError):
            pass

        # ไฟล์เสีย → เก็บไฟล์เสียไว้เป็นหลักฐานก่อนเสมอ (ห้ามลบ ห้ามทับ)
        broken = _quarantine(path)

        # ลองกู้จาก backup ล่าสุด (.bak) แล้วค่อย .bak2
        for backup in (path + ".bak", path + ".bak2"):
            if not os.path.exists(backup):
                continue
            try:
                with open(backup, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
            except (json.JSONDecodeError, UnicodeDecodeError, OSError):
                continue
            _warn(
                f"⚠️  ไฟล์ {os.path.basename(path)} เสีย → กู้คืนจาก "
                f"{os.path.basename(backup)} แล้ว\n"
                f"    (ไฟล์เสียเก็บไว้ที่ {os.path.basename(broken)} — "
                "ข้อมูลที่บันทึกล่าสุดอาจหาย ให้ตรวจดูครับ)"
            )
            save_json(path, data)
            return data

        _warn(
            f"⚠️  ไฟล์ {os.path.basename(path)} อ่านไม่ได้ และไม่มีไฟล์สำรอง "
            f"→ ย้ายไปเก็บที่ {os.path.basename(broken)} แล้วเริ่มไฟล์ใหม่"
        )
        data = factory()
        save_json(path, data)
        return data


def save_json(path: str, data: Any) -> None:
    """
    เขียน JSON แบบ atomic:
    เขียนลง .tmp ก่อน → เก็บของเก่าเป็น .bak → os.replace ทับ
    ถ้าเขียนไม่สำเร็จ ไฟล์เดิมยังอยู่ครบ
    """
    with _THREAD_LOCK:
        directory = os.path.dirname(path) or "."
        os.makedirs(directory, exist_ok=True)
        tmp = path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            if os.path.exists(path):
                # เก็บสองชั้น: .bak (ก่อนหน้า) และ .bak2 (ก่อนหน้านั้น)
                try:
                    if os.path.exists(path + ".bak"):
                        shutil.copy2(path + ".bak", path + ".bak2")
                    shutil.copy2(path, path + ".bak")
                except OSError:
                    pass
            os.replace(tmp, path)
        except OSError as exc:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            raise StorageError(f"บันทึกไฟล์ไม่สำเร็จ: {path} ({exc})") from exc


def _warn(message: str) -> None:
    """เตือนผู้ใช้ทาง stderr (ไม่พังโปรแกรม)"""
    try:
        print(message, file=sys.stderr)
    except (OSError, ValueError):
        pass


# ---------------------------------------------------------------
# 3) ตัวโหลด/บันทึกชุดข้อมูลทั้ง 4 ชั้น
# ---------------------------------------------------------------
def load_all() -> dict:
    """โหลดทุกไฟล์ — คืน dict ที่มี key memory/knowledge/skills/user"""
    C.ensure_memory_dir()
    memory = schema.normalize_memory(load_json(C.MEMORY_PATH, schema.new_memory))
    knowledge = schema.normalize_knowledge(load_json(C.KNOWLEDGE_PATH, schema.new_knowledge))
    skills = schema.normalize_skills(load_json(C.SKILLS_PATH, schema.new_skills))
    user = schema.normalize_user(load_json(C.USER_PATH, schema.new_user))
    return {"memory": memory, "knowledge": knowledge, "skills": skills, "user": user}


def save_memory(memory: dict) -> None:
    memory["updated"] = C.stamp()
    save_json(C.MEMORY_PATH, memory)


def save_knowledge(knowledge: dict) -> None:
    knowledge["updated"] = C.stamp()
    save_json(C.KNOWLEDGE_PATH, knowledge)


def save_skills(skills: dict) -> None:
    skills["updated"] = C.stamp()
    save_json(C.SKILLS_PATH, skills)


def save_user(user: dict) -> None:
    user["updated"] = C.stamp()
    save_json(C.USER_PATH, user)


def save_all(db: dict) -> None:
    """บันทึกทั้ง 4 ชั้น (เรียกตอนออกจากโปรแกรม)"""
    save_knowledge(db["knowledge"])
    save_skills(db["skills"])
    save_memory(db["memory"])
    save_user(db["user"])


# ---------------------------------------------------------------
# 4) ส่งออกเป็นข้อความอ่านง่าย (สำหรับ /export และสำรองขึ้น GitHub)
# ---------------------------------------------------------------
def export_text(db: dict) -> str:
    """แปลงคลังความรอบเป็นข้อความอ่านง่ายในมือถือ"""
    knowledge = db["knowledge"]
    skills = db["skills"]
    user = db["user"]
    items = knowledge.get("items", [])
    lines: list[str] = []
    add = lines.append

    add("=" * 52)
    add(f"{C.APP_NAME} — คลังความรู้สำรอง (Export)")
    add(f"เจ้าของ: {user.get('name', C.OWNER_NAME)} | {user.get('studio', C.STUDIO)}")
    add(f"ส่งออกเมื่อ: {C.thai_datetime(C.stamp())}")
    add(f"ความรู้ทั้งหมด: {len(items)} รายการ | สกิล: {len(skills.get('items', []))} รายการ")
    add("=" * 52)
    add("")

    if not items:
        add("(ยังไม่มีความรู้ในคลังครับ)")
    for index, item in enumerate(items, 1):
        add(f"[{index}] {item.get('topic', 'ไม่มีหัวข้อ')}")
        if item.get("question"):
            add(f"    คำถาม : {item['question']}")
        answer = item.get("answer", "").replace("\n", "\n             ")
        add(f"    คำตอบ : {answer}")
        source = C.SOURCE_LABEL_TH.get(item.get("source", ""), item.get("source", ""))
        add(
            f"    ที่มา   : {source} | สอนโดย {item.get('taught_by', '')}"
            f" | ความมั่นใจ {item.get('confidence', 0)}%"
        )
        add(f"    เมื่อ    : {C.thai_datetime(item.get('time'))}")
        add("")

    skill_items = skills.get("items", [])
    if skill_items:
        add("-" * 52)
        add("สกิลที่เรียนรู้")
        add("-" * 52)
        for index, skill in enumerate(skill_items, 1):
            add(f"[{index}] {skill.get('skill_name', '')}")
            for step_no, step in enumerate(skill.get("steps", []), 1):
                add(f"    {step_no}. {step}")
            if skill.get("examples"):
                add(f"    ตัวอย่าง: {' / '.join(skill['examples'])}")
            add(f"    เมื่อ: {C.thai_datetime(skill.get('time'))}")
            add("")

    add("=" * 52)
    add("จบไฟล์ — เก็บไฟล์นี้ไว้สำรอง หรือ push ขึ้น GitHub ได้เลยครับพี่")
    add("=" * 52)
    return "\n".join(lines)


def write_export(db: dict) -> str:
    """เขียนไฟล์สำรอง knowledge_backup.txt แล้วคืน path"""
    text = export_text(db)
    C.ensure_memory_dir()
    with open(C.BACKUP_PATH, "w", encoding="utf-8") as fh:
        fh.write(text + "\n")
    return C.BACKUP_PATH


def get_memory_metrics() -> dict[str, Any]:
    """ติดตามขนาดไฟล์ความรู้และแคช (RAM & Storage Efficiency Monitoring)"""
    paths = {
        "knowledge": C.KNOWLEDGE_PATH,
        "memory": C.MEMORY_PATH,
        "skills": C.SKILLS_PATH,
        "user": C.USER_PATH,
        "osiris_briefs": os.path.join(C.BASE_DIR, ".cache", "osiris_briefs.json"),
    }
    metrics: dict[str, Any] = {}
    total_bytes = 0
    for name, path in paths.items():
        exists = os.path.exists(path)
        size_bytes = os.path.getsize(path) if exists else 0
        total_bytes += size_bytes
        metrics[name] = {
            "path": path,
            "exists": exists,
            "size_bytes": size_bytes,
            "size_kb": round(size_bytes / 1024, 2),
        }
    return {
        "files": metrics,
        "total_bytes": total_bytes,
        "total_kb": round(total_bytes / 1024, 2),
        "checked_at": C.stamp(),
    }
