# -*- coding: utf-8 -*-
"""Allowlisted local settings storage for the `/ตั้งค่า` command.

The file is memory/settings.local (ignored by Git) and written with owner-only
permissions where supported. Environment variables supplied by the shell take
precedence over saved values. Secrets are never returned for display.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import unicodedata
from urllib.parse import urlsplit

import config as C


SETTINGS_FILENAME = "settings.local"
TOGGLE_DEFAULTS = {
    "AI_AGAIN_WIKIPEDIA": True,
    "AI_AGAIN_GOOGLE_SEARCH": True,
    "AI_AGAIN_GOOGLE_DEEP_SEARCH": True,
    "AI_AGAIN_MOTOZMO": False,
    "AI_AGAIN_PUBLIC_AI": False,
    "AI_AGAIN_PUBLIC_IMAGE": False,
    "AI_AGAIN_GOOGLE_TTS": False,
    "AI_AGAIN_WEBSITE_SCAN": False,
}
SECRET_KEYS = {
    "GEMINI_API_KEY",
    "GOOGLE_TTS_API_KEY",
    "GOOGLE_API_KEY",
    "GOOGLE_TRANSLATE_API_KEY",
    "AI_AGAIN_LIBRETRANSLATE_API_KEY",
    "AI_AGAIN_SUPABASE_KEY",
    "AI_AGAIN_DEVICE_TOKEN",
}
URL_KEYS = {"AI_AGAIN_SUPABASE_URL", "AI_AGAIN_LIBRETRANSLATE_URL"}
ENUM_VALUES = {
    "AI_AGAIN_TRANSLATOR_PROVIDER": {"aws", "google", "libretranslate", "offline"},
}
NON_SECRET_KEYS = {
    "AI_AGAIN_TRANSLATOR_PROVIDER",
    "GOOGLE_CSE_ID",
    "AI_AGAIN_LIBRETRANSLATE_URL",
    "AI_AGAIN_SUPABASE_URL",
    "AI_AGAIN_DEVICE_ID",
    "AI_AGAIN_WHISPER_BIN",
    "AI_AGAIN_WHISPER_MODEL",
    "AI_AGAIN_MOTOZMO_SERVER",
    "AI_AGAIN_MOTOZMO_NODE",
    "AI_AGAIN_OSIRIS_URL",
    "AI_AGAIN_WEBSCAN_ALLOWLIST",
}
ALLOWED_KEYS = set(TOGGLE_DEFAULTS) | SECRET_KEYS | NON_SECRET_KEYS

_LOCK = threading.RLock()
_ACTIVE_DIRECTORY: str | None = None
_APPLIED_KEYS: set[str] = set()
_BASE_ENV: dict[str, str | None] = {}
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_UNSAFE_BIDI = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u200e\u200f\u200b")


class SettingsError(RuntimeError):
    """Safe settings error; it never contains a supplied setting value."""

    def __init__(self, code: str = "settings_io"):
        self.code = code if code in {"settings_io", "invalid_settings", "invalid_value", "unknown_key"} else "settings_io"
        super().__init__(self.code)


def settings_path(memory_dir: str | None = None) -> str:
    directory = os.path.abspath(os.path.expanduser(memory_dir or C.MEMORY_DIR))
    return os.path.join(directory, SETTINGS_FILENAME)


def _read_file(path: str) -> dict[str, str]:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise SettingsError("invalid_settings") from None
    if not isinstance(payload, dict):
        raise SettingsError("invalid_settings")
    values: dict[str, str] = {}
    for key, value in payload.items():
        if key not in ALLOWED_KEYS:
            continue
        if not isinstance(value, str):
            raise SettingsError("invalid_settings")
        values[key] = validate_value(key, value)
    return values


def _write_file(path: str, values: dict[str, str]) -> None:
    directory = os.path.dirname(path)
    try:
        os.makedirs(directory, exist_ok=True)
        if not values:
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
            return
        fd, temporary = tempfile.mkstemp(prefix=".settings-", suffix=".tmp", dir=directory)
        try:
            try:
                os.fchmod(fd, 0o600)
            except (AttributeError, OSError):
                pass
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(values, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.chmod(temporary, 0o600)
            except OSError:
                pass
            os.replace(temporary, path)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            try:
                os.remove(temporary)
            except OSError:
                pass
            raise
    except OSError:
        raise SettingsError("settings_io") from None


def validate_value(key: str, value: str) -> str:
    if key not in ALLOWED_KEYS:
        raise SettingsError("unknown_key")
    if not isinstance(value, str):
        raise SettingsError("invalid_value")
    value = value.strip()
    if not value or len(value) > (4096 if key in SECRET_KEYS else 2048):
        raise SettingsError("invalid_value")
    if _CONTROL_RE.search(value) or any(
        char in _UNSAFE_BIDI or unicodedata.category(char) in {"Cc", "Cs"}
        for char in value
    ):
        raise SettingsError("invalid_value")
    if key in TOGGLE_DEFAULTS:
        lowered = value.casefold()
        if lowered in {"1", "true", "on", "yes"}:
            return "1"
        if lowered in {"0", "false", "off", "no"}:
            return "0"
        raise SettingsError("invalid_value")
    if key in ENUM_VALUES:
        lowered = value.casefold()
        if lowered not in ENUM_VALUES[key]:
            raise SettingsError("invalid_value")
        return lowered
    if key == "AI_AGAIN_WEBSCAN_ALLOWLIST":
        try:
            from website_scan import WebsiteScanError, parse_allowlist
        except ImportError:
            raise SettingsError("invalid_value") from None
        try:
            hosts = parse_allowlist(value)
        except WebsiteScanError:
            raise SettingsError("invalid_value") from None
        if not hosts:
            raise SettingsError("invalid_value")
        return ",".join(hosts)
    if key in SECRET_KEYS or key == "GOOGLE_CSE_ID" or key == "AI_AGAIN_DEVICE_ID":
        if any(char.isspace() for char in value):
            raise SettingsError("invalid_value")
    if key in URL_KEYS:
        try:
            parts = urlsplit(value)
            if (
                parts.scheme.casefold() != "https"
                or not parts.hostname
                or parts.username
                or parts.password
                or parts.port not in (None, 443)
                or parts.path not in ("", "/")
                or parts.query
                or parts.fragment
                or "?" in value
                or "#" in value
                or any(char.isspace() for char in value)
            ):
                raise SettingsError("invalid_value")
        except ValueError:
            raise SettingsError("invalid_value") from None
        return value.rstrip("/")
    if key == "AI_AGAIN_OSIRIS_URL":
        try:
            parts = urlsplit(value)
            if (
                parts.scheme.casefold() != "https"
                or (parts.hostname or "").casefold() != "osirisai.live"
                or parts.port not in (None, 443)
                or parts.path not in ("", "/")
                or parts.username
                or parts.password
                or parts.fragment
            ):
                raise SettingsError("invalid_value")
        except ValueError:
            raise SettingsError("invalid_value") from None
        return value
    return value


def _restore_key(key: str) -> None:
    previous = _BASE_ENV.get(key)
    if previous is None:
        os.environ.pop(key, None)
    else:
        os.environ[key] = previous
    _BASE_ENV.pop(key, None)
    _APPLIED_KEYS.discard(key)


def _activate_directory(directory: str) -> None:
    global _ACTIVE_DIRECTORY
    if _ACTIVE_DIRECTORY == directory:
        return
    for key in list(_APPLIED_KEYS):
        _restore_key(key)
    _ACTIVE_DIRECTORY = directory


def load(memory_dir: str | None = None) -> dict:
    """Apply local overrides only when the shell has not already set a key."""
    directory = os.path.abspath(os.path.expanduser(memory_dir or C.MEMORY_DIR))
    path = settings_path(directory)
    with _LOCK:
        _activate_directory(directory)
        values = _read_file(path)
        for key in list(_APPLIED_KEYS):
            if key not in values:
                _restore_key(key)
        for key, value in values.items():
            if key in _APPLIED_KEYS:
                os.environ[key] = value
            elif key not in os.environ:
                _BASE_ENV[key] = None
                os.environ[key] = value
                _APPLIED_KEYS.add(key)
        return {"loaded": len(values), "path": path}


def set_value(key: str, value: str, memory_dir: str | None = None) -> None:
    """Persist an allowlisted setting, then apply it to this process."""
    normalized = validate_value(key, value)
    directory = os.path.abspath(os.path.expanduser(memory_dir or C.MEMORY_DIR))
    path = settings_path(directory)
    with _LOCK:
        _activate_directory(directory)
        values = _read_file(path)
        values[key] = normalized
        _write_file(path, values)
        if key not in _APPLIED_KEYS:
            _BASE_ENV[key] = os.environ.get(key)
            _APPLIED_KEYS.add(key)
        os.environ[key] = normalized


def clear_value(key: str, memory_dir: str | None = None) -> bool:
    """Remove a local override; restore any shell-provided value."""
    if key not in ALLOWED_KEYS:
        raise SettingsError("unknown_key")
    directory = os.path.abspath(os.path.expanduser(memory_dir or C.MEMORY_DIR))
    path = settings_path(directory)
    with _LOCK:
        _activate_directory(directory)
        values = _read_file(path)
        existed = key in values
        values.pop(key, None)
        if existed:
            _write_file(path, values)
        if key in _APPLIED_KEYS:
            _restore_key(key)
        return existed


def is_secret(key: str) -> bool:
    return key in SECRET_KEYS


def is_set(key: str) -> bool:
    if key not in ALLOWED_KEYS:
        raise SettingsError("unknown_key")
    return bool(os.environ.get(key, "").strip())


def effective_non_secret_value(key: str, memory_dir: str | None = None) -> str:
    """Return a non-secret setting with shell-environment precedence.

    The local file remains the source of truth when the setting has not been
    exported by the shell. Restricting this accessor to non-secret keys avoids
    creating an API that can accidentally expose credentials to presentation
    code.
    """
    if key not in NON_SECRET_KEYS:
        raise SettingsError("unknown_key")
    if key in os.environ:
        return os.environ.get(key, "")
    directory = os.path.abspath(os.path.expanduser(memory_dir or C.MEMORY_DIR))
    path = settings_path(directory)
    with _LOCK:
        values = _read_file(path)
        return values.get(key, "")


def effective_toggle(key: str) -> bool:
    """Resolve canonical booleans; malformed environment values fail closed to the default."""
    if key not in TOGGLE_DEFAULTS:
        raise SettingsError("unknown_key")
    raw = os.environ.get(key)
    if raw is None:
        return TOGGLE_DEFAULTS[key]
    normalized = raw.strip().casefold()
    if normalized in {"1", "true", "on", "yes"}:
        return True
    if normalized in {"0", "false", "off", "no"}:
        return False
    return TOGGLE_DEFAULTS[key]
