# -*- coding: utf-8 -*-
"""
public_ai.py — opt-in, no-user-key analysis via AI Horde's public chat front.
=============================================================================

- Uses the documented OpenAI-compatible endpoint at oai.aihorde.net.
- Sends no Authorization header and reads live model IDs from the public model catalog.
- Sends only the current, privacy-screened question; never chat history or owner memory.
- Does not persist generated answers; treat output as unverified and possibly slow.
"""

from __future__ import annotations

import html
import json
import os
import re
import unicodedata
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import config as C
import wikipedia_research as wiki_policy

BASE_URL = "https://oai.aihorde.net/v1"
API_HOST = "oai.aihorde.net"
MODELS_PATH = "/v1/models"
CHAT_PATH = "/v1/chat/completions"
ENABLE_ENV = "AI_AGAIN_PUBLIC_AI"
MAX_QUERY_CHARS = wiki_policy.MAX_QUERY_CHARS
MAX_MODEL_CHOICES = 5
MAX_MODELS_RESPONSE_BYTES = 512 * 1024
MAX_CHAT_RESPONSE_BYTES = 256 * 1024
MAX_ANSWER_CHARS = 4_000
MODEL_TIMEOUT_SECONDS = 10
CHAT_TIMEOUT_SECONDS = 60
USER_AGENT = "RCMB/2.0.0 (opt-in public AI; no user API key)"
SYSTEM_PROMPT = (
    "Answer in the same language as the user's question. Be concise and clear, usually in one to three short sentences. "
    "If the wording is unclear or may contain a typo, ask one brief clarification instead of guessing. "
    "Do not repeat phrases or sentences. Do not claim to have checked live sources. If uncertain, say so."
)
_UNSAFE_BIDI = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u200b\u200e\u200f")
_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,159}$")


class PublicAIError(RuntimeError):
    """Safe internal error code; response bodies and user prompts are never included."""


def is_enabled() -> bool:
    """Require an explicit affirmative opt-in before sending prompts to the public service."""
    return os.environ.get(ENABLE_ENV, "").strip().casefold() in {"1", "true", "on", "yes"}


def config_status() -> dict:
    enabled = is_enabled()
    return {
        "provider": "AI Horde public chat",
        "enabled": enabled,
        "requires_api_key": False,
        "ready": enabled,
    }


def _allowed_endpoint_url(url: str, path: str) -> bool:
    try:
        parts = urlsplit(str(url or ""))
        return (
            parts.scheme.casefold() == "https"
            and (parts.hostname or "").casefold() == API_HOST
            and parts.port in (None, 443)
            and parts.path == path
            and not parts.username
            and not parts.password
            and not parts.query
            and not parts.fragment
        )
    except (TypeError, ValueError):
        return False


class _NoRedirectHandler(HTTPRedirectHandler):
    """The provider endpoints are fixed; do not forward prompts through redirects."""

    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        raise PublicAIError("redirect_rejected")


def _request_json(
    path: str,
    *,
    method: str,
    payload: dict | None = None,
) -> dict:
    if path not in {MODELS_PATH, CHAT_PATH}:
        raise PublicAIError("invalid_endpoint")
    if method not in {"GET", "POST"} or (method == "GET") != (payload is None):
        raise PublicAIError("invalid_request")
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8") if payload is not None else None
    request = Request(
        BASE_URL + path.removeprefix("/v1"),
        data=body,
        method=method,
        headers={
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
            "X-Title": "RCMB v2.0.0",
            **({"Content-Type": "application/json"} if body is not None else {}),
        },
    )
    max_bytes = MAX_MODELS_RESPONSE_BYTES if method == "GET" else MAX_CHAT_RESPONSE_BYTES
    timeout = MODEL_TIMEOUT_SECONDS if method == "GET" else CHAT_TIMEOUT_SECONDS
    opener = build_opener(_NoRedirectHandler())
    try:
        with opener.open(request, timeout=timeout) as response:
            if not _allowed_endpoint_url(response.geturl(), path):
                raise PublicAIError("redirect_rejected")
            raw = response.read(max_bytes + 1)
            if len(raw) > max_bytes:
                raise PublicAIError("response_too_large")
            try:
                decoded = json.loads(raw.decode("utf-8-sig"))
            except (UnicodeDecodeError, ValueError):
                raise PublicAIError("invalid_response") from None
            if not isinstance(decoded, dict):
                raise PublicAIError("invalid_response")
            return decoded
    except PublicAIError:
        raise
    except HTTPError as exc:
        code = int(exc.code)
        exc.close()
        if code == 429:
            raise PublicAIError("rate_limited") from None
        if code == 503:
            raise PublicAIError("busy") from None
        if code in {401, 403}:
            raise PublicAIError("service_restricted") from None
        raise PublicAIError("unavailable") from None
    except (URLError, TimeoutError, OSError):
        raise PublicAIError("unavailable") from None


