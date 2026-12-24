# -*- coding: utf-8 -*-
"""Private, bounded local history for the Gemini → AI Horde T2T loop.

The history is a prompt-review ledger, not a knowledge source. It is stored
under the active memory directory's ignored t2t/ subdirectory with owner-only
permissions and is never auto-learned into RCMB's general knowledge or chat memory.
"""

from __future__ import annotations

import json
import os
import secrets
import tempfile
import unicodedata
from typing import Any

import config as C

MAX_HISTORY_RECORDS = 100
MAX_FILE_BYTES = 4 * 1024 * 1024
MAX_RECORD_BYTES = 48 * 1024
MAX_REQUEST_CHARS = 1_100
MAX_PROMPT_CHARS = 6_000
MAX_ANSWER_CHARS = 1_100
MAX_FEEDBACK_CHARS = 1_100
MAX_REVIEW_CHARS = 1_000


class T2TStoreError(RuntimeError):
    """Safe local T2T history store error; no record content is exposed."""


def _clean_text(value: object, limit: int) -> str:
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
    return "".join(visible).strip()[:limit]


def _path(path: str | os.PathLike[str] | None = None) -> str:
    # Resolve dynamically because main.py may switch C.MEMORY_DIR after imports
    # when the user passes --memory to the Python or npm CLI.
    target = path if path is not None else os.path.join(C.MEMORY_DIR, "t2t", "history.jsonl")
    return os.path.abspath(os.path.expanduser(os.fspath(target)))


def _safe_context(value: object) -> object:
    try:
        encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError, RecursionError):
        raise T2TStoreError("invalid_record") from None
    if len(encoded) > 8_000:
        raise T2TStoreError("record_too_large")
    try:
        return json.loads(encoded)
    except ValueError:
        raise T2TStoreError("invalid_record") from None


def _normalize_record(value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise T2TStoreError("invalid_record")
    request = _clean_text(value.get("user_request"), MAX_REQUEST_CHARS)
    prompt = _clean_text(value.get("horde_prompt"), MAX_PROMPT_CHARS)
    answer = _clean_text(value.get("horde_answer"), MAX_ANSWER_CHARS)
    if not request or not prompt or not answer:
        raise T2TStoreError("invalid_record")
    try:
        prompt_version = int(value.get("prompt_version", 1))
    except (TypeError, ValueError):
        prompt_version = 1
    if prompt_version < 1:
        prompt_version = 1
    normalized = {
        "id": _clean_text(value.get("id"), 40) or secrets.token_hex(8),
        "created_at": _clean_text(value.get("created_at"), 48) or C.stamp(),
        "prompt_version": prompt_version,
        "user_request": request,
        "shared_context": _safe_context(value.get("shared_context", {})),
        "horde_prompt": prompt,
        "gemini_review": _clean_text(value.get("gemini_review", ""), MAX_REVIEW_CHARS),
        "gemini_model": _clean_text(value.get("gemini_model", ""), 160),
        "gemini_usage": _safe_context(value.get("gemini_usage", {})),
        "horde_answer": answer,
        "horde_model": _clean_text(value.get("horde_model", ""), 160),
        "outcome_feedback": _clean_text(value.get("outcome_feedback", ""), MAX_FEEDBACK_CHARS),
        "feedback_at": _clean_text(value.get("feedback_at", ""), 48),
        # Candidates are never treated as approved knowledge automatically.
        "review_state": "pending",
    }
    encoded = json.dumps(normalized, ensure_ascii=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > MAX_RECORD_BYTES:
        raise T2TStoreError("record_too_large")
    return normalized


def _read_records(path: str) -> list[dict[str, Any]]:
    try:
        size = os.path.getsize(path)
    except FileNotFoundError:
        return []
    except OSError:
        raise T2TStoreError("read_failed") from None
    if size > MAX_FILE_BYTES:
        raise T2TStoreError("history_too_large")
    rows: list[dict[str, Any]] = []
    try:
        with open(path, "r", encoding="utf-8") as handle:
            for line in handle:
                if len(line.encode("utf-8")) > MAX_RECORD_BYTES:
                    continue
                try:
                    rows.append(_normalize_record(json.loads(line)))
                except (json.JSONDecodeError, T2TStoreError):
                    continue
    except (OSError, UnicodeDecodeError):
        raise T2TStoreError("read_failed") from None
    return rows[-MAX_HISTORY_RECORDS:]


def _write_records(path: str, rows: list[dict[str, Any]]) -> None:
    directory = os.path.dirname(path)
    try:
        os.makedirs(directory, mode=0o700, exist_ok=True)
        try:
            os.chmod(directory, 0o700)
        except OSError:
            pass
        fd, temporary = tempfile.mkstemp(prefix=".t2t-", suffix=".tmp", dir=directory)
        try:
            try:
                os.fchmod(fd, 0o600)
            except (AttributeError, OSError):
                pass
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                for row in rows[-MAX_HISTORY_RECORDS:]:
                    handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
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
        raise T2TStoreError("write_failed") from None


def latest(path: str | os.PathLike[str] | None = None) -> dict[str, Any] | None:
    """Return a copy of the latest T2T turn, or None when the ledger is empty."""
    rows = _read_records(_path(path))
    return dict(rows[-1]) if rows else None


def next_prompt_version(path: str | os.PathLike[str] | None = None) -> int:
    """Monotonic session-local prompt version for auditability."""
    previous = latest(path)
    return int(previous.get("prompt_version", 0)) + 1 if previous else 1


def append_turn(record: object, path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """Append a bounded local record and retain only the newest 100 turns."""
    target = _path(path)
    normalized = _normalize_record(record)
    rows = _read_records(target)
    rows.append(normalized)
    _write_records(target, rows)
    return dict(normalized)


def add_outcome_feedback(
    feedback: object,
    path: str | os.PathLike[str] | None = None,
) -> dict[str, Any] | None:
    """Attach user-reported outcome to the last turn for Gemini's next review."""
    text = _clean_text(feedback, MAX_FEEDBACK_CHARS)
    if not text:
        raise T2TStoreError("invalid_feedback")
    target = _path(path)
    rows = _read_records(target)
    if not rows:
        return None
    rows[-1]["outcome_feedback"] = text
    rows[-1]["feedback_at"] = C.stamp()
    _write_records(target, rows)
    return dict(rows[-1])
