"""Timezone helpers for values read back from the database.

PostgreSQL returns timezone-aware datetimes for ``DateTime(timezone=True)``,
while SQLite (used by the test suite) returns naive ones. Normalising at the
comparison boundary keeps expiry checks correct in both environments.
"""

from __future__ import annotations

from datetime import UTC, datetime


def as_utc(value: datetime) -> datetime:
    """Return ``value`` as an aware UTC datetime."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
