"""Step 6 contract tests for provider interfaces, safe calls and mock controls."""

from __future__ import annotations

import argparse
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai import cli
from app.ai.context import current_mock_context
from app.ai.errors import (
    AI_EXCEPTION,
    AI_INVALID_IMAGE_INPUT,
    AI_INVALID_RESULT,
    AI_TIMEOUT,
    AiInvocationError,
)
from app.ai.invoker import invoke_ai
from app.ai.mocks import MockAiProvider, _ocr
from app.ai.normalization import normalize_digits
from app.ai.registry import (
    ProviderRegistry,
    ensure_mock_allowed,
    get_provider_registry,
    reset_provider_registry,
    warm_up_providers,
)
from app.ai.results import (
    DOCUMENT_QUALITY_KEYS,
    FACE_MATCH_INDICATOR_KEYS,
    FORGERY_INDICATOR_KEYS,
    LIVENESS_ATTACK_KEYS,
    OCR_FIELD_KEYS,
    PORTRAIT_INDICATOR_KEYS,
    SELFIE_QUALITY_KEYS,
    AIComponent,
    ForgeryResult,
    ImageMode,
    ImageQualityResult,
    Indicator,
    LivenessResult,
    OcrResult,
    PortraitExtractionResult,
    error_result,
    indicators_for,
)
from app.ai.scenario_store import (
    ALL_COMPONENTS,
    AiScenarioOverride,
    clear_override,
    get_override,
    set_override,
)
from app.ai.scenarios import MockScenario, parse_scenario
from app.core.config import Settings, get_settings
from app.core.enums import AIStatus, Gender
from app.core.errors import AppError
from app.db.tenancy import tenant_scope
from app.modules.cases.models import CaseStatus, VerificationCase
from app.modules.sessions.models import SessionStatus, VerificationSession

_IMAGE = b"\xff\xd8\xffmock-image\xff\xd9"


def _quality_result(
    component: AIComponent = AIComponent.IMAGE_QUALITY, *, status: AIStatus = AIStatus.PASS
) -> ImageQualityResult:
    return ImageQualityResult(
        component=component,
        mode=ImageMode.DOCUMENT,
        status=status,
        score=0.9,
        indicators=indicators_for(DOCUMENT_QUALITY_KEYS, passed=True, value=0.9),
        provider_name="test-provider",
        provider_version="1.2.3",
        duration_ms=0.0,
    )


async def _seed_case(
    session_factory: async_sessionmaker[AsyncSession], bank_id: uuid.UUID
) -> VerificationCase:
    async with session_factory() as session:
        with tenant_scope(bank_id):
            verification_session = VerificationSession(
                bank_id=bank_id,
                token_hash=uuid.uuid4().hex,
                expires_at=datetime.now(UTC) + timedelta(minutes=10),
                status=SessionStatus.LINKED_TO_CASE,
            )
            session.add(verification_session)
            await session.flush()
            case = VerificationCase(
                bank_id=bank_id,
                session_id=verification_session.id,
                status=CaseStatus.READY_FOR_ID_VERIFICATION,
                full_name="Scenario Test",
                date_of_birth="1990-01-01",
                address="Cairo",
                national_id="10000000000000",
                national_id_blind_index="c" * 64,
                gender=Gender.MALE,
            )
            session.add(case)
            await session.commit()
            return case


# --- Result contracts --------------------------------------------------------


def test_fixed_indicator_keys_cover_every_provider() -> None:
    assert set(DOCUMENT_QUALITY_KEYS) == {
        "blur",
        "resolution",
        "brightness",
        "contrast",
        "document_visibility",
        "document_completeness",
    }
    assert set(SELFIE_QUALITY_KEYS) == {
        "face_visibility",
        "resolution",
        "lighting",
        "blur",
        "face_position",
        "face_presence",
    }
    assert set(OCR_FIELD_KEYS) == {
        "national_id",
        "full_name",
        "date_of_birth",
        "gender",
        "address",
    }
    assert FORGERY_INDICATOR_KEYS
    assert FACE_MATCH_INDICATOR_KEYS
    assert LIVENESS_ATTACK_KEYS


@pytest.mark.parametrize("score", [0.0, 1.0, 0.5])
def test_scores_at_and_inside_bounds_are_accepted(score: float) -> None:
    result = ImageQualityResult(
        component=AIComponent.IMAGE_QUALITY,
        mode=ImageMode.DOCUMENT,
        status=AIStatus.PASS,
        score=score,
        indicators=indicators_for(DOCUMENT_QUALITY_KEYS, passed=True, value=score),
        provider_name="mock",
        provider_version="1.0.0",
        duration_ms=1.0,
    )
    assert result.score == score


