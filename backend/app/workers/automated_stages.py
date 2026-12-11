"""Ordered Step 9 automated checks with deterministic mock external services.

Stage order is completeness -> blacklist -> government -> result. Blacklist is
deliberately screened before the government lookup (deviation from Activity
Diagram 4) so a known bad actor is rejected without querying the registry.

Every non-clean outcome goes to manual review or rejection; no error, timeout,
missing record or ambiguous name ever becomes an auto-approval. Telemetry and
audits carry only stage names, stable codes, field/list/match types and counts.
"""

from __future__ import annotations

import asyncio
from difflib import SequenceMatcher

from sqlalchemy import select

from app.ai.normalization import normalize_digits
from app.core.config import get_settings
from app.core.enums import (
    AIStatus,
    AuditAction,
    AuditActorType,
    DecisionOutcome,
    DecisionSource,
    DocumentKind,
    DocumentStatus,
    StageType,
)
from app.core.errors import AppError, ErrorCode
from app.core.logging import get_logger
from app.db.transaction import queue_after_commit
from app.external.enums import (
    BlacklistMatchType,
    BlacklistResultStatus,
    ExternalErrorKind,
    ExternalService,
    GovResultStatus,
)
from app.external.invoker import invoke_external
from app.external.registry import get_external_registry
from app.external.results import (
    AnyExternalResult,
    AutomatedCheckResult,
    BlacklistResult,
    GovernmentResult,
)
from app.external.scenario_store import get_override
from app.modules.audit.service import record
from app.modules.cases.models import (
    BlacklistStatus,
    CaseStatus,
    Document,
    GovernmentStatus,
    StageResult,
)
from app.modules.client.validation import normalize_name
from app.modules.scoring.defaults import validate_external_thresholds
from app.modules.scoring.models import ScoringConfig
from app.workers.hooks import enqueue_decision
from app.workers.pipeline import Stage, StageContext, StageFn, StageOutcome, StageOutcomeKind

log = get_logger(__name__)

_REQUIRED_FIELDS = ("full_name", "national_id", "date_of_birth", "gender")
_REQUIRED_STAGES = (StageType.ID_RESULT, StageType.BIOMETRIC_RESULT)


def _expected_fields(context: StageContext) -> dict[str, str]:
    """Wrapper-only case fields; never sent to a provider as an argument."""
    case = context.case
    return {
        "national_id": case.national_id,
        "full_name": case.full_name,
        "date_of_birth": case.date_of_birth,
        "gender": case.gender.value,
    }


async def _thresholds(context: StageContext) -> dict[str, object]:
    """Load and validate the bank's Step 9 gates; bad config fails loudly."""
    config = (
        await context.session.execute(
            select(ScoringConfig).where(ScoringConfig.bank_id == context.bank_id)
        )
    ).scalar_one_or_none()
    if config is None or not config.external_thresholds:
        raise AppError(
            ErrorCode.EXTERNAL_THRESHOLDS_INVALID,
            "Automated verification thresholds are missing for this bank.",
            status_code=500,
        )
    return dict(validate_external_thresholds(config.external_thresholds))


async def _scenario(context: StageContext, service: ExternalService) -> str | None:
    """Read the dev-only override for this case and service."""
    return await get_override(
        context.session,
        bank_id=context.bank_id,
        case_id=context.case.id,
        service=service,
    )


def _should_retry(service: ExternalService, result: AnyExternalResult) -> bool:
    """Only transient service failures are retried inside the task."""
    if service is ExternalService.BLACKLIST:
        # A malformed payload is a provider contract failure, not a blip.
        return (
            isinstance(result, BlacklistResult)
            and result.status is BlacklistResultStatus.ERROR
            and result.error_code != ErrorCode.EXTERNAL_INVALID_RESPONSE.value
        )
    if not isinstance(result, GovernmentResult) or result.status is not GovResultStatus.ERROR:
        return False
    if result.error_code == ErrorCode.EXTERNAL_INVALID_RESPONSE:
        # A malformed registry payload is not a transient network failure.
        return False
    return result.error_kind is ExternalErrorKind.TEMPORARY or (
        result.error_code == ErrorCode.EXTERNAL_TIMEOUT
    )


