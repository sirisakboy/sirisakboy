# -*- coding: utf-8 -*-
"""Optional Thai/English translation tools for AWS, Google and LibreTranslate.

Provider choice is local and explicit. Approved JSONL translations are checked
before any provider call; a failed or unavailable provider falls back to the
cache or passthrough. This module never fails over to another online provider,
reads RCMB chat/memory, or changes the assistant/model pipeline.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from tools import log_filter, session_startup, time_utils, translation_db, translation_store
from tools.translation_filter import PASS_SCORE, filter_english_to_th, filter_translation

DEFAULT_REGION = "ap-southeast-1"
DEFAULT_TRANSLATOR = "aws"
SUPPORTED_LANGUAGES = {"th", "en"}
TRANSLATORS = {"aws", "google", "libretranslate", "offline"}
PROVIDER_ENV = "AI_AGAIN_TRANSLATOR_PROVIDER"
GOOGLE_TRANSLATE_API_KEY_ENV = "GOOGLE_TRANSLATE_API_KEY"
LIBRETRANSLATE_URL_ENV = "AI_AGAIN_LIBRETRANSLATE_URL"
LIBRETRANSLATE_API_KEY_ENV = "AI_AGAIN_LIBRETRANSLATE_API_KEY"
GOOGLE_TRANSLATE_ENDPOINT = "https://translation.googleapis.com/language/translate/v2"
MAX_TEXT_BYTES = 10_000
MAX_ENV_FILE_BYTES = 16 * 1024
MAX_RESPONSE_BYTES = 64 * 1024
REQUEST_TIMEOUT_SECONDS = 8
_UNSAFE_TERMINAL_FORMATTING = frozenset(
    "\u200b\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
)
AWS_WARNING = "ยังไม่มี AWS Translate"
AWS_ACCESS_KEYS_GUIDE_URL = "https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_access-keys.html"
AWS_IAM_USERS_CONSOLE_URL = "https://console.aws.amazon.com/iam/home#/users"
AWS_TRANSLATE_IAM_URL = "https://docs.aws.amazon.com/service-authorization/latest/reference/list_amazontranslate.html"
AWS_TRANSLATE_SETUP_URL = "https://docs.aws.amazon.com/translate/latest/dg/getting-started.html"
GOOGLE_TRANSLATE_SETUP_URL = "https://cloud.google.com/translate/docs/setup"
GOOGLE_TRANSLATE_ENABLE_URL = "https://console.cloud.google.com/apis/library/translate.googleapis.com"
GOOGLE_API_KEYS_GUIDE_URL = "https://cloud.google.com/docs/authentication/api-keys"
GOOGLE_CREDENTIALS_CONSOLE_URL = "https://console.cloud.google.com/apis/credentials"
GOOGLE_SEARCH_API_GUIDE_URL = "https://developers.google.com/custom-search/v1/overview"
GOOGLE_SEARCH_API_ENABLE_URL = "https://console.cloud.google.com/apis/library/customsearch.googleapis.com"
GOOGLE_PSE_CONSOLE_URL = "https://programmablesearchengine.google.com/controlpanel/all"
LIBRETRANSLATE_DOCS_URL = "https://docs.libretranslate.com/"
LIBRETRANSLATE_PROJECT_URL = "https://github.com/LibreTranslate/LibreTranslate"
SUPABASE_PROJECTS_URL = "https://supabase.com/dashboard/projects"
SUPABASE_API_KEYS_GUIDE_URL = "https://supabase.com/docs/guides/api/api-keys"
PROVIDER_SETUP_HINTS = {
    "aws": (
        "สร้าง IAM access key (อย่าใช้ root key): "
        f"{AWS_IAM_USERS_CONSOLE_URL} หรือคู่มือ {AWS_ACCESS_KEYS_GUIDE_URL}; "
        f"ให้สิทธิ์ translate:TranslateText ตาม "
        f"{AWS_TRANSLATE_IAM_URL}; คู่มือเริ่มต้น {AWS_TRANSLATE_SETUP_URL}. "
        "ตั้ง AWS_REGION/AWS_ACCESS_KEY_ID/AWS_SECRET_ACCESS_KEY ใน ai_again/.env เท่านั้น; "
        "ห้ามใช้ root key"
    ),
    "google": (
        "เลือก GCP project และเปิด Cloud Translation API: "
        f"{GOOGLE_TRANSLATE_ENABLE_URL}; คู่มือ {GOOGLE_TRANSLATE_SETUP_URL}. "
        f"สร้าง/จำกัด API key: {GOOGLE_API_KEYS_GUIDE_URL} หรือ {GOOGLE_CREDENTIALS_CONSOLE_URL}; "
        "ตั้งด้วย /ตั้งค่า ตั้ง google-translate-key; จำกัด key ให้ใช้ Cloud Translation API "
        "และตรวจ billing"
    ),
    "libretranslate": (
        "กำหนด HTTPS root URL ของ instance ที่เชื่อถือได้; เอกสาร API: "
        f"{LIBRETRANSLATE_DOCS_URL} ({LIBRETRANSLATE_PROJECT_URL}). "
        "ตั้งด้วย /ตั้งค่า ตั้ง libretranslate-url; ถ้า instance ต้องใช้ API key ให้ขอจาก "
        "operator ของ instance นั้นและตั้งด้วย /ตั้งค่า ตั้ง libretranslate-key; ไม่มี key กลาง"
    ),
}
_PROVIDER_WARNINGS = {
    "aws": (
        f"{AWS_WARNING} — ตรวจ boto3, AWS_REGION, credentials และเครือข่าย. "
        f"คำแนะนำตั้งค่า: {PROVIDER_SETUP_HINTS['aws']}"
    ),
    "google": (
        "ยังไม่มี Google Cloud Translation — ตรวจ API key, การเปิด API, billing และเครือข่าย. "
        f"คำแนะนำตั้งค่า: {PROVIDER_SETUP_HINTS['google']}"
    ),
    "libretranslate": (
        "ยังไม่มี LibreTranslate — ตรวจ HTTPS URL, API key ของ instance (ถ้าต้องใช้) และเครือข่าย. "
        f"คำแนะนำตั้งค่า: {PROVIDER_SETUP_HINTS['libretranslate']}"
    ),
    "offline": "เลือกโหมด offline; คงข้อความเดิมไว้",
}
PROVIDER_MISSING_WARNINGS = _PROVIDER_WARNINGS
_ALLOWED_ENV_KEYS = {
    "AWS_REGION",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    PROVIDER_ENV,
    GOOGLE_TRANSLATE_API_KEY_ENV,
    LIBRETRANSLATE_URL_ENV,
    LIBRETRANSLATE_API_KEY_ENV,
}
_PROJECT_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_ENV_PATH = _PROJECT_ROOT / ".env"


def _load_env_file(env_path: str | os.PathLike[str] | None = None) -> None:
    """Load only documented translation settings; non-empty environment wins.

    The file is optional and is never created by this tool. Symlinked or overly
    large files are ignored, and values are never logged.
    """
    path = Path(env_path) if env_path is not None else _DEFAULT_ENV_PATH
    try:
        if path.is_symlink() or not path.is_file():
            return
        if path.stat().st_size > MAX_ENV_FILE_BYTES:
            return
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError, ValueError):
        return

    for line in lines:
        item = line.strip()
        if not item or item.startswith("#"):
            continue
        if item.startswith("export "):
            item = item[7:].lstrip()
        key, separator, value = item.partition("=")
        key = key.strip()
        if not separator or key not in _ALLOWED_ENV_KEYS:
            continue
        if os.environ.get(key, "").strip():
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        os.environ[key] = value


def _read_env_file_values(env_path: str | os.PathLike[str] | None = None) -> dict[str, str]:
    """Read allowlisted values from the local .env file without environment fallback.

    AWS credentials intentionally come from this file only; values already
    present in the process environment are never used as AWS keys.
    """
    path = Path(env_path) if env_path is not None else _DEFAULT_ENV_PATH
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_ENV_FILE_BYTES:
            return {}
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError, ValueError):
        return {}

    values: dict[str, str] = {}
    for line in lines:
        item = line.strip()
        if not item or item.startswith("#"):
            continue
        if item.startswith("export "):
            item = item[7:].lstrip()
        key, separator, value = item.partition("=")
        key = key.strip()
        if not separator or key not in _ALLOWED_ENV_KEYS:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key] = value
    return values


def _load_user_settings() -> None:
    """Apply the app's allowlisted local settings (permissions are managed there)."""
    project_root = str(_PROJECT_ROOT)
    if project_root not in sys.path:
        sys.path.insert(0, project_root)
    try:
        import config as app_config
        import user_settings

        user_settings.load(app_config.MEMORY_DIR)
    except Exception:  # noqa: BLE001 - settings are optional for this standalone utility
        return


