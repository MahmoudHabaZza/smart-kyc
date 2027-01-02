"""Smoke-test tasks and the tenant-safe AI pipeline task.

Every task that touches a tenant-owned table MUST accept ``bank_id`` and
``case_id`` explicitly and enter :func:`case_tenant_scope`; there is no implicit
"all banks" mode. ``run_id_verification`` carries only ID strings, retries only
infrastructure failures, and fails safe to manual review after the last retry.
"""

from __future__ import annotations

import asyncio
import uuid
from asyncio import AbstractEventLoop
from collections.abc import Coroutine
from datetime import UTC, datetime, timedelta
from typing import Any, TypeVar
from weakref import WeakKeyDictionary

from sqlalchemy import select

from app.core.config import get_settings
from app.core.enums import (
    AuditAction,
    AuditActorType,
    DecisionOutcome,
    DecisionSource,
    StageType,
)
from app.core.errors import AppError, ErrorCode
from app.core.logging import get_logger
from app.core.time import as_utc
from app.db.session import SessionFactory
from app.db.tenancy import platform_scope, tenant_scope
from app.db.transaction import queue_after_commit
from app.modules.audit.service import record
from app.modules.cases.models import CaseStatus, StageResult, VerificationCase
from app.modules.cases.service import (
    case_scope_from_case,
    case_tenant_scope,
    transition_case_status,
)
from app.modules.review.models import ReviewResolution, ReviewTask
from app.modules.scoring.engine import (
    COMPONENT_STAGE_TYPES,
    COMPONENTS,
    ENGINE_VERSION,
    Evaluation,
    Evidence,
    StageEvidence,
    evaluate,
    validate_scoring_config,
)
from app.modules.scoring.models import ScoreEvaluation, ScoringConfig
from app.modules.sessions.models import SessionStatus, VerificationSession
from app.modules.sessions.service import expire_stale_sessions
from app.modules.sessions.state_machine import transition_session
from app.storage.cleanup import delete_orphaned_files
from app.storage.deps import get_document_store
from app.workers.automated_stages import AUTOMATED_VERIFICATION_STAGES
from app.workers.biometric_stages import BIOMETRIC_VERIFICATION_STAGES
from app.workers.celery import celery_app
from app.workers.id_stages import ID_VERIFICATION_STAGES
from app.workers.pipeline import (
    AI_PROCESSING_FAILURE,
    InfrastructureError,
    PipelineRunner,
    apply_infrastructure_fail_safe,
)

# The async engine owns a loop-bound asyncpg pool. Reusing one loop for every
# Celery task in a worker process keeps later tasks from inheriting connections
# created on a loop that ``asyncio.run`` has already closed (notably Windows).
_worker_loop: AbstractEventLoop | None = None
_T = TypeVar("_T")
log = get_logger(__name__)


def _run_async(coro: Coroutine[Any, Any, _T]) -> _T:
    """Run a task coroutine on the worker's reusable event loop."""
    global _worker_loop
    if _worker_loop is None or _worker_loop.is_closed():
        _worker_loop = asyncio.new_event_loop()
    asyncio.set_event_loop(_worker_loop)
    return _worker_loop.run_until_complete(coro)


@celery_app.task(name="app.workers.tasks.add")
def add(x: int, y: int) -> int:
    """Return the sum of two integers (proves the broker/worker wiring)."""
    return x + y


@celery_app.task(name="app.workers.tasks.ping")
def ping() -> str:
    """Return a constant string to prove a task round-trip."""
    return "pong"


async def _process_case(bank_id: uuid.UUID, case_id: uuid.UUID) -> str:
    """Load a case inside its bank's tenant scope (pipeline placeholder)."""
    async with SessionFactory() as session, case_tenant_scope(session, bank_id, case_id) as case:
        await session.refresh(case)
        return str(case.id)


@celery_app.task(name="app.workers.tasks.process_case")
def process_case(bank_id: str, case_id: str) -> str:
    """Tenant-safe template: identifiers travel with the task payload."""
    return _run_async(_process_case(uuid.UUID(bank_id), uuid.UUID(case_id)))


