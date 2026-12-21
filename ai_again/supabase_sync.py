# -*- coding: utf-8 -*-
"""
supabase_sync.py — ซิงค์ความรู้ RCMB ขึ้น Supabase (คลาวด์)
===============================================================
หลักการสำคัญที่สุด: **มือถือคือต้นทาง (source of truth) เสมอ**

- RCMB ทำงาน offline ได้ 100% เหมือนเดิม (JSON ในเครื่อง)
- ซิงค์เป็น "ทางเลือก" — เน็ตหลุด/เซิร์ฟเวอร์ล่ม ก็ไม่กระทบการเรียนรู้
- ถ้าซิงค์ไม่สำเร็จ → จดไว้ในคิว `memory/sync_queue.json` แล้วลองใหม่ครั้งหน้า
  **ห้ามทิ้งความรู้ที่พี่สอนไปแล้วเด็ดขาด**

ทำไมต้อง stdlib ล้วน: รันใน Termux ต้องไม่ pip install อะไร
(ใช้ urllib.request แทน requests)

การตั้งค่า (ทำครั้งเดียว):
    export AI_AGAIN_SUPABASE_URL="https://whomuaclbjixxnttpdbs.supabase.co"
    export AI_AGAIN_SUPABASE_KEY="<publishable key>"
    export AI_AGAIN_DEVICE_ID="pboy-termux"
    export AI_AGAIN_DEVICE_TOKEN="<token สุ่มจาก /คลาวด์ ตั้งค่า>"

ความปลอดภัย:
- publishable key ฝังในแอปได้ (เป็น public key อยู่แล้ว)
- device token คือความลับจริง → สุ่ม 32 ไบต์, เซิร์ฟเวอร์เก็บแค่ sha256
- ไม่มีทางลบข้อมูลบนคลาวด์โดยไม่ตั้งใจ (ต้องสั่ง /คลาวด์ ลบ ชัดเจน)
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import ssl
import unicodedata
import urllib.error
import urllib.request
from urllib.parse import urlsplit

import config as C
import storage

TIMEOUT_SECONDS = 20
MAX_ITEMS_PER_PUSH = 100
QUEUE_NAME = "sync_queue.json"

_ENV_URL = "AI_AGAIN_SUPABASE_URL"
_ENV_KEY = "AI_AGAIN_SUPABASE_KEY"
_ENV_DEVICE = "AI_AGAIN_DEVICE_ID"
_ENV_TOKEN = "AI_AGAIN_DEVICE_TOKEN"
SUPABASE_PROJECTS_URL = "https://supabase.com/dashboard/projects"
SUPABASE_API_KEYS_GUIDE_URL = "https://supabase.com/docs/guides/api/api-keys"


# ==============================================================
# 1) การตั้งค่า
# ==============================================================
def config_status() -> dict:
    """ตรวจว่าตั้งค่าครบหรือยัง โดยไม่คืน token หรือ URL ที่ฝังข้อมูลลับ"""
    raw_url = (os.environ.get(_ENV_URL) or "").strip()
    key = (os.environ.get(_ENV_KEY) or "").strip()
    device = (os.environ.get(_ENV_DEVICE) or "").strip()
    token = (os.environ.get(_ENV_TOKEN) or "").strip()

    url = ""
    url_valid = False
    if raw_url and not any(
        char.isspace() or unicodedata.category(char) in {"Cc", "Cs", "Cf"}
        for char in raw_url
    ):
        try:
            parts = urlsplit(raw_url)
            url_valid = bool(
                parts.scheme.casefold() == "https"
                and parts.hostname
                and not parts.username
                and not parts.password
                and parts.port in (None, 443)
                and parts.path in ("", "/")
                and not parts.query
                and not parts.fragment
                and "?" not in raw_url
                and "#" not in raw_url
            )
        except ValueError:
            url_valid = False
    if url_valid:
        url = raw_url.rstrip("/")

    missing = []
    if not url_valid:
        missing.append(_ENV_URL + " (ต้องเป็น HTTPS root URL ไม่มี userinfo/query/fragment)")
    if not key:
        missing.append(_ENV_KEY)
    if not device:
        missing.append(_ENV_DEVICE)
    if not token:
        missing.append(_ENV_TOKEN)

    return {
        "configured": not missing,
        "missing": missing,
        "url": url,
        "device_id": device,
        "token_hint": "ตั้งแล้ว" if token else "",
    }


def generate_device_token() -> str:
    """
    สร้าง token ใหม่ 32 ไบต์ (ปลอดภัยด้วย secrets ไม่ใช่ random)
    ผู้ใช้ต้องเอาไปบันทึกในตาราง ai_again_devices เอง (ดู /คลาวด์ ตั้งค่า)
    """
    return secrets.token_urlsafe(32)


def token_sha256(token: str) -> str:
    """คำนวณ sha256 ของ token — ใช้ตอนเพิ่มอุปกรณ์ในฐานข้อมูล"""
    return hashlib.sha256(str(token).encode("utf-8")).hexdigest()


# ==============================================================
# 2) ตัวเรียก REST (stdlib เท่านั้น)
# ==============================================================
class SyncError(RuntimeError):
    """ข้อผิดพลาดที่ผู้ใช้ควรเห็นข้อความ"""


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Never forward Supabase API/device credentials to a redirected host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _rpc(function_name: str, payload: dict) -> dict:
    """เรียก PostgREST RPC แล้วคืน JSON"""
    status = config_status()
    if not status["configured"]:
        raise SyncError(
            "ยังตั้งค่าคลาวด์ไม่ครบ: " + ", ".join(status["missing"])
        )

    url = f"{status['url']}/rest/v1/rpc/{function_name}"
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "apikey": os.environ[_ENV_KEY].strip(),
            "Authorization": f"Bearer {os.environ[_ENV_KEY].strip()}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )

    context = ssl.create_default_context()
    opener = urllib.request.build_opener(
        _NoRedirectHandler(),
        urllib.request.HTTPSHandler(context=context),
    )
    try:
        with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
            raw = response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        if 300 <= exc.code < 400:
            try:
                exc.close()
            except Exception:  # noqa: BLE001
                pass
            raise SyncError("Supabase ส่ง redirect; คำขอถูกบล็อกเพื่อป้องกันส่ง credentials ต่อ") from None
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:300]
        except Exception:  # noqa: BLE001
            pass
        raise SyncError(_explain_http_error(exc.code, detail)) from exc
    except urllib.error.URLError as exc:
        raise SyncError(f"ต่อเน็ตไม่ได้ครับ ({exc.reason}) — ข้อมูลในเครื่องยังอยู่ครบ") from exc
    except TimeoutError as exc:
        raise SyncError("เซิร์ฟเวอร์ตอบช้าเกิน 20 วินาที — ลองใหม่ทีหลังครับ") from exc

    try:
        return json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError as exc:
        raise SyncError("อ่านคำตอบจากเซิร์ฟเวอร์ไม่ได้") from exc


def _explain_http_error(code: int, detail: str) -> str:
    """แปลง error code เป็นภาษาที่พี่บอยอ่านรู้เรื่อง"""
    if "ai_again_invalid_credentials" in detail:
        return "token ของเครื่องนี้ไม่ถูกต้องหรือถูกยกเลิกแล้วครับ (ดู /คลาวด์ ตั้งค่า)"
    if "ai_again_daily_limit_reached" in detail:
        return "ซิงค์ครบโควตาวันนี้แล้วครับ (กันการใช้งานผิดปกติ) ลองใหม่พรุ่งนี้"
    if code == 404:
        return "ยังไม่ได้สร้างตาราง ai_again_* ใน Supabase ครับ (ต้องรัน migration ก่อน)"
    if code in (401, 403):
        return (
            "Supabase ปฏิเสธ API key หรือสิทธิ์ครับ ตรวจว่า URL กับ key มาจาก project เดียวกัน, "
            "ใช้ publishable key (ไม่ใช้ service_role/secret key) และตรวจ migration/RPC permissions. "
            f"คู่มือ key: {SUPABASE_API_KEYS_GUIDE_URL}; Dashboard: {SUPABASE_PROJECTS_URL}"
        )
    if code == 429:
        return "ถูกจำกัดความถี่ครับ รอสักครู่แล้วลองใหม่"
    if code >= 500:
        return f"เซิร์ฟเวอร์ Supabase มีปัญหาชั่วคราว ({code})"
    return f"ซิงค์ไม่สำเร็จ (HTTP {code}) {detail[:120]}"


# ==============================================================
# 3) แปลงข้อมูลระหว่าง knowledge.json ↔ แถวในฐานข้อมูล
# ==============================================================
def revision_of(item: dict) -> int:
    """อ่านเลข revision (ถ้าไม่มีให้เริ่มที่ 1)"""
    try:
        return max(1, int(item.get("revision", 1)))
    except (TypeError, ValueError):
        return 1


def to_row(item: dict) -> dict:
    """แปลงความรู้ 1 รายการในเครื่อง → payload สำหรับ RPC"""
    return {
        "item_id": str(item.get("id", ""))[:64],
        "topic": str(item.get("topic", ""))[:300],
        "question": str(item.get("question", ""))[:500],
        "answer": str(item.get("answer", ""))[:8000],
        "source": str(item.get("source", "manual"))[:40],
        "taught_by": str(item.get("taught_by", ""))[:120],
        "confidence": int(item.get("confidence", 70)),
        "tags": [str(t) for t in item.get("tags", [])][:20],
        "taught_at": item.get("time") or C.stamp(),
        "revision": revision_of(item),
        "visibility": "public" if item.get("visibility") == "public" else "private",
    }


def from_row(row: dict) -> dict:
    """แปลงแถวจากคลาวด์ → ความรู้ในเครื่อง (ใช้ตอน pull)"""
    return {
        "id": row.get("item_id", ""),
        "topic": row.get("topic", ""),
        "question": row.get("question", ""),
        "answer": row.get("answer", ""),
        "source": row.get("source", "manual"),
        "taught_by": row.get("taught_by", C.OWNER_NAME),
        "time": row.get("taught_at") or C.stamp(),
        "updated": row.get("updated_at") or C.stamp(),
        "confidence": int(row.get("confidence", 70)),
        "tags": list(row.get("tags") or []),
        "hits": 0,
        "last_used": None,
    }


# ==============================================================
# 4) คิวรอซิงค์ (กันข้อมูลหายเมื่อเน็ตหลุด)
# ==============================================================
def _queue_path() -> str:
    return os.path.join(C.MEMORY_DIR, QUEUE_NAME)


def load_queue() -> list[dict]:
    """อ่านคิวที่ยังซิงค์ไม่สำเร็จ"""
    path = _queue_path()
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def save_queue(items: list[dict]) -> None:
    """บันทึกคิว (เก็บไม่เกิน 500 รายการ)"""
    C.ensure_memory_dir()
    path = _queue_path()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(items[-500:], fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def enqueue(item_ids: list[str]) -> int:
    """เพิ่ม id ที่ยังซิงค์ไม่สำเร็จเข้าคิว (ไม่ซ้ำ)"""
    queue = load_queue()
    known = {entry.get("item_id") for entry in queue}
    added = 0
    for item_id in item_ids:
        if item_id and item_id not in known:
            queue.append({"item_id": item_id, "queued_at": C.stamp(), "attempts": 0})
            added += 1
    if added:
        save_queue(queue)
    return added


def dequeue(item_ids: list[str]) -> int:
    """เอาออกจากคิวเมื่อซิงค์สำเร็จ"""
    done = set(item_ids)
    queue = load_queue()
    kept = [entry for entry in queue if entry.get("item_id") not in done]
    removed = len(queue) - len(kept)
    if removed:
        save_queue(kept)
    return removed


# ==============================================================
# 5) คำสั่งหลัก: push / pull / stats / delete
# ==============================================================
def push(db: dict, only_queued: bool = False) -> dict:
    """
    อัปความรู้ขึ้นคลาวด์
    คืน {"ok", "pushed", "conflicts", "skipped", "conflict_details", "queued_left"}
    """
    knowledge_items = db["knowledge"].get("items", [])
    if only_queued:
        wanted = {entry.get("item_id") for entry in load_queue()}
        knowledge_items = [i for i in knowledge_items if i.get("id") in wanted]

    rows = [to_row(item) for item in knowledge_items if item.get("id")]
    if not rows:
        return {"ok": True, "pushed": 0, "conflicts": 0, "skipped": 0,
                "conflict_details": [], "queued_left": len(load_queue()), "note": "ไม่มีอะไรต้องซิงค์"}

    total_pushed = 0
    total_conflicts = 0
    total_skipped = 0
    conflict_details: list[dict] = []
    pushed_ids: list[str] = []

    # แบ่งส่งทีละก้อน (เซิร์ฟเวอร์จำกัด 500 แต่ส่งน้อย ๆ ปลอดภัยกว่า)
    for start in range(0, len(rows), MAX_ITEMS_PER_PUSH):
        chunk = rows[start:start + MAX_ITEMS_PER_PUSH]
        status = config_status()
        result = _rpc(
            "ai_again_push_knowledge",
            {
                "p_device_id": status["device_id"],
                "p_token": (os.environ.get(_ENV_TOKEN) or "").strip(),
                "p_items": chunk,
                "p_app_version": C.VERSION,
            },
        )
        total_pushed += int(result.get("pushed", 0))
        total_conflicts += int(result.get("conflicts", 0))
        total_skipped += int(result.get("skipped", 0))
        conflict_details.extend(result.get("conflict_details") or [])
        # รายการที่ไม่ติด conflict = ขึ้นคลาวด์แล้ว เอาออกจากคิวได้
        conflict_ids = {c.get("item_id") for c in (result.get("conflict_details") or [])}
        pushed_ids.extend([r["item_id"] for r in chunk if r["item_id"] not in conflict_ids])

    if pushed_ids:
        dequeue(pushed_ids)
    # รายการที่ติด conflict → เก็บเข้าคิวไว้ให้พี่บอยตัดสิน
    if conflict_details:
        enqueue([c.get("item_id") for c in conflict_details if c.get("item_id")])

    return {
        "ok": True,
        "pushed": total_pushed,
        "conflicts": total_conflicts,
        "skipped": total_skipped,
        "conflict_details": conflict_details,
        "queued_left": len(load_queue()),
    }


def pull(db: dict, since: str | None = None) -> dict:
    """
    ดึงความรู้จากคลาวด์ลงเครื่อง
    - ไม่ทับของในเครื่องถ้าของในเครื่อง revision สูงกว่า
    - ความรู้ที่ถูกลบบนคลาวด์ (tombstone) → ลบในเครื่องด้วย (เฉพาะที่ revision สูงกว่า)
    """
    status = config_status()
    result = _rpc(
        "ai_again_pull_knowledge",
        {
            "p_device_id": status["device_id"],
            "p_token": (os.environ.get(_ENV_TOKEN) or "").strip(),
            "p_since": since,
            "p_limit": 500,
        },
    )

    items = db["knowledge"].setdefault("items", [])
    index = {item.get("id"): item for item in items}
    added = 0
    updated = 0
    skipped = 0
    removed = 0

    for row in result.get("items") or []:
        item_id = row.get("item_id")
        if not item_id:
            continue
        server_rev = int(row.get("revision") or 1)
        local = index.get(item_id)

        if row.get("deleted_at"):
            # ถูกลบบนคลาวด์ — ลบในเครื่องเฉพาะเมื่อคลาวด์ใหม่กว่า
            if local and server_rev >= revision_of(local):
                items.remove(local)
                index.pop(item_id, None)
                removed += 1
            else:
                skipped += 1
            continue

        fresh = from_row(row)
        fresh["revision"] = server_rev

        if local is None:
            items.append(fresh)
            index[item_id] = fresh
            added += 1
        elif server_rev > revision_of(local):
            local.update({k: v for k, v in fresh.items() if k != "id"})
            updated += 1
        else:
            skipped += 1

    if added or updated or removed:
        storage.save_knowledge(db["knowledge"])

    return {
        "ok": True,
        "added": added,
        "updated": updated,
        "removed": removed,
        "skipped": skipped,
        "count": len(result.get("items") or []),
        "server_time": result.get("server_time"),
    }


def stats() -> dict:
    """ดูสถิติบนคลาวด์"""
    status = config_status()
    return _rpc(
        "ai_again_stats",
        {
            "p_device_id": status["device_id"],
            "p_token": (os.environ.get(_ENV_TOKEN) or "").strip(),
        },
    )


def delete_remote(item_id: str, reason: str = "owner_forget") -> dict:
    """ลบบนคลาวด์ (เก็บเป็น tombstone — ย้อนดูได้)"""
    status = config_status()
    return _rpc(
        "ai_again_delete_knowledge",
        {
            "p_device_id": status["device_id"],
            "p_token": (os.environ.get(_ENV_TOKEN) or "").strip(),
            "p_item_id": item_id,
            "p_reason": reason,
        },
    )


# ==============================================================
# 6) ตัวช่วยแสดงผล / ตั้งค่า
# ==============================================================
def setup_instructions() -> str:
    """บอกวิธีตั้งค่าครั้งแรก (ภาษาไทย)"""
    token = generate_device_token()
    device = "pboy-termux"
    return (
        "☁️ วิธีตั้งค่าคลาวด์ (ทำครั้งเดียว)\n"
        "\n"
        f"1) สร้าง/เลือก project ใน Supabase Dashboard: {SUPABASE_PROJECTS_URL}\n"
        "   หา Project URL และ publishable key ใน project settings; คู่มือ key: "
        f"{SUPABASE_API_KEYS_GUIDE_URL}\n"
        "   ใช้ publishable key เท่านั้น — ห้ามใช้ secret/service_role key; ตรวจ RLS/SQL policy ก่อนซิงค์\n"
        "\n"
        "2) ตั้งค่า environment ใน Termux หรือใช้ /ตั้งค่า ตั้ง ทีละค่า:\n"
        f"   export AI_AGAIN_SUPABASE_URL=\"https://whomuaclbjixxnttpdbs.supabase.co\"\n"
        "   export AI_AGAIN_SUPABASE_KEY=\"<publishable key จาก Supabase dashboard>\"\n"
        f"   export AI_AGAIN_DEVICE_ID=\"{device}\"\n"
        f"   export AI_AGAIN_DEVICE_TOKEN=\"{token}\"\n"
        "   (เก็บ token นี้ไว้ให้ดี — ไม่ต้องส่งให้ใคร)\n"
        "\n"
        "3) เพิ่มเครื่องนี้ในฐานข้อมูล (รันใน Supabase SQL editor):\n"
        "   INSERT INTO public.ai_again_devices (device_id, label, token_sha256)\n"
        f"   VALUES ('{device}', 'มือถือพี่บอย',\n"
        f"           '{token_sha256(token)}');\n"
        "\n"
        "4) ทดสอบ:  /คลาวด์ ตรวจ\n"
        "\n"
        "หมายเหตุ: token ด้านบนสร้างใหม่ทุกครั้งที่เปิดหน้านี้\n"
        "ถ้าสร้างใหม่แล้ว ให้ UPDATE token_sha256 ในตารางให้ตรงกัน"
    )


def pending_count() -> int:
    """จำนวนรายการที่ยังซิงค์ไม่สำเร็จ"""
    return len(load_queue())
