# -*- coding: utf-8 -*-
"""Upload approved translation-cache snapshots to Dropbox (stdlib only).

Dropbox is a backup destination, not a live database or source of truth. Each
snapshot contains an approved-only JSONL cache and matching index; raw logs,
the SQLite translation database, unapproved aliases, and other RCMB data are omitted.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path, PurePosixPath
import secrets
import ssl
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from typing import Any, Mapping

from tools import translation_store

DEFAULT_DROPBOX_PATH = "/AI-Again/translation-backups"
DROPBOX_PATH_ENV = "AI_AGAIN_DROPBOX_PATH"
DROPBOX_ACCESS_TOKEN_ENV = "AI_AGAIN_DROPBOX_ACCESS_TOKEN"
DROPBOX_REFRESH_TOKEN_ENV = "AI_AGAIN_DROPBOX_REFRESH_TOKEN"
DROPBOX_APP_KEY_ENV = "AI_AGAIN_DROPBOX_APP_KEY"
DROPBOX_APP_SECRET_ENV = "AI_AGAIN_DROPBOX_APP_SECRET"
DROPBOX_API_BASE = "https://api.dropboxapi.com/2"
DROPBOX_CONTENT_BASE = "https://content.dropboxapi.com/2"
DROPBOX_TOKEN_URL = "https://api.dropbox.com/oauth2/token"
TIMEOUT_SECONDS = 6
MAX_ENV_FILE_BYTES = 16 * 1024
MAX_RESPONSE_BYTES = 64 * 1024
MAX_CACHE_RECORDS = 50_000
MAX_SNAPSHOT_BYTES = 100 * 1024 * 1024
_BACKUP_FORMAT = "ai-again-translation-cache"
_ENV_KEYS = frozenset({
    DROPBOX_PATH_ENV,
    DROPBOX_ACCESS_TOKEN_ENV,
    DROPBOX_REFRESH_TOKEN_ENV,
    DROPBOX_APP_KEY_ENV,
    DROPBOX_APP_SECRET_ENV,
})
_ENV_PATH = Path(__file__).resolve().parents[1] / ".env"


class DropboxSyncError(RuntimeError):
    """Safe error code for a failed optional Dropbox backup."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


class _DropboxHTTPError(Exception):
    def __init__(self, status: int, body: bytes):
        self.status = status
        self.body = body
        super().__init__(f"Dropbox HTTP {status}")


@dataclass(frozen=True)
class DropboxConfig:
    path: str
    access_token: str = ""
    refresh_token: str = ""
    app_key: str = ""
    app_secret: str = ""

    @property
    def uses_refresh_token(self) -> bool:
        return bool(self.refresh_token and self.app_key and self.app_secret)

    @property
    def configured(self) -> bool:
        return bool(self.uses_refresh_token or self.access_token)


@dataclass(frozen=True)
class CacheSnapshot:
    archive: bytes
    record_count: int
    cache_file_count: int


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Do not forward Dropbox tokens to a redirect destination."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _read_dotenv_values(env_path: str | os.PathLike[str] | None = None) -> dict[str, str]:
    """Read only Dropbox settings from a regular, bounded local .env file."""
    file_path = Path(env_path) if env_path is not None else _ENV_PATH
    try:
        if file_path.is_symlink() or not file_path.is_file():
            return {}
        if file_path.stat().st_size > MAX_ENV_FILE_BYTES:
            return {}
        lines = file_path.read_text(encoding="utf-8").splitlines()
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
        if not separator or key not in _ENV_KEYS:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key] = value
    return values


def _safe_secret(value: str) -> bool:
    return bool(value) and value.isascii() and len(value) <= 8192 and all(
        char.isprintable() and not char.isspace() and unicodedata.category(char)[0] != "C"
        for char in value
    )


def _normalize_dropbox_path(value: str | None) -> str:
    raw = (value or DEFAULT_DROPBOX_PATH).strip()
    if (
        not raw.startswith("/")
        or len(raw) > 512
        or any(unicodedata.category(char)[0] == "C" for char in raw)
    ):
        raise DropboxSyncError("invalid_destination")
    parts = raw.split("/")[1:]
    if not parts or any(part in {"", ".", ".."} for part in parts):
        raise DropboxSyncError("invalid_destination")
    normalized = "/" + "/".join(parts)
    if normalized == "/":
        raise DropboxSyncError("invalid_destination")
    return normalized


