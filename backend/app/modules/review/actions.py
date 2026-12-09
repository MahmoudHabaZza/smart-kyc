"""Transactional reviewer actions and blacklist re-screening."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.exc import StaleDataError

from app.core.config import get_settings
from app.core.enums import (
    AIStatus,
    AuditActorType,
    DecisionOutcome,
    DocumentKind,
    DocumentStatus,
    StageType,
)
from app.core.errors import AppError, ErrorCode
from app.db.tenancy import tenant_scope
from app.db.transaction import queue_after_commit
from app.external.enums import BlacklistMatchType, BlacklistResultStatus, ExternalService
from app.external.invoker import invoke_external
from app.external.registry import get_external_registry
from app.external.results import BlacklistResult
from app.external.scenario_store import get_override
from app.modules.audit.service import record
from app.modules.cases.models import (
    BlacklistStatus,
    CaseStatus,
    Document,
    ResubmissionGroup,
    StageResult,
    VerificationCase,
)
from app.modules.cases.service import transition_case_status
from app.modules.decisions.models import Decision
from app.modules.decisions.service import _attempt_signature, finalize_decision
from app.modules.review.models import (
    ReviewAction,
    ReviewOrigin,
    ReviewResolution,
    ReviewTask,
    ReviewTaskStatus,
)
from app.modules.scoring.models import ScoringConfig
from app.modules.sessions.models import SessionStatus, VerificationSession
from app.modules.sessions.state_machine import transition_session

_ORIGIN_STAGE = {
    # Scoring consumes the concrete forgery stage. ID_RESULT is only a
    # pipeline summary and cannot complete the forgery authenticity component.
    ReviewOrigin.ID: StageType.FORGERY_DETECTION,
    ReviewOrigin.BIOMETRIC: StageType.BIOMETRIC_RESULT,
    ReviewOrigin.AUTOMATED: StageType.AUTOMATED_CHECKS_RESULT,
    ReviewOrigin.DECISION: StageType.AUTOMATED_CHECKS_RESULT,
    ReviewOrigin.SIGNING: StageType.AUTOMATED_CHECKS_RESULT,
}


def _conflict(code: ErrorCode, message: str) -> AppError:
    return AppError(code, message, status_code=409)


async def _rescreen_blacklist(session: AsyncSession, case: VerificationCase) -> bool:
    """Run one fresh, minimal blacklist request and persist its current status."""
    config = await session.scalar(
        select(ScoringConfig).where(ScoringConfig.bank_id == case.bank_id)
    )
    if config is None:
        await _audit_action(session, case, "review_approval_rescreen_failed", {})
        await session.commit()
        raise AppError(
            ErrorCode.REVIEW_APPROVAL_RESCREEN_FAILED,
            "Blacklist screening could not be completed. Retry approval.",
            status_code=503,
        )
    thresholds = config.external_thresholds
    name_policy = str(thresholds.get("blacklist_name_only_action", "manual_review"))
    scenario = await get_override(
        session,
        bank_id=case.bank_id,
        case_id=case.id,
        service=ExternalService.BLACKLIST,
    )
    fn = get_external_registry().method(ExternalService.BLACKLIST, "screen")
    try:
        result = await invoke_external(
            ExternalService.BLACKLIST,
            fn,
            case_id=case.id,
            scenario=scenario,
            expected_fields={"national_id": case.national_id, "full_name": case.full_name},
            session=session,
        )
    except Exception as exc:
        await _audit_action(session, case, "review_approval_rescreen_failed", {})
        await session.commit()
        raise AppError(
            ErrorCode.REVIEW_APPROVAL_RESCREEN_FAILED,
            "Blacklist screening could not be completed. Retry approval.",
            status_code=503,
        ) from exc
    if not isinstance(result, BlacklistResult) or result.status is BlacklistResultStatus.ERROR:
        case.blacklist_status = BlacklistStatus.UNAVAILABLE.value
        await _audit_action(session, case, "review_approval_rescreen_failed", {})
        await session.commit()
        raise AppError(
            ErrorCode.REVIEW_APPROVAL_RESCREEN_FAILED,
            "Blacklist screening could not be completed. Retry approval.",
            status_code=503,
        )
    if result.status is BlacklistResultStatus.CLEAR:
        case.blacklist_status = BlacklistStatus.CLEAR.value
        return True
    case.blacklist_status = BlacklistStatus.MATCH.value
    blocking = any(
        match.match_type is BlacklistMatchType.ID_EXACT
        or (match.match_type is BlacklistMatchType.NAME_ONLY and name_policy == "reject")
        for match in result.matches
    )
    if blocking:
        await _audit_action(session, case, "review_approval_blocked_blacklist", {})
        return False
    await session.commit()
    raise AppError(
        ErrorCode.REVIEW_APPROVAL_BLACKLIST_NOT_CLEAR,
        "Blacklist screening is not clear. Approval is unavailable.",
        status_code=409,
    )


async def _audit_action(
    session: AsyncSession, case: VerificationCase, action: str, metadata: dict[str, Any]
) -> None:
    await record(
        session,
        action=action,
        target_type="verification_case",
        target_id=case.id,
        bank_id=case.bank_id,
        metadata=metadata,
    )


async def _manual_stage_result(
    session: AsyncSession,
    case: VerificationCase,
    *,
    origin: ReviewOrigin,
    reviewer_id: uuid.UUID,
) -> None:
    latest = await session.scalar(
        select(StageResult)
        .where(
            StageResult.case_id == case.id,
            StageResult.stage == _ORIGIN_STAGE[origin],
        )
        .order_by(desc(StageResult.attempt_number))
        .limit(1)
    )
    session.add(
        StageResult(
            bank_id=case.bank_id,
            case_id=case.id,
            stage=_ORIGIN_STAGE[origin],
            # Reviewer approval is an explicit override of the flagged stage.
            # Carrying its low model score forward would route the same case
            # straight back to review during unattended scoring.
            score=1.0,
            status=AIStatus.PASS,
            indicators={"manually_passed": True, "reviewer_id": str(reviewer_id)},
            attempt_number=latest.attempt_number if latest is not None else 1,
            provider_name="manual_review",
            provider_version="1",
            duration_ms=0.0,
        )
    )
    await session.flush()


async def _perform_review_action(
    session: AsyncSession,
    *,
    bank_id: uuid.UUID,
    case_id: uuid.UUID,
    reviewer_id: uuid.UUID,
    action: str,
    justification: str,
    group: str | None = None,
) -> dict[str, Any]:
    """Apply one action under a locked case and open task in the caller txn."""
    if len(justification.strip()) < 10:
        raise AppError(
            ErrorCode.REVIEW_JUSTIFICATION_REQUIRED,
            "Justification must be 10-1000 characters.",
            status_code=422,
        )
    if len(justification) > 1000:
        raise AppError(
            ErrorCode.REVIEW_JUSTIFICATION_REQUIRED,
            "Justification must be 10-1000 characters.",
            status_code=422,
        )
    with tenant_scope(bank_id):
        case = (
            await session.execute(
                select(VerificationCase).where(VerificationCase.id == case_id).with_for_update()
            )
        ).scalar_one_or_none()
        if case is None:
            raise AppError(ErrorCode.NOT_FOUND, "Review case not found.", status_code=404)
        task = await session.scalar(
            select(ReviewTask).where(ReviewTask.case_id == case_id).with_for_update()
        )
        if task is None:
            raise AppError(ErrorCode.NOT_FOUND, "Review case not found.", status_code=404)
        previous = await session.scalar(
            select(ReviewAction)
            .where(ReviewAction.task_id == task.id)
            .order_by(desc(ReviewAction.created_at))
            .limit(1)
        )
        if task.status is ReviewTaskStatus.RESOLVED:
            if (
                previous is not None
                and previous.action == action
                and previous.reviewer_user_id == reviewer_id
            ):
                return {
                    "case_id": str(case.id),
                    "status": case.status.value,
                    "resolution": task.resolution.value if task.resolution else None,
                    "idempotent": True,
                }
            raise _conflict(
                ErrorCode.REVIEW_TASK_ALREADY_RESOLVED,
                "This review task was resolved by another action.",
            )
        if case.status is not CaseStatus.PENDING_MANUAL_REVIEW:
            raise _conflict(
                ErrorCode.REVIEW_CASE_NOT_ACTIONABLE,
                "This case is no longer awaiting manual review.",
            )
        try:
            origin = ReviewOrigin(case.review_origin or task.origin.value)
        except ValueError:
            origin = task.origin
        session_row = await session.get(VerificationSession, case.session_id)
        if session_row is None:
            raise AppError(ErrorCode.NOT_FOUND, "Review case not found.", status_code=404)
        if (
            action == "request-resubmission"
            and session_row.status is not SessionStatus.LINKED_TO_CASE
        ):
            raise _conflict(
                ErrorCode.REVIEW_CASE_NOT_ACTIONABLE,
                "This verification session is terminal and cannot be resumed.",
            )
        resolution: ReviewResolution
        reason_code: str
        if action == "approve":
            if not await _rescreen_blacklist(session, case):
                await transition_case_status(session, case.id, CaseStatus.REJECTED)
                if session_row.status is SessionStatus.LINKED_TO_CASE:
                    transition_session(session_row, SessionStatus.REJECTED)
                decision = await finalize_decision(
                    session,
                    case_id=case.id,
                    bank_id=bank_id,
                    outcome=DecisionOutcome.REJECTED,
                    reason_codes=[ErrorCode.BLACKLIST_MATCH.value],
                    reviewer_user_id=reviewer_id,
                )
                del decision
                resolution = ReviewResolution.REJECTED
                reason_code = ErrorCode.BLACKLIST_MATCH.value
                action_name = "review_case_rejected"
            else:
                resolution = ReviewResolution.APPROVED
                reason_code = ""
                await _manual_stage_result(session, case, origin=origin, reviewer_id=reviewer_id)
                if origin is ReviewOrigin.ID:
                    active_portrait = await session.scalar(
                        select(Document.id)
                        .where(
                            Document.case_id == case.id,
                            Document.kind == DocumentKind.ID_PORTRAIT,
                            Document.status == DocumentStatus.ACTIVE,
                        )
                        .limit(1)
                    )
                    if active_portrait is None:
                        await transition_case_status(
                            session,
                            case.id,
                            CaseStatus.ID_VERIFICATION_IN_PROGRESS,
                            reviewer_override=True,
                        )
                        from app.modules.client.document_upload import dispatch_id_verification

                        queue_after_commit(
                            session,
                            lambda: dispatch_id_verification(
                                bank_id, case.id, StageType.PORTRAIT_EXTRACTION.value
                            ),
                        )
                    else:
                        await transition_case_status(
                            session,
                            case.id,
                            CaseStatus.ID_VERIFICATION_PASSED,
                            reviewer_override=True,
                        )
                    session_row.expires_at = datetime.now(UTC) + timedelta(
                        seconds=get_settings().review_session_extension_seconds
                    )
                elif origin is ReviewOrigin.BIOMETRIC:
                    await transition_case_status(
                        session,
                        case.id,
                        CaseStatus.BIOMETRIC_VERIFICATION_PASSED,
                        reviewer_override=True,
                    )
                    from app.workers.hooks import enqueue_automated_verification

                    queue_after_commit(
                        session,
                        lambda: enqueue_automated_verification(case.id, bank_id),
                    )
                elif origin is ReviewOrigin.SIGNING:
                    existing = await session.scalar(
                        select(Decision).where(Decision.case_id == case.id)
                    )
                    outcome = (
                        existing.decision if existing is not None else DecisionOutcome.VERIFIED
                    )
                    decision = await finalize_decision(
                        session,
                        case_id=case.id,
                        bank_id=bank_id,
                        outcome=outcome,
                        reason_codes=existing.reason_codes if existing else [],
                        reviewer_user_id=reviewer_id,
                    )
                    if decision.signature is None:
                        await _attempt_signature(session, decision)
                    if outcome is DecisionOutcome.VERIFIED:
                        await transition_case_status(
                            session, case.id, CaseStatus.VERIFIED, reviewer_override=True
                        )
                        if session_row.status is SessionStatus.LINKED_TO_CASE:
                            transition_session(session_row, SessionStatus.COMPLETED)
                    elif outcome is DecisionOutcome.REJECTED:
                        await transition_case_status(session, case.id, CaseStatus.REJECTED)
                        if session_row.status is SessionStatus.LINKED_TO_CASE:
                            transition_session(session_row, SessionStatus.REJECTED)
                    resolution = ReviewResolution.APPROVED
                    reason_code = ""
                else:
                    await finalize_decision(
                        session,
                        case_id=case.id,
                        bank_id=bank_id,
                        outcome=DecisionOutcome.VERIFIED,
                        reviewer_user_id=reviewer_id,
                        breakdown={"source": "manual_review"},
                    )
                    await transition_case_status(
                        session, case.id, CaseStatus.VERIFIED, reviewer_override=True
                    )
                    if session_row.status is SessionStatus.LINKED_TO_CASE:
                        transition_session(session_row, SessionStatus.COMPLETED)
                    resolution = ReviewResolution.APPROVED
                    reason_code = ""
                action_name = "review_case_approved"
        elif action == "reject":
            await transition_case_status(session, case.id, CaseStatus.REJECTED)
            if session_row.status is SessionStatus.LINKED_TO_CASE:
                transition_session(session_row, SessionStatus.REJECTED)
            await finalize_decision(
                session,
                case_id=case.id,
                bank_id=bank_id,
                outcome=DecisionOutcome.REJECTED,
                reason_codes=["MANUAL_REJECTION"],
                reviewer_user_id=reviewer_id,
                breakdown={"source": "manual_review"},
            )
            resolution = ReviewResolution.REJECTED
            reason_code = "MANUAL_REJECTION"
            action_name = "review_case_rejected"
        elif action == "request-resubmission":
            if group not in {"id", "biometric"}:
                raise AppError(
                    ErrorCode.VALIDATION_ERROR, "group must be id or biometric.", status_code=422
                )
            await transition_case_status(
                session,
                case.id,
                CaseStatus.RESUBMISSION_REQUIRED,
                resubmission_group=ResubmissionGroup(group),
            )
            session_row.expires_at = datetime.now(UTC) + timedelta(
                seconds=get_settings().review_session_extension_seconds
            )
            case.id_failure_codes = [] if group == "id" else case.id_failure_codes
            case.biometric_failure_codes = (
                [] if group == "biometric" else case.biometric_failure_codes
            )
            resolution = ReviewResolution.RESUBMISSION_REQUESTED
            reason_code = "REVIEWER_RESUBMISSION_REQUESTED"
            action_name = "review_resubmission_requested"
        else:
            raise AppError(ErrorCode.VALIDATION_ERROR, "Unknown review action.", status_code=422)

        task.status = ReviewTaskStatus.RESOLVED
        task.resolved_at = datetime.now(UTC)
        task.resolved_by = reviewer_id
        task.resolution = resolution
        history = ReviewAction(
            bank_id=bank_id,
            task_id=task.id,
            case_id=case.id,
            reviewer_user_id=reviewer_id,
            action=action,
            outcome=resolution.value,
            reason_code=reason_code,
            justification=justification,
        )
        session.add(history)
        await record(
            session,
            action=action_name,
            target_type="verification_case",
            target_id=case.id,
            bank_id=bank_id,
            actor_type=AuditActorType.USER,
            actor_id=reviewer_id,
            metadata={"review_task_id": str(task.id), "resolution": resolution.value},
        )
        await session.flush()
        return {
            "case_id": str(case.id),
            "status": case.status.value,
            "resolution": resolution.value,
            "required_action": _generic_required_action(case),
            "idempotent": False,
        }


def _generic_required_action(case: VerificationCase) -> str:
    if case.status is CaseStatus.ID_VERIFICATION_PASSED:
        return "START_BIOMETRIC"
    if case.status is CaseStatus.ID_VERIFICATION_IN_PROGRESS:
        return "WAIT"
    if case.status is CaseStatus.RESUBMISSION_REQUIRED:
        return "UPLOAD_NEW_ID_IMAGE" if case.resubmission_group == "id" else "CAPTURE_NEW_SELFIE"
    return "NONE"


async def perform_review_action(
    session: AsyncSession,
    *,
    bank_id: uuid.UUID,
    case_id: uuid.UUID,
    reviewer_id: uuid.UUID,
    action: str,
    justification: str,
    group: str | None = None,
) -> dict[str, Any]:
    """Map optimistic-lock races to the same conflict as a locked task race."""
    try:
        return await _perform_review_action(
            session,
            bank_id=bank_id,
            case_id=case_id,
            reviewer_id=reviewer_id,
            action=action,
            justification=justification,
            group=group,
        )
    except StaleDataError as exc:
        await session.rollback()
        raise _conflict(
            ErrorCode.REVIEW_TASK_ALREADY_RESOLVED,
            "This review task was resolved by another action.",
        ) from exc
