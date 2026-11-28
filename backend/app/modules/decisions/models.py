"""Final, signed decisions and their complete audit breakdown."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column

from app.core.enums import DecisionOutcome, DecisionSource, enum_db_values
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.tenancy import TenantScoped


class Decision(Base, UUIDPrimaryKeyMixin, TimestampMixin, TenantScoped):
    """One final decision per case, whether automated or reviewer-produced."""

    __tablename__ = "decisions"
    __table_args__ = (
        # A pre-case rejection (e.g. national-ID attempt limit) has a session
        # but no case; normal decisions have a case and no session.
        CheckConstraint("case_id IS NOT NULL OR session_id IS NOT NULL", name="ck_decision_target"),
        UniqueConstraint("case_id", name="uq_decisions_case_id"),
        UniqueConstraint("session_id", name="uq_decisions_session_id"),
    )

    # A pre-case rejection or cancellation has case_id = NULL; signing resolves
    # the client reference and bank through the session_id instead.
    case_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("verification_cases.id", ondelete="CASCADE"), nullable=True
    )
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("verification_sessions.id", ondelete="SET NULL"), nullable=True
    )
    decision: Mapped[DecisionOutcome] = mapped_column(
        SAEnum(DecisionOutcome, values_callable=enum_db_values, name="decision_outcome"),
        nullable=False,
        index=True,
    )
    reason_codes: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    # Full breakdown: stage scores, weights, thresholds, triggered hard rules.
    breakdown: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    # Step 11A: the canonical bytes and nonce are persisted with the signature
    # so a bank can verify the exact payload it received, even after rotation.
    payload: Mapped[str | None] = mapped_column(Text)
    nonce: Mapped[str | None] = mapped_column(String(64))
    signature: Mapped[bytes | None] = mapped_column(LargeBinary)
    signature_algorithm: Mapped[str | None] = mapped_column(String(32))
    signing_kid: Mapped[str | None] = mapped_column(String(64), index=True)
    signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    signature_attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    signature_next_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), index=True
    )
    signature_error_code: Mapped[str | None] = mapped_column(String(64))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source: Mapped[DecisionSource] = mapped_column(
        SAEnum(DecisionSource, values_callable=enum_db_values, name="decision_source"),
        nullable=False,
    )
    reviewer_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