async def _run_id_verification(
    bank_id: uuid.UUID, case_id: uuid.UUID, start_stage: str | None = None
) -> str:
    """Execute the registered ID stages inside one database transaction."""
    parsed_start = StageType(start_stage) if start_stage is not None else None
    async with SessionFactory() as session:
        runner = PipelineRunner(ID_VERIFICATION_STAGES, store=get_document_store())
        if parsed_start is None:
            summary = await runner.run(session, bank_id=bank_id, case_id=case_id)
        else:
            summary = await runner.run(
                session, bank_id=bank_id, case_id=case_id, start_from=parsed_start
            )
        # The tenant context must still be active when the ORM flushes pending
        # tenant-owned rows at commit time.
        with tenant_scope(bank_id):
            await session.commit()
        return summary.final_status.value


async def _finalize_infrastructure_failure(
    bank_id: uuid.UUID, case_id: uuid.UUID, failure: InfrastructureError
) -> str:
    """Apply the fail-safe in a fresh session after the final retry."""
    async with SessionFactory() as session:
        status = await apply_infrastructure_fail_safe(
            session, bank_id=bank_id, case_id=case_id, failure=failure
        )
        with tenant_scope(bank_id):
            await session.commit()
        return status.value


@celery_app.task(
    name="app.workers.tasks.run_id_verification",
    bind=True,
    acks_late=True,
    reject_on_worker_lost=True,
    max_retries=2,
)
def run_id_verification(  # Celery bind parameter
    self: Any, bank_id: str, case_id: str, start_stage: str | None = None
) -> str:
    """Run the AI pipeline for one case.

    Only identifiers and an optional registered start stage cross the queue
    boundary. The tenant is resolved from the persisted case row, not trusted
    from the payload. AI ERROR/REVIEW results are final verdicts for this task
    and are never retried; only infrastructure failures use Celery backoff, and
    the last one produces ``PENDING_MANUAL_REVIEW`` with ``AI_PROCESSING_FAILURE``.
    """
    parsed_bank = uuid.UUID(bank_id)
    parsed_case = uuid.UUID(case_id)
    try:
        return _run_async(_run_id_verification(parsed_bank, parsed_case, start_stage))
    except InfrastructureError as exc:
        max_retries = int(self.max_retries or 0)
        if int(self.request.retries) < max_retries:
            countdown = min(2 ** int(self.request.retries), 30)
            raise self.retry(exc=exc, countdown=countdown) from exc
        return _run_async(_finalize_infrastructure_failure(parsed_bank, parsed_case, exc))


_case_run_locks: WeakKeyDictionary[
    AbstractEventLoop, dict[tuple[uuid.UUID, uuid.UUID], asyncio.Lock]
] = WeakKeyDictionary()


def _case_run_lock(bank_id: uuid.UUID, case_id: uuid.UUID) -> asyncio.Lock:
    """Serialise duplicate in-process deliveries for the same case.

    PostgreSQL row locks serialise workers sharing a database. This loop-scoped
    lock additionally makes concurrent local deliveries deterministic and keeps
    SQLite-backed tests faithful to that single-writer behaviour.
    """
    loop = asyncio.get_running_loop()
    locks = _case_run_locks.get(loop)
    if locks is None:
        locks = {}
        _case_run_locks[loop] = locks
    key = (bank_id, case_id)
    lock = locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        locks[key] = lock
    return lock


async def _run_biometric_verification(bank_id: uuid.UUID, case_id: uuid.UUID) -> str:
    """Execute the registered biometric stages inside one transaction."""
    async with _case_run_lock(bank_id, case_id), SessionFactory() as session:
        runner = PipelineRunner(BIOMETRIC_VERIFICATION_STAGES, store=get_document_store())
        summary = await runner.run(session, bank_id=bank_id, case_id=case_id)
        # Commit while the tenant context is still active so new
        # tenant-owned rows (stage results, decisions) flush safely.
        with tenant_scope(bank_id):
            await session.commit()
        return summary.final_status.value


