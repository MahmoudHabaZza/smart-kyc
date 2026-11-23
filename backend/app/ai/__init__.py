"""Swappable AI provider interfaces, safe invocation and deterministic mocks."""

from __future__ import annotations

from app.ai.interfaces import (
    FaceMatcher,
    ForgeryDetector,
    ImageQualityAnalyzer,
    LivenessDetector,
    OcrExtractor,
)
from app.ai.invoker import invoke_ai
from app.ai.registry import ProviderRegistry, get_provider_registry, warm_up_providers
from app.ai.results import AIComponent, AiResult, AnyAiResult
from app.ai.scenarios import MockScenario

__all__ = [
    "AIComponent",
    "AiResult",
    "AnyAiResult",
    "FaceMatcher",
    "ForgeryDetector",
    "ImageQualityAnalyzer",
    "LivenessDetector",
    "MockScenario",
    "OcrExtractor",
    "ProviderRegistry",
    "get_provider_registry",
    "invoke_ai",
    "warm_up_providers",
]
