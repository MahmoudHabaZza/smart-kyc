"""End-to-end Step 5 tests: upload, retries, consistency and progress."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from io import BytesIO
from typing import Any

import pytest
from fastapi import UploadFile
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.datastructures import Headers
from starlette.requests import Request

from app.core.config import get_settings
from app.core.enums import AuditAction, DecisionOutcome, DocumentStatus, Gender
from app.core.errors import ErrorCode, FileErrorCode
from app.db.tenancy import platform_scope, tenant_scope
from app.modules.audit.models import AuditLog
from app.modules.cases.models import CaseStatus, Document, VerificationCase
from app.modules.cases.state_machine import transition_case
from app.modules.client.document_upload import UploadFailurePoint, upload_id_document
from app.modules.consent.notices import CONSENT_NOTICE_VERSION
from app.modules.decisions.models import Decision
from app.modules.sessions.models import SessionStatus, VerificationSession
from app.storage.service import EncryptedFileStore

_VALID_ID = "29505011412379"
_OTHER_ID = "29505011412389"
_NAME = "Ahmed Mohamed"
_ADDRESS = "12 Nile Street, Cairo"
_SECRET_FILENAME = "private-national-id-29505011412379.jpg"


def _png_bytes(size: tuple[int, int] = (640, 480)) -> bytes:
    image = Image.new("RGB", size, "green")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _client_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _files(data: bytes, name: str = "id-front.png") -> dict[str, tuple[str, bytes, str]]:
    return {"file": (name, data, "image/png")}


def _case_via_api(
    api_client: TestClient,
    key: str,
    reference: str,
    *,
    bank_code: str = "a",
    national_id: str = _VALID_ID,
    gender: str = "male",
) -> tuple[str, uuid.UUID]:
    """Drive Steps 3-4 so an upload can start from a real case."""
    return_url = f"https://bank-{bank_code}.example/return"
    created = api_client.post(
        "/bank/sessions",
        json={"client_reference": reference, "return_url": return_url, "language": "ar"},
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
            "national_id": national_id,
            "gender": gender,
        },
        headers=_client_headers(token),
    )
    assert personal.status_code == 200, personal.text
    return token, uuid.UUID(personal.json()["case_id"])


async def _case_rows(
    session_factory: async_sessionmaker[AsyncSession],
    case_id: uuid.UUID,
    bank_id: uuid.UUID,
) -> tuple[VerificationCase, VerificationSession]:
    async with session_factory() as session:
        with tenant_scope(bank_id):
            case = await session.get(VerificationCase, case_id)
            assert case is not None
            session_entity = await session.get(VerificationSession, case.session_id)
            assert session_entity is not None
            return case, session_entity


def test_valid_upload_persists_encrypted_document_progress_and_audit(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    document_store: EncryptedFileStore,
) -> None:
    """A valid PNG is stored encrypted, marked in progress and reported safely."""
    token, case_id = _case_via_api(api_client, bank_api_keys["a"].reveal(), "step5-valid")
    image = _png_bytes()

    response = api_client.post(
        "/client/id-document", files=_files(image), headers=_client_headers(token)
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["case_status"] == CaseStatus.ID_VERIFICATION_IN_PROGRESS.value
    assert body["version"] == 1
    assert body["duplicate_document_hash"] is False
    assert body["next_step"] == "id_verification_in_progress"
    assert "storage_key" not in body

    progress = api_client.get("/client/session", headers=_client_headers(token))
    assert progress.status_code == 200, progress.text
    progress_body = progress.json()
    assert progress_body["id_document_uploaded"] is True
    assert progress_body["id_document_version"] == 1
    assert progress_body["current_step"] == "id_verification_in_progress"
    assert progress_body["last_error_codes"] == []
    assert progress_body["retry_counters_remaining"]["file_upload"] == 3
    assert "storage_key" not in progress_body

    stored = document_store.backend
    assert len(list(stored.iter_keys())) == 1
    key = next(iter(stored.iter_keys()))[0]
    assert _SECRET_FILENAME not in key
    assert str(case_id) in key
    raw = stored.get(key)
    assert not raw.startswith(b"\x89PNG")
    assert image not in raw


def test_second_upload_is_rejected_until_resubmission_is_requested(
    api_client: TestClient, bank_api_keys: dict[str, str]
) -> None:
    """Only ready/resubmission cases accept uploads."""
    token, _ = _case_via_api(api_client, bank_api_keys["a"].reveal(), "step5-status")
    first = api_client.post(
        "/client/id-document", files=_files(_png_bytes()), headers=_client_headers(token)
    )
    assert first.status_code == 200, first.text

    second = api_client.post(
        "/client/id-document", files=_files(_png_bytes()), headers=_client_headers(token)
    )
    assert second.status_code == 409
    assert second.json()["error"]["code"] == ErrorCode.SESSION_NOT_READY.value


async def test_new_upload_supersedes_the_previous_document(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """The latest Active document wins; the previous version is Superseded."""
    token, case_id = _case_via_api(api_client, bank_api_keys["a"].reveal(), "step5-supersede")
    first = api_client.post(
        "/client/id-document", files=_files(_png_bytes()), headers=_client_headers(token)
    )
    assert first.status_code == 200, first.text

    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            case = await session.get(VerificationCase, case_id)
            assert case is not None
            transition_case(case, CaseStatus.RESUBMISSION_REQUIRED)
            await session.commit()

    second_image = _png_bytes((700, 500))
    second = api_client.post(
        "/client/id-document", files=_files(second_image), headers=_client_headers(token)
    )
    assert second.status_code == 200, second.text
    assert second.json()["version"] == 2

    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            documents = (
                (
                    await session.execute(
                        select(Document)
                        .where(Document.case_id == case_id)
                        .order_by(Document.version)
                    )
                )
                .scalars()
                .all()
            )
    assert [document.version for document in documents] == [1, 2]
    assert documents[0].status is DocumentStatus.SUPERSEDED
    assert documents[1].status is DocumentStatus.ACTIVE


def test_duplicate_hash_is_per_bank_not_cross_bank(
    api_client: TestClient, bank_api_keys: dict[str, str]
) -> None:
    """A reused image is flagged only for another case of the same bank."""
    image = _png_bytes()
    token_a1, _ = _case_via_api(api_client, bank_api_keys["a"].reveal(), "step5-dup-a1")
    token_a2, _ = _case_via_api(
        api_client,
        bank_api_keys["a"].reveal(),
        "step5-dup-a2",
        national_id=_OTHER_ID,
        gender="female",
    )
    token_b, _ = _case_via_api(
        api_client, bank_api_keys["b"].reveal(), "step5-dup-b", bank_code="b"
    )

    first = api_client.post(
        "/client/id-document", files=_files(image), headers=_client_headers(token_a1)
    )
    assert first.status_code == 200, first.text
    same_bank = api_client.post(
        "/client/id-document", files=_files(image), headers=_client_headers(token_a2)
    )
    assert same_bank.status_code == 200, same_bank.text
    assert same_bank.json()["duplicate_document_hash"] is True

    other_bank = api_client.post(
        "/client/id-document", files=_files(image), headers=_client_headers(token_b)
    )
    assert other_bank.status_code == 200, other_bank.text
    assert other_bank.json()["duplicate_document_hash"] is False


async def test_third_invalid_upload_rejects_case_and_stores_signed_decision(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Invalid uploads consume retries; the third rejects and ends the session."""
    token, case_id = _case_via_api(api_client, bank_api_keys["a"].reveal(), "step5-invalid")
    invalid = b"not-an-image-at-all"

    for attempt in range(3):
        response = api_client.post(
            "/client/id-document",
            files=_files(invalid, name="private-national-id-29505011412379.jpg"),
            headers=_client_headers(token),
        )
        assert response.status_code == 400, response.text
        body = response.json()["error"]
        assert body["code"] == ErrorCode.INVALID_FILE.value
        assert body["details"]["reason_code"] == FileErrorCode.UNSUPPORTED_FORMAT.value
        assert body["details"]["attempts_remaining"] == 2 - attempt

    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            case = await session.get(VerificationCase, case_id)
            assert case is not None
            assert case.status is CaseStatus.REJECTED
            session_entity = await session.get(VerificationSession, case.session_id)
            assert session_entity is not None
            assert session_entity.status is SessionStatus.REJECTED
            decision = (
                await session.execute(select(Decision).where(Decision.case_id == case_id))
            ).scalar_one()
            assert decision.decision is DecisionOutcome.REJECTED
            assert decision.reason_codes == ["RETRY_LIMIT_EXCEEDED"]
            assert decision.signature is not None
            assert decision.payload is not None
            assert decision.signed_at is not None

        with platform_scope():
            actions = (await session.execute(select(AuditLog.action))).scalars().all()
    assert AuditAction.ID_DOCUMENT_REJECTED_INVALID.value in actions
    assert AuditAction.RETRY_LIMIT_EXCEEDED.value in actions


