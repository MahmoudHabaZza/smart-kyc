"""Final, signed decisions and their complete audit breakdown."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, LargeBinary, String
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column

from app.core.enums import DecisionOutcome, DecisionSource, enum_db_values
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.tenancy import TenantScoped


class Decision(Base, UUIDPrimaryKeyMixin, TimestampMixin, TenantScoped):
    """One final decision per case, whether automated or reviewer-produced."""

    __tablename__ = "decisions"

    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("verification_cases.id", ondelete="CASCADE"), nullable=False, unique=True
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
