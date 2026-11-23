"""Lazy, once-per-process provider registry with a worker warm-up hook."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from app.ai.errors import AiInvocationError
from app.ai.mocks import MockAiProvider
from app.ai.results import AIComponent
from app.core.config import Settings, get_settings
from app.core.logging import get_logger

log = get_logger(__name__)

_COMPONENT_SETTINGS: dict[AIComponent, str] = {
    AIComponent.IMAGE_QUALITY: "ai_provider_image_quality",
    AIComponent.OCR: "ai_provider_ocr",
    AIComponent.FORGERY: "ai_provider_forgery",
    AIComponent.FACE_MATCH: "ai_provider_face_match",
    AIComponent.LIVENESS: "ai_provider_liveness",
}

_OPERATIONS: dict[AIComponent, frozenset[str]] = {
    AIComponent.IMAGE_QUALITY: frozenset({"analyze_document", "analyze_selfie"}),
    AIComponent.OCR: frozenset({"extract"}),
    AIComponent.FORGERY: frozenset({"detect"}),
    AIComponent.FACE_MATCH: frozenset({"compare", "extract_id_portrait"}),
    AIComponent.LIVENESS: frozenset({"analyze"}),
}


def ensure_mock_allowed(settings: Settings) -> None:
    """Refuse mock providers in deployments unless the demo flag is explicit."""
    if settings.environment == "development":
        return
    if settings.allow_mock_ai_in_prod:
        log.warning(
            "mock_ai_provider_explicitly_enabled",
            environment=settings.environment,
            notice="Demonstration only; no real model is being used.",
        )
        return
    msg = (
        "Mock AI providers are disabled outside development. "
        "Set ALLOW_MOCK_AI_IN_PROD=true only for an explicit demo."
    )
    raise RuntimeError(msg)


class ProviderRegistry:
    """Cache one provider instance per component for the life of a process."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._providers: dict[AIComponent, Any] = {}

    def _provider_name(self, component: AIComponent) -> str:
        return str(getattr(self._settings, _COMPONENT_SETTINGS[component]))

    def _ensure_loaded(self, component: AIComponent) -> Any:
        if component in self._providers:
            return self._providers[component]
        name = self._provider_name(component)
        if name != "mock":
            # Settings validation already rejects unknown names; this is a
            # defensive guard for tests that mutate the cached Settings.
            msg = f"Unknown AI provider {name!r} for {component.value}."
            raise AiInvocationError(msg)
        ensure_mock_allowed(self._settings)
        provider = MockAiProvider()
        warm_up: Callable[[], None] | None = getattr(provider, "warm_up", None)
        if warm_up is not None:
            warm_up()
        self._providers[component] = provider
        return provider

    def warm_up(self) -> None:
        """Pre-load every configured component at API/Celery worker start."""
        for component in AIComponent:
            self._ensure_loaded(component)

    def get(self, component: AIComponent) -> Any:
        """Return the cached provider, loading it on first use if necessary."""
        return self._ensure_loaded(component)

    def method(self, component: AIComponent, operation: str) -> Callable[..., Any]:
        """Resolve a validated provider operation by name."""
        if operation not in _OPERATIONS[component]:
            msg = f"Unknown operation {operation!r} for {component.value}."
            raise AiInvocationError(msg)
        fn: Callable[..., Any] | None = getattr(self.get(component), operation, None)
        if fn is None:
            msg = f"Provider for {component.value} does not implement {operation!r}."
            raise AiInvocationError(msg)
        return fn


_registry: ProviderRegistry | None = None


def get_provider_registry() -> ProviderRegistry:
    """Return the process-wide registry."""
    global _registry
    if _registry is None:
        _registry = ProviderRegistry()
    return _registry


def reset_provider_registry() -> None:
    """Drop cached providers (test/process bootstrap only)."""
    global _registry
    _registry = None


def warm_up_providers() -> None:
    """Startup hook used by FastAPI lifespan and Celery ``worker_ready``."""
    get_provider_registry().warm_up()