def _read_setting(name: str) -> str:
    _load_user_settings()
    _load_env_file()
    return os.environ.get(name, "").strip()


def _read_settings() -> tuple[str, str, str]:
    """Read AWS region and credentials from ai_again/.env only."""
    file_values = _read_env_file_values()
    region = file_values.get("AWS_REGION", "").strip() or DEFAULT_REGION
    access_key_id = file_values.get("AWS_ACCESS_KEY_ID", "").strip()
    secret_access_key = file_values.get("AWS_SECRET_ACCESS_KEY", "").strip()
    return region, access_key_id, secret_access_key


def selected_translator() -> str:
    """Read the selected provider from /ตั้งค่า, environment, or .env.

    AWS remains the compatibility default. A malformed explicit setting fails
    closed to offline rather than selecting an unexpected network provider.
    """
    raw = _read_setting(PROVIDER_ENV)
    if not raw:
        return DEFAULT_TRANSLATOR
    provider = raw.casefold()
    return provider if provider in TRANSLATORS else "offline"


def config_status() -> dict[str, Any]:
    """Return selected provider and presence flags only; never expose any key."""
    selected = selected_translator()
    _, aws_access_key_id, aws_secret_access_key = _read_settings()
    return {
        "provider": selected,
        "aws_credentials_configured": bool(aws_access_key_id and aws_secret_access_key),
        "google_credentials_configured": bool(_read_setting(GOOGLE_TRANSLATE_API_KEY_ENV)),
        "libretranslate_url_configured": bool(_read_setting(LIBRETRANSLATE_URL_ENV)),
        "libretranslate_api_key_configured": bool(_read_setting(LIBRETRANSLATE_API_KEY_ENV)),
    }


def _resolve_translator(translator: str | None) -> str:
    if translator is None:
        return selected_translator()
    provider = str(translator).strip().casefold()
    if provider not in TRANSLATORS:
        raise ValueError("translator must be aws, google, libretranslate, or offline")
    return provider


def _result(
    text: str,
    *,
    translated: bool,
    source_language: str | None,
    target_language: str,
    warning: str | None = None,
    reason: str = "ok",
) -> dict[str, Any]:
    return {
        "text": text,
        "translated": translated,
        "source_language": source_language,
        "target_language": target_language,
        "warning": warning,
        "reason": reason,
    }


def _passthrough(
    text: str,
    source_language: str | None,
    target_language: str,
    *,
    reason: str,
    warning: str,
) -> dict[str, Any]:
    return _result(
        text,
        translated=False,
        source_language=source_language,
        target_language=target_language,
        warning=warning,
        reason=reason,
    )


