"""UTC time helpers."""

from __future__ import annotations

from datetime import UTC, datetime


def utc_now() -> datetime:
    """Return the current UTC time as a timezone-aware datetime.

    Returns:
        A timezone-aware datetime with tzinfo set to UTC.
    """
    return datetime.now(UTC)
