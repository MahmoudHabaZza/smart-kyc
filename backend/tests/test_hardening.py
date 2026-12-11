"""Hardening guarantees: task tenancy, concurrent transitions, token atomicity."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import tempfile
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from scripts.test_secrets import Secret
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm.exc import StaleDataError

from app.core.config import Settings
from app.core.enums import Gender
from app.core.errors import MissingTenantContextError, TenantAccessDeniedError
from app.db.repository import TenantRepository
from app.db.tenancy import current_bank_id, platform_scope, tenant_scope
from app.modules.cases.models import CaseStatus, VerificationCase
from app.modules.cases.service import case_tenant_scope
from app.modules.cases.state_machine import transition_case
from app.modules.sessions.models import SessionStatus, VerificationSession
from app.modules.sessions.service import consume_session_token

_BACKEND_ROOT = Path(__file__).resolve().parents[1]

# Synthetic values only: they satisfy the deployment validator so each test can
# remove or corrupt exactly one key and prove startup would be refused.
_DEPLOYMENT_SECRETS: dict[str, str] = {
    "ENVIRONMENT": "staging",
    "ENCRYPTION_KEYS": '{"v1":"deployment-encryption-key"}',
    "ENCRYPTION_ACTIVE_KEY_VERSION": "v1",
    "BLIND_INDEX_KEY": "deployment-blind-index-key",
    "AUDIT_HMAC_KEY": Secret("deployment-audit-hmac-key").reveal(),
    "STORAGE_MASTER_KEYS": '{"v1":"deployment-storage-master-key"}',
    "STORAGE_ACTIVE_KEY_VERSION": "v1",
    "JWT_SECRET_KEY": Secret("deployment-jwt-secret").reveal(),
    "SIGNING_KEYS": (
        Secret(
            '{"sk-deployment-1":"SOwveEZn19lGk4irvvPnUpOu2_AvahTB9XqpY6O7-xI","sk-deployment-2":"LJxlJdZVIt9aCumw3dY8s3np6NbQqXnVXAKvsDQufWg"}'
        ).reveal()
    ),
    "SIGNING_ACTIVE_KID": "sk-deployment-1",
    "CORS_ALLOWED_ORIGINS": '["https://app.example.com"]',
}


def _deployment_settings_env(
    monkeypatch: pytest.MonkeyPatch,
    environment: str,
    **overrides: str | None,
) -> None:
    """Install valid deployment settings, then apply the case under test."""
    values: dict[str, str | None] = {
        **_DEPLOYMENT_SECRETS,
        "ENVIRONMENT": environment,
        **overrides,
    }
    for name, value in values.items():
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)


def _import_app_in_clean_process(**overrides: str | None) -> subprocess.CompletedProcess[str]:
    """Import ``app.main`` (the startup path) with synthetic deployment secrets."""
    env = {
        name: value
        for name, value in os.environ.items()
        if name not in {*_DEPLOYMENT_SECRETS, "PYTHONPATH"}
    }
    env.update(_DEPLOYMENT_SECRETS)
    for name, value in overrides.items():
        if value is None:
            env.pop(name, None)
        else:
            env[name] = value
    env["PYTHONPATH"] = str(_BACKEND_ROOT)
    # A temp cwd guarantees no local .env can supply a missing key.
    with tempfile.TemporaryDirectory() as workdir:
        return subprocess.run(
            [sys.executable, "-c", "import app.main"],
            cwd=workdir,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )


def _case(bank_id: uuid.UUID, national_id: str, session_id: uuid.UUID) -> VerificationCase:
    return VerificationCase(
        id=uuid.uuid4(),
        bank_id=bank_id,
        session_id=session_id,
        full_name="Hardening Test",
        date_of_birth="1995-05-01",
        address="Cairo",
        national_id=national_id,
        national_id_blind_index=hashlib.sha256(national_id.encode()).hexdigest(),
        gender=Gender.MALE,
        status=CaseStatus.CREATED,
    )


def _session(bank_id: uuid.UUID, token_hash: str, *, expired: bool = False) -> VerificationSession:
    return VerificationSession(
        id=uuid.uuid4(),
        bank_id=bank_id,
        token_hash=token_hash,
        status=SessionStatus.INITIATED,
        expires_at=datetime.now(UTC)
        + (timedelta(seconds=-1) if expired else timedelta(minutes=15)),
    )


@pytest.fixture
async def case_in_bank_a(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> dict[str, Any]:
    """One case and its session, both owned by bank A."""
    bank_id = seeded["bank_a"]
    session_entity = _session(bank_id, hashlib.sha256(b"hardening-token").hexdigest())
    case = _case(bank_id, "40000000000004", session_entity.id)
    async with session_factory() as session:
        with platform_scope():
            session.add_all([session_entity, case])
            await session.commit()
    return {"bank_id": bank_id, "case_id": case.id, "session_id": session_entity.id}


async def test_tenant_scoped_query_without_context_fails_closed(
    session_factory: async_sessionmaker[AsyncSession], case_in_bank_a: dict[str, Any]
) -> None:
    """A missing context is a clear error, never a cross-bank query."""
    async with session_factory() as session:
        with pytest.raises(MissingTenantContextError, match="bank context"):
            await session.execute(select(VerificationCase))


async def test_case_tenant_scope_uses_the_cases_persisted_bank(
    session_factory: async_sessionmaker[AsyncSession],
    case_in_bank_a: dict[str, Any],
    seeded: dict[str, Any],
) -> None:
    """Celery helpers install the bank from the case, not from a loose claim."""
    async with session_factory() as session:
        async with case_tenant_scope(
            session, case_in_bank_a["bank_id"], case_in_bank_a["case_id"]
        ) as case:
            assert current_bank_id() == case_in_bank_a["bank_id"]
            assert case.id == case_in_bank_a["case_id"]
            # A tenant-scoped query now sees bank A's rows without an explicit filter.
            visible = (await session.execute(select(VerificationCase))).scalars().all()
            assert {row.id for row in visible} == {case.id}
        assert current_bank_id() is None

    async with session_factory() as session:
        with pytest.raises(TenantAccessDeniedError):
            async with case_tenant_scope(session, seeded["bank_b"], case_in_bank_a["case_id"]):
                pass


async def test_competing_case_transitions_cannot_overwrite_each_other(
    session_factory: async_sessionmaker[AsyncSession], case_in_bank_a: dict[str, Any]
) -> None:
    """The version column rejects the second stale writer."""
    async with session_factory() as first, session_factory() as second:
        with tenant_scope(case_in_bank_a["bank_id"]):
            first_case = await TenantRepository(first, VerificationCase).get(
                case_in_bank_a["case_id"], for_update=True
            )
            second_case = await TenantRepository(second, VerificationCase).get(
                case_in_bank_a["case_id"], for_update=True
            )
            assert first_case is not None and second_case is not None
            assert first_case.version == second_case.version == 1

            transition_case(first_case, CaseStatus.READY_FOR_ID_VERIFICATION)
            await first.commit()

            transition_case(second_case, CaseStatus.READY_FOR_ID_VERIFICATION)
            with pytest.raises(StaleDataError):
                await second.flush()
            await second.rollback()


async def test_session_token_consumption_is_atomic_and_single_use(
    session_factory: async_sessionmaker[AsyncSession], case_in_bank_a: dict[str, Any]
) -> None:
    """The UPDATE predicate makes redemption a one-shot operation."""
    token_hash = hashlib.sha256(b"consume-me").hexdigest()
    async with session_factory() as session:
        with platform_scope():
            session.add(_session(case_in_bank_a["bank_id"], token_hash))
            await session.commit()

    async with session_factory() as session:
        consumed = await consume_session_token(session, token_hash)
        assert consumed is not None
        assert consumed.used_at is not None
        assert consumed.status is SessionStatus.CONSUMED
        await session.commit()

    async with session_factory() as session:
        assert await consume_session_token(session, token_hash) is None


async def test_expired_session_token_cannot_be_consumed(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    """Expiry is part of the same atomic UPDATE predicate."""
    token_hash = hashlib.sha256(b"expired-token").hexdigest()
    async with session_factory() as session:
        with platform_scope():
            session.add(_session(seeded["bank_a"], token_hash, expired=True))
            await session.commit()

    async with session_factory() as session:
        assert await consume_session_token(session, token_hash) is None


def test_crypto_keys_are_required_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """No secret key has a default in application code."""
    monkeypatch.delenv("ENCRYPTION_KEYS", raising=False)
    monkeypatch.delenv("ENCRYPTION_ACTIVE_KEY_VERSION", raising=False)
    monkeypatch.delenv("BLIND_INDEX_KEY", raising=False)
    monkeypatch.delenv("AUDIT_HMAC_KEY", raising=False)
    monkeypatch.delenv("STORAGE_MASTER_KEYS", raising=False)
    monkeypatch.delenv("STORAGE_ACTIVE_KEY_VERSION", raising=False)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_blind_index_key_is_distinct_from_encryption_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The HMAC index key is a separate setting from the AES key ring."""
    monkeypatch.setenv("ENCRYPTION_KEYS", '{"v1":"shared-secret"}')
    monkeypatch.setenv("ENCRYPTION_ACTIVE_KEY_VERSION", "v1")
    monkeypatch.setenv("BLIND_INDEX_KEY", "shared-secret")

    with pytest.raises(ValidationError, match="BLIND_INDEX_KEY"):
        Settings(_env_file=None)


