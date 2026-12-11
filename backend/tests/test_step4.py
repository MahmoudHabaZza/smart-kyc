"""End-to-end Step 4 tests: bank app, sessions, consent and case creation."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.crypto import blind_index
from app.core.enums import AuditAction, AuditActorType, DecisionOutcome, Gender
from app.core.errors import ErrorCode, FieldErrorCode
from app.db.tenancy import platform_scope, tenant_scope
from app.modules.audit.models import AuditLog
from app.modules.auth.security import create_access_token
from app.modules.banks.models import BankApiKey
from app.modules.banks.service import (
    api_key_prefix,
    create_api_key,
    create_bank,
    generate_api_key,
    hash_api_key,
    revoke_api_key,
    rotate_api_key,
)
from app.modules.cases.models import CaseStatus, VerificationCase
from app.modules.client.security import create_client_token
from app.modules.consent.models import Consent
from app.modules.consent.notices import CONSENT_NOTICE_VERSION, get_notice
from app.modules.decisions.models import Decision
from app.modules.sessions.models import SessionStatus, VerificationSession
from app.modules.sessions.service import (
    consume_session_token,
    expire_stale_sessions,
    hash_session_token,
)

_VALID_ID = "29505011412379"  # 1995-05-01, male, Giza
_OTHER_ID = "29505011412389"  # same date, female
_FULL_NAME = "Ahmed Mohamed"
_ADDRESS = "12 Nile Street, Cairo"
_REDIRECT_A = "https://bank-a.example/return"
_REDIRECT_B = "https://bank-b.example/return"


def _bank_headers(key: str) -> dict[str, str]:
    return {"X-API-Key": key}


def _client_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _start_session(
    client: TestClient,
    key: str,
    reference: str,
    *,
    return_url: str = _REDIRECT_A,
    language: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"client_reference": reference, "return_url": return_url}
    if language is not None:
        payload["language"] = language
    response = client.post("/bank/sessions", json=payload, headers=_bank_headers(key))
    assert response.status_code == 200, response.text
    return response.json()


def _redeem(client: TestClient, launch_token: str) -> str:
    response = client.post("/client/session/redeem", json={"launch_token": launch_token})
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def _consent(
    client: TestClient,
    token: str,
    decision: str = "accepted",
    version: str = CONSENT_NOTICE_VERSION,
) -> Any:
    return client.post(
        "/client/consent",
        json={"decision": decision, "notice_version": version},
        headers=_client_headers(token),
    )


def _accepted_consent(client: TestClient, token: str) -> None:
    response = _consent(client, token)
    assert response.status_code == 200, response.text


def _personal_info(
    client: TestClient,
    token: str,
    *,
    national_id: str = _VALID_ID,
    date_of_birth: str = "1995-05-01",
    gender: str = "male",
) -> Any:
    return client.post(
        "/client/personal-info",
        json={
            "full_name": _FULL_NAME,
            "date_of_birth": date_of_birth,
            "address": _ADDRESS,
            "national_id": national_id,
            "gender": gender,
        },
        headers=_client_headers(token),
    )


async def _seed_cases(
    session_factory: async_sessionmaker[AsyncSession],
    bank_id: uuid.UUID,
    national_id: str,
    count: int,
) -> None:
    """Seed earlier cases for one national ID (abuse-limit fixture)."""
    async with session_factory() as session:
        with tenant_scope(bank_id):
            for _ in range(count):
                verification_session = VerificationSession(
                    bank_id=bank_id,
                    token_hash=uuid.uuid4().hex,
                    expires_at=datetime.now(UTC) + timedelta(minutes=10),
                    status=SessionStatus.LINKED_TO_CASE,
                )
                session.add(verification_session)
                await session.flush()
                session.add(
                    VerificationCase(
                        bank_id=bank_id,
                        session_id=verification_session.id,
                        status=CaseStatus.READY_FOR_ID_VERIFICATION,
                        full_name=_FULL_NAME,
                        date_of_birth="1995-05-01",
                        address=_ADDRESS,
                        national_id=national_id,
                        national_id_blind_index=blind_index(national_id),
                        gender=Gender.MALE,
                        created_at=datetime.now(UTC),
                    )
                )
            await session.commit()


# --- Bank app authentication -------------------------------------------------


async def test_api_key_auth_valid_wrong_revoked_and_suspended_bank(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    seeded: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    valid = _start_session(api_client, bank_api_keys["a"].reveal(), "auth-valid")
    assert valid["status"] == SessionStatus.INITIATED.value

    wrong = api_client.post(
        "/bank/sessions",
        json={"client_reference": "auth-wrong", "return_url": _REDIRECT_A},
        headers=_bank_headers("not-a-real-key"),
    )
    assert wrong.status_code == 401
    assert wrong.json()["error"]["code"] == ErrorCode.BANK_API_KEY_INVALID.value

    raw_revoked = generate_api_key()
    async with session_factory() as session:
        with platform_scope():
            api_key = BankApiKey(
                bank_id=seeded["bank_a"],
                key_prefix=api_key_prefix(raw_revoked),
                key_hash=hash_api_key(raw_revoked),
                label="to-revoke",
            )
            session.add(api_key)
            await session.flush()
            await revoke_api_key(session, api_key.id)
            await session.commit()

    revoked = api_client.post(
        "/bank/sessions",
        json={"client_reference": "auth-revoked", "return_url": _REDIRECT_A},
        headers=_bank_headers(raw_revoked),
    )
    assert revoked.status_code == 401
    assert revoked.json()["error"]["code"] == ErrorCode.BANK_API_KEY_REVOKED.value

    async with session_factory() as session:
        with platform_scope():
            bank = await create_bank(
                session,
                name="Suspended Bank",
                code="SUS2",
                is_active=False,
                allowed_redirect_urls=[_REDIRECT_A],
            )
            _, suspended_key = await create_api_key(session, bank_id=bank.id)
            await session.commit()

    suspended = api_client.post(
        "/bank/sessions",
        json={"client_reference": "auth-suspended", "return_url": _REDIRECT_A},
        headers=_bank_headers(suspended_key),
    )
    assert suspended.status_code == 403
    assert suspended.json()["error"]["code"] == ErrorCode.BANK_INACTIVE.value


async def test_failed_api_key_use_is_audited_without_secrets(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    response = api_client.post(
        "/bank/sessions",
        json={"client_reference": "audit-fail", "return_url": _REDIRECT_A},
        headers=_bank_headers(bank_api_keys["a"].reveal()[:16] + "tampered"),
    )
    assert response.status_code == 401

    async with session_factory() as session:
        with platform_scope():
            rows = (
                (
                    await session.execute(
                        select(AuditLog).where(AuditLog.action == AuditAction.API_KEY_USED_FAILED)
                    )
                )
                .scalars()
                .all()
            )
    assert len(rows) == 1
    assert bank_api_keys["a"].reveal() not in json.dumps(rows[0].event_metadata)
    assert rows[0].actor_type is AuditActorType.BANK_APP


async def test_api_key_rotation_revokes_the_old_key(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    async with session_factory() as session:
        with platform_scope():
            old_key, raw_old = await create_api_key(session, bank_id=seeded["bank_a"])
            new_key, raw_new = await rotate_api_key(session, old_key.id)
            await session.commit()

    assert new_key.id != old_key.id
    assert raw_new != raw_old
    assert not old_key.is_active
    assert new_key.is_active
    assert new_key.bank_id == old_key.bank_id


# --- Session lifecycle -------------------------------------------------------


async def test_idempotent_session_creation_invalidates_the_previous_token(
    api_client: TestClient, bank_api_keys: dict[str, str]
) -> None:
    first = _start_session(api_client, bank_api_keys["a"].reveal(), "idempotent-ref")
    second = _start_session(api_client, bank_api_keys["a"].reveal(), "idempotent-ref")

    assert second["session_id"] == first["session_id"]
    assert second["reused"] is True
    assert second["launch_token"] != first["launch_token"]

    old_token = api_client.post(
        "/client/session/redeem", json={"launch_token": first["launch_token"]}
    )
    assert old_token.status_code == 404
    assert old_token.json()["error"]["code"] == ErrorCode.SESSION_INVALID.value

    third = _redeem(api_client, second["launch_token"])
    replay = api_client.post(
        "/client/session/redeem", json={"launch_token": second["launch_token"]}
    )
    assert replay.status_code == 409
    assert replay.json()["error"]["code"] == ErrorCode.SESSION_CONSUMED.value
    assert third


async def test_launch_token_is_single_use_under_concurrent_redemption(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            entity = VerificationSession(
                bank_id=seeded["bank_a"],
                token_hash=hash_session_token("concurrent-token"),
                expires_at=datetime.now(UTC) + timedelta(minutes=5),
            )
            session.add(entity)
            await session.commit()
            token_hash = entity.token_hash

    async def redeem_once() -> VerificationSession | None:
        async with session_factory() as session:
            consumed = await consume_session_token(session, token_hash)
            await session.commit()
            return consumed

    results = await asyncio.gather(redeem_once(), redeem_once())
    assert sum(result is not None for result in results) == 1
    assert results[0] is not results[1]


async def test_expired_launch_token_is_rejected_and_audited(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    created = _start_session(api_client, bank_api_keys["a"].reveal(), "expired-token")
    async with session_factory() as session:
        with platform_scope():
            entity = await session.get(VerificationSession, uuid.UUID(created["session_id"]))
            assert entity is not None
            entity.expires_at = datetime.now(UTC) - timedelta(seconds=1)
            await session.commit()

    response = api_client.post(
        "/client/session/redeem", json={"launch_token": created["launch_token"]}
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == ErrorCode.SESSION_EXPIRED.value

    async with session_factory() as session:
        with platform_scope():
            rejected = (
                (
                    await session.execute(
                        select(AuditLog).where(AuditLog.action == AuditAction.LAUNCH_TOKEN_REJECTED)
                    )
                )
                .scalars()
                .all()
            )
    assert any(row.event_metadata.get("reason_code") == "SESSION_EXPIRED" for row in rejected)


async def test_return_url_must_match_the_bank_allow_list(
    api_client: TestClient, bank_api_keys: dict[str, str]
) -> None:
    response = api_client.post(
        "/bank/sessions",
        json={"client_reference": "open-redirect", "return_url": "https://evil.example/steal"},
        headers=_bank_headers(bank_api_keys["a"].reveal()),
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == ErrorCode.REDIRECT_URL_NOT_ALLOWED.value


async def test_client_jwt_and_platform_jwt_cannot_cross_endpoint_boundaries(
    api_client: TestClient, bank_api_keys: dict[str, str], seeded: dict[str, Any]
) -> None:
    created = _start_session(api_client, bank_api_keys["a"].reveal(), "jwt-boundaries")
    client_token = _redeem(api_client, created["launch_token"])

    platform_endpoint = api_client.get("/auth/me", headers=_client_headers(client_token))
    assert platform_endpoint.status_code == 403

    platform_token = create_access_token(seeded["admin"], "platform_admin")
    client_endpoint = api_client.get("/client/session", headers=_client_headers(platform_token))
    assert client_endpoint.status_code == 401

    bank_endpoint = api_client.post(
        "/bank/sessions",
        json={"client_reference": "jwt-as-key", "return_url": _REDIRECT_A},
        headers=_bank_headers(client_token),
    )
    assert bank_endpoint.status_code == 401


async def test_tenant_isolation_across_two_banks(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    session_a = _start_session(api_client, bank_api_keys["a"].reveal(), "tenant-a")
    session_b = _start_session(
        api_client, bank_api_keys["b"].reveal(), "tenant-b", return_url=_REDIRECT_B
    )
    token_a = _redeem(api_client, session_a["launch_token"])
    token_b = _redeem(api_client, session_b["launch_token"])
    _accepted_consent(api_client, token_a)
    _accepted_consent(api_client, token_b)
    info_a = _personal_info(api_client, token_a)
    info_b = _personal_info(api_client, token_b, national_id=_OTHER_ID, gender="female")
    assert info_a.status_code == 200, info_a.text
    assert info_b.status_code == 200, info_b.text

    progress_a = api_client.get("/client/session", headers=_client_headers(token_a)).json()
    progress_b = api_client.get("/client/session", headers=_client_headers(token_b)).json()
    assert progress_a["case_status"] == CaseStatus.READY_FOR_ID_VERIFICATION.value
    assert progress_b["case_status"] == CaseStatus.READY_FOR_ID_VERIFICATION.value
    assert progress_a["return_url"] == _REDIRECT_A
    assert progress_b["return_url"] == _REDIRECT_B

    async with session_factory() as session:
        with platform_scope():
            cases = (await session.execute(select(VerificationCase))).scalars().all()
    assert {(case.bank_id, case.national_id) for case in cases} == {
        (seeded["bank_a"], _VALID_ID),
        (seeded["bank_b"], _OTHER_ID),
    }


# --- Consent -----------------------------------------------------------------


async def test_consent_accepted_is_idempotent_and_cannot_be_flipped(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    created = _start_session(api_client, bank_api_keys["a"].reveal(), "consent-accepted")
    token = _redeem(api_client, created["launch_token"])

    notice = api_client.get("/client/consent-notice", params={"lang": "ar"})
    assert notice.status_code == 200
    assert notice.json()["version"] == CONSENT_NOTICE_VERSION
    assert notice.json()["language"] == "ar"
    assert get_notice("ar").content_hash == notice.json()["content_hash"]

    first = _consent(client=api_client, token=token, decision="accepted")
    assert first.status_code == 200, first.text
    assert first.json()["idempotent"] is False
    assert first.json()["session_status"] == SessionStatus.CONSENTED.value

    replay = _consent(client=api_client, token=token, decision="accepted")
    assert replay.status_code == 200, replay.text
    assert replay.json()["idempotent"] is True

    flip = _consent(client=api_client, token=token, decision="declined")
    assert flip.status_code == 409
    assert flip.json()["error"]["code"] == ErrorCode.CONSENT_DECISION_CONFLICT.value

    stale_version = _consent(client=api_client, token=token, version="1999-01")
    assert stale_version.status_code == 400

    async with session_factory() as session:
        with platform_scope():
            consents = (await session.execute(select(Consent))).scalars().all()
            accepted = (
                (
                    await session.execute(
                        select(AuditLog).where(AuditLog.action == AuditAction.CONSENT_ACCEPTED)
                    )
                )
                .scalars()
                .all()
            )
    assert len(consents) == 1
    assert consents[0].consented_at is not None
    assert consents[0].notice_hash == notice.json()["content_hash"]
    assert len(accepted) == 1


async def test_consent_declined_returns_to_bank_and_cannot_be_flipped(
    api_client: TestClient, bank_api_keys: dict[str, str]
) -> None:
    created = _start_session(api_client, bank_api_keys["a"].reveal(), "consent-declined")
    token = _redeem(api_client, created["launch_token"])

    declined = _consent(client=api_client, token=token, decision="declined")
    assert declined.status_code == 200, declined.text
    assert declined.json()["session_status"] == SessionStatus.CANCELLED_CONSENT_DECLINED.value
    assert declined.json()["return_url"] == _REDIRECT_A

    replay = _consent(client=api_client, token=token, decision="declined")
    assert replay.status_code == 200
    assert replay.json()["idempotent"] is True

    flip = _consent(client=api_client, token=token, decision="accepted")
    assert flip.status_code == 409
    assert flip.json()["error"]["code"] == ErrorCode.CONSENT_DECISION_CONFLICT.value


# --- Personal information ----------------------------------------------------


async def test_personal_info_validation_correction_loop_and_masked_id(
    api_client: TestClient, bank_api_keys: dict[str, str]
) -> None:
    created = _start_session(api_client, bank_api_keys["a"].reveal(), "personal-correction")
    token = _redeem(api_client, created["launch_token"])
    _accepted_consent(api_client, token)

    invalid = _personal_info(api_client, token, date_of_birth="1996-05-01")
    assert invalid.status_code == 400
    errors = invalid.json()["error"]["details"]["errors"]
    assert any(error["code"] == FieldErrorCode.NATIONAL_ID_DOB_MISMATCH.value for error in errors)

    progress = api_client.get("/client/session", headers=_client_headers(token))
    assert progress.status_code == 200
    assert progress.json()["session_status"] == SessionStatus.CONSENTED.value

    corrected = _personal_info(api_client, token)
    assert corrected.status_code == 200, corrected.text
    body = corrected.json()
    assert body["case_status"] == CaseStatus.READY_FOR_ID_VERIFICATION.value
    assert body["national_id_masked"] == "29" + "*" * 10 + "79"
    assert _VALID_ID not in json.dumps(body)
    assert body["next_step"] == "id_verification"

    progress = api_client.get("/client/session", headers=_client_headers(token)).json()
    assert progress["case_status"] == CaseStatus.READY_FOR_ID_VERIFICATION.value
    assert progress["retry_counters_remaining"]
    assert all(value >= 0 for value in progress["retry_counters_remaining"].values())


async def test_personal_info_is_encrypted_at_rest_and_absent_from_audit(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    created = _start_session(api_client, bank_api_keys["a"].reveal(), "personal-encryption")
    token = _redeem(api_client, created["launch_token"])
    _accepted_consent(api_client, token)
    response = _personal_info(api_client, token)
    assert response.status_code == 200, response.text

    async with session_factory() as session:
        with platform_scope():
            case = (
                await session.execute(
                    select(VerificationCase).where(
                        VerificationCase.session_id == uuid.UUID(created["session_id"])
                    )
                )
            ).scalar_one()
            raw = (
                await session.execute(
                    text(
                        "SELECT full_name, date_of_birth, address, national_id "
                        "FROM verification_cases WHERE id = :id"
                    ),
                    {"id": case.id.hex},
                )
            ).one()
            logs = (await session.execute(select(AuditLog))).scalars().all()

    encrypted_values = [str(row) for row in raw]
    assert all(value.startswith("enc:") for value in encrypted_values)
    assert all(_VALID_ID not in value for value in encrypted_values)
    assert all(_FULL_NAME not in value for value in encrypted_values)
    assert all(_ADDRESS not in value for value in encrypted_values)

    audit_json = json.dumps([row.event_metadata for row in logs])
    assert _VALID_ID not in audit_json
    assert _FULL_NAME not in audit_json
    assert _ADDRESS not in audit_json
    assert any(row.action == AuditAction.PERSONAL_INFO_ACCEPTED for row in logs)
    assert any(row.action == AuditAction.CASE_CREATED for row in logs)
    assert any(row.action == AuditAction.PERSONAL_INFO_REJECTED_VALIDATION for row in logs) is False


async def test_personal_info_cannot_be_submitted_twice(
    api_client: TestClient, bank_api_keys: dict[str, str]
) -> None:
    created = _start_session(api_client, bank_api_keys["a"].reveal(), "personal-twice")
    token = _redeem(api_client, created["launch_token"])
    _accepted_consent(api_client, token)
    assert _personal_info(api_client, token).status_code == 200

    replay = _personal_info(api_client, token)
    assert replay.status_code == 409
    assert replay.json()["error"]["code"] == ErrorCode.PERSONAL_INFO_CONFLICT.value


async def test_national_id_attempt_limit_creates_only_a_signed_pre_case_rejection(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    settings = get_settings()
    await _seed_cases(session_factory, seeded["bank_a"], _VALID_ID, settings.national_id_max_cases)

    created = _start_session(api_client, bank_api_keys["a"].reveal(), "personal-limit")
    token = _redeem(api_client, created["launch_token"])
    _accepted_consent(api_client, token)
    rejected = _personal_info(api_client, token)
    assert rejected.status_code == 409
    assert rejected.json()["error"]["code"] == ErrorCode.RETRY_LIMIT_EXCEEDED.value

    async with session_factory() as session:
        with platform_scope():
            entity = await session.get(VerificationSession, uuid.UUID(created["session_id"]))
            assert entity is not None
            assert entity.status is SessionStatus.REJECTED
            case = (
                await session.execute(
                    select(VerificationCase).where(VerificationCase.session_id == entity.id)
                )
            ).scalar_one_or_none()
            assert case is None
            decision = (
                await session.execute(select(Decision).where(Decision.session_id == entity.id))
            ).scalar_one()
            limit_events = (
                (
                    await session.execute(
                        select(AuditLog).where(
                            AuditLog.action == AuditAction.NATIONAL_ID_ATTEMPT_LIMIT_EXCEEDED
                        )
                    )
                )
                .scalars()
                .all()
            )

    assert decision.case_id is None
    assert decision.decision is DecisionOutcome.REJECTED
    assert decision.signature is not None
    assert decision.payload is not None
    assert len(limit_events) == 1


async def test_national_id_attempt_limit_is_scoped_to_the_active_bank(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    """Another bank's attempts for the same blind index must not be counted."""
    settings = get_settings()
    await _seed_cases(session_factory, seeded["bank_a"], _VALID_ID, settings.national_id_max_cases)

    exhausted = _start_session(api_client, bank_api_keys["a"].reveal(), "limit-bank-a")
    exhausted_token = _redeem(api_client, exhausted["launch_token"])
    _accepted_consent(api_client, exhausted_token)
    assert _personal_info(api_client, exhausted_token).status_code == 409

    fresh = _start_session(
        api_client, bank_api_keys["b"].reveal(), "limit-bank-b", return_url=_REDIRECT_B
    )
    fresh_token = _redeem(api_client, fresh["launch_token"])
    _accepted_consent(api_client, fresh_token)
    created = _personal_info(api_client, fresh_token)
    assert created.status_code == 200, created.text
    assert created.json()["case_status"] == CaseStatus.READY_FOR_ID_VERIFICATION.value

    async with session_factory() as session:
        with platform_scope():
            case = (
                await session.execute(
                    select(VerificationCase).where(
                        VerificationCase.session_id == uuid.UUID(fresh["session_id"])
                    )
                )
            ).scalar_one()
            rejection = (
                await session.execute(
                    select(Decision).where(Decision.session_id == uuid.UUID(fresh["session_id"]))
                )
            ).scalar_one_or_none()

    assert case.bank_id == seeded["bank_b"]
    assert case.national_id_blind_index == blind_index(_VALID_ID)
    assert case.national_id_attempt_count == 1
    assert rejection is None


