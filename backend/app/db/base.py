"""Declarative base and shared columns/mixins for all SQLAlchemy models."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import Uuid


class Base(DeclarativeBase):
    """Metadata root used by Alembic autogeneration."""

    # Generic Uuid uses native PostgreSQL UUID and CHAR(32) elsewhere (tests).
    type_annotation_map = {uuid.UUID: Uuid(as_uuid=True)}


class UUIDPrimaryKeyMixin:
    """Every table uses a client-generated UUIDv4 primary key."""

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)


class TimestampMixin:
    """UTC creation/update timestamps present on every table."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class PlatformManaged:
    """Explicit marker: a platform-level table that is NOT tenant-scoped.

    Banks, bank API keys and users carry this marker. They may reference a
    bank, but they are administered by the platform and are therefore exempt
    from the automatic ``bank_id`` query filter (see ``app.db.tenancy``).
    """