@celery_app.task(
    name="app.workers.tasks.run_biometric_verification",
    bind=True,
    acks_late=True,
    reject_on_worker_lost=True,
    max_retries=2,
)
def run_biometric_verification(  # Celery bind parameter
    self: Any, bank_id: str, case_id: str
) -> str:
    """Run the ordered selfie pipeline with the same fail-safe as ID checks."""
    parsed_bank = uuid.UUID(bank_id)
    parsed_case = uuid.UUID(case_id)
    try:
        return _run_async(_run_biometric_verification(parsed_bank, parsed_case))
    except InfrastructureError as exc:
        max_retries = int(self.max_retries or 0)
        if int(self.request.retries) < max_retries:
            countdown = min(2 ** int(self.request.retries), 30)
            raise self.retry(exc=exc, countdown=countdown) from exc
        return _run_async(_finalize_infrastructure_failure(parsed_bank, parsed_case, exc))


async def _run_automated_verification(bank_id: uuid.UUID, case_id: uuid.UUID) -> str:
    """Execute completeness, blacklist and government checks in one transaction."""
    async with _case_run_lock(bank_id, case_id), SessionFactory() as session:
        async with case_tenant_scope(session, bank_id, case_id) as case:
            if case.status is CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS:
                await record(
                    session,
                    action=AuditAction.AUTOMATED_VERIFICATION_STARTED.value,
                    target_type="verification_case",
                    target_id=case.id,
                    bank_id=bank_id,
                    actor_type=AuditActorType.SYSTEM,
                    metadata={"stage": StageType.COMPLETENESS_CHECK.value},
                )
                # Persist the task-start event before any provider or pipeline
                # work so its transaction-scoped audit lock is released now.
                await session.commit()
        runner = PipelineRunner(AUTOMATED_VERIFICATION_STAGES)
        summary = await runner.run(session, bank_id=bank_id, case_id=case_id)
        with tenant_scope(bank_id):
            await session.commit()
        return summary.final_status.value


@celery_app.task(
    name="app.workers.tasks.run_automated_verification",
    bind=True,
    acks_late=True,
    reject_on_worker_lost=True,
    max_retries=2,
)
def run_automated_verification(  # Celery bind parameter
    self: Any, bank_id: str, case_id: str
) -> str:
    """Run Step 9 checks on the I/O ``default`` queue with the shared fail-safe."""
    parsed_bank = uuid.UUID(bank_id)
    parsed_case = uuid.UUID(case_id)
    try:
        return _run_async(_run_automated_verification(parsed_bank, parsed_case))
    except InfrastructureError as exc:
        max_retries = int(self.max_retries or 0)
        if int(self.request.retries) < max_retries:
            countdown = min(2 ** int(self.request.retries), 30)
            raise self.retry(exc=exc, countdown=countdown) from exc
        return _run_async(_finalize_infrastructure_failure(parsed_bank, parsed_case, exc))


def dispatch_automated_verification(bank_id: uuid.UUID, case_id: uuid.UUID) -> None:
    """Watchdog recovery path for a lost automated-check dispatch."""
    from app.workers.hooks import enqueue_automated_verification

    enqueue_automated_verification(case_id, bank_id)


@celery_app.task(name="app.workers.tasks.run_retention", acks_late=True)
def run_retention() -> dict[str, int]:
    """Run the daily PII and document retention sweep."""
    from app.modules.retention.service import run_retention

    return _run_async(run_retention(dry_run=False))


_DECISION_READY_STATUSES = frozenset(
    {CaseStatus.AUTOMATED_CHECKS_PASSED, CaseStatus.DECISION_IN_PROGRESS}
)
_DECISION_FINAL_STATUSES = frozenset(
    {
        CaseStatus.VERIFIED,
        CaseStatus.PENDING_MANUAL_REVIEW,
        CaseStatus.REJECTED,
    }
)


