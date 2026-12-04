"""Tenant scoped manual review tasks, notifications and reviewer history."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column

from app.core.enums import enum_db_values
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.tenancy import TenantScoped
from app.db.types import EncryptedString


class ReviewOrigin(StrEnum):
    """Pipeline area whose outcome routed the case to manual review."""

    ID = "id"
    BIOMETRIC = "biometric"
    AUTOMATED = "automated"
    DECISION = "decision"
    SIGNING = "signing"


class ReviewTaskStatus(StrEnum):
    OPEN = "OPEN"
    RESOLVED = "RESOLVED"


class ReviewResolution(StrEnum):
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    RESUBMISSION_REQUESTED = "RESUBMISSION_REQUESTED"


class ReviewTask(Base, UUIDPrimaryKeyMixin, TimestampMixin, TenantScoped):
    """One active work item per case; repeated routing is idempotent."""

    __tablename__ = "review_tasks"
    __table_args__ = (
        Index(
            "uq_review_tasks_open_case",
            "case_id",
            unique=True,
            sqlite_where=text("status = 'OPEN'"),
            postgresql_where=text("status = 'OPEN'"),
        ),
    )

    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("verification_cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[ReviewTaskStatus] = mapped_column(
        SAEnum(ReviewTaskStatus, values_callable=enum_db_values, name="review_task_status"),
        nullable=False,
        default=ReviewTaskStatus.OPEN,
        server_default=ReviewTaskStatus.OPEN.value,
    )
    origin: Mapped[ReviewOrigin] = mapped_column(
        SAEnum(ReviewOrigin, values_callable=enum_db_values, name="review_origin"), nullable=False
    )
    reason_codes: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    resolution: Mapped[ReviewResolution | None] = mapped_column(
        SAEnum(ReviewResolution, values_callable=enum_db_values, name="review_resolution")
    )


class ReviewNotification(Base, UUIDPrimaryKeyMixin, TimestampMixin, TenantScoped):
    """PII free notification; each reviewer has an independent read receipt."""

    __tablename__ = "review_notifications"

    type: Mapped[str] = mapped_column(String(64), nullable=False)
    task_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("review_tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("verification_cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    origin: Mapped[ReviewOrigin] = mapped_column(
        SAEnum(ReviewOrigin, values_callable=enum_db_values, name="review_origin"), nullable=False
    )
    reason_codes: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)


class ReviewNotificationReceipt(Base, UUIDPrimaryKeyMixin, TimestampMixin, TenantScoped):
    """Per reviewer read marker for a bank scoped notification."""

    __tablename__ = "review_notification_receipts"
    __table_args__ = (
        UniqueConstraint("notification_id", "user_id", name="uq_review_receipt_user"),
    )

    notification_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("review_notifications.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ReviewAction(Base, UUIDPrimaryKeyMixin, TimestampMixin, TenantScoped):
    """Reviewer decision record; free text is encrypted at rest."""

    __tablename__ = "review_actions"

    task_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("review_tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("verification_cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    reviewer_user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    reason_code: Mapped[str] = mapped_column(String(64), nullable=False)
    justification: Mapped[str] = mapped_column(EncryptedString, nullable=False)