async def _call_service(
    context: StageContext, service: ExternalService, *, operation: str
) -> AnyExternalResult:
    """Call one external service with bounded in-task exponential backoff.

    Retries do not consume any ``RetryStage`` counter: those counters govern
    client resubmissions, not provider availability.
    """
    fn = get_external_registry().method(service, operation)
    settings = get_settings()
    scenario = await _scenario(context, service)
    attempts = 0
    for retry_index in range(settings.external_service_max_retries + 1):
        result = await invoke_external(
            service,
            fn,
            case_id=context.case.id,
            scenario=scenario,
            expected_fields=_expected_fields(context),
            session=context.session,
            operation=operation,
        )
        attempts += 1
        last_attempt = retry_index == settings.external_service_max_retries
        if not _should_retry(service, result) or last_attempt:
            break
        await record(
            context.session,
            action=AuditAction.EXTERNAL_CALL_RETRIED.value,
            target_type="verification_case",
            target_id=context.case.id,
            bank_id=context.bank_id,
            actor_type=AuditActorType.SYSTEM,
            metadata={
                "stage": context.case.automated_current_stage,
                "service": service.value,
                "attempt": attempts,
                "next_attempt": attempts + 1,
                "error_code": result.error_code,
            },
        )
        # The retry event is durable before the backoff. A sleeping stage must
        # never retain the transaction-scoped audit-chain lock.
        await context.session.commit()
        delay = settings.external_retry_backoff_seconds * (2**retry_index)
        log.info(
            "external.retry_scheduled",
            case_id=str(context.case.id),
            service=service.value,
            attempt=attempts,
            delay_seconds=delay,
        )
        await asyncio.sleep(delay)

    telemetry = context.state.setdefault("telemetry", {})
    if isinstance(telemetry, dict):
        telemetry[f"{service.value}_attempts"] = attempts
    return result


async def _audit(
    context: StageContext,
    action: AuditAction,
    *,
    reason_code: str | None = None,
    error_codes: tuple[str, ...] = (),
    details: dict[str, object] | None = None,
) -> None:
    """Write one PII-free named event for a Step 9 outcome."""
    metadata: dict[str, object] = {
        "stage": context.case.automated_current_stage,
        "attempt": context.attempt_number,
    }
    if reason_code is not None:
        metadata["reason_code"] = reason_code
    if error_codes:
        metadata["error_codes"] = list(error_codes)
    if details:
        metadata.update(details)
    await record(
        context.session,
        action=action.value,
        target_type="verification_case",
        target_id=context.case.id,
        bank_id=context.bank_id,
        actor_type=AuditActorType.SYSTEM,
        metadata=metadata,
    )


async def _write_decision(
    context: StageContext,
    *,
    outcome: DecisionOutcome,
    reason_codes: tuple[str, ...],
    stage: StageType,
) -> None:
    """Persist one terminal automated decision, signed when appropriate."""
    from app.modules.decisions.service import create_decision

    telemetry = context.state.get("telemetry", {})
    breakdown: dict[str, object] = {
        "stage": stage.value,
        "attempts": context.attempt_number,
    }
    if isinstance(telemetry, dict):
        for key in ("government_attempts", "blacklist_attempts"):
            if key in telemetry:
                breakdown[key] = telemetry[key]
    await create_decision(
        context.session,
        bank_id=context.bank_id,
        outcome=outcome,
        reason_codes=list(reason_codes),
        breakdown=breakdown,
        case_id=context.case.id,
        source=DecisionSource.AUTOMATED,
    )


def _outcome(
    kind: StageOutcomeKind,
    result: AnyExternalResult,
    *,
    reason_code: str | None = None,
    error_codes: tuple[str, ...] = (),
) -> StageOutcome:
    return StageOutcome(
        kind=kind,
        result=result,
        error_codes=error_codes,
        reason_code=reason_code,
        consume_retry=False,  # external retries are handled inside the task
    )


