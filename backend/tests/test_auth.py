"""Tests for JWT login, RBAC, lockout and reviewer tenant context."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.testclient import TestClient
from scripts.test_secrets import Secret
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.enums import AuditAction, UserRole
from app.core.errors import ErrorCode
from app.db.tenancy import current_bank_id
from app.modules.auth.deps import AuthContext, get_current_user
from app.modules.auth.security import create_access_token
from app.modules.scoring.models import ScoringConfig


def _headers(user_id: uuid.UUID, role: UserRole) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user_id, role)}"}


def _token_with_claims(user_id: uuid.UUID, role: UserRole, **extra: Any) -> str:
    """Mint a signed token with deliberately misleading extra claims."""
    settings = get_settings()
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "role": role.value,
        "bank_id": str(uuid.uuid4()),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=900)).timestamp()),
        "iss": "smart-ekyc-backend",
        "aud": "ekyc-platform",
        "typ": "platform",
        **extra,
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def test_login_returns_token_and_me_reads_identity_from_db(
    api_client: TestClient, seeded: dict[str, Any]
) -> None:
    response = api_client.post(
        "/auth/login",
        json={"email": seeded["admin_email"], "password": seeded["password"].reveal()},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] > 0
    assert body["access_token"]

    me = api_client.get("/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200
    assert me.json() == {
        "id": str(seeded["admin"]),
        "email": seeded["admin_email"],
        "full_name": "Platform Admin",
        "role": "platform_admin",
        "bank_id": None,
        "is_active": True,
    }


def test_wrong_password_and_unknown_email_share_a_generic_error(
    api_client: TestClient, seeded: dict[str, Any]
) -> None:
    wrong_password = api_client.post(
        "/auth/login",
        json={"email": seeded["admin_email"], "password": Secret("not-the-password").reveal()},
    )
    unknown_email = api_client.post(
        "/auth/login",
        json={"email": "nobody@example.com", "password": Secret("not-the-password").reveal()},
    )

    for response in (wrong_password, unknown_email):
        assert response.status_code == 401
        body = response.json()["error"]
        assert body["code"] == ErrorCode.AUTH_INVALID_CREDENTIALS.value
        assert body["message"] == "Invalid email or password."
    assert seeded["admin_email"] not in wrong_password.text
    assert "nobody@example.com" not in unknown_email.text


def test_repeated_failures_trigger_a_temporary_lockout(
    api_client: TestClient, seeded: dict[str, Any]
) -> None:
    credentials = {"email": seeded["admin_email"], "password": Secret("wrong").reveal()}

    responses = [api_client.post("/auth/login", json=credentials) for _ in range(5)]

    assert [response.status_code for response in responses] == [401, 401, 401, 401, 429]
    assert responses[-1].json()["error"]["code"] == ErrorCode.RATE_LIMITED.value

    correct = api_client.post(
        "/auth/login",
        json={"email": seeded["admin_email"], "password": seeded["password"].reveal()},
    )
    assert correct.status_code == 429


def test_suspended_user_and_suspended_bank_are_rejected(
    api_client: TestClient, seeded: dict[str, Any], suspended_bank_context: dict[str, Any]
) -> None:
    suspended_login = api_client.post(
        "/auth/login",
        json={"email": seeded["suspended_user_email"], "password": seeded["password"].reveal()},
    )
    assert suspended_login.status_code == 401
    assert suspended_login.json()["error"]["code"] == ErrorCode.AUTH_INVALID_CREDENTIALS.value

    bank_login = api_client.post(
        "/auth/login",
        json={"email": suspended_bank_context["email"], "password": seeded["password"].reveal()},
    )
    assert bank_login.status_code == 401
    assert bank_login.json()["error"]["code"] == ErrorCode.AUTH_INVALID_CREDENTIALS.value

    failures = api_client.get(
        "/audit/logs",
        params={"action": AuditAction.LOGIN_FAILURE.value},
        headers=_headers(seeded["admin"], UserRole.PLATFORM_ADMIN),
    )
    assert any(row["metadata"].get("reason_code") == "BANK_INACTIVE" for row in failures.json())

    for user_id in (seeded["suspended_user"], suspended_bank_context["user"]):
        response = api_client.get("/auth/me", headers=_headers(user_id, UserRole.BANK_REVIEWER))
        assert response.status_code == 403
        assert response.json()["error"]["code"] == ErrorCode.AUTH_ACCOUNT_INACTIVE.value


def test_authentication_is_required_for_protected_routes(api_client: TestClient) -> None:
    for path in ("/auth/me", "/audit/logs", "/audit/verify"):
        response = api_client.get(path)
        assert response.status_code == 401
        assert response.json()["error"]["code"] == ErrorCode.UNAUTHORIZED.value


def test_roles_are_enforced_for_every_protected_route(
    api_client: TestClient, seeded: dict[str, Any]
) -> None:
    admin_headers = _headers(seeded["admin"], UserRole.PLATFORM_ADMIN)
    auditor_headers = _headers(seeded["auditor"], UserRole.AUDITOR)
    reviewer_headers = _headers(seeded["reviewer_a"], UserRole.BANK_REVIEWER)

    assert api_client.get("/auth/me", headers=admin_headers).status_code == 200
    assert api_client.get("/auth/me", headers=auditor_headers).status_code == 200
    assert api_client.get("/auth/me", headers=reviewer_headers).status_code == 200

    for path in ("/audit/logs", "/audit/verify"):
        assert api_client.get(path, headers=admin_headers).status_code == 200
        assert api_client.get(path, headers=auditor_headers).status_code == 200
        reviewer_response = api_client.get(path, headers=reviewer_headers)
        assert reviewer_response.status_code == 403
        assert reviewer_response.json()["error"]["code"] == ErrorCode.FORBIDDEN.value


def test_forged_role_and_bank_claims_are_ignored(
    api_client: TestClient, seeded: dict[str, Any]
) -> None:
    token = _token_with_claims(
        seeded["reviewer_a"], UserRole.PLATFORM_ADMIN, bank_id=str(seeded["bank_b"])
    )
    headers = {"Authorization": f"Bearer {token}"}

    me = api_client.get("/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["role"] == "bank_reviewer"
    assert me.json()["bank_id"] == str(seeded["bank_a"])

    audit_response = api_client.get("/audit/logs", headers=headers)
    assert audit_response.status_code == 403


async def test_reviewer_tenant_context_is_loaded_from_the_user_row(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    token = _token_with_claims(
        seeded["reviewer_b"], UserRole.BANK_REVIEWER, bank_id=str(seeded["bank_a"])
    )
    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)

    async with session_factory() as session:
        generator = get_current_user(credentials, session)
        auth = await anext(generator)
        try:
            assert isinstance(auth, AuthContext)
            assert auth.bank_id == seeded["bank_b"]
            assert current_bank_id() == seeded["bank_b"]

            configs = (await session.execute(select(ScoringConfig))).scalars().all()
            assert {config.bank_id for config in configs} == {seeded["bank_b"]}
        finally:
            await generator.aclose()
