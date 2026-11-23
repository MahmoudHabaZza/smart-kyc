"""Framework for ordered, auditable, fail-safe AI stages."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextvars import Token
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.context import MockContext, reset_mock_context, set_mock_context
from app.ai.results import AIComponent, AiResult, error_result
from app.ai.scenario_store import get_override
from app.ai.scenarios import parse_scenario
from app.core.config import get_settings
from app.core.enums import AIStatus, AuditAction, AuditActorType, RetryStage, StageType
from app.core.logging import get_logger
from app.modules.audit.service import record
from app.modules.cases.models import CaseStatus, VerificationCase
from app.modules.cases.service import (
    attempts_for,
    case_tenant_scope,
    record_stage_result,
    register_failure,
    transition_case_status,
)

log = get_logger(__name__)

AI_PROCESSING_FAILURE = "AI_PROCESSING_FAILURE"
FAIL_SAFE_STATUS = CaseStatus.PENDING_MANUAL_REVIEW
_TERMINAL_STATUSES = frozenset({CaseStatus.VERIFIED, CaseStatus.REJECTED})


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
    result: AiResult
    error_codes: tuple[str, ...] = ()
    reason_code: str | None = None


@dataclass(frozen=True)
class StageContext:
    """Internal context passed to a stage; never handed to an AI provider."""

    case: VerificationCase
    bank_id: uuid.UUID
    attempt_number: int


StageFn = Callable[[StageContext], Awaitable[StageOutcome]]


@dataclass(frozen=True)
class Stage:
    """One registered pipeline step."""

    name: StageType
    component: AIComponent
    allowed_entry_status: CaseStatus
    run: StageFn
    passed_status: CaseStatus | None = None
    retry_status: CaseStatus | None = None
    retry_stage: RetryStage | None = None
    manual_review_status: CaseStatus = FAIL_SAFE_STATUS
    rejected_status: CaseStatus = CaseStatus.REJECTED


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


def _json_indicators(result: AiResult) -> dict[str, Any]:
    """Return JSON-safe indicator values for ``stage_results.indicators``."""
    payload = result.model_dump(mode="json").get("indicators")
    return payload if isinstance(payload, dict) else {}


async def _transition(
    session: AsyncSession, case: VerificationCase, target: CaseStatus
) -> CaseStatus:
    """Apply a row-locked transition unless the case is already terminal."""
    if target is case.status or case.status in _TERMINAL_STATUSES:
        return case.status
    updated = await transition_case_status(session, case.id, target)
    case.status = updated.status
    return updated.status


async def _write_fail_safe(
    session: AsyncSession,
    *,
    case: VerificationCase,
    bank_id: uuid.UUID,
    stage: StageType,
    component: AIComponent,
    attempt_number: int,
    error_code: str,
    audit_action: AuditAction = AuditAction.AI_STAGE_FAILED,
) -> CaseStatus:
    """Persist an ERROR stage result and move the case to manual review."""
    synthetic = error_result(
        component,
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
    return await _transition(session, case, FAIL_SAFE_STATUS)


class PipelineRunner:
    """Execute registered stages, persist telemetry and apply transitions."""

    def __init__(self, stages: Sequence[Stage] = ()) -> None:
        self._stages = tuple(stages)

    async def run(
        self, session: AsyncSession, *, bank_id: uuid.UUID, case_id: uuid.UUID
    ) -> PipelineSummary:
        async with case_tenant_scope(session, bank_id, case_id) as case:
            executed = 0
            final_status = case.status

            if not self._stages:
                if case.status is CaseStatus.ID_VERIFICATION_IN_PROGRESS:
                    await self._audit_noop(session, case, bank_id, "no_registered_stages")
                return PipelineSummary(
                    case_id=case_id, final_status=final_status, stages_executed=0
                )

            for stage in self._stages:
                if case.status is not stage.allowed_entry_status:
                    # Duplicate delivery / stale task: no stage writes.
                    await self._audit_noop(session, case, bank_id, "status_guard")
                    break

                retry_stage = stage.retry_stage or RetryStage.FILE_UPLOAD
                attempt_number = await attempts_for(session, case, retry_stage) + 1
                scenario = await get_override(
                    session,
                    bank_id=bank_id,
                    case_id=case_id,
                    component=stage.component.value,
                )
                default_scenario = parse_scenario(get_settings().ai_default_mock_scenario)
                scenario_token: Token[MockContext | None] = set_mock_context(
                    MockContext(
                        scenario=scenario or default_scenario,
                        expected_fields=_expected_fields(case),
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
                    )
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
    ) -> CaseStatus:
        await self._audit_stage(
            session,
            action=AuditAction.AI_STAGE_STARTED,
            case=case,
            bank_id=bank_id,
            stage=stage,
            attempt_number=attempt_number,
        )
        try:
            outcome = await stage.run(
                StageContext(case=case, bank_id=bank_id, attempt_number=attempt_number)
            )
            if outcome.result.component is not stage.component:
                msg = "Stage result component does not match the registered stage."
                raise ValueError(msg)
        except InfrastructureError as exc:
            exc.stage = exc.stage or stage.name
            exc.component = exc.component or stage.component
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
        indicators["outcome.kind"] = outcome.kind.value
        if outcome.reason_code is not None:
            indicators["outcome.reason_code"] = outcome.reason_code
        if outcome.error_codes:
            indicators["outcome.error_codes"] = list(outcome.error_codes)
        await record_stage_result(
            session,
            case,
            stage.name,
            score=outcome.result.score,
            status=outcome.result.status,
            indicators=indicators,
            provider_name=outcome.result.provider_name,
            provider_version=outcome.result.provider_version,
            duration_ms=outcome.result.duration_ms,
            error_code=outcome.result.error_code,
            attempt_number=attempt_number,
        )

        if outcome.kind is StageOutcomeKind.PASSED:
            target = stage.passed_status
            action = AuditAction.AI_STAGE_COMPLETED
        elif outcome.kind is StageOutcomeKind.RETRY_REQUIRED:
            exhausted = await register_failure(session, case, retry_stage)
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
        if target is None:
            return case.status
        return await _transition(session, case, target)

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
                component=stage.component,
                attempt_number=attempt_number,
                error_code="STAGE_CRASH",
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
                "fail-safe transition failed", stage=stage.name, component=stage.component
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
        )


# Step 7 registers the real ID stages here. Keeping this empty in Step 6 ships
# the queue, dispatch and runner framework without business decision logic.
ID_VERIFICATION_STAGES: tuple[Stage, ...] = ()