@pytest.mark.parametrize("score", [-0.01, 1.01])
def test_scores_outside_bounds_are_rejected(score: float) -> None:
    with pytest.raises(ValidationError):
        ImageQualityResult(
            component=AIComponent.IMAGE_QUALITY,
            mode=ImageMode.DOCUMENT,
            status=AIStatus.PASS,
            score=score,
            indicators=indicators_for(DOCUMENT_QUALITY_KEYS, passed=True, value=0.5),
            provider_name="mock",
            provider_version="1.0.0",
            duration_ms=1.0,
        )


@pytest.mark.parametrize("key", ["full_name", "national_id", "raw_text", "image", "portrait"])
def test_indicator_keys_cannot_carry_pii_or_images(key: str) -> None:
    indicators = indicators_for(DOCUMENT_QUALITY_KEYS, passed=True, value=0.9)
    indicators[key] = Indicator(value=0.5, passed=True)  # type: ignore[index]
    with pytest.raises(ValidationError):
        ImageQualityResult(
            component=AIComponent.IMAGE_QUALITY,
            mode=ImageMode.DOCUMENT,
            status=AIStatus.PASS,
            score=0.9,
            indicators=indicators,
            provider_name="mock",
            provider_version="1.0.0",
            duration_ms=1.0,
        )


def test_indicator_values_are_bounded() -> None:
    with pytest.raises(ValidationError):
        Indicator(value=1.5, passed=True)


@pytest.mark.parametrize("component", list(AIComponent))
def test_error_result_has_component_specific_shape(component: AIComponent) -> None:
    result = error_result(
        component,
        provider_name="mock",
        provider_version="1.0.0",
        duration_ms=2.0,
        error_code="AI_TIMEOUT",
    )
    assert result.component is component
    assert result.status is AIStatus.ERROR
    assert result.score == 0.0
    assert result.error_code == "AI_TIMEOUT"
    assert "national_id" not in result.model_dump().get("indicators", {})


def test_error_status_requires_an_error_code() -> None:
    with pytest.raises(ValidationError):
        _quality_result(status=AIStatus.ERROR)


def test_non_error_status_rejects_an_error_code() -> None:
    with pytest.raises(ValidationError):
        ImageQualityResult.model_validate(
            {**_quality_result().model_dump(), "error_code": "AI_TIMEOUT"}
        )


# --- Normalisation and scenarios ---------------------------------------------


_ARABIC_DIGITS = "".join(chr(0x0660 + index) for index in range(10))
_PERSIAN_DIGITS = "".join(chr(0x06F0 + index) for index in range(10))


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (_ARABIC_DIGITS, "0123456789"),
        (_PERSIAN_DIGITS, "0123456789"),
        ("abc" + chr(0x0661) + chr(0x0662) + chr(0x06F3) + "x", "abc123x"),
        ("already-ascii", "already-ascii"),
    ],
)
def test_normalize_digits_handles_both_arabic_ranges(value: str, expected: str) -> None:
    assert normalize_digits(value) == expected


def test_all_documented_scenarios_parse() -> None:
    assert {scenario.value for scenario in MockScenario} == {
        "happy",
        "low_quality",
        "ocr_missing_fields",
        "ocr_low_confidence",
        "ocr_mismatch",
        "forgery_suspicious",
        "liveness_borderline",
        "liveness_suspicious",
        "selfie_no_face",
        "selfie_face_not_visible",
        "selfie_low_resolution",
        "selfie_poor_lighting",
        "selfie_blurry",
        "selfie_face_not_centered",
        "selfie_quality_borderline",
        "face_ambiguous",
        "face_low",
        "no_face_found",
        "portrait_multiple_faces",
        "portrait_low_confidence",
        "timeout",
        "exception",
        "error",
    }
    assert parse_scenario(MockScenario.HAPPY) is MockScenario.HAPPY


def test_invalid_scenario_has_a_clear_error() -> None:
    with pytest.raises(AiInvocationError, match="Unknown mock scenario"):
        parse_scenario("not-a-scenario")


# --- Safe invocation ---------------------------------------------------------


