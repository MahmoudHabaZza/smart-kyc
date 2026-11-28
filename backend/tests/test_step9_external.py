"""Step 9 external-service wrapper, mock data and scenario-control tests."""

from __future__ import annotations

import inspect
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.registry import ensure_mock_allowed
from app.core.config import Settings, get_settings
from app.core.enums import Gender
from app.core.errors import AppError, ErrorCode
from app.db.tenancy import platform_scope, tenant_scope
from app.external.clients import MockBlacklistClient, MockGovernmentClient
from app.external.enums import (
    BlacklistListType,
    BlacklistMatchType,
    BlacklistResultStatus,
    BlacklistScenario,
    ExternalErrorKind,
    ExternalService,
    GovernmentScenario,
    GovResultStatus,
    parse_blacklist_scenario,
    parse_government_scenario,
)
from app.external.errors import ExternalServiceError, ExternalServiceTimeout
from app.external.invoker import invoke_external
from app.external.models import ExternalScenarioOverride, MockBlacklistEntry, MockGovRecord
from app.external.registry import (
    ExternalProviderRegistry,
    get_external_registry,
    reset_external_registry,
    warm_up_external_providers,
)
from app.external.results import BlacklistResult, GovernmentResult
from app.external.scenario_store import ALL_SERVICES, get_override, require_service, set_override
from tests.test_step6_pipeline import _seed_case

_FIELDS = {
    "national_id": "10000000000000",
    "full_name": "Registry Person",
    "date_of_birth": "1990-01-01",
    "gender": Gender.MALE.value,
}


def test_external_settings_have_safe_defaults() -> None:
    settings = get_settings()
    assert settings.gov_provider == "mock"
    assert settings.blacklist_provider == "mock"
    assert settings.external_call_timeout_seconds == 5.0
    assert settings.external_service_max_retries == 2
    assert settings.external_retry_backoff_seconds == 1.0


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("gov_provider", "unknown"),
        ("blacklist_provider", "unknown"),
    ],
)
def test_settings_reject_unknown_external_provider(field: str, value: str) -> None:
    data = get_settings().model_dump()
    data[field] = value
    with pytest.raises(ValidationError):
        Settings(**data)


def test_scenario_parsers_fail_with_stable_error_codes() -> None:
    with pytest.raises(AppError) as government:
        parse_government_scenario("id_match")
    assert government.value.code is ErrorCode.EXTERNAL_SCENARIO_INVALID
    with pytest.raises(AppError) as blacklist:
        parse_blacklist_scenario("mismatch_name")
    assert blacklist.value.code is ErrorCode.EXTERNAL_SCENARIO_INVALID


def test_require_service_accepts_both_services_and_all() -> None:
    assert require_service("government") is ExternalService.GOVERNMENT
    assert require_service("blacklist") is ExternalService.BLACKLIST
    assert require_service(ALL_SERVICES) == ALL_SERVICES
    with pytest.raises(AppError) as exc:
        require_service("bank")
    assert exc.value.code is ErrorCode.EXTERNAL_SCENARIO_INVALID


def test_result_models_validate_government_payload_shapes() -> None:
    found = GovernmentResult(
        status=GovResultStatus.FOUND,
        registered_full_name="Registry Person",
        date_of_birth="1990-01-01",
        gender=Gender.MALE,
    )
    assert found.status is GovResultStatus.FOUND
    with pytest.raises(ValidationError):
        GovernmentResult(status=GovResultStatus.FOUND)
    with pytest.raises(ValidationError):
        GovernmentResult(status=GovResultStatus.NOT_FOUND, registered_full_name="Registry Person")
    with pytest.raises(ValidationError):
        GovernmentResult(status=GovResultStatus.ERROR, error_kind=None)
    with pytest.raises(ValidationError):
        GovernmentResult(status=GovResultStatus.FOUND, extra="unexpected")