@pytest.mark.parametrize("environment", ["staging", "production"])
@pytest.mark.parametrize(
    ("variable", "invalid_value"),
    [
        ("ENCRYPTION_KEYS", None),
        ("ENCRYPTION_KEYS", '{"v1":"dev-only-encryption-key-change-me"}'),
        ("ENCRYPTION_ACTIVE_KEY_VERSION", None),
    ],
)
def test_deployment_startup_rejects_missing_or_placeholder_encryption_keys(
    monkeypatch: pytest.MonkeyPatch,
    environment: str,
    variable: str,
    invalid_value: str | None,
) -> None:
    """app.main resolves Settings at import, so an invalid key ring blocks startup."""
    _deployment_settings_env(monkeypatch, environment, **{variable: invalid_value})

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


@pytest.mark.parametrize("environment", ["staging", "production"])
@pytest.mark.parametrize(
    "invalid_key",
    [
        None,
        "dev-only-blind-index-key-change-me",
        "deployment-encryption-key",  # must not be reused as the national-ID HMAC key
    ],
)
def test_deployment_startup_rejects_invalid_national_id_hmac_key(
    monkeypatch: pytest.MonkeyPatch, environment: str, invalid_key: str | None
) -> None:
    """BLIND_INDEX_KEY is the national-ID HMAC key; missing/placeholder/reused fails."""
    _deployment_settings_env(monkeypatch, environment, BLIND_INDEX_KEY=invalid_key)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


