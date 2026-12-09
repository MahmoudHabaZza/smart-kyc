"""Verification cases, retry counters, stage-result history and document metadata."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy import (
    Enum as SAEnum,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.enums import (
    AIStatus,
    DocumentKind,
    DocumentStatus,
    Gender,
    RetryStage,
    StageType,
    enum_db_values,
)
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.tenancy import TenantScoped
from app.db.types import EncryptedJSON, EncryptedString


class CaseStatus(StrEnum):
    """Explicit case lifecycle; see ``docs/status-mapping.md``."""

    CREATED = "created"
    READY_FOR_ID_VERIFICATION = "ready_for_id_verification"
    ID_VERIFICATION_IN_PROGRESS = "id_verification_in_progress"
    RESUBMISSION_REQUIRED = "resubmission_required"
    ID_VERIFICATION_PASSED = "id_verification_passed"
    BIOMETRIC_AWAITING_SELFIE = "biometric_awaiting_selfie"
    BIOMETRIC_VERIFICATION_IN_PROGRESS = "biometric_verification_in_progress"
    BIOMETRIC_VERIFICATION_PASSED = "biometric_verification_passed"
    AUTOMATED_VERIFICATION_IN_PROGRESS = "automated_verification_in_progress"
    AUTOMATED_CHECKS_PASSED = "automated_checks_passed"
    DECISION_IN_PROGRESS = "decision_in_progress"
    PENDING_MANUAL_REVIEW = "pending_manual_review"
    VERIFIED = "verified"
    REJECTED = "rejected"


class BlacklistStatus(StrEnum):
    """Small persisted screening outcome; never sent to the client."""

    NOT_RUN = "not_run"
    CLEAR = "clear"
    MATCH = "match"
    UNAVAILABLE = "unavailable"


class GovernmentStatus(StrEnum):
    """Small persisted registry outcome; never sent to the client."""

    NOT_RUN = "not_run"
    MATCH = "match"
    MISMATCH = "mismatch"
    NOT_FOUND = "not_found"
    UNAVAILABLE = "unavailable"
    FAILED = "failed"


class ResubmissionGroup(StrEnum):
    """Which part of the flow a ``RESUBMISSION_REQUIRED`` case must repeat."""

    ID = "id"
    BIOMETRIC = "biometric"


class VerificationCase(Base, UUIDPrimaryKeyMixin, TimestampMixin, TenantScoped):
    """One client verification attempt with encrypted PII."""

    __tablename__ = "verification_cases"

    # Optimistic concurrency control: a competing writer with a stale version
    # fails with StaleDataError instead of silently overwriting a transition.
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    __mapper_args__ = {"version_id_col": version}

    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("verification_sessions.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    status: Mapped[CaseStatus] = mapped_column(
        SAEnum(CaseStatus, values_callable=enum_db_values, name="case_status"),
        default=CaseStatus.CREATED,
        nullable=False,
        index=True,
    )
    review_origin: Mapped[str | None] = mapped_column(String(16))
    review_reason_codes: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)

    # Encrypted PII at rest (Decision 15).
    full_name: Mapped[str] = mapped_column(EncryptedString, nullable=False)
    date_of_birth: Mapped[str] = mapped_column(EncryptedString, nullable=False)  # ISO date
    address: Mapped[str] = mapped_column(EncryptedString, nullable=False)
    national_id: Mapped[str] = mapped_column(EncryptedString, nullable=False)
    national_id_blind_index: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    pii_erased: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    gender: Mapped[Gender] = mapped_column(
        SAEnum(Gender, values_callable=enum_db_values, name="gender"), nullable=False
    )
    ocr_data: Mapped[dict[str, Any] | None] = mapped_column(EncryptedJSON)

    # Step 7 ID progress. Only stage names, stable codes and field names are
    # stored here; OCR values, image bytes and storage keys never are.
    id_current_stage: Mapped[str | None] = mapped_column(String(64))
    id_failure_codes: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    id_mismatched_fields: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    id_upload_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # Step 8 biometric progress. Only stable stage names and reason codes are
    # stored; no selfie bytes, storage keys or similarity scores are persisted
    # here or exposed by the progress endpoint.
    resubmission_group: Mapped[str | None] = mapped_column(String(32))
    biometric_current_stage: Mapped[str | None] = mapped_column(String(64))
    biometric_failure_codes: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    selfie_upload_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # Step 9 automated verification progress. Only stable stage names and
    # reason codes are stored here. The two small screening statuses are for
    # bank/reviewer/admin use only; the client never receives them.
    automated_current_stage: Mapped[str | None] = mapped_column(String(64))
    automated_failure_codes: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    blacklist_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=BlacklistStatus.NOT_RUN.value
    )
    government_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=GovernmentStatus.NOT_RUN.value
    )

    # Abuse prevention: total attempts for this national ID across cases.
    national_id_attempt_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    # Watchdog: how many times the beat task has re-queued a lost pipeline run.
    redispatch_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class CaseStageAttempt(Base, UUIDPrimaryKeyMixin, TimestampMixin, TenantScoped):
    """One retry counter per (case, stage), independent of other stages."""

    __tablename__ = "case_stage_attempts"
    __table_args__ = (UniqueConstraint("case_id", "stage", name="uq_case_stage_attempt"),)

    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("verification_cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    stage: Mapped[RetryStage] = mapped_column(
        SAEnum(RetryStage, values_callable=enum_db_values, name="retry_stage"), nullable=False
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_failure_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class StageResult(Base, UUIDPrimaryKeyMixin, TimestampMixin, TenantScoped):
    """Immutable history entry for one AI/service stage on one attempt."""

    __tablename__ = "stage_results"
    __table_args__ = (
        CheckConstraint("score >= 0 AND score <= 1", name="ck_stage_result_score_range"),
    )

    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("verification_cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    stage: Mapped[StageType] = mapped_column(
        SAEnum(StageType, values_callable=enum_db_values, name="stage_type"),
        nullable=False,
        index=True,
    )
    score: Mapped[float] = mapped_column(Float, nullable=False)
    status: Mapped[AIStatus] = mapped_column(
        SAEnum(AIStatus, values_callable=enum_db_values, name="ai_status"), nullable=False
    )
    indicators: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    provider_name: Mapped[str] = mapped_column(
        String(100), nullable=False, default="unknown", server_default="unknown"
    )
    provider_version: Mapped[str] = mapped_column(
        String(100), nullable=False, default="unknown", server_default="unknown"
    )
    duration_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)


class Document(Base, UUIDPrimaryKeyMixin, TimestampMixin, TenantScoped):
    """One encrypted document version; original filenames are never stored."""

    __tablename__ = "documents"
    __table_args__ = (
        Index("ix_documents_bank_checksum", "bank_id", "checksum_sha256"),
        # Exactly one selfie version may be active per case. Combined with the
        # per-case upload lock, this prevents a lost update across workers.
        Index(
            "uq_documents_active_selfie_per_case",
            "case_id",
            unique=True,
            sqlite_where=text("kind = 'selfie' AND status = 'active'"),
            postgresql_where=text("kind = 'selfie' AND status = 'active'"),
        ),
        CheckConstraint("version > 0", name="ck_document_version_positive"),
        CheckConstraint("attempt_number > 0", name="ck_document_attempt_positive"),
    )

    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("verification_cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[DocumentKind] = mapped_column(
        SAEnum(DocumentKind, values_callable=enum_db_values, name="document_kind"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    attempt_number: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    key_version: Mapped[str] = mapped_column(
        String(64), nullable=False, default="v1", server_default="v1"
    )
    # Always the normalised JPEG content type, never the client's declared type.
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    width: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    height: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    checksum_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    is_encrypted: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    status: Mapped[DocumentStatus] = mapped_column(
        SAEnum(DocumentStatus, values_callable=enum_db_values, name="document_status"),
        default=DocumentStatus.ACTIVE,
        server_default="active",
        nullable=False,
        index=True,
    )
    delete_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
