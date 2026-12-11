"""Stable API error codes and the single global error envelope.

Every error response has the same shape so the frontend can map codes to
Arabic/English messages without parsing human-readable text::

    {"error": {"code": "VALIDATION_ERROR", "message": "...", "details": {...}}}
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging import get_logger

log = get_logger(__name__)


class ErrorCode(StrEnum):
    """Machine-readable, stable error codes (never change an existing value)."""

    INTERNAL_ERROR = "INTERNAL_ERROR"
    REQUEST_ERROR = "REQUEST_ERROR"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    NOT_FOUND = "NOT_FOUND"
    METHOD_NOT_ALLOWED = "METHOD_NOT_ALLOWED"
    UNAUTHORIZED = "UNAUTHORIZED"
    FORBIDDEN = "FORBIDDEN"
    CONFLICT = "CONFLICT"
    RATE_LIMITED = "RATE_LIMITED"
    SERVICE_UNAVAILABLE = "SERVICE_UNAVAILABLE"
    DATABASE_UNAVAILABLE = "DATABASE_UNAVAILABLE"
    REDIS_UNAVAILABLE = "REDIS_UNAVAILABLE"

    # Reserved for the domain modules added in later steps.
    BANK_API_KEY_INVALID = "BANK_API_KEY_INVALID"
    SESSION_INVALID = "SESSION_INVALID"
    SESSION_EXPIRED = "SESSION_EXPIRED"
    SESSION_CONSUMED = "SESSION_CONSUMED"
    CONSENT_REQUIRED = "CONSENT_REQUIRED"
    INVALID_NATIONAL_ID = "INVALID_NATIONAL_ID"
    INVALID_FILE = "INVALID_FILE"
    RETRY_LIMIT_EXCEEDED = "RETRY_LIMIT_EXCEEDED"
    AI_PROVIDER_ERROR = "AI_PROVIDER_ERROR"
    SIGNING_ERROR = "SIGNING_ERROR"
    CALLBACK_FAILED = "CALLBACK_FAILED"
    REVIEW_TASK_ALREADY_RESOLVED = "REVIEW_TASK_ALREADY_RESOLVED"
    REVIEW_CASE_NOT_ACTIONABLE = "REVIEW_CASE_NOT_ACTIONABLE"
    REVIEW_JUSTIFICATION_REQUIRED = "REVIEW_JUSTIFICATION_REQUIRED"
    REVIEW_APPROVAL_BLACKLIST_NOT_CLEAR = "REVIEW_APPROVAL_BLACKLIST_NOT_CLEAR"
    REVIEW_APPROVAL_RESCREEN_FAILED = "REVIEW_APPROVAL_RESCREEN_FAILED"
    MANUAL_REJECTION = "MANUAL_REJECTION"

    # Step 2: tenancy, crypto, state machine and retries.
    TENANT_CONTEXT_MISSING = "TENANT_CONTEXT_MISSING"
    TENANT_ACCESS_DENIED = "TENANT_ACCESS_DENIED"
    INVALID_STATE_TRANSITION = "INVALID_STATE_TRANSITION"
    CRYPTO_ERROR = "CRYPTO_ERROR"
    SCORING_CONFIG_NOT_FOUND = "SCORING_CONFIG_NOT_FOUND"

    # Step 3: authentication, RBAC and audit log.
    AUTH_INVALID_CREDENTIALS = "AUTH_INVALID_CREDENTIALS"
    AUTH_ACCOUNT_INACTIVE = "AUTH_ACCOUNT_INACTIVE"
    AUDIT_CHAIN_BROKEN = "AUDIT_CHAIN_BROKEN"
    AUDIT_APPEND_ONLY = "AUDIT_APPEND_ONLY"
    AUDIT_LOCK_TIMEOUT = "AUDIT_LOCK_TIMEOUT"

    # Step 4: bank app API keys, sessions, consent and personal information.
    BANK_API_KEY_REVOKED = "BANK_API_KEY_REVOKED"
    BANK_INACTIVE = "BANK_INACTIVE"
    REDIRECT_URL_NOT_ALLOWED = "REDIRECT_URL_NOT_ALLOWED"
    INVALID_LANGUAGE = "INVALID_LANGUAGE"
    CONSENT_DECISION_CONFLICT = "CONSENT_DECISION_CONFLICT"
    PERSONAL_INFO_CONFLICT = "PERSONAL_INFO_CONFLICT"
    SESSION_NOT_READY = "SESSION_NOT_READY"

    # Step 7: stable ID-stage reason codes. OCR_FIELD_MISSING is a prefix:
    # stages emit ``OCR_FIELD_MISSING:<field>`` with a fixed OCR field name.
    IMAGE_BLURRY = "IMAGE_BLURRY"
    IMAGE_TOO_DARK = "IMAGE_TOO_DARK"
    DOCUMENT_NOT_VISIBLE = "DOCUMENT_NOT_VISIBLE"
    DOCUMENT_INCOMPLETE = "DOCUMENT_INCOMPLETE"
    LOW_RESOLUTION = "LOW_RESOLUTION"
    OCR_INSUFFICIENT = "OCR_INSUFFICIENT"
    OCR_FIELD_MISSING = "OCR_FIELD_MISSING"
    OCR_NATIONAL_ID_INVALID = "OCR_NATIONAL_ID_INVALID"
    DATA_MISMATCH = "DATA_MISMATCH"
    DATA_MISMATCH_PERSISTENT = "DATA_MISMATCH_PERSISTENT"
    AI_PROCESSING_FAILURE = "AI_PROCESSING_FAILURE"
    FORGERY_SUSPECTED = "FORGERY_SUSPECTED"
    ID_PORTRAIT_NOT_FOUND = "ID_PORTRAIT_NOT_FOUND"
    TOTAL_UPLOAD_LIMIT_EXCEEDED = "TOTAL_UPLOAD_LIMIT_EXCEEDED"

    # Step 8: biometric eligibility and stable stage reason codes.
    BIOMETRIC_NOT_ALLOWED = "BIOMETRIC_NOT_ALLOWED"
    ID_VERIFICATION_REQUIRED = "ID_VERIFICATION_REQUIRED"
    BIOMETRIC_THRESHOLDS_INVALID = "BIOMETRIC_THRESHOLDS_INVALID"
    SELFIE_NO_FACE = "SELFIE_NO_FACE"
    SELFIE_FACE_NOT_VISIBLE = "SELFIE_FACE_NOT_VISIBLE"
    SELFIE_LOW_RESOLUTION = "SELFIE_LOW_RESOLUTION"
    SELFIE_TOO_DARK = "SELFIE_TOO_DARK"
    SELFIE_BLURRY = "SELFIE_BLURRY"
    SELFIE_FACE_OFF_CENTER = "SELFIE_FACE_OFF_CENTER"
    SELFIE_QUALITY_INSUFFICIENT = "SELFIE_QUALITY_INSUFFICIENT"
    LIVENESS_SUSPECTED = "LIVENESS_SUSPECTED"
    LIVENESS_UNCERTAIN = "LIVENESS_UNCERTAIN"
    FACE_NOT_DETECTED = "FACE_NOT_DETECTED"
    FACE_MISMATCH = "FACE_MISMATCH"
    FACE_MATCH_AMBIGUOUS = "FACE_MATCH_AMBIGUOUS"

    # Step 9: automated verification. These are internal reason codes stored in
    # Decisions, stage results and audit logs; the client only ever sees the
    # generic VERIFICATION_REJECTED / PENDING_REVIEW outcome.
    INCOMPLETE_VERIFICATION = "INCOMPLETE_VERIFICATION"
    BLACKLIST_MATCH = "BLACKLIST_MATCH"
    BLACKLIST_NAME_ONLY_REVIEW = "BLACKLIST_NAME_ONLY_REVIEW"
    BLACKLIST_UNAVAILABLE = "BLACKLIST_UNAVAILABLE"
    GOV_IDENTITY_MISMATCH = "GOV_IDENTITY_MISMATCH"
    GOV_RECORD_NOT_FOUND = "GOV_RECORD_NOT_FOUND"
    GOV_UNAVAILABLE = "GOV_UNAVAILABLE"
    GOV_VERIFICATION_FAILED = "GOV_VERIFICATION_FAILED"
    EXTERNAL_THRESHOLDS_INVALID = "EXTERNAL_THRESHOLDS_INVALID"
    EXTERNAL_ERROR = "EXTERNAL_ERROR"
    EXTERNAL_TIMEOUT = "EXTERNAL_TIMEOUT"
    EXTERNAL_INVALID_RESPONSE = "EXTERNAL_INVALID_RESPONSE"
    EXTERNAL_SCENARIO_INVALID = "EXTERNAL_SCENARIO_INVALID"

    # Step 10: stable decision-engine reason codes. These stay in internal
    # evaluations, Decisions and audit logs; the client sees only the generic
    # VERIFIED / PENDING_REVIEW / VERIFICATION_REJECTED outcome.
    GATE_NOT_CLEAR = "GATE_NOT_CLEAR"
    SCORING_CONFIG_INVALID = "SCORING_CONFIG_INVALID"
    SCORING_EVIDENCE_INCOMPLETE = "SCORING_EVIDENCE_INCOMPLETE"
    SCORING_COMPONENT_FLOOR_FAILED = "SCORING_COMPONENT_FLOOR_FAILED"
    SCORING_RISK_INDICATOR_DETECTED = "SCORING_RISK_INDICATOR_DETECTED"
    LOW_OVERALL_SCORE = "LOW_OVERALL_SCORE"

    # Step 11A: signing and delivery reason/error codes. These are internal or
    # bank-facing; the applicant only sees the generic decision outcome.
    CONSENT_DECLINED = "CONSENT_DECLINED"
    SIGNATURE_FAILURE = "SIGNATURE_FAILURE"
    SIGNATURE_FAILED_PERSISTENT = "SIGNATURE_FAILED_PERSISTENT"
    DECISION_NOT_AVAILABLE = "DECISION_NOT_AVAILABLE"
    CALLBACK_URL_MISSING = "CALLBACK_URL_MISSING"
    CALLBACK_UNSAFE = "CALLBACK_UNSAFE"


class FieldErrorCode(StrEnum):
    """Stable per-field validation codes localised by the client app."""

    REQUIRED = "FIELD_REQUIRED"
    NAME_FORMAT = "NAME_FORMAT"
    NAME_LENGTH = "NAME_LENGTH"
    DOB_FORMAT = "DATE_OF_BIRTH_FORMAT"
    DOB_FUTURE = "DATE_OF_BIRTH_FUTURE"
    DOB_UNDERAGE = "DATE_OF_BIRTH_UNDERAGE"
    ADDRESS_LENGTH = "ADDRESS_LENGTH"
    GENDER_FORMAT = "GENDER_FORMAT"
    NATIONAL_ID_LENGTH = "NATIONAL_ID_LENGTH"
    NATIONAL_ID_DIGITS = "NATIONAL_ID_DIGITS"
    NATIONAL_ID_CENTURY = "NATIONAL_ID_CENTURY"
    NATIONAL_ID_DATE = "NATIONAL_ID_DATE"
    NATIONAL_ID_FUTURE_DATE = "NATIONAL_ID_FUTURE_DATE"
    NATIONAL_ID_GOVERNORATE = "NATIONAL_ID_GOVERNORATE"
    NATIONAL_ID_DOB_MISMATCH = "NATIONAL_ID_DOB_MISMATCH"
    NATIONAL_ID_GENDER_MISMATCH = "NATIONAL_ID_GENDER_MISMATCH"


class FileErrorCode(StrEnum):
    """Stable reasons returned in ``INVALID_FILE.details.reason_code``."""

    REQUIRED = "FILE_REQUIRED"
    TOO_LARGE = "FILE_TOO_LARGE"
    UNSUPPORTED_FORMAT = "FILE_UNSUPPORTED_FORMAT"
    CORRUPT = "FILE_CORRUPT"
    ANIMATED = "FILE_ANIMATED"
    DIMENSIONS_INVALID = "FILE_DIMENSIONS_INVALID"
    PIXELS_EXCEEDED = "FILE_PIXELS_EXCEEDED"
    ASPECT_RATIO_INVALID = "FILE_ASPECT_RATIO_INVALID"


class ErrorDetail(BaseModel):
    """Body of the error envelope."""

    code: ErrorCode
    message: str
    details: dict[str, Any] | None = None


class ErrorResponse(BaseModel):
    """Top-level error envelope returned by every error path."""

    error: ErrorDetail


class FieldIssue(BaseModel):
    """One field-level validation failure (the frontend maps codes to text)."""

    field: str
    code: FieldErrorCode


class AppError(Exception):
    """Domain/application exception carrying a stable error code."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        status_code: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details


