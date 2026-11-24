"""Step 8 client endpoints: eligibility, idempotence and encrypted upload tests."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from io import BytesIO
from typing import Any

from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.enums import DocumentKind, DocumentStatus, StageType
from app.core.errors import ErrorCode
from app.db.tenancy import platform_scope, tenant_scope
from app.modules.audit.models import AuditLog
from app.modules.cases.models import CaseStatus, Document, StageResult, VerificationCase
from app.modules.cases.state_machine import transition_case
from app.modules.consent.notices import CONSENT_NOTICE_VERSION
from app.modules.decisions.models import Decision
from app.storage.service import EncryptedFileStore

_VALID_ID = "29505011412379"
_NAME = "Ahmed Mohamed"
_ADDRESS = "12 Nile Street, Cairo"


def _png_bytes(size: tuple[int, int] = (640, 640)) -> bytes:
    image = Image.new("RGB", size, "blue")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _files(data: bytes) -> dict[str, tuple[str, bytes, str]]:
    return {"file": ("selfie.png", data, "image/png")}


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _case_via_api(api_client: TestClient, key: str) -> tuple[str, uuid.UUID]:
    created = api_client.post(
        "/bank/sessions",
        json={
            "client_reference": f"step8-{uuid.uuid4()}",
            "return_url": "https://bank-a.example/return",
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
    assert (
        api_client.post(
            "/client/consent",
            json={"decision": "accepted", "notice_version": CONSENT_NOTICE_VERSION},
            headers=_headers(token),
        ).status_code
        == 200
    )
    personal = api_client.post(
        "/client/personal-info",
        json={
            "full_name": _NAME,
            "date_of_birth": "1995-05-01",
            "address": _ADDRESS,
            "national_id": _VALID_ID,
            "gender": "male",
        },
        headers=_headers(token),
    )
    assert personal.status_code == 200, personal.text
    return token, uuid.UUID(personal.json()["case_id"])


async def _prepare_biometric_case(
    session_factory: async_sessionmaker[AsyncSession],
    store: EncryptedFileStore,
    bank_id: uuid.UUID,
    case_id: uuid.UUID,
) -> None:
    """Put a real case into ID_VERIFICATION_PASSED with an active portrait."""
    async with session_factory() as session:
        with tenant_scope(bank_id):
            case = await session.get(VerificationCase, case_id)
            assert case is not None
            transition_case(case, CaseStatus.ID_VERIFICATION_PASSED)
            written = await store.write(bank_id, case_id, b"encrypted-portrait-bytes")
            session.add(
                Document(
                    bank_id=bank_id,
                    case_id=case_id,
                    kind=DocumentKind.ID_PORTRAIT,
                    version=1,
                    attempt_number=1,
                    storage_key=written.storage_key,
                    key_version=written.key_version,
                    content_type="image/jpeg",
                    width=640,
                    height=640,
                    size_bytes=24,
                    checksum_sha256="a" * 64,
                    status=DocumentStatus.ACTIVE,
                    delete_after=datetime.now(UTC) + timedelta(days=90),
                )
            )
            await session.commit()


def _start(api_client: TestClient, token: str) -> Any:
    return api_client.post("/client/biometric/start", headers=_headers(token))


def _upload(api_client: TestClient, token: str, data: bytes) -> Any:
    return api_client.post("/client/selfie", files=_files(data), headers=_headers(token))


def _progress(api_client: TestClient, token: str) -> dict[str, Any]:
    response = api_client.get("/client/session", headers=_headers(token))
    assert response.status_code == 200, response.text
    return response.json()


async def _audit_count(session_factory: async_sessionmaker[AsyncSession], action: str) -> int:
    async with session_factory() as session:
        with platform_scope():
            result = await session.execute(
                select(func.count(AuditLog.id)).where(AuditLog.action == action)
            )
            return int(result.scalar_one())


async def test_biometric_start_is_idempotent_and_requires_id_pass(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
) -> None:
    token, case_id = _case_via_api(api_client, bank_api_keys["a"])
    denied = _start(api_client, token)
    assert denied.status_code == 409
    assert denied.json()["error"]["code"] == ErrorCode.ID_VERIFICATION_REQUIRED.value

    # The direct transition helper keeps this test focused on the biometric API.
    await _prepare_biometric_case(session_factory, document_store, seeded["bank_a"], case_id)

    first = _start(api_client, token)
    assert first.status_code == 200, first.text
    second = _start(api_client, token)
    assert second.status_code == 200, second.text
    assert first.json()["case_id"] == second.json()["case_id"]
    assert first.json()["case_status"] == second.json()["case_status"]
    assert first.json()["capture_instructions"] == second.json()["capture_instructions"]
    assert first.json()["attempts_remaining"] == second.json()["attempts_remaining"]
    assert first.json()["idempotent"] is False
    assert second.json()["idempotent"] is True
    assert second.json()["capture_instructions"] == [
        "CAPTURE_ONE_CLEAR_FACE_SELFIE",
        "LOOK_STRAIGHT_AT_CAMERA",
        "ENSURE_EVEN_LIGHTING",
        "REMOVE_FACE_COVERINGS",
    ]
    assert set(second.json()["attempts_remaining"]) == {
        "selfie_upload",
        "selfie_quality",
        "liveness_face_match",
    }
    assert await _audit_count(session_factory, "biometric_started") == 1


async def test_selfie_upload_encrypts_version_and_reports_only_progress(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
    dispatched_biometric_verifications: list[tuple[uuid.UUID, uuid.UUID]],
) -> None:
    token, case_id = _case_via_api(api_client, bank_api_keys["a"])
    await _prepare_biometric_case(session_factory, document_store, seeded["bank_a"], case_id)
    assert _start(api_client, token).status_code == 200

    response = _upload(api_client, token, _png_bytes())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["version"] == 1
    assert body["case_status"] == CaseStatus.BIOMETRIC_VERIFICATION_IN_PROGRESS.value
    assert body["duplicate_selfie_hash"] is False
    assert body["selfie_equals_id_image"] is False
    assert dispatched_biometric_verifications == [(seeded["bank_a"], case_id)]

    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            document = (
                await session.execute(
                    select(Document).where(
                        Document.case_id == case_id, Document.kind == DocumentKind.SELFIE
                    )
                )
            ).scalar_one()
            stage = (
                await session.execute(
                    select(StageResult).where(
                        StageResult.case_id == case_id,
                        StageResult.stage == StageType.SELFIE_UPLOAD,
                    )
                )
            ).scalar_one()
            case = await session.get(VerificationCase, case_id)
            assert case is not None
            progress = {
                "current_stage": case.biometric_current_stage,
                "failure_codes": list(case.biometric_failure_codes),
            }
    assert document.status is DocumentStatus.ACTIVE
    assert document.delete_after is not None
    assert document.is_encrypted is True
    assert stage.indicators["duplicate_selfie_hash"] is False
    assert stage.indicators["selfie_equals_id_image"] is False
    assert progress == {
        "current_stage": StageType.SELFIE_QUALITY.value,
        "failure_codes": [],
    }

    status = _progress(api_client, token)
    assert status["total_selfie_uploads"] == 1
    assert status["biometric_current_stage"] == StageType.SELFIE_QUALITY.value
    assert status["biometric_failure_codes"] == []
    assert status["required_action"] == "WAIT"
    assert status["retry_counters_remaining"]["selfie_upload"] == 3
    assert "national_id" not in status
    assert "storage_key" not in status
    assert "similarity" not in status


async def test_three_invalid_selfies_reject_case_without_signature(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
) -> None:
    token, case_id = _case_via_api(api_client, bank_api_keys["a"])
    await _prepare_biometric_case(session_factory, document_store, seeded["bank_a"], case_id)
    assert _start(api_client, token).status_code == 200

    for _ in range(3):
        response = _upload(api_client, token, b"not-an-image")
        assert response.status_code == 400
        assert response.json()["error"]["code"] == ErrorCode.INVALID_FILE.value
    assert response.json()["error"]["details"]["attempts_remaining"] == 0

    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            case = await session.get(VerificationCase, case_id)
            assert case is not None
            status = case.status
            count = case.selfie_upload_count
            decision = (
                await session.execute(select(Decision).where(Decision.case_id == case_id))
            ).scalar_one_or_none()

    assert status is CaseStatus.REJECTED
    assert count == 3
    assert decision is not None
    assert decision.reason_codes == ["RETRY_LIMIT_EXCEEDED"]
    assert decision.signature is None
    assert decision.signed_at is None
    assert await _audit_count(session_factory, "retry_limit_exceeded") == 1

    blocked = _upload(api_client, token, _png_bytes())
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == ErrorCode.BIOMETRIC_NOT_ALLOWED.value
