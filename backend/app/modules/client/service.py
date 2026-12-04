"""Orchestration for bank sessions, consent and personal-information capture."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.crypto import blind_index
from app.core.enums import AuditAction, AuditActorType, DecisionOutcome, DecisionSource, StageType
from app.core.errors import AppError, ErrorCode, FieldIssue
from app.core.time import as_utc
from app.db.tenancy import require_bank_id
from app.modules.audit.service import record_request
from app.modules.banks.models import Bank
from app.modules.cases.models import CaseStatus, VerificationCase
from app.modules.cases.state_machine import transition_case
from app.modules.client.correction import PersonalInfoCorrection
from app.modules.client.validation import PersonalInfo, validate_personal_info
from app.modules.consent.models import Consent
from app.modules.consent.notices import CONSENT_NOTICE_VERSION, get_notice
from app.modules.sessions.models import SessionStatus, VerificationSession
from app.modules.sessions.service import issue_launch_token
from app.modules.sessions.state_machine import transition_session


@dataclass(frozen=True)
class SessionCreation:
    """Result of creating (or reusing) a bank session."""

    session: VerificationSession
    launch_token: str
    reused: bool


@dataclass(frozen=True)
class ConsentOutcome:
    """Result of a consent decision, including idempotent replay."""

    decision: str
    idempotent: bool
    session_status: SessionStatus
    return_url: str | None


@dataclass(frozen=True)
class PersonalInfoOutcome:
    """Onboarding confirmation; never contains the full national ID."""

    session_id: uuid.UUID
    case_id: uuid.UUID
    case_status: CaseStatus
    national_id_masked: str
    next_step: str


@dataclass(frozen=True)
class PersonalInfoCorrectionOutcome:
    """Correction confirmation; before/after values stay encrypted in history."""

    session_id: uuid.UUID
    case_id: uuid.UUID
    case_status: CaseStatus
    national_id_masked: str
    next_step: str
    changed_fields: list[str]


def mask_national_id(value: str) -> str:
    """Mask all but the first and last two digits of a national ID."""
    if len(value) < 4:
        return "**"
    return f"{value[:2]}{'*' * (len(value) - 4)}{value[-2:]}"


def _validate_return_url(bank: Bank, return_url: str) -> None:
    """Only exact, pre-registered http(s) URLs may be used (no open redirects)."""
    if return_url not in bank.allowed_redirect_urls:
        raise AppError(
            ErrorCode.REDIRECT_URL_NOT_ALLOWED,
            "The return URL is not in this bank's allow-list.",
            status_code=400,
        )


async def create_bank_session(
    session: AsyncSession,
    *,
    bank: Bank,
    api_key_id: uuid.UUID,
    client_reference: str,
    return_url: str,
    language: str,
    request: Request,
) -> SessionCreation:
    """Create a session or reissue a token for an existing open session."""
    _validate_return_url(bank, return_url)
    if language not in {"ar", "en"}:
        raise AppError(ErrorCode.INVALID_LANGUAGE, "Language must be 'ar' or 'en'.")

    now = datetime.now(UTC)
    settings = get_settings()
    existing = (
        await session.execute(
            select(VerificationSession).where(
                VerificationSession.bank_id == bank.id,
                VerificationSession.client_reference == client_reference,
            )
        )
    ).scalar_one_or_none()

    if existing is not None:
        terminal = {
            SessionStatus.COMPLETED,
            SessionStatus.CANCELLED_CONSENT_DECLINED,
            SessionStatus.REJECTED,
            SessionStatus.EXPIRED,
        }
        if existing.status in terminal or as_utc(existing.expires_at) <= now:
            raise AppError(
                ErrorCode.SESSION_INVALID,
                "This client_reference belongs to a closed session.",
                status_code=409,
            )
        raw_token = issue_launch_token(existing, ttl_seconds=settings.session_ttl_seconds, now=now)
        await record_request(
            session,
            request,
            action=AuditAction.BANK_SESSION_CREATED,
            target_type="verification_session",
            target_id=existing.id,
            bank_id=bank.id,
            actor_type=AuditActorType.BANK_APP,
            actor_id=api_key_id,
            metadata={"reissued": True, "language": language},
        )
        return SessionCreation(session=existing, launch_token=raw_token, reused=True)

    entity = VerificationSession(
        bank_id=bank.id,
        client_reference=client_reference,
        return_url=return_url,
        language=language,
        status=SessionStatus.INITIATED,
        expires_at=now + timedelta(seconds=settings.session_ttl_seconds),
        token_hash="pending",
    )
    raw_token = issue_launch_token(entity, ttl_seconds=settings.session_ttl_seconds, now=now)
    session.add(entity)
    await session.flush()
    await record_request(
        session,
        request,
        action=AuditAction.BANK_SESSION_CREATED,
        target_type="verification_session",
        target_id=entity.id,
        bank_id=bank.id,
        actor_type=AuditActorType.BANK_APP,
        actor_id=api_key_id,
        metadata={"reissued": False, "language": language},
    )
    return SessionCreation(session=entity, launch_token=raw_token, reused=False)


async def record_consent(
    session: AsyncSession,
    *,
    entity: VerificationSession,
    decision: str,
    notice_version: str,
    request: Request,
) -> ConsentOutcome:
    """Record an accepted/declined decision, idempotently and irreversibly."""
    if notice_version != CONSENT_NOTICE_VERSION:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "The submitted notice version is not current.",
            details={"errors": [{"field": "notice_version", "code": "VERSION_MISMATCH"}]},
        )

    existing = (
        await session.execute(select(Consent).where(Consent.session_id == entity.id))
    ).scalar_one_or_none()
    accepted = decision == "accepted"
    if existing is not None:
        previously_accepted = existing.consented_at is not None
        if previously_accepted != accepted:
            raise AppError(
                ErrorCode.CONSENT_DECISION_CONFLICT,
                "A recorded consent decision cannot be changed.",
                status_code=409,
            )
        return ConsentOutcome(
            decision=decision,
            idempotent=True,
            session_status=entity.status,
            return_url=entity.return_url,
        )

    notice = get_notice(entity.language)
    user_agent = request.headers.get("user-agent")
    consent = Consent(
        bank_id=entity.bank_id,
        session_id=entity.id,
        policy_version=notice_version,
        notice_hash=notice.content_hash,
        language=notice.language,
        consented_at=datetime.now(UTC) if accepted else None,
        declined_at=None if accepted else datetime.now(UTC),
        ip_address=request.client.host if request.client else None,
        user_agent=user_agent[:512] if user_agent else None,
    )
    session.add(consent)

    if accepted:
        if entity.status == SessionStatus.CONSUMED:
            transition_session(entity, SessionStatus.CONSENT_PENDING)
        transition_session(entity, SessionStatus.CONSENTED)
        action = AuditAction.CONSENT_ACCEPTED
    else:
        from app.modules.decisions.service import create_decision

        transition_session(entity, SessionStatus.CANCELLED_CONSENT_DECLINED)
        await create_decision(
            session,
            bank_id=entity.bank_id,
            outcome=DecisionOutcome.CANCELLED,
            reason_codes=[ErrorCode.CONSENT_DECLINED.value],
            breakdown={"notice_version": notice_version},
            session_id=entity.id,
            source=DecisionSource.AUTOMATED,
        )
        action = AuditAction.CONSENT_DECLINED
    await session.flush()
    await record_request(
        session,
        request,
        action=action,
        target_type="consent",
        target_id=consent.id,
        bank_id=entity.bank_id,
        actor_type=AuditActorType.SYSTEM,
        metadata={
            "notice_version": notice_version,
            "notice_hash": notice.content_hash,
            "language": notice.language,
        },
    )
    return ConsentOutcome(
        decision=decision,
        idempotent=False,
        session_status=entity.status,
        return_url=entity.return_url,
    )


async def _recent_case_count(session: AsyncSession, blind: str, *, window_seconds: int) -> int:
    """Count recent cases for one national ID inside the active bank's tenant scope."""
    bank_id = require_bank_id()
    cutoff = datetime.now(UTC) - timedelta(seconds=window_seconds)
    result = await session.execute(
        select(func.count(VerificationCase.id)).where(
            VerificationCase.bank_id == bank_id,
            VerificationCase.national_id_blind_index == blind,
            VerificationCase.created_at >= cutoff,
        )
    )
    return int(result.scalar_one())


