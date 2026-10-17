"""UTC time helpers.

Everything is stored in UTC. SQLite gives datetimes back without tzinfo, so
values read from the database go through `as_utc` before any arithmetic.
"""

from __future__ import annotations

from datetime import UTC, datetime


def utcnow() -> datetime:
    return datetime.now(UTC)


def as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