def _offline_warning(result: dict[str, Any], *, cache_error: bool = False) -> dict[str, Any]:
    """Make the offline-only fallback explicit without exposing provider errors."""
    output = dict(result)
    note = "ออฟไลน์: ใช้ได้เฉพาะคำแปลที่อนุมัติใน JSONL store"
    if cache_error:
        note = "ออฟไลน์: JSONL store ใช้ไม่ได้ จึงไม่พบคำแปลที่แคชไว้"
    warning = str(output.get("warning") or "").strip()
    if note not in warning:
        output["warning"] = f"{warning} {note}".strip()
    return output


def _translation_from_cache(
    text: str,
    source_language: str,
    target_language: str,
    topic: str = "general",
) -> dict[str, Any] | None:
    """Use the requested topic pair before falling back to another topic."""
    if source_language == "th" and target_language == "en":
        row = translation_store.get(text, topic=topic, dir="th2en")
        translated_text = str(row["en"]) if row is not None else ""
    elif source_language == "en" and target_language == "th":
        row = translation_store.get_by_english(text, topic=topic, dir="en2th")
        translated_text = str(row["th"]) if row is not None else ""
    else:
        return None
    if row is None:
        return None
    warning = "ออฟไลน์: ใช้คำแปลที่อนุมัติจาก JSONL store"
    if row.get("warning"):
        warning = f"{warning}; {row['warning']}"
    result = _result(
        translated_text,
        translated=True,
        source_language=source_language,
        target_language=target_language,
        warning=warning,
        reason="offline_cache_hit",
    )
    result.update({
        "source": str(row.get("src", "manual")),
        "cache_hit": True,
        "approved": bool(row.get("approved", row.get("ok") == 1)),
        "score": int(row.get("score", 0)),
        "use": int(row.get("use", 0)),
        "topic": str(row.get("topic", topic)),
        "pivot": str(
            row.get("pivot")
            or translation_store.generate_pivot(str(row.get("th", text)), topic)
        ),
    })
    if row.get("topic_fallback"):
        result.update({
            "topic_fallback": True,
            "requested_topic": str(row.get("requested_topic", topic)),
        })
    return result


def _append_warning(result: dict[str, Any], warning: str) -> dict[str, Any]:
    output = dict(result)
    existing = str(output.get("warning") or "").strip()
    output["warning"] = f"{existing} {warning}".strip()
    return output


def _log_aws_attempt(
    th_text: str,
    raw_text: str,
    final_text: str,
    status: str,
    *,
    topic: str = "general",
    requester: str = "user",
    fail_stage: str = "",
) -> bool:
    """Log an AWS Thai-to-English attempt with separate context and requester."""
    logged = True
    try:
        translation_db.log_translation(th_text, raw_text, final_text, status)
    except translation_db.TranslationDBError:
        logged = False
    try:
        log_filter.append_raw_log(
            th_text,
            raw_text,
            final_text,
            status,
            topic=topic,
            direction="th2en",
            provider="aws",
            requester=requester,
            fail_stage=fail_stage or ("provider" if status.strip().casefold().startswith("fail") else ""),
        )
    except log_filter.LogFilterError:
        logged = False
    return logged


def _log_aws_reverse_attempt(
    thai_text: str,
    english_source: str,
    english_canonical: str,
    status: str,
    *,
    topic: str = "general",
    requester: str = "user",
    fail_stage: str = "",
) -> bool:
    """Append an English→Thai AWS attempt to the exact-schema dated LOG."""
    try:
        log_filter.append_raw_log(
            thai_text,
            english_source,
            english_canonical,
            status,
            direction="en2th",
            topic=topic,
            provider="aws",
            requester=requester,
            fail_stage=fail_stage or ("provider" if status.strip().casefold().startswith("fail") else ""),
        )
        return True
    except log_filter.LogFilterError:
        return False


def _safe_terminal_text(text: Any) -> str:
    """Neutralize control/bidi characters before CLI output from user or provider text."""
    safe: list[str] = []
    for char in str(text or ""):
        if char == "\n":
            safe.append(char)
        elif char == "\t":
            safe.append("    ")
        elif unicodedata.category(char) in {"Cc", "Cs"} or char in _UNSAFE_TERMINAL_FORMATTING:
            safe.append(" ")
        else:
            safe.append(char)
    return "".join(safe)


def detect_language(text: str) -> str | None:
    """Detect Thai vs English from Unicode letters only; no model/service is used."""
    if not isinstance(text, str) or not text:
        return None
    thai_letters = sum(
        1
        for char in text
        if 0x0E00 <= ord(char) <= 0x0E7F and unicodedata.category(char).startswith("L")
    )
    latin_letters = sum(1 for char in text if char.isascii() and char.isalpha())
    if thai_letters > latin_letters:
        return "th"
    if latin_letters > thai_letters:
        return "en"
    return None


