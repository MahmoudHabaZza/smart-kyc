"""Step 7 end-to-end ID verification tests using only deterministic mocks."""

from __future__ import annotations

import json
import uuid
from io import BytesIO
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.scenario_store import ALL_COMPONENTS, clear_override, set_override
from app.ai.scenarios import MockScenario
from app.core.config import get_settings
from app.core.enums import DocumentKind, DocumentStatus, RetryStage, StageType
from app.core.errors import ErrorCode
from app.db.tenancy import platform_scope, tenant_scope
from app.modules.audit.models import AuditLog
from app.modules.cases.models import (
    CaseStageAttempt,
    CaseStatus,
    Document,
    StageResult,
    VerificationCase,
)
from app.modules.cases.service import transition_case_status
from app.modules.client import document_upload
from app.modules.client.correction import PersonalInfoCorrection
from app.modules.consent.notices import CONSENT_NOTICE_VERSION
from app.modules.scoring.models import ScoringConfig
from app.workers import id_stages, tasks

_VALID_ID = "29505011412379"
_OTHER_ADDRESS = "45 Tahrir Street, Cairo"
_NAME = "Ahmed Mohamed"
_ADDRESS = "12 Nile Street, Cairo"
_STAGE_ORDER = (
    "image_quality",
    "ocr_extraction",
    "data_comparison",
    "forgery_detection",
    "portrait_extraction",
    "id_result",
)


def _png_bytes(size: tuple[int, int] = (640, 480)) -> bytes:
    image = Image.new("RGB", size, "green")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _files(data: bytes, name: str = "id-front.png") -> dict[str, tuple[str, bytes, str]]:
    return {"file": (name, data, "image/png")}


def _client_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _case_via_api(
    api_client: TestClient,
    key: str,
    *,
    bank_code: str = "a",
    reference: str | None = None,
) -> tuple[str, uuid.UUID]:
    """Drive Steps 3-4 so each test starts from a real client case."""
    created = api_client.post(
        "/bank/sessions",
        json={
            "client_reference": reference or f"step7-{uuid.uuid4()}",
            "return_url": f"https://bank-{bank_code}.example/return",
            "language": "ar",
        },
        headers={"X-API-Key": key},
    )
    assert created.status_code == 200, created.text
    redeemed = api_client.post(
        "/client/session/redeem", json={"launch_token": created.json()["launch_token"]}
    )
    assert redeemed.status_code == 200, redeemed.text
    token = redeemed.json()["access_token"]
    consent = api_client.post(
        "/client/consent",
        json={"decision": "accepted", "notice_version": CONSENT_NOTICE_VERSION},
        headers=_client_headers(token),
    )
    assert consent.status_code == 200, consent.text
    personal = api_client.post(
        "/client/personal-info",
        json={
            "full_name": _NAME,
            "date_of_birth": "1995-05-01",
            "address": _ADDRESS,
            "national_id": _VALID_ID,
            "gender": "male",
        },
        headers=_client_headers(token),
    )
    assert personal.status_code == 200, personal.text
    return token, uuid.UUID(personal.json()["case_id"])


def _personal_payload(*, address: str = _ADDRESS) -> dict[str, str]:
    return {
        "full_name": _NAME,
        "date_of_birth": "1995-05-01",
        "address": address,
        "national_id": _VALID_ID,
        "gender": "male",
    }


def _upload(api_client: TestClient, token: str, data: bytes | None = None) -> Any:
    return api_client.post(
        "/client/id-document",
        files=_files(data if data is not None else _png_bytes()),
        headers=_client_headers(token),
    )


def _progress(api_client: TestClient, token: str) -> dict[str, Any]:
    response = api_client.get("/client/session", headers=_client_headers(token))
    assert response.status_code == 200, response.text
    return response.json()


def _patch_task(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    document_store: Any,
) -> None:
    monkeypatch.setattr(tasks, "SessionFactory", session_factory)
    monkeypatch.setattr(tasks, "get_document_store", lambda: document_store)


async def _run_pipeline(
    bank_id: uuid.UUID, case_id: uuid.UUID, start_stage: str | None = None
) -> str:
    """Execute the real task coroutine the Celery task delegates to."""
    return await tasks._run_id_verification(bank_id, case_id, start_stage)


async def _set_scenario(
    session_factory: async_sessionmaker[AsyncSession],
    bank_id: uuid.UUID,
    case_id: uuid.UUID,
    scenario: MockScenario,
) -> None:
    async with session_factory() as session:
        with tenant_scope(bank_id):
            await set_override(
                session,
                bank_id=bank_id,
                case_id=case_id,
                component=ALL_COMPONENTS,
                scenario=scenario,
            )
            await session.commit()


