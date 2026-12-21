# -*- coding: utf-8 -*-
"""Local, approved Thai/English translation cache and AWS audit log.

The SQLite file is stored in the configured RCMB memory directory and is never
seeded with guessed translations. Automatic entries are re-checked by the
translation filter at the storage boundary; explicit manual corrections are
stored as score 100 and approved immediately.
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Any

import config as C
from tools.translation_filter import PASS_SCORE, filter_translation

DB_FILENAME = "translation_cache.db"
MAX_TEXT_CHARS = 20_000
MAX_SOURCE_CHARS = 40


class TranslationDBError(RuntimeError):
    """Safe database error; never includes the stored text or SQL parameters."""


class TranslationRejected(TranslationDBError):
    """An automatic translation failed the approval filter and was not stored."""

    def __init__(self, reason: str):
        self.reason = reason[:80]
        super().__init__("translation_not_approved")


def default_db_path() -> str:
    """Return the local database path, respecting ``AI_AGAIN_MEMORY``/``--memory``."""
    return os.path.join(C.MEMORY_DIR, DB_FILENAME)


def _resolve_path(db_path: str | os.PathLike[str] | None = None) -> Path:
    path = Path(db_path) if db_path is not None else Path(default_db_path())
    try:
        if path.is_symlink():
            raise TranslationDBError("database_path_rejected")
        path.parent.mkdir(parents=True, exist_ok=True)
    except TranslationDBError:
        raise
    except OSError:
        raise TranslationDBError("database_unavailable") from None
    return path


def _open(db_path: str | os.PathLike[str] | None = None) -> sqlite3.Connection:
    path = _resolve_path(db_path)
    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(str(path), timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 5000")
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS translations (
                th_text TEXT PRIMARY KEY NOT NULL,
                en_text TEXT NOT NULL,
                source TEXT NOT NULL,
                score INTEGER NOT NULL CHECK (score BETWEEN 0 AND 100),
                use_count INTEGER NOT NULL DEFAULT 0 CHECK (use_count >= 0),
                created_at TEXT NOT NULL,
                approved INTEGER NOT NULL DEFAULT 0 CHECK (approved IN (0, 1))
            );
            CREATE INDEX IF NOT EXISTS idx_translations_approved
                ON translations (approved, th_text);

            CREATE TABLE IF NOT EXISTS translation_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                th_text TEXT NOT NULL,
                en_text_raw_from_aws TEXT NOT NULL,
                en_text_final TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_translation_logs_created
                ON translation_logs (id DESC);
            """
        )
        if os.name != "nt":
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        return connection
    except sqlite3.Error:
        if connection is not None:
            connection.close()
        raise TranslationDBError("database_unavailable") from None
    except OSError:
        if connection is not None:
            connection.close()
        raise TranslationDBError("database_unavailable") from None


def _text(value: str, *, required: bool = True) -> str:
    if not isinstance(value, str):
        raise TranslationDBError("invalid_text")
    result = value.strip()
    if required and not result:
        raise TranslationDBError("invalid_text")
    if len(result) > MAX_TEXT_CHARS:
        raise TranslationDBError("text_too_large")
    return result


def get_from_db(
    text: str,
    *,
    source_language: str = "th",
    db_path: str | os.PathLike[str] | None = None,
) -> dict[str, Any] | None:
    """Return an approved offline translation and increment its use counter.

    Thai source text is matched against ``th_text`` by default. For reverse
    lookups, pass ``source_language='en'`` and the English side is matched
    case-insensitively. The returned row includes ``translation`` for the
    requested direction while retaining the canonical DB columns.
    """
    key = _text(text)
    source = str(source_language or "").strip().casefold()
    if source not in {"th", "en"}:
        raise TranslationDBError("invalid_language")
    connection = _open(db_path)
    try:
        with connection:
            if source == "th":
                row = connection.execute(
                    "SELECT th_text, en_text, source, score, use_count, created_at, approved "
                    "FROM translations WHERE th_text = ? AND approved = 1",
                    (key,),
                ).fetchone()
            else:
                row = connection.execute(
                    "SELECT th_text, en_text, source, score, use_count, created_at, approved "
                    "FROM translations WHERE en_text = ? COLLATE NOCASE AND approved = 1 "
                    "ORDER BY (source = 'manual') DESC, score DESC, created_at DESC LIMIT 1",
                    (key,),
                ).fetchone()
            if row is None:
                return None
            if source == "th":
                connection.execute(
                    "UPDATE translations SET use_count = use_count + 1 "
                    "WHERE th_text = ? AND approved = 1",
                    (row["th_text"],),
                )
                lookup_key = row["th_text"]
            else:
                lookup_key = row["th_text"]
                connection.execute(
                    "UPDATE translations SET use_count = use_count + 1 "
                    "WHERE th_text = ? AND approved = 1",
                    (lookup_key,),
                )
            updated = connection.execute(
                "SELECT th_text, en_text, source, score, use_count, created_at, approved "
                "FROM translations WHERE th_text = ? AND approved = 1",
                (lookup_key,),
            ).fetchone()
        if updated is None:
            return None
        result = dict(updated)
        result["translation"] = result["en_text"] if source == "th" else result["th_text"]
        result["source_language"] = source
        return result
    except sqlite3.Error:
        raise TranslationDBError("database_unavailable") from None
    finally:
        connection.close()


