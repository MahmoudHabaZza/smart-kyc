"""Step 9 automated verification pipeline, routing and privacy tests."""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.disclosure import AUTOMATED_CLIENT_STAGE, assert_no_internal_automated_terms
from app.core.enums import AIStatus, AuditAction, StageType
from app.core.errors import AppError, ErrorCode, TenantAccessDeniedError
from app.db.tenancy import platform_scope, tenant_scope
from app.external.enums import BlacklistScenario, ExternalService, GovernmentScenario
from app.external.scenario_store import set_override
from app.modules.audit.models import AuditLog
from app.modules.cases.models import (
    CaseStageAttempt,
    CaseStatus,
    Document,
    DocumentKind,
    DocumentStatus,
    StageResult,
    VerificationCase,
)
from app.modules.client.security import create_client_token
from app.modules.decisions.models import Decision
from app.modules.scoring.models import ScoringConfig
from app.workers import automated_stages, tasks
from tests.test_step6_pipeline import _seed_case

_FULL_NAME = "Pipeline Test"
_NATIONAL_ID = "12345678901234"
_ADDRESS = "Secret Nile Address"


def _patch_task(
    monkeypatch: pytest.MonkeyPatch, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """Bind the Celery task helper to the per-test database."""
    monkeypatch.setattr(tasks, "SessionFactory", session_factory)


def _patch_fast_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep in-task backoff deterministic and quick in unit tests."""
    settings = get_settings().model_copy(update={"external_retry_backoff_seconds": 0.001})
    monkeypatch.setattr(automated_stages, "get_settings", lambda: settings)


async def _make_case(
    session_factory: async_sessionmaker[AsyncSession],
    bank_id: uuid.UUID,
    *,
    complete: bool = True,
    national_id: str = _NATIONAL_ID,
) -> uuid.UUID:
    """Create a case already handed off to Step 9 with prior evidence intact."""
    case = await _seed_case(
        session_factory,
        bank_id,
        status=CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS,
        national_id=national_id,
    )
    async with session_factory() as session:
        with tenant_scope(bank_id):
            entity = await session.get(VerificationCase, case.id)
            assert entity is not None
            entity.full_name = _FULL_NAME
            entity.address = _ADDRESS
            if complete:
                entity.ocr_data = {"full_name": _FULL_NAME, "national_id": national_id}
                session.add(
                    Document(
                        bank_id=bank_id,
                        case_id=case.id,
                        kind=DocumentKind.ID_PORTRAIT,
                        version=1,
                        attempt_number=1,
                        storage_key=f"{bank_id}/{case.id}/portrait",
                        content_type="image/jpeg",
                        width=640,
                        height=640,
                        size_bytes=128,
                        checksum_sha256="b" * 64,
                        status=DocumentStatus.ACTIVE,
                    )
                )
                for stage in (StageType.ID_RESULT, StageType.BIOMETRIC_RESULT):
                    session.add(
                        StageResult(
                            bank_id=bank_id,
                            case_id=case.id,
                            stage=stage,
                            score=1.0,
                            status=AIStatus.PASS,
                            indicators={},
                            attempt_number=1,
                            provider_name="mock",
                            provider_version="1.0.0",
                        )
                    )
            await session.commit()
    return case.id


async def _set_scenario(
    session_factory: async_sessionmaker[AsyncSession],
    bank_id: uuid.UUID,
    case_id: uuid.UUID,
    service: ExternalService,
    scenario: str,
) -> None:
    async with session_factory() as session:
        with tenant_scope(bank_id):
            await set_override(
                session,
                bank_id=bank_id,
                case_id=case_id,
                service=service,
                scenario=scenario,
            )
            await session.commit()


async def _set_name_only_action(
    session_factory: async_sessionmaker[AsyncSession], bank_id: uuid.UUID, action: str
) -> None:
    async with session_factory() as session:
        with tenant_scope(bank_id):
            config = (
                await session.execute(select(ScoringConfig).where(ScoringConfig.bank_id == bank_id))
            ).scalar_one()
            config.external_thresholds = {
                **config.external_thresholds,
                "blacklist_name_only_action": action,
            }
            await session.commit()


async def _snapshot(
    session_factory: async_sessionmaker[AsyncSession], case_id: uuid.UUID
) -> dict[str, Any]:
    async with session_factory() as session:
        with platform_scope():
            case = await session.get(VerificationCase, case_id)
            assert case is not None
            stages = (
                (
                    await session.execute(
                        select(StageResult)
                        .where(StageResult.case_id == case_id)
                        .order_by(StageResult.created_at)
                    )
                )
                .scalars()
                .all()
            )
            audits = (
                (await session.execute(select(AuditLog).where(AuditLog.target_id == str(case_id))))
                .scalars()
                .all()
            )
            decisions = (
                (await session.execute(select(Decision).where(Decision.case_id == case_id)))
                .scalars()
                .all()
            )
            attempts = (
                (
                    await session.execute(
                        select(CaseStageAttempt).where(CaseStageAttempt.case_id == case_id)
                    )
                )
                .scalars()
                .all()
            )
            return {
                "status": case.status,
                "stage": case.automated_current_stage,
                "failure_codes": list(case.automated_failure_codes),
                "blacklist_status": case.blacklist_status,
                "government_status": case.government_status,
                "stages": list(stages),
                "audits": list(audits),
                "decisions": list(decisions),
                "attempts": list(attempts),
            }


def _stage_names(snapshot: dict[str, Any]) -> list[str]:
    return [
        row.stage.value
        for row in snapshot["stages"]
        if row.stage.value not in {"id_result", "biometric_result"}
    ]


def _actions(snapshot: dict[str, Any]) -> list[str]:
    return [row.action for row in snapshot["audits"]]


def _capture_decision(
    monkeypatch: pytest.MonkeyPatch,
) -> list[uuid.UUID]:
    calls: list[uuid.UUID] = []
    monkeypatch.setattr(automated_stages, "enqueue_decision", calls.append)
    return calls


# --- Stage order and clean outcome -------------------------------------------


async def test_stages_run_in_declared_order_and_finish_at_checks_result(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    _patch_task(monkeypatch, session_factory)
    calls = _capture_decision(monkeypatch)
    case_id = await _make_case(session_factory, seeded["bank_a"])
    bank_id = seeded["bank_a"]

    result = await tasks._run_automated_verification(bank_id, case_id)

    assert result == CaseStatus.AUTOMATED_CHECKS_PASSED.value
    snapshot = await _snapshot(session_factory, case_id)
    assert snapshot["status"] is CaseStatus.AUTOMATED_CHECKS_PASSED
    assert snapshot["stage"] == StageType.AUTOMATED_CHECKS_RESULT.value
    assert snapshot["failure_codes"] == []
    assert snapshot["blacklist_status"] == "clear"
    assert snapshot["government_status"] == "match"
    assert _stage_names(snapshot) == [
        "completeness_check",
        "blacklist_screening",
        "government_check",
        "automated_checks_result",
    ]
    assert [row.status for row in snapshot["stages"][-4:]] == [AIStatus.PASS] * 4
    assert snapshot["decisions"] == []
    assert calls == [case_id]
    assert [stage.name for stage in automated_stages.AUTOMATED_VERIFICATION_STAGES] == [
        StageType.COMPLETENESS_CHECK,
        StageType.BLACKLIST_SCREENING,
        StageType.GOVERNMENT_CHECK,
        StageType.AUTOMATED_CHECKS_RESULT,
    ]


async def test_clean_stage_telemetry_contains_only_codes_counts_and_types(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    _patch_task(monkeypatch, session_factory)
    _capture_decision(monkeypatch)
    case_id = await _make_case(session_factory, seeded["bank_a"])
    assert len((await _snapshot(session_factory, case_id))["stages"]) == 2

    await tasks._run_automated_verification(seeded["bank_a"], case_id)

    snapshot = await _snapshot(session_factory, case_id)
    indicators = {row.stage.value: row.indicators for row in snapshot["stages"]}
    assert indicators["completeness_check"]["missing_checks"] == []
    assert indicators["blacklist_screening"]["blacklist_attempts"] == 1
    assert indicators["blacklist_screening"]["list_types"] == []
    assert indicators["blacklist_screening"]["match_types"] == []
    assert indicators["government_check"]["government_attempts"] == 1
    assert indicators["government_check"]["registry_status"] == "found"
    assert indicators["government_check"]["name_similarity"] == 1.0
    assert indicators["automated_checks_result"]["outcome.kind"] == "passed"
    assert _FULL_NAME not in json.dumps(indicators)
    assert _NATIONAL_ID not in json.dumps(indicators)


# --- Completeness, blacklist and government routing --------------------------


async def test_missing_evidence_routes_to_manual_review_without_external_calls(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    _patch_task(monkeypatch, session_factory)
    _capture_decision(monkeypatch)
    case_id = await _make_case(session_factory, seeded["bank_a"], complete=False)

    result = await tasks._run_automated_verification(seeded["bank_a"], case_id)

    assert result == CaseStatus.PENDING_MANUAL_REVIEW.value
    snapshot = await _snapshot(session_factory, case_id)
    assert snapshot["status"] is CaseStatus.PENDING_MANUAL_REVIEW
    assert _stage_names(snapshot) == ["completeness_check"]
    assert snapshot["failure_codes"] == [ErrorCode.INCOMPLETE_VERIFICATION.value]
    assert AuditAction.COMPLETENESS_INCOMPLETE.value in _actions(snapshot)
    assert AuditAction.AUTOMATED_VERIFICATION_MANUAL_REVIEW.value in _actions(snapshot)
    assert len(snapshot["decisions"]) == 1
    assert snapshot["decisions"][0].reason_codes == [ErrorCode.INCOMPLETE_VERIFICATION.value]


@pytest.mark.parametrize(
    ("scenario", "expected_code"),
    [
        (BlacklistScenario.ID_MATCH.value, ErrorCode.BLACKLIST_MATCH.value),
        (BlacklistScenario.NAME_MATCH.value, ErrorCode.BLACKLIST_MATCH.value),
    ],
)
async def test_hard_blacklist_hits_reject_before_the_registry_is_queried(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
    scenario: str,
    expected_code: str,
) -> None:
    _patch_task(monkeypatch, session_factory)
    calls = _capture_decision(monkeypatch)
    case_id = await _make_case(session_factory, seeded["bank_a"])
    await _set_scenario(
        session_factory, seeded["bank_a"], case_id, ExternalService.BLACKLIST, scenario
    )

    result = await tasks._run_automated_verification(seeded["bank_a"], case_id)

    assert result == CaseStatus.REJECTED.value
    snapshot = await _snapshot(session_factory, case_id)
    assert snapshot["blacklist_status"] == "match"
    assert snapshot["government_status"] == "not_run"
    assert _stage_names(snapshot) == ["completeness_check", "blacklist_screening"]
    assert snapshot["failure_codes"] == [expected_code]
    assert AuditAction.BLACKLIST_MATCH.value in _actions(snapshot)
    assert AuditAction.AUTOMATED_VERIFICATION_REJECTED.value in _actions(snapshot)
    assert snapshot["decisions"][0].reason_codes == [expected_code]
    assert calls == []


async def test_name_only_hit_obeys_the_bank_manual_review_override(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    _patch_task(monkeypatch, session_factory)
    _capture_decision(monkeypatch)
    case_id = await _make_case(session_factory, seeded["bank_a"])
    await _set_name_only_action(session_factory, seeded["bank_a"], "manual_review")
    await _set_scenario(
        session_factory,
        seeded["bank_a"],
        case_id,
        ExternalService.BLACKLIST,
        BlacklistScenario.NAME_MATCH.value,
    )

    result = await tasks._run_automated_verification(seeded["bank_a"], case_id)

    assert result == CaseStatus.PENDING_MANUAL_REVIEW.value
    snapshot = await _snapshot(session_factory, case_id)
    assert snapshot["failure_codes"] == [ErrorCode.BLACKLIST_NAME_ONLY_REVIEW.value]
    assert snapshot["decisions"][0].reason_codes == [ErrorCode.BLACKLIST_NAME_ONLY_REVIEW.value]


@pytest.mark.parametrize(
    ("scenario", "expected_code", "expected_action"),
    [
        (
            GovernmentScenario.NOT_FOUND.value,
            ErrorCode.GOV_RECORD_NOT_FOUND.value,
            AuditAction.GOVERNMENT_RECORD_NOT_FOUND,
        ),
        (
            GovernmentScenario.MISMATCH_NAME.value,
            ErrorCode.GOV_IDENTITY_MISMATCH.value,
            AuditAction.GOVERNMENT_IDENTITY_MISMATCH,
        ),
        (
            GovernmentScenario.PERMANENT_ERROR.value,
            ErrorCode.GOV_VERIFICATION_FAILED.value,
            AuditAction.GOVERNMENT_VERIFICATION_FAILED,
        ),
        (
            GovernmentScenario.INVALID_RESPONSE.value,
            ErrorCode.GOV_VERIFICATION_FAILED.value,
            AuditAction.GOVERNMENT_VERIFICATION_FAILED,
        ),
    ],
)
async def test_non_clean_registry_results_never_auto_approve(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
    scenario: str,
    expected_code: str,
    expected_action: AuditAction,
) -> None:
    _patch_task(monkeypatch, session_factory)
    _capture_decision(monkeypatch)
    case_id = await _make_case(session_factory, seeded["bank_a"])
    await _set_scenario(
        session_factory, seeded["bank_a"], case_id, ExternalService.GOVERNMENT, scenario
    )

    result = await tasks._run_automated_verification(seeded["bank_a"], case_id)

    assert result == CaseStatus.PENDING_MANUAL_REVIEW.value
    snapshot = await _snapshot(session_factory, case_id)
    assert snapshot["status"] is CaseStatus.PENDING_MANUAL_REVIEW
    assert _stage_names(snapshot) == [
        "completeness_check",
        "blacklist_screening",
        "government_check",
    ]
    assert snapshot["failure_codes"] == [expected_code]
    assert expected_action.value in _actions(snapshot)
    assert snapshot["decisions"][0].reason_codes == [expected_code]
    if scenario == GovernmentScenario.NOT_FOUND.value:
        assert snapshot["government_status"] == "not_found"
    elif scenario == GovernmentScenario.MISMATCH_NAME.value:
        assert snapshot["government_status"] == "mismatch"
        assert AuditAction.GOVERNMENT_IDENTITY_MISMATCH.value in _actions(snapshot)
    elif scenario == GovernmentScenario.INVALID_RESPONSE.value:
        assert snapshot["government_status"] == "failed"
    else:
        assert snapshot["government_status"] == "failed"


# --- Retries, counters, idempotency and tenant isolation ----------------------


async def test_transient_failure_retries_in_task_without_consuming_retry_counters(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    _patch_task(monkeypatch, session_factory)
    _patch_fast_retries(monkeypatch)
    _capture_decision(monkeypatch)
    case_id = await _make_case(session_factory, seeded["bank_a"])
    await _set_scenario(
        session_factory,
        seeded["bank_a"],
        case_id,
        ExternalService.GOVERNMENT,
        GovernmentScenario.TEMPORARY_ERROR.value,
    )

    result = await tasks._run_automated_verification(seeded["bank_a"], case_id)

    assert result == CaseStatus.PENDING_MANUAL_REVIEW.value
    snapshot = await _snapshot(session_factory, case_id)
    assert snapshot["failure_codes"] == [ErrorCode.GOV_UNAVAILABLE.value]
    assert _actions(snapshot).count(AuditAction.EXTERNAL_CALL_RETRIED.value) == 2
    government = next(row for row in snapshot["stages"] if row.stage is StageType.GOVERNMENT_CHECK)
    assert government.indicators["government_attempts"] == 3
    assert snapshot["attempts"] == []
    assert snapshot["decisions"][0].breakdown["government_attempts"] == 3


async def test_blacklist_transient_failure_retries_and_routes_to_manual_review(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    _patch_task(monkeypatch, session_factory)
    _patch_fast_retries(monkeypatch)
    _capture_decision(monkeypatch)
    case_id = await _make_case(session_factory, seeded["bank_a"])
    await _set_scenario(
        session_factory,
        seeded["bank_a"],
        case_id,
        ExternalService.BLACKLIST,
        BlacklistScenario.ERROR.value,
    )

    result = await tasks._run_automated_verification(seeded["bank_a"], case_id)

    assert result == CaseStatus.PENDING_MANUAL_REVIEW.value
    snapshot = await _snapshot(session_factory, case_id)
    assert snapshot["blacklist_status"] == "unavailable"
    assert snapshot["government_status"] == "not_run"
    assert snapshot["failure_codes"] == [ErrorCode.BLACKLIST_UNAVAILABLE.value]
    blacklist = next(
        row for row in snapshot["stages"] if row.stage is StageType.BLACKLIST_SCREENING
    )
    assert blacklist.indicators["blacklist_attempts"] == 3
    assert _actions(snapshot).count(AuditAction.EXTERNAL_CALL_RETRIED.value) == 2
    assert snapshot["attempts"] == []


async def test_already_passed_stages_are_skipped_on_safe_redelivery(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    _patch_task(monkeypatch, session_factory)
    calls = _capture_decision(monkeypatch)
    case_id = await _make_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            case = await session.get(VerificationCase, case_id)
            assert case is not None
            for stage in (StageType.COMPLETENESS_CHECK, StageType.BLACKLIST_SCREENING):
                session.add(
                    StageResult(
                        bank_id=seeded["bank_a"],
                        case_id=case_id,
                        stage=stage,
                        score=1.0,
                        status=AIStatus.PASS,
                        indicators={},
                        attempt_number=1,
                        provider_name="mock",
                        provider_version="1.0.0",
                    )
                )
            await session.commit()

    result = await tasks._run_automated_verification(seeded["bank_a"], case_id)

    assert result == CaseStatus.AUTOMATED_CHECKS_PASSED.value
    snapshot = await _snapshot(session_factory, case_id)
    assert _stage_names(snapshot) == [
        "completeness_check",
        "blacklist_screening",
        "government_check",
        "automated_checks_result",
    ]
    assert _actions(snapshot).count(AuditAction.AI_PIPELINE_NOOP.value) == 2
    assert calls == [case_id]


async def test_task_refuses_a_case_owned_by_another_bank(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    _patch_task(monkeypatch, session_factory)
    _capture_decision(monkeypatch)
    case_id = await _make_case(session_factory, seeded["bank_b"])

    with pytest.raises(TenantAccessDeniedError):
        await tasks._run_automated_verification(seeded["bank_a"], case_id)

    snapshot = await _snapshot(session_factory, case_id)
    assert snapshot["status"] is CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS
    assert _stage_names(snapshot) == []


async def test_invalid_external_thresholds_fail_loudly_after_completed_stage_is_durable(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    _patch_task(monkeypatch, session_factory)
    _capture_decision(monkeypatch)
    case_id = await _make_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            config = (
                await session.execute(
                    select(ScoringConfig).where(ScoringConfig.bank_id == seeded["bank_a"])
                )
            ).scalar_one()
            config.external_thresholds = {
                **config.external_thresholds,
                "blacklist_name_only_action": "approve",
            }
            await session.commit()

    with pytest.raises(AppError) as exc:
        await tasks._run_automated_verification(seeded["bank_a"], case_id)

    assert exc.value.code is ErrorCode.EXTERNAL_THRESHOLDS_INVALID
    snapshot = await _snapshot(session_factory, case_id)
    assert snapshot["status"] is CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS
    assert _stage_names(snapshot) == [StageType.COMPLETENESS_CHECK.value]


async def test_automatic_defaults_are_seeded_for_new_banks(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            config = (
                await session.execute(
                    select(ScoringConfig).where(ScoringConfig.bank_id == seeded["bank_a"])
                )
            ).scalar_one()
            assert config.external_thresholds == {
                "gov_name_similarity_min": 0.8,
                "blacklist_name_only_action": "reject",
            }


# --- Audit/telemetry privacy and client leakage ------------------------------


async def test_audits_stage_results_and_decisions_never_contain_personal_data(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    _patch_task(monkeypatch, session_factory)
    _capture_decision(monkeypatch)
    case_id = await _make_case(session_factory, seeded["bank_a"])
    await _set_scenario(
        session_factory,
        seeded["bank_a"],
        case_id,
        ExternalService.GOVERNMENT,
        GovernmentScenario.MISMATCH_NAME.value,
    )

    await tasks._run_automated_verification(seeded["bank_a"], case_id)

    snapshot = await _snapshot(session_factory, case_id)
    assert snapshot["decisions"]
    payload = json.dumps(
        {
            "audits": [row.event_metadata for row in snapshot["audits"]],
            "stages": [row.indicators for row in snapshot["stages"]],
            "decisions": [
                {"reason_codes": row.reason_codes, "breakdown": row.breakdown}
                for row in snapshot["decisions"]
            ],
        }
    )
    for secret in (_FULL_NAME, _NATIONAL_ID, _ADDRESS, "1990-01-01"):
        assert secret not in payload
    assert AuditAction.EXTERNAL_CALL_RETRIED.value not in _actions(snapshot)


@pytest.mark.parametrize(
    ("status", "expected_outcome"),
    [
        (CaseStatus.REJECTED, "VERIFICATION_REJECTED"),
        (CaseStatus.PENDING_MANUAL_REVIEW, "PENDING_REVIEW"),
        (CaseStatus.AUTOMATED_CHECKS_PASSED, "NONE"),
    ],
)
def test_client_session_exposes_only_generic_automated_outcomes(
    api_client: TestClient,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
    status: CaseStatus,
    expected_outcome: str,
) -> None:
    import asyncio

    case = asyncio.run(
        _seed_case(
            session_factory,
            seeded["bank_a"],
            status=CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS,
        )
    )
    token = create_client_token(case.session_id)

    async def mutate() -> None:
        async with session_factory() as session:
            with tenant_scope(seeded["bank_a"]):
                entity = await session.get(VerificationCase, case.id)
                assert entity is not None
                entity.status = status
                entity.full_name = _FULL_NAME
                entity.address = _ADDRESS
                entity.national_id = _NATIONAL_ID
                entity.automated_current_stage = "government_check"
                entity.automated_failure_codes = [
                    ErrorCode.BLACKLIST_MATCH.value,
                    ErrorCode.GOV_IDENTITY_MISMATCH.value,
                ]
                entity.blacklist_status = "match"
                entity.government_status = "mismatch"
                await session.commit()

    asyncio.run(mutate())

    response = api_client.get("/client/session", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["verification_outcome"] == expected_outcome
    assert body["automated_current_stage"] == AUTOMATED_CLIENT_STAGE
    assert "blacklist_status" not in body
    assert "government_status" not in body
    assert "automated_failure_codes" not in body
    serialised = json.dumps(body)
    for secret in (_FULL_NAME, _NATIONAL_ID, _ADDRESS):
        assert secret not in serialised
    for forbidden in ("BLACKLIST_", "GOV_", "INCOMPLETE_", "EXTERNAL_"):
        assert forbidden not in serialised


@pytest.mark.parametrize(
    ("status", "internal_stage", "expected_outcome"),
    [
        (
            CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS,
            StageType.BLACKLIST_SCREENING,
            "NONE",
        ),
        (CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS, StageType.GOVERNMENT_CHECK, "NONE"),
        (CaseStatus.AUTOMATED_CHECKS_PASSED, StageType.AUTOMATED_CHECKS_RESULT, "NONE"),
        (CaseStatus.REJECTED, StageType.BLACKLIST_SCREENING, "VERIFICATION_REJECTED"),
        (CaseStatus.PENDING_MANUAL_REVIEW, StageType.GOVERNMENT_CHECK, "PENDING_REVIEW"),
    ],
)
def test_client_responses_hide_internal_automated_terms_for_every_outcome(
    api_client: TestClient,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
    status: CaseStatus,
    internal_stage: StageType,
    expected_outcome: str,
) -> None:
    import asyncio

    from app.modules.client.router import SessionStatusResponse

    case = asyncio.run(
        _seed_case(
            session_factory,
            seeded["bank_a"],
            status=CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS,
        )
    )
    token = create_client_token(case.session_id)

    async def mutate() -> None:
        async with session_factory() as session:
            with tenant_scope(seeded["bank_a"]):
                entity = await session.get(VerificationCase, case.id)
                assert entity is not None
                entity.status = status
                entity.automated_current_stage = internal_stage.value
                entity.automated_failure_codes = [
                    ErrorCode.BLACKLIST_MATCH.value,
                    ErrorCode.GOV_UNAVAILABLE.value,
                ]
                entity.blacklist_status = "match"
                entity.government_status = "unavailable"
                await session.commit()

    asyncio.run(mutate())

    response = api_client.get("/client/session", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["verification_outcome"] == expected_outcome
    assert body["automated_current_stage"] == AUTOMATED_CLIENT_STAGE
    assert set(body) == set(SessionStatusResponse.model_fields)
    assert_no_internal_automated_terms(body)


def test_real_automated_dispatch_uses_the_default_queue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.workers import hooks

    calls: list[tuple[list[str], str]] = []
    monkeypatch.setattr(
        tasks.run_automated_verification,
        "apply_async",
        lambda *, args, queue: calls.append((args, queue)),
    )
    bank_id = uuid.uuid4()
    case_id = uuid.uuid4()

    hooks.enqueue_automated_verification(case_id, bank_id)

    assert calls == [([str(bank_id), str(case_id)], "default")]


def test_decision_hook_dispatches_the_real_task(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.workers import hooks

    calls: list[Any] = []
    monkeypatch.setattr(
        tasks.run_decision,
        "apply_async",
        lambda *, args, queue: calls.append((args, queue)),
    )
    case_id = uuid.uuid4()

    hooks.enqueue_decision(case_id)

    assert calls == [([str(case_id)], "default")]


def test_watchdog_includes_the_automated_progress_status() -> None:
    from app.workers.tasks import _REDISPATCHABLE_STATUSES

    assert CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS in _REDISPATCHABLE_STATUSES
    assert CaseStatus.DECISION_IN_PROGRESS in _REDISPATCHABLE_STATUSES


async def test_attempt_counters_are_untouched_on_the_clean_path(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    case_id = await _make_case(session_factory, seeded["bank_a"])

    from app.workers.pipeline import PipelineRunner

    async with session_factory() as session:
        await PipelineRunner(automated_stages.AUTOMATED_VERIFICATION_STAGES).run(
            session, bank_id=seeded["bank_a"], case_id=case_id
        )

    async with session_factory() as session:
        with platform_scope():
            count = await session.scalar(
                select(func.count())
                .select_from(CaseStageAttempt)
                .where(CaseStageAttempt.case_id == case_id)
            )
            assert count == 0