async def _decision_evidence(session: Any, case: VerificationCase) -> Evidence:
    """Adapt the latest persisted, PII-free stage rows into engine evidence."""
    rows = (
        (
            await session.execute(
                select(StageResult)
                .where(StageResult.case_id == case.id)
                .order_by(StageResult.created_at.asc(), StageResult.attempt_number.asc())
            )
        )
        .scalars()
        .all()
    )
    latest: dict[StageType, StageResult] = {}
    for row in rows:
        if row.stage in COMPONENT_STAGE_TYPES:
            latest[row.stage] = row
    return Evidence(
        blacklist_status=case.blacklist_status,
        government_status=case.government_status,
        stages={
            stage: StageEvidence(
                stage=stage,
                score=float(row.score),
                status=row.status,
                indicators=dict(row.indicators),
            )
            for stage, row in latest.items()
        },
    )


def _failure_evaluation(code: ErrorCode, details: dict[str, Any]) -> Evaluation:
    """Build the stable manual-review evaluation used on engine/config failure."""
    return Evaluation(
        outcome=DecisionOutcome.PENDING_MANUAL_REVIEW,
        overall_score=0.0,
        component_scores=dict.fromkeys(COMPONENTS, 0.0),
        normalized_weights={},
        thresholds={"error": details},
        reason_codes=(code.value,),
        risk_indicators=(),
    )


def _evaluation_row(
    bank_id: uuid.UUID, case_id: uuid.UUID, evaluation: Evaluation
) -> ScoreEvaluation:
    """Create the immutable, PII-free evaluation record."""
    return ScoreEvaluation(
        bank_id=bank_id,
        case_id=case_id,
        outcome=evaluation.outcome,
        overall_score=evaluation.overall_score,
        component_scores=evaluation.component_scores,
        normalized_weights=evaluation.normalized_weights,
        thresholds=evaluation.thresholds,
        reason_codes=list(evaluation.reason_codes),
        risk_indicators=list(evaluation.risk_indicators),
        engine_version=ENGINE_VERSION,
    )


async def _audit_decision(
    session: Any,
    *,
    bank_id: uuid.UUID,
    case_id: uuid.UUID,
    action: AuditAction,
    metadata: dict[str, Any],
) -> None:
    await record(
        session,
        action=action.value,
        target_type="verification_case",
        target_id=case_id,
        bank_id=bank_id,
        actor_type=AuditActorType.SYSTEM,
        metadata=metadata,
    )


async def _finalize_evaluation(
    session: Any,
    *,
    case: VerificationCase,
    bank_id: uuid.UUID,
    evaluation: Evaluation,
) -> str:
    """Persist the final status and VERIFIED Decision exactly once."""
    case_id = case.id
    if evaluation.outcome is DecisionOutcome.VERIFIED:
        from app.modules.decisions.service import create_decision

        reviewer_id = await session.scalar(
            select(ReviewTask.resolved_by)
            .where(
                ReviewTask.case_id == case_id,
                ReviewTask.resolution == ReviewResolution.APPROVED,
                ReviewTask.resolved_by.is_not(None),
            )
            .order_by(ReviewTask.resolved_at.desc())
            .limit(1)
        )
        source = DecisionSource.REVIEWER if reviewer_id is not None else DecisionSource.AUTOMATED

        decision = await create_decision(
            session,
            bank_id=bank_id,
            outcome=DecisionOutcome.VERIFIED,
            reason_codes=list(evaluation.reason_codes),
            breakdown={
                "engine_version": ENGINE_VERSION,
                "component_scores": evaluation.component_scores,
                "normalized_weights": evaluation.normalized_weights,
                "thresholds": evaluation.thresholds,
                "risk_indicators": list(evaluation.risk_indicators),
            },
            case_id=case_id,
            source=source,
            reviewer_user_id=reviewer_id,
        )
        # If signing failed, the decision was downgraded to manual review.
        if decision.decision is DecisionOutcome.VERIFIED:
            await transition_case_status(session, case_id, CaseStatus.VERIFIED)
            verification_session = await session.get(VerificationSession, case.session_id)
            if (
                verification_session is not None
                and verification_session.status is not SessionStatus.COMPLETED
            ):
                transition_session(verification_session, SessionStatus.COMPLETED)
            await _audit_decision(
                session,
                bank_id=bank_id,
                case_id=case_id,
                action=AuditAction.DECISION_VERIFIED,
                metadata={"outcome": evaluation.outcome.value},
            )
            final_status = CaseStatus.VERIFIED
        else:
            await transition_case_status(session, case_id, CaseStatus.PENDING_MANUAL_REVIEW)
            await _audit_decision(
                session,
                bank_id=bank_id,
                case_id=case_id,
                action=AuditAction.SIGNATURE_FAILED,
                metadata={"routed_to": DecisionOutcome.PENDING_MANUAL_REVIEW.value},
            )
            final_status = CaseStatus.PENDING_MANUAL_REVIEW
    else:
        await transition_case_status(session, case_id, CaseStatus.PENDING_MANUAL_REVIEW)
        await _audit_decision(
            session,
            bank_id=bank_id,
            case_id=case_id,
            action=AuditAction.DECISION_MANUAL_REVIEW,
            metadata={
                "reason_codes": list(evaluation.reason_codes),
                "risk_indicators": list(evaluation.risk_indicators),
            },
        )
        final_status = CaseStatus.PENDING_MANUAL_REVIEW
    case.status = final_status
    return final_status.value


