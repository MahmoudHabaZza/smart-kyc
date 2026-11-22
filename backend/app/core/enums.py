"""Enumerations shared across verification modules.

All enums are ``StrEnum`` so their ``.value`` is exactly the string persisted
in the database (via ``SQLAlchemy Enum(values_callable=...)``) and returned in
API payloads. Never renumber or rename an existing value.
"""

from __future__ import annotations

from enum import Enum, StrEnum


def enum_db_values(enum_cls: type[Enum]) -> list[str]:
    """Return the DB values for a SQLAlchemy ``Enum(values_callable=...)``."""
    return [str(member.value) for member in enum_cls]


class UserRole(StrEnum):
    """Roles for platform and bank staff (RBAC is implemented in Step 3)."""

    PLATFORM_ADMIN = "platform_admin"
    BANK_REVIEWER = "bank_reviewer"
    AUDITOR = "auditor"


class Gender(StrEnum):
    """Gender as recorded on the Egyptian national ID."""

    MALE = "male"
    FEMALE = "female"


class RetryStage(StrEnum):
    """Stages with independent, configurable retry counters (Decision 3)."""

    FILE_UPLOAD = "file_upload"
    IMAGE_QUALITY = "image_quality"
    OCR = "ocr"
    DATA_CORRECTION = "data_correction"
    SELFIE_QUALITY = "selfie_quality"
    LIVENESS_FACE_MATCH = "liveness_face_match"


class StageType(StrEnum):
    """Every AI/service stage that can produce a scored result."""

    FILE_UPLOAD = "file_upload"
    IMAGE_QUALITY = "image_quality"
    OCR = "ocr"
    DATA_MATCH = "data_match"
    FORGERY = "forgery"
    SELFIE_QUALITY = "selfie_quality"
    LIVENESS = "liveness"
    FACE_MATCH = "face_match"
    GOVERNMENT = "government"
    BLACKLIST = "blacklist"


class AIStatus(StrEnum):
    """Normalised outcome returned by every AI/service component (Decision 11)."""

    PASS = "pass"
    REVIEW = "review"
    FAIL = "fail"


class DocumentKind(StrEnum):
    """Metadata kinds for encrypted documents (bytes arrive in Step 5)."""

    ID_IMAGE = "id_image"
    SELFIE = "selfie"
    EXTRACTED_PORTRAIT = "extracted_portrait"


class DecisionOutcome(StrEnum):
    """The four possible verification outcomes (Decision 2)."""

    VERIFIED = "verified"
    REJECTED = "rejected"
    PENDING_MANUAL_REVIEW = "pending_manual_review"
    RESUBMISSION_REQUIRED = "resubmission_required"


class DecisionSource(StrEnum):
    """Who produced a final decision."""

    AUTOMATED = "automated"
    REVIEWER = "reviewer"
