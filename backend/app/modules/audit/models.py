"""Append-only, hash-chained audit log (platform-managed, never tenant-filtered)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, DateTime, ForeignKey, String, func
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column

from app.core.enums import AuditActorType, enum_db_values
from app.db.base import Base, PlatformManaged, TimestampMixin, UUIDPrimaryKeyMixin

# Fixed UUID for the singleton chain-head row (keeps the "UUID PK everywhere" rule).
CHAIN_HEAD_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")
GENESIS_HASH = "0" * 64


class AuditLog(Base, UUIDPrimaryKeyMixin, TimestampMixin, PlatformManaged):
    """One immutable audit event. Mutating rows is blocked by a DB trigger."""

    __tablename__ = "audit_logs"

    sequence_number: Mapped[int] = mapped_column(
        BigInteger, unique=True, index=True, nullable=False
    )
    actor_type: Mapped[AuditActorType] = mapped_column(
        SAEnum(AuditActorType, values_callable=enum_db_values, name="audit_actor_type"),
        nullable=False,
    )
    actor_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    # Nullable attribute for bank-originated events; NOT a tenant filter.
    bank_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("banks.id", ondelete="SET NULL"), nullable=True, index=True
    )
    action: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    target_type: Mapped[str] = mapped_column(String(64), nullable=False)
    target_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    # Only IDs and codes may appear here; see audit.sanitizer.sanitize_metadata.
    event_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSON, nullable=False, default=dict
    )
    ip: Mapped[str | None] = mapped_column(String(45))
    user_agent: Mapped[str | None] = mapped_column(String(512))
    prev_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)


class AuditChainHead(Base, UUIDPrimaryKeyMixin, TimestampMixin, PlatformManaged):
    """Locked singleton holding the last sequence number and hash."""

    __tablename__ = "audit_chain_head"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=lambda: CHAIN_HEAD_ID)
    sequence_number: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    last_hash: Mapped[str] = mapped_column(String(64), nullable=False, default=GENESIS_HASH)


class AuditOutbox(Base, TimestampMixin):
    __tablename__ = "audit_outbox"

    outbox_seq: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id: Mapped[uuid.UUID] = mapped_column(unique=True, nullable=False, default=uuid.uuid4)
    enqueued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )
    actor_type: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_id: Mapped[uuid.UUID | None] = mapped_column()
    bank_id: Mapped[uuid.UUID | None] = mapped_column()
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    target_type: Mapped[str] = mapped_column(String(64), nullable=False)
    target_id: Mapped[str | None] = mapped_column(String(64))
    event_metadata: Mapped[dict[str, Any]] = mapped_column("metadata", JSON, nullable=False)
    ip: Mapped[str | None] = mapped_column(String(45))
    user_agent: Mapped[str | None] = mapped_column(String(512))
    event_created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