def _valid_model_id(value: object) -> str:
    model_id = str(value or "").strip()
    if not _MODEL_ID_RE.fullmatch(model_id) or ":" in model_id:
        return ""
    return model_id


def _select_models(payload: object) -> list[str]:
    """Prefer live models with shorter queue-per-worker ratios; cap choices at five."""
    if not isinstance(payload, dict) or payload.get("error"):
        return []
    rows = payload.get("data")
    if not isinstance(rows, list):
        return []
    ranked: list[tuple[float, int, str]] = []
    seen: set[str] = set()
    for index, row in enumerate(rows[:500]):
        if not isinstance(row, dict):
            continue
        model_id = _valid_model_id(row.get("id"))
        if not model_id or model_id in seen:
            continue
        seen.add(model_id)
        horde = row.get("x_horde") if isinstance(row.get("x_horde"), dict) else {}
        try:
            workers = max(0, int(horde.get("workers", 0)))
        except (TypeError, ValueError):
            workers = 0
        try:
            queued = max(0, int(horde.get("queued", 0)))
        except (TypeError, ValueError):
            queued = 0
        # /models lists available models. If worker metadata is present, skip stale entries.
        if "workers" in horde and workers == 0:
            continue
        queue_score = queued / max(1, workers) if "queued" in horde or "workers" in horde else float(index)
        ranked.append((queue_score, index, model_id))
    ranked.sort()
    return [model_id for _score, _index, model_id in ranked[:MAX_MODEL_CHOICES]]


def _fetch_models() -> list[str]:
    payload = _request_json(MODELS_PATH, method="GET")
    models = _select_models(payload)
    if not models:
        raise PublicAIError("no_models")
    return models


def _clean_answer(value: object, limit: int = MAX_ANSWER_CHARS) -> str:
    raw = html.unescape(str(value or ""))
    raw = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", raw)
    visible: list[str] = []
    for char in raw:
        category = unicodedata.category(char)
        if char in _UNSAFE_BIDI or category == "Cs" or (category == "Cc" and char not in "\n\r\t"):
            visible.append(" ")
        else:
            visible.append(char)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in "".join(visible).splitlines()]
    return "\n".join(line for line in lines if line)[:limit].strip()


def _content_text(value: object) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts = [
            str(part.get("text", ""))
            for part in value
            if isinstance(part, dict) and part.get("type", "text") == "text"
        ]
        return "\n".join(part for part in parts if part)
    return ""


def _decode_completion(payload: object) -> dict:
    if not isinstance(payload, dict) or payload.get("error"):
        raise PublicAIError("invalid_response")
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise PublicAIError("invalid_response")
    message = choices[0].get("message")
    if not isinstance(message, dict):
        raise PublicAIError("invalid_response")
    answer = _clean_answer(_content_text(message.get("content")))
    if not answer:
        raise PublicAIError("empty_response")
    model = _valid_model_id(payload.get("model"))
    return {
        "status": "found",
        "answer": answer,
        "model": model,
        "fetched_at": C.stamp(),
    }


