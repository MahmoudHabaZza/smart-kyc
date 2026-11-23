"""Provider interfaces. Image inputs are bytes only — never case IDs or PII.

Real providers receive opaque encoded images/arrays through ``*images`` and
return a typed result. Per-case mock controls are injected through
:mod:`app.ai.context` by the wrapper, outside these signatures. They are never
arguments a real provider can receive.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from app.ai.results import (
    FaceMatchResult,
    ForgeryResult,
    ImageQualityResult,
    LivenessResult,
    OcrResult,
    PortraitExtractionResult,
)

ImageBytes = bytes


@runtime_checkable
class AIProvider(Protocol):
    """Common provider metadata and optional process-level warm-up hook."""

    provider_name: str
    provider_version: str

    def warm_up(self) -> None:
        """Pre-load expensive model state once per worker process."""


@runtime_checkable
class ImageQualityAnalyzer(Protocol):
    """Document and selfie image-quality assessment."""

    provider_name: str
    provider_version: str

    async def analyze_document(self, image: ImageBytes) -> ImageQualityResult:
        """Assess an ID document image."""

    async def analyze_selfie(self, image: ImageBytes) -> ImageQualityResult:
        """Assess a selfie image."""


@runtime_checkable
class OcrExtractor(Protocol):
    """Structured ID-field extraction; raw text is never returned."""

    provider_name: str
    provider_version: str

    async def extract(self, image: ImageBytes) -> OcrResult:
        """Extract the five supported ID fields from ``image``."""


@runtime_checkable
class ForgeryDetector(Protocol):
    """Document forgery/tampering detection."""

    provider_name: str
    provider_version: str

    async def detect(self, image: ImageBytes) -> ForgeryResult:
        """Return tampering and authenticity indicators."""


@runtime_checkable
class FaceMatcher(Protocol):
    """Passive ID-portrait/selfie comparison without retaining image bytes."""

    provider_name: str
    provider_version: str

    async def compare(self, id_image: ImageBytes, selfie: ImageBytes) -> FaceMatchResult:
        """Compare an ID image with a selfie."""

    async def extract_id_portrait(self, id_image_bytes: ImageBytes) -> PortraitExtractionResult:
        """Crop a single face from an ID image; no PII or case IDs are accepted."""


@runtime_checkable
class LivenessDetector(Protocol):
    """Passive selfie liveness assessment."""

    provider_name: str
    provider_version: str

    async def analyze(self, selfie: ImageBytes) -> LivenessResult:
        """Return a liveness confidence and attack indicators."""
