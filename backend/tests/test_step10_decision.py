"""Step 10 scoring engine, decision task and client-exposure tests."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.disclosure import assert_no_internal_automated_terms
from app.core.enums import AIStatus, AuditAction, DecisionOutcome, DecisionSource, StageType
from app.core.errors import AppError, ErrorCode
from app.db.tenancy import platform_scope, tenant_scope
from app.modules.audit.models import AuditLog
from app.modules.cases.models import CaseStatus, StageResult, VerificationCase
from app.modules.client.service import current_step
from app.modules.decisions.models import Decision
from app.modules.decisions.service import _summary
from app.modules.delivery.models import stable_delivery_id
from app.modules.review.models import ReviewOrigin, ReviewResolution, ReviewTask, ReviewTaskStatus
from app.modules.scoring.defaults import (
    DEFAULT_APPROVAL_THRESHOLD,
    DEFAULT_DECISION_THRESHOLDS,
    DEFAULT_SCORING_WEIGHTS,
)
from app.modules.scoring.engine import (
    COMPONENTS,
    Evidence,
    StageEvidence,
    evaluate,
    validate_scoring_config,
)
from app.modules.scoring.models import ScoreEvaluation, ScoringConfig
from app.modules.sessions.models import SessionStatus, VerificationSession
from app.workers import hooks, tasks
from tests.test_step6_pipeline import _seed_case
from tests.test_step8_client import _case_via_api

_FULL_NAME = "Decision Test"
_NATIONAL_ID = "12345678901234"
_ADDRESS = "Secret Nile Address"


@pytest.mark.parametrize(
    ("stage", "expected"),
    [
        (StageType.ID_RESULT, "id_document"),
        (StageType.BIOMETRIC_RESULT, "biometric"),
        (StageType.AUTOMATED_CHECKS_RESULT, "automated_checks"),
    ],
)
async def test_signed_summary_requires_area_terminal_stage_to_pass(
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
    stage: StageType,
    expected: str,
) -> None:
    """A failed terminal gate overrides any earlier passing stage evidence."""
    from app.core.enums import Gender

    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            verification_session = VerificationSession(
                bank_id=seeded["bank_a"],
                token_hash=uuid.uuid4().hex,
                status=SessionStatus.LINKED_TO_CASE,
                expires_at=datetime.now(UTC) + timedelta(minutes=5),
            )
            session.add(verification_session)
            await session.flush()
            case = VerificationCase(
                bank_id=seeded["bank_a"],
                session_id=verification_session.id,
                status=CaseStatus.REJECTED,
                full_name="Summary Test",
                date_of_birth="1990-01-01",
                address="Cairo",
                national_id="12345678901234",
                national_id_blind_index=uuid.uuid4().hex,
                gender=Gender.MALE,
            )
            session.add(case)
            await session.flush()
            session.add(
                StageResult(
                    bank_id=seeded["bank_a"],
                    case_id=case.id,
                    stage=stage,
                    score=0.0,
                    status=AIStatus.FAIL,
                    indicators={},
                    attempt_number=1,
                    provider_name="test",
                    provider_version="1",
                    duration_ms=0,
                )
            )
            await session.flush()
            summary = await _summary(session, case.id)
            assert summary[expected] is False
            assert sum(summary.values()) == 0


def _config(
    *,
    approval_threshold: float = DEFAULT_APPROVAL_THRESHOLD,
    weights: dict[str, float] | None = None,
) -> Any:
    return validate_scoring_config(
        dict(DEFAULT_SCORING_WEIGHTS if weights is None else weights),
        approval_threshold,
        DEFAULT_DECISION_THRESHOLDS,
    )


def _stage(
    stage: StageType,
    score: float,
    indicators: dict[str, Any] | None = None,
) -> StageEvidence:
    return StageEvidence(
        stage=stage,
        score=score,
        status=AIStatus.PASS,
        indicators=indicators or {},
    )


def _evidence(
    *,
    blacklist_status: str = "clear",
    government_status: str = "match",
    include_all: bool = True,
    low_liveness: bool = False,
    risk_indicator: bool = False,
) -> Evidence:
    stages: dict[StageType, StageEvidence] = {
        StageType.IMAGE_QUALITY: _stage(StageType.IMAGE_QUALITY, 0.94),
        StageType.SELFIE_QUALITY: _stage(StageType.SELFIE_QUALITY, 0.94),
        StageType.OCR_EXTRACTION: _stage(StageType.OCR_EXTRACTION, 0.95),
        StageType.DATA_COMPARISON: _stage(StageType.DATA_COMPARISON, 0.96),
        StageType.FORGERY_DETECTION: _stage(
            StageType.FORGERY_DETECTION,
            0.04,
            {"authenticity_indicators": {"value": 0.96, "passed": True}},
        ),
        StageType.LIVENESS: _stage(
            StageType.LIVENESS,
            0.62 if low_liveness else 0.95,
            {"spoof_attempt": {"value": 0.05, "passed": True}},
        ),
        StageType.FACE_MATCH: _stage(
            StageType.FACE_MATCH,
            0.94,
            {
                "face_presence": {"value": 1.0, "passed": True},
                "face_detection": {"value": 1.0, "passed": True},
                "pose": {"value": 0.92, "passed": True},
            },
        ),
    }
    if not include_all:
        stages.pop(StageType.FACE_MATCH)
    if risk_indicator:
        stages[StageType.LIVENESS] = _stage(
            StageType.LIVENESS,
            0.95,
            {"spoof_attempt": {"value": 0.9, "passed": False}},
        )
    return Evidence(
        blacklist_status=blacklist_status,
        government_status=government_status,
        stages=stages,
    )


# --- Pure engine unit tests -----------------------------------------------------


def test_config_validation_normalises_weights_and_preserves_floors() -> None:
    config = _config(weights=dict.fromkeys(COMPONENTS, 0.2))

    assert round(sum(config.weights.values()), 6) == 1.0
    assert config.approval_threshold == DEFAULT_APPROVAL_THRESHOLD
    assert config.component_floors["liveness"] == 0.8


def test_manually_approved_forgery_stage_is_full_authenticity_evidence() -> None:
    evidence = _evidence()
    stages = dict(evidence.stages)
    stages[StageType.FORGERY_DETECTION] = _stage(
        StageType.FORGERY_DETECTION,
        1.0,
        {"manually_passed": True},
    )
    evaluation = evaluate(
        Evidence(
            blacklist_status=evidence.blacklist_status,
            government_status=evidence.government_status,
            stages=stages,
        ),
        _config(),
    )

    assert evaluation.component_scores["forgery_authenticity"] == 1.0
    assert evaluation.outcome is DecisionOutcome.VERIFIED


def test_configured_risk_action_is_snapshotted_and_applied() -> None:
    actions = {
        "image_quality_risk": "manual_review",
        "forgery_risk": "manual_review",
        "liveness_risk": "reject",
        "face_match_risk": "manual_review",
    }
    config = validate_scoring_config(
        dict(DEFAULT_SCORING_WEIGHTS),
        DEFAULT_APPROVAL_THRESHOLD,
        {
            **DEFAULT_DECISION_THRESHOLDS,
            "risk_indicator_actions": actions,
        },
    )
    result = evaluate(_evidence(risk_indicator=True), config)
    assert result.outcome is DecisionOutcome.REJECTED
    assert result.thresholds["risk_indicator_actions"] == actions


@pytest.mark.parametrize(
    "weights",
    [{}, dict.fromkeys(COMPONENTS, 0.0), {**dict.fromkeys(COMPONENTS, 0.1), "extra": 0.1}],
)
def test_invalid_scoring_config_is_stable(weights: dict[str, float]) -> None:
    with pytest.raises(AppError) as exc:
        _config(weights=weights)
    assert exc.value.code is ErrorCode.SCORING_CONFIG_INVALID


def test_engine_rule_order_and_stable_reason_codes() -> None:
    gate = evaluate(
        _evidence(blacklist_status="match"),
        _config(),
    )
    assert gate.outcome is DecisionOutcome.PENDING_MANUAL_REVIEW
    assert gate.reason_codes == (ErrorCode.GATE_NOT_CLEAR.value,)

    incomplete = evaluate(_evidence(include_all=False), _config())
    assert incomplete.reason_codes == (ErrorCode.SCORING_EVIDENCE_INCOMPLETE.value,)
    assert incomplete.thresholds["missing_components"] == ["face_match"]

    floor = evaluate(_evidence(low_liveness=True), _config())
    assert floor.reason_codes == (ErrorCode.SCORING_COMPONENT_FLOOR_FAILED.value,)
    assert floor.thresholds["failed_floors"] == {"liveness": 0.8}

    risk = evaluate(_evidence(risk_indicator=True), _config())
    assert risk.reason_codes == (ErrorCode.SCORING_RISK_INDICATOR_DETECTED.value,)
    assert risk.risk_indicators == ("liveness_risk",)

    low = evaluate(_evidence(), _config(approval_threshold=0.99))
    assert low.reason_codes == (ErrorCode.LOW_OVERALL_SCORE.value,)

    verified = evaluate(_evidence(), _config())
    assert verified.outcome is DecisionOutcome.VERIFIED
    assert verified.reason_codes == ()
    assert verified == evaluate(_evidence(), _config())


# --- Decision task integration tests -------------------------------------------


async def _make_ready_case(
    session_factory: async_sessionmaker[AsyncSession],
    bank_id: uuid.UUID,
    *,
    status: CaseStatus = CaseStatus.AUTOMATED_CHECKS_PASSED,
    blacklist_status: str = "clear",
    government_status: str = "match",
) -> uuid.UUID:
    case = await _seed_case(session_factory, bank_id, status=status)
    async with session_factory() as session:
        with tenant_scope(bank_id):
            entity = await session.get(VerificationCase, case.id)
            assert entity is not None
            entity.full_name = _FULL_NAME
            entity.national_id = _NATIONAL_ID
            entity.address = _ADDRESS
            entity.blacklist_status = blacklist_status
            entity.government_status = government_status
            evidence = _evidence()
            for stage, row in evidence.stages.items():
                session.add(
                    StageResult(
                        bank_id=bank_id,
                        case_id=case.id,
                        stage=stage,
                        score=row.score,
                        status=row.status,
                        indicators=dict(row.indicators),
                        attempt_number=1,
                        provider_name="mock",
                        provider_version="1.0.0",
                    )
                )
            await session.commit()
    return case.id


async def _snapshot(
    session_factory: async_sessionmaker[AsyncSession], case_id: uuid.UUID
) -> dict[str, Any]:
    async with session_factory() as session:
        with platform_scope():
            case = await session.get(VerificationCase, case_id)
            assert case is not None
            verification_session = await session.get(VerificationSession, case.session_id)
            assert verification_session is not None
            evaluations = (
                (
                    await session.execute(
                        select(ScoreEvaluation).where(ScoreEvaluation.case_id == case_id)
                    )
                )
                .scalars()
                .all()
            )
            decisions = (
                (await session.execute(select(Decision).where(Decision.case_id == case_id)))
                .scalars()
                .all()
            )
            audits = (
                (
                    await session.execute(
                        select(AuditLog).where(
                            AuditLog.bank_id == case.bank_id,
                            or_(
                                AuditLog.target_id == str(case_id),
                                AuditLog.target_type.in_(("decision", "decision_delivery")),
                            ),
                        )
                    )
                )
                .scalars()
                .all()
            )
            return {
                "case": case,
                "session": verification_session,
                "evaluations": list(evaluations),
                "decisions": list(decisions),
                "actions": [row.action for row in audits],
            }


@pytest.mark.asyncio
async def test_verified_decision_is_persisted_once_and_stores_no_pii(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    monkeypatch.setattr(tasks, "SessionFactory", session_factory)
    delivered: list[uuid.UUID] = []
    monkeypatch.setattr(hooks, "enqueue_decision_delivery", delivered.append)
    case_id = await _make_ready_case(session_factory, seeded["bank_a"])

    first = await tasks._run_decision(case_id)
    second = await tasks._run_decision(case_id)

    assert first == second == CaseStatus.VERIFIED.value
    snapshot = await _snapshot(session_factory, case_id)
    assert snapshot["case"].status is CaseStatus.VERIFIED
    assert snapshot["session"].status is SessionStatus.COMPLETED
    assert len(snapshot["evaluations"]) == 1
    assert len(snapshot["decisions"]) == 1
    decision = snapshot["decisions"][0]
    assert decision.decision is DecisionOutcome.VERIFIED
    assert decision.source is DecisionSource.AUTOMATED
    assert decision.signature is not None
    assert decision.payload is not None
    assert decision.signing_kid == "sk-6e12d8d8db07b7e5"
    assert delivered == [stable_delivery_id(decision.id)]

    evaluation = snapshot["evaluations"][0]
    assert evaluation.engine_version == "1.0"
    assert set(evaluation.component_scores) == set(COMPONENTS)
    assert round(sum(evaluation.normalized_weights.values()), 6) == 1.0
    blob = json.dumps(evaluation, default=str)
    assert _FULL_NAME not in blob
    assert _NATIONAL_ID not in blob
    assert _ADDRESS not in blob
    assert set(snapshot["actions"]) >= {
        AuditAction.DECISION_STARTED.value,
        AuditAction.DECISION_SCORED.value,
        AuditAction.DECISION_VERIFIED.value,
        AuditAction.DECISION_SIGNED.value,
        AuditAction.DECISION_DELIVERY_QUEUED.value,
    }
    assert snapshot["actions"].count(AuditAction.DECISION_SCORED.value) == 1


@pytest.mark.asyncio
async def test_verified_after_manual_approval_has_manual_decision_source(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    monkeypatch.setattr(tasks, "SessionFactory", session_factory)
    monkeypatch.setattr(hooks, "enqueue_decision_delivery", lambda _delivery_id: None)
    case_id = await _make_ready_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            session.add(
                ReviewTask(
                    bank_id=seeded["bank_a"],
                    case_id=case_id,
                    origin=ReviewOrigin.ID,
                    status=ReviewTaskStatus.RESOLVED,
                    resolution=ReviewResolution.APPROVED,
                    resolved_by=seeded["reviewer_a"],
                    resolved_at=datetime.now(UTC),
                )
            )
            await session.commit()

    assert await tasks._run_decision(case_id) == CaseStatus.VERIFIED.value
    snapshot = await _snapshot(session_factory, case_id)
    decision = snapshot["decisions"][0]
    assert decision.source is DecisionSource.REVIEWER
    assert decision.reviewer_user_id == seeded["reviewer_a"]
    assert '"decision_source":"manual"' in str(decision.payload)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mutate", "reason"),
    [
        (
            lambda row: setattr(row, "approval_threshold", 0.99),
            ErrorCode.LOW_OVERALL_SCORE.value,
        ),
        (
            lambda row: setattr(row, "weights", {}),
            ErrorCode.SCORING_CONFIG_INVALID.value,
        ),
    ],
)
async def test_non_verified_outcomes_route_to_manual_review(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
    mutate: Any,
    reason: str,
) -> None:
    monkeypatch.setattr(tasks, "SessionFactory", session_factory)
    case_id = await _make_ready_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            config = (
                await session.execute(
                    select(ScoringConfig).where(ScoringConfig.bank_id == seeded["bank_a"])
                )
            ).scalar_one()
            mutate(config)
            await session.commit()

    result = await tasks._run_decision(case_id)

    assert result == CaseStatus.PENDING_MANUAL_REVIEW.value
    snapshot = await _snapshot(session_factory, case_id)
    assert snapshot["case"].status is CaseStatus.PENDING_MANUAL_REVIEW
    assert snapshot["decisions"] == []
    assert len(snapshot["evaluations"]) == 1
    assert reason in snapshot["evaluations"][0].reason_codes
    assert AuditAction.DECISION_MANUAL_REVIEW.value in snapshot["actions"]
    assert AuditAction.DECISION_VERIFIED.value not in snapshot["actions"]


@pytest.mark.asyncio
async def test_gates_are_rechecked_inside_the_engine(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    monkeypatch.setattr(tasks, "SessionFactory", session_factory)
    case_id = await _make_ready_case(session_factory, seeded["bank_a"], blacklist_status="match")

    result = await tasks._run_decision(case_id)

    assert result == CaseStatus.PENDING_MANUAL_REVIEW.value
    snapshot = await _snapshot(session_factory, case_id)
    assert snapshot["evaluations"][0].reason_codes == [ErrorCode.GATE_NOT_CLEAR.value]
    assert snapshot["decisions"] == []


@pytest.mark.asyncio
async def test_unexpected_engine_failure_fails_safe(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    monkeypatch.setattr(tasks, "SessionFactory", session_factory)
    case_id = await _make_ready_case(session_factory, seeded["bank_a"])

    result = await tasks._finalize_decision_failure(case_id)

    assert result == CaseStatus.PENDING_MANUAL_REVIEW.value
    snapshot = await _snapshot(session_factory, case_id)
    assert snapshot["case"].status is CaseStatus.PENDING_MANUAL_REVIEW
    assert snapshot["decisions"] == []
    assert snapshot["evaluations"][0].reason_codes == [ErrorCode.AI_PROCESSING_FAILURE.value]


def test_decision_task_routing_and_watchdog_hook(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.workers.celery import celery_app

    assert celery_app.conf.task_routes["app.workers.tasks.run_decision"] == {"queue": "default"}
    calls: list[uuid.UUID] = []
    monkeypatch.setattr(hooks, "enqueue_decision", calls.append)
    case_id = uuid.uuid4()

    tasks.dispatch_decision(case_id)

    assert calls == [case_id]


# --- Client exposure tests ------------------------------------------------------


def test_verified_client_payload_has_no_scoring_disclosure(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    token, case_id = _case_via_api(api_client, bank_api_keys["a"].reveal())

    async def _mark_verified() -> None:
        async with session_factory() as session:
            with tenant_scope(seeded["bank_a"]):
                case = await session.get(VerificationCase, case_id)
                assert case is not None
                case.status = CaseStatus.VERIFIED
                verification_session = await session.get(VerificationSession, case.session_id)
                assert verification_session is not None
                verification_session.status = SessionStatus.COMPLETED
                await session.commit()

    import asyncio

    asyncio.run(_mark_verified())

    response = api_client.get("/client/session", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["case_status"] == CaseStatus.VERIFIED.value
    assert body["current_step"] == "completed"
    assert body["verification_outcome"] == "VERIFIED"
    assert body["required_action"] == "NONE"
    assert_no_internal_automated_terms(body)


def test_decision_in_progress_is_a_generic_wait_step() -> None:
    assert current_step(SessionStatus.LINKED_TO_CASE, CaseStatus.DECISION_IN_PROGRESS) == (
        "verification_in_progress"
    )
