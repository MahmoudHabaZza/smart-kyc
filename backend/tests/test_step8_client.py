"""Step 8 client endpoints: eligibility, idempotence and encrypted upload tests."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from io import BytesIO
from typing import Any

import pytest
from fastapi import UploadFile
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.datastructures import Headers

from app.core.config import get_settings
from app.core.enums import DocumentKind, DocumentStatus, StageType
from app.core.errors import ErrorCode, FileErrorCode
from app.db.tenancy import platform_scope, tenant_scope
from app.modules.audit.models import AuditLog
from app.modules.cases.models import CaseStatus, Document, StageResult, VerificationCase
from app.modules.cases.state_machine import transition_case
from app.modules.client.file_validation import ValidatedImage, validate_selfie_upload
from app.modules.consent.notices import CONSENT_NOTICE_VERSION
from app.modules.decisions.models import Decision
from app.modules.sessions.models import SessionStatus, VerificationSession
from app.modules.sessions.state_machine import transition_session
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


def _national_id(governorate: int) -> str:
    """Return a structurally valid male ID differing only by governorate."""
    return f"2950501{governorate:02d}12379"


async def _normalised_selfie(source: bytes) -> ValidatedImage:
    upload = UploadFile(
        file=BytesIO(source),
        filename="selfie.png",
        headers=Headers({"content-type": "image/png"}),
    )
    return await validate_selfie_upload(upload)


def _case_via_api(
    api_client: TestClient,
    key: str,
    *,
    return_url: str = "https://bank-a.example/return",
    national_id: str = _VALID_ID,
    gender: str = "male",
) -> tuple[str, uuid.UUID]:
    created = api_client.post(
        "/bank/sessions",
        json={
            "client_reference": f"step8-{uuid.uuid4()}",
            "return_url": return_url,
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
            "national_id": national_id,
            "gender": gender,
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
    *,
    portrait_bytes: bytes | None = None,
    portrait_checksum: str | None = None,
) -> None:
    """Put a real case into ID_VERIFICATION_PASSED with an active portrait."""
    content = portrait_bytes if portrait_bytes is not None else b"encrypted-portrait-bytes"
    checksum = portrait_checksum or "a" * 64
    async with session_factory() as session:
        with tenant_scope(bank_id):
            case = await session.get(VerificationCase, case_id)
            assert case is not None
            transition_case(case, CaseStatus.ID_VERIFICATION_PASSED)
            written = await store.write(bank_id, case_id, content)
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
                    size_bytes=len(content),
                    checksum_sha256=checksum,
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
    token, case_id = _case_via_api(api_client, bank_api_keys["a"].reveal())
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
    token, case_id = _case_via_api(api_client, bank_api_keys["a"].reveal())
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
    assert status["biometric_attempts_remaining"]["selfie_upload"] == 3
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
    token, case_id = _case_via_api(api_client, bank_api_keys["a"].reveal())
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
    assert decision.signature is not None
    assert decision.payload is not None
    assert decision.signed_at is not None
    assert await _audit_count(session_factory, "retry_limit_exceeded") == 1

    blocked = _upload(api_client, token, _png_bytes())
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == ErrorCode.BIOMETRIC_NOT_ALLOWED.value


async def test_biometric_start_rejects_ineligible_sessions_and_cases(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Only a linked, pre-biometric case with an active portrait may start."""
    bank_id = seeded["bank_a"]

    def _case(governorate: int) -> tuple[str, uuid.UUID]:
        return _case_via_api(
            api_client,
            bank_api_keys["a"].reveal(),
            national_id=_national_id(governorate),
        )

    async def _set_case_state(
        case_id: uuid.UUID,
        *targets: CaseStatus,
        session_status: SessionStatus | None = None,
        delete_case: bool = False,
    ) -> None:
        async with session_factory() as session:
            with tenant_scope(bank_id):
                case = await session.get(VerificationCase, case_id)
                assert case is not None
                session_id = case.session_id
                if delete_case:
                    await session.execute(
                        delete(VerificationCase).where(VerificationCase.id == case_id)
                    )
                else:
                    for target in targets:
                        transition_case(case, target)
                if session_status is not None:
                    entity = await session.get(VerificationSession, session_id)
                    assert entity is not None
                    transition_session(entity, session_status)
                await session.commit()

    # Session no longer linked to a case.
    token, case_id = _case(1)
    await _set_case_state(case_id, session_status=SessionStatus.COMPLETED)
    denied = _start(api_client, token)
    assert denied.status_code == 409
    assert denied.json()["error"]["code"] == ErrorCode.BIOMETRIC_NOT_ALLOWED.value

    # Linked session whose case row disappeared.
    token, case_id = _case(2)
    await _set_case_state(case_id, delete_case=True)
    denied = _start(api_client, token)
    assert denied.status_code == 409
    assert denied.json()["error"]["code"] == ErrorCode.BIOMETRIC_NOT_ALLOWED.value

    # Terminal and post-biometric case states.
    for governorate, targets in (
        (3, (CaseStatus.REJECTED,)),
        (4, (CaseStatus.PENDING_MANUAL_REVIEW,)),
        (5, (CaseStatus.ID_VERIFICATION_PASSED, CaseStatus.BIOMETRIC_VERIFICATION_PASSED)),
    ):
        token, case_id = _case(governorate)
        await _set_case_state(case_id, *targets)
        denied = _start(api_client, token)
        assert denied.status_code == 409
        assert denied.json()["error"]["code"] == ErrorCode.BIOMETRIC_NOT_ALLOWED.value

    # ID-side resubmission and a missing active portrait.
    token, case_id = _case(6)
    await _set_case_state(case_id, CaseStatus.RESUBMISSION_REQUIRED)
    denied = _start(api_client, token)
    assert denied.status_code == 409
    assert denied.json()["error"]["code"] == ErrorCode.ID_VERIFICATION_REQUIRED.value

    token, case_id = _case(7)
    await _set_case_state(case_id, CaseStatus.ID_VERIFICATION_PASSED)
    denied = _start(api_client, token)
    assert denied.status_code == 409
    assert denied.json()["error"]["code"] == ErrorCode.ID_VERIFICATION_REQUIRED.value


