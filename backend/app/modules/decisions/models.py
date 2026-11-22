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
    LargeBinary,
    String,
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

    # TODO(later step): pre-case rejections have case_id = NULL and only a
    # session_id; signing and bank callback delivery must resolve the bank and
    # return target through that session instead of assuming a case exists.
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
    signature: Mapped[bytes | None] = mapped_column(LargeBinary)
    signature_algorithm: Mapped[str | None] = mapped_column(String(32))
    signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source: Mapped[DecisionSource] = mapped_column(
        SAEnum(DecisionSource, values_callable=enum_db_values, name="decision_source"),
        nullable=False,
    )
    reviewer_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