async def _run_decision(case_id: uuid.UUID) -> str:
    """Evaluate one ready case in its own tenant scope and locked transaction."""
    async with (
        SessionFactory() as session,
        case_scope_from_case(session, case_id, for_update=True) as case,
    ):
        bank_id = case.bank_id
        if case.status in _DECISION_FINAL_STATUSES:
            return case.status.value
        if case.status not in _DECISION_READY_STATUSES:
            log.warning(
                "decision.status_skipped",
                case_id=str(case_id),
                status=case.status.value,
            )
            return case.status.value

        if case.status is CaseStatus.AUTOMATED_CHECKS_PASSED:
            await transition_case_status(session, case_id, CaseStatus.DECISION_IN_PROGRESS)
            case.status = CaseStatus.DECISION_IN_PROGRESS
            await _audit_decision(
                session,
                bank_id=bank_id,
                case_id=case_id,
                action=AuditAction.DECISION_STARTED,
                metadata={"queue": "default"},
            )

        config_row = (
            await session.execute(select(ScoringConfig).where(ScoringConfig.bank_id == bank_id))
        ).scalar_one_or_none()
        if config_row is None:
            evaluation = _failure_evaluation(
                ErrorCode.SCORING_CONFIG_INVALID,
                {"reason": "missing_scoring_config"},
            )
        else:
            evidence = await _decision_evidence(session, case)
            try:
                config = validate_scoring_config(
                    config_row.weights,
                    config_row.approval_threshold,
                    config_row.decision_thresholds,
                )
                evaluation = evaluate(evidence, config)
                evaluation.thresholds["config_version"] = config_row.version
            except AppError as exc:
                evaluation = _failure_evaluation(
                    ErrorCode.SCORING_CONFIG_INVALID,
                    dict(exc.details or {"reason": exc.code.value}),
                )

        stored = (
            await session.execute(select(ScoreEvaluation).where(ScoreEvaluation.case_id == case_id))
        ).scalar_one_or_none()
        if stored is None:
            session.add(_evaluation_row(bank_id, case_id, evaluation))
            await session.flush()
            await _audit_decision(
                session,
                bank_id=bank_id,
                case_id=case_id,
                action=AuditAction.DECISION_SCORED,
                metadata={
                    "outcome": evaluation.outcome.value,
                    "overall_score": evaluation.overall_score,
                    "reason_codes": list(evaluation.reason_codes),
                },
            )
        else:
            evaluation = Evaluation(
                outcome=stored.outcome,
                overall_score=stored.overall_score,
                component_scores=dict(stored.component_scores),
                normalized_weights=dict(stored.normalized_weights),
                thresholds=dict(stored.thresholds),
                reason_codes=tuple(stored.reason_codes),
                risk_indicators=tuple(stored.risk_indicators),
            )
        result = await _finalize_evaluation(
            session, case=case, bank_id=bank_id, evaluation=evaluation
        )
        await session.commit()
        return result