async def completeness_check_stage(context: StageContext) -> StageOutcome:
    """Require all prior evidence; gaps route to manual review, not resubmission."""
    context.case.automated_current_stage = StageType.COMPLETENESS_CHECK.value
    missing: list[str] = [
        field
        for field in _REQUIRED_FIELDS
        if not str(getattr(context.case, field, "") or "").strip()
    ]
    ocr = context.case.ocr_data
    if not isinstance(ocr, dict) or not ocr:
        missing.append("ocr_data")
    portrait = await context.session.scalar(
        select(Document.id).where(
            Document.case_id == context.case.id,
            Document.kind == DocumentKind.ID_PORTRAIT,
            Document.status == DocumentStatus.ACTIVE,
        )
    )
    if portrait is None:
        missing.append("id_portrait")
    passed_stages = set(
        (
            await context.session.execute(
                select(StageResult.stage).where(
                    StageResult.case_id == context.case.id,
                    StageResult.status == AIStatus.PASS,
                )
            )
        )
        .scalars()
        .all()
    )
    for stage in _REQUIRED_STAGES:
        if stage not in passed_stages:
            missing.append(stage.value)

    telemetry = context.state.setdefault("telemetry", {})
    if isinstance(telemetry, dict):
        telemetry["missing_checks"] = missing
    if missing:
        await _write_decision(
            context,
            outcome=DecisionOutcome.PENDING_MANUAL_REVIEW,
            reason_codes=(ErrorCode.INCOMPLETE_VERIFICATION.value,),
            stage=StageType.COMPLETENESS_CHECK,
        )
        return _outcome(
            StageOutcomeKind.MANUAL_REVIEW,
            AutomatedCheckResult(status=AIStatus.FAIL, checks=missing),
            reason_code=ErrorCode.INCOMPLETE_VERIFICATION.value,
            error_codes=(ErrorCode.INCOMPLETE_VERIFICATION.value,),
        )
    return _outcome(
        StageOutcomeKind.PASSED,
        AutomatedCheckResult(status=AIStatus.PASS, checks=["complete"]),
    )


async def blacklist_screening_stage(context: StageContext) -> StageOutcome:
    """Reject exact ID hits; name-only hits follow the bank's configured action."""
    context.case.automated_current_stage = StageType.BLACKLIST_SCREENING.value
    thresholds = await _thresholds(context)  # fail loudly on invalid config
    result = await _call_service(context, ExternalService.BLACKLIST, operation="screen")
    if not isinstance(result, BlacklistResult):
        msg = "Blacklist provider returned an invalid result type."
        raise RuntimeError(msg)

    telemetry = context.state.setdefault("telemetry", {})
    if isinstance(telemetry, dict):
        telemetry["list_types"] = sorted({item.list_type.value for item in result.matches})
        telemetry["match_types"] = sorted({item.match_type.value for item in result.matches})

    if result.status is BlacklistResultStatus.ERROR:
        context.case.blacklist_status = BlacklistStatus.UNAVAILABLE.value
        await _audit(
            context,
            AuditAction.BLACKLIST_UNAVAILABLE,
            reason_code=ErrorCode.BLACKLIST_UNAVAILABLE.value,
            error_codes=(result.error_code or ErrorCode.EXTERNAL_ERROR.value,),
        )
        await _write_decision(
            context,
            outcome=DecisionOutcome.PENDING_MANUAL_REVIEW,
            reason_codes=(ErrorCode.BLACKLIST_UNAVAILABLE.value,),
            stage=StageType.BLACKLIST_SCREENING,
        )
        return _outcome(
            StageOutcomeKind.MANUAL_REVIEW,
            result,
            reason_code=ErrorCode.BLACKLIST_UNAVAILABLE.value,
            error_codes=(ErrorCode.BLACKLIST_UNAVAILABLE.value,),
        )

    if result.status is BlacklistResultStatus.MATCH:
        context.case.blacklist_status = BlacklistStatus.MATCH.value
        types = {item.match_type for item in result.matches}
        exact_id = BlacklistMatchType.ID_EXACT in types
        name_only_action = str(thresholds["blacklist_name_only_action"])
        if exact_id or name_only_action == "reject":
            await _audit(
                context, AuditAction.BLACKLIST_MATCH, reason_code=ErrorCode.BLACKLIST_MATCH.value
            )
            await _write_decision(
                context,
                outcome=DecisionOutcome.REJECTED,
                reason_codes=(ErrorCode.BLACKLIST_MATCH.value,),
                stage=StageType.BLACKLIST_SCREENING,
            )
            return _outcome(
                StageOutcomeKind.REJECTED,
                result,
                reason_code=ErrorCode.BLACKLIST_MATCH.value,
                error_codes=(ErrorCode.BLACKLIST_MATCH.value,),
            )
        await _audit(
            context,
            AuditAction.BLACKLIST_MATCH,
            reason_code=ErrorCode.BLACKLIST_NAME_ONLY_REVIEW.value,
        )
        await _write_decision(
            context,
            outcome=DecisionOutcome.PENDING_MANUAL_REVIEW,
            reason_codes=(ErrorCode.BLACKLIST_NAME_ONLY_REVIEW.value,),
            stage=StageType.BLACKLIST_SCREENING,
        )
        return _outcome(
            StageOutcomeKind.MANUAL_REVIEW,
            result,
            reason_code=ErrorCode.BLACKLIST_NAME_ONLY_REVIEW.value,
            error_codes=(ErrorCode.BLACKLIST_NAME_ONLY_REVIEW.value,),
        )

    context.case.blacklist_status = BlacklistStatus.CLEAR.value
    await _audit(context, AuditAction.BLACKLIST_SCREENED_CLEAR)
    return _outcome(StageOutcomeKind.PASSED, result)


