"""Mock scenario names shared by the CLI, registry, wrapper and tests."""

from __future__ import annotations

from enum import StrEnum

from app.ai.errors import AiInvocationError


class MockScenario(StrEnum):
    """Every branch later steps need from a deterministic provider."""

    HAPPY = "happy"
    LOW_QUALITY = "low_quality"
    OCR_MISSING_FIELDS = "ocr_missing_fields"
    OCR_LOW_CONFIDENCE = "ocr_low_confidence"
    OCR_MISMATCH = "ocr_mismatch"
    FORGERY_SUSPICIOUS = "forgery_suspicious"
    LIVENESS_BORDERLINE = "liveness_borderline"
    LIVENESS_SUSPICIOUS = "liveness_suspicious"
    # Each selfie-quality code has one deterministic scenario so tests can
    # exercise its bank-threshold branch without patching provider internals.
    SELFIE_NO_FACE = "selfie_no_face"
    SELFIE_FACE_NOT_VISIBLE = "selfie_face_not_visible"
    SELFIE_LOW_RESOLUTION = "selfie_low_resolution"
    SELFIE_POOR_LIGHTING = "selfie_poor_lighting"
    SELFIE_BLURRY = "selfie_blurry"
    SELFIE_FACE_NOT_CENTERED = "selfie_face_not_centered"
    SELFIE_QUALITY_BORDERLINE = "selfie_quality_borderline"
    FACE_AMBIGUOUS = "face_ambiguous"
    FACE_LOW = "face_low"
    NO_FACE_FOUND = "no_face_found"
    PORTRAIT_MULTIPLE_FACES = "portrait_multiple_faces"
    PORTRAIT_LOW_CONFIDENCE = "portrait_low_confidence"
    TIMEOUT = "timeout"
    EXCEPTION = "exception"
    ERROR = "error"


def parse_scenario(value: str | MockScenario) -> MockScenario:
    """Parse a scenario name with a clear error for invalid CLI/test input."""
    if isinstance(value, MockScenario):
        return value
    try:
        return MockScenario(value)
    except ValueError as exc:
        allowed = ", ".join(scenario.value for scenario in MockScenario)
        msg = f"Unknown mock scenario {value!r}; allowed values: {allowed}."
        raise AiInvocationError(msg) from exc