async def _finalize_decision_failure(case_id: uuid.UUID) -> str:
    """Never auto-approve an unexpected decision-engine failure."""
    async with (
        SessionFactory() as session,
        case_scope_from_case(session, case_id, for_update=True) as case,
    ):
        bank_id = case.bank_id
        if case.status in _DECISION_FINAL_STATUSES:
            return case.status.value
        if case.status not in _DECISION_READY_STATUSES:
            return case.status.value
        evaluation = _failure_evaluation(
            ErrorCode.AI_PROCESSING_FAILURE,
            {"reason": "decision_engine_error"},
        )
        stored = (
            await session.execute(select(ScoreEvaluation).where(ScoreEvaluation.case_id == case_id))
        ).scalar_one_or_none()
        if stored is None:
            session.add(_evaluation_row(bank_id, case_id, evaluation))
        await _audit_decision(
            session,
            bank_id=bank_id,
            case_id=case_id,
            action=AuditAction.DECISION_MANUAL_REVIEW,
            metadata={
                "reason_codes": list(evaluation.reason_codes),
                "risk_indicators": [],
            },
        )
        await transition_case_status(session, case_id, CaseStatus.PENDING_MANUAL_REVIEW)
        case.status = CaseStatus.PENDING_MANUAL_REVIEW
        await session.commit()
        return case.status.value


@celery_app.task(
    name="app.workers.tasks.run_decision",
    bind=True,
    acks_late=True,
    reject_on_worker_lost=True,
)
def run_decision(self: Any, case_id: str) -> str:  # Celery bind parameter
    """Score one ready case on the ``default`` queue and fail safe on errors."""
    del self
    parsed_case = uuid.UUID(case_id)
    try:
        return _run_async(_run_decision(parsed_case))
    except Exception:
        log.exception("decision.engine_failure", case_id=case_id)
        return _run_async(_finalize_decision_failure(parsed_case))


def dispatch_decision(case_id: uuid.UUID) -> None:
    """Watchdog recovery path for a lost decision dispatch."""
    from app.workers.hooks import enqueue_decision

    enqueue_decision(case_id)


_REDISPATCHABLE_STATUSES = frozenset(
    {
        CaseStatus.ID_VERIFICATION_IN_PROGRESS,
        CaseStatus.BIOMETRIC_VERIFICATION_IN_PROGRESS,
        CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS,
        CaseStatus.DECISION_IN_PROGRESS,
    }
)


async def _stuck_case_candidates(
    session: Any, cutoff: datetime
) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """Find stale in-progress cases without trusting a caller-supplied tenant."""
    with platform_scope():
        rows = (
            await session.execute(
                select(VerificationCase.bank_id, VerificationCase.id).where(
                    VerificationCase.status.in_(_REDISPATCHABLE_STATUSES),
                    VerificationCase.updated_at < cutoff,
                )
            )
        ).all()
    return [(row.bank_id, row.id) for row in rows]


