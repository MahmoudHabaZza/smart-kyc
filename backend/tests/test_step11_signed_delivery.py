"""Step 11A: canonical signatures, outbox delivery and bank/client hand-off."""

from __future__ import annotations

import json
import socket
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.disclosure import assert_no_internal_automated_terms
from app.core.enums import AuditAction, DecisionOutcome, DecisionSource
from app.core.errors import AppError, ErrorCode
from app.db.tenancy import platform_scope, tenant_scope
from app.modules.audit.models import AuditLog
from app.modules.banks.service import create_bank
from app.modules.cases.models import CaseStatus, VerificationCase
from app.modules.cases.state_machine import transition_case
from app.modules.client.router import SessionStatusResponse
from app.modules.client.security import create_client_token
from app.modules.consent.notices import CONSENT_NOTICE_VERSION
from app.modules.decisions import router as decisions_router
from app.modules.decisions import service as decision_service
from app.modules.decisions.models import Decision
from app.modules.delivery import service as delivery_service
from app.modules.delivery import ssrf as delivery_ssrf
from app.modules.delivery.models import DecisionDelivery, DeliveryStatus, stable_delivery_id
from app.modules.delivery.ssrf import (
    CallbackTarget,
    UnsafeCallbackError,
    resolve_callback_target,
    validate_callback_url_for_storage,
)
from app.modules.sessions.models import SessionStatus, VerificationSession
from app.modules.signing import cli as signing_cli
from app.modules.signing.keycodec import decode_private_key, decode_public_key
from app.modules.signing.keys import get_key_ring
from app.modules.signing.payload import PAYLOAD_FIELDS, canonical_json, iso_utc
from app.modules.signing.signer import (
    encode_signature,
    sign_canonical_payload,
    verify_signature,
)
from tests.test_step6_pipeline import _seed_case

_VECTORS = json.loads(
    (Path(__file__).parent / "vectors" / "signing_vectors.json").read_text(encoding="utf-8")
)
_RETIRED_KID = "sk-38102aa0a94add5a"
_RETIRED_PRIVATE = "6mO_Ll54Ih22ULaLtNfdM_bAPnqWsR8S5x40Cz-s6LI"
_ACTIVE_KID = "sk-6e12d8d8db07b7e5"
_RETURN_URL = "https://bank-a.example/return"


def _bank_headers(key: str) -> dict[str, str]:
    return {"X-API-Key": key}