async def test_happy_ocr_uses_expected_fields_without_passing_them_to_provider() -> None:
    received: list[tuple[Any, ...]] = []

    async def fake_extract(*images: Any) -> OcrResult:
        received.append(images)
        return _ocr(MockScenario.HAPPY)

    expected = {
        "national_id": "".join(chr(0x0660 + int(digit)) for digit in "10000000000000"),
        "full_name": "Matched Applicant",
        "date_of_birth": "1992-02-03",
        "gender": "female",
        "address": "Alexandria",
    }
    result = await invoke_ai(
        AIComponent.OCR,
        fake_extract,
        _IMAGE,
        case_id=uuid.uuid4(),
        expected_fields=expected,
        scenario=MockScenario.HAPPY,
    )

    assert isinstance(result, OcrResult)
    assert received == [(_IMAGE,)]
    assert result.fields["full_name"].value == "Matched Applicant"
    assert result.fields["national_id"].value == "10000000000000"
    assert result.fields["address"].value == "Alexandria"
    assert "case_id" not in result.model_dump()


async def test_context_is_removed_after_invocation() -> None:
    await invoke_ai(
        AIComponent.IMAGE_QUALITY,
        MockAiProvider().analyze_document,
        _IMAGE,
        scenario=MockScenario.LOW_QUALITY,
    )
    assert current_mock_context() is None


@pytest.mark.parametrize(
    ("operation", "scenario", "expected_status"),
    [
        ("analyze_document", MockScenario.HAPPY, AIStatus.PASS),
        ("analyze_document", MockScenario.LOW_QUALITY, AIStatus.REVIEW),
        ("analyze_selfie", MockScenario.LOW_QUALITY, AIStatus.REVIEW),
        ("extract", MockScenario.HAPPY, AIStatus.PASS),
        ("extract", MockScenario.OCR_MISSING_FIELDS, AIStatus.REVIEW),
        ("extract", MockScenario.OCR_LOW_CONFIDENCE, AIStatus.REVIEW),
        ("extract", MockScenario.OCR_MISMATCH, AIStatus.PASS),
        ("detect", MockScenario.HAPPY, AIStatus.PASS),
        ("detect", MockScenario.FORGERY_SUSPICIOUS, AIStatus.FAIL),
        ("compare", MockScenario.HAPPY, AIStatus.PASS),
        ("compare", MockScenario.FACE_AMBIGUOUS, AIStatus.REVIEW),
        ("compare", MockScenario.FACE_LOW, AIStatus.FAIL),
        ("compare", MockScenario.NO_FACE_FOUND, AIStatus.FAIL),
        ("extract_id_portrait", MockScenario.HAPPY, AIStatus.PASS),
        ("extract_id_portrait", MockScenario.PORTRAIT_MULTIPLE_FACES, AIStatus.REVIEW),
        ("extract_id_portrait", MockScenario.PORTRAIT_LOW_CONFIDENCE, AIStatus.REVIEW),
        ("extract_id_portrait", MockScenario.NO_FACE_FOUND, AIStatus.FAIL),
        ("analyze", MockScenario.HAPPY, AIStatus.PASS),
        ("analyze", MockScenario.LIVENESS_BORDERLINE, AIStatus.REVIEW),
        ("analyze", MockScenario.LIVENESS_SUSPICIOUS, AIStatus.FAIL),
    ],
)
async def test_mock_provider_scenarios_produce_the_expected_status(
    operation: str, scenario: MockScenario, expected_status: AIStatus
) -> None:
    provider = MockAiProvider()
    component = {
        "analyze_document": AIComponent.IMAGE_QUALITY,
        "analyze_selfie": AIComponent.IMAGE_QUALITY,
        "extract": AIComponent.OCR,
        "detect": AIComponent.FORGERY,
        "compare": AIComponent.FACE_MATCH,
        "extract_id_portrait": AIComponent.FACE_MATCH,
        "analyze": AIComponent.LIVENESS,
    }[operation]
    images = (_IMAGE, _IMAGE) if operation == "compare" else (_IMAGE,)
    result = await invoke_ai(
        component,
        getattr(provider, operation),
        *images,
        scenario=scenario,
        operation=operation if operation == "extract_id_portrait" else None,
    )
    assert result.status is expected_status


