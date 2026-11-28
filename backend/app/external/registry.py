"""Lazy, once-per-process registry for external verification providers."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from app.ai.registry import ensure_mock_allowed
from app.core.config import Settings, get_settings
from app.core.errors import AppError, ErrorCode
from app.core.logging import get_logger
from app.external.clients import MockBlacklistClient, MockGovernmentClient
from app.external.enums import ExternalService

log = get_logger(__name__)

_SERVICE_SETTINGS: dict[ExternalService, str] = {
    ExternalService.GOVERNMENT: "gov_provider",
    ExternalService.BLACKLIST: "blacklist_provider",
}

_OPERATIONS: dict[ExternalService, frozenset[str]] = {
    ExternalService.GOVERNMENT: frozenset({"lookup"}),
    ExternalService.BLACKLIST: frozenset({"screen"}),
}


class ExternalProviderRegistry:
    """Cache one provider instance per service for the life of a process."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._providers: dict[ExternalService, Any] = {}

    def _provider_name(self, service: ExternalService) -> str:
        return str(getattr(self._settings, _SERVICE_SETTINGS[service]))

    def _ensure_loaded(self, service: ExternalService) -> Any:
        if service in self._providers:
            return self._providers[service]
        name = self._provider_name(service)
        if name != "mock":
            # Settings validation already rejects unknown names; this guards
            # tests that mutate the cached Settings object.
            raise AppError(
                ErrorCode.EXTERNAL_ERROR,
                f"Unknown external provider {name!r} for {service.value}.",
                status_code=500,
            )
        ensure_mock_allowed(self._settings)
        provider: Any = (
            MockGovernmentClient()
            if service is ExternalService.GOVERNMENT
            else MockBlacklistClient()
        )
        warm_up: Callable[[], None] | None = getattr(provider, "warm_up", None)
        if warm_up is not None:
            warm_up()
        self._providers[service] = provider
        return provider

    def warm_up(self) -> None:
        """Pre-load every configured service at API/Celery worker start."""
        for service in ExternalService:
            self._ensure_loaded(service)

    def get(self, service: ExternalService) -> Any:
        """Return the cached provider, loading it on first use if necessary."""
        return self._ensure_loaded(service)

    def method(self, service: ExternalService, operation: str) -> Callable[..., Any]:
        """Resolve a validated provider operation by name."""
        if operation not in _OPERATIONS[service]:
            raise AppError(
                ErrorCode.EXTERNAL_ERROR,
                f"Unknown external operation {operation!r} for {service.value}.",
                status_code=500,
            )
        fn: Callable[..., Any] | None = getattr(self.get(service), operation, None)
        if fn is None:
            raise AppError(
                ErrorCode.EXTERNAL_ERROR,
                f"Provider for {service.value} does not implement {operation!r}.",
                status_code=500,
            )
        return fn


_registry: ExternalProviderRegistry | None = None


def get_external_registry() -> ExternalProviderRegistry:
    """Return the process-wide external provider registry."""
    global _registry
    if _registry is None:
        _registry = ExternalProviderRegistry()
    return _registry


def reset_external_registry() -> None:
    """Drop cached providers (test/process bootstrap only)."""
    global _registry
    _registry = None


def warm_up_external_providers() -> None:
    """Startup hook mirroring ``warm_up_providers`` for AI providers."""
    get_external_registry().warm_up()
