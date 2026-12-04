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
    SELFIE_UPLOAD = "selfie_upload"
    SELFIE_QUALITY = "selfie_quality"
    LIVENESS_FACE_MATCH = "liveness_face_match"


class StageType(StrEnum):
    """Every AI/service stage that can produce a scored result."""

    FILE_UPLOAD = "file_upload"
    IMAGE_QUALITY = "image_quality"
    OCR = "ocr"
    # Step 7 uses the explicit pipeline names; the Step 6 labels are kept for
    # historical stage_result rows and must never be renamed or removed.
    DATA_MATCH = "data_match"
    FORGERY = "forgery"
    OCR_EXTRACTION = "ocr_extraction"
    DATA_COMPARISON = "data_comparison"
    FORGERY_DETECTION = "forgery_detection"
    PORTRAIT_EXTRACTION = "portrait_extraction"
    ID_RESULT = "id_result"
    SELFIE_UPLOAD = "selfie_upload"
    SELFIE_QUALITY = "selfie_quality"
    LIVENESS = "liveness"
    FACE_MATCH = "face_match"
    BIOMETRIC_RESULT = "biometric_result"
    GOVERNMENT = "government"
    BLACKLIST = "blacklist"
    # Step 9 uses explicit stage names so indicators and progress never need
    # to expose a provider or a reason code. Older GOVERNMENT/BLACKLIST labels
    # remain for historical rows and must not be renamed.
    COMPLETENESS_CHECK = "completeness_check"
    BLACKLIST_SCREENING = "blacklist_screening"
    GOVERNMENT_CHECK = "government_check"
    AUTOMATED_CHECKS_RESULT = "automated_checks_result"


class AIStatus(StrEnum):
    """Normalised outcome returned by every AI/service component (Decision 11)."""

    PASS = "pass"
    REVIEW = "review"
    FAIL = "fail"
    ERROR = "error"


class DocumentKind(StrEnum):
    """Metadata kinds for encrypted documents."""

    ID_FRONT = "id_front"
    SELFIE = "selfie"
    EXTRACTED_PORTRAIT = "extracted_portrait"
    # Step 6.1 housekeeping reverses Step 6's "no portrait during ID check"
    # decision: the pipeline now stores one encrypted crop per ID version.
    ID_PORTRAIT = "id_portrait"


class DocumentStatus(StrEnum):
    """Lifecycle of one stored document version."""

    ACTIVE = "active"
    SUPERSEDED = "superseded"
    DELETED = "deleted"


class DecisionOutcome(StrEnum):
    """The four possible verification outcomes (Decision 2)."""

    VERIFIED = "verified"
    REJECTED = "rejected"
    PENDING_MANUAL_REVIEW = "pending_manual_review"
    RESUBMISSION_REQUIRED = "resubmission_required"
    # Step 11A: consent declined before any case exists. It is terminal and is
    # signed/delivered exactly like a case-level rejection.
    CANCELLED = "cancelled"


class DecisionSource(StrEnum):
    """Who produced a final decision."""

    AUTOMATED = "automated"
    REVIEWER = "reviewer"


class AuditActorType(StrEnum):
    """Who performed an audited action."""

    USER = "user"
    BANK_APP = "bank_app"
    SYSTEM = "system"