def test_result_models_validate_blacklist_payload_shapes() -> None:
    match = BlacklistResult(
        status=BlacklistResultStatus.MATCH,
        matches=[
            {
                "list_type": BlacklistListType.CRIMINAL.value,
                "match_type": BlacklistMatchType.ID_EXACT.value,
            }
        ],
    )
    serialised = match.model_dump(mode="json")
    assert "national_id" not in serialised
    assert serialised["matches"][0]["match_type"] == "id_exact"
    with pytest.raises(ValidationError):
        BlacklistResult(status=BlacklistResultStatus.MATCH)
    with pytest.raises(ValidationError):
        BlacklistResult(
            status=BlacklistResultStatus.CLEAR,
            matches=[
                {
                    "list_type": "criminal",
                    "match_type": "id_exact",
                }
            ],
        )


def test_provider_methods_take_no_case_data_arguments() -> None:
    """The wrapper is the only place that may know case identifiers."""
    provider = MockGovernmentClient()
    assert not inspect.signature(provider.lookup).parameters
    assert not inspect.signature(MockBlacklistClient().screen).parameters


def test_registry_caches_one_provider_per_service() -> None:
    registry = ExternalProviderRegistry()
    assert registry.warm_up() is None
    first = {service: registry.get(service) for service in ExternalService}
    second = {service: registry.get(service) for service in ExternalService}
    assert all(first[service] is second[service] for service in ExternalService)


def test_registry_rejects_unknown_provider_and_operation() -> None:
    settings = get_settings().model_copy(update={"gov_provider": "unknown"})
    with pytest.raises(AppError) as exc:
        ExternalProviderRegistry(settings).get(ExternalService.GOVERNMENT)
    assert exc.value.code is ErrorCode.EXTERNAL_ERROR
    with pytest.raises(AppError):
        ExternalProviderRegistry().method(ExternalService.BLACKLIST, "delete_all")


def test_global_external_warm_up_is_idempotent() -> None:
    reset_external_registry()
    try:
        warm_up_external_providers()
        first = get_external_registry().get(ExternalService.GOVERNMENT)
        warm_up_external_providers()
        assert get_external_registry().get(ExternalService.GOVERNMENT) is first
    finally:
        reset_external_registry()


def test_mock_provider_is_refused_outside_development_without_opt_in() -> None:
    settings = get_settings().model_copy(
        update={"environment": "production", "allow_mock_ai_in_prod": False}
    )
    with pytest.raises(RuntimeError, match="ALLOW_MOCK_AI_IN_PROD"):
        ensure_mock_allowed(settings)


async def test_invoker_rejects_a_method_that_accepts_pii_arguments() -> None:
    async def leaky(national_id: str) -> dict[str, str]:
        return {"status": "found", "national_id": national_id}

    with pytest.raises(RuntimeError, match="must not accept case data"):
        await invoke_external(ExternalService.GOVERNMENT, leaky, scenario="match")


async def test_invoker_translates_exceptions_into_typed_error_results() -> None:
    async def timeout() -> None:
        raise ExternalServiceTimeout

    result = await invoke_external(ExternalService.GOVERNMENT, timeout, scenario="match")
    assert isinstance(result, GovernmentResult)
    assert result.status is GovResultStatus.ERROR
    assert result.error_code == ErrorCode.EXTERNAL_TIMEOUT.value
    assert result.error_kind is ExternalErrorKind.TEMPORARY

    async def permanent() -> None:
        raise ExternalServiceError(ExternalErrorKind.PERMANENT)

    result = await invoke_external(ExternalService.BLACKLIST, permanent, scenario="clear")
    assert isinstance(result, BlacklistResult)
    assert result.error_code == ErrorCode.EXTERNAL_ERROR.value
    assert result.error_kind is ExternalErrorKind.PERMANENT


async def test_invalid_payload_is_an_error_and_never_a_successful_lookup() -> None:
    result = await invoke_external(
        ExternalService.GOVERNMENT,
        MockGovernmentClient().lookup,
        scenario=GovernmentScenario.INVALID_RESPONSE.value,
        expected_fields=_FIELDS,
    )
    assert isinstance(result, GovernmentResult)
    assert result.status is GovResultStatus.ERROR
    assert result.error_code == ErrorCode.EXTERNAL_INVALID_RESPONSE.value