@pytest.mark.parametrize("environment", ["staging", "production"])
@pytest.mark.parametrize(
    ("variable", "invalid_value"),
    [
        ("STORAGE_MASTER_KEYS", None),
        ("STORAGE_MASTER_KEYS", '{"v1":"dev-only-storage-master-key-change-me"}'),
        ("STORAGE_ACTIVE_KEY_VERSION", None),
    ],
)
def test_deployment_startup_rejects_invalid_storage_master_key(
    monkeypatch: pytest.MonkeyPatch,
    environment: str,
    variable: str,
    invalid_value: str | None,
) -> None:
    """The dedicated storage key is mandatory outside development."""
    _deployment_settings_env(monkeypatch, environment, **{variable: invalid_value})

    with pytest.raises(ValidationError, match=r"storage|placeholder"):
        Settings(_env_file=None)


@pytest.mark.parametrize("environment", ["staging", "production"])
@pytest.mark.parametrize(
    "invalid_key",
    [
        None,
        "dev-only-audit-hmac-key-change-me",
        "deployment-blind-index-key",
        "deployment-encryption-key",
    ],
)
def test_deployment_startup_rejects_invalid_audit_hmac_key(
    monkeypatch: pytest.MonkeyPatch, environment: str, invalid_key: str | None
) -> None:
    """A missing, placeholder or reused audit HMAC key blocks startup."""
    _deployment_settings_env(monkeypatch, environment, AUDIT_HMAC_KEY=invalid_key)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_storage_master_key_is_distinct_from_other_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A key reused from PII/HMAC/JWT secrets is rejected."""
    _deployment_settings_env(
        monkeypatch, "staging", STORAGE_MASTER_KEYS='{"v1":"deployment-blind-index-key"}'
    )

    with pytest.raises(ValidationError, match="STORAGE_MASTER_KEYS"):
        Settings(_env_file=None)


@pytest.mark.parametrize("environment", ["staging", "production"])
@pytest.mark.parametrize(
    ("variable", "invalid_value", "expected_in_stderr"),
    [
        ("ENCRYPTION_KEYS", None, "encryption_keys"),
        ("BLIND_INDEX_KEY", None, "blind_index_key"),
        ("AUDIT_HMAC_KEY", None, "audit_hmac_key"),
        ("ENCRYPTION_KEYS", '{"v1":"dev-only-encryption-key-change-me"}', "placeholder"),
        ("BLIND_INDEX_KEY", "dev-only-blind-index-key-change-me", "placeholder"),
        ("AUDIT_HMAC_KEY", "dev-only-audit-hmac-key-change-me", "placeholder"),
        ("STORAGE_MASTER_KEYS", None, "storage_master_keys"),
        ("STORAGE_MASTER_KEYS", '{"v1":"dev-only-storage-master-key-change-me"}', "placeholder"),
        ("SIGNING_KEYS", None, "signing_keys"),
        ("SIGNING_ACTIVE_KID", None, "signing_active_kid"),
        ("SIGNING_KEYS", '{"sk-deployment-1":"not-a-valid-key"}', "32 raw bytes"),
        (
            "SIGNING_KEYS",
            '{"sk-deployment-1":"tOpDaJxQWmVTefOgxBzcjNjWgI6LPIHhzimSlr1ED_U"}',
            "example",
        ),
        (
            "SIGNING_KEYS",
            '{"sk-deployment-1":"qeyqW2nloyR5lYLANhT-rkz5EMYTdqGuUgUB47feeyY"}',
            "example",
        ),
        ("SIGNING_ACTIVE_KID", "sk-unknown", "signing_active_kid"),
    ],
)
def test_app_startup_outside_development_rejects_invalid_security_keys(
    environment: str, variable: str, invalid_value: str | None, expected_in_stderr: str
) -> None:
    """Importing app.main with invalid crypto settings must fail the process."""
    result = _import_app_in_clean_process(ENVIRONMENT=environment, **{variable: invalid_value})

    assert result.returncode != 0, result.stdout
    assert expected_in_stderr in result.stderr.lower()