async def government_check_stage(context: StageContext) -> StageOutcome:
    """Compare the three registry fields; ambiguity or failure means review."""
    context.case.automated_current_stage = StageType.GOVERNMENT_CHECK.value
    thresholds = await _thresholds(context)  # fail loudly on invalid config
    result = await _call_service(context, ExternalService.GOVERNMENT, operation="lookup")
    if not isinstance(result, GovernmentResult):
        msg = "Government provider returned an invalid result type."
        raise RuntimeError(msg)

    telemetry = context.state.setdefault("telemetry", {})
    if isinstance(telemetry, dict):
        telemetry["registry_status"] = result.status.value

    if result.status is GovResultStatus.ERROR:
        permanent = (
            result.error_code == ErrorCode.EXTERNAL_INVALID_RESPONSE
            or result.error_kind is ExternalErrorKind.PERMANENT
        )
        reason = (
            ErrorCode.GOV_VERIFICATION_FAILED.value
            if permanent
            else ErrorCode.GOV_UNAVAILABLE.value
        )
        context.case.government_status = (
            GovernmentStatus.FAILED.value if permanent else GovernmentStatus.UNAVAILABLE.value
        )
        action = (
            AuditAction.GOVERNMENT_VERIFICATION_FAILED
            if permanent
            else AuditAction.GOVERNMENT_UNAVAILABLE
        )
        await _audit(
            context,
            action,
            reason_code=reason,
            error_codes=(result.error_code or ErrorCode.EXTERNAL_ERROR.value,),
        )
        await _write_decision(
            context,
            outcome=DecisionOutcome.PENDING_MANUAL_REVIEW,
            reason_codes=(reason,),
            stage=StageType.GOVERNMENT_CHECK,
        )
        return _outcome(
            StageOutcomeKind.MANUAL_REVIEW,
            result,
            reason_code=reason,
            error_codes=(reason,),
        )

    if result.status is GovResultStatus.NOT_FOUND:
        context.case.government_status = GovernmentStatus.NOT_FOUND.value
        await _audit(
            context,
            AuditAction.GOVERNMENT_RECORD_NOT_FOUND,
            reason_code=ErrorCode.GOV_RECORD_NOT_FOUND.value,
        )
        await _write_decision(
            context,
            outcome=DecisionOutcome.PENDING_MANUAL_REVIEW,
            reason_codes=(ErrorCode.GOV_RECORD_NOT_FOUND.value,),
            stage=StageType.GOVERNMENT_CHECK,
        )
        return _outcome(
            StageOutcomeKind.MANUAL_REVIEW,
            result,
            reason_code=ErrorCode.GOV_RECORD_NOT_FOUND.value,
            error_codes=(ErrorCode.GOV_RECORD_NOT_FOUND.value,),
        )

    expected = _expected_fields(context)
    minimum = float(str(thresholds["gov_name_similarity_min"]))
    similarity = SequenceMatcher(
        None,
        normalize_name(expected["full_name"]),
        normalize_name(result.registered_full_name or ""),
    ).ratio()
    if isinstance(telemetry, dict):
        telemetry["name_similarity"] = round(similarity, 4)
    mismatched: list[str] = []
    if similarity < minimum:
        mismatched.append("full_name")
    if normalize_digits(expected["date_of_birth"]) != normalize_digits(result.date_of_birth or ""):
        mismatched.append("date_of_birth")
    if expected["gender"] != (result.gender.value if result.gender else ""):
        mismatched.append("gender")

    if mismatched:
        context.state["mismatched_fields"] = mismatched
        context.case.government_status = GovernmentStatus.MISMATCH.value
        await _audit(
            context,
            AuditAction.GOVERNMENT_IDENTITY_MISMATCH,
            reason_code=ErrorCode.GOV_IDENTITY_MISMATCH.value,
            error_codes=(ErrorCode.GOV_IDENTITY_MISMATCH.value,),
            details={"mismatched_fields": mismatched},
        )
        await _write_decision(
            context,
            outcome=DecisionOutcome.PENDING_MANUAL_REVIEW,
            reason_codes=(ErrorCode.GOV_IDENTITY_MISMATCH.value,),
            stage=StageType.GOVERNMENT_CHECK,
        )
        return _outcome(
            StageOutcomeKind.MANUAL_REVIEW,
            result,
            reason_code=ErrorCode.GOV_IDENTITY_MISMATCH.value,
            error_codes=(ErrorCode.GOV_IDENTITY_MISMATCH.value,),
        )

    context.case.government_status = GovernmentStatus.MATCH.value
    await _audit(context, AuditAction.GOVERNMENT_CHECK_PASSED)
    return _outcome(StageOutcomeKind.PASSED, result)