class AuditAction(StrEnum):
    """Implemented audit actions (future actions are listed in the README)."""

    LOGIN_SUCCESS = "auth.login.success"
    LOGIN_FAILURE = "auth.login.failure"
    LOCKOUT = "auth.lockout"
    USER_CREATED = "user.created"
    USER_UPDATED = "user.updated"
    USER_SUSPENDED = "user.suspended"

    # Step 4: bank integration, sessions, consent and case creation.
    BANK_SESSION_CREATED = "bank_session_created"
    LAUNCH_TOKEN_REDEEMED = "launch_token_redeemed"
    LAUNCH_TOKEN_REJECTED = "launch_token_rejected"
    CONSENT_ACCEPTED = "consent_accepted"
    CONSENT_DECLINED = "consent_declined"
    PERSONAL_INFO_REJECTED_VALIDATION = "personal_info_rejected_validation"
    PERSONAL_INFO_ACCEPTED = "personal_info_accepted"
    CASE_CREATED = "case_created"
    SESSION_EXPIRED = "session_expired"
    NATIONAL_ID_ATTEMPT_LIMIT_EXCEEDED = "national_id_attempt_limit_exceeded"
    API_KEY_CREATED = "api_key_created"
    API_KEY_REVOKED = "api_key_revoked"
    API_KEY_USED_FAILED = "api_key_used_failed"

    # Step 5: encrypted ID-document upload, access and maintenance.
    ID_DOCUMENT_UPLOADED = "id_document_uploaded"
    ID_DOCUMENT_REJECTED_INVALID = "id_document_rejected_invalid"
    ID_DOCUMENT_SUPERSEDED = "id_document_superseded"
    DOCUMENT_ACCESSED = "document_accessed"
    DOCUMENT_ORPHAN_DELETED = "document_orphan_deleted"
    RETRY_LIMIT_EXCEEDED = "retry_limit_exceeded"

    # Step 6: AI pipeline orchestration (metadata never contains PII or images).
    AI_STAGE_STARTED = "ai.stage.started"
    AI_STAGE_COMPLETED = "ai.stage.completed"
    AI_STAGE_FAILED = "ai.stage.failed"
    AI_PIPELINE_NOOP = "ai.pipeline.noop"

    # Step 6.1 watchdog for cases left in progress after a lost dispatch.
    CASE_REDISPATCHED = "case.redispatch_queued"
    CASE_REDISPATCH_LIMIT_EXCEEDED = "case.redispatch_limit_exceeded"

    # Step 7: ID verification stage outcomes (metadata only, never PII).
    ID_STAGE_STARTED = "id_stage_started"
    IMAGE_QUALITY_PASSED = "image_quality_passed"
    IMAGE_QUALITY_FAILED = "image_quality_failed"
    OCR_PASSED = "ocr_passed"
    OCR_FAILED = "ocr_failed"
    DATA_COMPARISON_PASSED = "data_comparison_passed"
    DATA_COMPARISON_MISMATCH = "data_comparison_mismatch"
    DATA_CORRECTION_SUBMITTED = "data_correction_submitted"
    FORGERY_CHECK_PASSED = "forgery_check_passed"
    FORGERY_CHECK_SUSPICIOUS = "forgery_check_suspicious"
    PORTRAIT_EXTRACTED = "portrait_extracted"
    PORTRAIT_NOT_FOUND = "portrait_not_found"
    ID_VERIFICATION_PASSED = "id_verification_passed"
    ID_VERIFICATION_MANUAL_REVIEW = "id_verification_manual_review"
    ID_VERIFICATION_RESUBMISSION_REQUIRED = "id_verification_resubmission_required"
    TOTAL_UPLOAD_LIMIT_EXCEEDED = "total_upload_limit_exceeded"

    # Step 8: biometric start, encrypted selfie upload and stage outcomes.
    BIOMETRIC_STARTED = "biometric_started"
    BIOMETRIC_NOT_ALLOWED = "biometric_not_allowed"
    SELFIE_DOCUMENT_UPLOADED = "selfie_document_uploaded"
    SELFIE_DOCUMENT_REJECTED_INVALID = "selfie_document_rejected_invalid"
    SELFIE_DOCUMENT_SUPERSEDED = "selfie_document_superseded"
    BIOMETRIC_TOTAL_UPLOAD_LIMIT_EXCEEDED = "biometric_total_upload_limit_exceeded"
    BIOMETRIC_STAGE_STARTED = "biometric_stage_started"
    SELFIE_QUALITY_PASSED = "selfie_quality_passed"
    SELFIE_QUALITY_FAILED = "selfie_quality_failed"
    LIVENESS_PASSED = "liveness_passed"
    LIVENESS_FAILED = "liveness_failed"
    FACE_MATCH_PASSED = "face_match_passed"
    FACE_MATCH_FAILED = "face_match_failed"
    BIOMETRIC_RESULT_PASSED = "biometric_result_passed"
    BIOMETRIC_RESULT_FAILED = "biometric_result_failed"
    BIOMETRIC_VERIFICATION_PASSED = "biometric_verification_passed"
    BIOMETRIC_VERIFICATION_MANUAL_REVIEW = "biometric_verification_manual_review"
    BIOMETRIC_VERIFICATION_RESUBMISSION_REQUIRED = "biometric_verification_resubmission_required"
    BIOMETRIC_AUTOMATED_HANDOFF = "biometric_automated_handoff"
    REVIEWER_RESUBMISSION_NO_RETRY = "reviewer_resubmission_no_retry"

    # Step 9: automated verification. Metadata holds only stage names, stable
    # codes, list/match types and field names — never personal data.
    AUTOMATED_VERIFICATION_STARTED = "automated_verification_started"
    COMPLETENESS_PASSED = "completeness_passed"
    COMPLETENESS_INCOMPLETE = "completeness_incomplete"
    BLACKLIST_SCREENED_CLEAR = "blacklist_screened_clear"
    BLACKLIST_MATCH = "blacklist_match"
    BLACKLIST_UNAVAILABLE = "blacklist_unavailable"
    GOVERNMENT_CHECK_PASSED = "government_check_passed"
    GOVERNMENT_IDENTITY_MISMATCH = "government_identity_mismatch"
    GOVERNMENT_RECORD_NOT_FOUND = "government_record_not_found"
    GOVERNMENT_UNAVAILABLE = "government_unavailable"
    GOVERNMENT_VERIFICATION_FAILED = "government_verification_failed"
    EXTERNAL_CALL_RETRIED = "external_call_retried"
    AUTOMATED_CHECKS_PASSED = "automated_checks_passed"
    AUTOMATED_VERIFICATION_MANUAL_REVIEW = "automated_verification_manual_review"
    AUTOMATED_VERIFICATION_REJECTED = "automated_verification_rejected"

    # Step 10: the deterministic scoring/decision engine. Audit metadata holds
    # only stable codes, outcomes and numeric scores — never PII or indicators
    # that could reveal a provider to the client.
    DECISION_STARTED = "decision_started"
    DECISION_SCORED = "decision_scored"
    DECISION_VERIFIED = "decision_verified"
    DECISION_MANUAL_REVIEW = "decision_manual_review"
    DECISION_DELIVERY_QUEUED = "decision_delivery_queued"

    # Step 11A: signing, outbox delivery and bank/client hand-off. Metadata
    # contains only ids, stable codes, statuses and counts — never payloads,
    # headers, response bodies, reason codes sent to the applicant or PII.
    DECISION_SIGNED = "decision_signed"
    SIGNATURE_FAILED = "signature_failed"
    SIGNATURE_FAILED_PERSISTENT = "signature_failed_persistent"
    DECISION_DELIVERED = "decision_delivered"
    DECISION_DELIVERY_ATTEMPTED = "decision_delivery_attempted"
    DECISION_DELIVERY_FAILED = "decision_delivery_failed"
    DECISION_DELIVERY_PERMANENT_FAILURE = "decision_delivery_permanent_failure"
    DECISION_DELIVERY_EXPIRED = "decision_delivery_expired"
    DECISION_DELIVERY_REQUEUED = "decision_delivery_requeued"
    CALLBACK_URL_REJECTED = "callback_url_rejected"
    DECISION_PULLED_BY_BANK = "decision_pulled_by_bank"
    CLIENT_REDIRECT_ISSUED = "client_redirect_issued"
