"""Tenant-scoped outbox rows for signed decision callbacks."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, ForeignKey, Integer, String
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column

from app.core.enums import enum_db_values
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.tenancy import TenantScoped


class DeliveryStatus(StrEnum):
    """Lifecycle of one callback delivery attempt sequence."""

    PENDING = "pending"
    PROCESSING = "processing"
    SENT = "sent"
    FAILED = "failed"
    PERMANENT_FAILURE = "permanent_failure"
    EXPIRED = "expired"


class DecisionDelivery(Base, UUIDPrimaryKeyMixin, TimestampMixin, TenantScoped):
    """One durable delivery per signed decision.

    The row is created in the same transaction as the signature. Only status,
    attempt counters and timestamps change afterwards; the target URL and the
    decision reference never do.
    """

    __tablename__ = "decision_deliveries"

    decision_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False, unique=True, index=True
    )
    target_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    status: Mapped[DeliveryStatus] = mapped_column(
        SAEnum(DeliveryStatus, values_callable=enum_db_values, name="delivery_status"),
        default=DeliveryStatus.PENDING,
        nullable=False,
        index=True,
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    last_status_code: Mapped[int | None] = mapped_column(Integer)
    error_code: Mapped[str | None] = mapped_column(String(64))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


def stable_delivery_id(decision_id: uuid.UUID) -> uuid.UUID:
    """Derive a stable outbox id so retries and logs use the same identity."""
    return uuid.uuid5(uuid.NAMESPACE_URL, f"ekyc-decision-delivery:{decision_id}")