@pytest.mark.parametrize(
    ("governorate", "overrides", "payload", "reason"),
    [
        (8, {}, b"not-an-image", FileErrorCode.UNSUPPORTED_FORMAT),
        (9, {"selfie_max_upload_bytes": 32}, None, FileErrorCode.TOO_LARGE),
        (10, {"selfie_min_width": 2000}, None, FileErrorCode.DIMENSIONS_INVALID),
    ],
)
async def test_selfie_upload_hardening_records_stable_reason(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
    monkeypatch: pytest.MonkeyPatch,
    governorate: int,
    overrides: dict[str, Any],
    payload: bytes | None,
    reason: FileErrorCode,
) -> None:
    """Selfie settings, reason codes and counters are independent of ID uploads."""
    for key, value in overrides.items():
        monkeypatch.setattr(get_settings(), key, value)
    token, case_id = _case_via_api(
        api_client, bank_api_keys["a"].reveal(), national_id=_national_id(governorate)
    )
    await _prepare_biometric_case(session_factory, document_store, seeded["bank_a"], case_id)
    assert _start(api_client, token).status_code == 200

    response = _upload(api_client, token, _png_bytes() if payload is None else payload)
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == ErrorCode.INVALID_FILE.value
    assert error["details"]["reason_code"] == reason.value
    assert error["details"]["attempts_remaining"] == 2

    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            case = await session.get(VerificationCase, case_id)
            assert case is not None
            assert case.biometric_failure_codes == [reason.value]
            assert case.biometric_current_stage == StageType.SELFIE_UPLOAD.value
            assert case.selfie_upload_count == 1
        with platform_scope():
            actions = (
                (
                    await session.execute(
                        select(AuditLog.action).where(AuditLog.target_id == str(case_id))
                    )
                )
                .scalars()
                .all()
            )
    assert "selfie_document_rejected_invalid" in actions

    progress = _progress(api_client, token)
    assert progress["biometric_attempts_remaining"] == {
        "selfie_upload": 2,
        "selfie_quality": 3,
        "liveness_face_match": 3,
    }
    assert progress["total_selfie_uploads"] == 1
    assert progress["biometric_failure_codes"] == [reason.value]


async def test_selfie_upload_rate_limited_per_session_and_ip(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rate-limited requests never reach the upload counter or encrypted store."""
    monkeypatch.setattr(get_settings(), "selfie_upload_max_requests", 1)
    token, case_id = _case_via_api(
        api_client, bank_api_keys["a"].reveal(), national_id=_national_id(11)
    )
    await _prepare_biometric_case(session_factory, document_store, seeded["bank_a"], case_id)
    assert _start(api_client, token).status_code == 200

    assert _upload(api_client, token, _png_bytes()).status_code == 200
    limited = _upload(api_client, token, _png_bytes())
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == ErrorCode.RATE_LIMITED.value

    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            case = await session.get(VerificationCase, case_id)
            assert case is not None
            assert case.selfie_upload_count == 1
            documents = (
                (
                    await session.execute(
                        select(Document).where(
                            Document.case_id == case_id, Document.kind == DocumentKind.SELFIE
                        )
                    )
                )
                .scalars()
                .all()
            )
    assert len(documents) == 1
    assert _progress(api_client, token)["total_selfie_uploads"] == 1


async def test_selfie_equals_active_id_image_is_flag_only(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: EncryptedFileStore,
) -> None:
    """An exact ID-image match is reported but does not reject or auto-pass."""
    source = _png_bytes((610, 610))
    normalised = await _normalised_selfie(source)
    token, case_id = _case_via_api(
        api_client, bank_api_keys["a"].reveal(), national_id=_national_id(12)
    )
    await _prepare_biometric_case(
        session_factory,
        document_store,
        seeded["bank_a"],
        case_id,
        portrait_bytes=normalised.content,
        portrait_checksum=normalised.sha256,
    )
    assert _start(api_client, token).status_code == 200

    response = _upload(api_client, token, source)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["selfie_equals_id_image"] is True
    assert body["duplicate_selfie_hash"] is False
    assert body["case_status"] == CaseStatus.BIOMETRIC_VERIFICATION_IN_PROGRESS.value

    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            stage = (
                await session.execute(
                    select(StageResult).where(
                        StageResult.case_id == case_id,
                        StageResult.stage == StageType.SELFIE_UPLOAD,
                    )
                )
            ).scalar_one()
    assert stage.indicators["selfie_equals_id_image"] is True
    assert stage.indicators["duplicate_selfie_hash"] is False
