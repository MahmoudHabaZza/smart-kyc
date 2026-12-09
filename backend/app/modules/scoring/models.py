"""Per-bank scoring weights, thresholds and hard-rule toggles (Decision 12)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import JSON, CheckConstraint, Float, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column

from app.core.enums import DecisionOutcome, enum_db_values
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
    # Step 10 unattended-decision floors (validated by the pure scoring engine).
    decision_thresholds: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")

    __mapper_args__ = {"version_id_col": version}


class ScoreEvaluation(Base, UUIDPrimaryKeyMixin, TimestampMixin, TenantScoped):
    """One immutable, PII-free breakdown produced by the Step 10 engine."""

    __tablename__ = "score_evaluations"
    __table_args__ = (
        UniqueConstraint("case_id", name="uq_score_evaluations_case_id"),
        CheckConstraint(
            "overall_score >= 0 AND overall_score <= 1", name="ck_score_evaluation_range"
        ),
    )

    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("verification_cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    outcome: Mapped[DecisionOutcome] = mapped_column(
        SAEnum(DecisionOutcome, values_callable=enum_db_values, name="decision_outcome"),
        nullable=False,
    )
    overall_score: Mapped[float] = mapped_column(Float, nullable=False)
    component_scores: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    normalized_weights: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    thresholds: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    reason_codes: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    risk_indicators: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    engine_version: Mapped[str] = mapped_column(String(32), nullable=False, default="1.0")


class BiometricThreshold(Base, UUIDPrimaryKeyMixin, TimestampMixin, TenantScoped):
    """Editable biometric gates owned by one bank (Step 8)."""

    __tablename__ = "biometric_thresholds"

    # One validated threshold map per bank; pipelines never write this row.
    bank_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("banks.id", ondelete="CASCADE"), nullable=False, unique=True, index=True
    )
    thresholds: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