def _load_config(env_path: str | os.PathLike[str] | None = None) -> DropboxConfig:
    file_values = _read_dotenv_values(env_path)

    def value_for(name: str) -> str:
        return os.environ.get(name, "").strip() or file_values.get(name, "").strip()

    access_token = value_for(DROPBOX_ACCESS_TOKEN_ENV)
    refresh_token = value_for(DROPBOX_REFRESH_TOKEN_ENV)
    app_key = value_for(DROPBOX_APP_KEY_ENV)
    app_secret = value_for(DROPBOX_APP_SECRET_ENV)
    path = _normalize_dropbox_path(value_for(DROPBOX_PATH_ENV))

    for secret in (access_token, refresh_token, app_key, app_secret):
        if secret and not _safe_secret(secret):
            raise DropboxSyncError("invalid_credentials")
    if refresh_token and not (app_key and app_secret) and not access_token:
        raise DropboxSyncError("credentials_incomplete")
    return DropboxConfig(
        path=path,
        access_token=access_token,
        refresh_token=refresh_token,
        app_key=app_key,
        app_secret=app_secret,
    )


def config_status(env_path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """Report Dropbox readiness without returning any credential values."""
    try:
        config = _load_config(env_path)
    except DropboxSyncError as exc:
        return {
            "configured": False,
            "ready": False,
            "reason": exc.reason,
            "destination": "",
        }
    return {
        "configured": config.configured,
        "ready": config.configured,
        "reason": "ready" if config.configured else "not_configured",
        "auth_mode": "refresh_token" if config.uses_refresh_token else (
            "access_token" if config.access_token else "none"
        ),
        "destination": config.path,
    }


def _safe_cache_relative_path(value: str) -> str | None:
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or path.suffix.casefold() != ".jsonl" or path.as_posix() != value:
        return None
    if len(path.parts) == 1 and translation_store._is_v2_relative_path(value):
        return value
    if len(path.parts) == 2 and path.parts[0] in translation_store.CATEGORIES:
        return value
    return None


def _index_key(topic: str, direction: str) -> str:
    return topic if direction == "th2en" else f"en2th::{topic}"


def build_cache_snapshot(*, now: datetime | None = None) -> CacheSnapshot:
    """Create an in-memory ZIP of approved indexed cache rows, excluding logs."""
    grouped_rows: dict[str, list[dict[str, Any]]] = {}
    filtered_index: dict[str, dict[str, str]] = {}
    record_count = 0
    uncompressed_bytes = 0

    try:
        indexed_records = translation_store.iter_indexed_records()
        for relative_path, source_row in indexed_records:
            safe_path = _safe_cache_relative_path(str(relative_path))
            if safe_path is None or not translation_store._is_approved(source_row):
                continue
            thai = source_row.get("th")
            if not isinstance(thai, str) or not thai:
                continue
            topic = translation_store.normalize_topic(str(source_row.get("topic", "general")))
            direction = translation_store.normalize_dir(str(source_row.get("dir", "th2en")))
            if translation_store._is_v2_relative_path(safe_path):
                if not set(translation_store.CACHE_V2_FIELDS).issubset(source_row):
                    continue
                row = {field: source_row[field] for field in translation_store.CACHE_V2_FIELDS}
            else:
                row = dict(source_row)
                row.update({"topic": topic, "dir": direction, "approved": True})
            serialized = json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
            uncompressed_bytes += len(serialized.encode("utf-8"))
            record_count += 1
            if record_count > MAX_CACHE_RECORDS or uncompressed_bytes > MAX_SNAPSHOT_BYTES:
                raise DropboxSyncError("snapshot_too_large")
            grouped_rows.setdefault(safe_path, []).append(row)
            filtered_index.setdefault(thai, {})[_index_key(topic, direction)] = safe_path
    except DropboxSyncError:
        raise
    except (translation_store.TranslationStoreError, OSError, UnicodeError, TypeError, ValueError):
        raise DropboxSyncError("local_cache_unavailable") from None

    if record_count == 0:
        return CacheSnapshot(archive=b"", record_count=0, cache_file_count=0)

    timestamp = now or datetime.now(timezone.utc)
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    timestamp = timestamp.astimezone(timezone.utc)
    manifest = {
        "format": _BACKUP_FORMAT,
        "version": 1,
        "created_at": timestamp.isoformat().replace("+00:00", "Z"),
        "approved_only": True,
        "includes_raw_logs": False,
        "record_count": record_count,
        "cache_file_count": len(grouped_rows),
    }

    buffer = io.BytesIO()
    try:
        with zipfile.ZipFile(
            buffer,
            mode="w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=6,
        ) as archive:
            archive.writestr(
                "index.json",
                json.dumps(filtered_index, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
            )
            for relative_path in sorted(grouped_rows):
                lines = "".join(
                    json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
                    for row in grouped_rows[relative_path]
                )
                archive.writestr(relative_path, lines)
            archive.writestr(
                "manifest.json",
                json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
            )
    except (OSError, RuntimeError, TypeError, ValueError, zipfile.BadZipFile):
        raise DropboxSyncError("snapshot_build_failed") from None

    payload = buffer.getvalue()
    if len(payload) > MAX_SNAPSHOT_BYTES:
        raise DropboxSyncError("snapshot_too_large")
    return CacheSnapshot(
        archive=payload,
        record_count=record_count,
        cache_file_count=len(grouped_rows),
    )


def _open_request(request: urllib.request.Request) -> bytes:
    opener = urllib.request.build_opener(
        _NoRedirectHandler(),
        urllib.request.HTTPSHandler(context=ssl.create_default_context()),
    )
    try:
        with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
            if response.getcode() >= 300:
                raise DropboxSyncError("redirect_rejected")
            data = response.read(MAX_RESPONSE_BYTES + 1)
            if len(data) > MAX_RESPONSE_BYTES:
                raise DropboxSyncError("response_too_large")
            return data
    except urllib.error.HTTPError as exc:
        if 300 <= exc.code < 400:
            raise DropboxSyncError("redirect_rejected") from None
        try:
            body = exc.read(MAX_RESPONSE_BYTES)
        except Exception:  # noqa: BLE001 - do not leak transport details
            body = b""
        raise _DropboxHTTPError(exc.code, body) from None
    except (urllib.error.URLError, TimeoutError, ssl.SSLError, OSError):
        raise DropboxSyncError("network_unavailable") from None


def _friendly_http_error(status: int) -> DropboxSyncError:
    if status in {400, 401, 403}:
        return DropboxSyncError("dropbox_auth_rejected")
    if status == 404:
        return DropboxSyncError("dropbox_path_unavailable")
    if status == 409:
        return DropboxSyncError("dropbox_conflict")
    if status == 429:
        return DropboxSyncError("dropbox_rate_limited")
    if status >= 500:
        return DropboxSyncError("dropbox_service_unavailable")
    return DropboxSyncError("dropbox_request_failed")


def _json_request(
    url: str,
    payload: Mapping[str, Any],
    *,
    access_token: str | None = None,
) -> dict[str, Any]:
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=True, separators=(",", ":")).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    response = _open_request(request)
    try:
        parsed = json.loads(response.decode("utf-8")) if response.strip() else {}
    except (UnicodeError, json.JSONDecodeError):
        raise DropboxSyncError("invalid_response") from None
    if not isinstance(parsed, dict):
        raise DropboxSyncError("invalid_response")
    return parsed


def _refresh_access_token(config: DropboxConfig) -> str:
    form = urllib.parse.urlencode({
        "grant_type": "refresh_token",
        "refresh_token": config.refresh_token,
        "client_id": config.app_key,
        "client_secret": config.app_secret,
    }).encode("ascii")
    request = urllib.request.Request(
        DROPBOX_TOKEN_URL,
        data=form,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        response = _open_request(request)
    except _DropboxHTTPError as exc:
        raise _friendly_http_error(exc.status) from None
    try:
        parsed = json.loads(response.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        raise DropboxSyncError("invalid_response") from None
    token = parsed.get("access_token") if isinstance(parsed, dict) else None
    if not isinstance(token, str) or not _safe_secret(token):
        raise DropboxSyncError("oauth_failed")
    return token


def _is_folder_conflict(body: bytes) -> bool:
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        return False
    if not isinstance(payload, dict):
        return False
    if str(payload.get("error_summary", "")).startswith("path/conflict/folder/"):
        return True
    error = payload.get("error")
    if not isinstance(error, dict) or error.get(".tag") != "path":
        return False
    path_error = error.get("path")
    if not isinstance(path_error, dict) or path_error.get(".tag") != "conflict":
        return False
    conflict = path_error.get("conflict")
    return isinstance(conflict, dict) and conflict.get(".tag") == "folder"


def _ensure_remote_folders(access_token: str, destination: str) -> None:
    current = ""
    for part in destination.strip("/").split("/"):
        current += "/" + part
        payload = {"path": current, "autorename": False}
        try:
            _json_request(
                f"{DROPBOX_API_BASE}/files/create_folder_v2",
                payload,
                access_token=access_token,
            )
        except _DropboxHTTPError as exc:
            if exc.status == 409 and _is_folder_conflict(exc.body):
                continue
            raise _friendly_http_error(exc.status) from None


def _upload_archive(access_token: str, remote_path: str, archive: bytes) -> None:
    dropbox_arg = json.dumps(
        {
            "path": remote_path,
            "mode": "add",
            "autorename": False,
            "mute": True,
            "strict_conflict": True,
        },
        ensure_ascii=True,
        separators=(",", ":"),
    )
    request = urllib.request.Request(
        f"{DROPBOX_CONTENT_BASE}/files/upload",
        data=archive,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/octet-stream",
            "Dropbox-API-Arg": dropbox_arg,
        },
        method="POST",
    )
    try:
        response = _open_request(request)
    except _DropboxHTTPError as exc:
        raise _friendly_http_error(exc.status) from None
    try:
        parsed = json.loads(response.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        raise DropboxSyncError("invalid_response") from None
    if not isinstance(parsed, dict) or not parsed.get("id"):
        raise DropboxSyncError("upload_failed")


def _snapshot_remote_path(config: DropboxConfig, *, now: datetime | None = None) -> str:
    timestamp = now or datetime.now(timezone.utc)
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    token = timestamp.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    unique = secrets.token_hex(4)
    return f"{config.path}/translation-cache-{token}-{unique}.zip"


def sync_cache_snapshot(
    *,
    env_path: str | os.PathLike[str] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Upload one immutable, approved-cache snapshot when Dropbox is configured.

    Missing credentials and an empty cache are normal skips. Network/API errors
    are returned as safe reason codes; the local cache is never changed.
    """
    try:
        config = _load_config(env_path)
    except DropboxSyncError as exc:
        return {"status": "failed", "reason": exc.reason}
    if not config.configured:
        return {"status": "skipped", "reason": "not_configured"}

    try:
        snapshot = build_cache_snapshot(now=now)
        if not snapshot.record_count:
            return {"status": "skipped", "reason": "no_approved_cache"}
        access_token = (
            _refresh_access_token(config)
            if config.uses_refresh_token
            else config.access_token
        )
        remote_path = _snapshot_remote_path(config, now=now)
        _ensure_remote_folders(access_token, config.path)
        _upload_archive(access_token, remote_path, snapshot.archive)
    except DropboxSyncError as exc:
        return {"status": "failed", "reason": exc.reason}
    except Exception:  # noqa: BLE001 - optional cloud backup must never break local startup
        return {"status": "failed", "reason": "sync_failed"}

    return {
        "status": "synced",
        "reason": "ok",
        "remote_path": remote_path,
        "record_count": snapshot.record_count,
        "cache_file_count": snapshot.cache_file_count,
        "archive_bytes": len(snapshot.archive),
    }


def format_sync_result(result: Mapping[str, Any]) -> str:
    """Return a short, credential-free Thai summary for startup output."""
    status = result.get("status")
    if status == "synced":
        return (
            "สำรอง translation cache ที่อนุมัติไป Dropbox แล้ว "
            f"({int(result.get('record_count', 0))} รายการ, "
            f"{int(result.get('cache_file_count', 0))} ไฟล์)"
        )
    if status == "failed":
        reason = str(result.get("reason", "sync_failed"))
        friendly = {
            "credentials_incomplete": "ตั้งค่า Dropbox OAuth ไม่ครบ",
            "invalid_credentials": "รูปแบบ Dropbox credentials ไม่ถูกต้อง",
            "invalid_destination": "Dropbox destination path ไม่ถูกต้อง",
            "network_unavailable": "ไม่มีเครือข่ายหรือ Dropbox ตอบช้า",
            "dropbox_auth_rejected": "Dropbox ปฏิเสธ OAuth credentials",
            "dropbox_path_unavailable": "โฟลเดอร์ปลายทางใช้ไม่ได้",
            "dropbox_conflict": "ชื่อไฟล์ snapshot ชนกัน",
            "dropbox_rate_limited": "Dropbox จำกัดความถี่คำขอ",
            "dropbox_service_unavailable": "Dropbox ใช้งานไม่ได้ชั่วคราว",
            "snapshot_too_large": "translation cache ใหญ่เกินขนาดสำรองที่กำหนด",
            "local_cache_unavailable": "อ่าน local translation cache ไม่สำเร็จ",
        }.get(reason, "เกิดข้อผิดพลาดระหว่างสำรอง")
        return f"สำรอง translation cache ไป Dropbox ไม่สำเร็จ ({friendly}); ข้อมูลในเครื่องยังอยู่ครบ"
    return ""