def test_progress_exposes_last_error_codes_and_isolated_counters(
    api_client: TestClient, bank_api_keys: dict[str, str]
) -> None:
    """Only stable reason codes appear; other stages keep all attempts."""
    token, _ = _case_via_api(api_client, bank_api_keys["a"].reveal(), "step5-progress")
    invalid = api_client.post(
        "/client/id-document", files=_files(b"bad"), headers=_client_headers(token)
    )
    assert invalid.status_code == 400, invalid.text

    progress = api_client.get("/client/session", headers=_client_headers(token))
    assert progress.status_code == 200, progress.text
    body = progress.json()
    assert body["last_error_codes"] == [FileErrorCode.UNSUPPORTED_FORMAT.value]
    assert body["retry_counters_remaining"]["file_upload"] == 2
    assert body["retry_counters_remaining"]["image_quality"] == 3
    assert body["retry_counters_remaining"]["ocr"] == 3
    assert "29505011412379" not in str(body)


def test_upload_is_rate_limited_per_session_and_ip(
    api_client: TestClient, bank_api_keys: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Redis rate limiting is separate from the file_upload retry counter."""
    monkeypatch.setattr(get_settings(), "id_upload_max_requests", 1)
    token, _ = _case_via_api(api_client, bank_api_keys["a"].reveal(), "step5-rate")
    first = api_client.post(
        "/client/id-document", files=_files(_png_bytes()), headers=_client_headers(token)
    )
    assert first.status_code == 200, first.text

    second = api_client.post(
        "/client/id-document", files=_files(_png_bytes()), headers=_client_headers(token)
    )
    assert second.status_code == 429
    assert second.json()["error"]["code"] == ErrorCode.RATE_LIMITED.value


@pytest.mark.parametrize(
    "failure_point",
    [
        UploadFailurePoint.AFTER_FILE_WRITE,
        UploadFailurePoint.BEFORE_DB_COMMIT,
        UploadFailurePoint.BEFORE_STATUS_TRANSITION,
    ],
)
async def test_failure_injection_leaves_no_file_or_db_row(
    failure_point: UploadFailurePoint,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
    document_store: EncryptedFileStore,
) -> None:
    """File write, DB flush and status transition are all-or-nothing."""
    bank_id = seeded["bank_a"]
    async with session_factory() as setup:
        with tenant_scope(bank_id):
            session_entity = VerificationSession(
                bank_id=bank_id,
                token_hash=uuid.uuid4().hex,
                status=SessionStatus.LINKED_TO_CASE,
                expires_at=datetime.now(UTC) + timedelta(minutes=10),
            )
            setup.add(session_entity)
            await setup.flush()
            case = VerificationCase(
                bank_id=bank_id,
                session_id=session_entity.id,
                status=CaseStatus.READY_FOR_ID_VERIFICATION,
                full_name=_NAME,
                date_of_birth="1995-05-01",
                address=_ADDRESS,
                national_id=_VALID_ID,
                national_id_blind_index=uuid.uuid4().hex,
                gender=Gender.MALE,
            )
            setup.add(case)
            await setup.commit()
            case_id, session_id = case.id, session_entity.id

    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/client/id-document",
            "headers": [],
            "client": ("127.0.0.1", 1234),
        }
    )
    upload = UploadFile(file=BytesIO(_png_bytes()), filename="id-front.png", headers=Headers())
    async with session_factory() as session:
        with tenant_scope(bank_id):
            case = await session.get(VerificationCase, case_id)
            entity = await session.get(VerificationSession, session_id)
            assert case is not None and entity is not None
            with pytest.raises(RuntimeError, match="Injected failure"):
                await upload_id_document(
                    session,
                    case=case,
                    entity=entity,
                    upload=upload,
                    request=request,
                    store=document_store,
                    failure_point=failure_point,
                )

    async with session_factory() as verify:
        with tenant_scope(bank_id):
            assert (
                await verify.execute(select(Document).where(Document.case_id == case_id))
            ).scalars().all() == []
            reloaded = await verify.get(VerificationCase, case_id)
            assert reloaded is not None
            assert reloaded.status is CaseStatus.READY_FOR_ID_VERIFICATION
    assert list(document_store.backend.iter_keys()) == []


async def test_audit_metadata_has_no_filename_or_pii(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Upload audit entries contain identifiers and codes only."""
    token, _ = _case_via_api(api_client, bank_api_keys["a"].reveal(), "step5-audit")
    response = api_client.post(
        "/client/id-document",
        files=_files(_png_bytes(), name=_SECRET_FILENAME),
        headers=_client_headers(token),
    )
    assert response.status_code == 200, response.text

    async with session_factory() as session:
        with platform_scope():
            rows = (
                await session.execute(
                    select(AuditLog.action, AuditLog.event_metadata).where(
                        AuditLog.bank_id == seeded["bank_a"]
                    )
                )
            ).all()
    serialised = str(rows)
    assert AuditAction.ID_DOCUMENT_UPLOADED.value in serialised
    assert _SECRET_FILENAME not in serialised
    assert _VALID_ID not in serialised
    assert _ADDRESS not in serialised