async def _reject_for_national_id_limit(
    session: AsyncSession, *, entity: VerificationSession, request: Request, count: int
) -> None:
    """Create and sign a pre-case REJECTED decision without creating a case."""
    from app.modules.decisions.service import create_decision

    transition_session(entity, SessionStatus.REJECTED)
    await create_decision(
        session,
        bank_id=entity.bank_id,
        outcome=DecisionOutcome.REJECTED,
        reason_codes=[ErrorCode.RETRY_LIMIT_EXCEEDED.value],
        breakdown={"existing_cases": count},
        session_id=entity.id,
        source=DecisionSource.AUTOMATED,
    )
    await record_request(
        session,
        request,
        action=AuditAction.NATIONAL_ID_ATTEMPT_LIMIT_EXCEEDED,
        target_type="verification_session",
        target_id=entity.id,
        bank_id=entity.bank_id,
        actor_type=AuditActorType.SYSTEM,
        metadata={"reason_code": "RETRY_LIMIT_EXCEEDED"},
    )


async def submit_personal_info(
    session: AsyncSession,
    *,
    entity: VerificationSession,
    payload: dict[str, str],
    request: Request,
) -> PersonalInfoOutcome:
    """Validate, encrypt and persist PII plus the verification case atomically."""
    consent = (
        await session.execute(select(Consent).where(Consent.session_id == entity.id))
    ).scalar_one_or_none()
    if consent is None or consent.consented_at is None:
        raise AppError(
            ErrorCode.CONSENT_REQUIRED,
            "Consent must be accepted before personal information is submitted.",
            status_code=409,
        )
    existing_case = (
        await session.execute(
            select(VerificationCase).where(VerificationCase.session_id == entity.id)
        )
    ).scalar_one_or_none()
    if existing_case is not None:
        raise AppError(
            ErrorCode.PERSONAL_INFO_CONFLICT,
            "Personal information has already been submitted for this session.",
            status_code=409,
        )
    if entity.status != SessionStatus.CONSENTED:
        raise AppError(
            ErrorCode.SESSION_NOT_READY,
            "The session is not ready for personal information.",
            status_code=409,
        )

    settings = get_settings()
    result = validate_personal_info(
        payload, min_age_years=settings.min_age_years, today=datetime.now(UTC).date()
    )
    if not result.is_valid or result.info is None:
        issues: list[FieldIssue] = result.issues
        await record_request(
            session,
            request,
            action=AuditAction.PERSONAL_INFO_REJECTED_VALIDATION,
            target_type="verification_session",
            target_id=entity.id,
            bank_id=entity.bank_id,
            actor_type=AuditActorType.SYSTEM,
            metadata={"field_codes": [f"{issue.field}:{issue.code.value}" for issue in issues]},
        )
        await session.commit()
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "Personal information failed validation.",
            details={"errors": [issue.model_dump(mode="json") for issue in issues]},
        )

    info: PersonalInfo = result.info
    blind = blind_index(info.national_id)
    count = await _recent_case_count(
        session, blind, window_seconds=settings.national_id_window_seconds
    )
    if count >= settings.national_id_max_cases:
        await _reject_for_national_id_limit(session, entity=entity, request=request, count=count)
        await session.commit()
        raise AppError(
            ErrorCode.RETRY_LIMIT_EXCEEDED,
            "This national ID reached the verification attempt limit.",
            status_code=409,
        )

    case = VerificationCase(
        bank_id=entity.bank_id,
        session_id=entity.id,
        status=CaseStatus.CREATED,
        full_name=info.full_name,
        date_of_birth=info.date_of_birth.isoformat(),
        address=info.address,
        national_id=info.national_id,
        national_id_blind_index=blind,
        national_id_attempt_count=count + 1,
        gender=info.gender,
    )
    session.add(case)
    await session.flush()
    transition_case(case, CaseStatus.READY_FOR_ID_VERIFICATION)
    transition_session(entity, SessionStatus.PERSONAL_INFO_SUBMITTED)
    transition_session(entity, SessionStatus.LINKED_TO_CASE)
    await session.flush()

    for action in (AuditAction.PERSONAL_INFO_ACCEPTED, AuditAction.CASE_CREATED):
        await record_request(
            session,
            request,
            action=action,
            target_type="verification_case",
            target_id=case.id,
            bank_id=entity.bank_id,
            actor_type=AuditActorType.SYSTEM,
            metadata={"status": CaseStatus.READY_FOR_ID_VERIFICATION.value},
        )
    return PersonalInfoOutcome(
        session_id=entity.id,
        case_id=case.id,
        case_status=case.status,
        national_id_masked=mask_national_id(info.national_id),
        next_step="id_verification",
    )