# --- Session expiry ----------------------------------------------------------


async def test_lazy_expiry_blocks_client_requests(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    created = _start_session(api_client, bank_api_keys["a"].reveal(), "lazy-expiry")
    token = _redeem(api_client, created["launch_token"])
    async with session_factory() as session:
        with platform_scope():
            entity = await session.get(VerificationSession, uuid.UUID(created["session_id"]))
            assert entity is not None
            entity.expires_at = datetime.now(UTC) - timedelta(seconds=1)
            await session.commit()

    response = api_client.get("/client/session", headers=_client_headers(token))
    assert response.status_code == 409
    assert response.json()["error"]["code"] == ErrorCode.SESSION_EXPIRED.value

    async with session_factory() as session:
        with platform_scope():
            entity = await session.get(VerificationSession, uuid.UUID(created["session_id"]))
            assert entity is not None
            assert entity.status is SessionStatus.EXPIRED
            events = (
                (
                    await session.execute(
                        select(AuditLog).where(AuditLog.action == AuditAction.SESSION_EXPIRED)
                    )
                )
                .scalars()
                .all()
            )
    assert len(events) == 1


async def test_periodic_task_expires_stale_sessions(
    api_client: TestClient,
    bank_api_keys: dict[str, str],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    created = _start_session(api_client, bank_api_keys["a"].reveal(), "task-expiry")
    async with session_factory() as session:
        with platform_scope():
            entity = await session.get(VerificationSession, uuid.UUID(created["session_id"]))
            assert entity is not None
            entity.expires_at = datetime.now(UTC) - timedelta(seconds=1)
            await session.commit()

    async with session_factory() as session:
        expired = await expire_stale_sessions(session)
        await session.commit()
    assert uuid.UUID(created["session_id"]) in expired

    async with session_factory() as session:
        with platform_scope():
            entity = await session.get(VerificationSession, uuid.UUID(created["session_id"]))
            assert entity is not None
            assert entity.status is SessionStatus.EXPIRED


async def test_client_token_can_be_minted_only_by_the_client_flow(
    api_client: TestClient, bank_api_keys: dict[str, str]
) -> None:
    """A hand-minted client JWT still needs a real, redeemed session row."""
    created = _start_session(api_client, bank_api_keys["a"].reveal(), "crafted-token")
    forged = create_client_token(uuid.UUID(created["session_id"]))
    response = api_client.get("/client/session", headers=_client_headers(forged))
    assert response.status_code == 200
    assert response.json()["session_status"] == SessionStatus.INITIATED.value

    unknown = api_client.get(
        "/client/session", headers=_client_headers(create_client_token(uuid.uuid4()))
    )
    assert unknown.status_code == 404