def save_to_db(
    th_text: str,
    en_text: str,
    *,
    source: str = "aws",
    db_path: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Save a manual correction or a filter-approved AWS translation.

    Non-manual rows cannot bypass the filter by supplying a score or approval
    flag. Manual entries always receive score 100 and are approved immediately.
    A manual row also takes precedence over a concurrent automatic AWS result.
    """
    thai = _text(th_text)
    english = _text(en_text)
    source_key = str(source or "").strip().casefold()
    if len(source_key) > MAX_SOURCE_CHARS or source_key not in {"manual", "aws"}:
        raise TranslationDBError("invalid_source")

    if source_key == "manual":
        score = 100
        approved = 1
    else:
        passed, reason, fixed = filter_translation(thai, english)
        if not passed:
            raise TranslationRejected(reason)
        english = _text(fixed)
        score = PASS_SCORE
        approved = 1

    connection = _open(db_path)
    try:
        with connection:
            existing = connection.execute(
                "SELECT th_text, en_text, source, score, use_count, created_at, approved "
                "FROM translations WHERE th_text = ?",
                (thai,),
            ).fetchone()
            if existing is not None and existing["source"] == "manual" and source_key != "manual":
                return dict(existing)

            connection.execute(
                """
                INSERT INTO translations
                    (th_text, en_text, source, score, use_count, created_at, approved)
                VALUES (?, ?, ?, ?, 0, ?, ?)
                ON CONFLICT(th_text) DO UPDATE SET
                    en_text = excluded.en_text,
                    source = excluded.source,
                    score = excluded.score,
                    created_at = excluded.created_at,
                    approved = excluded.approved
                """,
                (thai, english, source_key, score, C.stamp(), approved),
            )
            row = connection.execute(
                "SELECT th_text, en_text, source, score, use_count, created_at, approved "
                "FROM translations WHERE th_text = ?",
                (thai,),
            ).fetchone()
        if row is None:
            raise TranslationDBError("database_unavailable")
        return dict(row)
    except sqlite3.Error:
        raise TranslationDBError("database_unavailable") from None
    finally:
        connection.close()


def log_translation(
    th_text: str,
    en_text_raw_from_aws: str,
    en_text_final: str,
    status: str,
    *,
    db_path: str | os.PathLike[str] | None = None,
) -> int:
    """Append one actual online AWS/filter result and return its log ID."""
    thai = _text(th_text)
    raw = _text(en_text_raw_from_aws, required=False)
    final = _text(en_text_final, required=False)
    state = str(status or "").strip()[:120]
    if not state:
        raise TranslationDBError("invalid_status")

    connection = _open(db_path)
    try:
        with connection:
            cursor = connection.execute(
                "INSERT INTO translation_logs "
                "(th_text, en_text_raw_from_aws, en_text_final, status, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (thai, raw, final, state, C.stamp()),
            )
            return int(cursor.lastrowid)
    except sqlite3.Error:
        raise TranslationDBError("database_unavailable") from None
    finally:
        connection.close()


def get_recent_logs(
    limit: int = 20,
    *,
    db_path: str | os.PathLike[str] | None = None,
) -> list[dict[str, Any]]:
    """Return the newest bounded set of online-translation logs."""
    try:
        bounded_limit = min(100, max(1, int(limit)))
    except (TypeError, ValueError):
        bounded_limit = 20
    connection = _open(db_path)
    try:
        rows = connection.execute(
            "SELECT th_text, en_text_raw_from_aws, en_text_final, status, created_at "
            "FROM translation_logs ORDER BY id DESC LIMIT ?",
            (bounded_limit,),
        ).fetchall()
        return [dict(row) for row in rows]
    except sqlite3.Error:
        raise TranslationDBError("database_unavailable") from None
    finally:
        connection.close()


def get_stats(*, db_path: str | os.PathLike[str] | None = None) -> dict[str, int]:
    """Return cache size, cache-use count, and AWS calls avoided by cache hits."""
    connection = _open(db_path)
    try:
        row = connection.execute(
            "SELECT COUNT(*) AS translation_count, "
            "COALESCE(SUM(use_count), 0) AS db_use_count "
            "FROM translations WHERE approved = 1"
        ).fetchone()
        count = int(row["translation_count"]) if row else 0
        uses = int(row["db_use_count"]) if row else 0
        return {
            "translation_count": count,
            "db_use_count": uses,
            "aws_saved_count": uses,
        }
    except sqlite3.Error:
        raise TranslationDBError("database_unavailable") from None
    finally:
        connection.close()
