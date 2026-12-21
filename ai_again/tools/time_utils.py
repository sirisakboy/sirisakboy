# -*- coding: utf-8 -*-
"""Central time helpers for translation logs and user-facing display.

Log-day boundaries are fixed to UTC and must not depend on the host's local
clock. Display helpers are intentionally separate: ``get_display_now`` keeps
the machine's normal local time, while ``get_display_now_bangkok`` is only for
showing a Bangkok clock to the user.
"""

from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    _BANGKOK_TIMEZONE = ZoneInfo("Asia/Bangkok")
except ZoneInfoNotFoundError:  # pragma: no cover - fallback for minimal Python images
    from datetime import timedelta

    _BANGKOK_TIMEZONE = timezone(timedelta(hours=7), name="Asia/Bangkok")


def get_log_date() -> str:
    """Return the translation-log day in UTC as ``YYYY-MM-DD``."""
    return datetime.now(timezone.utc).date().isoformat()


def get_log_filename(log_date: str | None = None) -> str:
    """Return a daily log filename, using the current UTC day by default.

    Storage callers may pass a previously resolved UTC date token so filename
    creation remains stable if the write itself crosses UTC midnight.
    """
    date_token = get_log_date() if log_date is None else log_date
    return f"logs_{date_token}.jsonl"


def get_display_now() -> datetime:
    """Return the current machine-local time as a naive datetime for display."""
    return datetime.now()


def get_display_now_bangkok() -> datetime:
    """Return the current instant converted to Asia/Bangkok for display only."""
    return datetime.now(timezone.utc).astimezone(_BANGKOK_TIMEZONE)
