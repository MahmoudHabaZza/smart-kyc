"""Typed, telemetry-only result contracts shared by every AI provider.

Scores and individual indicators are always in ``[0, 1]``. ``indicators`` is a
map of fixed, non-PII keys to :class:`Indicator`; extracted OCR field values are
the only PII-shaped payload and live in :class:`OcrResult.fields`, which is
never logged or persisted by the pipeline. Raw text, image bytes, names,
addresses and national IDs are forbidden as indicator keys.
"""

from __future__ import annotations

from base64 import b64decode, b64encode
from collections.abc import Callable
from enum import StrEnum
from typing import Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)

from app.core.enums import AIStatus

DOCUMENT_QUALITY_KEYS = (
    "blur",
    "resolution",
    "brightness",
    "contrast",
    "document_visibility",
    "document_completeness",
)
SELFIE_QUALITY_KEYS = (
    "face_visibility",
    "resolution",
    "lighting",
    "blur",
    "face_position",
    "face_presence",
)
OCR_FIELD_KEYS = ("national_id", "full_name", "date_of_birth", "gender", "address")
FORGERY_INDICATOR_KEYS = (
    "tampering",
    "altered_text_or_fields",
    "suspicious_editing",
    "authenticity_indicators",
)
FACE_MATCH_INDICATOR_KEYS = (
    "face_presence",
    "face_detection",
    "pose",
    "occlusion",
    "similarity",
)
LIVENESS_ATTACK_KEYS = ("spoof_attempt", "screen_replay", "mask", "unexpected_movement")
PORTRAIT_INDICATOR_KEYS = ("face_detection", "face_count", "detection_confidence")

_FORBIDDEN_INDICATOR_KEYS = {
    "address",
    "bank_id",
    "case_id",
    "date_of_birth",
    "full_name",
    "gender",
    "image",
    "name",
    "national_id",
    "portrait",
    "raw_ocr",
    "raw_text",
}


class AIComponent(StrEnum):
    """Provider slots selected independently through settings."""

    IMAGE_QUALITY = "image_quality"
    OCR = "ocr"
    FORGERY = "forgery"
    FACE_MATCH = "face_match"
    LIVENESS = "liveness"


class ImageMode(StrEnum):
    """The two supported image-quality modes."""

    DOCUMENT = "document"
    SELFIE = "selfie"


def _reject_forbidden_keys(value: dict[str, Any]) -> dict[str, Any]:
    for key in value:
        if key.lower() in _FORBIDDEN_INDICATOR_KEYS:
            msg = f"Indicator key {key!r} may contain PII or image data."
            raise ValueError(msg)
    return value


