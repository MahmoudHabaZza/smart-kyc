"""Step 8 mock-only biometric pipeline: branches, routing and privacy tests."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from io import BytesIO
from typing import Any

import pytest
from fastapi import UploadFile
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.datastructures import Headers
from starlette.requests import Request

from app.ai.scenario_store import ALL_COMPONENTS, AiScenarioOverride, set_override
from app.ai.scenarios import MockScenario
from app.core.config import get_settings
from app.core.enums import (
    AIStatus,
    AuditAction,
    DocumentKind,
    DocumentStatus,
    StageType,
)
from app.core.errors import AppError, ErrorCode, FileErrorCode, TenantAccessDeniedError
from app.db.tenancy import platform_scope, tenant_scope
from app.modules.audit.models import AuditLog
from app.modules.cases.models import (
    CaseStageAttempt,
    CaseStatus,
    Document,
    ResubmissionGroup,
    StageResult,
    VerificationCase,
)
from app.modules.client import biometric_upload
from app.modules.client.correction import PersonalInfoCorrection  # noqa: F401
from app.modules.decisions.models import Decision
from app.modules.scoring.models import BiometricThreshold, ScoringConfig
from app.modules.sessions.models import VerificationSession
from app.storage.service import EncryptedFileStore
from app.workers import biometric_stages, pipeline, tasks
from tests.test_step8_client import (
    _case_via_api,
    _headers,
    _png_bytes,
    _prepare_biometric_case,
    _start,
    _upload,
)

_STAGE_ORDER = ("selfie_quality", "liveness", "face_match", "biometric_result")
_VALID_ID = "29505011412379"
_NAME = "Ahmed Mohamed"


def _patch_task(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
) -> None:
    monkeypatch.setattr(tasks, "SessionFactory", session_factory)
    monkeypatch.setattr(tasks, "get_document_store", lambda: document_store)


def _selfie_upload_file(data: bytes) -> UploadFile:
    return UploadFile(
        file=BytesIO(data),
        filename="selfie.png",
        headers=Headers({"content-type": "image/png"}),
    )


def _selfie_request() -> Request:
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/client/selfie",
            "raw_path": b"/client/selfie",
            "query_string": b"",
            "headers": [(b"host", b"testserver")],
            "client": ("127.0.0.1", 50000),
            "server": ("testserver", 80),
            "scheme": "http",
        }
    )


async def _setup_case(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
    *,
    bank: str = "a",
) -> tuple[str, uuid.UUID, uuid.UUID]:
    token, case_id = _case_via_api(
        api_client,
        bank_api_keys[bank],
        return_url=f"https://bank-{bank}.example/return",
    )
    bank_id = seeded[f"bank_{bank}"]
    await _prepare_biometric_case(session_factory, document_store, bank_id, case_id)
    assert _start(api_client, token).status_code == 200
    return token, case_id, bank_id


async def _set_scenario(
    session_factory: async_sessionmaker[AsyncSession],
    bank_id: uuid.UUID,
    case_id: uuid.UUID,
    scenario: MockScenario,
    *,
    component: str = ALL_COMPONENTS,
) -> None:
    async with session_factory() as session:
        with tenant_scope(bank_id):
            await set_override(
                session,
                bank_id=bank_id,
                case_id=case_id,
                component=component,
                scenario=scenario,
            )
            await session.commit()


async def _clear_scenario(
    session_factory: async_sessionmaker[AsyncSession],
    bank_id: uuid.UUID,
    case_id: uuid.UUID,
) -> None:
    async with session_factory() as session:
        with tenant_scope(bank_id):
            await session.execute(
                delete(AiScenarioOverride).where(
                    AiScenarioOverride.bank_id == bank_id,
                    AiScenarioOverride.case_id == case_id,
                )
            )
            await session.commit()


async def _run(bank_id: uuid.UUID, case_id: uuid.UUID) -> str:
    return await tasks._run_biometric_verification(bank_id, case_id)


def _expected_snapshot_status(expected: CaseStatus) -> CaseStatus:
    """A clean biometric pass now hands off to Step 9 atomically."""
    if expected is CaseStatus.BIOMETRIC_VERIFICATION_PASSED:
        return CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS
    return expected


def _expected_run_status(expected: CaseStatus) -> str:
    return _expected_snapshot_status(expected).value


async def _snapshot(
    session_factory: async_sessionmaker[AsyncSession], bank_id: uuid.UUID, case_id: uuid.UUID
) -> dict[str, Any]:
    async with session_factory() as session:
        with tenant_scope(bank_id):
            case = await session.get(VerificationCase, case_id)
            assert case is not None
            return {
                "status": case.status,
                "stage": case.biometric_current_stage,
                "codes": list(case.biometric_failure_codes),
                "group": case.resubmission_group,
                "uploads": case.selfie_upload_count,
            }


async def _stage_rows(
    session_factory: async_sessionmaker[AsyncSession], case_id: uuid.UUID
) -> list[dict[str, Any]]:
    async with session_factory() as session:
        with platform_scope():
            rows = (
                (
                    await session.execute(
                        select(StageResult)
                        .where(StageResult.case_id == case_id)
                        .order_by(StageResult.created_at, StageResult.id)
                    )
                )
                .scalars()
                .all()
            )
            ordered = sorted(
                (row for row in rows if row.stage.value in _STAGE_ORDER),
                key=lambda row: _STAGE_ORDER.index(row.stage.value),
            )
            return [
                {
                    "stage": row.stage.value,
                    "status": row.status,
                    "score": row.score,
                    "indicators": row.indicators,
                    "error_code": row.error_code,
                }
                for row in ordered
            ]


async def _audits(
    session_factory: async_sessionmaker[AsyncSession], case_id: uuid.UUID
) -> list[dict[str, Any]]:
    async with session_factory() as session:
        with platform_scope():
            rows = (
                (
                    await session.execute(
                        select(AuditLog)
                        .where(AuditLog.target_id == str(case_id))
                        .order_by(AuditLog.sequence_number)
                    )
                )
                .scalars()
                .all()
            )
            return [{"action": row.action, "metadata": row.event_metadata} for row in rows]


async def _attempts(
    session_factory: async_sessionmaker[AsyncSession], bank_id: uuid.UUID, case_id: uuid.UUID
) -> dict[str, int]:
    async with session_factory() as session:
        with tenant_scope(bank_id):
            rows = (
                (
                    await session.execute(
                        select(CaseStageAttempt).where(CaseStageAttempt.case_id == case_id)
                    )
                )
                .scalars()
                .all()
            )
            return {row.stage.value: row.attempts for row in rows}


async def test_end_to_end_happy_path_has_no_pii_or_score_leakage(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_task(monkeypatch, session_factory, document_store)
    hooks: list[tuple[uuid.UUID, uuid.UUID]] = []
    monkeypatch.setattr(
        pipeline,
        "enqueue_automated_verification",
        lambda case_id, bank_id: hooks.append((case_id, bank_id)),
    )
    token, case_id, bank_id = await _setup_case(
        api_client, bank_api_keys, seeded, session_factory, document_store
    )
    uploaded = _upload(api_client, token, _png_bytes())
    assert uploaded.status_code == 200, uploaded.text

    assert await _run(bank_id, case_id) == CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS.value
    snapshot = await _snapshot(session_factory, bank_id, case_id)
    assert snapshot["status"] is CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS
    assert snapshot["stage"] == "biometric_result"
    assert snapshot["codes"] == []

    rows = await _stage_rows(session_factory, case_id)
    assert [row["stage"] for row in rows] == list(_STAGE_ORDER)
    assert all(row["status"] is AIStatus.PASS for row in rows)
    face_match = next(row for row in rows if row["stage"] == "face_match")
    assert face_match["indicators"]["similarity"]["value"] == face_match["score"]
    assert face_match["score"] > 0

    audits = await _audits(session_factory, case_id)
    actions = [row["action"] for row in audits]
    assert actions.count(AuditAction.BIOMETRIC_STAGE_STARTED.value) == 4
    for action in (
        AuditAction.SELFIE_QUALITY_PASSED,
        AuditAction.LIVENESS_PASSED,
        AuditAction.FACE_MATCH_PASSED,
        AuditAction.BIOMETRIC_RESULT_PASSED,
        AuditAction.BIOMETRIC_VERIFICATION_PASSED,
        AuditAction.BIOMETRIC_AUTOMATED_HANDOFF,
    ):
        assert action.value in actions
    assert hooks == [(case_id, bank_id)]
    serialised = json.dumps(audits)
    assert _NAME not in serialised
    assert _VALID_ID not in serialised
    assert "similarity" not in serialised
    assert "storage_key" not in serialised

    progress = api_client.get("/client/session", headers=_headers(token)).json()
    assert progress["required_action"] == "WAIT"
    assert progress["biometric_current_stage"] == "biometric_result"
    assert progress["biometric_failure_codes"] == []
    assert progress["total_selfie_uploads"] == 1
    assert "similarity" not in json.dumps(progress)
    assert "storage_key" not in json.dumps(progress)
    assert _VALID_ID not in json.dumps(progress)


@pytest.mark.parametrize(
    ("scenario", "expected_code"),
    [
        (MockScenario.SELFIE_NO_FACE, ErrorCode.SELFIE_NO_FACE.value),
        (MockScenario.SELFIE_FACE_NOT_VISIBLE, ErrorCode.SELFIE_FACE_NOT_VISIBLE.value),
        (MockScenario.SELFIE_LOW_RESOLUTION, ErrorCode.SELFIE_LOW_RESOLUTION.value),
        (MockScenario.SELFIE_POOR_LIGHTING, ErrorCode.SELFIE_TOO_DARK.value),
        (MockScenario.SELFIE_BLURRY, ErrorCode.SELFIE_BLURRY.value),
        (MockScenario.SELFIE_FACE_NOT_CENTERED, ErrorCode.SELFIE_FACE_OFF_CENTER.value),
    ],
)
async def test_every_selfie_quality_code_retries_with_biometric_group(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
    monkeypatch: pytest.MonkeyPatch,
    scenario: MockScenario,
    expected_code: str,
) -> None:
    _patch_task(monkeypatch, session_factory, document_store)
    token, case_id, bank_id = await _setup_case(
        api_client, bank_api_keys, seeded, session_factory, document_store
    )
    assert _upload(api_client, token, _png_bytes()).status_code == 200
    await _set_scenario(session_factory, bank_id, case_id, scenario)

    assert await _run(bank_id, case_id) == CaseStatus.RESUBMISSION_REQUIRED.value
    snapshot = await _snapshot(session_factory, bank_id, case_id)
    assert snapshot["status"] is CaseStatus.RESUBMISSION_REQUIRED
    assert snapshot["group"] == ResubmissionGroup.BIOMETRIC.value
    assert snapshot["codes"] == [expected_code]
    assert [row["stage"] for row in await _stage_rows(session_factory, case_id)] == [
        "selfie_quality"
    ]
    assert await _attempts(session_factory, bank_id, case_id) == {"selfie_quality": 1}
    actions = [row["action"] for row in await _audits(session_factory, case_id)]
    assert AuditAction.SELFIE_QUALITY_FAILED.value in actions
    assert AuditAction.BIOMETRIC_VERIFICATION_RESUBMISSION_REQUIRED.value in actions


async def test_borderline_selfie_quality_is_manual_review_not_rejection(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_task(monkeypatch, session_factory, document_store)
    token, case_id, bank_id = await _setup_case(
        api_client, bank_api_keys, seeded, session_factory, document_store
    )
    assert _upload(api_client, token, _png_bytes()).status_code == 200
    await _set_scenario(session_factory, bank_id, case_id, MockScenario.SELFIE_QUALITY_BORDERLINE)

    assert await _run(bank_id, case_id) == CaseStatus.PENDING_MANUAL_REVIEW.value
    snapshot = await _snapshot(session_factory, bank_id, case_id)
    assert snapshot["codes"] == [ErrorCode.SELFIE_QUALITY_INSUFFICIENT.value]
    assert snapshot["group"] is None
    assert await _attempts(session_factory, bank_id, case_id) == {}
    actions = [row["action"] for row in await _audits(session_factory, case_id)]
    assert AuditAction.BIOMETRIC_VERIFICATION_MANUAL_REVIEW.value in actions


@pytest.mark.parametrize(
    ("scenario", "expected_status", "expected_code", "expected_attempts"),
    [
        (
            MockScenario.LIVENESS_SUSPICIOUS,
            CaseStatus.PENDING_MANUAL_REVIEW,
            ErrorCode.LIVENESS_SUSPECTED.value,
            0,
        ),
        (
            MockScenario.LIVENESS_BORDERLINE,
            CaseStatus.RESUBMISSION_REQUIRED,
            ErrorCode.LIVENESS_UNCERTAIN.value,
            1,
        ),
    ],
)
async def test_liveness_branches(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
    monkeypatch: pytest.MonkeyPatch,
    scenario: MockScenario,
    expected_status: CaseStatus,
    expected_code: str,
    expected_attempts: int,
) -> None:
    _patch_task(monkeypatch, session_factory, document_store)
    token, case_id, bank_id = await _setup_case(
        api_client, bank_api_keys, seeded, session_factory, document_store
    )
    assert _upload(api_client, token, _png_bytes()).status_code == 200
    await _set_scenario(session_factory, bank_id, case_id, scenario)

    assert await _run(bank_id, case_id) == _expected_run_status(expected_status)
    snapshot = await _snapshot(session_factory, bank_id, case_id)
    assert snapshot["status"] is _expected_snapshot_status(expected_status)
    assert snapshot["codes"] == [expected_code]
    attempts = await _attempts(session_factory, bank_id, case_id)
    assert attempts.get("liveness_face_match", 0) == expected_attempts
    assert [row["stage"] for row in await _stage_rows(session_factory, case_id)] == [
        "selfie_quality",
        "liveness",
    ]


@pytest.mark.parametrize(
    ("scenario", "expected_status", "expected_code", "expected_attempts"),
    [
        (
            MockScenario.FACE_LOW,
            CaseStatus.RESUBMISSION_REQUIRED,
            ErrorCode.FACE_MISMATCH.value,
            1,
        ),
        (
            MockScenario.FACE_AMBIGUOUS,
            CaseStatus.PENDING_MANUAL_REVIEW,
            ErrorCode.FACE_MATCH_AMBIGUOUS.value,
            0,
        ),
        (
            MockScenario.NO_FACE_FOUND,
            CaseStatus.RESUBMISSION_REQUIRED,
            ErrorCode.FACE_NOT_DETECTED.value,
            1,
        ),
    ],
)
async def test_face_match_branches_and_similarity_telemetry(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
    monkeypatch: pytest.MonkeyPatch,
    scenario: MockScenario,
    expected_status: CaseStatus,
    expected_code: str,
    expected_attempts: int,
) -> None:
    _patch_task(monkeypatch, session_factory, document_store)
    token, case_id, bank_id = await _setup_case(
        api_client, bank_api_keys, seeded, session_factory, document_store
    )
    assert _upload(api_client, token, _png_bytes()).status_code == 200
    await _set_scenario(session_factory, bank_id, case_id, scenario)

    assert await _run(bank_id, case_id) == _expected_run_status(expected_status)
    snapshot = await _snapshot(session_factory, bank_id, case_id)
    assert snapshot["status"] is _expected_snapshot_status(expected_status)
    assert snapshot["codes"] == [expected_code]
    rows = await _stage_rows(session_factory, case_id)
    assert [row["stage"] for row in rows] == ["selfie_quality", "liveness", "face_match"]
    face_match = next(row for row in rows if row["stage"] == "face_match")
    assert face_match["indicators"]["similarity"]["value"] == face_match["score"]
    attempts = await _attempts(session_factory, bank_id, case_id)
    assert attempts.get("liveness_face_match", 0) == expected_attempts
    audit_text = json.dumps(await _audits(session_factory, case_id))
    assert "similarity" not in audit_text


@pytest.mark.parametrize(
    ("component", "scenario"),
    [
        ("image_quality", MockScenario.ERROR),
        ("image_quality", MockScenario.TIMEOUT),
        ("liveness", MockScenario.ERROR),
        ("face_match", MockScenario.TIMEOUT),
    ],
)
async def test_provider_error_and_timeout_never_pass(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
    monkeypatch: pytest.MonkeyPatch,
    component: str,
    scenario: MockScenario,
) -> None:
    _patch_task(monkeypatch, session_factory, document_store)
    if scenario is MockScenario.TIMEOUT:
        monkeypatch.setattr(get_settings(), "ai_call_timeout_seconds", 0.01)
    token, case_id, bank_id = await _setup_case(
        api_client, bank_api_keys, seeded, session_factory, document_store
    )
    assert _upload(api_client, token, _png_bytes()).status_code == 200
    await _set_scenario(session_factory, bank_id, case_id, scenario, component=component)

    assert await _run(bank_id, case_id) == CaseStatus.PENDING_MANUAL_REVIEW.value
    snapshot = await _snapshot(session_factory, bank_id, case_id)
    assert snapshot["codes"] == [ErrorCode.AI_PROCESSING_FAILURE.value]
    rows = await _stage_rows(session_factory, case_id)
    assert rows[-1]["status"] is AIStatus.ERROR
    assert rows[-1]["error_code"] == ErrorCode.AI_PROCESSING_FAILURE.value
    assert all(row["stage"] != "biometric_result" for row in rows)
    actions = [row["action"] for row in await _audits(session_factory, case_id)]
    assert AuditAction.BIOMETRIC_VERIFICATION_MANUAL_REVIEW.value in actions


async def test_shared_counter_exhaustion_rejects_once(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_task(monkeypatch, session_factory, document_store)
    token, case_id, bank_id = await _setup_case(
        api_client, bank_api_keys, seeded, session_factory, document_store
    )
    assert _upload(api_client, token, _png_bytes()).status_code == 200
    await _set_scenario(
        session_factory, bank_id, case_id, MockScenario.LIVENESS_BORDERLINE, component="liveness"
    )
    assert await _run(bank_id, case_id) == CaseStatus.RESUBMISSION_REQUIRED.value

    assert _upload(api_client, token, _png_bytes()).status_code == 200
    await _set_scenario(
        session_factory, bank_id, case_id, MockScenario.FACE_LOW, component="face_match"
    )
    assert await _run(bank_id, case_id) == CaseStatus.RESUBMISSION_REQUIRED.value
    assert (await _attempts(session_factory, bank_id, case_id))["liveness_face_match"] == 2

    assert _upload(api_client, token, _png_bytes()).status_code == 200
    assert await _run(bank_id, case_id) == CaseStatus.REJECTED.value
    assert (await _attempts(session_factory, bank_id, case_id))["liveness_face_match"] == 3

    async with session_factory() as session:
        with tenant_scope(bank_id):
            decision = (
                await session.execute(select(Decision).where(Decision.case_id == case_id))
            ).scalar_one()
            assert decision.reason_codes[0] == ErrorCode.RETRY_LIMIT_EXCEEDED.value
            assert decision.signature is not None
            assert decision.payload is not None
            assert decision.signed_at is not None
    actions = [row["action"] for row in await _audits(session_factory, case_id)]
    assert actions.count(AuditAction.RETRY_LIMIT_EXCEEDED.value) == 1
    blocked = _upload(api_client, token, _png_bytes())
    assert blocked.json()["error"]["code"] == ErrorCode.BIOMETRIC_NOT_ALLOWED.value


async def test_third_borderline_liveness_attempt_rejects(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A borderline liveness result retries; the third attempt rejects directly."""
    _patch_task(monkeypatch, session_factory, document_store)
    token, case_id, bank_id = await _setup_case(
        api_client, bank_api_keys, seeded, session_factory, document_store
    )
    await _set_scenario(
        session_factory, bank_id, case_id, MockScenario.LIVENESS_BORDERLINE, component="liveness"
    )

    for attempt in (1, 2):
        assert _upload(api_client, token, _png_bytes()).status_code == 200
        assert await _run(bank_id, case_id) == CaseStatus.RESUBMISSION_REQUIRED.value
        snapshot = await _snapshot(session_factory, bank_id, case_id)
        assert snapshot["codes"] == [ErrorCode.LIVENESS_UNCERTAIN.value]
        assert snapshot["group"] == ResubmissionGroup.BIOMETRIC.value
        attempts = await _attempts(session_factory, bank_id, case_id)
        assert attempts["liveness_face_match"] == attempt

    assert _upload(api_client, token, _png_bytes()).status_code == 200
    assert await _run(bank_id, case_id) == CaseStatus.REJECTED.value
    assert (await _attempts(session_factory, bank_id, case_id))["liveness_face_match"] == 3
    async with session_factory() as session:
        with tenant_scope(bank_id):
            decision = (
                await session.execute(select(Decision).where(Decision.case_id == case_id))
            ).scalar_one()
            assert decision.reason_codes[0] == ErrorCode.RETRY_LIMIT_EXCEEDED.value
            assert decision.signature is not None
            assert decision.payload is not None


