"""Step 11B: independent mock bank verification, HTTP contract and E2E flow."""

from __future__ import annotations

import base64
import json
import uuid
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import mock_bank.app as mock_app
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from mock_bank.settings import MockBankSettings
from mock_bank.store import MockBankStore
from mock_bank.verifier import JwksCache, VerificationError, canonical_bytes, verify_webhook
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.enums import DecisionOutcome, DecisionSource
from app.db.tenancy import platform_scope, tenant_scope
from app.modules.consent.notices import CONSENT_NOTICE_VERSION
from app.modules.decisions import service as decision_service
from app.modules.decisions.models import Decision
from app.modules.delivery import service as delivery_service
from app.modules.delivery.models import DecisionDelivery, DeliveryStatus
from app.modules.delivery.ssrf import CallbackTarget

_VECTORS = json.loads(
    (Path(__file__).parent / "vectors" / "signing_vectors.json").read_text(encoding="utf-8")
)
_ACTIVE_KID = "sk-6e12d8d8db07b7e5"
_RETIRED_KID = "sk-38102aa0a94add5a"
_PRIVATE_KEYS = {
    _ACTIVE_KID: "tOpDaJxQWmVTefOgxBzcjNjWgI6LPIHhzimSlr1ED_U",
    _RETIRED_KID: "6mO_Ll54Ih22ULaLtNfdM_bAPnqWsR8S5x40Cz-s6LI",
}
_VECTOR_NOW = datetime(2026, 11, 28, 10, 0, 10, tzinfo=UTC)
_JWKS_URL = "http://api:8000/.well-known/ekyc-keys"
_CALLBACK_URL = "http://mock_bank:9000/webhook"


def _b64url_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _b64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _canonical(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def _jwk(kid: str, status: str) -> dict[str, Any]:
    private = Ed25519PrivateKey.from_private_bytes(_b64url_decode(_PRIVATE_KEYS[kid]))
    public = private.public_key().public_bytes_raw()
    return {
        "kty": "OKP",
        "crv": "Ed25519",
        "kid": kid,
        "x": _b64url(public),
        "alg": "EdDSA",
        "use": "sig",
        "status": status,
    }


def _jwks(kids: tuple[str, ...] = (_ACTIVE_KID, _RETIRED_KID)) -> dict[str, Any]:
    statuses = {_ACTIVE_KID: "active", _RETIRED_KID: "retired"}
    return {"keys": [_jwk(kid, statuses[kid]) for kid in kids]}


def _sign(payload: dict[str, Any], raw: bytes, kid: str) -> str:
    private = Ed25519PrivateKey.from_private_bytes(_b64url_decode(_PRIVATE_KEYS[kid]))
    return _b64url(private.sign(raw))


def _headers(
    payload: dict[str, Any],
    signature: str,
    *,
    delivery_id: str | None = None,
    timestamp: str | None = None,
) -> dict[str, str]:
    decision_id = uuid.UUID(str(payload["decision_id"]))
    return {
        "X-EKYC-Decision-Id": str(payload["decision_id"]),
        "X-EKYC-Delivery-Id": delivery_id
        or str(uuid.uuid5(uuid.NAMESPACE_URL, f"ekyc-decision-delivery:{decision_id}")),
        "X-EKYC-Timestamp": timestamp or _iso(datetime.now(UTC)),
        "X-EKYC-Kid": str(payload["kid"]),
        "X-EKYC-Signature": signature,
        "X-EKYC-Nonce": str(payload["nonce"]),
    }


def _signed_webhook(
    *,
    now: datetime | None = None,
    kid: str = _ACTIVE_KID,
    outcome: str = "verified",
    session_id: uuid.UUID | None = None,
    client_reference: str | None = None,
) -> tuple[dict[str, Any], bytes, str, dict[str, str]]:
    issued = now or datetime.now(UTC)
    payload: dict[str, Any] = {
        "version": 1,
        "decision_id": str(uuid.uuid4()),
        "session_id": str(session_id or uuid.uuid4()),
        "client_reference": client_reference or f"bank-test-{uuid.uuid4().hex[:8]}",
        "bank_id": str(uuid.uuid4()),
        "decided_at": _iso(issued - timedelta(seconds=5)),
        "issued_at": _iso(issued),
        "expires_at": _iso(issued + timedelta(minutes=5)),
        "nonce": str(uuid.uuid4()),
        "kid": kid,
        "outcome": outcome,
        "summary": {
            "id_document": False,
            "biometric": False,
            "automated_checks": False,
        },
    }
    if outcome in {"rejected", "cancelled"}:
        payload["reason_codes"] = (
            ["BLACKLIST_MATCH"] if outcome == "rejected" else ["CONSENT_DECLINED"]
        )
    raw = _canonical(payload)
    signature = _sign(payload, raw, kid)
    return payload, raw, signature, _headers(payload, signature, timestamp=_iso(issued))


@pytest.fixture
def mock_bank_client(tmp_path: Path) -> Iterator[tuple[TestClient, mock_app.MockBankContext]]:
    """An in-process receiver backed by a fresh independent SQLite database."""
    db_path = tmp_path / "mock_bank.sqlite3"
    store = MockBankStore(db_path)
    store.initialize()
    settings = MockBankSettings(
        environment="development",
        db_path=db_path,
        platform_api_key="synthetic-test-bank-key",
    )

    def fake_platform_session(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "session_id": str(uuid.uuid4()),
                "expires_at": "2030-01-01T00:00:00Z",
                "launch_url": f"/client/redeem?token={uuid.uuid4().hex}",
                "status": "initiated",
                "reused": False,
                "launch_token": "not-returned-by-mock-bank",
            },
        )

    context = mock_app.MockBankContext(
        settings=settings,
        store=store,
        jwks=JwksCache(_JWKS_URL, 300.0, fetcher=lambda: _jwks()),
        platform_transport=httpx.MockTransport(fake_platform_session),
    )
    mock_app.app.dependency_overrides[mock_app.get_context] = lambda: context
    try:
        with TestClient(mock_app.app) as test_client:
            yield test_client, context
    finally:
        mock_app.app.dependency_overrides.clear()