def _fetch_completion(models: list[str], query: str) -> dict:
    payload = {
        "models": models[:MAX_MODEL_CHOICES],
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": query},
        ],
        "max_tokens": 384,
        "stream": False,
    }
    return _request_json(CHAT_PATH, method="POST", payload=payload)


def ask(
    query: str,
    *,
    allow_network: bool = True,
    model_fetcher: Callable[[], object] | None = None,
    completion_fetcher: Callable[[list[str], str], dict] | None = None,
) -> dict:
    """Generate one unverified answer using the public AI Horde endpoint; never save it."""
    safe_query = wiki_policy.sanitize_query(query)
    if not wiki_policy.is_safe_query(safe_query):
        return {"status": "unsafe_query"}
    if wiki_policy.is_volatile_query(safe_query):
        return {"status": "volatile", "query": safe_query}
    if not allow_network or not is_enabled():
        return {"status": "disabled", "query": safe_query}
    try:
        model_data = model_fetcher() if model_fetcher else _request_json(MODELS_PATH, method="GET")
        models = _select_models(model_data)
        if not models:
            return {"status": "no_models", "query": safe_query}
        completion = (
            completion_fetcher(models, safe_query)
            if completion_fetcher
            else _fetch_completion(models, safe_query)
        )
        result = _decode_completion(completion)
    except PublicAIError as exc:
        return {"status": str(exc), "query": safe_query}
    except Exception:
        return {"status": "unavailable", "query": safe_query}
    result["query"] = safe_query
    return result


def format_result(result: dict) -> str:
    """Clearly label public-model output as generated and unverified, never as a citation."""
    status = str(result.get("status") or "unavailable")
    if status == "found":
        answer = _clean_answer(result.get("answer"))
        model = _valid_model_id(result.get("model"))
        model_note = f" (โมเดล {model})" if model else ""
        return (
            f"🤖 คำตอบจาก AI สาธารณะ AI Horde{model_note} — ไม่มีแหล่งอ้างอิงอิสระ\n"
            f"{answer}\n\n"
            "คำตอบสร้างโดยโมเดลชุมชน อาจผิดหรือล้าสมัย; ตรวจแหล่งที่เชื่อถือได้ก่อนใช้ "
            "และ RCMB จะไม่บันทึกคำตอบนี้เป็นความรู้ถาวร"
        )
    messages = {
        "disabled": "ยังไม่ได้ opt-in ใช้ AI สาธารณะครับ (ตั้ง AI_AGAIN_PUBLIC_AI=1 เพื่อเปิด)",
        "unsafe_query": "คำค้นมีข้อมูลส่วนตัว, URL หรือยาวเกินกำหนด จึงไม่ส่งไป AI สาธารณะครับ",
        "volatile": "จะไม่ใช้ AI ทั่วไปตอบราคา/อากาศ/ข่าวปัจจุบัน เพราะยืนยันข้อมูลสดไม่ได้ครับ",
        "no_models": "AI สาธารณะยังไม่มีโมเดลที่พร้อมให้บริการในตอนนี้ครับ",
        "rate_limited": "AI สาธารณะจำกัดคำขอชั่วคราว ลองใหม่ภายหลังครับ",
        "busy": "AI สาธารณะมีคิวหรือโหลดสูงในตอนนี้ครับ",
        "service_restricted": "AI สาธารณะปฏิเสธคำขอแบบไม่ใช้บัญชี อาจจำกัด anonymous access ชั่วคราวครับ",
        "empty_response": "AI สาธารณะไม่ส่งข้อความตอบกลับที่ใช้ได้ครับ",
    }
    if status in messages:
        return messages[status]
    return "ติดต่อ AI สาธารณะไม่ได้ในตอนนี้ครับ; ยังไม่บันทึกอะไรและจะไม่เดาคำตอบแทน"