def _make_client(region: str, access_key_id: str, secret_access_key: str):
    """Build boto3's Translate client using credentials parsed from local .env."""
    try:
        import boto3
    except ImportError:
        return None

    names = ("AWS_REGION", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY")
    missing = object()
    previous = {name: os.environ.get(name, missing) for name in names}
    os.environ["AWS_REGION"] = region or DEFAULT_REGION
    os.environ["AWS_ACCESS_KEY_ID"] = access_key_id
    os.environ["AWS_SECRET_ACCESS_KEY"] = secret_access_key
    try:
        # Keep boto3 configuration minimal and match the documented AWS flow.
        return boto3.client(
            "translate",
            region_name=os.getenv("AWS_REGION", "ap-southeast-1"),
        )
    finally:
        for name, value in previous.items():
            if value is missing:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def _translate_with_client(
    client: Any,
    text: str,
    source_language: str,
    target_language: str,
) -> dict[str, Any]:
    """Call AWS TranslateText and suppress SDK/network details on failure."""
    try:
        response = client.translate_text(
            Text=text,
            SourceLanguageCode=source_language,
            TargetLanguageCode=target_language,
        )
    except Exception:  # noqa: BLE001 - never expose SDK details or credentials
        return _passthrough(
            text,
            source_language,
            target_language,
            reason="aws_unavailable",
            warning=_PROVIDER_WARNINGS["aws"],
        )

    translated_text = response.get("TranslatedText") if isinstance(response, dict) else None
    if not isinstance(translated_text, str):
        return _passthrough(
            text,
            source_language,
            target_language,
            reason="invalid_response",
            warning=_PROVIDER_WARNINGS["aws"],
        )
    return _result(
        translated_text,
        translated=True,
        source_language=source_language,
        target_language=target_language,
    )


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Do not forward API keys or user text to redirect destinations."""

    def redirect_request(self, request, fp, code, message, headers, new_url):
        return None


def _post_json(
    url: str,
    payload: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    """POST bounded JSON to a fixed/configured HTTPS API without following redirects."""
    try:
        parts = urllib.parse.urlsplit(url)
        if (
            parts.scheme.casefold() != "https"
            or not parts.hostname
            or parts.username
            or parts.password
            or parts.port not in (None, 443)
            or parts.query
            or parts.fragment
            or "?" in url
            or "#" in url
        ):
            return None
        request_headers = {
            "Accept": "application/json",
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "RCMB-Translate-Tool/1.0",
        }
        if headers:
            request_headers.update(headers)
        request = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=request_headers,
            method="POST",
        )
        opener = urllib.request.build_opener(_NoRedirectHandler)
        with opener.open(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            if getattr(response, "status", 200) != 200:
                return None
            raw = response.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            return None
        parsed = json.loads(raw.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else None
    except urllib.error.HTTPError as exc:
        try:
            exc.close()
        except OSError:
            pass
        return None
    except Exception:  # noqa: BLE001 - no raw URL, body, or credential details
        return None


def _translate_google(
    text: str,
    source_language: str,
    target_language: str,
) -> dict[str, Any]:
    api_key = _read_setting(GOOGLE_TRANSLATE_API_KEY_ENV)
    if not api_key:
        return _passthrough(
            text,
            source_language,
            target_language,
            reason="missing_credentials",
            warning=_PROVIDER_WARNINGS["google"],
        )
    payload = {
        "q": text,
        "source": source_language,
        "target": target_language,
        "format": "text",
    }
    response = _post_json(
        GOOGLE_TRANSLATE_ENDPOINT,
        payload,
        headers={"X-Goog-Api-Key": api_key},
    )
    try:
        translations = response.get("data", {}).get("translations", []) if response else []
        translated_text = translations[0].get("translatedText") if translations else None
    except (AttributeError, IndexError, TypeError):
        translated_text = None
    if not isinstance(translated_text, str):
        return _passthrough(
            text,
            source_language,
            target_language,
            reason="google_unavailable",
            warning=_PROVIDER_WARNINGS["google"],
        )
    return _result(
        html.unescape(translated_text),
        translated=True,
        source_language=source_language,
        target_language=target_language,
    )


def _libretranslate_endpoint(base_url: str) -> str | None:
    try:
        parts = urllib.parse.urlsplit(base_url.strip())
        if (
            parts.scheme.casefold() != "https"
            or not parts.hostname
            or parts.username
            or parts.password
            or parts.port not in (None, 443)
            or parts.path not in ("", "/")
            or parts.query
            or parts.fragment
            or "?" in base_url
            or "#" in base_url
            or any(char.isspace() for char in base_url)
        ):
            return None
    except (AttributeError, ValueError):
        return None
    return f"https://{parts.netloc}/translate"


def _translate_libretranslate(
    text: str,
    source_language: str,
    target_language: str,
) -> dict[str, Any]:
    base_url = _read_setting(LIBRETRANSLATE_URL_ENV)
    endpoint = _libretranslate_endpoint(base_url)
    if endpoint is None:
        return _passthrough(
            text,
            source_language,
            target_language,
            reason="missing_or_invalid_endpoint",
            warning=_PROVIDER_WARNINGS["libretranslate"],
        )
    payload: dict[str, Any] = {
        "q": text,
        "source": source_language,
        "target": target_language,
        "format": "text",
    }
    api_key = _read_setting(LIBRETRANSLATE_API_KEY_ENV)
    if api_key:
        payload["api_key"] = api_key
    response = _post_json(endpoint, payload)
    translated_text = response.get("translatedText") if response else None
    if not isinstance(translated_text, str):
        return _passthrough(
            text,
            source_language,
            target_language,
            reason="libretranslate_unavailable",
            warning=_PROVIDER_WARNINGS["libretranslate"],
        )
    return _result(
        translated_text,
        translated=True,
        source_language=source_language,
        target_language=target_language,
    )


def _translate_text(
    text: str,
    source_language: str,
    target_language: str,
    translator: str | None = None,
    *,
    topic: str | None = None,
) -> dict[str, Any]:
    provider = _resolve_translator(translator)
    try:
        cache_topic = translation_store.normalize_topic(topic or "general")
    except translation_store.TranslationStoreError:
        return _passthrough(
            text if isinstance(text, str) else "",
            source_language,
            target_language,
            reason="invalid_topic",
            warning="หัวข้อคำแปลไม่ถูกต้อง; คงข้อความเดิมไว้",
        )
    if not isinstance(text, str):
        return _passthrough(
            "",
            source_language,
            target_language,
            reason="invalid_input",
            warning="ข้อความต้องเป็น string; คงข้อความเดิมไว้",
        )
    if not text:
        return _result(
            text,
            translated=False,
            source_language=source_language,
            target_language=target_language,
            reason="empty_text",
        )
    try:
        byte_length = len(text.encode("utf-8"))
    except UnicodeError:
        return _passthrough(
            text,
            source_language,
            target_language,
            reason="invalid_text_encoding",
            warning="อ่านข้อความสำหรับแปลไม่ได้; คงข้อความเดิมไว้",
        )
    if byte_length > MAX_TEXT_BYTES:
        return _passthrough(
            text,
            source_language,
            target_language,
            reason="text_too_large",
            warning="ข้อความยาวเกินขนาดที่กำหนด; ไม่ได้ส่งไปบริการแปล",
        )

    cache_error = False
    try:
        cached = _translation_from_cache(text, source_language, target_language, topic=cache_topic)
    except translation_store.TranslationStoreError:
        cached = None
        cache_error = True
    if cached is not None:
        return cached

    if provider == "offline":
        result = _passthrough(
            text,
            source_language,
            target_language,
            reason="offline_cache_miss",
            warning="เลือกโหมดออฟไลน์; ไม่พบคำแปลที่อนุมัติใน JSONL store จึงคงข้อความเดิมไว้",
        )
        if cache_error:
            result = _offline_warning(result, cache_error=True)
        return result

    if provider == "aws":
        region, access_key_id, secret_access_key = _read_settings()
        if not access_key_id or not secret_access_key:
            result = _passthrough(
                text,
                source_language,
                target_language,
                reason="missing_credentials",
                warning=_PROVIDER_WARNINGS["aws"],
            )
            return _offline_warning(result, cache_error=cache_error)
        try:
            client = _make_client(region, access_key_id, secret_access_key)
        except Exception:  # noqa: BLE001 - safe offline fallback on SDK setup errors
            client = None
        if client is None:
            result = _passthrough(
                text,
                source_language,
                target_language,
                reason="boto3_missing_or_unavailable",
                warning=_PROVIDER_WARNINGS["aws"],
            )
            return _offline_warning(result, cache_error=cache_error)

        result = _translate_with_client(client, text, source_language, target_language)
        if not result.get("translated"):
            if source_language == "th" and target_language == "en":
                logged = _log_aws_attempt(
                    text,
                    "",
                    text,
                    f"fail:{result.get('reason', 'aws_unavailable')}",
                    topic=cache_topic,
                    fail_stage="provider",
                )
            else:
                logged = _log_aws_reverse_attempt(
                    "",
                    text,
                    "",
                    f"fail:{result.get('reason', 'aws_unavailable')}",
                    topic=cache_topic,
                    fail_stage="provider",
                )
            if not logged:
                result = _append_warning(result, "บันทึก raw translation log ไม่สำเร็จ")
            return _offline_warning(result, cache_error=cache_error)

        if source_language == "th" and target_language == "en":
            thai_text = text
            raw_english = result["text"]
            output_text = raw_english
            inferred_topic = (
                translation_store.normalize_topic(topic)
                if topic is not None
                else translation_store.normalize_topic(log_filter.classify_topic(thai_text, raw_english))
            )
            passed, filter_reason, fixed_english = filter_translation(
                thai_text,
                raw_english,
                topic=inferred_topic,
                dir="th2en",
            )
            reverse_direction = False
            log_warning = "บันทึก translation_logs ไม่สำเร็จ"
        elif source_language == "en" and target_language == "th":
            thai_text = result["text"]
            raw_english = text
            output_text = thai_text
            inferred_topic = (
                translation_store.normalize_topic(topic)
                if topic is not None
                else translation_store.normalize_topic(log_filter.classify_topic(thai_text, raw_english))
            )
            passed, filter_reason, fixed_english = filter_english_to_th(
                raw_english,
                thai_text,
                topic=inferred_topic,
                dir="en2th",
            )
            reverse_direction = True
            log_warning = "บันทึก raw translation log ไม่สำเร็จ"
        else:
            return result

        log_status = f"pass:{filter_reason}" if passed else f"fail:{filter_reason}"
        if reverse_direction:
            logged = _log_aws_reverse_attempt(
                thai_text,
                raw_english,
                fixed_english,
                log_status,
                topic=inferred_topic,
                fail_stage="filter" if not passed else "",
            )
        else:
            logged = _log_aws_attempt(
                thai_text,
                raw_english,
                fixed_english,
                log_status,
                topic=inferred_topic,
                fail_stage="filter" if not passed else "",
            )
        if not passed:
            result = dict(result)
            result.update({
                "reason": "filter_rejected",
                "filter_reason": filter_reason,
                "source": "aws_temporary",
                "cache_hit": False,
                "approved": False,
                "warning": (
                    f"ตัวกรองไม่ผ่าน ({filter_reason}); ไม่บันทึกลงฐานข้อมูลหลัก "
                    "และคืนผล AWS ไว้ใช้ชั่วคราว"
                ),
            })
            if not logged:
                result = _append_warning(result, log_warning)
            return result

        stored_topic = inferred_topic
        try:
            saved = translation_store.save(
                thai_text,
                fixed_english,
                stored_topic,
                "aws",
                80,
                dir="en2th" if reverse_direction else "th2en",
            )
        except translation_store.TranslationStoreError as exc:
            rejection = str(exc).partition(":")
            if rejection[0] == "translation_rejected":
                result = dict(result)
                result.update({
                    "reason": "filter_rejected",
                    "filter_reason": rejection[2] or filter_reason,
                    "source": "aws_temporary",
                    "cache_hit": False,
                    "approved": False,
                    "warning": (
                        f"ตัวกรองไม่ผ่าน ({rejection[2] or filter_reason}); "
                        "ไม่บันทึกลง JSONL และคืนผล AWS ไว้ใช้ชั่วคราว"
                    ),
                })
                return result
            result = _result(
                output_text,
                translated=True,
                source_language=source_language,
                target_language=target_language,
                reason="store_unavailable",
                warning="ตัวกรองผ่าน แต่ JSONL store ใช้ไม่ได้; ไม่ได้บันทึกคำแปล",
            )
            result.update({"source": "aws", "cache_hit": False, "approved": False})
            if not logged:
                result = _append_warning(result, log_warning)
            return result

        final_text = str(saved["en"] if target_language == "en" else saved["th"])
        result = _result(
            final_text,
            translated=True,
            source_language=source_language,
            target_language=target_language,
            reason="ok",
        )
        result.update({
            "source": str(saved["src"]),
            "cache_hit": False,
            "approved": int(saved.get("score", 0)) >= PASS_SCORE,
            "score": int(saved["score"]),
            "use": int(saved["use"]),
            "topic": str(saved["topic"]),
            "pivot": str(saved["pivot"]),
            "filter_reason": filter_reason,
        })
        if not logged:
            result = _append_warning(result, log_warning)
        return result

    if provider == "google":
        result = _translate_google(text, source_language, target_language)
    else:
        result = _translate_libretranslate(text, source_language, target_language)
    if not result.get("translated"):
        result = _offline_warning(result, cache_error=cache_error)
    return result


def th_to_en(
    text: str,
    *,
    translator: str | None = None,
    topic: str | None = None,
) -> dict[str, Any]:
    """Translate Thai to English; an optional topic selects its cache meaning."""
    if topic is None:
        return _translate_text(text, "th", "en", translator)
    return _translate_text(text, "th", "en", translator, topic=topic)


def en_to_th(
    text: str,
    *,
    translator: str | None = None,
    topic: str | None = None,
) -> dict[str, Any]:
    """Translate English to Thai; an optional topic selects its cache meaning."""
    if topic is None:
        return _translate_text(text, "en", "th", translator)
    return _translate_text(text, "en", "th", translator, topic=topic)


def auto_translate(
    text: str,
    target_lang: str,
    *,
    translator: str | None = None,
    topic: str | None = None,
) -> dict[str, Any]:
    """Translate Thai/English after local script detection using the selected provider."""
    target = str(target_lang or "").strip().casefold()
    if target not in SUPPORTED_LANGUAGES:
        raise ValueError("target_lang must be 'th' or 'en'")
    provider = _resolve_translator(translator)
    if not isinstance(text, str):
        return _passthrough(
            "",
            None,
            target,
            reason="invalid_input",
            warning="ข้อความต้องเป็น string; คงข้อความเดิมไว้",
        )

    source = detect_language(text)
    if source is None:
        return _passthrough(
            text,
            None,
            target,
            reason="language_detection_failed",
            warning="ตรวจภาษาไทย/อังกฤษไม่สำเร็จ; คงข้อความเดิมไว้",
        )
    if source == target:
        return _result(
            text,
            translated=False,
            source_language=source,
            target_language=target,
            warning="ข้อความอยู่ในภาษาเป้าหมายแล้ว",
            reason="already_target_language",
        )
    if topic is None:
        return _translate_text(text, source, target, provider)
    return _translate_text(text, source, target, provider, topic=topic)


def translate(
    text: str,
    target_lang: str | None = None,
    *,
    translator: str | None = None,
    topic: str | None = None,
) -> dict[str, Any]:
    """Translate Thai/English text, defaulting to the opposite detected language.

    The result uses the same metadata dictionary as ``th_to_en`` and
    ``en_to_th``. If no provider credentials are configured, approved cache
    hits still work and cache misses safely return the original text offline.
    """
    source = detect_language(text) if isinstance(text, str) else None
    target = target_lang
    if target is None:
        target = "en" if source == "th" else "th" if source == "en" else "en"
    if topic is None:
        return auto_translate(text, target, translator=translator)
    return auto_translate(text, target, translator=translator, topic=topic)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Translate Thai/English using the selected provider (AWS, Google, LibreTranslate, or offline).",
    )
    text_group = parser.add_mutually_exclusive_group(required=True)
    text_group.add_argument("--th", metavar="TEXT", help="Thai text to translate to English")
    text_group.add_argument("--en", metavar="TEXT", help="English text to translate to Thai")
    text_group.add_argument("--text", metavar="TEXT", help="Auto-detect Thai/English source")
    parser.add_argument("--to", required=True, choices=sorted(SUPPORTED_LANGUAGES), help="target language")
    parser.add_argument("--topic", default=None, help="user-defined topic label; any safe name is accepted")
    parser.add_argument(
        "--translator",
        choices=sorted(TRANSLATORS),
        default=None,
        help="override the provider selected in /ตั้งค่า (aws, google, libretranslate, offline)",
    )
    return parser


def build_command_parser() -> argparse.ArgumentParser:
    """Build the named translation/cache command CLI without dangerous actions."""
    parser = argparse.ArgumentParser(description="Thai-English translation cache commands")
    commands = parser.add_subparsers(dest="command", required=True)

    translate = commands.add_parser("translate", help="translate text; use approved JSONL entries first")
    translate_group = translate.add_mutually_exclusive_group()
    translate_group.add_argument("--th", metavar="TEXT", help="Thai text to translate to English")
    translate_group.add_argument("--en", metavar="TEXT", help="English text to translate to Thai")
    translate_group.add_argument("--text", metavar="TEXT", help="auto-detect source language")
    translate.add_argument("text_arg", nargs="?", help="text to translate (auto-detected)")
    translate.add_argument("--to", choices=sorted(SUPPORTED_LANGUAGES), help="target language (inferred by default)")
    translate.add_argument("--translator", choices=sorted(TRANSLATORS), default=None)
    translate.add_argument("--topic", default=None, help="user-defined topic label; any safe name is accepted")

    fix = commands.add_parser("translate-fix", help="teach or correct an approved Thai-English pair")
    fix.add_argument("thai_text", nargs="?", help="Thai text")
    fix.add_argument("english_text", nargs="?", help="correct English translation")
    fix.add_argument("--th", dest="thai_option", metavar="TEXT", help="Thai text")
    fix.add_argument("--en", dest="english_option", metavar="TEXT", help="correct English translation")
    fix.add_argument("--topic", default="general", help="user-defined topic label; creates a topic on first save")

    logs = commands.add_parser("translate-logs", help="show recent filter logs or a date's raw JSONL")
    logs.add_argument("--date", metavar="YYYY-MM-DD", help="show the raw daily JSONL log")
    logs.add_argument("--limit", type=int, default=None, help="row limit (default 20 for DB history; 1000 for raw LOG)")

    filter_logs = commands.add_parser("translate-filter", help="filter one daily LOG into topic JSONL files")
    filter_logs.add_argument("--date", metavar="YYYY-MM-DD", default=None, help="date to filter (defaults to today)")

    commands.add_parser("translate-stats", help="show shard capacities, daily logs, and AWS calls saved")
    return parser


def _translate_cli(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    explicit_text = args.th if args.th is not None else args.en
    explicit_language = "th" if args.th is not None else ("en" if args.en is not None else None)
    text = explicit_text if explicit_language else args.text
    if text is None:
        text = args.text_arg
    if text is None:
        parser.error("translate requires text or --th/--en/--text")

    if explicit_language:
        target = args.to or ("en" if explicit_language == "th" else "th")
        expected_target = "en" if explicit_language == "th" else "th"
        if target != expected_target:
            parser.error(f"--{explicit_language} requires --to {expected_target}")
        result = th_to_en(text, translator=args.translator, topic=args.topic) if explicit_language == "th" else en_to_th(
            text, translator=args.translator, topic=args.topic
        )
    else:
        detected = detect_language(text)
        if detected is None and not args.to:
            parser.error("cannot detect source language; provide --to with --text")
        target = args.to or ("en" if detected == "th" else "th")
        result = auto_translate(text, target, translator=args.translator, topic=args.topic)

    print(_safe_terminal_text(result["text"]))
    print(f"translated={str(bool(result['translated'])).lower()}")
    if result.get("pivot"):
        print(
            f"topic={_safe_terminal_text(str(result.get('topic', 'general')))} "
            f"pivot={_safe_terminal_text(str(result['pivot']))}"
        )
    if result.get("warning"):
        print(f"⚠️ {_safe_terminal_text(result['warning'])}", file=sys.stderr)
    return 0


def format_filter_summary(result: dict[str, Any]) -> str:
    """Format a daily filter result for terminal and interactive callers."""
    lines = [
        f"คัดกรอง {result.get('file', 'LOG')} — "
        f"pass {result.get('moved_pass', 0)}, fail {result.get('moved_fail', 0)}, "
        f"save failures {result.get('save_failures', 0)}",
        "ไฟล์เรื่อง: "
        + ", ".join(
            f"{topic}={count}"
            for topic, count in sorted((result.get("topic_counts") or {}).items())
        ),
        "สถานะ: " + ("ครบถ้วน" if result.get("complete") else "ยังไม่ครบ; คง LOG ดิบไว้"),
    ]
    if result.get("error"):
        lines.append(f"error={_safe_terminal_text(result['error'])}")
    return "\n".join(lines)


def format_log_clock_context(log_date: str | None = None) -> str:
    """Show the UTC log day alongside unchanged machine and Bangkok display clocks."""
    utc_day = log_date or time_utils.get_log_date()
    machine_now = time_utils.get_display_now().strftime("%Y-%m-%d %H:%M:%S")
    bangkok_now = time_utils.get_display_now_bangkok().strftime("%Y-%m-%d %H:%M:%S")
    return (
        f"LOG วันที่ {utc_day} (UTC) | "
        f"เวลาเครื่อง {machine_now} | เปิดดูตอน {bangkok_now} Bangkok"
    )


def format_translation_stats() -> str:
    """Summarize cache hits and per-file JSONL capacity without reading row text."""
    stats = translation_store.get_stats()
    topic_files = translation_store.get_file_stats()
    raw_logs = log_filter.daily_log_stats()
    archive = session_startup.archive_stats()
    lines = [
        "=== Translation stats ===",
        format_log_clock_context(),
        f"คำแปลที่อนุมัติใน DB: {stats['translation_count']}",
        f"จำนวนครั้งที่ใช้ DB: {stats['db_use_count']}",
        f"จำนวนครั้งที่ประหยัดการเรียก AWS: {stats['aws_saved_count']}",
        "ไฟล์ JSONL คำแปล:",
    ]
    if topic_files:
        for item in topic_files:
            state = {
                "full": "เต็ม",
                "near_full": f"ใกล้เต็ม (เหลือ {item['remaining']})",
                "ok": f"ปกติ (เหลือ {item['remaining']})",
            }.get(item["status"], "ไม่ทราบสถานะ")
            lines.append(
                f"- {_safe_terminal_text(item['path'])}: "
                f"{item['line_count']}/{item['limit']} บรรทัด — {state}"
            )
    else:
        lines.append("- ยังไม่มีไฟล์ JSONL คำแปล")

    lines.append("LOG รายวัน:")
    if raw_logs:
        for item in raw_logs:
            state = {
                "full": "เต็ม; ไฟล์ถัดไปใช้วันถัดไป",
                "near_full": f"ใกล้เต็ม (เหลือ {item['remaining']})",
                "ok": f"ปกติ (เหลือ {item['remaining']})",
            }.get(item["status"], "ไม่ทราบสถานะ")
            lines.append(
                f"- {item['path']}: {item['line_count']}/{item['limit']} บรรทัด — {state}"
            )
    else:
        lines.append("- ยังไม่มี LOG รายวัน")
    lines.extend((
        f"ไฟล์ LOG ใน legacy archive: {archive['archive_files']}",
        f"พื้นที่ raw LOG ใน legacy archive: {archive['archive_bytes'] / 1024:.2f} KB",
        f"พื้นที่ที่ลบจาก archive: {archive['expired_deleted_bytes'] / 1024:.2f} KB "
        "(ปิดการลบ LOG วันเก่าอัตโนมัติ)",
    ))
    return "\n".join(lines)


def _command_cli(argv: list[str]) -> int:
    parser = build_command_parser()
    args = parser.parse_args(argv)

    if args.command == "translate":
        return _translate_cli(args, parser)

    if args.command == "translate-fix":
        thai = args.thai_option if args.thai_option is not None else args.thai_text
        english = args.english_option if args.english_option is not None else args.english_text
        if args.thai_option is not None and args.thai_text is not None:
            parser.error("use positional text or --th/--en, not both")
        if args.english_option is not None and args.english_text is not None:
            parser.error("use positional text or --th/--en, not both")
        if not thai or not english:
            parser.error("translate-fix requires Thai and corrected English text")
        try:
            saved = translation_store.save(thai, english, args.topic, "manual", 100)
        except translation_store.TranslationStoreError as exc:
            print(f"บันทึกคำแปลไม่สำเร็จ ({exc})", file=sys.stderr)
            return 1
        print(
            f"สอนคำแปลแล้ว: {_safe_terminal_text(saved['th'])} = "
            f"{_safe_terminal_text(saved['en'])} "
            f"(topic={_safe_terminal_text(saved['topic'])}, "
            f"pivot={_safe_terminal_text(saved['pivot'])}, "
            f"source={saved['src']}, score={saved['score']}, approved={saved['ok']})"
        )
        return 0

    if args.command == "translate-logs":
        if args.date is not None:
            try:
                limit = (
                    translation_store.MAX_DAILY_LOG_LINES
                    if args.limit is None
                    else args.limit
                )
                result = log_filter.read_daily_log(args.date, limit=limit)
            except log_filter.LogFilterError as exc:
                print(f"อ่าน raw LOG ไม่สำเร็จ ({exc})", file=sys.stderr)
                return 1
            print(format_log_clock_context(result["date"]))
            if result["error"] == "log_missing":
                print(f"ไม่พบ raw LOG {result['file']}")
                return 0
            print(f"=== Raw LOG {result['date']} UTC ({result['total_lines']} แถว) ===")
            for line in result["lines"]:
                safe_line = _safe_terminal_text(line)
                if len(safe_line) > 4000:
                    safe_line = safe_line[:4000] + " … [ตัดทอนเพื่อแสดงผล]"
                print(safe_line)
            if result["truncated"]:
                print(f"แสดง {len(result['lines'])} จาก {result['total_lines']} แถว; ใช้ --limit เพื่อปรับจำนวน")
            return 0

        print(format_log_clock_context())
        try:
            logs = translation_db.get_recent_logs(args.limit or 20)
        except translation_db.TranslationDBError as exc:
            print(f"อ่าน translation_logs ไม่สำเร็จ ({exc})", file=sys.stderr)
            return 1
        if not logs:
            print("ยังไม่มี translation logs")
            return 0
        for item in logs:
            print(
                f"{_safe_terminal_text(item['created_at'])} | "
                f"{_safe_terminal_text(item['status'])} | "
                f"ไทย: {_safe_terminal_text(item['th_text'])[:240]} | "
                f"AWS ดิบ: {_safe_terminal_text(item['en_text_raw_from_aws'])[:240]} | "
                f"สุดท้าย: {_safe_terminal_text(item['en_text_final'])[:240]}"
            )
        return 0

    if args.command == "translate-filter":
        try:
            result = log_filter.filter_daily_log(args.date, emit=False)
        except log_filter.LogFilterError as exc:
            print(f"คัดกรอง raw LOG ไม่สำเร็จ ({exc})", file=sys.stderr)
            return 1
        print(format_filter_summary(result))
        return 0 if result.get("complete") else 1

    try:
        summary = format_translation_stats()
    except (translation_store.TranslationStoreError, log_filter.LogFilterError) as exc:
        print(f"อ่านสถิติ translation cache/LOG ไม่สำเร็จ ({exc})", file=sys.stderr)
        return 1
    print(summary)
    return 0


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    command_names = {"translate", "translate-fix", "translate-logs", "translate-filter", "translate-stats"}
    if arguments and arguments[0] in command_names:
        return _command_cli(arguments)

    parser = build_parser()
    args = parser.parse_args(arguments)
    provider = _resolve_translator(args.translator)
    if args.th is not None:
        if args.to != "en":
            parser.error("--th requires --to en")
        result = th_to_en(args.th, translator=provider, topic=args.topic)
    elif args.en is not None:
        if args.to != "th":
            parser.error("--en requires --to th")
        result = en_to_th(args.en, translator=provider, topic=args.topic)
    else:
        result = auto_translate(args.text, args.to, translator=provider, topic=args.topic)

    print(_safe_terminal_text(result["text"]))
    print(f"translated={str(bool(result['translated'])).lower()}")
    if result.get("pivot"):
        print(
            f"topic={_safe_terminal_text(str(result.get('topic', 'general')))} "
            f"pivot={_safe_terminal_text(str(result['pivot']))}"
        )
    if result.get("warning"):
        print(f"⚠️ {_safe_terminal_text(result['warning'])}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    arguments = list(sys.argv[1:])
    if not any(argument in {"-h", "--help"} for argument in arguments):
        session_startup.on_session_start()
    raise SystemExit(main(arguments))