class DomainError(AppError):
    """Base class for domain rule violations (always mapped to a stable code)."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        status_code: int = 409,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(code, message, status_code=status_code, details=details)


class MissingTenantContextError(DomainError):
    """A tenant-scoped query/write was attempted without an active bank context."""

    def __init__(self) -> None:
        super().__init__(
            ErrorCode.TENANT_CONTEXT_MISSING,
            "No bank context is active for this tenant-scoped operation.",
            status_code=500,
        )


class TenantAccessDeniedError(DomainError):
    """A row belongs to a different bank than the active context."""

    def __init__(self) -> None:
        super().__init__(
            ErrorCode.TENANT_ACCESS_DENIED,
            "The requested resource belongs to another bank.",
            status_code=403,
        )


class InvalidStateTransitionError(DomainError):
    """An entity was asked to move to a status that is not allowed."""

    def __init__(self, current: str, target: str) -> None:
        super().__init__(
            ErrorCode.INVALID_STATE_TRANSITION,
            f"Illegal status transition: {current} -> {target}.",
            details={"current": current, "target": target},
        )


class CryptographyError(DomainError):
    """Encryption, decryption or key-ring misconfiguration failed."""

    def __init__(self, message: str) -> None:
        super().__init__(ErrorCode.CRYPTO_ERROR, message, status_code=500)


class AuditChainError(DomainError):
    """The append-only audit hash chain failed verification."""

    def __init__(self, first_broken_sequence: int, reason: str) -> None:
        super().__init__(
            ErrorCode.AUDIT_CHAIN_BROKEN,
            f"Audit chain is broken at sequence {first_broken_sequence}: {reason}.",
            status_code=409,
            details={"first_broken_sequence": first_broken_sequence, "reason": reason},
        )


_HTTP_ERROR_CODES: dict[int, ErrorCode] = {
    400: ErrorCode.REQUEST_ERROR,
    401: ErrorCode.UNAUTHORIZED,
    403: ErrorCode.FORBIDDEN,
    404: ErrorCode.NOT_FOUND,
    405: ErrorCode.METHOD_NOT_ALLOWED,
    409: ErrorCode.CONFLICT,
    422: ErrorCode.VALIDATION_ERROR,
    429: ErrorCode.RATE_LIMITED,
}


def _error_response(
    code: ErrorCode,
    message: str,
    status_code: int,
    details: dict[str, Any] | None = None,
) -> JSONResponse:
    body = ErrorResponse(error=ErrorDetail(code=code, message=message, details=details))
    return JSONResponse(status_code=status_code, content=jsonable_encoder(body))


def register_exception_handlers(app: FastAPI) -> None:
    """Install the global exception -> stable-error-envelope handlers."""

    @app.exception_handler(AppError)
    async def handle_app_error(_: Request, exc: AppError) -> JSONResponse:
        log.warning("api.error", code=exc.code.value, status=exc.status_code, message=exc.message)
        return _error_response(exc.code, exc.message, exc.status_code, exc.details)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        return _error_response(
            ErrorCode.VALIDATION_ERROR,
            "The request payload is invalid.",
            422,
            {"errors": jsonable_encoder(exc.errors())},
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = _HTTP_ERROR_CODES.get(exc.status_code, ErrorCode.REQUEST_ERROR)
        return _error_response(code, str(exc.detail), exc.status_code)

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        log.exception(
            "api.unhandled_error",
            path=request.url.path,
            method=request.method,
            error=str(exc),
        )
        return _error_response(
            ErrorCode.INTERNAL_ERROR,
            "An unexpected internal error occurred.",
            500,
        )