async def correct_personal_info(
    session: AsyncSession,
    *,
    entity: VerificationSession,
    payload: dict[str, str],
    request: Request,
) -> PersonalInfoCorrectionOutcome:
    """Validate and encrypt one correction, then re-run data comparison."""
    case = (
        await session.execute(
            select(VerificationCase).where(VerificationCase.session_id == entity.id)
        )
    ).scalar_one_or_none()
    if case is None:
        raise AppError(
            ErrorCode.SESSION_NOT_READY,
            "Personal information must be submitted before it can be corrected.",
            status_code=409,
        )
    if case.status is not CaseStatus.RESUBMISSION_REQUIRED:
        raise AppError(
            ErrorCode.SESSION_NOT_READY,
            "Personal information can only be corrected during resubmission.",
            status_code=409,
            details={"case_status": case.status.value},
        )

    settings = get_settings()
    result = validate_personal_info(
        payload, min_age_years=settings.min_age_years, today=datetime.now(UTC).date()
    )
    if not result.is_valid or result.info is None:
        issues: list[FieldIssue] = result.issues
        await record_request(
            session,
            request,
            action=AuditAction.PERSONAL_INFO_REJECTED_VALIDATION,
            target_type="verification_case",
            target_id=case.id,
            bank_id=entity.bank_id,
            actor_type=AuditActorType.SYSTEM,
            metadata={"field_codes": [f"{issue.field}:{issue.code.value}" for issue in issues]},
        )
        await session.commit()
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "Personal information failed validation.",
            details={"errors": [issue.model_dump(mode="json") for issue in issues]},
        )

    info: PersonalInfo = result.info
    previous_values = {
        "full_name": case.full_name,
        "date_of_birth": case.date_of_birth,
        "address": case.address,
        "national_id": case.national_id,
        "gender": case.gender.value,
    }
    corrected_values = {
        "full_name": info.full_name,
        "date_of_birth": info.date_of_birth.isoformat(),
        "address": info.address,
        "national_id": info.national_id,
        "gender": info.gender.value,
    }
    changed_fields = sorted(
        field for field in previous_values if previous_values[field] != corrected_values[field]
    )
    version = (
        int(
            (
                await session.execute(
                    select(func.count(PersonalInfoCorrection.id)).where(
                        PersonalInfoCorrection.case_id == case.id
                    )
                )
            ).scalar_one()
        )
        + 1
    )
    reason_code = next(
        (
            code
            for code in case.id_failure_codes
            if code != ErrorCode.TOTAL_UPLOAD_LIMIT_EXCEEDED.value
        ),
        "DATA_CORRECTION",
    )

    # The encrypted history row is flushed by the audit append. Case progress is
    # written afterwards so the status transition remains the single version bump.
    session.add(
        PersonalInfoCorrection(
            bank_id=entity.bank_id,
            case_id=case.id,
            version=version,
            reason_code=reason_code,
            changed_fields=changed_fields,
            previous_values=previous_values,
            corrected_values=corrected_values,
        )
    )
    await record_request(
        session,
        request,
        action=AuditAction.DATA_CORRECTION_SUBMITTED,
        target_type="verification_case",
        target_id=case.id,
        bank_id=entity.bank_id,
        actor_type=AuditActorType.SYSTEM,
        metadata={"version": version, "reason_code": reason_code, "changed_fields": changed_fields},
    )

    case.full_name = info.full_name
    case.date_of_birth = info.date_of_birth.isoformat()
    case.address = info.address
    case.national_id = info.national_id
    case.national_id_blind_index = blind_index(info.national_id)
    case.gender = info.gender
    # The OCR snapshot is deliberately preserved: correction must re-run only
    # data_comparison against the values already extracted from the ID image.
    # Clearing progress and failure codes is safe; discarding OCR is not.
    case.id_current_stage = StageType.DATA_COMPARISON.value
    case.id_failure_codes = []
    case.id_mismatched_fields = []

    # Imported lazily to keep the upload module free of client-service imports.
    from app.modules.client.document_upload import enqueue_id_verification

    case = await enqueue_id_verification(session, case.id, start_stage=StageType.DATA_COMPARISON)
    return PersonalInfoCorrectionOutcome(
        session_id=entity.id,
        case_id=case.id,
        case_status=case.status,
        national_id_masked=mask_national_id(info.national_id),
        next_step="id_verification_in_progress",
        changed_fields=changed_fields,
    )


