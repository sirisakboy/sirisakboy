# -*- coding: utf-8 -*-
"""Optional Thai/English translation tools for AWS, Google and LibreTranslate.

Provider choice is local and explicit. A failed provider always falls back to
passthrough; this module never fails over to another online provider, reads RCMB
chat/memory, or changes the assistant/model pipeline.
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
        "ตั้ง AWS_REGION/AWS_ACCESS_KEY_ID/AWS_SECRET_ACCESS_KEY ใน environment "
        "หรือคัดลอก ai_again/.env.example เป็น ai_again/.env; ห้ามใช้ root key"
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
    """Return AWS region and credentials from env/local settings or ai_again/.env."""
    _load_user_settings()
    _load_env_file()
    region = os.environ.get("AWS_REGION", "").strip() or DEFAULT_REGION
    access_key_id = os.environ.get("AWS_ACCESS_KEY_ID", "").strip()
    secret_access_key = os.environ.get("AWS_SECRET_ACCESS_KEY", "").strip()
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
    """Build a Translate client with explicit credentials and bounded timeouts."""
    try:
        import boto3
        from botocore.config import Config
    except ImportError:
        return None

    return boto3.client(
        "translate",
        region_name=region,
        aws_access_key_id=access_key_id,
        aws_secret_access_key=secret_access_key,
        config=Config(
            connect_timeout=3,
            read_timeout=REQUEST_TIMEOUT_SECONDS,
            retries={"max_attempts": 1, "mode": "standard"},
        ),
    )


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
) -> dict[str, Any]:
    provider = _resolve_translator(translator)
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
    if provider == "offline":
        return _passthrough(
            text,
            source_language,
            target_language,
            reason="offline_passthrough",
            warning=_PROVIDER_WARNINGS["offline"],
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

    if provider == "aws":
        region, access_key_id, secret_access_key = _read_settings()
        if not access_key_id or not secret_access_key:
            return _passthrough(
                text,
                source_language,
                target_language,
                reason="missing_credentials",
                warning=_PROVIDER_WARNINGS["aws"],
            )
        try:
            client = _make_client(region, access_key_id, secret_access_key)
        except Exception:  # noqa: BLE001 - safe offline fallback on SDK setup errors
            client = None
        if client is None:
            return _passthrough(
                text,
                source_language,
                target_language,
                reason="boto3_missing_or_unavailable",
                warning=_PROVIDER_WARNINGS["aws"],
            )
        return _translate_with_client(client, text, source_language, target_language)
    if provider == "google":
        return _translate_google(text, source_language, target_language)
    return _translate_libretranslate(text, source_language, target_language)


def th_to_en(text: str, *, translator: str | None = None) -> dict[str, Any]:
    """Translate Thai to English using the selected provider or offline passthrough."""
    return _translate_text(text, "th", "en", translator)


def en_to_th(text: str, *, translator: str | None = None) -> dict[str, Any]:
    """Translate English to Thai using the selected provider or offline passthrough."""
    return _translate_text(text, "en", "th", translator)


def auto_translate(
    text: str,
    target_lang: str,
    *,
    translator: str | None = None,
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
    return _translate_text(text, source, target, provider)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Translate Thai/English using the selected provider (AWS, Google, LibreTranslate, or offline).",
    )
    text_group = parser.add_mutually_exclusive_group(required=True)
    text_group.add_argument("--th", metavar="TEXT", help="Thai text to translate to English")
    text_group.add_argument("--en", metavar="TEXT", help="English text to translate to Thai")
    text_group.add_argument("--text", metavar="TEXT", help="Auto-detect Thai/English source")
    parser.add_argument("--to", required=True, choices=sorted(SUPPORTED_LANGUAGES), help="target language")
    parser.add_argument(
        "--translator",
        choices=sorted(TRANSLATORS),
        default=None,
        help="override the provider selected in /ตั้งค่า (aws, google, libretranslate, offline)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    provider = _resolve_translator(args.translator)
    if args.th is not None:
        if args.to != "en":
            parser.error("--th requires --to en")
        result = th_to_en(args.th, translator=provider)
    elif args.en is not None:
        if args.to != "th":
            parser.error("--en requires --to th")
        result = en_to_th(args.en, translator=provider)
    else:
        result = auto_translate(args.text, args.to, translator=provider)

    print(_safe_terminal_text(result["text"]))
    print(f"translated={str(bool(result['translated'])).lower()}")
    if result.get("warning"):
        print(f"⚠️ {result['warning']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
