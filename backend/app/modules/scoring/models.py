"""Per-bank scoring weights, thresholds and hard-rule toggles (Decision 12)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import JSON, Float, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.tenancy import TenantScoped


class ScoringConfig(Base, UUIDPrimaryKeyMixin, TimestampMixin, TenantScoped):
    """Editable scoring configuration owned by one bank."""

    __tablename__ = "scoring_configs"

    # Redeclared to enforce one configuration row per bank.
    bank_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("banks.id", ondelete="CASCADE"), nullable=False, unique=True, index=True
    )
    weights: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    approval_threshold: Mapped[float] = mapped_column(Float, nullable=False)
    hard_rules: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