async def _clear_scenario(
    session_factory: async_sessionmaker[AsyncSession], bank_id: uuid.UUID, case_id: uuid.UUID
) -> None:
    async with session_factory() as session:
        with tenant_scope(bank_id):
            await clear_override(
                session, bank_id=bank_id, case_id=case_id, component=ALL_COMPONENTS
            )
            await session.commit()


async def _set_case_status(
    session_factory: async_sessionmaker[AsyncSession],
    bank_id: uuid.UUID,
    case_id: uuid.UUID,
    status: CaseStatus,
) -> None:
    async with session_factory() as session:
        with tenant_scope(bank_id):
            await transition_case_status(session, case_id, status)
            await session.commit()


async def _case_snapshot(
    session_factory: async_sessionmaker[AsyncSession], bank_id: uuid.UUID, case_id: uuid.UUID
) -> dict[str, Any]:
    async with session_factory() as session:
        with tenant_scope(bank_id):
            case = await session.get(VerificationCase, case_id)
            assert case is not None
            return {
                "status": case.status,
                "ocr_data": case.ocr_data,
                "current_stage": case.id_current_stage,
                "failure_codes": list(case.id_failure_codes),
                "mismatched_fields": list(case.id_mismatched_fields),
                "upload_count": case.id_upload_count,
            }


async def _stage_rows(
    session_factory: async_sessionmaker[AsyncSession], bank_id: uuid.UUID, case_id: uuid.UUID
) -> list[tuple[str, str | None]]:
    async with session_factory() as session:
        with tenant_scope(bank_id):
            rows = (
                (await session.execute(select(StageResult).where(StageResult.case_id == case_id)))
                .scalars()
                .all()
            )
            return [
                (row.stage.value, row.error_code) for row in rows if row.stage.value in _STAGE_ORDER
            ]


async def _audit_metadata(
    session_factory: async_sessionmaker[AsyncSession], case_id: uuid.UUID
) -> list[dict[str, Any]]:
    async with session_factory() as session:
        with platform_scope():
            rows = (
                (
                    await session.execute(
                        select(AuditLog.event_metadata)
                        .where(AuditLog.target_id == str(case_id))
                        .order_by(AuditLog.sequence_number)
                    )
                )
                .scalars()
                .all()
            )
            return [row for row in rows if isinstance(row, dict)]