class AiResult(BaseModel):
    """Common telemetry contract. Never contains PII or image bytes."""

    model_config = ConfigDict(extra="forbid")

    component: AIComponent
    status: AIStatus
    score: float = Field(ge=0, le=1)
    indicators: dict[str, Any] = Field(default_factory=dict)
    provider_name: str = Field(min_length=1)
    provider_version: str = Field(min_length=1)
    duration_ms: float = Field(ge=0)
    error_code: str | None = None

    @field_validator("indicators")
    @classmethod
    def reject_pii_indicator_keys(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _reject_forbidden_keys(value)

    @model_validator(mode="after")
    def validate_error_code(self) -> AiResult:
        if self.status is AIStatus.ERROR and not self.error_code:
            msg = "An ERROR result must carry an error_code."
            raise ValueError(msg)
        if self.status is not AIStatus.ERROR and self.error_code is not None:
            msg = "Only ERROR results may carry an error_code."
            raise ValueError(msg)
        return self


class Indicator(BaseModel):
    """One numeric indicator in ``[0, 1]`` and its threshold flag."""

    model_config = ConfigDict(extra="forbid")

    value: float = Field(ge=0, le=1)
    passed: bool


class ImageQualityResult(AiResult):
    """Document or selfie image-quality assessment."""

    mode: ImageMode
    indicators: dict[str, Indicator]

    @model_validator(mode="after")
    def validate_indicator_keys(self) -> ImageQualityResult:
        expected = DOCUMENT_QUALITY_KEYS if self.mode is ImageMode.DOCUMENT else SELFIE_QUALITY_KEYS
        if set(self.indicators) != set(expected):
            msg = f"{self.mode.value} quality indicators must be exactly {list(expected)}."
            raise ValueError(msg)
        return self


class OcrField(BaseModel):
    """One extracted field. Digits are normalised by the shared wrapper."""

    model_config = ConfigDict(extra="forbid")

    value: str
    confidence: float = Field(ge=0, le=1)


class OcrResult(AiResult):
    """Structured ID fields only; raw OCR text is never retained."""

    fields: dict[str, OcrField]

    @model_validator(mode="after")
    def validate_field_keys(self) -> OcrResult:
        if set(self.fields) != set(OCR_FIELD_KEYS):
            msg = f"OCR fields must be exactly {list(OCR_FIELD_KEYS)}."
            raise ValueError(msg)
        return self


class ForgeryResult(AiResult):
    """Document forgery indicators; values represent risk (higher is worse)."""

    indicators: dict[str, Indicator]

    @model_validator(mode="after")
    def validate_indicator_keys(self) -> ForgeryResult:
        if set(self.indicators) != set(FORGERY_INDICATOR_KEYS):
            msg = f"Forgery indicators must be exactly {list(FORGERY_INDICATOR_KEYS)}."
            raise ValueError(msg)
        return self


class FaceMatchResult(AiResult):
    """Passive ID-portrait/selfie comparison with no image bytes retained."""

    indicators: dict[str, Indicator]
    similarity: float = Field(ge=0, le=1)
    source_face_detected: bool
    target_face_detected: bool

    @model_validator(mode="after")
    def validate_indicator_keys(self) -> FaceMatchResult:
        if set(self.indicators) != set(FACE_MATCH_INDICATOR_KEYS):
            msg = f"Face-match indicators must be exactly {list(FACE_MATCH_INDICATOR_KEYS)}."
            raise ValueError(msg)
        return self


class LivenessResult(AiResult):
    """Passive selfie liveness assessment with fixed attack-indicator keys."""

    liveness_confidence: float = Field(ge=0, le=1)
    indicators: dict[str, Indicator]

    @model_validator(mode="after")
    def validate_attack_keys(self) -> LivenessResult:
        if set(self.indicators) != set(LIVENESS_ATTACK_KEYS):
            msg = f"Liveness indicators must be exactly {list(LIVENESS_ATTACK_KEYS)}."
            raise ValueError(msg)
        return self


class PortraitExtractionResult(AiResult):
    """One cropped ID portrait plus detection telemetry.

    This is the only result allowed to carry image bytes, and those bytes live
    in ``portrait_jpeg`` — never in ``indicators``. The pipeline is responsible
    for encrypting the crop before persistence and for excluding this field from
    stage-result telemetry and audit metadata.
    """

    indicators: dict[str, Indicator]
    face_detected: bool
    face_count: int = Field(ge=0, le=100)
    detection_confidence: float = Field(ge=0, le=1)
    bounding_box: tuple[float, float, float, float] | None = None
    portrait_jpeg: bytes | None = None

    @field_validator("portrait_jpeg", mode="before")
    @classmethod
    def decode_portrait_jpeg(cls, value: Any) -> Any:
        """Accept the base64 form emitted by JSON serialisation."""
        if isinstance(value, str):
            return b64decode(value)
        return value

    @field_serializer("portrait_jpeg", when_used="json")
    def encode_portrait_jpeg(self, value: bytes | None) -> str | None:
        """Keep full-model JSON dumps safe; indicators never include this field."""
        return b64encode(value).decode("ascii") if value is not None else None

    @model_validator(mode="after")
    def validate_portrait_payload(self) -> PortraitExtractionResult:
        if set(self.indicators) != set(PORTRAIT_INDICATOR_KEYS):
            msg = f"Portrait indicators must be exactly {list(PORTRAIT_INDICATOR_KEYS)}."
            raise ValueError(msg)
        if self.status is AIStatus.ERROR:
            if self.portrait_jpeg is not None or self.face_detected or self.face_count:
                msg = "An ERROR portrait result cannot contain image bytes or detections."
                raise ValueError(msg)
            return self
        if self.face_count != 1 or not self.face_detected:
            if self.portrait_jpeg is not None or self.bounding_box is not None:
                msg = "A non-single-face result cannot contain a portrait crop."
                raise ValueError(msg)
            return self
        if self.portrait_jpeg is None or self.bounding_box is None:
            msg = "A single-face result must include a JPEG crop and bounding box."
            raise ValueError(msg)
        if any(value < 0 or value > 1 for value in self.bounding_box):
            msg = "Portrait bounding-box coordinates must be normalised to [0, 1]."
            raise ValueError(msg)
        if (
            self.bounding_box[0] >= self.bounding_box[2]
            or self.bounding_box[1] >= self.bounding_box[3]
        ):
            msg = "Portrait bounding box must have positive width and height."
            raise ValueError(msg)
        return self


AnyAiResult = (
    ImageQualityResult
    | OcrResult
    | ForgeryResult
    | FaceMatchResult
    | LivenessResult
    | PortraitExtractionResult
)


def indicators_for(keys: tuple[str, ...], *, passed: bool, value: float) -> dict[str, Indicator]:
    """Build a complete indicator map from a fixed key tuple."""
    return {key: Indicator(value=value, passed=passed) for key in keys}


def error_result(
    component: AIComponent,
    *,
    provider_name: str,
    provider_version: str,
    duration_ms: float,
    error_code: str,
    operation: str | None = None,
) -> AnyAiResult:
    """Build an operation-shaped ERROR result with score 0 and no PII."""
    common: dict[str, Any] = {
        "component": component,
        "status": AIStatus.ERROR,
        "score": 0.0,
        "provider_name": provider_name,
        "provider_version": provider_version,
        "duration_ms": duration_ms,
        "error_code": error_code,
    }
    if component is AIComponent.FACE_MATCH and operation == "extract_id_portrait":
        return PortraitExtractionResult(
            **common,
            indicators=indicators_for(PORTRAIT_INDICATOR_KEYS, passed=False, value=0.0),
            face_detected=False,
            face_count=0,
            detection_confidence=0.0,
        )
    factories: dict[AIComponent, Callable[[], AnyAiResult]] = {
        AIComponent.IMAGE_QUALITY: lambda: ImageQualityResult(
            **common,
            mode=ImageMode.DOCUMENT,
            indicators=indicators_for(DOCUMENT_QUALITY_KEYS, passed=False, value=0.0),
        ),
        AIComponent.OCR: lambda: OcrResult(
            **common,
            fields={key: OcrField(value="", confidence=0.0) for key in OCR_FIELD_KEYS},
        ),
        AIComponent.FORGERY: lambda: ForgeryResult(
            **common,
            indicators=indicators_for(FORGERY_INDICATOR_KEYS, passed=False, value=0.0),
        ),
        AIComponent.FACE_MATCH: lambda: FaceMatchResult(
            **common,
            indicators=indicators_for(FACE_MATCH_INDICATOR_KEYS, passed=False, value=0.0),
            similarity=0.0,
            source_face_detected=False,
            target_face_detected=False,
        ),
        AIComponent.LIVENESS: lambda: LivenessResult(
            **common,
            liveness_confidence=0.0,
            indicators=indicators_for(LIVENESS_ATTACK_KEYS, passed=False, value=1.0),
        ),
    }
    return factories[component]()
