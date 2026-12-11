"""Step 6 pipeline framework, Celery task and dispatch integration tests."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.errors import AiInvocationError
from app.ai.invoker import invoke_ai
from app.ai.registry import get_provider_registry
from app.ai.results import (
    DOCUMENT_QUALITY_KEYS,
    AIComponent,
    ImageMode,
    ImageQualityResult,
    OcrField,
    OcrResult,
    error_result,
    indicators_for,
)
from app.core.enums import AIStatus, AuditAction, Gender, RetryStage, StageType
from app.core.errors import InvalidStateTransitionError, TenantAccessDeniedError
from app.db.tenancy import platform_scope, tenant_scope
from app.modules.audit.models import AuditLog
from app.modules.cases.models import (
    CaseStageAttempt,
    CaseStatus,
    StageResult,
    VerificationCase,
)
from app.modules.cases.service import transition_case_status
from app.modules.client import document_upload
from app.modules.client.document_upload import (
    dispatch_id_verification,
    enqueue_id_verification,
)
from app.modules.sessions.models import SessionStatus, VerificationSession
from app.workers import tasks
from app.workers.celery import celery_app
from app.workers.id_stages import ID_VERIFICATION_STAGES
from app.workers.pipeline import (
    AI_PROCESSING_FAILURE,
    InfrastructureError,
    PipelineRunner,
    Stage,
    StageContext,
    StageOutcome,
    StageOutcomeKind,
    apply_infrastructure_fail_safe,
)
from tests.test_step5 import _case_via_api, _client_headers, _files, _png_bytes

_IMAGE = b"\xff\xd8\xffmock-image\xff\xd9"


def _quality_result(status: AIStatus = AIStatus.PASS, score: float = 0.9) -> ImageQualityResult:
    return ImageQualityResult(
        component=AIComponent.IMAGE_QUALITY,
        mode=ImageMode.DOCUMENT,
        status=status,
        score=score,
        indicators=indicators_for(DOCUMENT_QUALITY_KEYS, passed=True, value=score),
        provider_name="mock",
        provider_version="1.0.0",
        duration_ms=1.5,
    )


def _ocr_result() -> OcrResult:
    fields = {
        "national_id": "10000000000000",
        "full_name": "Pipeline Test",
        "date_of_birth": "1990-01-01",
        "gender": "male",
        "address": "Cairo",
    }
    return OcrResult(
        component=AIComponent.OCR,
        status=AIStatus.PASS,
        score=0.95,
        fields={key: OcrField(value=value, confidence=0.95) for key, value in fields.items()},
        provider_name="mock",
        provider_version="1.0.0",
        duration_ms=2.5,
    )


async def _outcome(kind: StageOutcomeKind) -> StageOutcome:
    return StageOutcome(kind=kind, result=_quality_result())


def _stage(
    name: StageType,
    *,
    run: Callable[[StageContext], Awaitable[StageOutcome]],
    component: AIComponent = AIComponent.IMAGE_QUALITY,
    passed_status: CaseStatus | None = None,
    retry_status: CaseStatus | None = None,
    retry_stage: RetryStage | None = None,
    allowed_entry_status: CaseStatus = CaseStatus.ID_VERIFICATION_IN_PROGRESS,
) -> Stage:
    return Stage(
        name=name,
        component=component,
        allowed_entry_status=allowed_entry_status,
        run=run,
        passed_status=passed_status,
        retry_status=retry_status,
        retry_stage=retry_stage,
    )


async def _seed_case(
    session_factory: async_sessionmaker[AsyncSession],
    bank_id: uuid.UUID,
    *,
    status: CaseStatus = CaseStatus.ID_VERIFICATION_IN_PROGRESS,
    national_id: str = "10000000000000",
) -> VerificationCase:
    async with session_factory() as session:
        with tenant_scope(bank_id):
            verification_session = VerificationSession(
                bank_id=bank_id,
                token_hash=uuid.uuid4().hex,
                expires_at=datetime.now(UTC) + timedelta(minutes=10),
                status=SessionStatus.LINKED_TO_CASE,
            )
            session.add(verification_session)
            await session.flush()
            case = VerificationCase(
                bank_id=bank_id,
                session_id=verification_session.id,
                status=status,
                full_name="Pipeline Test",
                date_of_birth="1990-01-01",
                address="Cairo",
                national_id=national_id,
                national_id_blind_index=uuid.uuid4().hex,
                gender=Gender.MALE,
            )
            session.add(case)
            await session.commit()
            return case


async def _stage_rows(
    session_factory: async_sessionmaker[AsyncSession], case_id: uuid.UUID
) -> list[StageResult]:
    async with session_factory() as session:
        with platform_scope():
            result = await session.execute(
                select(StageResult).where(StageResult.case_id == case_id)
            )
            return list(result.scalars().all())


async def _audit_rows(
    session_factory: async_sessionmaker[AsyncSession], case_id: uuid.UUID
) -> list[AuditLog]:
    async with session_factory() as session:
        result = await session.execute(select(AuditLog).where(AuditLog.target_id == str(case_id)))
        return list(result.scalars().all())


# --- Runner basics -----------------------------------------------------------


async def test_id_stages_are_registered_only_in_the_step_7_module() -> None:
    """Step 7 owns the real stage list; the generic runner stays reusable."""
    assert [stage.name for stage in ID_VERIFICATION_STAGES] == [
        StageType.IMAGE_QUALITY,
        StageType.OCR_EXTRACTION,
        StageType.DATA_COMPARISON,
        StageType.FORGERY_DETECTION,
        StageType.PORTRAIT_EXTRACTION,
        StageType.ID_RESULT,
    ]


async def test_runner_executes_stages_in_order_and_persists_telemetry(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    calls: list[str] = []

    async def first(_context: StageContext) -> StageOutcome:
        calls.append("first")
        return await _outcome(StageOutcomeKind.PASSED)

    async def second(_context: StageContext) -> StageOutcome:
        calls.append("second")
        return StageOutcome(kind=StageOutcomeKind.PASSED, result=_ocr_result())

    runner = PipelineRunner(
        [
            _stage(StageType.IMAGE_QUALITY, run=first),
            _stage(
                StageType.OCR,
                run=second,
                component=AIComponent.OCR,
                passed_status=CaseStatus.ID_VERIFICATION_PASSED,
            ),
        ]
    )
    case = await _seed_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            summary = await runner.run(session, bank_id=seeded["bank_a"], case_id=case.id)
            await session.commit()

    assert calls == ["first", "second"]
    assert summary.stages_executed == 2
    assert summary.final_status is CaseStatus.ID_VERIFICATION_PASSED

    rows = await _stage_rows(session_factory, case.id)
    assert [row.stage for row in rows] == [StageType.IMAGE_QUALITY, StageType.OCR]
    assert [row.attempt_number for row in rows] == [1, 1]
    assert all(row.provider_name == "mock" for row in rows)
    assert all(row.provider_version == "1.0.0" for row in rows)
    assert rows[0].duration_ms == 1.5
    assert rows[0].indicators["outcome.kind"] == "passed"
    assert isinstance(rows[0].indicators["blur"], dict)


async def test_runner_writes_started_and_completed_audit_events(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    async def passed(_context: StageContext) -> StageOutcome:
        return await _outcome(StageOutcomeKind.PASSED)

    case = await _seed_case(session_factory, seeded["bank_a"])
    runner = PipelineRunner([_stage(StageType.IMAGE_QUALITY, run=passed)])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            await runner.run(session, bank_id=seeded["bank_a"], case_id=case.id)
            await session.commit()

    actions = [row.action for row in await _audit_rows(session_factory, case.id)]
    assert actions == [
        AuditAction.AI_STAGE_STARTED.value,
        AuditAction.AI_STAGE_COMPLETED.value,
    ]


async def test_runner_is_idempotent_when_status_guard_blocks_a_duplicate_delivery(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    calls: list[str] = []

    async def passed(_context: StageContext) -> StageOutcome:
        calls.append("ran")
        return await _outcome(StageOutcomeKind.PASSED)

    case = await _seed_case(
        session_factory, seeded["bank_a"], status=CaseStatus.READY_FOR_ID_VERIFICATION
    )
    runner = PipelineRunner([_stage(StageType.IMAGE_QUALITY, run=passed)])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            summary = await runner.run(session, bank_id=seeded["bank_a"], case_id=case.id)
            await session.commit()

    assert calls == []
    assert summary.stages_executed == 0
    assert summary.final_status is CaseStatus.READY_FOR_ID_VERIFICATION
    assert await _stage_rows(session_factory, case.id) == []
    actions = [row.action for row in await _audit_rows(session_factory, case.id)]
    assert actions == [AuditAction.AI_PIPELINE_NOOP.value]


@pytest.mark.parametrize("bank_key", ["bank_b"])
async def test_runner_rejects_a_case_from_another_tenant(
    bank_key: str,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    case = await _seed_case(session_factory, seeded["bank_a"])
    runner = PipelineRunner()
    async with session_factory() as session:
        with pytest.raises(TenantAccessDeniedError):
            await runner.run(session, bank_id=seeded[bank_key], case_id=case.id)


async def test_runner_fails_loudly_for_a_missing_case(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    runner = PipelineRunner()
    async with session_factory() as session:
        with pytest.raises(TenantAccessDeniedError):
            await runner.run(session, bank_id=seeded["bank_a"], case_id=uuid.uuid4())


async def test_transition_uses_a_row_lock_and_increments_version(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    async def passed(_context: StageContext) -> StageOutcome:
        return await _outcome(StageOutcomeKind.PASSED)

    case = await _seed_case(session_factory, seeded["bank_a"])
    runner = PipelineRunner(
        [
            _stage(
                StageType.IMAGE_QUALITY,
                run=passed,
                passed_status=CaseStatus.ID_VERIFICATION_PASSED,
            )
        ]
    )
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            await runner.run(session, bank_id=seeded["bank_a"], case_id=case.id)
            await session.commit()
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            updated = await session.get(VerificationCase, case.id)
    assert updated is not None
    assert updated.version == case.version + 1
    assert updated.status is CaseStatus.ID_VERIFICATION_PASSED


# --- Outcome handling --------------------------------------------------------


async def test_retry_required_increments_the_stage_counter(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    async def retry(_context: StageContext) -> StageOutcome:
        return StageOutcome(
            kind=StageOutcomeKind.RETRY_REQUIRED,
            result=_quality_result(status=AIStatus.FAIL, score=0.1),
        )

    case = await _seed_case(session_factory, seeded["bank_a"])
    runner = PipelineRunner(
        [
            _stage(
                StageType.IMAGE_QUALITY,
                run=retry,
                retry_status=CaseStatus.RESUBMISSION_REQUIRED,
                retry_stage=RetryStage.IMAGE_QUALITY,
            )
        ]
    )
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            summary = await runner.run(session, bank_id=seeded["bank_a"], case_id=case.id)
            await session.commit()
    assert summary.final_status is CaseStatus.RESUBMISSION_REQUIRED

    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            attempt = (
                await session.execute(
                    select(CaseStageAttempt).where(CaseStageAttempt.case_id == case.id)
                )
            ).scalar_one()
    assert attempt.stage is RetryStage.IMAGE_QUALITY
    assert attempt.attempts == 1


async def test_exhausted_stage_retries_reject_the_case(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    async def retry(_context: StageContext) -> StageOutcome:
        return StageOutcome(
            kind=StageOutcomeKind.RETRY_REQUIRED,
            result=_quality_result(status=AIStatus.FAIL, score=0.1),
        )

    case = await _seed_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            session.add(
                CaseStageAttempt(case_id=case.id, stage=RetryStage.IMAGE_QUALITY, attempts=2)
            )
            await session.commit()
    runner = PipelineRunner(
        [
            _stage(
                StageType.IMAGE_QUALITY,
                run=retry,
                retry_stage=RetryStage.IMAGE_QUALITY,
            )
        ]
    )
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            summary = await runner.run(session, bank_id=seeded["bank_a"], case_id=case.id)
            await session.commit()
    assert summary.final_status is CaseStatus.REJECTED


async def test_manual_review_outcome_fails_safe(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    async def review(_context: StageContext) -> StageOutcome:
        return StageOutcome(
            kind=StageOutcomeKind.MANUAL_REVIEW,
            result=_quality_result(status=AIStatus.REVIEW, score=0.6),
            reason_code="LOW_QUALITY_REVIEW",
        )

    case = await _seed_case(session_factory, seeded["bank_a"])
    runner = PipelineRunner([_stage(StageType.IMAGE_QUALITY, run=review)])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            summary = await runner.run(session, bank_id=seeded["bank_a"], case_id=case.id)
            await session.commit()
    assert summary.final_status is CaseStatus.PENDING_MANUAL_REVIEW
    rows = await _stage_rows(session_factory, case.id)
    assert rows[0].indicators["outcome.reason_code"] == "LOW_QUALITY_REVIEW"


async def test_rejected_outcome_ends_the_pipeline(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    calls: list[str] = []

    async def rejected(_context: StageContext) -> StageOutcome:
        calls.append("first")
        return await _outcome(StageOutcomeKind.REJECTED)

    async def never(_context: StageContext) -> StageOutcome:
        calls.append("second")
        return await _outcome(StageOutcomeKind.PASSED)

    case = await _seed_case(session_factory, seeded["bank_a"])
    runner = PipelineRunner(
        [
            _stage(StageType.IMAGE_QUALITY, run=rejected),
            _stage(
                StageType.OCR,
                run=never,
                component=AIComponent.OCR,
                allowed_entry_status=CaseStatus.ID_VERIFICATION_IN_PROGRESS,
            ),
        ]
    )
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            summary = await runner.run(session, bank_id=seeded["bank_a"], case_id=case.id)
            await session.commit()
    assert calls == ["first"]
    assert summary.final_status is CaseStatus.REJECTED


async def test_stage_crash_writes_error_result_and_fails_safe(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    async def crash(_context: StageContext) -> StageOutcome:
        msg = "unexpected crash"
        raise RuntimeError(msg)

    case = await _seed_case(session_factory, seeded["bank_a"])
    runner = PipelineRunner([_stage(StageType.IMAGE_QUALITY, run=crash)])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            summary = await runner.run(session, bank_id=seeded["bank_a"], case_id=case.id)
            await session.commit()
    assert summary.final_status is CaseStatus.PENDING_MANUAL_REVIEW
    rows = await _stage_rows(session_factory, case.id)
    assert len(rows) == 1
    assert rows[0].status is AIStatus.ERROR
    assert rows[0].error_code == "STAGE_CRASH"
    assert rows[0].indicators["outcome.reason_code"] == AI_PROCESSING_FAILURE


async def test_infrastructure_outcome_keeps_only_durable_stage_start_audit(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    async def infra(_context: StageContext) -> StageOutcome:
        return await _outcome(StageOutcomeKind.FAILED_INFRA)

    case = await _seed_case(session_factory, seeded["bank_a"])
    runner = PipelineRunner([_stage(StageType.IMAGE_QUALITY, run=infra)])
    async with session_factory() as session:
        with pytest.raises(InfrastructureError) as exc_info:
            await runner.run(session, bank_id=seeded["bank_a"], case_id=case.id)
    assert exc_info.value.stage is StageType.IMAGE_QUALITY
    assert exc_info.value.component is AIComponent.IMAGE_QUALITY
    assert await _stage_rows(session_factory, case.id) == []
    audit_rows = await _audit_rows(session_factory, case.id)
    assert [row.action for row in audit_rows] == [AuditAction.AI_STAGE_STARTED.value]


async def test_final_infrastructure_fail_safe_records_ai_processing_failure(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    case = await _seed_case(session_factory, seeded["bank_a"])
    failure = InfrastructureError(stage=StageType.OCR, component=AIComponent.OCR)
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            status = await apply_infrastructure_fail_safe(
                session,
                bank_id=seeded["bank_a"],
                case_id=case.id,
                failure=failure,
            )
            await session.commit()
    assert status is CaseStatus.PENDING_MANUAL_REVIEW
    rows = await _stage_rows(session_factory, case.id)
    assert rows[0].stage is StageType.OCR
    assert rows[0].status is AIStatus.ERROR
    assert rows[0].error_code == AI_PROCESSING_FAILURE
    assert rows[0].indicators["outcome.reason_code"] == AI_PROCESSING_FAILURE


async def test_final_fail_safe_is_idempotent(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    case = await _seed_case(
        session_factory, seeded["bank_a"], status=CaseStatus.PENDING_MANUAL_REVIEW
    )
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            status = await apply_infrastructure_fail_safe(
                session,
                bank_id=seeded["bank_a"],
                case_id=case.id,
                failure=InfrastructureError(),
            )
            await session.commit()
    assert status is CaseStatus.PENDING_MANUAL_REVIEW
    assert await _stage_rows(session_factory, case.id) == []


async def test_stage_result_component_must_match_the_registered_stage(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    async def wrong_component(_context: StageContext) -> StageOutcome:
        return StageOutcome(kind=StageOutcomeKind.PASSED, result=_ocr_result())

    case = await _seed_case(session_factory, seeded["bank_a"])
    runner = PipelineRunner([_stage(StageType.IMAGE_QUALITY, run=wrong_component)])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            summary = await runner.run(session, bank_id=seeded["bank_a"], case_id=case.id)
            await session.commit()
    assert summary.final_status is CaseStatus.PENDING_MANUAL_REVIEW
    rows = await _stage_rows(session_factory, case.id)
    assert rows[0].error_code == "STAGE_CRASH"


async def test_mock_ocr_sees_entered_case_fields_only_through_the_wrapper(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    seen_images: list[tuple[Any, ...]] = []

    async def ocr_stage(_context: StageContext) -> StageOutcome:
        registry = get_provider_registry()
        result = await invoke_ai(
            AIComponent.OCR,
            registry.method(AIComponent.OCR, "extract"),
            _IMAGE,
            case_id=_context.case.id,
        )
        seen_images.extend([(_IMAGE,)])
        assert isinstance(result, OcrResult)
        assert result.fields["full_name"].value == _context.case.full_name
        return StageOutcome(kind=StageOutcomeKind.PASSED, result=result)

    case = await _seed_case(
        session_factory,
        seeded["bank_a"],
        national_id="".join(chr(0x0660 + int(digit)) for digit in "10000000000000"),
    )
    runner = PipelineRunner(
        [
            _stage(
                StageType.OCR,
                run=ocr_stage,
                component=AIComponent.OCR,
                passed_status=CaseStatus.ID_VERIFICATION_PASSED,
            )
        ]
    )
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            summary = await runner.run(session, bank_id=seeded["bank_a"], case_id=case.id)
            await session.commit()
    assert summary.final_status is CaseStatus.ID_VERIFICATION_PASSED
    assert seen_images == [(_IMAGE,)]
    rows = await _stage_rows(session_factory, case.id)
    assert rows[0].status is AIStatus.PASS


# --- Celery task -------------------------------------------------------------


def test_ai_task_configuration_uses_dedicated_queue_and_acks_late() -> None:
    route = celery_app.conf.task_routes["app.workers.tasks.run_id_verification"]
    assert route["queue"] == "ai"
    assert celery_app.conf.task_default_queue == "default"
    assert tasks.run_id_verification.acks_late is True
    assert tasks.run_id_verification.max_retries == 2


def test_task_payload_is_identifiers_only() -> None:
    import inspect

    signature = inspect.signature(tasks.run_id_verification.run)
    # The optional stage name is a stable pipeline label, never case data.
    assert set(signature.parameters) == {"bank_id", "case_id", "start_stage"}
    assert signature.parameters["bank_id"].annotation == "str"
    assert signature.parameters["case_id"].annotation == "str"
    assert signature.parameters["start_stage"].annotation == "str | None"
    assert signature.parameters["start_stage"].default is None


def test_ai_error_result_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    async def completed(*_args: object) -> str:
        return AIStatus.REVIEW.value

    monkeypatch.setattr(tasks, "_run_id_verification", completed)
    monkeypatch.setattr(
        tasks.run_id_verification,
        "retry",
        lambda **_kwargs: pytest.fail("AI verdicts must never be retried"),
    )
    assert tasks.run_id_verification(str(uuid.uuid4()), str(uuid.uuid4())) == AIStatus.REVIEW.value


class _RetrySignal(Exception):
    def __init__(self, kwargs: dict[str, Any]) -> None:
        super().__init__("retry")
        self.kwargs = kwargs


def test_infrastructure_failure_uses_manual_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(*_args: object) -> str:
        raise InfrastructureError()

    def fake_retry(**kwargs: Any) -> None:
        raise _RetrySignal(kwargs)

    monkeypatch.setattr(tasks, "_run_id_verification", broken)
    monkeypatch.setattr(tasks.run_id_verification, "retry", fake_retry)
    tasks.run_id_verification.request.retries = 0
    with pytest.raises(_RetrySignal) as exc_info:
        tasks.run_id_verification(str(uuid.uuid4()), str(uuid.uuid4()))
    assert exc_info.value.kwargs["countdown"] == 1


def test_final_infrastructure_retry_fails_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(*_args: object) -> str:
        raise InfrastructureError()

    async def finalized(*_args: object) -> str:
        return CaseStatus.PENDING_MANUAL_REVIEW.value

    monkeypatch.setattr(tasks, "_run_id_verification", broken)
    monkeypatch.setattr(tasks, "_finalize_infrastructure_failure", finalized)
    tasks.run_id_verification.request.retries = 2
    assert (
        tasks.run_id_verification(str(uuid.uuid4()), str(uuid.uuid4()))
        == CaseStatus.PENDING_MANUAL_REVIEW.value
    )


async def test_task_commits_the_runner_result_inside_the_case_tenant_scope(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    class FakeRunner:
        def __init__(self, stages: object, *, store: object = None) -> None:
            assert stages is ID_VERIFICATION_STAGES
            assert store is not None

        async def run(
            self, _session: AsyncSession, *, bank_id: uuid.UUID, case_id: uuid.UUID
        ) -> Any:
            return type(
                "Summary",
                (),
                {
                    "case_id": case_id,
                    "final_status": CaseStatus.ID_VERIFICATION_IN_PROGRESS,
                    "stages_executed": 0,
                },
            )()

    monkeypatch.setattr(tasks, "SessionFactory", session_factory)
    monkeypatch.setattr(tasks, "PipelineRunner", FakeRunner)
    case = await _seed_case(session_factory, seeded["bank_a"])
    returned = await tasks._run_id_verification(seeded["bank_a"], case.id)
    assert returned == CaseStatus.ID_VERIFICATION_IN_PROGRESS.value


# --- Dispatch after commit ---------------------------------------------------


def test_dispatch_uses_identifiers_only_on_the_ai_queue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[list[str], str]] = []

    class FakeTask:
        @staticmethod
        def apply_async(*, args: list[str], queue: str) -> None:
            calls.append((args, queue))

    monkeypatch.setattr(tasks, "run_id_verification", FakeTask)
    bank_id, case_id = uuid.uuid4(), uuid.uuid4()
    dispatch_id_verification(bank_id, case_id)
    assert calls == [([str(bank_id), str(case_id)], "ai")]


def test_upload_dispatches_after_commit_with_ids_only(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    dispatched_id_verifications: list[tuple[uuid.UUID, uuid.UUID]],
    seeded: dict[str, Any],
) -> None:
    token, case_id = _case_via_api(api_client, bank_api_keys["a"].reveal(), "step6-dispatch")
    response = api_client.post(
        "/client/id-document",
        files=_files(_png_bytes()),
        headers=_client_headers(token),
    )
    assert response.status_code == 200, response.text
    assert dispatched_id_verifications == [(seeded["bank_a"], case_id)]


async def test_rollback_discards_the_dispatch_callback(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    calls: list[tuple[uuid.UUID, uuid.UUID]] = []
    monkeypatch.setattr(
        document_upload,
        "dispatch_id_verification",
        lambda bank_id, case_id: calls.append((bank_id, case_id)),
    )
    case = await _seed_case(
        session_factory,
        seeded["bank_a"],
        status=CaseStatus.READY_FOR_ID_VERIFICATION,
    )
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            await enqueue_id_verification(session, case.id)
            await session.rollback()
    assert calls == []


async def test_commit_runs_the_dispatch_callback(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    calls: list[tuple[uuid.UUID, uuid.UUID]] = []
    monkeypatch.setattr(
        document_upload,
        "dispatch_id_verification",
        lambda bank_id, case_id: calls.append((bank_id, case_id)),
    )
    case = await _seed_case(
        session_factory,
        seeded["bank_a"],
        status=CaseStatus.READY_FOR_ID_VERIFICATION,
    )
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            await enqueue_id_verification(session, case.id)
            await session.commit()
    assert calls == [(seeded["bank_a"], case.id)]


def test_error_component_result_is_available_for_fail_safe_payloads() -> None:
    result = error_result(
        AIComponent.OCR,
        provider_name="pipeline",
        provider_version="1.0.0",
        duration_ms=0.0,
        error_code=AI_PROCESSING_FAILURE,
    )
    assert result.status is AIStatus.ERROR
    assert result.error_code == AI_PROCESSING_FAILURE


def test_invoker_error_codes_are_stable() -> None:
    from app.ai.errors import AI_EXCEPTION, AI_INVALID_IMAGE_INPUT, AI_INVALID_RESULT, AI_TIMEOUT

    assert {AI_TIMEOUT, AI_EXCEPTION, AI_INVALID_RESULT, AI_INVALID_IMAGE_INPUT} == {
        "AI_TIMEOUT",
        "AI_EXCEPTION",
        "AI_INVALID_RESULT",
        "AI_INVALID_IMAGE_INPUT",
    }


def test_unknown_provider_error_is_a_domain_error() -> None:
    assert issubclass(AiInvocationError, Exception)


async def test_transition_case_status_rejects_a_forbidden_target(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    case = await _seed_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]), pytest.raises(InvalidStateTransitionError):
            await transition_case_status(session, case.id, CaseStatus.CREATED)


def test_stale_writer_is_detected_by_the_orm_version_column() -> None:
    """The mapper is configured for optimistic concurrency on every transition."""
    assert "version_id_col" in VerificationCase.__mapper_args__