@pytest.mark.parametrize(
    ("scenario", "expected_status", "expected_stages", "expected_code"),
    [
        (MockScenario.HAPPY, CaseStatus.ID_VERIFICATION_PASSED, 6, None),
        (MockScenario.LOW_QUALITY, CaseStatus.RESUBMISSION_REQUIRED, 1, "IMAGE_BLURRY"),
        (
            MockScenario.OCR_MISSING_FIELDS,
            CaseStatus.RESUBMISSION_REQUIRED,
            2,
            "OCR_FIELD_MISSING:date_of_birth",
        ),
        (
            MockScenario.OCR_LOW_CONFIDENCE,
            CaseStatus.RESUBMISSION_REQUIRED,
            2,
            "OCR_INSUFFICIENT",
        ),
        (MockScenario.OCR_MISMATCH, CaseStatus.RESUBMISSION_REQUIRED, 3, "DATA_MISMATCH"),
        (
            MockScenario.FORGERY_SUSPICIOUS,
            CaseStatus.RESUBMISSION_REQUIRED,
            4,
            "FORGERY_SUSPECTED",
        ),
        (
            MockScenario.NO_FACE_FOUND,
            CaseStatus.RESUBMISSION_REQUIRED,
            5,
            "ID_PORTRAIT_NOT_FOUND",
        ),
        (
            MockScenario.PORTRAIT_MULTIPLE_FACES,
            CaseStatus.RESUBMISSION_REQUIRED,
            5,
            "ID_PORTRAIT_NOT_FOUND",
        ),
        (
            MockScenario.PORTRAIT_LOW_CONFIDENCE,
            CaseStatus.RESUBMISSION_REQUIRED,
            5,
            "ID_PORTRAIT_NOT_FOUND",
        ),
        (
            MockScenario.TIMEOUT,
            CaseStatus.PENDING_MANUAL_REVIEW,
            1,
            ErrorCode.AI_PROCESSING_FAILURE.value,
        ),
        (
            MockScenario.EXCEPTION,
            CaseStatus.PENDING_MANUAL_REVIEW,
            1,
            ErrorCode.AI_PROCESSING_FAILURE.value,
        ),
        (
            MockScenario.ERROR,
            CaseStatus.PENDING_MANUAL_REVIEW,
            1,
            ErrorCode.AI_PROCESSING_FAILURE.value,
        ),
    ],
)
async def test_scenario_stops_at_the_first_non_passed_gate(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: Any,
    monkeypatch: pytest.MonkeyPatch,
    scenario: MockScenario,
    expected_status: CaseStatus,
    expected_stages: int,
    expected_code: str | None,
) -> None:
    """Every mock branch produces a bounded, non-sensitive stage history."""
    bank_id = seeded["bank_a"]
    if scenario is MockScenario.TIMEOUT:
        monkeypatch.setattr(get_settings(), "ai_call_timeout_seconds", 0.05)
    _patch_task(monkeypatch, session_factory, document_store)
    token, case_id = _case_via_api(api_client, bank_api_keys["a"].reveal())
    await _set_scenario(session_factory, bank_id, case_id, scenario)
    upload = _upload(api_client, token)
    assert upload.status_code == 200, upload.text

    final_status = await _run_pipeline(bank_id, case_id)
    assert final_status == expected_status.value

    rows = await _stage_rows(session_factory, bank_id, case_id)
    assert [stage for stage, _ in rows] == list(_STAGE_ORDER[:expected_stages])
    snapshot = await _case_snapshot(session_factory, bank_id, case_id)
    assert snapshot["status"] is expected_status
    assert snapshot["current_stage"] == _STAGE_ORDER[expected_stages - 1]
    if expected_code is None:
        assert snapshot["failure_codes"] == []
    else:
        assert expected_code in snapshot["failure_codes"]

    metadata = await _audit_metadata(session_factory, case_id)
    telemetry = json.dumps(rows)
    audits = json.dumps(metadata)
    for sensitive in (_VALID_ID, _NAME, _ADDRESS):
        assert sensitive not in telemetry
        assert sensitive not in audits


