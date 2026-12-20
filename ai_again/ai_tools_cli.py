# -*- coding: utf-8 -*-
"""Explicit CLI access to PublicAI's public model catalog.

This module only lists model IDs from the fixed `/v1/models` endpoint. It does
not send user prompts, API keys, or RCMB memory, and it never follows redirects.
The network request happens only when the user explicitly runs the CLI/command.
"""

from __future__ import annotations

import json
import re
import socket
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

API_URL = "https://api.publicai.co/v1/models"
API_HOST = "api.publicai.co"
API_PATH = "/v1/models"
USER_AGENT = "RCMB/2.0.0 (AI tools CLI; public model catalog)"
REQUEST_TIMEOUT_SECONDS = 8
MAX_RESPONSE_BYTES = 512 * 1024
MAX_MODELS = 200
_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}$")


class AIToolsError(RuntimeError):
    """Safe internal error code; provider response text is never returned."""


def _allowed_catalog_url(url: str) -> bool:
    try:
        parts = urlsplit(str(url or ""))
        return (
            parts.scheme.casefold() == "https"
            and (parts.hostname or "").casefold() == API_HOST
            and parts.port in (None, 443)
            and parts.path == API_PATH
            and not parts.username
            and not parts.password
            and not parts.query
            and not parts.fragment
        )
    except (TypeError, ValueError):
        return False


class _NoRedirectHandler(HTTPRedirectHandler):
    """The catalog URL is fixed; do not forward requests through redirects."""

    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        raise AIToolsError("redirect_rejected")


def _extract_model_ids(payload: object) -> list[str] | None:
    if isinstance(payload, list):
        entries = payload
    elif isinstance(payload, dict):
        entries = payload.get("data")
        if entries is None:
            entries = payload.get("models")
    else:
        return None
    if not isinstance(entries, list):
        return None

    model_ids: list[str] = []
    seen: set[str] = set()
    for entry in entries[:MAX_MODELS * 4]:
        if isinstance(entry, str):
            candidate = entry.strip()
        elif isinstance(entry, dict):
            raw_id = entry.get("id") or entry.get("name")
            candidate = raw_id.strip() if isinstance(raw_id, str) else ""
        else:
            continue
        if not candidate or not _MODEL_ID_RE.fullmatch(candidate) or candidate in seen:
            continue
        seen.add(candidate)
        model_ids.append(candidate)
        if len(model_ids) >= MAX_MODELS:
            break
    return model_ids


def list_models(*, allow_network: bool = True) -> dict:
    """Fetch a bounded list of public model IDs from PublicAI; no prompt or key is sent."""
    if not allow_network:
        return {"status": "disabled", "models": []}

    request = Request(
        API_URL,
        method="GET",
        headers={"Accept": "application/json", "User-Agent": USER_AGENT},
    )
    try:
        with build_opener(_NoRedirectHandler()).open(
            request, timeout=REQUEST_TIMEOUT_SECONDS,
        ) as response:
            status_code = getattr(response, "status", None)
            if status_code is None:
                status_code = getattr(response, "code", None)
            if isinstance(status_code, int) and not 200 <= status_code < 300:
                if 300 <= status_code < 400:
                    status = "redirect_rejected"
                elif status_code == 429:
                    status = "rate_limited"
                elif status_code in {401, 403}:
                    status = "access_denied"
                elif 500 <= status_code < 600:
                    status = "provider_unavailable"
                else:
                    status = "http_error"
                return {"status": status, "models": []}
            if not _allowed_catalog_url(response.geturl()):
                raise AIToolsError("redirect_rejected")
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                return {"status": "response_too_large", "models": []}
            try:
                payload = json.loads(raw.decode("utf-8-sig"))
            except (UnicodeDecodeError, ValueError):
                return {"status": "invalid_response", "models": []}
            model_ids = _extract_model_ids(payload)
            if model_ids is None:
                return {"status": "invalid_response", "models": []}
            return {"status": "ok", "models": model_ids}
    except AIToolsError as exc:
        return {"status": str(exc), "models": []}
    except HTTPError as exc:
        if exc.code == 429:
            status = "rate_limited"
        elif exc.code in {401, 403}:
            status = "access_denied"
        elif exc.code is not None and 500 <= exc.code <= 599:
            status = "provider_unavailable"
        else:
            status = "http_error"
        return {"status": status, "models": []}
    except (URLError, socket.timeout, TimeoutError, OSError):
        return {"status": "unavailable", "models": []}


def format_result(result: dict) -> str:
    """Format only validated model IDs or safe error codes."""
    status = str(result.get("status") or "unavailable")
    if status == "ok":
        raw_models = result.get("models", [])
        if not isinstance(raw_models, list):
            raw_models = []
        models: list[str] = []
        seen: set[str] = set()
        for candidate in raw_models:
            if (
                isinstance(candidate, str)
                and _MODEL_ID_RE.fullmatch(candidate)
                and candidate not in seen
            ):
                seen.add(candidate)
                models.append(candidate)
                if len(models) >= MAX_MODELS:
                    break
        if not models:
            return "PublicAI ตอบกลับแล้ว แต่ยังไม่มี model ID ให้แสดงครับ"
        lines = [f"🧰 AI Tools CLI — PublicAI มี {len(models)} models:"]
        lines.extend(f"   • {model}" for model in models)
        return "\n".join(lines)

    messages = {
        "disabled": "ปิดการเรียกเครือข่ายไว้ครับ",
        "redirect_rejected": "PublicAI ส่ง redirect ที่ RCMB ไม่ยอมตามเพื่อความปลอดภัยครับ",
        "response_too_large": "รายการ models จาก PublicAI ใหญ่เกินขนาดที่กำหนดครับ",
        "invalid_response": "PublicAI ส่ง JSON หรือรูปแบบรายการ models ที่ RCMB อ่านไม่ได้ครับ",
        "rate_limited": "PublicAI จำกัดคำขอชั่วคราว ลองใหม่ภายหลังครับ",
        "access_denied": "PublicAI ปฏิเสธการเข้าถึงรายการ models ครับ",
        "provider_unavailable": "PublicAI ยังไม่พร้อมให้บริการชั่วคราวครับ",
        "http_error": "PublicAI ตอบ HTTP error ที่ไม่รองรับครับ",
        "unavailable": "ติดต่อ api.publicai.co ไม่ได้ครับ ตรวจเครือข่าย/DNS แล้วลองใหม่",
    }
    return messages.get(status, "ดึงรายการ models จาก PublicAI ไม่สำเร็จครับ")
