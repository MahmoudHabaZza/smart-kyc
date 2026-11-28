"""The single safe entry point used to call any external verification service.

No personal data is passed as a provider argument: case fields and the per-task
database handle live in a contextvar that is set and reset around the call.
Exceptions, timeouts and malformed payloads always become typed ERROR results.
"""

from __future__ import annotations

import asyncio
import inspect
import uuid
from collections.abc import Callable, Mapping
from time import perf_counter
from typing import Any

from pydantic import BaseModel, ValidationError

from app.core.config import get_settings
from app.core.errors import ErrorCode
from app.core.logging import get_logger
from app.external.context import (
    ExternalMockContext,
    current_external_mock_context,
    reset_external_mock_context,
    set_external_mock_context,
)
from app.external.enums import ExternalErrorKind, ExternalService
from app.external.errors import ExternalServiceError, ExternalServiceTimeout
from app.external.results import AnyExternalResult, BlacklistResult, GovernmentResult

log = get_logger(__name__)

_RESULT_MODELS: dict[ExternalService, type[AnyExternalResult]] = {
    ExternalService.GOVERNMENT: GovernmentResult,
    ExternalService.BLACKLIST: BlacklistResult,
}
_DEFAULT_SCENARIOS: dict[ExternalService, str] = {
    ExternalService.GOVERNMENT: "match",
    ExternalService.BLACKLIST: "clear",
}


def _provider_metadata(fn: Callable[..., Any]) -> tuple[str, str]:
    owner = getattr(fn, "__self__", None)
    return (
        str(getattr(owner, "provider_name", "unknown")),
        str(getattr(owner, "provider_version", "unknown")),
    )


def _duration_ms(started: float) -> float:
    return round((perf_counter() - started) * 1000, 3)


def _error_result(
    service: ExternalService,
    *,
    provider_name: str,
    provider_version: str,
    duration_ms: float,
    error_code: str,
    error_kind: ExternalErrorKind = ExternalErrorKind.TEMPORARY,
) -> AnyExternalResult:
    common = {
        "provider_name": provider_name,
        "provider_version": provider_version,
        "duration_ms": duration_ms,
        "error_code": error_code,
        "error_kind": error_kind,
    }
    if service is ExternalService.GOVERNMENT:
        return GovernmentResult(status="error", **common)
    return BlacklistResult(status="error", **common)


async def invoke_external(
    service: ExternalService,
    fn: Callable[..., Any],
    *,
    case_id: uuid.UUID | None = None,
    scenario: str | None = None,
    expected_fields: Mapping[str, str] | None = None,
    session: Any | None = None,
    operation: str | None = None,
) -> AnyExternalResult:
    """Call ``fn`` safely and always return a validated result.

    ``asyncio.wait_for`` enforces ``EXTERNAL_CALL_TIMEOUT_SECONDS``. The
    configured scenario, wrapper-only case fields and database handle are set
    in a contextvar; ``fn`` itself receives no arguments at all.
    """
    del operation  # reserved for services exposing more than one operation
    started = perf_counter()
    provider_name, provider_version = _provider_metadata(fn)
    signature = inspect.signature(fn)
    if any(
        parameter.default is inspect.Parameter.empty for parameter in signature.parameters.values()
    ):
        msg = "External provider methods must not accept case data as arguments."
        raise RuntimeError(msg)

    existing = current_external_mock_context()
    selected = (
        scenario
        if scenario is not None
        else (existing.scenario if existing is not None else _DEFAULT_SCENARIOS[service])
    )
    fields = (
        expected_fields
        if expected_fields is not None
        else (existing.expected_fields if existing is not None else None)
    )
    db = session if session is not None else (existing.session if existing is not None else None)
    token = set_external_mock_context(
        ExternalMockContext(scenario=selected, expected_fields=fields, session=db)
    )
    try:
        timeout = get_settings().external_call_timeout_seconds
        raw = await asyncio.wait_for(fn(), timeout=timeout)
        model = _RESULT_MODELS[service]
        try:
            validated = (
                model.model_validate(raw.model_dump(mode="json"))
                if isinstance(raw, BaseModel)
                else model.model_validate(raw)
            )
        except ValidationError as exc:
            raise ValueError("invalid external response") from exc
        return validated.model_copy(update={"duration_ms": _duration_ms(started)})
    except (Exception, asyncio.CancelledError) as exc:
        if isinstance(exc, asyncio.CancelledError):
            exc = TimeoutError()
        if isinstance(exc, ExternalServiceError):
            error_code = ErrorCode.EXTERNAL_ERROR
            error_kind = exc.kind
        elif isinstance(exc, (TimeoutError, ExternalServiceTimeout)):
            error_code = ErrorCode.EXTERNAL_TIMEOUT
            error_kind = ExternalErrorKind.TEMPORARY
        elif isinstance(exc, ValueError):
            error_code = ErrorCode.EXTERNAL_INVALID_RESPONSE
            error_kind = ExternalErrorKind.TEMPORARY
        else:
            error_code = ErrorCode.EXTERNAL_ERROR
            error_kind = ExternalErrorKind.TEMPORARY
        # Log codes and types only: never case fields or provider messages.
        log.warning(
            "external.invocation_error",
            service=service.value,
            provider=provider_name,
            error_code=error_code,
            error_kind=error_kind.value,
            exception_type=type(exc).__name__,
            case_id=str(case_id) if case_id is not None else None,
        )
        return _error_result(
            service,
            provider_name=provider_name,
            provider_version=provider_version,
            duration_ms=_duration_ms(started),
            error_code=error_code,
            error_kind=error_kind,
        )
    finally:
        reset_external_mock_context(token)