async def test_face_mismatch_and_missing_fields_are_distinguishable() -> None:
    provider = MockAiProvider()
    mismatch = await invoke_ai(
        AIComponent.OCR,
        provider.extract,
        _IMAGE,
        expected_fields={"national_id": "10000000000000"},
        scenario=MockScenario.OCR_MISMATCH,
    )
    missing = await invoke_ai(
        AIComponent.OCR, provider.extract, _IMAGE, scenario=MockScenario.OCR_MISSING_FIELDS
    )
    assert isinstance(mismatch, OcrResult)
    assert isinstance(missing, OcrResult)
    assert mismatch.fields["national_id"].value != "10000000000000"
    assert missing.fields["date_of_birth"].value == ""
    assert missing.fields["address"].value == ""


async def test_low_quality_and_suspicious_indicators_have_fixed_keys() -> None:
    provider = MockAiProvider()
    quality = await invoke_ai(
        AIComponent.IMAGE_QUALITY,
        provider.analyze_document,
        _IMAGE,
        scenario=MockScenario.LOW_QUALITY,
    )
    forgery = await invoke_ai(
        AIComponent.FORGERY,
        provider.detect,
        _IMAGE,
        scenario=MockScenario.FORGERY_SUSPICIOUS,
    )
    assert set(quality.indicators) == set(DOCUMENT_QUALITY_KEYS)
    assert isinstance(forgery, ForgeryResult)
    assert set(forgery.indicators) == set(FORGERY_INDICATOR_KEYS)
    assert forgery.score >= 0.8


async def test_timeout_scenario_returns_error_and_never_passes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "ai_call_timeout_seconds", 0.01)
    result = await invoke_ai(
        AIComponent.IMAGE_QUALITY,
        MockAiProvider().analyze_document,
        _IMAGE,
        scenario=MockScenario.TIMEOUT,
    )
    assert result.status is AIStatus.ERROR
    assert result.error_code == AI_TIMEOUT


async def test_exception_scenario_returns_error(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "ai_call_timeout_seconds", 0.05)
    result = await invoke_ai(
        AIComponent.OCR,
        MockAiProvider().extract,
        _IMAGE,
        scenario=MockScenario.EXCEPTION,
    )
    assert result.status is AIStatus.ERROR
    assert result.error_code == AI_EXCEPTION


async def test_explicit_error_scenario_is_preserved_by_the_wrapper() -> None:
    result = await invoke_ai(
        AIComponent.LIVENESS,
        MockAiProvider().analyze,
        _IMAGE,
        scenario=MockScenario.ERROR,
    )
    assert isinstance(result, LivenessResult)
    assert result.status is AIStatus.ERROR
    assert result.error_code == "MOCK_ERROR"
    assert set(result.indicators) == set(LIVENESS_ATTACK_KEYS)


async def test_provider_exception_never_escapes() -> None:
    def broken(*_images: Any) -> OcrResult:
        msg = "provider exploded"
        raise RuntimeError(msg)

    result = await invoke_ai(AIComponent.OCR, broken, _IMAGE)
    assert result.status is AIStatus.ERROR
    assert result.error_code == AI_EXCEPTION


async def test_invalid_provider_payload_becomes_error_result() -> None:
    async def broken(*_images: Any) -> dict[str, Any]:
        return {"component": "ocr"}

    result = await invoke_ai(AIComponent.OCR, broken, _IMAGE)
    assert result.status is AIStatus.ERROR
    assert result.error_code == AI_INVALID_RESULT


@pytest.mark.parametrize("bad_image", ["case-id", 123, {"national_id": "secret"}, None])
async def test_only_image_bytes_cross_the_provider_boundary(bad_image: Any) -> None:
    async def fake(*_images: Any) -> ImageQualityResult:
        return _quality_result()

    result = await invoke_ai(AIComponent.IMAGE_QUALITY, fake, bad_image)
    assert result.status is AIStatus.ERROR
    assert result.error_code == AI_INVALID_IMAGE_INPUT


async def test_sync_provider_runs_in_a_thread_and_receives_bytes() -> None:
    received: list[tuple[Any, ...]] = []

    def sync_quality(*images: Any) -> ImageQualityResult:
        received.append(images)
        return _quality_result()

    result = await invoke_ai(AIComponent.IMAGE_QUALITY, sync_quality, bytearray(_IMAGE))
    assert result.status is AIStatus.PASS
    assert received == [(_IMAGE,)]


async def test_telemetry_is_always_present() -> None:
    result = await invoke_ai(AIComponent.IMAGE_QUALITY, MockAiProvider().analyze_document, _IMAGE)
    assert result.provider_name == "mock"
    assert result.provider_version == "1.0.0"
    assert result.duration_ms >= 0


