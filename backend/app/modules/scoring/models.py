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
    # Step 7 ID-stage gates. Only a platform admin API (later step) may edit
    # these; per-request pipelines read them but never write them.
    id_thresholds: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    # Step 9 external verification gates (validated on every pipeline load).
    external_thresholds: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class BiometricThreshold(Base, UUIDPrimaryKeyMixin, TimestampMixin, TenantScoped):
    """Editable biometric gates owned by one bank (Step 8)."""

    __tablename__ = "biometric_thresholds"

    # One validated threshold map per bank; pipelines never write this row.
    bank_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("banks.id", ondelete="CASCADE"), nullable=False, unique=True, index=True
    )
    thresholds: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
