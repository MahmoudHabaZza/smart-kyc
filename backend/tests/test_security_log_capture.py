from __future__ import annotations

import base64
import re
import uuid
from io import BytesIO
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.tenancy import platform_scope
from app.modules.cases.models import CaseStatus, Document
from app.modules.decisions.models import Decision
from app.modules.delivery import service as delivery_service
from app.modules.delivery.models import DecisionDelivery
from app.workers import hooks, tasks
from tests.test_step7_id_verification import _run_pipeline
from tests.test_step8_client import _start
from tests.test_step11b_mock_bank import _bridge_delivery, _jwks


@pytest.fixture
def mock_bank_receiver(tmp_path: Any) -> Any:
    from mock_bank import app as mock_app
    from mock_bank.settings import MockBankSettings
    from mock_bank.store import MockBankStore
    from mock_bank.verifier import JwksCache

    database = tmp_path / "log-capture-mock-bank.sqlite3"
    store = MockBankStore(database)
    store.initialize()

    def fake_platform_session(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "session_id": str(uuid.uuid4()),
                "expires_at": "2030-01-01T00:00:00Z",
                "launch_url": f"/client/redeem?token={uuid.uuid4().hex}",
                "status": "initiated",
                "reused": False,
            },
        )

    context = mock_app.MockBankContext(
        settings=MockBankSettings(
            environment="development",
            db_path=database,
            platform_api_key="synthetic-test-bank-key",
        ),
        store=store,
        jwks=JwksCache("http://api:8000/.well-known/ekyc-keys", 300.0, fetcher=lambda: _jwks()),
        platform_transport=httpx.MockTransport(fake_platform_session),
    )
    mock_app.app.dependency_overrides[mock_app.get_context] = lambda: context
    try:
        with TestClient(mock_app.app) as client:
            yield client, context
    finally:
        mock_app.app.dependency_overrides.clear()


def _contains_any(text: str, values: list[str]) -> bool:
    return any(value and value in text for value in values)


@pytest.mark.asyncio
async def test_complete_client_flow_logs_do_not_contain_pii_or_secrets(
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    api_client: TestClient,
    mock_bank_receiver: tuple[TestClient, Any],
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    document_store: Any,
    dispatched_id_verifications: list[tuple[uuid.UUID, uuid.UUID]],
) -> None:
    """Capture request, worker, signing and delivery logs for a complete flow."""
    from tests.test_step7_id_verification import _ADDRESS, _NAME, _VALID_ID
    from tests.test_step7_id_verification import _upload as upload_id
    from tests.test_step8_client import _upload as upload_selfie

    mock_client, mock_bank_context = mock_bank_receiver
    reference = f"log-capture-{uuid.uuid4().hex}"
    mock_bank_context.store.register_application(client_reference=reference, failures_remaining=0)

    monkeypatch.setattr(tasks, "SessionFactory", session_factory)
    monkeypatch.setattr(tasks, "get_document_store", lambda: document_store)
    monkeypatch.setattr(hooks, "enqueue_decision_delivery", lambda _delivery_id: None)
    monkeypatch.setattr("app.workers.pipeline.enqueue_automated_verification", lambda *_args: None)
    monkeypatch.setattr(tasks, "dispatch_automated_verification", lambda *_args: None)

    created = api_client.post(
        "/bank/sessions",
        headers={"X-API-Key": bank_api_keys["a"].reveal()},
        json={
            "client_reference": reference,
            "return_url": "https://bank-a.example/return",
        },
    )
    assert created.status_code == 200
    session_id = uuid.UUID(created.json()["session_id"])
    redeemed = api_client.post(
        "/client/session/redeem", json={"launch_token": created.json()["launch_token"]}
    )
    assert redeemed.status_code == 200
    access_token = redeemed.json()["access_token"]
    headers = {"Authorization": f"Bearer {access_token}"}
    from app.modules.consent.notices import CONSENT_NOTICE_VERSION

    consent = api_client.post(
        "/client/consent",
        headers=headers,
        json={"decision": "accepted", "notice_version": CONSENT_NOTICE_VERSION},
    )
    assert consent.status_code == 200
    personal = api_client.post(
        "/client/personal-info",
        headers=headers,
        json={
            "full_name": _NAME,
            "date_of_birth": "1995-05-01",
            "address": _ADDRESS,
            "national_id": _VALID_ID,
            "gender": "male",
        },
    )
    assert personal.status_code == 200
    case_id = uuid.UUID(personal.json()["case_id"])

    id_upload = upload_id(api_client, access_token)
    assert id_upload.status_code == 200
    assert await _run_pipeline(seeded["bank_a"], case_id) == CaseStatus.ID_VERIFICATION_PASSED.value
    assert _start(api_client, access_token).status_code == 200
    image_buffer = BytesIO()
    Image.new("RGB", (640, 640), "red").save(image_buffer, format="PNG")
    selfie_upload = upload_selfie(api_client, access_token, image_buffer.getvalue())
    assert selfie_upload.status_code == 200
    assert (
        await tasks._run_biometric_verification(seeded["bank_a"], case_id)
        == CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS.value
    )
    assert (
        await tasks._run_automated_verification(seeded["bank_a"], case_id)
        == CaseStatus.AUTOMATED_CHECKS_PASSED.value
    )
    assert await tasks._run_decision(case_id) == CaseStatus.VERIFIED.value

    _bridge_delivery(monkeypatch, mock_client, session_factory)
    async with session_factory() as session:
        with platform_scope():
            decision = await session.scalar(
                select(Decision).where(Decision.session_id == session_id)
            )
            assert decision is not None and decision.signature is not None
            delivery = await session.scalar(
                select(DecisionDelivery).where(DecisionDelivery.decision_id == decision.id)
            )
            assert delivery is not None
            signature_b64 = base64.urlsafe_b64encode(decision.signature).decode().rstrip("=")
            storage_keys = list(
                (
                    await session.scalars(
                        select(Document.storage_key).where(Document.case_id == case_id)
                    )
                ).all()
            )
    assert await delivery_service.deliver_one(delivery.id) is True

    captured = capsys.readouterr()
    logs = caplog.text + captured.out + captured.err
    sensitive = [
        _VALID_ID,
        _NAME,
        _ADDRESS,
        bank_api_keys["a"].reveal(),
        created.json()["launch_token"],
        access_token,
        signature_b64,
        str(document_store.backend.root),
        *storage_keys,
    ]
    # Negative control proves this checker rejects a deliberate synthetic leak.
    synthetic_leak = "ordinary log SYNTHETIC_PII_LEAK"
    assert _contains_any(synthetic_leak, ["SYNTHETIC_PII_LEAK"])
    assert not _contains_any("ordinary log", ["SYNTHETIC_PII_LEAK"])
    assert not _contains_any(logs, sensitive)
    assert not re.search(r"(?i)bearer\s+[a-z0-9._~-]{20,}", logs)