# --- Registry, settings gating and warm-up -----------------------------------


def test_registry_caches_one_provider_per_component() -> None:
    registry = ProviderRegistry()
    assert registry.warm_up() is None
    first_pass = {component: registry.get(component) for component in AIComponent}
    second_pass = {component: registry.get(component) for component in AIComponent}
    assert all(first_pass[component] is second_pass[component] for component in AIComponent)
    assert all(isinstance(provider, MockAiProvider) for provider in first_pass.values())


def test_unknown_provider_name_fails_before_invocation() -> None:
    settings = get_settings().model_copy(update={"ai_provider_ocr": "unknown-model"})
    registry = ProviderRegistry(settings)
    with pytest.raises(AiInvocationError, match="Unknown AI provider"):
        registry.get(AIComponent.OCR)


def test_unknown_operation_is_rejected() -> None:
    registry = ProviderRegistry()
    with pytest.raises(AiInvocationError, match="Unknown operation"):
        registry.method(AIComponent.IMAGE_QUALITY, "delete_all_images")


def test_portrait_extraction_is_an_allowed_provider_operation() -> None:
    registry = ProviderRegistry()
    operation = registry.method(AIComponent.FACE_MATCH, "extract_id_portrait")
    assert callable(operation)


async def test_portrait_result_shape_is_operation_aware_and_has_no_pii_indicators() -> None:
    result = await invoke_ai(
        AIComponent.FACE_MATCH,
        MockAiProvider().extract_id_portrait,
        _IMAGE,
        scenario=MockScenario.HAPPY,
        operation="extract_id_portrait",
    )
    assert isinstance(result, PortraitExtractionResult)
    assert result.face_count == 1
    assert result.portrait_jpeg is not None
    assert result.portrait_jpeg.startswith(b"\xff\xd8")
    assert set(result.indicators) == set(PORTRAIT_INDICATOR_KEYS)
    assert "portrait_jpeg" not in result.model_dump(mode="json")["indicators"]


async def test_portrait_failure_scenarios_never_return_image_bytes() -> None:
    provider = MockAiProvider()
    for scenario in (
        MockScenario.NO_FACE_FOUND,
        MockScenario.PORTRAIT_MULTIPLE_FACES,
        MockScenario.PORTRAIT_LOW_CONFIDENCE,
        MockScenario.ERROR,
    ):
        result = await invoke_ai(
            AIComponent.FACE_MATCH,
            provider.extract_id_portrait,
            _IMAGE,
            scenario=scenario,
            operation="extract_id_portrait",
        )
        assert isinstance(result, PortraitExtractionResult)
        assert result.portrait_jpeg is None


def test_mock_provider_is_refused_outside_development_without_opt_in() -> None:
    settings = get_settings().model_copy(
        update={"environment": "production", "allow_mock_ai_in_prod": False}
    )
    with pytest.raises(RuntimeError, match="ALLOW_MOCK_AI_IN_PROD"):
        ensure_mock_allowed(settings)


def test_global_warm_up_is_idempotent() -> None:
    reset_provider_registry()
    try:
        warm_up_providers()
        first = get_provider_registry().get(AIComponent.FORGERY)
        warm_up_providers()
        assert get_provider_registry().get(AIComponent.FORGERY) is first
    finally:
        reset_provider_registry()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("ai_provider_ocr", "unknown"),
        ("ai_default_mock_scenario", "unknown"),
    ],
)
def test_settings_reject_unknown_ai_configuration(field: str, value: str) -> None:
    data = get_settings().model_dump()
    data[field] = value
    with pytest.raises(ValidationError):
        Settings(**data)


def test_settings_require_hard_limit_above_soft_limit() -> None:
    data = get_settings().model_dump()
    data["ai_task_soft_time_limit_seconds"] = 40
    with pytest.raises(ValidationError):
        Settings(**data)


# --- Scenario table and CLI --------------------------------------------------