def current_step(status: SessionStatus, case_status: CaseStatus | None = None) -> str:
    """Map session/case status to the frontend step name."""
    if status is SessionStatus.LINKED_TO_CASE:
        if case_status is CaseStatus.VERIFIED:
            return "completed"
        if case_status is CaseStatus.ID_VERIFICATION_IN_PROGRESS:
            return "id_verification_in_progress"
        if case_status is CaseStatus.ID_VERIFICATION_PASSED:
            return "biometric_start"
        if case_status is CaseStatus.BIOMETRIC_AWAITING_SELFIE:
            return "selfie_capture"
        if case_status in {
            CaseStatus.BIOMETRIC_VERIFICATION_IN_PROGRESS,
            CaseStatus.BIOMETRIC_VERIFICATION_PASSED,
        }:
            return "biometric_verification_in_progress"
        if case_status in {
            CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS,
            CaseStatus.AUTOMATED_CHECKS_PASSED,
            CaseStatus.DECISION_IN_PROGRESS,
            CaseStatus.PENDING_MANUAL_REVIEW,
            CaseStatus.REJECTED,
        }:
            # Deliberately generic: step names, screening outcomes and reason
            # codes stay server-side for automated verification.
            return "verification_in_progress"
    mapping: dict[SessionStatus, str] = {
        SessionStatus.INITIATED: "consent",
        SessionStatus.CONSUMED: "consent",
        SessionStatus.CONSENT_PENDING: "consent",
        SessionStatus.CONSENTED: "personal_info",
        SessionStatus.PERSONAL_INFO_SUBMITTED: "id_verification",
        SessionStatus.LINKED_TO_CASE: "id_verification",
        SessionStatus.COMPLETED: "completed",
        SessionStatus.CANCELLED_CONSENT_DECLINED: "cancelled",
        SessionStatus.REJECTED: "rejected",
        SessionStatus.EXPIRED: "expired",
    }
    return mapping[status]
