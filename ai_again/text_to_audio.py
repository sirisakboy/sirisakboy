# -*- coding: utf-8 -*-
"""Explicit text-to-speech via Google Cloud Text-to-Speech; writes local MP3 only."""

from __future__ import annotations

import base64
import binascii
import json
import os
import tempfile
import unicodedata
import uuid
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import config as C

API_HOST = "texttospeech.googleapis.com"
API_BASE = f"https://{API_HOST}/v1"
SYNTHESIZE_PATH = "/text:synthesize"
API_KEY_ENV = "GOOGLE_TTS_API_KEY"
ENABLE_ENV = "AI_AGAIN_GOOGLE_TTS"
API_KEY_URL = "https://console.cloud.google.com/apis/credentials"
API_ENABLE_URL = "https://console.cloud.google.com/apis/library/texttospeech.googleapis.com"
REQUEST_TIMEOUT_SECONDS = 45
MAX_TEXT_CHARS = 3_000
# Keep safely below the Cloud TTS text-input byte limit, including Thai UTF-8.
MAX_TEXT_BYTES = 4_500
MAX_AUDIO_BYTES = 8 * 1024 * 1024
MAX_RESPONSE_BYTES = ((MAX_AUDIO_BYTES + 2) // 3) * 4 + 64 * 1024
SUPPORTED_LANGUAGE_CODES = frozenset({"th-TH", "en-US"})


class TextToAudioError(RuntimeError):
    """Safe TTS error code; never contains user text, an API key, or provider body."""

    _CODES = {
        "missing_key", "invalid_request", "invalid_response", "invalid_audio",
        "text_too_large", "audio_too_large", "invalid_credentials", "rate_limited",
        "busy", "service_restricted", "unavailable", "storage_failed",
    }

    def __init__(self, code: str):
        self.code = code if code in self._CODES else "unavailable"
        super().__init__(self.code)


class _NoRedirectHandler(HTTPRedirectHandler):
    """Do not forward a Google API key or input text to another host."""

    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        raise TextToAudioError("service_restricted")


def is_enabled() -> bool:
    """Require a separate, explicit opt-in before sending text to Google Cloud."""
    return os.environ.get(ENABLE_ENV, "").strip().casefold() in {"1", "true", "on", "yes"}


def config_status() -> dict:
    """Report only whether the feature/key are configured; never return the key."""
    enabled = is_enabled()
    key_configured = bool(os.environ.get(API_KEY_ENV, "").strip())
    status = "opt_in_required" if not enabled else "ready" if key_configured else "not_configured"
    return {
        "provider": "Google Cloud Text-to-Speech",
        "enabled": enabled,
        "api_key_configured": key_configured,
        "requires_user_api_key": True,
        "ready": status == "ready",
        "status": status,
        "output_format": "MP3",
        "languages": sorted(SUPPORTED_LANGUAGE_CODES),
    }


def _clean_text(value: object) -> str:
    if not isinstance(value, str):
        return ""
    visible: list[str] = []
    for char in value:
        category = unicodedata.category(char)
        if category in {"Cc", "Cs"} and char not in {"\n", "\t"}:
            continue
        if category == "Cf" and char not in {"\u200c", "\u200d"}:
            continue
        visible.append(char)
    return "".join(visible).strip()


def detect_language(text: str) -> str:
    """Pick a simple Thai/English voice based only on the current input text."""
    if any("\u0e00" <= char <= "\u0e7f" for char in text):
        return "th-TH"
    return "en-US"


def _endpoint_url(path: str) -> str:
    if path != SYNTHESIZE_PATH:
        raise TextToAudioError("invalid_request")
    return API_BASE + path


def _request_json(path: str, *, api_key: str, payload: dict) -> dict:
    if not isinstance(api_key, str) or not api_key.strip():
        raise TextToAudioError("missing_key")
    if path != SYNTHESIZE_PATH or not isinstance(payload, dict):
        raise TextToAudioError("invalid_request")
    try:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, RecursionError):
        raise TextToAudioError("invalid_request") from None
    request = Request(
        _endpoint_url(path),
        data=body,
        method="POST",
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "RCMB/2.0.0 (explicit text-to-speech)",
            "x-goog-api-key": api_key.strip(),
        },
    )
    opener = build_opener(_NoRedirectHandler())
    try:
        with opener.open(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            final = urlsplit(response.geturl())
            if (
                final.scheme.casefold() != "https"
                or (final.hostname or "").casefold() != API_HOST
                or final.port not in (None, 443)
                or final.path != f"/v1{SYNTHESIZE_PATH}"
                or final.query
                or final.fragment
            ):
                raise TextToAudioError("service_restricted")
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise TextToAudioError("audio_too_large")
            try:
                decoded = json.loads(raw.decode("utf-8-sig"))
            except (UnicodeDecodeError, ValueError):
                raise TextToAudioError("invalid_response") from None
            if not isinstance(decoded, dict):
                raise TextToAudioError("invalid_response")
            return decoded
    except TextToAudioError:
        raise
    except HTTPError as exc:
        status = int(exc.code)
        exc.close()
        if status == 429:
            raise TextToAudioError("rate_limited") from None
        if status == 503:
            raise TextToAudioError("busy") from None
        if status in {401, 403}:
            raise TextToAudioError("invalid_credentials") from None
        if status in {400, 413}:
            raise TextToAudioError("invalid_request") from None
        raise TextToAudioError("unavailable") from None
    except (URLError, TimeoutError, OSError):
        raise TextToAudioError("unavailable") from None


def _decode_mp3(payload: object) -> bytes:
    if not isinstance(payload, dict):
        raise TextToAudioError("invalid_response")
    encoded = payload.get("audioContent")
    if not isinstance(encoded, str) or not encoded:
        raise TextToAudioError("invalid_audio")
    if len(encoded) > ((MAX_AUDIO_BYTES + 2) // 3) * 4 + 8:
        raise TextToAudioError("audio_too_large")
    try:
        audio = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise TextToAudioError("invalid_audio") from None
    if not audio:
        raise TextToAudioError("invalid_audio")
    if len(audio) > MAX_AUDIO_BYTES:
        raise TextToAudioError("audio_too_large")
    # Google returns MP3. Refuse to save a mislabeled HTML/JSON/error payload.
    has_id3_header = audio.startswith(b"ID3")
    has_mpeg_frame = len(audio) >= 2 and audio[0] == 0xFF and audio[1] & 0xE0 == 0xE0
    if not (has_id3_header or has_mpeg_frame):
        raise TextToAudioError("invalid_audio")
    return audio


def _store_mp3(audio: bytes, memory_dir: str | os.PathLike[str] | None = None) -> str:
    root = os.path.abspath(os.path.expanduser(os.fspath(memory_dir or C.MEMORY_DIR)))
    directory = os.path.join(root, "generated_audio")
    path = os.path.join(directory, f"tts-{uuid.uuid4().hex}.mp3")
    temporary = ""
    fd = -1
    try:
        os.makedirs(directory, mode=0o700, exist_ok=True)
        try:
            os.chmod(directory, 0o700)
        except OSError:
            pass
        fd, temporary = tempfile.mkstemp(prefix=".tts-", suffix=".tmp", dir=directory)
        try:
            os.fchmod(fd, 0o600)
        except (AttributeError, OSError):
            pass
        with os.fdopen(fd, "wb") as handle:
            fd = -1
            handle.write(audio)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        temporary = ""
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return path
    except OSError:
        raise TextToAudioError("storage_failed") from None
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        if temporary:
            try:
                os.remove(temporary)
            except OSError:
                pass


def _payload(text: str, language_code: str) -> dict:
    if language_code not in SUPPORTED_LANGUAGE_CODES:
        raise TextToAudioError("invalid_request")
    return {
        "input": {"text": text},
        "voice": {"languageCode": language_code},
        "audioConfig": {"audioEncoding": "MP3"},
    }


def generate(
    text: object,
    *,
    allow_network: bool = True,
    enabled: bool | None = None,
    api_key: str | None = None,
    language_code: str | None = None,
    memory_dir: str | os.PathLike[str] | None = None,
    fetcher: Callable[[dict, str], dict] | None = None,
) -> dict:
    """Speak one explicit text request, save a private MP3 locally, and return its path."""
    if not allow_network:
        return {"status": "offline"}
    clean = _clean_text(text)
    if not clean:
        return {"status": "invalid_request"}
    if len(clean) > MAX_TEXT_CHARS or len(clean.encode("utf-8")) > MAX_TEXT_BYTES:
        return {"status": "text_too_large"}
    if enabled is None:
        enabled = is_enabled()
    if not enabled:
        return {"status": "disabled"}
    key = api_key if api_key is not None else os.environ.get(API_KEY_ENV, "")
    if not isinstance(key, str) or not key.strip():
        return {"status": "missing_key"}
    language = language_code or detect_language(clean)
    try:
        request_payload = _payload(clean, language)
        response = (
            fetcher(request_payload, key)
            if fetcher is not None
            else _request_json(SYNTHESIZE_PATH, api_key=key, payload=request_payload)
        )
        audio = _decode_mp3(response)
        path = _store_mp3(audio, memory_dir)
    except TextToAudioError as exc:
        return {"status": exc.code}
    except Exception:
        return {"status": "unavailable"}
    return {
        "status": "generated",
        "audio_path": path,
        "language_code": language,
        "audio_bytes": len(audio),
        "text_chars": len(clean),
    }