async def test_scenario_overrides_are_tenant_scoped_and_component_specific(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    case = await _seed_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            await set_override(
                session,
                bank_id=seeded["bank_a"],
                case_id=case.id,
                component=AIComponent.OCR.value,
                scenario=MockScenario.OCR_MISMATCH,
            )
            await session.commit()

    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            exact = await get_override(
                session,
                bank_id=seeded["bank_a"],
                case_id=case.id,
                component=AIComponent.OCR.value,
            )
            other = await get_override(
                session,
                bank_id=seeded["bank_a"],
                case_id=case.id,
                component=AIComponent.FORGERY.value,
            )
            wrong_bank = await get_override(
                session,
                bank_id=seeded["bank_b"],
                case_id=case.id,
                component=AIComponent.OCR.value,
            )
    assert exact is MockScenario.OCR_MISMATCH
    assert other is None
    assert wrong_bank is None


async def test_all_component_override_applies_to_every_component(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    case = await _seed_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            await set_override(
                session,
                bank_id=seeded["bank_a"],
                case_id=case.id,
                component=ALL_COMPONENTS,
                scenario=MockScenario.LOW_QUALITY,
            )
            await session.commit()
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            effective = await get_override(
                session,
                bank_id=seeded["bank_a"],
                case_id=case.id,
                component=AIComponent.LIVENESS.value,
            )
    assert effective is MockScenario.LOW_QUALITY


async def test_scenario_table_stores_no_pii(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    case = await _seed_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            await set_override(
                session,
                bank_id=seeded["bank_a"],
                case_id=case.id,
                component=ALL_COMPONENTS,
                scenario=MockScenario.HAPPY,
            )
            await session.commit()
            rows = (await session.execute(select(AiScenarioOverride))).scalars().all()
    columns = {column.name for column in AiScenarioOverride.__table__.columns}
    assert columns == {
        "id",
        "created_at",
        "updated_at",
        "bank_id",
        "case_id",
        "component",
        "scenario",
    }
    assert rows[0].scenario == "happy"


async def test_scenario_writes_are_refused_outside_development(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "allow_mock_ai_in_prod", False)
    case = await _seed_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]), pytest.raises(AppError):
            await set_override(
                session,
                bank_id=seeded["bank_a"],
                case_id=case.id,
                component=ALL_COMPONENTS,
                scenario=MockScenario.HAPPY,
            )


async def test_clear_override_reports_whether_a_row_was_removed(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    case = await _seed_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            assert (
                await clear_override(
                    session,
                    bank_id=seeded["bank_a"],
                    case_id=case.id,
                    component=ALL_COMPONENTS,
                )
                is False
            )
            await set_override(
                session,
                bank_id=seeded["bank_a"],
                case_id=case.id,
                component=ALL_COMPONENTS,
                scenario=MockScenario.ERROR,
            )
            assert (
                await clear_override(
                    session,
                    bank_id=seeded["bank_a"],
                    case_id=case.id,
                    component=ALL_COMPONENTS,
                )
                is True
            )
            await session.commit()


def test_cli_validate_component_accepts_all_and_rejects_unknown() -> None:
    assert cli._validate_component(ALL_COMPONENTS) == ALL_COMPONENTS
    assert cli._validate_component(AIComponent.OCR.value) == AIComponent.OCR.value
    with pytest.raises(SystemExit):
        cli._validate_component("everything")


async def test_cli_set_list_and_clear_round_trip(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    case = await _seed_case(session_factory, seeded["bank_a"])
    monkeypatch.setattr(cli, "SessionFactory", session_factory)
    await cli._run(
        argparse.Namespace(
            command="set-scenario",
            case_id=case.id,
            scenario=MockScenario.OCR_LOW_CONFIDENCE.value,
            component=AIComponent.OCR.value,
        )
    )
    assert "set" in capsys.readouterr().out

    await cli._run(
        argparse.Namespace(
            command="list-scenario",
            case_id=case.id,
            scenario=None,
            component=AIComponent.OCR.value,
        )
    )
    assert MockScenario.OCR_LOW_CONFIDENCE.value in capsys.readouterr().out

    await cli._run(
        argparse.Namespace(
            command="clear-scenario",
            case_id=case.id,
            scenario=None,
            component=AIComponent.OCR.value,
        )
    )
    assert "cleared" in capsys.readouterr().out


def test_scenario_store_helpers_are_exported_without_pii_arguments() -> None:
    import inspect

    assert set(inspect.signature(set_override).parameters) >= {
        "session",
        "bank_id",
        "case_id",
        "component",
        "scenario",
    }
    assert "national_id" not in inspect.signature(set_override).parameters
    assert "full_name" not in inspect.signature(set_override).parameters


def test_platform_scope_is_used_for_cli_case_lookup() -> None:
    import inspect

    source = inspect.getsource(cli._case_bank_id)
    assert "platform_scope()" in source
    assert "tenant_scope" not in source