async def test_happy_path_encrypts_ocr_snapshot_and_portrait_crop(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OCR values and portrait bytes are encrypted; progress has neither."""
    bank_id = seeded["bank_a"]
    _patch_task(monkeypatch, session_factory, document_store)
    token, case_id = _case_via_api(api_client, bank_api_keys["a"].reveal())
    assert _upload(api_client, token).status_code == 200
    assert await _run_pipeline(bank_id, case_id) == CaseStatus.ID_VERIFICATION_PASSED.value

    async with session_factory() as session:
        with tenant_scope(bank_id):
            case = await session.get(VerificationCase, case_id)
            assert case is not None
            assert case.ocr_data is not None
            assert case.ocr_data["national_id"] == _VALID_ID
            assert case.ocr_data["full_name"] == _NAME
            portrait = (
                await session.execute(
                    select(Document).where(
                        Document.case_id == case_id,
                        Document.kind == DocumentKind.ID_PORTRAIT,
                        Document.status == DocumentStatus.ACTIVE,
                    )
                )
            ).scalar_one_or_none()
            assert portrait is not None
            portrait_bytes = await document_store.read(portrait.storage_key, portrait.key_version)
            raw_blob = document_store.backend.get(portrait.storage_key)
            raw_ocr = (
                await session.execute(
                    select(text("verification_cases.ocr_data")).where(
                        VerificationCase.id == case_id
                    )
                )
            ).scalar_one()
    assert portrait_bytes.startswith(b"\xff\xd8\xff")
    assert not raw_blob.startswith(b"\xff\xd8\xff")
    assert portrait_bytes not in raw_blob
    assert _VALID_ID not in raw_ocr
    assert _NAME not in raw_ocr
    assert _ADDRESS not in raw_ocr

    progress = _progress(api_client, token)
    assert progress["id_current_stage"] == "id_result"
    assert progress["id_failure_codes"] == []
    assert progress["id_mismatched_fields"] == []
    assert progress["current_step"] == "biometric_start"
    assert progress["required_action"] == "START_BIOMETRIC"
    payload = json.dumps(progress)
    for sensitive in (_VALID_ID, _NAME, _ADDRESS, "storage_key"):
        assert sensitive not in payload


async def test_data_comparison_consumes_its_own_retry_and_fails_safe(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Three persistent mismatches reach manual review, never REJECTED."""
    bank_id = seeded["bank_a"]
    _patch_task(monkeypatch, session_factory, document_store)
    token, case_id = _case_via_api(api_client, bank_api_keys["a"].reveal())
    await _set_scenario(session_factory, bank_id, case_id, MockScenario.OCR_MISMATCH)
    assert _upload(api_client, token).status_code == 200

    statuses = [await _run_pipeline(bank_id, case_id)]
    for _ in range(2):
        await _set_case_status(
            session_factory, bank_id, case_id, CaseStatus.ID_VERIFICATION_IN_PROGRESS
        )
        statuses.append(await _run_pipeline(bank_id, case_id))

    assert statuses == [
        CaseStatus.RESUBMISSION_REQUIRED.value,
        CaseStatus.RESUBMISSION_REQUIRED.value,
        CaseStatus.PENDING_MANUAL_REVIEW.value,
    ]
    snapshot = await _case_snapshot(session_factory, bank_id, case_id)
    assert snapshot["status"] is CaseStatus.PENDING_MANUAL_REVIEW
    assert snapshot["failure_codes"] == [ErrorCode.DATA_MISMATCH_PERSISTENT.value]
    assert snapshot["mismatched_fields"]
    rows = await _stage_rows(session_factory, bank_id, case_id)
    assert len(rows) == 9  # three runs, three gates each
    assert all(stage == "data_comparison" for stage, _ in rows[2::3])

    async with session_factory() as session:
        with tenant_scope(bank_id):
            attempts = (
                await session.execute(
                    select(CaseStageAttempt.attempts).where(
                        CaseStageAttempt.case_id == case_id,
                        CaseStageAttempt.stage == RetryStage.DATA_CORRECTION,
                    )
                )
            ).scalar_one()
    assert attempts == 3

    progress = _progress(api_client, token)
    assert progress["id_failure_codes"] == [ErrorCode.DATA_MISMATCH_PERSISTENT.value]
    assert progress["id_mismatched_fields"] == snapshot["mismatched_fields"]
    assert progress["retry_counters_remaining"]["data_correction"] == 0


async def test_correction_endpoint_reencrypts_history_and_redispatchs(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: Any,
    monkeypatch: pytest.MonkeyPatch,
    dispatched_id_verifications: list[tuple[uuid.UUID, uuid.UUID]],
) -> None:
    """A correction preserves OCR and resumes at data comparison only."""
    bank_id = seeded["bank_a"]
    _patch_task(monkeypatch, session_factory, document_store)
    token, case_id = _case_via_api(api_client, bank_api_keys["a"].reveal())
    await _set_scenario(session_factory, bank_id, case_id, MockScenario.OCR_MISMATCH)
    assert _upload(api_client, token).status_code == 200
    assert await _run_pipeline(bank_id, case_id) == CaseStatus.RESUBMISSION_REQUIRED.value

    before = _progress(api_client, token)
    assert before["required_action"] == "CORRECT_PERSONAL_DATA"
    assert len(dispatched_id_verifications) == 1
    # Simulate OCR having already read the correct (new) address: correction
    # changes only the entered value, so the preserved snapshot can now match.
    async with session_factory() as session:
        with tenant_scope(bank_id):
            case = await session.get(VerificationCase, case_id)
            assert case is not None
            case.ocr_data = {
                "national_id": _VALID_ID,
                "full_name": _NAME,
                "date_of_birth": "1995-05-01",
                "gender": "male",
                "address": _OTHER_ADDRESS,
            }
            await session.commit()
    ocr_before = (await _case_snapshot(session_factory, bank_id, case_id))["ocr_data"]
    assert ocr_before is not None
    initial_rows = await _stage_rows(session_factory, bank_id, case_id)
    assert [stage for stage, _ in initial_rows] == list(_STAGE_ORDER[:3])

    provider_calls: list[tuple[str, str]] = []
    original_call_provider = id_stages._call_provider

    async def recording_call_provider(
        context: Any, *, component: Any, operation: str, image: bytes
    ) -> Any:
        provider_calls.append((component.value, operation))
        return await original_call_provider(
            context, component=component, operation=operation, image=image
        )

    monkeypatch.setattr(id_stages, "_call_provider", recording_call_provider)

    staged_dispatches: list[tuple[uuid.UUID, uuid.UUID, str | None]] = []

    def capture_dispatch(
        dispatch_bank: uuid.UUID, dispatch_case: uuid.UUID, start_stage: str | None = None
    ) -> None:
        staged_dispatches.append((dispatch_bank, dispatch_case, start_stage))

    monkeypatch.setattr(document_upload, "dispatch_id_verification", capture_dispatch)

    response = api_client.post(
        "/client/personal-info/correction",
        json=_personal_payload(address=_OTHER_ADDRESS),
        headers=_client_headers(token),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["changed_fields"] == ["address"]
    assert body["case_status"] == CaseStatus.ID_VERIFICATION_IN_PROGRESS.value
    assert body["next_step"] == "id_verification_in_progress"
    assert body["national_id_masked"].startswith(_VALID_ID[:2])
    assert staged_dispatches == [(bank_id, case_id, StageType.DATA_COMPARISON.value)]

    snapshot = await _case_snapshot(session_factory, bank_id, case_id)
    assert snapshot["status"] is CaseStatus.ID_VERIFICATION_IN_PROGRESS
    assert snapshot["ocr_data"] == ocr_before
    assert snapshot["current_stage"] == "data_comparison"
    assert snapshot["failure_codes"] == []
    assert snapshot["mismatched_fields"] == []

    async with session_factory() as session:
        with tenant_scope(bank_id):
            case = await session.get(VerificationCase, case_id)
            assert case is not None
            assert case.address == _OTHER_ADDRESS
            correction = (
                await session.execute(
                    select(PersonalInfoCorrection).where(PersonalInfoCorrection.case_id == case_id)
                )
            ).scalar_one()
            assert correction.version == 1
            assert correction.reason_code == ErrorCode.DATA_MISMATCH.value
            assert correction.changed_fields == ["address"]
            assert correction.previous_values["address"] == _ADDRESS
            assert correction.corrected_values["address"] == _OTHER_ADDRESS
            raw = (
                await session.execute(
                    select(
                        text("personal_info_corrections.previous_values"),
                        text("personal_info_corrections.corrected_values"),
                    ).where(PersonalInfoCorrection.id == correction.id)
                )
            ).one()
    assert _ADDRESS not in raw[0]
    assert _OTHER_ADDRESS not in raw[1]

    correction_events = [
        row
        for row in await _audit_metadata(session_factory, case_id)
        if row.get("reason_code") == ErrorCode.DATA_MISMATCH.value
        and row.get("changed_fields") == ["address"]
    ]
    assert correction_events

    await _clear_scenario(session_factory, bank_id, case_id)
    assert await _run_pipeline(bank_id, case_id, "data_comparison") == (
        CaseStatus.ID_VERIFICATION_PASSED.value
    )

    # Proof 1: OCR was extracted by the first run only, never by correction.
    assert provider_calls
    assert all(
        component != "ocr" and operation != "extract" for component, operation in provider_calls
    )
    assert {component for component, _ in provider_calls} <= {"forgery", "face_match"}

    # Proof 2: only the original data_correction counter exists; correction run
    # does not consume quality/OCR/liveness counters.
    async with session_factory() as session:
        with tenant_scope(bank_id):
            counters = {
                row.stage.value: row.attempts
                for row in (
                    await session.execute(
                        select(CaseStageAttempt).where(CaseStageAttempt.case_id == case_id)
                    )
                ).scalars()
            }
    assert counters == {RetryStage.DATA_CORRECTION.value: 1}

    # Proof 3: stage history keeps exactly one earlier quality/OCR row each.
    rows_after = await _stage_rows(session_factory, bank_id, case_id)
    assert [stage for stage, _ in rows_after[len(initial_rows) :]] == [
        "data_comparison",
        "forgery_detection",
        "portrait_extraction",
        "id_result",
    ]
    assert [stage for stage, _ in rows_after].count("image_quality") == 1
    assert [stage for stage, _ in rows_after].count("ocr_extraction") == 1


async def test_correction_requires_resubmission_and_full_validation(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
) -> None:
    """The endpoint reuses the same field checks and status guard as onboarding."""
    token, _ = _case_via_api(api_client, bank_api_keys["a"].reveal())
    early = api_client.post(
        "/client/personal-info/correction",
        json=_personal_payload(),
        headers=_client_headers(token),
    )
    assert early.status_code == 409
    assert early.json()["error"]["code"] == ErrorCode.SESSION_NOT_READY.value

    # A rejected image moves the case into RESUBMISSION_REQUIRED, where
    # corrections are allowed but every field is still revalidated.
    rejected = _upload(api_client, token, b"not-an-image")
    assert rejected.status_code == 400
    invalid = {**_personal_payload(), "national_id": "123"}
    response = api_client.post(
        "/client/personal-info/correction",
        json=invalid,
        headers=_client_headers(token),
    )
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == ErrorCode.VALIDATION_ERROR.value
    assert any(item["field"] == "national_id" for item in error["details"]["errors"])


async def test_upload_cap_counts_invalid_attempts_and_refuses_the_next_one(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every attempt reaching the service counts, including invalid images."""
    bank_id = seeded["bank_a"]
    monkeypatch.setattr(get_settings(), "max_total_id_uploads", 2)
    token, case_id = _case_via_api(api_client, bank_api_keys["a"].reveal())

    invalid = _upload(api_client, token, b"not-an-image")
    assert invalid.status_code == 400
    assert invalid.json()["error"]["code"] == ErrorCode.INVALID_FILE.value
    assert (await _case_snapshot(session_factory, bank_id, case_id))["upload_count"] == 1

    valid = _upload(api_client, token)
    assert valid.status_code == 200, valid.text
    await _set_case_status(session_factory, bank_id, case_id, CaseStatus.RESUBMISSION_REQUIRED)

    over_cap = _upload(api_client, token)
    assert over_cap.status_code == 409
    assert over_cap.json()["error"]["code"] == ErrorCode.TOTAL_UPLOAD_LIMIT_EXCEEDED.value

    snapshot = await _case_snapshot(session_factory, bank_id, case_id)
    assert snapshot["upload_count"] == 3
    assert ErrorCode.TOTAL_UPLOAD_LIMIT_EXCEEDED.value in snapshot["failure_codes"]
    metadata = await _audit_metadata(session_factory, case_id)
    assert any(
        row.get("reason_code") == ErrorCode.TOTAL_UPLOAD_LIMIT_EXCEEDED.value for row in metadata
    )

    progress = _progress(api_client, token)
    assert progress["total_uploads_remaining"] == 0
    assert progress["required_action"] == "NONE"
    assert ErrorCode.TOTAL_UPLOAD_LIMIT_EXCEEDED.value in progress["id_failure_codes"]


async def test_rate_limited_uploads_never_reach_the_upload_counter(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """429 responses are excluded from the persistent upload cap."""
    bank_id = seeded["bank_a"]
    monkeypatch.setattr(get_settings(), "id_upload_max_requests", 1)
    token, case_id = _case_via_api(api_client, bank_api_keys["a"].reveal())

    first = _upload(api_client, token, b"not-an-image")
    assert first.status_code == 400
    second = _upload(api_client, token, b"not-an-image")
    assert second.status_code == 429
    assert second.json()["error"]["code"] == ErrorCode.RATE_LIMITED.value
    assert (await _case_snapshot(session_factory, bank_id, case_id))["upload_count"] == 1


async def test_id_thresholds_are_loaded_per_bank(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One bank's stricter gate does not change another bank's pipeline."""
    _patch_task(monkeypatch, session_factory, document_store)
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            config = (
                await session.execute(
                    select(ScoringConfig).where(ScoringConfig.bank_id == seeded["bank_a"])
                )
            ).scalar_one()
            config.id_thresholds = {**config.id_thresholds, "image_blur_min": 0.99}
            await session.commit()

    token_a, case_a = _case_via_api(api_client, bank_api_keys["a"].reveal())
    token_b, case_b = _case_via_api(api_client, bank_api_keys["b"].reveal(), bank_code="b")
    assert _upload(api_client, token_a).status_code == 200
    assert _upload(api_client, token_b).status_code == 200

    status_a = await _run_pipeline(seeded["bank_a"], case_a)
    status_b = await _run_pipeline(seeded["bank_b"], case_b)
    assert status_a == CaseStatus.RESUBMISSION_REQUIRED.value
    assert status_b == CaseStatus.ID_VERIFICATION_PASSED.value
    snapshot_a = await _case_snapshot(session_factory, seeded["bank_a"], case_a)
    assert "IMAGE_BLURRY" in snapshot_a["failure_codes"]


def test_celery_task_executes_the_pipeline_directly(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Calling the Celery task object in-process runs the registered stages."""
    _patch_task(monkeypatch, session_factory, document_store)
    token, case_id = _case_via_api(api_client, bank_api_keys["a"].reveal())
    assert _upload(api_client, token).status_code == 200

    result = tasks.run_id_verification(str(seeded["bank_a"]), str(case_id))
    assert result == CaseStatus.ID_VERIFICATION_PASSED.value
