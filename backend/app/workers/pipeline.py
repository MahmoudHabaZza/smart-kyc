"""Framework for ordered, auditable, fail-safe AI stages."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextvars import Token
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.context import MockContext, reset_mock_context, set_mock_context
from app.ai.results import AIComponent, AiResult, error_result
from app.ai.scenario_store import ALL_COMPONENTS, get_override
from app.ai.scenarios import parse_scenario
from app.core.config import get_settings
from app.core.enums import (
    AIStatus,
    AuditAction,
    AuditActorType,
    DecisionOutcome,
    DecisionSource,
    RetryStage,
    StageType,
)
from app.core.errors import AppError, ErrorCode
from app.core.logging import get_logger
from app.db.transaction import queue_after_commit
from app.external.results import AnyExternalResult
from app.modules.audit.service import record
from app.modules.cases.models import CaseStatus, ResubmissionGroup, StageResult, VerificationCase
from app.modules.cases.service import (
    attempts_for,
    case_tenant_scope,
    record_stage_result,
    register_failure,
    transition_case_status,
)
from app.storage.service import EncryptedFileStore
from app.workers.hooks import enqueue_automated_verification

log = get_logger(__name__)

AI_PROCESSING_FAILURE = "AI_PROCESSING_FAILURE"
FAIL_SAFE_STATUS = CaseStatus.PENDING_MANUAL_REVIEW
_TERMINAL_STATUSES = frozenset({CaseStatus.VERIFIED, CaseStatus.REJECTED})
_BIOMETRIC_STAGE_TYPES = frozenset(
    {
        StageType.SELFIE_QUALITY,
        StageType.LIVENESS,
        StageType.FACE_MATCH,
        StageType.BIOMETRIC_RESULT,
    }
)
_AUTOMATED_STAGE_TYPES = frozenset(
    {
        StageType.COMPLETENESS_CHECK,
        StageType.BLACKLIST_SCREENING,
        StageType.GOVERNMENT_CHECK,
        StageType.AUTOMATED_CHECKS_RESULT,
    }
)

# Stage-specific audit events for Steps 7 and 8. Step 6's generic events are
# still emitted so existing consumers and tests remain valid; only registered
# stages emit these additional events.
_STAGE_AUDIT_ACTIONS: dict[StageType, tuple[AuditAction, AuditAction]] = {
    StageType.IMAGE_QUALITY: (
        AuditAction.IMAGE_QUALITY_PASSED,
        AuditAction.IMAGE_QUALITY_FAILED,
    ),
    StageType.OCR_EXTRACTION: (AuditAction.OCR_PASSED, AuditAction.OCR_FAILED),
    StageType.DATA_COMPARISON: (
        AuditAction.DATA_COMPARISON_PASSED,
        AuditAction.DATA_COMPARISON_MISMATCH,
    ),
    StageType.FORGERY_DETECTION: (
        AuditAction.FORGERY_CHECK_PASSED,
        AuditAction.FORGERY_CHECK_SUSPICIOUS,
    ),
    StageType.PORTRAIT_EXTRACTION: (
        AuditAction.PORTRAIT_EXTRACTED,
        AuditAction.PORTRAIT_NOT_FOUND,
    ),
    StageType.ID_RESULT: (
        AuditAction.ID_VERIFICATION_PASSED,
        AuditAction.ID_VERIFICATION_MANUAL_REVIEW,
    ),
    StageType.SELFIE_QUALITY: (
        AuditAction.SELFIE_QUALITY_PASSED,
        AuditAction.SELFIE_QUALITY_FAILED,
    ),
    StageType.LIVENESS: (AuditAction.LIVENESS_PASSED, AuditAction.LIVENESS_FAILED),
    StageType.FACE_MATCH: (AuditAction.FACE_MATCH_PASSED, AuditAction.FACE_MATCH_FAILED),
    StageType.BIOMETRIC_RESULT: (
        AuditAction.BIOMETRIC_RESULT_PASSED,
        AuditAction.BIOMETRIC_RESULT_FAILED,
    ),
    StageType.COMPLETENESS_CHECK: (
        AuditAction.COMPLETENESS_PASSED,
        AuditAction.COMPLETENESS_INCOMPLETE,
    ),
    StageType.BLACKLIST_SCREENING: (
        AuditAction.BLACKLIST_SCREENED_CLEAR,
        AuditAction.BLACKLIST_UNAVAILABLE,
    ),
    StageType.GOVERNMENT_CHECK: (
        AuditAction.GOVERNMENT_CHECK_PASSED,
        AuditAction.GOVERNMENT_VERIFICATION_FAILED,
    ),
    StageType.AUTOMATED_CHECKS_RESULT: (
        AuditAction.AUTOMATED_CHECKS_PASSED,
        AuditAction.AUTOMATED_VERIFICATION_MANUAL_REVIEW,
    ),
}


class InfrastructureError(Exception):
    """A DB/Redis/storage failure eligible for Celery retry with backoff."""

    def __init__(
        self,
        message: str = "infrastructure failure",
        *,
        stage: StageType | None = None,
        component: AIComponent | None = None,
    ) -> None:
        super().__init__(message)
        self.stage = stage
        self.component = component


class StageOutcomeKind(StrEnum):
    PASSED = "passed"
    RETRY_REQUIRED = "retry_required"
    MANUAL_REVIEW = "manual_review"
    REJECTED = "rejected"
    FAILED_INFRA = "failed_infra"


@dataclass(frozen=True)
class StageOutcome:
    """Result of one stage plus the state-machine action it requests."""

    kind: StageOutcomeKind
    result: AiResult | AnyExternalResult
    error_codes: tuple[str, ...] = ()
    reason_code: str | None = None
    # A stage may own its retry counter (data comparison does) and opt out of
    # the generic increment to avoid double-counting one failure.
    consume_retry: bool = True


@dataclass(frozen=True)
class StageContext:
    """Internal context passed to a stage; never handed to an AI provider."""

    case: VerificationCase
    bank_id: uuid.UUID
    attempt_number: int
    session: AsyncSession
    store: EncryptedFileStore | None = None
    # Per-run scratch space for non-PII stage hand-offs (for example the OCR
    # snapshot consumed by data comparison). Never logged or persisted directly.
    state: dict[str, Any] = field(default_factory=dict)


StageFn = Callable[[StageContext], Awaitable[StageOutcome]]


@dataclass(frozen=True)
class Stage:
    """One registered pipeline step."""

    name: StageType
    component: AIComponent | None
    allowed_entry_status: CaseStatus
    run: StageFn
    passed_status: CaseStatus | None = None
    retry_status: CaseStatus | None = None
    retry_stage: RetryStage | None = None
    manual_review_status: CaseStatus = FAIL_SAFE_STATUS
    rejected_status: CaseStatus = CaseStatus.REJECTED
    # Step 7 stages emit the named ID audit events; generic Step 6 stages do
    # not, so existing consumers see an unchanged event stream.
    id_stage: bool = False
    # Step 8 stages own ``biometric_*`` progress fields and the BIOMETRIC
    # resubmission group; ID stages keep their existing behaviour.
    biometric_stage: bool = False
    # Step 9 stages own ``automated_*`` progress fields and emit named events.
    automated_stage: bool = False


@dataclass(frozen=True)
class PipelineSummary:
    case_id: uuid.UUID
    final_status: CaseStatus
    stages_executed: int


def _expected_fields(case: VerificationCase) -> Mapping[str, str]:
    """Case data for the mock OCR only; never enters a provider signature."""
    return {
        "national_id": case.national_id,
        "full_name": case.full_name,
        "date_of_birth": case.date_of_birth,
        "gender": case.gender.value,
        "address": case.address,
    }


def _json_indicators(result: AiResult | AnyExternalResult) -> dict[str, Any]:
    """Return JSON-safe indicator values for ``stage_results.indicators``."""
    payload = result.model_dump(mode="json").get("indicators")
    return payload if isinstance(payload, dict) else {}


def _result_status(result: AiResult | AnyExternalResult) -> AIStatus:
    """Map any service result onto the shared telemetry status."""
    if isinstance(result, AiResult):
        return result.status
    status = getattr(result, "status", None)
    if isinstance(status, AIStatus):
        return status
    value = getattr(status, "value", status)
    if value in {"found", "clear"}:
        return AIStatus.PASS
    if value == "match":
        return AIStatus.FAIL
    if value in {"not_found", "mismatch"}:
        return AIStatus.REVIEW
    return AIStatus.ERROR


def _result_score(outcome: StageOutcome) -> float:
    """A bounded placeholder score; Step 10 owns the real weighted engine."""
    if isinstance(outcome.result, AiResult):
        return outcome.result.score
    return 1.0 if outcome.kind is StageOutcomeKind.PASSED else 0.0


async def _transition(
    session: AsyncSession,
    case: VerificationCase,
    target: CaseStatus,
    *,
    resubmission_group: ResubmissionGroup | None = None,
) -> CaseStatus:
    """Apply a row-locked transition unless the case is already terminal."""
    if target is case.status or case.status in _TERMINAL_STATUSES:
        return case.status
    updated = await transition_case_status(
        session, case.id, target, resubmission_group=resubmission_group
    )
    case.status = updated.status
    return updated.status


async def _write_fail_safe(
    session: AsyncSession,
    *,
    case: VerificationCase,
    bank_id: uuid.UUID,
    stage: StageType,
    component: AIComponent | None,
    attempt_number: int,
    error_code: str,
    audit_action: AuditAction = AuditAction.AI_STAGE_FAILED,
    biometric: bool = False,
    automated: bool = False,
) -> CaseStatus:
    """Persist an ERROR stage result and move the case to manual review."""
    resolved_component = component or AIComponent.IMAGE_QUALITY
    synthetic = error_result(
        resolved_component,
        provider_name="pipeline",
        provider_version="1.0.0",
        duration_ms=0.0,
        error_code=error_code,
    )
    indicators = _json_indicators(synthetic)
    indicators["outcome.kind"] = StageOutcomeKind.MANUAL_REVIEW.value
    indicators["outcome.reason_code"] = AI_PROCESSING_FAILURE

    await record_stage_result(
        session,
        case,
        stage,
        score=synthetic.score,
        status=AIStatus.ERROR,
        indicators=indicators,
        provider_name=synthetic.provider_name,
        provider_version=synthetic.provider_version,
        duration_ms=0.0,
        error_code=error_code,
        attempt_number=attempt_number,
    )
    await record(
        session,
        action=audit_action.value,
        target_type="verification_case",
        target_id=case.id,
        bank_id=bank_id,
        actor_type=AuditActorType.SYSTEM,
        metadata={
            "stage": stage.value,
            "attempt": attempt_number,
            "status": AIStatus.ERROR.value,
            "provider": synthetic.provider_name,
            "reason_code": AI_PROCESSING_FAILURE,
            "error_code": error_code,
        },
    )
    # Audit and stage-result writes have flushed already; changing progress now
    # keeps the optimistic-lock bump in the status transition below.
    if automated:
        case.automated_current_stage = stage.value
        case.automated_failure_codes = [AI_PROCESSING_FAILURE]
    elif biometric:
        case.biometric_current_stage = stage.value
        case.biometric_failure_codes = [AI_PROCESSING_FAILURE]
    else:
        case.id_current_stage = stage.value
        case.id_failure_codes = [error_code]
        case.id_mismatched_fields = []
    return await _transition(session, case, FAIL_SAFE_STATUS)


class PipelineRunner:
    """Execute registered stages, persist telemetry and apply transitions."""

    def __init__(
        self, stages: Sequence[Stage] = (), *, store: EncryptedFileStore | None = None
    ) -> None:
        self._stages = tuple(stages)
        self._store = store

    async def run(
        self,
        session: AsyncSession,
        *,
        bank_id: uuid.UUID,
        case_id: uuid.UUID,
        start_from: StageType | None = None,
    ) -> PipelineSummary:
        """Run registered stages in order, optionally resuming at one stage.

        ``start_from`` skips earlier stages entirely: their providers are not
        called, their results are not written, and their retry counters are not
        touched. It is used by personal-data correction to re-run only
        ``data_comparison`` against the preserved OCR snapshot.
        """
        async with case_tenant_scope(session, bank_id, case_id) as case:
            executed = 0
            final_status = case.status
            state: dict[str, Any] = {}

            if not self._stages:
                if case.status is CaseStatus.ID_VERIFICATION_IN_PROGRESS:
                    await self._audit_noop(session, case, bank_id, "no_registered_stages")
                return PipelineSummary(
                    case_id=case_id, final_status=final_status, stages_executed=0
                )

            stages = self._stages
            if start_from is not None:
                indexes = [index for index, stage in enumerate(stages) if stage.name is start_from]
                if not indexes:
                    raise InfrastructureError(
                        f"Stage {start_from.value} is not registered in this pipeline",
                        stage=start_from,
                    )
                stages = stages[indexes[0] :]

            for stage in stages:
                if case.status is not stage.allowed_entry_status:
                    # Duplicate delivery / stale task: no stage writes.
                    await self._audit_noop(session, case, bank_id, "status_guard")
                    break

                retry_stage = stage.retry_stage or RetryStage.FILE_UPLOAD
                attempt_number = await attempts_for(session, case, retry_stage) + 1
                if stage.automated_stage:
                    # Idempotent safe redelivery: an already PASSED automated
                    # stage for this attempt is not called a second time. This
                    # never skips a non-passing stage or advances the case on
                    # its own; ``status_guard`` still handles stale deliveries.
                    already_passed = await session.scalar(
                        select(StageResult.id).where(
                            StageResult.case_id == case_id,
                            StageResult.stage == stage.name,
                            StageResult.attempt_number == attempt_number,
                            StageResult.status == AIStatus.PASS,
                        )
                    )
                    if already_passed is not None:
                        await self._audit_noop(session, case, bank_id, "stage_already_passed")
                        continue
                scenario = await get_override(
                    session,
                    bank_id=bank_id,
                    case_id=case_id,
                    component=stage.component.value if stage.component else ALL_COMPONENTS,
                )
                default_scenario = parse_scenario(get_settings().ai_default_mock_scenario)
                scenario_token: Token[MockContext | None] = set_mock_context(
                    MockContext(
                        scenario=scenario or default_scenario,
                        # Biometric providers never receive PII, not even as
                        # wrapper-only OCR expectations.
                        expected_fields=None if stage.biometric_stage else _expected_fields(case),
                    )
                )
                try:
                    final_status = await self._run_stage(
                        session,
                        case=case,
                        bank_id=bank_id,
                        stage=stage,
                        attempt_number=attempt_number,
                        retry_stage=retry_stage,
                        state=state,
                    )
                    # Stage result, transition and audit rows are one bounded
                    # transaction. Do not retain the global chain lock while
                    # moving on to another stage.
                    await session.commit()
                    executed += 1
                finally:
                    reset_mock_context(scenario_token)

                if final_status in {
                    FAIL_SAFE_STATUS,
                    CaseStatus.REJECTED,
                    CaseStatus.RESUBMISSION_REQUIRED,
                }:
                    break

            return PipelineSummary(
                case_id=case_id, final_status=final_status, stages_executed=executed
            )

    async def _run_stage(
        self,
        session: AsyncSession,
        *,
        case: VerificationCase,
        bank_id: uuid.UUID,
        stage: Stage,
        attempt_number: int,
        retry_stage: RetryStage,
        state: dict[str, Any],
    ) -> CaseStatus:
        if stage.id_stage:
            await self._audit_case(
                session,
                action=AuditAction.ID_STAGE_STARTED,
                case=case,
                bank_id=bank_id,
                stage=stage.name,
                attempt_number=attempt_number,
            )
        if stage.biometric_stage:
            await self._audit_case(
                session,
                action=AuditAction.BIOMETRIC_STAGE_STARTED,
                case=case,
                bank_id=bank_id,
                stage=stage.name,
                attempt_number=attempt_number,
            )
        await self._audit_stage(
            session,
            action=AuditAction.AI_STAGE_STARTED,
            case=case,
            bank_id=bank_id,
            stage=stage,
            attempt_number=attempt_number,
        )
        # Provider calls can involve remote I/O or retries. Commit all start
        # events before entering that work so the audit lock is not held over it.
        await session.commit()
        try:
            outcome = await stage.run(
                StageContext(
                    case=case,
                    bank_id=bank_id,
                    attempt_number=attempt_number,
                    session=session,
                    store=self._store,
                    state=state,
                )
            )
            result_component = getattr(outcome.result, "component", None)
            if stage.component is not None and result_component is not stage.component:
                msg = "Stage result component does not match the registered stage."
                raise ValueError(msg)
        except InfrastructureError as exc:
            exc.stage = exc.stage or stage.name
            exc.component = exc.component or stage.component or AIComponent.IMAGE_QUALITY
            await session.rollback()
            raise
        except AppError:
            # A misconfigured bank must fail loudly, never be swallowed by the
            # fail-safe path and silently treated as a provider problem.
            await session.rollback()
            raise
        except Exception as exc:
            log.exception(
                "ai.pipeline.stage_crash",
                case_id=str(case.id),
                stage=stage.name.value,
                exception_type=type(exc).__name__,
            )
            return await self._fail_safe(
                session,
                case=case,
                bank_id=bank_id,
                stage=stage,
                attempt_number=attempt_number,
            )

        indicators = _json_indicators(outcome.result)
        # Stage functions may attach PII-free counters/types for telemetry.
        telemetry = state.pop("telemetry", None)
        if isinstance(telemetry, dict):
            indicators.update(telemetry)
        indicators["outcome.kind"] = outcome.kind.value
        if outcome.reason_code is not None:
            indicators["outcome.reason_code"] = outcome.reason_code
        if outcome.error_codes:
            indicators["outcome.error_codes"] = list(outcome.error_codes)
        await record_stage_result(
            session,
            case,
            stage.name,
            score=_result_score(outcome),
            status=_result_status(outcome.result),
            indicators=indicators,
            provider_name=outcome.result.provider_name,
            provider_version=outcome.result.provider_version,
            duration_ms=outcome.result.duration_ms,
            error_code=outcome.result.error_code,
            attempt_number=attempt_number,
        )

        exhausted = False
        if outcome.kind is StageOutcomeKind.RETRY_REQUIRED and outcome.consume_retry:
            exhausted = await register_failure(session, case, retry_stage)

        if outcome.kind is StageOutcomeKind.PASSED:
            failure_codes: list[str] = []
            mismatched_fields: list[str] = []
        else:
            codes = list(outcome.error_codes)
            if not codes and outcome.reason_code is not None:
                codes = [outcome.reason_code]
            if not codes:
                codes = [AI_PROCESSING_FAILURE]
            failure_codes = list(dict.fromkeys(codes))
            candidate_fields = state.get("mismatched_fields", [])
            mismatched_fields = list(candidate_fields) if isinstance(candidate_fields, list) else []
            state.pop("mismatched_fields", None)

        if outcome.kind is StageOutcomeKind.PASSED:
            target = stage.passed_status
            action = AuditAction.AI_STAGE_COMPLETED
        elif outcome.kind is StageOutcomeKind.RETRY_REQUIRED:
            target = (
                stage.rejected_status
                if exhausted
                else (stage.retry_status or CaseStatus.RESUBMISSION_REQUIRED)
            )
            action = AuditAction.AI_STAGE_FAILED
        elif outcome.kind is StageOutcomeKind.MANUAL_REVIEW:
            target = stage.manual_review_status
            action = AuditAction.AI_STAGE_FAILED
        elif outcome.kind is StageOutcomeKind.REJECTED:
            target = stage.rejected_status
            action = AuditAction.AI_STAGE_FAILED
        else:
            raise InfrastructureError(
                f"Infrastructure failure in stage {stage.name.value}",
                stage=stage.name,
                component=stage.component,
            )

        await self._audit_stage(
            session,
            action=action,
            case=case,
            bank_id=bank_id,
            stage=stage,
            attempt_number=attempt_number,
            outcome=outcome,
        )

        named_events = stage.id_stage or stage.biometric_stage or stage.automated_stage
        if named_events:
            pass_action, fail_action = _STAGE_AUDIT_ACTIONS[stage.name]
            await self._audit_case(
                session,
                action=pass_action if outcome.kind is StageOutcomeKind.PASSED else fail_action,
                case=case,
                bank_id=bank_id,
                stage=stage.name,
                attempt_number=attempt_number,
                failure_codes=failure_codes,
                mismatched_fields=mismatched_fields,
            )

        # Every audit append flushes. Writing progress last keeps the status
        # transition as the single optimistic-lock version bump for this stage.
        if stage.automated_stage:
            case.automated_current_stage = stage.name.value
            case.automated_failure_codes = failure_codes
        elif stage.biometric_stage:
            case.biometric_current_stage = stage.name.value
            case.biometric_failure_codes = failure_codes
        else:
            case.id_current_stage = stage.name.value
            case.id_failure_codes = failure_codes
            case.id_mismatched_fields = mismatched_fields

        if target is None:
            # A non-passing stage must always stop the ordered pipeline.
            if outcome.kind is not StageOutcomeKind.PASSED:
                return await _transition(session, case, FAIL_SAFE_STATUS)
            await session.flush()
            return case.status
        group = (
            ResubmissionGroup.BIOMETRIC
            if stage.biometric_stage and target is CaseStatus.RESUBMISSION_REQUIRED
            else None
        )
        final_status = await _transition(session, case, target, resubmission_group=group)
        if named_events and final_status in {
            CaseStatus.RESUBMISSION_REQUIRED,
            CaseStatus.PENDING_MANUAL_REVIEW,
            CaseStatus.REJECTED,
        }:
            if stage.automated_stage:
                routing_action = (
                    AuditAction.AUTOMATED_VERIFICATION_REJECTED
                    if final_status is CaseStatus.REJECTED
                    else AuditAction.AUTOMATED_VERIFICATION_MANUAL_REVIEW
                )
            elif stage.biometric_stage:
                routing_action = (
                    AuditAction.BIOMETRIC_VERIFICATION_RESUBMISSION_REQUIRED
                    if final_status is CaseStatus.RESUBMISSION_REQUIRED
                    else AuditAction.BIOMETRIC_VERIFICATION_MANUAL_REVIEW
                )
            else:
                routing_action = (
                    AuditAction.ID_VERIFICATION_RESUBMISSION_REQUIRED
                    if final_status is CaseStatus.RESUBMISSION_REQUIRED
                    else AuditAction.ID_VERIFICATION_MANUAL_REVIEW
                )
            await self._audit_case(
                session,
                action=routing_action,
                case=case,
                bank_id=bank_id,
                stage=stage.name,
                attempt_number=attempt_number,
                failure_codes=failure_codes,
                mismatched_fields=mismatched_fields,
            )
        if stage.biometric_stage and outcome.kind is StageOutcomeKind.RETRY_REQUIRED and exhausted:
            await self._record_biometric_rejection(
                session,
                case=case,
                bank_id=bank_id,
                stage=stage.name,
                attempt_number=attempt_number,
                failure_codes=failure_codes,
            )
        if (
            stage.biometric_stage
            and stage.name is StageType.BIOMETRIC_RESULT
            and final_status is CaseStatus.BIOMETRIC_VERIFICATION_PASSED
        ):
            await self._audit_case(
                session,
                action=AuditAction.BIOMETRIC_VERIFICATION_PASSED,
                case=case,
                bank_id=bank_id,
                stage=stage.name,
                attempt_number=attempt_number,
                failure_codes=failure_codes,
                mismatched_fields=mismatched_fields,
            )
            # Step 9 owns the hand-off: move to the automated progress status
            # in the same transaction, then dispatch only after it commits.
            final_status = await _transition(
                session, case, CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS
            )
            case.automated_current_stage = StageType.COMPLETENESS_CHECK.value
            await session.flush()
            queue_after_commit(session, lambda: enqueue_automated_verification(case.id, bank_id))
            await self._audit_case(
                session,
                action=AuditAction.BIOMETRIC_AUTOMATED_HANDOFF,
                case=case,
                bank_id=bank_id,
                stage=stage.name,
                attempt_number=attempt_number,
            )
        return final_status

    @staticmethod
    async def _record_biometric_rejection(
        session: AsyncSession,
        *,
        case: VerificationCase,
        bank_id: uuid.UUID,
        stage: StageType,
        attempt_number: int,
        failure_codes: Sequence[str],
    ) -> None:
        """Write and sign the Decision for an exhausted biometric retry stage."""
        from app.modules.decisions.service import create_decision

        await create_decision(
            session,
            bank_id=bank_id,
            outcome=DecisionOutcome.REJECTED,
            reason_codes=[ErrorCode.RETRY_LIMIT_EXCEEDED.value, *failure_codes],
            breakdown={"stage": stage.value, "attempts": attempt_number},
            case_id=case.id,
            source=DecisionSource.AUTOMATED,
        )
        await PipelineRunner._audit_case(
            session,
            action=AuditAction.RETRY_LIMIT_EXCEEDED,
            case=case,
            bank_id=bank_id,
            stage=stage,
            attempt_number=attempt_number,
            failure_codes=failure_codes,
        )

    async def _fail_safe(
        self,
        session: AsyncSession,
        *,
        case: VerificationCase,
        bank_id: uuid.UUID,
        stage: Stage,
        attempt_number: int,
    ) -> CaseStatus:
        """Never auto-approve: a crashed stage goes to manual review."""
        try:
            return await _write_fail_safe(
                session,
                case=case,
                bank_id=bank_id,
                stage=stage.name,
                component=stage.component or AIComponent.IMAGE_QUALITY,
                attempt_number=attempt_number,
                error_code="STAGE_CRASH",
                biometric=stage.biometric_stage,
                automated=stage.automated_stage,
            )
        except Exception as exc:
            await session.rollback()
            log.exception(
                "ai.pipeline.fail_safe_failed",
                case_id=str(case.id),
                stage=stage.name.value,
                exception_type=type(exc).__name__,
            )
            raise InfrastructureError(
                "fail-safe transition failed",
                stage=stage.name,
                component=stage.component or AIComponent.IMAGE_QUALITY,
            ) from exc

    @staticmethod
    async def _audit_stage(
        session: AsyncSession,
        *,
        action: AuditAction,
        case: VerificationCase,
        bank_id: uuid.UUID,
        stage: Stage,
        attempt_number: int,
        outcome: StageOutcome | None = None,
    ) -> None:
        metadata: dict[str, Any] = {"stage": stage.name.value, "attempt": attempt_number}
        if outcome is not None:
            metadata["status"] = outcome.result.status.value
            metadata["provider"] = outcome.result.provider_name
            metadata["duration_ms"] = outcome.result.duration_ms
            if outcome.reason_code is not None:
                metadata["reason_code"] = outcome.reason_code
            if outcome.error_codes:
                metadata["error_codes"] = list(outcome.error_codes)
        await record(
            session,
            action=action.value,
            target_type="verification_case",
            target_id=case.id,
            bank_id=bank_id,
            actor_type=AuditActorType.SYSTEM,
            metadata=metadata,
        )

    @staticmethod
    async def _audit_case(
        session: AsyncSession,
        *,
        action: AuditAction,
        case: VerificationCase,
        bank_id: uuid.UUID,
        stage: StageType,
        attempt_number: int,
        failure_codes: Sequence[str] = (),
        mismatched_fields: Sequence[str] = (),
    ) -> None:
        """Emit a named Step 7 case event with metadata that never holds PII."""
        metadata: dict[str, Any] = {"stage": stage.value, "attempt": attempt_number}
        if failure_codes:
            metadata["error_codes"] = list(failure_codes)
        if mismatched_fields:
            metadata["mismatched_fields"] = list(mismatched_fields)
        await record(
            session,
            action=action.value,
            target_type="verification_case",
            target_id=case.id,
            bank_id=bank_id,
            actor_type=AuditActorType.SYSTEM,
            metadata=metadata,
        )

    @staticmethod
    async def _audit_noop(
        session: AsyncSession, case: VerificationCase, bank_id: uuid.UUID, reason: str
    ) -> None:
        await record(
            session,
            action=AuditAction.AI_PIPELINE_NOOP.value,
            target_type="verification_case",
            target_id=case.id,
            bank_id=bank_id,
            actor_type=AuditActorType.SYSTEM,
            metadata={"reason": reason, "status": case.status.value},
        )


async def apply_infrastructure_fail_safe(
    session: AsyncSession, *, bank_id: uuid.UUID, case_id: uuid.UUID, failure: InfrastructureError
) -> CaseStatus:
    """Final-retry handler: record ``AI_PROCESSING_FAILURE`` and stop auto-processing."""
    stage = failure.stage or StageType.FILE_UPLOAD
    component = failure.component or AIComponent.IMAGE_QUALITY
    async with case_tenant_scope(session, bank_id, case_id) as case:
        if case.status in _TERMINAL_STATUSES or case.status is FAIL_SAFE_STATUS:
            return case.status
        attempt_number = await attempts_for(session, case, RetryStage.FILE_UPLOAD) + 1
        return await _write_fail_safe(
            session,
            case=case,
            bank_id=bank_id,
            stage=stage,
            component=component,
            attempt_number=attempt_number,
            error_code=AI_PROCESSING_FAILURE,
            biometric=failure.stage in _BIOMETRIC_STAGE_TYPES,
            automated=failure.stage in _AUTOMATED_STAGE_TYPES,
        )