async def test_government_mock_reads_only_platform_reference_data(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        with platform_scope():
            session.add(
                MockGovRecord(
                    national_id=_FIELDS["national_id"],
                    full_name="Different Registered Person",
                    date_of_birth="1991-02-03",
                    gender=Gender.FEMALE.value,
                    registered_address="FAKE ADDRESS MUST NOT LEAK",
                )
            )
            await session.commit()
        result = await invoke_external(
            ExternalService.GOVERNMENT,
            MockGovernmentClient().lookup,
            scenario=GovernmentScenario.MATCH.value,
            expected_fields=_FIELDS,
            session=session,
        )
    assert isinstance(result, GovernmentResult)
    assert result.status is GovResultStatus.FOUND
    assert result.registered_full_name == "Different Registered Person"
    assert result.gender is Gender.FEMALE
    assert "registered_address" not in result.model_dump(mode="json")


async def test_blacklist_mock_returns_only_list_and_match_descriptors(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        with platform_scope():
            session.add(
                MockBlacklistEntry(
                    national_id=_FIELDS["national_id"],
                    full_name="Do Not Return This Name",
                    list_type=BlacklistListType.CRIMINAL.value,
                )
            )
            await session.commit()
        result = await invoke_external(
            ExternalService.BLACKLIST,
            MockBlacklistClient().screen,
            scenario=BlacklistScenario.CLEAR.value,  # explicit scenario overrides data
            expected_fields=_FIELDS,
            session=session,
        )
    assert isinstance(result, BlacklistResult)
    assert result.status is BlacklistResultStatus.CLEAR
    assert result.matches == []


async def test_external_overrides_are_tenant_scoped_and_service_specific(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    case = await _seed_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            await set_override(
                session,
                bank_id=seeded["bank_a"],
                case_id=case.id,
                service=ExternalService.GOVERNMENT,
                scenario=GovernmentScenario.NOT_FOUND.value,
            )
            await session.commit()
        with tenant_scope(seeded["bank_a"]):
            assert (
                await get_override(
                    session,
                    bank_id=seeded["bank_a"],
                    case_id=case.id,
                    service=ExternalService.GOVERNMENT,
                )
                == GovernmentScenario.NOT_FOUND.value
            )
            assert (
                await get_override(
                    session,
                    bank_id=seeded["bank_a"],
                    case_id=case.id,
                    service=ExternalService.BLACKLIST,
                )
                is None
            )
        with tenant_scope(seeded["bank_b"]):
            assert (
                await get_override(
                    session,
                    bank_id=seeded["bank_b"],
                    case_id=case.id,
                    service=ExternalService.GOVERNMENT,
                )
                is None
            )
        with platform_scope():
            rows = (await session.execute(select(ExternalScenarioOverride))).scalars().all()
            assert len(rows) == 1
            assert rows[0].bank_id == seeded["bank_a"]
            assert "national_id" not in rows[0].scenario


async def test_scenario_edits_are_refused_outside_development(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    settings = get_settings().model_copy(
        update={"environment": "production", "allow_mock_ai_in_prod": False}
    )
    monkeypatch.setattr("app.ai.scenario_store.get_settings", lambda: settings)
    case = await _seed_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            with pytest.raises(AppError) as exc:
                await set_override(
                    session,
                    bank_id=seeded["bank_a"],
                    case_id=case.id,
                    service=ExternalService.BLACKLIST,
                    scenario=BlacklistScenario.ID_MATCH.value,
                )
            assert exc.value.code is ErrorCode.FORBIDDEN


async def test_no_case_identifier_is_passed_as_a_provider_argument(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    """A case id may exist in the wrapper context but never in a call signature."""
    case = await _seed_case(session_factory, seeded["bank_a"])
    seen: list[tuple[Any, ...]] = []

    async def recording() -> dict[str, Any]:
        seen.append(("no-args",))
        return {
            "status": "not_found",
            "provider_name": "mock",
            "provider_version": "1.0.0",
            "duration_ms": 0.0,
        }

    async with session_factory() as session:
        await invoke_external(
            ExternalService.GOVERNMENT,
            recording,
            case_id=case.id,
            scenario=GovernmentScenario.NOT_FOUND.value,
            expected_fields=_FIELDS,
            session=session,
        )
        assert str(case.id) not in str(seen)
    assert seen == [("no-args",)]