def _client_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _signed_case(
    session_factory: async_sessionmaker[AsyncSession],
    bank_id: uuid.UUID,
    *,
    outcome: DecisionOutcome = DecisionOutcome.VERIFIED,
    reason_codes: list[str] | None = None,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    """Create a case, sign one decision and return case/session/decision ids."""
    case = await _seed_case(session_factory, bank_id)
    async with session_factory() as session:
        with tenant_scope(bank_id):
            decision = await decision_service.create_decision(
                session,
                bank_id=bank_id,
                outcome=outcome,
                reason_codes=reason_codes or [],
                case_id=case.id,
                source=DecisionSource.AUTOMATED,
            )
            await session.commit()
    return case.id, case.session_id, decision.id


async def _load(
    session_factory: async_sessionmaker[AsyncSession], decision_id: uuid.UUID
) -> Decision:
    async with session_factory() as session:
        with platform_scope():
            decision = await session.get(Decision, decision_id)
            assert decision is not None
            return decision


async def _delivery(
    session_factory: async_sessionmaker[AsyncSession], decision_id: uuid.UUID
) -> DecisionDelivery:
    async with session_factory() as session:
        with platform_scope():
            delivery = (
                await session.execute(
                    select(DecisionDelivery).where(DecisionDelivery.decision_id == decision_id)
                )
            ).scalar_one()
            return delivery


@pytest.mark.parametrize("vector", _VECTORS, ids=[item["name"] for item in _VECTORS])
def test_golden_signing_vectors_verify_exactly(vector: dict[str, Any]) -> None:
    """Frozen bytes and signatures catch accidental canonical-format changes."""
    payload = vector["payload"]
    canonical = canonical_json(payload)
    assert canonical.decode("utf-8") == vector["canonical_json"]
    assert verify_signature(canonical, vector["signature_b64url"], payload["kid"]) is True
    assert verify_signature(canonical + b" ", vector["signature_b64url"], payload["kid"]) is False
    has_reasons = "reason_codes" in payload
    assert has_reasons == (payload["outcome"] in {"rejected", "cancelled"})
    assert set(payload) <= PAYLOAD_FIELDS
    text = vector["canonical_json"]
    for forbidden in ("national_id", "full_name", "address", "score", "threshold"):
        assert forbidden not in text


def test_canonical_payload_rejects_pii_and_unknown_reason_codes() -> None:
    """Opaque references and stable codes are enforced before signing."""
    with pytest.raises(ValueError, match="opaque"):
        canonical_json({**_VECTORS[0]["payload"], "client_reference": "john.doe@example.com"})
    with pytest.raises(ValueError, match="known application codes"):
        canonical_json({**_VECTORS[1]["payload"], "reason_codes": ["FREE_TEXT_CUSTOMER_DETAILS"]})


def test_backoff_never_exceeds_the_configured_ceiling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Jitter is bounded by the same maximum as the exponential delay."""
    settings = SimpleNamespace(
        delivery_backoff_base_seconds=2.0,
        delivery_backoff_max_seconds=10.0,
        signature_max_retries=5,
    )
    monkeypatch.setattr(delivery_service.random, "uniform", lambda *_args: 1.2)
    assert delivery_service._backoff_seconds(50, settings) <= 10.0
    assert decision_service._backoff_seconds(50, settings) <= 10.0


def test_key_rotation_keeps_retired_keys_verifiable(capsys: pytest.CaptureFixture[str]) -> None:
    """Only the active kid signs, but every published kid can verify old data."""
    ring = get_key_ring()
    assert set(ring.keys) == {_ACTIVE_KID, _RETIRED_KID}
    jwks = ring.jwks()
    assert {item["kid"] for item in jwks["keys"]} == {_ACTIVE_KID, _RETIRED_KID}
    assert all(
        item["kty"] == "OKP" and item["crv"] == "Ed25519" and item["use"] == "sig"
        for item in jwks["keys"]
    )
    assert {item["kid"]: item["status"] for item in jwks["keys"]} == {
        _ACTIVE_KID: "active",
        _RETIRED_KID: "retired",
    }

    payload = dict(_VECTORS[0]["payload"])
    payload["kid"] = _RETIRED_KID
    canonical = canonical_json(payload)
    retired_signature = encode_signature(decode_private_key(_RETIRED_PRIVATE).sign(canonical))
    assert verify_signature(canonical, retired_signature, _RETIRED_KID) is True
    assert verify_signature(canonical, retired_signature, _ACTIVE_KID) is False
    active_kid, active_signature = sign_canonical_payload(canonical)
    assert active_kid == _ACTIVE_KID
    assert verify_signature(canonical, encode_signature(active_signature), _ACTIVE_KID) is True

    assert signing_cli.main(["show"]) == 0
    assert json.loads(capsys.readouterr().out) == jwks
    assert signing_cli.main(["generate", "--kid", "sk-cli-test"]) == 0
    generated = json.loads(capsys.readouterr().out)
    private_key = decode_private_key(generated["private_key_b64url"])
    public_key = decode_public_key(generated["public_key_b64url"])
    assert private_key.public_key().public_bytes_raw() == public_key.public_bytes_raw()


def test_well_known_endpoint_publishes_only_public_key_data(api_client: TestClient) -> None:
    """Banks can fetch the active and retired public keys without credentials."""
    response = api_client.get("/.well-known/ekyc-keys")
    assert response.status_code == 200
    assert response.json() == get_key_ring().jwks()
    assert all("private" not in json.dumps(item).lower() for item in response.json()["keys"])


async def test_verified_signature_failure_routes_to_manual_review(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    """A VERIFIED decision is never delivered or approved without a signature."""

    def broken_ring() -> Any:
        msg = "signer unavailable"
        raise RuntimeError(msg)

    case = await _seed_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            monkeypatch.setattr(decision_service, "get_key_ring", broken_ring)
            decision = await decision_service.create_decision(
                session,
                bank_id=seeded["bank_a"],
                outcome=DecisionOutcome.VERIFIED,
                case_id=case.id,
            )
            await session.commit()
            decision_id = decision.id

    stored = await _load(session_factory, decision_id)
    assert stored.decision is DecisionOutcome.PENDING_MANUAL_REVIEW
    assert stored.reason_codes == [ErrorCode.SIGNATURE_FAILURE.value]
    assert stored.signature is None
    assert stored.signature_next_attempt_at is None
    async with session_factory() as session:
        with platform_scope():
            deliveries = (
                (
                    await session.execute(
                        select(DecisionDelivery).where(DecisionDelivery.decision_id == decision_id)
                    )
                )
                .scalars()
                .all()
            )
            actions = (
                (
                    await session.execute(
                        select(AuditLog.action).where(
                            AuditLog.target_type == "decision",
                            AuditLog.target_id == str(decision_id),
                        )
                    )
                )
                .scalars()
                .all()
            )
    assert deliveries == []
    assert AuditAction.SIGNATURE_FAILED.value in actions


async def test_rejected_signature_retries_and_then_signs(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    """Rejected/cancelled decisions keep their outcome and retry signing."""

    def broken_ring() -> Any:
        msg = "signer unavailable"
        raise RuntimeError(msg)

    case = await _seed_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            with monkeypatch.context() as broken:
                broken.setattr(decision_service, "get_key_ring", broken_ring)
                decision = await decision_service.create_decision(
                    session,
                    bank_id=seeded["bank_a"],
                    outcome=DecisionOutcome.REJECTED,
                    reason_codes=[ErrorCode.BLACKLIST_MATCH.value],
                    case_id=case.id,
                )
            await session.commit()
            decision_id = decision.id
            assert decision.signature is None
            assert decision.decision is DecisionOutcome.REJECTED
            assert decision.signature_next_attempt_at is not None
            await session.execute(
                update(Decision)
                .where(Decision.id == decision_id)
                .values(signature_next_attempt_at=datetime.now(UTC) - timedelta(seconds=1))
            )
            await session.commit()

    monkeypatch.setattr(decision_service, "SessionFactory", session_factory)
    assert await decision_service.retry_pending_signatures() == 1

    stored = await _load(session_factory, decision_id)
    assert stored.decision is DecisionOutcome.REJECTED
    assert stored.signature is not None
    assert stored.signing_kid == _ACTIVE_KID
    assert stored.signature_error_code is None
    delivery = await _delivery(session_factory, decision_id)
    assert delivery.status is DeliveryStatus.PENDING


async def test_persistent_signature_failure_stops_retrying(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    """A terminal signing failure is audited and never loops forever."""

    def broken_ring() -> Any:
        msg = "signer unavailable"
        raise RuntimeError(msg)

    case = await _seed_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            monkeypatch.setattr(decision_service, "get_key_ring", broken_ring)
            decision = await decision_service.create_decision(
                session,
                bank_id=seeded["bank_a"],
                outcome=DecisionOutcome.CANCELLED,
                reason_codes=[ErrorCode.CONSENT_DECLINED.value],
                case_id=case.id,
            )
            await session.commit()
            decision_id = decision.id
            attempts = get_settings_retry_limit() - 1
            await session.execute(
                update(Decision)
                .where(Decision.id == decision_id)
                .values(signature_attempts=attempts)
            )
            await session.commit()
            await session.refresh(decision)
            await decision_service._attempt_signature(session, decision)
            await session.commit()

    stored = await _load(session_factory, decision_id)
    assert stored.signature is None
    assert stored.signature_next_attempt_at is None
    assert stored.signature_error_code == ErrorCode.SIGNATURE_FAILED_PERSISTENT.value
    async with session_factory() as session:
        with platform_scope():
            actions = (
                (
                    await session.execute(
                        select(AuditLog.action).where(
                            AuditLog.action == AuditAction.SIGNATURE_FAILED_PERSISTENT.value
                        )
                    )
                )
                .scalars()
                .all()
            )
    assert AuditAction.SIGNATURE_FAILED_PERSISTENT.value in actions


async def test_create_decision_does_not_bypass_signature_backoff(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    """Repeated callers cannot retry an unsigned terminal decision early."""

    def broken_ring() -> Any:
        msg = "signer unavailable"
        raise RuntimeError(msg)

    case = await _seed_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            with monkeypatch.context() as broken:
                broken.setattr(decision_service, "get_key_ring", broken_ring)
                decision = await decision_service.create_decision(
                    session,
                    bank_id=seeded["bank_a"],
                    outcome=DecisionOutcome.REJECTED,
                    reason_codes=[ErrorCode.BLACKLIST_MATCH.value],
                    case_id=case.id,
                )
            await session.commit()
            decision_id = decision.id

    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            repeated = await decision_service.create_decision(
                session,
                bank_id=seeded["bank_a"],
                outcome=DecisionOutcome.REJECTED,
                reason_codes=[ErrorCode.BLACKLIST_MATCH.value],
                case_id=case.id,
            )
            await session.commit()
    stored = await _load(session_factory, decision_id)
    assert stored.id == repeated.id
    assert stored.signature is None
    assert stored.signature_attempts == 1

    async with session_factory() as session:
        with platform_scope():
            await session.execute(
                update(Decision)
                .where(Decision.id == decision_id)
                .values(signature_next_attempt_at=datetime.now(UTC) - timedelta(seconds=1))
            )
            await session.commit()
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            await decision_service.create_decision(
                session,
                bank_id=seeded["bank_a"],
                outcome=DecisionOutcome.REJECTED,
                reason_codes=[ErrorCode.BLACKLIST_MATCH.value],
                case_id=case.id,
            )
            await session.commit()
    assert (await _load(session_factory, decision_id)).signature is not None


def get_settings_retry_limit() -> int:
    """Read the configured signing retry ceiling without caching another Settings."""
    from app.core.config import get_settings

    return get_settings().signature_max_retries


async def test_signed_decision_rows_are_immutable(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    """Neither a status change nor a payload edit can alter a signed decision."""
    _case_id, _session_id, decision_id = await _signed_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with platform_scope():
            with pytest.raises(IntegrityError):
                await session.execute(
                    update(Decision)
                    .where(Decision.id == decision_id)
                    .values(reason_codes=["TAMPERED"])
                )
                await session.flush()
            await session.rollback()
            with pytest.raises(IntegrityError):
                await session.execute(
                    update(Decision)
                    .where(Decision.id == decision_id)
                    .values(decision=DecisionOutcome.REJECTED)
                )
                await session.flush()
            await session.rollback()


def test_callback_urls_are_validated_at_storage_and_send(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unsafe URLs fail when stored and again against freshly resolved DNS."""
    assert validate_callback_url_for_storage("https://bank.example/callback")
    for unsafe in (
        "http://127.0.0.1/callback",
        "https://10.0.0.7/callback",
        "http://user:pass@bank.example/callback",
        "https://bank.example/callback#fragment",
    ):
        with pytest.raises(AppError) as exc:
            validate_callback_url_for_storage(unsafe)
        assert exc.value.code is ErrorCode.CALLBACK_UNSAFE

    def dns(answer: str) -> Any:
        def fake_getaddrinfo(*_args: object, **_kwargs: object) -> list[tuple[Any, ...]]:
            return [
                (
                    socket.AF_INET,
                    socket.SOCK_STREAM,
                    6,
                    "",
                    (answer, 443),
                )
            ]

        return fake_getaddrinfo

    monkeypatch.setattr(socket, "getaddrinfo", dns("10.0.0.7"))
    with pytest.raises(UnsafeCallbackError):
        resolve_callback_target("https://bank.example/callback")

    monkeypatch.setattr(socket, "getaddrinfo", dns("93.184.216.34"))
    target = resolve_callback_target("https://bank.example:8443/callback?source=ekyc")
    assert target.pinned_ip == "93.184.216.34"
    assert target.send_url == "https://93.184.216.34:8443/callback?source=ekyc"
    assert target.host_header == "bank.example:8443"
    assert target.scheme == "https"


def test_dns_rebinding_is_rejected_on_the_pre_send_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A hostname that flips to a private IP between checks is never sent to."""
    answers = iter(["93.184.216.34", "10.0.0.7"])

    def rotating_dns(*_args: object, **_kwargs: object) -> list[tuple[Any, ...]]:
        answer = next(answers)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (answer, 443))]

    monkeypatch.setattr(socket, "getaddrinfo", rotating_dns)
    target = resolve_callback_target("https://bank.example/callback")
    assert target.pinned_ip == "93.184.216.34"
    assert target.send_url == "https://93.184.216.34:443/callback"
    with pytest.raises(UnsafeCallbackError):
        resolve_callback_target("https://bank.example/callback")
    # The already-pinned target remains immutable even after DNS rebinding.
    assert target.pinned_ip == "93.184.216.34"


async def test_dns_rebinding_after_validation_still_sends_to_the_pinned_ip(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    """The request uses the validated IP and Host/SNI, never a rebound name."""
    _case_id, _session_id, decision_id = await _signed_case(session_factory, seeded["bank_a"])
    delivery = await _delivery(session_factory, decision_id)
    answers = iter(["93.184.216.34", "10.0.0.7"])

    def rotating_dns(*_args: object, **_kwargs: object) -> list[tuple[Any, ...]]:
        answer = next(answers)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (answer, 443))]

    monkeypatch.setattr(socket, "getaddrinfo", rotating_dns)
    captured: dict[str, Any] = {}

    async def fake_post(self: Any, url: str, **kwargs: Any) -> httpx.Response:
        captured["url"] = url
        captured["headers"] = kwargs["headers"]
        captured["extensions"] = kwargs["extensions"]
        # A naive client would resolve the hostname again here and be rebound.
        rebound = socket.getaddrinfo("bank-a.example", 443)
        captured["rebound_ip"] = rebound[0][4][0]
        return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    async with session_factory() as session:
        assert await delivery_service.send_one_delivery(session, delivery.id)
        await session.commit()

    assert captured["url"] == "https://93.184.216.34:443/callback"
    assert captured["rebound_ip"] == "10.0.0.7"
    assert captured["headers"]["Host"] == "bank-a.example"
    assert captured["extensions"] == {"sni_hostname": "bank-a.example"}


def test_plain_http_callbacks_are_development_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deployment callbacks cannot downgrade a signed decision to cleartext."""
    with pytest.raises(AppError) as exc:
        validate_callback_url_for_storage("http://bank.example/callback")
    assert exc.value.code is ErrorCode.CALLBACK_UNSAFE

    monkeypatch.setattr(
        delivery_ssrf,
        "get_settings",
        lambda: SimpleNamespace(environment="development", callback_allow_private_hosts=True),
    )
    assert validate_callback_url_for_storage("http://127.0.0.1:9000/callback")


async def test_create_bank_rejects_unsafe_callback_urls(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Bank provisioning applies the same SSRF guard as the delivery worker."""
    async with session_factory() as session:
        with platform_scope():
            with pytest.raises(AppError) as exc:
                await create_bank(
                    session,
                    name="Unsafe Callback Bank",
                    code="UCB",
                    callback_url="https://10.0.0.7/callback",
                )
            assert exc.value.code is ErrorCode.CALLBACK_UNSAFE
            await session.rollback()
            bank = await create_bank(
                session,
                name="Safe Callback Bank",
                code="SCB",
                callback_url="https://bank.example/callback",
            )
            await session.commit()
    assert bank.callback_url == "https://bank.example/callback"


async def test_missing_callback_creates_permanent_failure_outbox_row(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A bank without a callback URL still gets one auditable delivery row."""
    async with session_factory() as session:
        with platform_scope():
            bank = await create_bank(session, name="No Callback Bank", code="NCB")
            await session.commit()
            bank_id = bank.id

    case = await _seed_case(session_factory, bank_id)
    async with session_factory() as session:
        with tenant_scope(bank_id):
            decision = await decision_service.create_decision(
                session,
                bank_id=bank_id,
                outcome=DecisionOutcome.VERIFIED,
                case_id=case.id,
            )
            await session.commit()
            decision_id = decision.id

    delivery = await _delivery(session_factory, decision_id)
    assert delivery.id == stable_delivery_id(decision_id)
    assert delivery.status is DeliveryStatus.PERMANENT_FAILURE
    assert delivery.error_code == ErrorCode.CALLBACK_URL_MISSING.value
    assert delivery.next_attempt_at is None


@pytest.mark.parametrize(
    ("status_code", "expected", "retries"),
    [
        (204, DeliveryStatus.SENT, False),
        (200, DeliveryStatus.SENT, False),
        (500, DeliveryStatus.FAILED, True),
        (429, DeliveryStatus.FAILED, True),
        (408, DeliveryStatus.FAILED, True),
        (302, DeliveryStatus.PERMANENT_FAILURE, False),
        (400, DeliveryStatus.PERMANENT_FAILURE, False),
    ],
)
async def test_delivery_classification_and_http_contract(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
    status_code: int,
    expected: DeliveryStatus,
    retries: bool,
) -> None:
    """Only 2xx succeeds; redirects/most 4xx are permanent, transient codes retry."""
    _case_id, _session_id, decision_id = await _signed_case(session_factory, seeded["bank_a"])
    delivery = await _delivery(session_factory, decision_id)
    decision = await _load(session_factory, decision_id)
    target = CallbackTarget(
        host="bank-a.example",
        port=443,
        pinned_ip="93.184.216.34",
        scheme="https",
        send_url="https://93.184.216.34/callback",
        host_header="bank-a.example",
    )
    captured: dict[str, Any] = {}

    async def fake_post(_self: httpx.AsyncClient, url: str, **kwargs: Any) -> httpx.Response:
        captured["url"] = url
        captured["headers"] = kwargs["headers"]
        captured["content"] = kwargs["content"]
        captured["extensions"] = kwargs["extensions"]
        return httpx.Response(status_code, request=httpx.Request("POST", url))

    monkeypatch.setattr(delivery_service, "resolve_callback_target", lambda _value: target)
    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    async with session_factory() as session:
        result = await delivery_service.send_one_delivery(session, delivery.id)
        await session.commit()

    stored = await _delivery(session_factory, decision_id)
    assert result is (expected is DeliveryStatus.SENT)
    assert stored.status is expected
    assert stored.attempts == 1
    assert (stored.next_attempt_at is not None) is retries
    assert captured["url"] == target.send_url
    assert captured["content"] == decision.payload.encode("utf-8")
    headers = captured["headers"]
    assert set(headers) == {
        "Host",
        "Content-Type",
        "X-EKYC-Decision-Id",
        "X-EKYC-Delivery-Id",
        "X-EKYC-Timestamp",
        "X-EKYC-Kid",
        "X-EKYC-Signature",
        "X-EKYC-Nonce",
    }
    assert headers["Host"] == "bank-a.example"
    assert headers["Content-Type"] == "application/json"
    assert headers["X-EKYC-Decision-Id"] == str(decision_id)
    assert headers["X-EKYC-Delivery-Id"] == str(delivery.id)
    timestamp = headers["X-EKYC-Timestamp"]
    assert timestamp.endswith("Z")
    assert datetime.fromisoformat(timestamp.replace("Z", "+00:00")).tzinfo == UTC
    assert headers["X-EKYC-Kid"] == decision.signing_kid
    assert headers["X-EKYC-Signature"] == encode_signature(decision.signature)
    assert headers["X-EKYC-Nonce"] == decision.nonce
    assert captured["extensions"] == {"sni_hostname": "bank-a.example"}
    assert stored.last_status_code == status_code
    async with session_factory() as session:
        with platform_scope():
            actions = (
                (
                    await session.execute(
                        select(AuditLog.action).where(AuditLog.target_id == str(delivery.id))
                    )
                )
                .scalars()
                .all()
            )
    assert AuditAction.DECISION_DELIVERY_ATTEMPTED.value in actions


async def test_missing_callback_url_is_audited_as_rejected(
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    """A bank without a callback still gets queued, rejected and audited."""
    del seeded
    async with session_factory() as session:
        with platform_scope():
            bank = await create_bank(session, name="No Callback Bank", code="NOCB")
            await session.commit()

    case = await _seed_case(session_factory, bank.id)
    async with session_factory() as session:
        with tenant_scope(bank.id):
            decision = await decision_service.create_decision(
                session,
                bank_id=bank.id,
                outcome=DecisionOutcome.VERIFIED,
                case_id=case.id,
                source=DecisionSource.AUTOMATED,
            )
            await session.commit()

    async with session_factory() as session:
        with platform_scope():
            actions = (
                (
                    await session.execute(
                        select(AuditLog.action).where(AuditLog.target_id == str(decision.id))
                    )
                )
                .scalars()
                .all()
            )
            delivery = (
                await session.execute(
                    select(DecisionDelivery).where(DecisionDelivery.decision_id == decision.id)
                )
            ).scalar_one()
    assert delivery.status is DeliveryStatus.PERMANENT_FAILURE
    assert AuditAction.CALLBACK_URL_REJECTED.value in actions
    assert AuditAction.DECISION_DELIVERY_QUEUED.value in actions


async def test_exhausted_transient_delivery_becomes_requeueable_permanent_failure(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    """The last transient failure is terminal and can be manually requeued."""
    from app.core.config import get_settings

    _case_id, _session_id, decision_id = await _signed_case(session_factory, seeded["bank_a"])
    delivery = await _delivery(session_factory, decision_id)
    settings = get_settings()
    async with session_factory() as session:
        with platform_scope():
            await session.execute(
                update(DecisionDelivery)
                .where(DecisionDelivery.id == delivery.id)
                .values(attempts=settings.delivery_max_attempts - 1)
            )
            await session.commit()
    target = CallbackTarget(
        host="bank-a.example",
        port=443,
        pinned_ip="93.184.216.34",
        scheme="https",
        send_url="https://93.184.216.34/callback",
        host_header="bank-a.example",
    )

    async def fake_post(_self: httpx.AsyncClient, url: str, **_kwargs: Any) -> httpx.Response:
        return httpx.Response(503, request=httpx.Request("POST", url))

    monkeypatch.setattr(delivery_service, "resolve_callback_target", lambda _value: target)
    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    async with session_factory() as session:
        assert await delivery_service.send_one_delivery(session, delivery.id) is False
        await session.commit()

    stored = await _delivery(session_factory, decision_id)
    assert stored.attempts == settings.delivery_max_attempts
    assert stored.status is DeliveryStatus.PERMANENT_FAILURE
    assert stored.next_attempt_at is None


async def test_expired_and_unsafe_deliveries_never_send(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    """Replay expiry and a second SSRF check stop the request before it leaves."""
    _case_id, _session_id, decision_id = await _signed_case(session_factory, seeded["bank_a"])
    delivery = await _delivery(session_factory, decision_id)

    async def forbidden_post(*_args: object, **_kwargs: object) -> httpx.Response:
        msg = "delivery must not be attempted"
        raise AssertionError(msg)

    monkeypatch.setattr(httpx.AsyncClient, "post", forbidden_post)
    with monkeypatch.context() as expired:
        expired.setattr(
            delivery_service,
            "parse_expires_at",
            lambda _payload: datetime.now(UTC) - timedelta(seconds=1),
        )
        async with session_factory() as session:
            assert await delivery_service.send_one_delivery(session, delivery.id) is False
            await session.commit()
    stored = await _delivery(session_factory, decision_id)
    assert stored.status is DeliveryStatus.EXPIRED
    assert stored.error_code == ErrorCode.SESSION_EXPIRED.value

    async with session_factory() as session:
        with platform_scope():
            await session.execute(
                update(DecisionDelivery)
                .where(DecisionDelivery.id == delivery.id)
                .values(
                    status=DeliveryStatus.PENDING,
                    error_code=None,
                    next_attempt_at=datetime.now(UTC),
                )
            )
            await session.commit()

    def unsafe_target(_value: str) -> CallbackTarget:
        msg = "private address"
        raise UnsafeCallbackError(msg)

    monkeypatch.setattr(delivery_service, "resolve_callback_target", unsafe_target)
    async with session_factory() as session:
        assert await delivery_service.send_one_delivery(session, delivery.id) is False
        await session.commit()
    stored = await _delivery(session_factory, decision_id)
    assert stored.status is DeliveryStatus.PERMANENT_FAILURE
    assert stored.error_code == ErrorCode.CALLBACK_UNSAFE.value


async def test_claim_and_deliver_due_recovers_stale_processing_rows(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    """A crashed worker's claimed row is recovered and retried after its lease."""
    _case_id, _session_id, decision_id = await _signed_case(session_factory, seeded["bank_a"])
    delivery = await _delivery(session_factory, decision_id)
    async with session_factory() as session:
        with platform_scope():
            await session.execute(
                update(DecisionDelivery)
                .where(DecisionDelivery.id == delivery.id)
                .values(
                    status=DeliveryStatus.PROCESSING,
                    updated_at=datetime.now(UTC) - timedelta(seconds=60),
                )
            )
            await session.commit()

    claimed: list[uuid.UUID] = []

    async def fake_deliver_one(delivery_id: uuid.UUID) -> bool:
        claimed.append(delivery_id)
        return True

    monkeypatch.setattr(delivery_service, "SessionFactory", session_factory)
    monkeypatch.setattr(delivery_service, "deliver_one", fake_deliver_one)
    assert await delivery_service.claim_and_deliver_due() == 1
    assert claimed == [delivery.id]

    stored = await _delivery(session_factory, decision_id)
    assert stored.status is DeliveryStatus.PROCESSING
    async with session_factory() as session:
        with platform_scope():
            actions = (
                (
                    await session.execute(
                        select(AuditLog.action).where(
                            AuditLog.target_type == "decision_delivery",
                            AuditLog.target_id == str(delivery.id),
                            AuditLog.action == AuditAction.DECISION_DELIVERY_FAILED.value,
                        )
                    )
                )
                .scalars()
                .all()
            )
    assert AuditAction.DECISION_DELIVERY_FAILED.value in actions


async def test_two_workers_claim_and_deliver_one_decision_once(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    """A second beat worker cannot re-claim a row that was already delivered."""
    _case_id, _session_id, decision_id = await _signed_case(session_factory, seeded["bank_a"])
    delivery = await _delivery(session_factory, decision_id)
    target = CallbackTarget(
        host="bank-a.example",
        port=443,
        pinned_ip="93.184.216.34",
        scheme="https",
        send_url="https://bank-a.example/callback",
        host_header="bank-a.example",
    )
    monkeypatch.setattr(delivery_service, "SessionFactory", session_factory)
    monkeypatch.setattr(delivery_service, "resolve_callback_target", lambda _value: target)
    sends: list[str] = []

    async def fake_post(self: Any, url: str, **kwargs: Any) -> httpx.Response:
        sends.append(kwargs["headers"]["X-EKYC-Delivery-Id"])
        return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)

    assert await delivery_service.claim_and_deliver_due() == 1
    assert await delivery_service.claim_and_deliver_due() == 0
    assert sends == [str(delivery.id)]
    stored = await _delivery(session_factory, decision_id)
    assert stored.status is DeliveryStatus.SENT
    assert stored.attempts == 1


async def test_deliver_one_commits_inside_platform_scope_with_deferred_audit_flush(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    """PostgreSQL outbox defers its flush; deliver_one must hold platform scope at commit."""
    _case_id, _session_id, decision_id = await _signed_case(session_factory, seeded["bank_a"])
    delivery = await _delivery(session_factory, decision_id)
    target = CallbackTarget(
        host="bank.example.test",
        port=443,
        pinned_ip="203.0.113.10",
        scheme="https",
        send_url="https://203.0.113.10/decision",
        host_header="bank.example.test",
    )
    monkeypatch.setattr(delivery_service, "SessionFactory", lambda: session_factory())
    monkeypatch.setattr(delivery_service, "resolve_callback_target", lambda _value: target)

    async def no_audit(_session: AsyncSession, **_kwargs: Any) -> None:
        # Emulate PostgreSQL's AuditOutbox path: no flush inside send_one_delivery.
        return None

    monkeypatch.setattr(delivery_service, "_audit", no_audit)

    async def fake_post(_self: httpx.AsyncClient, url: str, **_kwargs: Any) -> httpx.Response:
        return httpx.Response(500, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    assert await delivery_service.deliver_one(delivery.id) is False
    stored = await _delivery(session_factory, decision_id)
    assert stored.attempts == 1
    assert stored.status is DeliveryStatus.FAILED


async def test_bank_pull_returns_a_verifiable_signed_decision(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    """Bank apps pull the exact canonical payload and signature by session id."""
    _case_id, session_id, decision_id = await _signed_case(session_factory, seeded["bank_a"])

    response = api_client.get(
        f"/bank/sessions/{session_id}/decision", headers=_bank_headers(bank_api_keys["a"].reveal())
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["state"] == "FINAL"
    assert body["decision_id"] == str(decision_id)
    assert body["session_id"] == str(session_id)
    assert body["status"] == DecisionOutcome.VERIFIED.value
    assert body["algorithm"] == "Ed25519"
    assert body["kid"] == _ACTIVE_KID
    assert body["payload"]["decision_id"] == str(decision_id)
    assert verify_signature(canonical_json(body["payload"]), body["signature"], body["kid"])
    async with session_factory() as session:
        with platform_scope():
            actions = (
                (
                    await session.execute(
                        select(AuditLog.action).where(AuditLog.target_id == str(decision_id))
                    )
                )
                .scalars()
                .all()
            )
    assert AuditAction.DECISION_PULLED_BY_BANK.value in actions

    other = api_client.get(
        f"/bank/sessions/{session_id}/decision", headers=_bank_headers(bank_api_keys["b"].reveal())
    )
    assert other.status_code == 404
    assert other.json()["error"]["code"] == ErrorCode.DECISION_NOT_AVAILABLE.value


@pytest.mark.parametrize(
    ("decision_outcome", "state"),
    [(None, "PENDING"), (DecisionOutcome.PENDING_MANUAL_REVIEW, "PENDING_REVIEW")],
)
async def test_bank_pull_states_have_no_payload_or_signature(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
    decision_outcome: DecisionOutcome | None,
    state: str,
) -> None:
    """Non-final polls expose only the state and session id."""
    case = await _seed_case(
        session_factory, seeded["bank_a"], status=CaseStatus.PENDING_MANUAL_REVIEW
    )
    if decision_outcome is not None:
        async with session_factory() as session:
            with tenant_scope(seeded["bank_a"]):
                await decision_service.create_decision(
                    session,
                    bank_id=seeded["bank_a"],
                    outcome=decision_outcome,
                    case_id=case.id,
                )
                await session.commit()

    response = api_client.get(
        f"/bank/sessions/{case.session_id}/decision",
        headers=_bank_headers(bank_api_keys["a"].reveal()),
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"state": state, "session_id": str(case.session_id)}


async def test_bank_pull_hides_expired_decisions(
    monkeypatch: pytest.MonkeyPatch,
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    """An expired signed payload is no longer a valid pull response."""
    _case_id, session_id, _decision_id = await _signed_case(session_factory, seeded["bank_a"])
    monkeypatch.setattr(
        decisions_router,
        "parse_expires_at",
        lambda _payload: datetime.now(UTC) - timedelta(seconds=1),
    )
    response = api_client.get(
        f"/bank/sessions/{session_id}/decision", headers=_bank_headers(bank_api_keys["a"].reveal())
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == ErrorCode.DECISION_NOT_AVAILABLE.value


async def test_consent_decline_signs_cancellation_and_redirects_safely(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    """A declined applicant gets a signed CANCELLED decision and a safe redirect."""
    created = api_client.post(
        "/bank/sessions",
        json={"client_reference": "step11a-decline", "return_url": _RETURN_URL},
        headers=_bank_headers(bank_api_keys["a"].reveal()),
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
        headers=_client_headers(token),
    )
    assert declined.status_code == 200, declined.text

    async with session_factory() as session:
        with platform_scope():
            entity = await session.get(VerificationSession, uuid.UUID(session_id))
            assert entity is not None
            assert entity.status is SessionStatus.CANCELLED_CONSENT_DECLINED
            decision = (
                await session.execute(select(Decision).where(Decision.session_id == entity.id))
            ).scalar_one()
            assert decision.decision is DecisionOutcome.CANCELLED
            assert decision.case_id is None
            assert decision.signature is not None
            assert json.loads(decision.payload)["reason_codes"] == [
                ErrorCode.CONSENT_DECLINED.value
            ]

    redirect = api_client.get(
        "/client/session/redirect", headers=_client_headers(token), follow_redirects=False
    )
    assert redirect.status_code == 303
    location = urlsplit(redirect.headers["location"])
    assert (location.scheme, location.netloc, location.path) == (
        "https",
        "bank-a.example",
        "/return",
    )
    assert set(parse_qs(location.query)) == {"session_id", "outcome"}
    assert parse_qs(location.query) == {"session_id": [session_id], "outcome": ["cancelled"]}
    assert location.fragment == ""

    status_response = api_client.get("/client/session", headers=_client_headers(token))
    assert status_response.status_code == 200, status_response.text
    redirect_info = status_response.json()["redirect"]
    assert set(redirect_info) == {"redirect_url"}
    status_redirect = urlsplit(redirect_info["redirect_url"])
    assert parse_qs(status_redirect.query) == {
        "session_id": [session_id],
        "outcome": ["cancelled"],
    }
    for forbidden in ("decision_id", "signature", "kid", "reason", "score", "threshold"):
        assert forbidden not in json.dumps(status_response.json()).lower()


@pytest.mark.parametrize(
    ("case_status", "session_status", "outcome"),
    [
        (CaseStatus.VERIFIED, None, "verified"),
        (CaseStatus.REJECTED, None, "rejected"),
        (CaseStatus.PENDING_MANUAL_REVIEW, None, "pending_review"),
        (
            CaseStatus.ID_VERIFICATION_IN_PROGRESS,
            SessionStatus.CANCELLED_CONSENT_DECLINED,
            "cancelled",
        ),
    ],
)
async def test_client_redirect_object_is_minimal_for_every_outcome(
    api_client: TestClient,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
    case_status: CaseStatus,
    session_status: SessionStatus | None,
    outcome: str,
) -> None:
    """The return hint carries only a session id and one of four generic outcomes."""
    case = await _seed_case(session_factory, seeded["bank_a"], status=case_status)
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            entity = await session.get(VerificationSession, case.session_id)
            assert entity is not None
            entity.return_url = _RETURN_URL
            if session_status is not None:
                entity.status = session_status
            await session.commit()

    headers = _client_headers(create_client_token(case.session_id))
    response = api_client.get("/client/session", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == set(SessionStatusResponse.model_fields)
    assert_no_internal_automated_terms(body)
    redirect = body["redirect"]
    assert set(redirect) == {"redirect_url"}
    parsed = urlsplit(redirect["redirect_url"])
    assert (parsed.scheme, parsed.netloc, parsed.path) == (
        "https",
        "bank-a.example",
        "/return",
    )
    assert parse_qs(parsed.query) == {"session_id": [str(case.session_id)], "outcome": [outcome]}

    redirect_response = api_client.get(
        "/client/session/redirect", headers=headers, follow_redirects=False
    )
    assert redirect_response.status_code == 303
    location = urlsplit(redirect_response.headers["location"])
    assert parse_qs(location.query) == parse_qs(parsed.query)


async def test_client_redirect_never_trusts_an_unregistered_url(
    api_client: TestClient,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    """A URL not on the bank's allow-list produces neither a hint nor a 303."""
    case = await _seed_case(session_factory, seeded["bank_a"], status=CaseStatus.REJECTED)
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            entity = await session.get(VerificationSession, case.session_id)
            assert entity is not None
            entity.return_url = "https://attacker.example/steal"
            await session.commit()

    headers = _client_headers(create_client_token(case.session_id))
    response = api_client.get("/client/session", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["redirect"] is None
    redirect_response = api_client.get(
        "/client/session/redirect", headers=headers, follow_redirects=False
    )
    assert redirect_response.status_code == 409


async def test_client_never_receives_internal_reason_codes(
    api_client: TestClient,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    """Applicant polling exposes only the generic outcome, never bank secrets."""
    case = await _seed_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            entity = await session.get(VerificationCase, case.id)
            assert entity is not None
            transition_case(entity, CaseStatus.REJECTED)
            await decision_service.create_decision(
                session,
                bank_id=seeded["bank_a"],
                outcome=DecisionOutcome.REJECTED,
                reason_codes=[
                    ErrorCode.BLACKLIST_MATCH.value,
                    ErrorCode.GOV_RECORD_NOT_FOUND.value,
                    "SCORING_COMPONENT_FLOOR_FAILED",
                ],
                case_id=case.id,
            )
            await session.commit()

    response = api_client.get(
        "/client/session", headers=_client_headers(create_client_token(case.session_id))
    )
    assert response.status_code == 200, response.text
    assert response.json()["verification_outcome"] == "VERIFICATION_REJECTED"
    body = json.dumps(response.json())
    for forbidden in (
        ErrorCode.BLACKLIST_MATCH.value,
        ErrorCode.GOV_RECORD_NOT_FOUND.value,
        "SCORING_COMPONENT_FLOOR_FAILED",
        "reason_codes",
        "signature",
        "signing_kid",
        "approved",
    ):
        assert forbidden not in body


def test_canonical_timestamps_are_microsecond_utc() -> None:
    """The timestamp format is part of the frozen signature contract."""
    value = datetime(2026, 11, 28, 10, 0, 5, tzinfo=UTC)
    assert iso_utc(value) == "2026-11-28T10:00:05.000000Z"
    assert iso_utc(value.astimezone(UTC)) == "2026-11-28T10:00:05.000000Z"