def _bridge_delivery(
    monkeypatch: pytest.MonkeyPatch,
    mock_client: TestClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Route the platform's real outbox POST into the in-process mock receiver."""
    target = CallbackTarget(
        host="mock_bank",
        port=9000,
        pinned_ip="127.0.0.1",
        scheme="http",
        send_url=_CALLBACK_URL,
        host_header="mock_bank",
    )
    monkeypatch.setattr(delivery_service, "SessionFactory", session_factory)
    monkeypatch.setattr(delivery_service, "resolve_callback_target", lambda _value: target)

    async def fake_post(_self: Any, url: str, **kwargs: Any) -> httpx.Response:
        response = mock_client.post(url, content=kwargs["content"], headers=dict(kwargs["headers"]))
        return httpx.Response(
            response.status_code,
            json=response.json(),
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)


@pytest.mark.parametrize("vector", _VECTORS, ids=[item["name"] for item in _VECTORS])
def test_mock_bank_verifies_shared_signing_vectors(vector: dict[str, Any]) -> None:
    """The receiver accepts the frozen platform vectors over the same byte contract."""
    raw = vector["canonical_json"].encode("utf-8")
    payload = vector["payload"]
    headers = _headers(payload, vector["signature_b64url"], timestamp=_iso(_VECTOR_NOW))
    cache = JwksCache(_JWKS_URL, 300.0, fetcher=lambda: _jwks())
    verified = verify_webhook(raw, headers, cache, now=_VECTOR_NOW, tolerance_seconds=300)
    assert verified.canonical == raw
    assert verified.payload == payload
    assert canonical_bytes(payload) == raw
    assert verified.delivery_id == headers["X-EKYC-Delivery-Id"]


def test_mock_bank_rejects_non_canonical_and_tampered_bytes() -> None:
    """Whitespace and an altered outcome both invalidate the original signature."""
    payload, raw, _signature, headers = _signed_webhook()
    cache = JwksCache(_JWKS_URL, 300.0, fetcher=lambda: _jwks())
    now = datetime.fromisoformat(payload["issued_at"].replace("Z", "+00:00"))

    with pytest.raises(VerificationError) as whitespace:
        verify_webhook(raw + b" ", headers, cache, now=now)
    assert whitespace.value.status_code == 400
    assert whitespace.value.code == "NON_CANONICAL_BODY"

    tampered = dict(payload, outcome="pending_manual_review")
    with pytest.raises(VerificationError) as invalid:
        verify_webhook(_canonical(tampered), headers, cache, now=now)
    assert invalid.value.status_code == 401
    assert invalid.value.code == "SIGNATURE_INVALID"


def test_mock_bank_enforces_timestamp_window_and_expiry() -> None:
    """Replay limits are checked before and after signature verification."""
    payload, raw, _signature, headers = _signed_webhook()
    cache = JwksCache(_JWKS_URL, 300.0, fetcher=lambda: _jwks())
    issued = datetime.fromisoformat(payload["issued_at"].replace("Z", "+00:00"))

    future = dict(headers, **{"X-EKYC-Timestamp": _iso(issued + timedelta(seconds=601))})
    with pytest.raises(VerificationError) as replay:
        verify_webhook(raw, future, cache, now=issued)
    assert replay.value.code == "TIMESTAMP_OUT_OF_WINDOW"

    expired_at = datetime.fromisoformat(payload["expires_at"].replace("Z", "+00:00"))
    expired_headers = dict(headers, **{"X-EKYC-Timestamp": _iso(expired_at)})
    with pytest.raises(VerificationError) as expired:
        verify_webhook(raw, expired_headers, cache, now=expired_at + timedelta(seconds=1))
    assert expired.value.code == "EXPIRED_DECISION"


def test_mock_bank_refetches_jwks_once_for_a_rotated_kid() -> None:
    """A retired key becomes verifiable after exactly one fresh JWKS fetch."""
    payload, raw, _signature, headers = _signed_webhook(kid=_RETIRED_KID, outcome="rejected")
    fetches: list[int] = []
    published = [{"keys": _jwks((_ACTIVE_KID,))["keys"]}, {"keys": _jwks()["keys"]}]

    def fetcher() -> dict[str, Any]:
        fetches.append(1)
        return published.pop(0) if len(published) > 1 else published[0]

    cache = JwksCache(_JWKS_URL, 300.0, fetcher=fetcher)
    cache.refresh()
    fetches.clear()
    verified = verify_webhook(
        raw,
        headers,
        cache,
        now=datetime.fromisoformat(payload["issued_at"].replace("Z", "+00:00")),
    )
    assert verified.kid == _RETIRED_KID
    assert len(fetches) == 1
    assert cache.snapshot()["keys"] == 2


def test_missing_headers_return_a_contract_error(mock_bank_client: tuple[TestClient, Any]) -> None:
    """Missing X-EKYC headers are a 400, not FastAPI's schema-validation 422."""
    client, _context = mock_bank_client
    response = client.post("/webhook", content=b"{}", headers={"X-EKYC-Kid": _ACTIVE_KID})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "MISSING_HEADER"


def test_webhook_is_idempotent_and_delivery_id_conflicts_are_rejected(
    mock_bank_client: tuple[TestClient, Any],
) -> None:
    """A retry returns 2xx without a second record; a changed body is a conflict."""
    client, context = mock_bank_client
    payload, raw, _signature, headers = _signed_webhook(outcome="rejected")
    reference = str(payload["client_reference"])
    context.store.register_application(client_reference=reference, failures_remaining=0)

    first = client.post("/webhook", content=raw, headers=headers)
    assert first.status_code == 200, first.text
    assert first.json() == {
        "status": "accepted",
        "signature_verified": True,
        "delivery_id": headers["X-EKYC-Delivery-Id"],
        "decision_id": payload["decision_id"],
        "session_id": payload["session_id"],
        "outcome": "rejected",
        "kid": _ACTIVE_KID,
        "delivery_attempts": 1,
    }
    duplicate = client.post("/webhook", content=raw, headers=headers)
    assert duplicate.status_code == 200
    assert duplicate.json()["status"] == "duplicate"

    listed = client.get("/decisions")
    assert listed.status_code == 200
    assert len(listed.json()) == 1
    assert "payload" not in listed.json()[0]
    assert "signature" not in listed.json()[0]

    changed = dict(payload, nonce=str(uuid.uuid4()))
    changed_raw = _canonical(changed)
    changed_headers = _headers(
        changed,
        _sign(changed, changed_raw, _ACTIVE_KID),
        delivery_id=headers["X-EKYC-Delivery-Id"],
    )
    conflict = client.post("/webhook", content=changed_raw, headers=changed_headers)
    assert conflict.status_code == 400
    assert conflict.json()["error"]["code"] == "DELIVERY_CONFLICT"
    assert len(client.get("/decisions").json()) == 1
    assert context.store.attempt_count(headers["X-EKYC-Delivery-Id"]) == 3


def test_application_registration_creates_a_fresh_application_and_exposes_no_secrets(
    mock_bank_client: tuple[TestClient, Any],
) -> None:
    """Re-registering an application keeps its id and resets injected failures."""
    client, _context = mock_bank_client
    body = {"client_reference": "bank-app-7", "failures_remaining": 2}
    first = client.post("/applications", json=body)
    assert first.status_code == 201
    second = client.post("/applications", json={"client_reference": "bank-app-7"})
    assert second.status_code == 201
    assert first.json()["application_id"] != second.json()["application_id"]
    assert first.json()["client_reference"] != second.json()["client_reference"]
    assert first.json()["session_id"] != second.json()["session_id"]
    assert first.json()["verification_url"].startswith("http://localhost:3000/client/redeem?")
    assert second.json()["failures_remaining"] == 0

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert health.json()["environment"] == "development"
    assert health.json()["counts"]["applications"] == 2
    assert health.json()["jwks"]["url"] == _JWKS_URL


def test_dev_failure_injection_is_refused_outside_development(
    mock_bank_client: tuple[TestClient, Any],
) -> None:
    """The receiver cannot be armed for outages in staging or production."""
    client, context = mock_bank_client
    production = replace(context, settings=replace(context.settings, environment="production"))
    mock_app.app.dependency_overrides[mock_app.get_context] = lambda: production
    response = client.post(
        "/applications", json={"client_reference": "bank-app-prod", "failures_remaining": 1}
    )
    assert response.status_code == 403


def test_mock_bank_retries_injected_outages_then_accepts(
    mock_bank_client: tuple[TestClient, Any],
) -> None:
    """Dev failure injection returns 503 first, then a normal 2xx acceptance."""
    client, context = mock_bank_client
    payload, raw, _signature, headers = _signed_webhook()
    reference = str(payload["client_reference"])
    context.store.register_application(client_reference=reference, failures_remaining=2)
    codes = [client.post("/webhook", content=raw, headers=headers).status_code for _ in range(3)]
    assert codes == [503, 503, 200]
    assert context.store.attempt_count(headers["X-EKYC-Delivery-Id"]) == 3
    assert client.get("/health").json()["counts"]["decisions"] == 1
    detail = client.get(f"/decisions/{payload['session_id']}")
    assert detail.status_code == 200
    assert detail.json()["delivery_attempts"] == 3
    assert detail.json()["payload"]["client_reference"] == reference


async def test_e2e_consent_decline_is_delivered_and_verified_by_the_mock_bank(
    monkeypatch: pytest.MonkeyPatch,
    api_client: TestClient,
    mock_bank_client: tuple[TestClient, Any],
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
    bank_api_keys: dict[str, str],
) -> None:
    """HTTP bank/client calls plus the real outbox produce a verified CANCELLED decision."""
    mock_client, context = mock_bank_client
    reference = f"e2e-cancel-{uuid.uuid4().hex[:8]}"
    context.store.register_application(client_reference=reference, failures_remaining=0)
    created = api_client.post(
        "/bank/sessions",
        json={"client_reference": reference, "return_url": "https://bank-a.example/return"},
        headers={"X-API-Key": bank_api_keys["a"].reveal()},
    )
    assert created.status_code == 200, created.text
    session_id = created.json()["session_id"]
    redeemed = api_client.post(
        "/client/session/redeem", json={"launch_token": created.json()["launch_token"]}
    )
    assert redeemed.status_code == 200, redeemed.text
    token = redeemed.json()["access_token"]
    declined = api_client.post(
        "/client/consent",
        json={"decision": "declined", "notice_version": CONSENT_NOTICE_VERSION},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert declined.status_code == 200, declined.text

    _bridge_delivery(monkeypatch, mock_client, session_factory)
    async with session_factory() as session:
        with platform_scope():
            decision_id = (
                await session.execute(
                    select(Decision.id).where(Decision.session_id == uuid.UUID(session_id))
                )
            ).scalar_one()
            delivery_id = (
                await session.execute(
                    select(DecisionDelivery.id).where(DecisionDelivery.decision_id == decision_id)
                )
            ).scalar_one()
    assert await delivery_service.deliver_one(delivery_id) is True

    async with session_factory() as session:
        with platform_scope():
            delivery = await session.get(DecisionDelivery, delivery_id)
            assert delivery is not None
            assert delivery.status is DeliveryStatus.SENT
            assert delivery.attempts == 1

    pulled = api_client.get(
        f"/bank/sessions/{session_id}/decision", headers={"X-API-Key": bank_api_keys["a"].reveal()}
    )
    assert pulled.status_code == 200, pulled.text
    bank_body = pulled.json()
    assert bank_body["state"] == "FINAL"
    assert bank_body["status"] == DecisionOutcome.CANCELLED.value
    assert bank_body["kid"] == _ACTIVE_KID

    received = mock_client.get(f"/decisions/{session_id}")
    assert received.status_code == 200, received.text
    bank_decision = received.json()
    assert bank_decision["signature_verified"] is True
    assert bank_decision["outcome"] == "cancelled"
    assert bank_decision["delivery_id"] == str(delivery_id)
    assert bank_decision["payload"] == bank_body["payload"]
    assert bank_decision["signature"] == bank_body["signature"]

    client_state = api_client.get("/client/session", headers={"Authorization": f"Bearer {token}"})
    assert client_state.status_code == 200, client_state.text
    client_body = client_state.json()
    assert set(client_body["redirect"]) == {"redirect_url"}
    assert client_body["redirect"]["redirect_url"].endswith(
        f"session_id={session_id}&outcome=cancelled"
    )
    assert bank_decision["kid"] not in json.dumps(client_body)


async def test_e2e_signed_webhook_and_tenant_scoped_pull_agree(
    monkeypatch: pytest.MonkeyPatch,
    api_client: TestClient,
    mock_bank_client: tuple[TestClient, Any],
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
    bank_api_keys: dict[str, str],
) -> None:
    """A verified decision crosses HTTP pull and independent mock-bank APIs intact."""
    mock_client, context = mock_bank_client
    reference = f"e2e-verified-{uuid.uuid4().hex[:8]}"
    context.store.register_application(client_reference=reference, failures_remaining=0)
    created = api_client.post(
        "/bank/sessions",
        json={"client_reference": reference, "return_url": "https://bank-a.example/return"},
        headers={"X-API-Key": bank_api_keys["a"].reveal()},
    )
    assert created.status_code == 200, created.text
    session_id = uuid.UUID(created.json()["session_id"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            decision = await decision_service.create_decision(
                session,
                bank_id=seeded["bank_a"],
                outcome=DecisionOutcome.VERIFIED,
                session_id=session_id,
                source=DecisionSource.AUTOMATED,
            )
            await session.commit()
    assert decision.payload is not None
    assert decision.signature is not None

    _bridge_delivery(monkeypatch, mock_client, session_factory)
    async with session_factory() as session:
        with platform_scope():
            delivery_id = (
                await session.execute(
                    select(DecisionDelivery.id).where(DecisionDelivery.decision_id == decision.id)
                )
            ).scalar_one()
    assert await delivery_service.deliver_one(delivery_id) is True

    pulled = api_client.get(
        f"/bank/sessions/{session_id}/decision", headers={"X-API-Key": bank_api_keys["a"].reveal()}
    )
    assert pulled.status_code == 200, pulled.text
    bank_body = pulled.json()
    assert bank_body["state"] == "FINAL"
    assert bank_body["payload"] == json.loads(decision.payload)
    assert bank_body["signature"] == _b64url(decision.signature)

    detail = mock_client.get(f"/decisions/{session_id}")
    assert detail.status_code == 200, detail.text
    received = detail.json()
    assert received["outcome"] == "verified"
    assert received["canonical_json"] == decision.payload
    assert received["signature"] == bank_body["signature"]
    assert received["kid"] == _ACTIVE_KID
    for forbidden in ("national_id", "full_name", "score", "threshold"):
        assert forbidden not in received["canonical_json"]

    other_bank = api_client.get(
        f"/bank/sessions/{session_id}/decision", headers={"X-API-Key": bank_api_keys["b"].reveal()}
    )
    assert other_bank.status_code == 404