async def _redispatch_stuck_cases() -> int:
    """Re-queue lost pipeline runs; fail safe after the configured limit."""
    from app.modules.client import biometric_upload
    from app.modules.client.document_upload import dispatch_id_verification

    settings = get_settings()
    cutoff = datetime.now(UTC) - timedelta(seconds=settings.stuck_case_after_seconds)
    handled = 0

    async with SessionFactory() as session:
        for bank_id, case_id in await _stuck_case_candidates(session, cutoff):
            with tenant_scope(bank_id):
                case = await session.get(VerificationCase, case_id)
                if case is None or case.status not in _REDISPATCHABLE_STATUSES:
                    continue
                if as_utc(case.updated_at) >= cutoff:
                    continue

                if case.redispatch_count >= settings.max_case_redispatches:
                    await transition_case_status(session, case_id, CaseStatus.PENDING_MANUAL_REVIEW)
                    await record(
                        session,
                        action=AuditAction.CASE_REDISPATCH_LIMIT_EXCEEDED.value,
                        target_type="verification_case",
                        target_id=case_id,
                        bank_id=bank_id,
                        actor_type=AuditActorType.SYSTEM,
                        metadata={
                            "reason_code": AI_PROCESSING_FAILURE,
                            "redispatch_count": case.redispatch_count,
                        },
                    )
                else:
                    case.redispatch_count += 1
                    await session.flush()
                    await record(
                        session,
                        action=AuditAction.CASE_REDISPATCHED.value,
                        target_type="verification_case",
                        target_id=case_id,
                        bank_id=bank_id,
                        actor_type=AuditActorType.SYSTEM,
                        metadata={"redispatch_count": case.redispatch_count},
                    )

                    is_biometric = case.status is CaseStatus.BIOMETRIC_VERIFICATION_IN_PROGRESS
                    is_automated = case.status is CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS
                    is_decision = case.status is CaseStatus.DECISION_IN_PROGRESS

                    def dispatch_now(
                        q_bank: uuid.UUID = bank_id,
                        q_case: uuid.UUID = case_id,
                        q_biometric: bool = is_biometric,
                        q_automated: bool = is_automated,
                        q_decision: bool = is_decision,
                    ) -> None:
                        if q_decision:
                            dispatch_decision(q_case)
                        elif q_automated:
                            dispatch_automated_verification(q_bank, q_case)
                        elif q_biometric:
                            biometric_upload.dispatch_biometric_verification(q_bank, q_case)
                        else:
                            dispatch_id_verification(q_bank, q_case)

                    queue_after_commit(session, dispatch_now)
                await session.commit()
            handled += 1

    return handled


@celery_app.task(name="app.workers.tasks.redispatch_stuck_cases")
def redispatch_stuck_cases() -> int:
    """Periodic beat task backing recovery of lost pipeline dispatches."""
    return _run_async(_redispatch_stuck_cases())


async def _expire_sessions() -> int:
    """Mark stale sessions expired (platform-wide maintenance, no tenant)."""
    async with SessionFactory() as session:
        expired = await expire_stale_sessions(session)
        with platform_scope():
            await session.commit()
        return len(expired)


@celery_app.task(name="app.workers.tasks.expire_stale_sessions")
def expire_stale_sessions_task() -> int:
    """Periodic beat task backing lazy, per-request session expiry."""
    return _run_async(_expire_sessions())


async def _cleanup_orphan_documents() -> int:
    """Remove encrypted files that never acquired a metadata row."""
    settings = get_settings()
    store = get_document_store()
    async with SessionFactory() as session:
        deleted = await delete_orphaned_files(
            session,
            store.backend,
            older_than_seconds=settings.document_orphan_cleanup_seconds,
        )
        with platform_scope():
            await session.commit()
        return len(deleted)


@celery_app.task(name="app.workers.tasks.cleanup_orphan_documents")
def cleanup_orphan_documents_task() -> int:
    """Periodic beat task for orphaned encrypted files."""
    return _run_async(_cleanup_orphan_documents())


@celery_app.task(name="app.workers.tasks.deliver_signed_decision", acks_late=True)
def deliver_signed_decision(delivery_id: str) -> bool:
    """First-attempt delivery of one stable outbox row after commit."""
    from app.modules.delivery.service import deliver_one

    return _run_async(deliver_one(uuid.UUID(delivery_id)))


@celery_app.task(name="app.workers.tasks.retry_pending_signatures")
def retry_pending_signatures_task() -> int:
    """Periodic beat task for signing failures and legacy terminal decisions."""
    from app.modules.decisions.service import retry_pending_signatures

    return _run_async(retry_pending_signatures())


@celery_app.task(name="app.workers.tasks.deliver_due_decisions")
def deliver_due_decisions_task() -> int:
    """Periodic beat task that claims and retries due outbox rows."""
    from app.modules.delivery.service import claim_and_deliver_due

    return _run_async(claim_and_deliver_due())
