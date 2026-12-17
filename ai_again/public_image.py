# -*- coding: utf-8 -*-
"""Optional anonymous AI Horde image generation; requests are opt-in and never logged."""

from __future__ import annotations

import base64
import binascii
import json
import os
import time
import unicodedata
import uuid
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import config as C
import wikipedia_research as query_policy

API_BASE = "https://aihorde.net/api"
API_HOST = "aihorde.net"
ANONYMOUS_KEY = "0000000000"  # documented public anonymous key; not a user secret
ENABLE_ENV = "AI_AGAIN_PUBLIC_IMAGE"
CLIENT_AGENT = "RCMB:2.0.0:anonymous"
SUBMIT_PATH = "/v2/generate/async"
MAX_PROMPT_CHARS = query_policy.MAX_QUERY_CHARS
MAX_RESPONSE_BYTES = 256 * 1024
MAX_IMAGE_BYTES = 15 * 1024 * 1024
# The status endpoint may carry inline base64 image data; bound it separately from metadata.
MAX_IMAGE_RESPONSE_BYTES = ((MAX_IMAGE_BYTES + 2) // 3) * 4 + 64 * 1024
MAX_POLLS = 90
MAX_WAIT_SECONDS = 180.0
POLL_INTERVAL_SECONDS = 2.0
IMAGE_STYLES = {
    "realistic": "photorealistic, natural lighting",
    "illustration": "detailed digital illustration",
    "anime": "anime illustration",
    "watercolor": "watercolor painting",
}


class PublicImageError(RuntimeError):
    """Safe image-provider error code; never contains a prompt or response body."""


def is_enabled() -> bool:
    """Require an explicit opt-in before sending an image prompt to the public service."""
    return os.environ.get(ENABLE_ENV, "").strip().casefold() in {"1", "true", "on", "yes"}


def config_status() -> dict:
    enabled = is_enabled()
    return {
        "provider": "AI Horde public image generation",
        "enabled": enabled,
        "requires_user_api_key": False,
        "ready": enabled,
    }


def _valid_request_id(value: object) -> str:
    text = str(value or "").strip()
    try:
        return str(uuid.UUID(text))
    except (ValueError, TypeError, AttributeError):
        return ""


def _endpoint_url(path: str) -> str:
    if not path.startswith("/v2/") or ".." in path or "?" in path or "#" in path:
        raise PublicImageError("invalid_endpoint")
    return API_BASE + path


class _NoRedirectHandler(HTTPRedirectHandler):
    """Never forward the anonymous key to a redirect target."""

    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        raise PublicImageError("redirect_rejected")


def _request_json(
    path: str,
    *,
    method: str,
    payload: dict | None = None,
    timeout: float | None = None,
) -> dict:
    if method not in {"GET", "POST", "DELETE"}:
        raise PublicImageError("invalid_request")
    if (method == "POST") != (payload is not None):
        raise PublicImageError("invalid_request")
    default_timeout = 20.0 if method == "POST" else 12.0
    try:
        request_timeout = min(default_timeout, max(0.1, float(timeout))) if timeout is not None else default_timeout
    except (TypeError, ValueError):
        raise PublicImageError("invalid_request") from None
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8") if payload else None
    headers = {
        "Accept": "application/json",
        "User-Agent": "RCMB/2.0.0 (optional anonymous image generation)",
        "Client-Agent": CLIENT_AGENT,
        "apikey": ANONYMOUS_KEY,
    }
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = Request(_endpoint_url(path), data=body, method=method, headers=headers)
    opener = build_opener(_NoRedirectHandler())
    try:
        with opener.open(request, timeout=request_timeout) as response:
            final = urlsplit(response.geturl())
            expected = urlsplit(_endpoint_url(path))
            if final.scheme != "https" or final.hostname != API_HOST or final.path != expected.path:
                raise PublicImageError("redirect_rejected")
            response_limit = (
                MAX_IMAGE_RESPONSE_BYTES
                if method == "GET" and path.startswith("/v2/generate/status/")
                else MAX_RESPONSE_BYTES
            )
            raw = response.read(response_limit + 1)
            if len(raw) > response_limit:
                raise PublicImageError("response_too_large")
            try:
                data = json.loads(raw.decode("utf-8-sig"))
            except (UnicodeDecodeError, ValueError):
                raise PublicImageError("invalid_response") from None
            if not isinstance(data, dict):
                raise PublicImageError("invalid_response")
            return data
    except PublicImageError:
        raise
    except HTTPError as exc:
        code = int(exc.code)
        exc.close()
        if code == 429:
            raise PublicImageError("rate_limited") from None
        if code == 503:
            raise PublicImageError("busy") from None
        if code in {401, 403}:
            raise PublicImageError("anonymous_restricted") from None
        if code == 400:
            raise PublicImageError("request_rejected") from None
        raise PublicImageError("unavailable") from None
    except (URLError, TimeoutError, OSError):
        raise PublicImageError("unavailable") from None


def _normalise_prompt(value: object, style: str) -> tuple[str, str]:
    prompt = query_policy.sanitize_query(value)
    if not prompt or len(prompt) > MAX_PROMPT_CHARS or not query_policy.is_safe_query(prompt):
        return "", "unsafe_prompt"
    clean_style = style if style in IMAGE_STYLES else "realistic"
    styled = f"{prompt}, {IMAGE_STYLES[clean_style]}"
    return styled, clean_style


def _store_inline_image(value: str) -> str:
    """Save a bounded PNG/JPEG/WebP base64 image; URL results are not fetched here."""
    encoded = value
    declared_extension = ""
    if value.startswith("data:"):
        header, separator, encoded = value.partition(",")
        if not separator or ";base64" not in header.casefold():
            raise PublicImageError("invalid_image")
        mime = header[5:].split(";", 1)[0].casefold()
        declared_extension = {"image/webp": ".webp", "image/png": ".png", "image/jpeg": ".jpg"}.get(mime, "")
        if not declared_extension:
            raise PublicImageError("invalid_image")
    if len(encoded) > ((MAX_IMAGE_BYTES + 2) // 3) * 4 + 8:
        raise PublicImageError("image_too_large")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise PublicImageError("invalid_image") from None
    if not raw or len(raw) > MAX_IMAGE_BYTES:
        raise PublicImageError("image_too_large" if raw else "invalid_image")
    detected_extension = ""
    if raw.startswith(bytes.fromhex("89504e470d0a1a0a")):
        detected_extension = ".png"
    elif raw.startswith(bytes.fromhex("ffd8ff")):
        detected_extension = ".jpg"
    elif len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        detected_extension = ".webp"
    if not detected_extension or (declared_extension and declared_extension != detected_extension):
        raise PublicImageError("invalid_image")
    extension = declared_extension or detected_extension
    directory = os.path.join(C.MEMORY_DIR, "generated_images")
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, f"horde-{uuid.uuid4().hex}{extension}")
    temp = path + ".tmp"
    try:
        with open(temp, "xb") as fh:
            fh.write(raw)
        os.replace(temp, path)
    finally:
        try:
            if os.path.exists(temp):
                os.remove(temp)
        except OSError:
            pass
    return path


def _safe_metadata(value: object, max_chars: int) -> str:
    text = "" if value is None else str(value)
    return "".join(char for char in text if not unicodedata.category(char).startswith("C"))[:max_chars].strip()


def _decode_generation(status: object, request_id: str) -> dict:
    if not isinstance(status, dict) or status.get("error") or status.get("faulted"):
        raise PublicImageError("generation_failed")
    generations = status.get("generations")
    if not isinstance(generations, list) or not generations or not isinstance(generations[0], dict):
        raise PublicImageError("empty_generation")
    generation = generations[0]
    image_value = str(generation.get("img") or "").strip()
    if not image_value:
        raise PublicImageError("empty_generation")
    result = {
        "status": "done",
        "request_id": request_id,
        "model": _safe_metadata(generation.get("model"), 160),
        "seed": _safe_metadata(generation.get("seed"), 128),
    }
    if image_value.startswith("https://"):
        try:
            parts = urlsplit(image_value)
            port = parts.port
        except ValueError:
            raise PublicImageError("invalid_image_url") from None
        if (
            len(image_value) > 2048
            or any(char.isspace() or unicodedata.category(char).startswith("C") for char in image_value)
            or parts.scheme.casefold() != "https"
            or not parts.hostname
            or parts.username
            or parts.password
            or port not in (None, 443)
        ):
            raise PublicImageError("invalid_image_url")
        result["image_url"] = image_value
    else:
        result["image_path"] = _store_inline_image(image_value)
    return result


def generate(
    prompt: str,
    style: str = "realistic",
    *,
    allow_network: bool = True,
    submitter: Callable[[dict], dict] | None = None,
    checker: Callable[[str], dict] | None = None,
    status_fetcher: Callable[[str], dict] | None = None,
    canceler: Callable[[str], object] | None = None,
    sleeper: Callable[[float], object] = time.sleep,
    max_polls: int = MAX_POLLS,
) -> dict:
    """Submit one safe prompt, poll the anonymous queue, and return a URL or local file."""
    safe_prompt, clean_style = _normalise_prompt(prompt, str(style or "realistic").casefold())
    if not safe_prompt:
        return {"status": "unsafe_prompt"}
    if not allow_network or not is_enabled():
        return {"status": "disabled", "prompt": safe_prompt, "style": clean_style}

    payload = {
        "prompt": safe_prompt,
        "params": {
            "width": 512,
            "height": 512,
            "steps": 20,
            "n": 1,
        },
        "nsfw": False,
        "censor_nsfw": True,
        "validated_backends": True,
        "slow_workers": True,
        "replacement_filter": True,
        "r2": True,
    }
    try:
        submission = submitter(payload) if submitter else _request_json(SUBMIT_PATH, method="POST", payload=payload)
        if not isinstance(submission, dict) or submission.get("error"):
            raise PublicImageError("request_rejected")
        request_id = _valid_request_id(submission.get("id"))
        if not request_id:
            raise PublicImageError("invalid_response")
        if submission.get("is_possible") is False:
            return {"status": "no_workers", "request_id": request_id, "prompt": safe_prompt, "style": clean_style}

        check_path = f"/v2/generate/check/{request_id}"
        status_path = f"/v2/generate/status/{request_id}"
        deadline = time.monotonic() + MAX_WAIT_SECONDS
        for _attempt in range(max(1, min(int(max_polls), MAX_POLLS))):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            sleeper(min(POLL_INTERVAL_SECONDS, remaining))
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            check = (
                checker(request_id)
                if checker
                else _request_json(check_path, method="GET", timeout=remaining)
            )
            if not isinstance(check, dict) or check.get("error"):
                raise PublicImageError("unavailable")
            if check.get("faulted"):
                raise PublicImageError("generation_failed")
            if check.get("done"):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                full_status = (
                    status_fetcher(request_id)
                    if status_fetcher
                    else _request_json(status_path, method="GET", timeout=remaining)
                )
                result = _decode_generation(full_status, request_id)
                result.update({"prompt": safe_prompt, "style": clean_style})
                return result
        try:
            if canceler:
                canceler(request_id)
            else:
                _request_json(status_path, method="DELETE", timeout=3)
        except Exception:
            pass
        return {"status": "timeout", "request_id": request_id, "prompt": safe_prompt, "style": clean_style}
    except PublicImageError as exc:
        return {"status": str(exc), "prompt": safe_prompt, "style": clean_style}
    except Exception:
        return {"status": "unavailable", "prompt": safe_prompt, "style": clean_style}


def format_result(result: dict) -> str:
    messages = {
        "disabled": "การวาดภาพสาธารณะปิดอยู่โดยค่าเริ่มต้น ตั้ง AI_AGAIN_PUBLIC_IMAGE=1 เพื่อ opt-in ก่อนส่ง prompt ไป AI Horde",
        "unsafe_prompt": "prompt วาดภาพมีข้อมูลส่วนตัวหรือยาวเกินกำหนด จึงไม่ส่งออกไปครับ",
        "no_workers": "AI Horde แจ้งว่าไม่มี worker ที่รองรับภาพนี้ในตอนนี้ครับ",
        "rate_limited": "AI Horde จำกัด anonymous requests ชั่วคราวครับ ลองใหม่ภายหลัง",
        "anonymous_restricted": "AI Horde ปิด anonymous access ชั่วคราวหรือจำกัดโหลดอยู่ครับ",
        "busy": "AI Horde อยู่ใน maintenance/โหลดสูงครับ ลองใหม่ภายหลัง",
        "request_rejected": "AI Horde ปฏิเสธคำขอภาพ (อาจเป็นข้อจำกัด prompt/รุ่น/ระบบ) ครับ",
        "generation_failed": "งานสร้างภาพล้มเหลวหรือถูกปฏิเสธ; ไม่มีภาพสำเร็จให้แสดงครับ",
        "empty_generation": "งานจบแต่ไม่ได้ส่งภาพกลับมาครับ",
        "timeout": "คิวสร้างภาพเกินเวลารอ; ส่งคำขอยกเลิกแล้ว (หาก API รับคำขอ) ครับ",
        "invalid_image": "AI Horde ส่งข้อมูลภาพที่อ่านไม่ได้ครับ",
        "response_too_large": "ผลลัพธ์จาก AI Horde ใหญ่เกินขนาดที่ RCMB รับได้ครับ",
        "image_too_large": "ภาพที่ส่งกลับใหญ่เกินขนาดที่ RCMB รับได้ครับ",
        "invalid_image_url": "AI Horde ส่ง URL ภาพที่ไม่ถูกต้องครับ",
    }
    status = str(result.get("status") or "unavailable")
    return messages.get(status, "ติดต่อ AI Horde สำหรับภาพไม่ได้ในตอนนี้ครับ; ลองใหม่ภายหลัง")