async def test_new_selfie_restarts_entire_pipeline(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_task(monkeypatch, session_factory, document_store)
    # This test runs the pipeline directly against in-memory SQLite; do not
    # let its after-commit automated-check handoff contact the real Redis URL.
    monkeypatch.setattr(pipeline, "enqueue_automated_verification", lambda *_args: None)
    token, case_id, bank_id = await _setup_case(
        api_client, bank_api_keys, seeded, session_factory, document_store
    )
    first_upload = _upload(api_client, token, _png_bytes())
    assert first_upload.status_code == 200
    first_id = uuid.UUID(first_upload.json()["document_id"])
    await _set_scenario(session_factory, bank_id, case_id, MockScenario.LOW_QUALITY)
    assert await _run(bank_id, case_id) == CaseStatus.RESUBMISSION_REQUIRED.value

    await _clear_scenario(session_factory, bank_id, case_id)
    second_upload = _upload(api_client, token, _png_bytes((500, 500)))
    assert second_upload.status_code == 200
    assert second_upload.json()["version"] == 2
    assert await _run(bank_id, case_id) == CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS.value

    rows = await _stage_rows(session_factory, case_id)
    assert [row["stage"] for row in rows] == [
        "selfie_quality",
        "selfie_quality",
        "liveness",
        "face_match",
        "biometric_result",
    ]
    snapshot = await _snapshot(session_factory, bank_id, case_id)
    assert snapshot["codes"] == []
    assert snapshot["uploads"] == 2
    async with session_factory() as session:
        with tenant_scope(bank_id):
            old = await session.get(Document, first_id)
            assert old is not None
            assert old.status is DocumentStatus.SUPERSEDED
            active = (
                await session.execute(
                    select(Document).where(
                        Document.case_id == case_id,
                        Document.kind == DocumentKind.SELFIE,
                        Document.status == DocumentStatus.ACTIVE,
                    )
                )
            ).scalar_one()
            assert active.version == 2
            assert active.delete_after is not None
            assert active.is_encrypted is True


async def test_duplicate_selfie_hash_is_scoped_to_one_bank(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        biometric_upload, "dispatch_biometric_verification", lambda bank_id, case_id: None
    )
    token_a, case_a, bank_a = await _setup_case(
        api_client, bank_api_keys, seeded, session_factory, document_store
    )
    assert _upload(api_client, token_a, _png_bytes((610, 610))).status_code == 200

    async with session_factory() as session:
        with tenant_scope(bank_a):
            checksum = (
                await session.execute(
                    select(Document.checksum_sha256).where(
                        Document.case_id == case_a, Document.kind == DocumentKind.SELFIE
                    )
                )
            ).scalar_one()

    token_a2, _case_a2, _ = await _setup_case(
        api_client, bank_api_keys, seeded, session_factory, document_store
    )
    same_bank = _upload(api_client, token_a2, _png_bytes((610, 610)))
    assert same_bank.status_code == 200
    assert same_bank.json()["duplicate_selfie_hash"] is True

    token_b, case_b, bank_b = await _setup_case(
        api_client, bank_api_keys, seeded, session_factory, document_store, bank="b"
    )
    async with session_factory() as session:
        with tenant_scope(bank_b):
            written = await document_store.write(bank_b, case_b, b"foreign-bank-selfie")
            session.add(
                Document(
                    bank_id=bank_b,
                    case_id=case_b,
                    kind=DocumentKind.SELFIE,
                    version=1,
                    attempt_number=1,
                    storage_key=written.storage_key,
                    key_version=written.key_version,
                    content_type="image/jpeg",
                    width=100,
                    height=100,
                    size_bytes=20,
                    checksum_sha256=checksum,
                    status=DocumentStatus.ACTIVE,
                    delete_after=datetime.now(UTC) + timedelta(days=90),
                )
            )
            await session.commit()
    other_bank = _upload(api_client, token_b, _png_bytes((610, 610)))
    assert other_bank.status_code == 200
    assert other_bank.json()["duplicate_selfie_hash"] is False


async def test_total_selfie_upload_cap_counts_every_attempt(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "max_total_selfie_uploads", 2)
    token, case_id, bank_id = await _setup_case(
        api_client, bank_api_keys, seeded, session_factory, document_store
    )
    assert _upload(api_client, token, _png_bytes()).status_code == 200
    assert _upload(api_client, token, b"not-an-image").status_code == 400
    over_cap = _upload(api_client, token, _png_bytes())
    assert over_cap.status_code == 409
    assert over_cap.json()["error"]["code"] == ErrorCode.TOTAL_UPLOAD_LIMIT_EXCEEDED.value
    snapshot = await _snapshot(session_factory, bank_id, case_id)
    assert snapshot["uploads"] == 3
    progress = api_client.get("/client/session", headers=_headers(token)).json()
    assert progress["total_selfie_uploads"] == 3
    assert progress["required_action"] == "NONE"
    actions = [row["action"] for row in await _audits(session_factory, case_id)]
    assert AuditAction.BIOMETRIC_TOTAL_UPLOAD_LIMIT_EXCEEDED.value in actions


async def test_biometric_thresholds_are_per_bank_and_id_gates_untouched(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_task(monkeypatch, session_factory, document_store)
    token_a, case_a, bank_a = await _setup_case(
        api_client, bank_api_keys, seeded, session_factory, document_store
    )
    token_b, case_b, bank_b = await _setup_case(
        api_client, bank_api_keys, seeded, session_factory, document_store, bank="b"
    )
    async with session_factory() as session:
        with tenant_scope(bank_b):
            config = (
                await session.execute(select(ScoringConfig).where(ScoringConfig.bank_id == bank_b))
            ).scalar_one()
            config.id_thresholds = {**config.id_thresholds, "image_blur_min": 0.99}
            await session.commit()
    async with session_factory() as session:
        with platform_scope():
            rows = (
                (
                    await session.execute(
                        select(BiometricThreshold).where(
                            BiometricThreshold.bank_id.in_((bank_a, bank_b))
                        )
                    )
                )
                .scalars()
                .all()
            )
            before = {row.bank_id: dict(row.thresholds) for row in rows}
            bank_b_row = next(row for row in rows if row.bank_id == bank_b)
            bank_b_row.thresholds = {
                **bank_b_row.thresholds,
                "face_match_ambiguous_min": 0.95,
                "face_match_match_min": 0.99,
            }
            await session.commit()
            before[bank_b] = dict(bank_b_row.thresholds)

    for token, case_id in ((token_a, case_a), (token_b, case_b)):
        assert _upload(api_client, token, _png_bytes()).status_code == 200
        await _set_scenario(
            session_factory,
            bank_a if case_id == case_a else bank_b,
            case_id,
            MockScenario.FACE_AMBIGUOUS,
        )
    assert await _run(bank_a, case_a) == CaseStatus.PENDING_MANUAL_REVIEW.value
    assert await _run(bank_b, case_b) == CaseStatus.RESUBMISSION_REQUIRED.value
    assert (await _snapshot(session_factory, bank_b, case_b))["codes"] == [
        ErrorCode.FACE_MISMATCH.value
    ]
    async with session_factory() as session:
        with platform_scope():
            rows = (
                (
                    await session.execute(
                        select(BiometricThreshold).where(
                            BiometricThreshold.bank_id.in_((bank_a, bank_b))
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert {row.bank_id: dict(row.thresholds) for row in rows} == before
        with tenant_scope(bank_b):
            config = (
                await session.execute(select(ScoringConfig).where(ScoringConfig.bank_id == bank_b))
            ).scalar_one()
            assert config.id_thresholds["image_blur_min"] == 0.99
            # ID gates and biometric thresholds are different rows; a
            # biometric run may read either map but must never rewrite them.
            assert "face_match_match_min" not in config.id_thresholds


async def test_invalid_bank_threshold_fails_loudly_without_a_pass(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_task(monkeypatch, session_factory, document_store)
    token, case_id, bank_id = await _setup_case(
        api_client, bank_api_keys, seeded, session_factory, document_store
    )
    assert _upload(api_client, token, _png_bytes()).status_code == 200
    async with session_factory() as session:
        with platform_scope():
            row = (
                await session.execute(
                    select(BiometricThreshold).where(BiometricThreshold.bank_id == bank_id)
                )
            ).scalar_one()
            row.thresholds = {**row.thresholds, "liveness_suspicious_max": 0.95}
            await session.commit()

    with pytest.raises(AppError) as exc_info:
        await _run(bank_id, case_id)
    assert exc_info.value.code is ErrorCode.BIOMETRIC_THRESHOLDS_INVALID
    assert exc_info.value.status_code == 500
    snapshot = await _snapshot(session_factory, bank_id, case_id)
    assert snapshot["status"] is CaseStatus.BIOMETRIC_VERIFICATION_IN_PROGRESS
    assert await _stage_rows(session_factory, case_id) == []


async def test_reviewer_resubmission_does_not_consume_retries(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_task(monkeypatch, session_factory, document_store)
    monkeypatch.setattr(
        biometric_upload, "dispatch_biometric_verification", lambda bank_id, case_id: None
    )
    token, case_id, bank_id = await _setup_case(
        api_client, bank_api_keys, seeded, session_factory, document_store
    )
    assert _upload(api_client, token, _png_bytes()).status_code == 200
    await _set_scenario(session_factory, bank_id, case_id, MockScenario.LIVENESS_SUSPICIOUS)
    assert await _run(bank_id, case_id) == CaseStatus.PENDING_MANUAL_REVIEW.value

    await _clear_scenario(session_factory, bank_id, case_id)
    async with session_factory() as session:
        assert (
            await biometric_upload.reviewer_resubmit_biometrics(session, case_id)
        ) is CaseStatus.BIOMETRIC_VERIFICATION_IN_PROGRESS
        await session.commit()

    assert await _run(bank_id, case_id) == CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS.value
    assert await _attempts(session_factory, bank_id, case_id) == {}
    assert (await _snapshot(session_factory, bank_id, case_id))["uploads"] == 1
    actions = [row["action"] for row in await _audits(session_factory, case_id)]
    assert actions.count(AuditAction.REVIEWER_RESUBMISSION_NO_RETRY.value) == 1


async def test_duplicate_pipeline_delivery_is_a_noop(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_task(monkeypatch, session_factory, document_store)
    token, case_id, bank_id = await _setup_case(
        api_client, bank_api_keys, seeded, session_factory, document_store
    )
    assert _upload(api_client, token, _png_bytes()).status_code == 200
    assert await _run(bank_id, case_id) == CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS.value
    assert await _run(bank_id, case_id) == CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS.value
    assert len(await _stage_rows(session_factory, case_id)) == 4
    audits = await _audits(session_factory, case_id)
    noops = [
        row
        for row in audits
        if row["action"] == AuditAction.AI_PIPELINE_NOOP.value
        and row["metadata"].get("reason") == "status_guard"
    ]
    assert len(noops) == 1


async def test_concurrent_pipeline_deliveries_execute_one_stage_set(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_task(monkeypatch, session_factory, document_store)
    token, case_id, bank_id = await _setup_case(
        api_client, bank_api_keys, seeded, session_factory, document_store
    )
    assert _upload(api_client, token, _png_bytes()).status_code == 200
    statuses = await asyncio.gather(
        _run(bank_id, case_id),
        _run(bank_id, case_id),
    )
    assert all(status == CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS.value for status in statuses)
    assert len(await _stage_rows(session_factory, case_id)) == 4


async def test_counter_isolation_across_selfie_quality_and_liveness_face_match(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """All three retry stages keep independent counters despite one selfie."""
    _patch_task(monkeypatch, session_factory, document_store)
    token, case_id, bank_id = await _setup_case(
        api_client, bank_api_keys, seeded, session_factory, document_store
    )

    assert _upload(api_client, token, b"not-an-image").status_code == 400
    assert await _attempts(session_factory, bank_id, case_id) == {"selfie_upload": 1}

    assert _upload(api_client, token, _png_bytes()).status_code == 200
    await _set_scenario(
        session_factory, bank_id, case_id, MockScenario.SELFIE_BLURRY, component="image_quality"
    )
    assert await _run(bank_id, case_id) == CaseStatus.RESUBMISSION_REQUIRED.value
    assert await _attempts(session_factory, bank_id, case_id) == {
        "selfie_upload": 1,
        "selfie_quality": 1,
    }

    await _clear_scenario(session_factory, bank_id, case_id)
    assert _upload(api_client, token, _png_bytes()).status_code == 200
    await _set_scenario(
        session_factory, bank_id, case_id, MockScenario.LIVENESS_BORDERLINE, component="liveness"
    )
    assert await _run(bank_id, case_id) == CaseStatus.RESUBMISSION_REQUIRED.value
    assert await _attempts(session_factory, bank_id, case_id) == {
        "selfie_upload": 1,
        "selfie_quality": 1,
        "liveness_face_match": 1,
    }

    progress = api_client.get("/client/session", headers=_headers(token)).json()
    assert progress["biometric_attempts_remaining"] == {
        "selfie_upload": 2,
        "selfie_quality": 2,
        "liveness_face_match": 2,
    }
    assert progress["total_selfie_uploads"] == 3


async def test_pipeline_rejects_case_from_another_bank(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A wrong bank_id fails closed before any stage or audit write."""
    _patch_task(monkeypatch, session_factory, document_store)
    token, case_id, bank_id = await _setup_case(
        api_client, bank_api_keys, seeded, session_factory, document_store
    )
    assert _upload(api_client, token, _png_bytes()).status_code == 200

    with pytest.raises(TenantAccessDeniedError):
        await _run(seeded["bank_b"], case_id)

    snapshot = await _snapshot(session_factory, bank_id, case_id)
    assert snapshot["status"] is CaseStatus.BIOMETRIC_VERIFICATION_IN_PROGRESS
    assert snapshot["stage"] == StageType.SELFIE_QUALITY.value
    assert await _stage_rows(session_factory, case_id) == []


async def test_concurrent_uploads_leave_one_active_selfie_and_one_pipeline_run(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The per-case upload lock serialises duplicate in-process deliveries."""
    _patch_task(monkeypatch, session_factory, document_store)
    _token, case_id, bank_id = await _setup_case(
        api_client, bank_api_keys, seeded, session_factory, document_store
    )

    async with session_factory() as setup:
        with tenant_scope(bank_id):
            case = await setup.get(VerificationCase, case_id)
            assert case is not None
            session_id = case.session_id

    async with session_factory() as first, session_factory() as second:
        with tenant_scope(bank_id):
            first_case = await first.get(VerificationCase, case_id)
            first_entity = await first.get(VerificationSession, session_id)
            second_case = await second.get(VerificationCase, case_id)
            second_entity = await second.get(VerificationSession, session_id)
            assert first_case is not None and second_case is not None
            assert first_entity is not None and second_entity is not None
            outcomes = await asyncio.gather(
                biometric_upload.upload_selfie(
                    first,
                    case=first_case,
                    entity=first_entity,
                    upload=_selfie_upload_file(_png_bytes((640, 640))),
                    request=_selfie_request(),
                    store=document_store,
                ),
                biometric_upload.upload_selfie(
                    second,
                    case=second_case,
                    entity=second_entity,
                    upload=_selfie_upload_file(_png_bytes((650, 650))),
                    request=_selfie_request(),
                    store=document_store,
                ),
            )

    assert sorted(outcome.version for outcome in outcomes) == [1, 2]
    async with session_factory() as session:
        with tenant_scope(bank_id):
            documents = (
                (
                    await session.execute(
                        select(Document)
                        .where(Document.case_id == case_id, Document.kind == DocumentKind.SELFIE)
                        .order_by(Document.version)
                    )
                )
                .scalars()
                .all()
            )
            case = await session.get(VerificationCase, case_id)
            assert case is not None
            assert case.selfie_upload_count == 2
    assert [document.version for document in documents] == [1, 2]
    assert [document.status for document in documents] == [
        DocumentStatus.SUPERSEDED,
        DocumentStatus.ACTIVE,
    ]

    assert await _run(bank_id, case_id) == CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS.value
    assert [row["stage"] for row in await _stage_rows(session_factory, case_id)] == list(
        _STAGE_ORDER
    )


async def test_end_to_end_http_retry_path_reaches_biometric_pass(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Client retries clear stale codes and still reach a clean biometric pass."""
    _patch_task(monkeypatch, session_factory, document_store)
    hooks: list[tuple[uuid.UUID, uuid.UUID]] = []
    monkeypatch.setattr(
        pipeline,
        "enqueue_automated_verification",
        lambda case_id, bank_id: hooks.append((case_id, bank_id)),
    )
    token, case_id, bank_id = await _setup_case(
        api_client, bank_api_keys, seeded, session_factory, document_store
    )

    invalid = _upload(api_client, token, b"not-an-image")
    assert invalid.status_code == 400
    progress = api_client.get("/client/session", headers=_headers(token)).json()
    assert progress["biometric_failure_codes"] == [FileErrorCode.UNSUPPORTED_FORMAT.value]
    assert progress["required_action"] == "CAPTURE_NEW_SELFIE"
    assert progress["biometric_attempts_remaining"]["selfie_upload"] == 2
    assert progress["total_selfie_uploads"] == 1

    assert _upload(api_client, token, _png_bytes()).status_code == 200
    await _set_scenario(
        session_factory, bank_id, case_id, MockScenario.SELFIE_BLURRY, component="image_quality"
    )
    assert await _run(bank_id, case_id) == CaseStatus.RESUBMISSION_REQUIRED.value
    progress = api_client.get("/client/session", headers=_headers(token)).json()
    assert progress["biometric_failure_codes"] == [ErrorCode.SELFIE_BLURRY.value]
    assert progress["required_action"] == "CAPTURE_NEW_SELFIE"

    await _clear_scenario(session_factory, bank_id, case_id)
    retry = _upload(api_client, token, _png_bytes((500, 500)))
    assert retry.status_code == 200, retry.text
    progress = api_client.get("/client/session", headers=_headers(token)).json()
    assert progress["biometric_failure_codes"] == []
    assert progress["required_action"] == "WAIT"
    assert progress["total_selfie_uploads"] == 3

    assert await _run(bank_id, case_id) == CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS.value
    assert hooks == [(case_id, bank_id)]
    assert [row["stage"] for row in await _stage_rows(session_factory, case_id)] == [
        "selfie_quality",
        "selfie_quality",
        "liveness",
        "face_match",
        "biometric_result",
    ]
    assert await _attempts(session_factory, bank_id, case_id) == {
        "selfie_upload": 1,
        "selfie_quality": 1,
    }
    assert (await _snapshot(session_factory, bank_id, case_id))["uploads"] == 3


async def _set_biometric_thresholds(
    session_factory: async_sessionmaker[AsyncSession],
    bank_id: uuid.UUID,
    **updates: float,
) -> None:
    async with session_factory() as session:
        with platform_scope():
            row = (
                await session.execute(
                    select(BiometricThreshold).where(BiometricThreshold.bank_id == bank_id)
                )
            ).scalar_one()
            row.thresholds = {**row.thresholds, **updates}
            await session.commit()


@pytest.mark.parametrize(
    ("suspicious_max", "pass_min", "scenario", "expected_status", "expected_code", "attempts"),
    [
        (
            0.15,
            0.80,
            MockScenario.LIVENESS_SUSPICIOUS,
            CaseStatus.PENDING_MANUAL_REVIEW,
            ErrorCode.LIVENESS_SUSPECTED.value,
            0,
        ),
        (
            0.40,
            0.95,
            MockScenario.HAPPY,
            CaseStatus.BIOMETRIC_VERIFICATION_PASSED,
            None,
            0,
        ),
        (
            0.40,
            0.96,
            MockScenario.HAPPY,
            CaseStatus.RESUBMISSION_REQUIRED,
            ErrorCode.LIVENESS_UNCERTAIN.value,
            1,
        ),
    ],
)
async def test_liveness_threshold_boundaries(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
    monkeypatch: pytest.MonkeyPatch,
    suspicious_max: float,
    pass_min: float,
    scenario: MockScenario,
    expected_status: CaseStatus,
    expected_code: str | None,
    attempts: int,
) -> None:
    """score == suspicious_max, == pass_min, and strictly in between."""
    _patch_task(monkeypatch, session_factory, document_store)
    token, case_id, bank_id = await _setup_case(
        api_client, bank_api_keys, seeded, session_factory, document_store
    )
    assert _upload(api_client, token, _png_bytes()).status_code == 200
    await _set_biometric_thresholds(
        session_factory, bank_id, liveness_suspicious_max=suspicious_max, liveness_pass_min=pass_min
    )
    if scenario is not MockScenario.HAPPY:
        await _set_scenario(session_factory, bank_id, case_id, scenario, component="liveness")

    assert await _run(bank_id, case_id) == _expected_run_status(expected_status)
    snapshot = await _snapshot(session_factory, bank_id, case_id)
    assert snapshot["status"] is _expected_snapshot_status(expected_status)
    if expected_code is not None:
        assert snapshot["codes"] == [expected_code]
    assert (await _attempts(session_factory, bank_id, case_id)).get("liveness_face_match", 0) == (
        attempts
    )


@pytest.mark.parametrize(
    ("ambiguous_min", "match_min", "scenario", "expected_status", "expected_code"),
    [
        (
            0.68,
            0.80,
            MockScenario.FACE_AMBIGUOUS,
            CaseStatus.PENDING_MANUAL_REVIEW,
            ErrorCode.FACE_MATCH_AMBIGUOUS.value,
        ),
        (0.60, 0.94, MockScenario.HAPPY, CaseStatus.BIOMETRIC_VERIFICATION_PASSED, None),
    ],
)
async def test_face_match_threshold_boundaries(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
    monkeypatch: pytest.MonkeyPatch,
    ambiguous_min: float,
    match_min: float,
    scenario: MockScenario,
    expected_status: CaseStatus,
    expected_code: str | None,
) -> None:
    """similarity == ambiguous_min and == match_min are inclusive boundaries."""
    _patch_task(monkeypatch, session_factory, document_store)
    token, case_id, bank_id = await _setup_case(
        api_client, bank_api_keys, seeded, session_factory, document_store
    )
    assert _upload(api_client, token, _png_bytes()).status_code == 200
    await _set_biometric_thresholds(
        session_factory,
        bank_id,
        face_match_ambiguous_min=ambiguous_min,
        face_match_match_min=match_min,
    )
    if scenario is not MockScenario.HAPPY:
        await _set_scenario(session_factory, bank_id, case_id, scenario, component="face_match")

    assert await _run(bank_id, case_id) == _expected_run_status(expected_status)
    if expected_code is not None:
        assert (await _snapshot(session_factory, bank_id, case_id))["codes"] == [expected_code]


async def test_face_matcher_only_sees_liveness_checked_selfie(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every compare call is preceded by liveness on the exact same bytes."""
    _patch_task(monkeypatch, session_factory, document_store)
    token, case_id, bank_id = await _setup_case(
        api_client, bank_api_keys, seeded, session_factory, document_store
    )
    calls: list[tuple[str, str, tuple[bytes, ...]]] = []
    original = biometric_stages._call_provider

    async def recording(
        context: Any, *, component: Any, operation: str, images: tuple[bytes, ...]
    ) -> Any:
        calls.append((component.value, operation, images))
        return await original(context, component=component, operation=operation, images=images)

    monkeypatch.setattr(biometric_stages, "_call_provider", recording)
    assert _upload(api_client, token, _png_bytes()).status_code == 200
    await _set_scenario(
        session_factory, bank_id, case_id, MockScenario.LIVENESS_BORDERLINE, component="liveness"
    )
    assert await _run(bank_id, case_id) == CaseStatus.RESUBMISSION_REQUIRED.value
    assert not any(operation == "compare" for _, operation, _ in calls)

    await _clear_scenario(session_factory, bank_id, case_id)
    assert _upload(api_client, token, _png_bytes((500, 500))).status_code == 200
    assert await _run(bank_id, case_id) == CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS.value

    compare_calls = [entry for entry in calls if entry[1] == "compare"]
    assert len(compare_calls) == 1
    compare_index = calls.index(compare_calls[0])
    prior_liveness = [
        entry for entry in calls[:compare_index] if entry[0] == "liveness" and entry[1] == "analyze"
    ]
    assert prior_liveness
    assert prior_liveness[-1][2][0] == compare_calls[0][2][1]


@pytest.mark.parametrize(
    ("scenario", "component", "expected_status", "expected_code", "attempts"),
    [
        (
            MockScenario.LIVENESS_SUSPICIOUS,
            "liveness",
            CaseStatus.PENDING_MANUAL_REVIEW,
            ErrorCode.LIVENESS_SUSPECTED.value,
            0,
        ),
        (
            MockScenario.LIVENESS_BORDERLINE,
            "liveness",
            CaseStatus.RESUBMISSION_REQUIRED,
            ErrorCode.LIVENESS_UNCERTAIN.value,
            1,
        ),
        (
            MockScenario.FACE_LOW,
            "face_match",
            CaseStatus.RESUBMISSION_REQUIRED,
            ErrorCode.FACE_MISMATCH.value,
            1,
        ),
        (
            MockScenario.FACE_AMBIGUOUS,
            "face_match",
            CaseStatus.PENDING_MANUAL_REVIEW,
            ErrorCode.FACE_MATCH_AMBIGUOUS.value,
            0,
        ),
    ],
)
async def test_step8_1_outcome_mapping_regression(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
    monkeypatch: pytest.MonkeyPatch,
    scenario: MockScenario,
    component: str,
    expected_status: CaseStatus,
    expected_code: str,
    attempts: int,
) -> None:
    """Step 8.1 mapping stays fixed: suspicious/ambiguous review, uncertain/low retry."""
    _patch_task(monkeypatch, session_factory, document_store)
    token, case_id, bank_id = await _setup_case(
        api_client, bank_api_keys, seeded, session_factory, document_store
    )
    assert _upload(api_client, token, _png_bytes()).status_code == 200
    await _set_scenario(session_factory, bank_id, case_id, scenario, component=component)

    assert await _run(bank_id, case_id) == _expected_run_status(expected_status)
    assert (await _snapshot(session_factory, bank_id, case_id))["codes"] == [expected_code]
    assert (await _attempts(session_factory, bank_id, case_id)).get("liveness_face_match", 0) == (
        attempts
    )