async def automated_checks_result_stage(context: StageContext) -> StageOutcome:
    """Mark the checks complete and hand finalisation to the Step 10 decision hook."""
    context.case.automated_current_stage = StageType.AUTOMATED_CHECKS_RESULT.value
    queue_after_commit(context.session, lambda: enqueue_decision(context.case.id))
    return _outcome(
        StageOutcomeKind.PASSED,
        AutomatedCheckResult(status=AIStatus.PASS, checks=["all_checks_passed"]),
    )


def _stage(
    name: StageType,
    run: StageFn,
    *,
    passed_status: CaseStatus | None = None,
) -> Stage:
    """Build a Step 9 stage with the shared fail-safe routing."""
    return Stage(
        name=name,
        component=None,  # external services are not AI components
        allowed_entry_status=CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS,
        run=run,
        passed_status=passed_status,
        retry_status=None,
        retry_stage=None,
        manual_review_status=CaseStatus.PENDING_MANUAL_REVIEW,
        rejected_status=CaseStatus.REJECTED,
        automated_stage=True,
    )


AUTOMATED_VERIFICATION_STAGES: tuple[Stage, ...] = (
    _stage(StageType.COMPLETENESS_CHECK, completeness_check_stage),
    _stage(StageType.BLACKLIST_SCREENING, blacklist_screening_stage),
    _stage(StageType.GOVERNMENT_CHECK, government_check_stage),
    _stage(
        StageType.AUTOMATED_CHECKS_RESULT,
        automated_checks_result_stage,
        passed_status=CaseStatus.AUTOMATED_CHECKS_PASSED,
    ),
)
