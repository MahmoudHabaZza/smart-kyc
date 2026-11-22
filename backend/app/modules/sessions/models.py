"""Short-lived, single-use verification sessions initiated by a bank."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, String, UniqueConstraint
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column

from app.core.enums import enum_db_values
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.tenancy import TenantScoped


class SessionStatus(StrEnum):
    """Bank session lifecycle (distinct from ``CaseStatus``)."""

    INITIATED = "initiated"
    CONSUMED = "consumed"
    CONSENT_PENDING = "consent_pending"
    CONSENTED = "consented"
    PERSONAL_INFO_SUBMITTED = "personal_info_submitted"
    LINKED_TO_CASE = "linked_to_case"
    COMPLETED = "completed"
    CANCELLED_CONSENT_DECLINED = "cancelled_consent_declined"
    REJECTED = "rejected"
    EXPIRED = "expired"


class VerificationSession(Base, UUIDPrimaryKeyMixin, TimestampMixin, TenantScoped):
    """A session token is never stored in plaintext — only its SHA-256 hash."""

    __tablename__ = "verification_sessions"
    __table_args__ = (
        UniqueConstraint("bank_id", "client_reference", name="uq_session_bank_client_reference"),
    )

    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    status: Mapped[SessionStatus] = mapped_column(
        SAEnum(SessionStatus, values_callable=enum_db_values, name="session_status"),
        default=SessionStatus.INITIATED,
        nullable=False,
        index=True,
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    return_url: Mapped[str | None] = mapped_column(String(2048))
    client_reference: Mapped[str | None] = mapped_column(String(255), index=True)
    language: Mapped[str] = mapped_column(String(8), nullable=False, default="ar")
