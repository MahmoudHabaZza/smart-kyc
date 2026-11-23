"""The single safe entry point used by the pipeline to call any AI provider."""

from __future__ import annotations

import asyncio
import inspect
import uuid
from collections.abc import Callable, Mapping
from time import perf_counter
from typing import Any

from pydantic import BaseModel, ValidationError

from app.ai.context import MockContext, current_mock_context, reset_mock_context, set_mock_context
from app.ai.errors import (
    AI_EXCEPTION,
    AI_INVALID_IMAGE_INPUT,
    AI_INVALID_RESULT,
    AI_TIMEOUT,
    AiInvocationError,
)
from app.ai.normalization import normalize_digits
from app.ai.results import (
    AIComponent,
    AnyAiResult,
    FaceMatchResult,
    ForgeryResult,
    ImageQualityResult,
    LivenessResult,
    OcrResult,
    PortraitExtractionResult,
    error_result,
)
from app.ai.scenarios import MockScenario, parse_scenario
from app.core.config import get_settings
from app.core.logging import get_logger

log = get_logger(__name__)

_IMAGE_TYPES = (bytes, bytearray, memoryview)
_RESULT_MODELS: dict[AIComponent, type[AnyAiResult]] = {
    AIComponent.IMAGE_QUALITY: ImageQualityResult,
    AIComponent.OCR: OcrResult,
    AIComponent.FORGERY: ForgeryResult,
    AIComponent.FACE_MATCH: FaceMatchResult,
    AIComponent.LIVENESS: LivenessResult,
}


def _validate_images(images: tuple[Any, ...]) -> tuple[bytes, ...]:
    """Only opaque image bytes may cross the provider interface."""
    for value in images:
        if not isinstance(value, _IMAGE_TYPES):
            raise AiInvocationError(AI_INVALID_IMAGE_INPUT)
    return tuple(bytes(value) for value in images)


def _provider_metadata(fn: Callable[..., Any]) -> tuple[str, str]:
    owner = getattr(fn, "__self__", None)
    name = str(getattr(owner, "provider_name", "unknown"))
    version = str(getattr(owner, "provider_version", "unknown"))
    return name, version


def _resolve_scenario(explicit: MockScenario | str | None) -> MockScenario:
    if explicit is not None:
        return parse_scenario(explicit)
    existing = current_mock_context()
    if existing is not None:
        return existing.scenario
    return parse_scenario(get_settings().ai_default_mock_scenario)


def _duration_ms(started: float) -> float:
    return round((perf_counter() - started) * 1000, 3)


async def invoke_ai(
    component: AIComponent,
    fn: Callable[..., Any],
    *images: Any,
    case_id: uuid.UUID | None = None,
    expected_fields: Mapping[str, str] | None = None,
    scenario: MockScenario | str | None = None,
    operation: str | None = None,
) -> AnyAiResult:
    """Call ``fn`` safely and always return a typed result.

    Timeout mechanism: ``asyncio.wait_for`` enforces
    ``AI_CALL_TIMEOUT_SECONDS`` (default 10s). Async providers are cancelled
    cooperatively; sync providers run via ``asyncio.to_thread`` and their result
    is discarded on overrun (Python cannot force-kill a thread). Celery's soft
    limit is a backstop, not the primary mechanism.

    No exception, timeout or invalid payload can become a PASS or escape into
    the pipeline. ``case_id``/``expected_fields``/``scenario`` are wrapper-only
    controls: only ``*images`` reach ``fn``. ``operation`` selects the result
    shape when one component exposes more than one call (portrait extraction vs
    face comparison); callers must pass it explicitly for that operation.
    """
    started = perf_counter()
    provider_name, provider_version = _provider_metadata(fn)
    token = None
    try:
        safe_images = _validate_images(images)
        selected_scenario = _resolve_scenario(scenario)
        existing = current_mock_context()
        fields = (
            expected_fields
            if expected_fields is not None
            else (existing.expected_fields if existing is not None else None)
        )
        token = set_mock_context(MockContext(scenario=selected_scenario, expected_fields=fields))

        timeout = get_settings().ai_call_timeout_seconds
        if inspect.iscoroutinefunction(fn):
            raw: Any = await asyncio.wait_for(fn(*safe_images), timeout=timeout)
        else:
            raw = await asyncio.wait_for(asyncio.to_thread(fn, *safe_images), timeout=timeout)

        model = (
            PortraitExtractionResult
            if component is AIComponent.FACE_MATCH and operation == "extract_id_portrait"
            else _RESULT_MODELS[component]
        )
        try:
            if isinstance(raw, BaseModel):
                result = model.model_validate(raw.model_dump())
            else:
                result = model.model_validate(raw)
        except ValidationError as exc:
            raise AiInvocationError(AI_INVALID_RESULT) from exc

        if isinstance(result, OcrResult):
            for field in result.fields.values():
                field.value = normalize_digits(field.value)

        return result.model_copy(update={"duration_ms": _duration_ms(started)})
    except (Exception, asyncio.CancelledError) as exc:
        error_code = AI_TIMEOUT if isinstance(exc, TimeoutError) else AI_EXCEPTION
        if isinstance(exc, AiInvocationError):
            error_code = exc.error_code
        # Log types/codes only: never messages, image bytes or field values.
        log.warning(
            "ai.invocation_error",
            component=component.value,
            provider=provider_name,
            error_code=error_code,
            exception_type=type(exc).__name__,
            case_id=str(case_id) if case_id is not None else None,
        )
        return error_result(
            component,
            provider_name=provider_name,
            provider_version=provider_version,
            duration_ms=_duration_ms(started),
            error_code=error_code,
            operation=operation,
        )
    finally:
        if token is not None:
            reset_mock_context(token)
