"""Deterministic mock providers covering every branch required by later steps."""

from __future__ import annotations

import asyncio
from functools import lru_cache
from io import BytesIO
from typing import cast

from PIL import Image, ImageDraw

from app.ai.context import current_mock_context
from app.ai.results import (
    DOCUMENT_QUALITY_KEYS,
    FACE_MATCH_INDICATOR_KEYS,
    FORGERY_INDICATOR_KEYS,
    LIVENESS_ATTACK_KEYS,
    OCR_FIELD_KEYS,
    PORTRAIT_INDICATOR_KEYS,
    SELFIE_QUALITY_KEYS,
    AIComponent,
    FaceMatchResult,
    ForgeryResult,
    ImageMode,
    ImageQualityResult,
    Indicator,
    LivenessResult,
    OcrField,
    OcrResult,
    PortraitExtractionResult,
    error_result,
)
from app.ai.scenarios import MockScenario, parse_scenario
from app.core.config import get_settings
from app.core.enums import AIStatus

_PROVIDER_NAME = "mock"
_PROVIDER_VERSION = "1.0.0"

_DEFAULT_OCR_FIELDS = {
    "national_id": "10000000000000",
    "full_name": "Mock Applicant",
    "date_of_birth": "1990-01-01",
    "gender": "male",
    "address": "Cairo",
}


def _scenario() -> MockScenario:
    context = current_mock_context()
    if context is not None:
        return context.scenario
    return parse_scenario(get_settings().ai_default_mock_scenario)


async def _apply_controls() -> MockScenario:
    """Honour timeout/exception controls before the normal mock logic."""
    scenario = _scenario()
    if scenario is MockScenario.TIMEOUT:
        await asyncio.sleep(get_settings().ai_call_timeout_seconds + 0.05)
    if scenario is MockScenario.EXCEPTION:
        raise RuntimeError("deterministic mock provider exception")
    return scenario


_SELFIE_QUALITY_FAILURES: dict[MockScenario, str] = {
    MockScenario.SELFIE_NO_FACE: "face_presence",
    MockScenario.SELFIE_FACE_NOT_VISIBLE: "face_visibility",
    MockScenario.SELFIE_LOW_RESOLUTION: "resolution",
    MockScenario.SELFIE_POOR_LIGHTING: "lighting",
    MockScenario.SELFIE_BLURRY: "blur",
    MockScenario.SELFIE_FACE_NOT_CENTERED: "face_position",
}


def _quality(mode: ImageMode, scenario: MockScenario) -> ImageQualityResult:
    keys = DOCUMENT_QUALITY_KEYS if mode is ImageMode.DOCUMENT else SELFIE_QUALITY_KEYS
    values = dict.fromkeys(keys, 0.94)
    status = AIStatus.PASS
    if mode is ImageMode.SELFIE and scenario in _SELFIE_QUALITY_FAILURES:
        values[_SELFIE_QUALITY_FAILURES[scenario]] = 0.22
        status = AIStatus.FAIL
    elif scenario is MockScenario.SELFIE_QUALITY_BORDERLINE and mode is ImageMode.SELFIE:
        values = dict.fromkeys(keys, 0.72)
        status = AIStatus.REVIEW
    elif scenario is MockScenario.LOW_QUALITY:
        low_keys = ("blur", "resolution") if mode is ImageMode.DOCUMENT else ("blur", "lighting")
        values.update(dict.fromkeys(low_keys, 0.22))
        status = AIStatus.REVIEW
    return ImageQualityResult(
        component=AIComponent.IMAGE_QUALITY,
        mode=mode,
        status=status,
        score=round(sum(values.values()) / len(values), 4),
        indicators={
            key: Indicator(value=value, passed=value >= 0.7) for key, value in values.items()
        },
        provider_name=_PROVIDER_NAME,
        provider_version=_PROVIDER_VERSION,
        duration_ms=1.0,
    )


def _ocr(scenario: MockScenario) -> OcrResult:
    context = current_mock_context()
    source = dict(_DEFAULT_OCR_FIELDS)
    if context is not None and context.expected_fields is not None:
        source.update(dict(context.expected_fields))

    confidence = 0.98
    status = AIStatus.PASS
    score = 0.98
    if scenario is MockScenario.OCR_MISSING_FIELDS:
        source["date_of_birth"] = ""
        source["address"] = ""
        confidence = 0.0
        status = AIStatus.REVIEW
        score = 0.6
    elif scenario is MockScenario.OCR_LOW_CONFIDENCE:
        confidence = 0.35
        status = AIStatus.REVIEW
        score = 0.35
    elif scenario is MockScenario.OCR_MISMATCH:
        # Keep every extracted field structurally valid so the OCR gate passes;
        # only data_comparison should detect the difference from the case data.
        source = {
            "national_id": "29505011412371",
            "full_name": "Different Applicant",
            "date_of_birth": "1994-04-02",
            "gender": "female",
            "address": "99 Other Street, Alexandria",
        }
        status = AIStatus.PASS

    return OcrResult(
        component=AIComponent.OCR,
        status=status,
        score=score,
        fields={key: OcrField(value=source[key], confidence=confidence) for key in OCR_FIELD_KEYS},
        provider_name=_PROVIDER_NAME,
        provider_version=_PROVIDER_VERSION,
        duration_ms=1.0,
    )


def _forgery(scenario: MockScenario) -> ForgeryResult:
    risk = 0.04
    status = AIStatus.PASS
    if scenario is MockScenario.FORGERY_SUSPICIOUS:
        risk = 0.88
        status = AIStatus.FAIL
    values = {
        key: risk if key != "authenticity_indicators" else 1.0 - risk
        for key in FORGERY_INDICATOR_KEYS
    }
    passed = {key: value < 0.5 for key, value in values.items()}
    return ForgeryResult(
        component=AIComponent.FORGERY,
        status=status,
        score=round(risk, 4),
        indicators={
            key: Indicator(value=value, passed=passed[key]) for key, value in values.items()
        },
        provider_name=_PROVIDER_NAME,
        provider_version=_PROVIDER_VERSION,
        duration_ms=1.0,
    )


def _face_match(scenario: MockScenario) -> FaceMatchResult:
    similarity = 0.94
    status = AIStatus.PASS
    source_detected = True
    target_detected = True
    if scenario is MockScenario.FACE_AMBIGUOUS:
        similarity, status = 0.68, AIStatus.REVIEW
    elif scenario is MockScenario.FACE_LOW:
        similarity, status = 0.25, AIStatus.FAIL
    elif scenario is MockScenario.NO_FACE_FOUND:
        similarity, status = 0.0, AIStatus.FAIL
        source_detected = target_detected = False

    values = {
        "face_presence": 1.0 if source_detected else 0.0,
        "face_detection": 1.0 if target_detected else 0.0,
        "pose": 0.92 if target_detected else 0.0,
        "occlusion": 0.08 if target_detected else 1.0,
        "similarity": similarity,
    }
    return FaceMatchResult(
        component=AIComponent.FACE_MATCH,
        status=status,
        score=similarity,
        indicators={
            key: Indicator(value=values[key], passed=values[key] >= 0.8)
            for key in FACE_MATCH_INDICATOR_KEYS
        },
        similarity=similarity,
        source_face_detected=source_detected,
        target_face_detected=target_detected,
        provider_name=_PROVIDER_NAME,
        provider_version=_PROVIDER_VERSION,
        duration_ms=1.0,
    )


@lru_cache(maxsize=1)
def _mock_portrait_jpeg() -> bytes:
    """Return deterministic, metadata-free JPEG bytes for the mock crop."""
    image = Image.new("RGB", (96, 120), (238, 226, 208))
    draw = ImageDraw.Draw(image)
    draw.ellipse((22, 18, 74, 74), fill=(210, 174, 142))
    draw.rectangle((16, 80, 80, 120), fill=(48, 72, 112))
    buffer = BytesIO()
    image.save(buffer, format="JPEG", quality=90)
    return buffer.getvalue()


def _portrait(scenario: MockScenario) -> PortraitExtractionResult:
    face_count = 1
    confidence = 0.96
    status = AIStatus.PASS
    if scenario is MockScenario.PORTRAIT_MULTIPLE_FACES:
        face_count, confidence, status = 2, 0.91, AIStatus.REVIEW
    elif scenario is MockScenario.PORTRAIT_LOW_CONFIDENCE:
        confidence, status = 0.55, AIStatus.REVIEW
    elif scenario is MockScenario.NO_FACE_FOUND:
        face_count, confidence, status = 0, 0.0, AIStatus.FAIL

    single = face_count == 1 and status is AIStatus.PASS
    values = {
        "face_detection": 1.0 if single else 0.0,
        "face_count": 1.0 if single else 0.0,
        "detection_confidence": confidence,
    }
    return PortraitExtractionResult(
        component=AIComponent.FACE_MATCH,
        status=status,
        score=confidence,
        indicators={
            key: Indicator(value=values[key], passed=values[key] >= 0.8)
            for key in PORTRAIT_INDICATOR_KEYS
        },
        face_detected=single,
        face_count=face_count,
        detection_confidence=confidence,
        bounding_box=(0.18, 0.12, 0.82, 0.72) if single else None,
        portrait_jpeg=_mock_portrait_jpeg() if single else None,
        provider_name=_PROVIDER_NAME,
        provider_version=_PROVIDER_VERSION,
        duration_ms=1.0,
    )


def _liveness(scenario: MockScenario) -> LivenessResult:
    confidence = 0.95
    status = AIStatus.PASS
    if scenario is MockScenario.LIVENESS_BORDERLINE:
        confidence, status = 0.62, AIStatus.REVIEW
    elif scenario is MockScenario.LIVENESS_SUSPICIOUS:
        confidence, status = 0.15, AIStatus.FAIL
    values = {
        key: (1.0 - confidence if key != "unexpected_movement" else confidence)
        for key in LIVENESS_ATTACK_KEYS
    }
    return LivenessResult(
        component=AIComponent.LIVENESS,
        status=status,
        score=confidence,
        liveness_confidence=confidence,
        indicators={
            key: Indicator(value=value, passed=value < 0.5) for key, value in values.items()
        },
        provider_name=_PROVIDER_NAME,
        provider_version=_PROVIDER_VERSION,
        duration_ms=1.0,
    )


class MockAiProvider:
    """One provider implementing all five mock component interfaces."""

    provider_name = _PROVIDER_NAME
    provider_version = _PROVIDER_VERSION

    def warm_up(self) -> None:
        """No expensive state; kept to exercise the worker warm-up hook."""

    async def analyze_document(self, image: bytes) -> ImageQualityResult:
        scenario = await _apply_controls()
        if scenario is MockScenario.ERROR:
            return cast(
                "ImageQualityResult",
                error_result(
                    AIComponent.IMAGE_QUALITY,
                    provider_name=_PROVIDER_NAME,
                    provider_version=_PROVIDER_VERSION,
                    duration_ms=1.0,
                    error_code="MOCK_ERROR",
                ),
            )
        return _quality(ImageMode.DOCUMENT, scenario)

    async def analyze_selfie(self, image: bytes) -> ImageQualityResult:
        scenario = await _apply_controls()
        if scenario is MockScenario.ERROR:
            return cast(
                "ImageQualityResult",
                error_result(
                    AIComponent.IMAGE_QUALITY,
                    provider_name=_PROVIDER_NAME,
                    provider_version=_PROVIDER_VERSION,
                    duration_ms=1.0,
                    error_code="MOCK_ERROR",
                ),
            )
        return _quality(ImageMode.SELFIE, scenario)

    async def extract(self, image: bytes) -> OcrResult:
        scenario = await _apply_controls()
        if scenario is MockScenario.ERROR:
            return cast(
                "OcrResult",
                error_result(
                    AIComponent.OCR,
                    provider_name=_PROVIDER_NAME,
                    provider_version=_PROVIDER_VERSION,
                    duration_ms=1.0,
                    error_code="MOCK_ERROR",
                ),
            )
        return _ocr(scenario)

    async def detect(self, image: bytes) -> ForgeryResult:
        scenario = await _apply_controls()
        if scenario is MockScenario.ERROR:
            return cast(
                "ForgeryResult",
                error_result(
                    AIComponent.FORGERY,
                    provider_name=_PROVIDER_NAME,
                    provider_version=_PROVIDER_VERSION,
                    duration_ms=1.0,
                    error_code="MOCK_ERROR",
                ),
            )
        return _forgery(scenario)

    async def compare(self, id_image: bytes, selfie: bytes) -> FaceMatchResult:
        scenario = await _apply_controls()
        if scenario is MockScenario.ERROR:
            return cast(
                "FaceMatchResult",
                error_result(
                    AIComponent.FACE_MATCH,
                    provider_name=_PROVIDER_NAME,
                    provider_version=_PROVIDER_VERSION,
                    duration_ms=1.0,
                    error_code="MOCK_ERROR",
                ),
            )
        return _face_match(scenario)

    async def extract_id_portrait(self, id_image_bytes: bytes) -> PortraitExtractionResult:
        scenario = await _apply_controls()
        if scenario is MockScenario.ERROR:
            return cast(
                "PortraitExtractionResult",
                error_result(
                    AIComponent.FACE_MATCH,
                    provider_name=_PROVIDER_NAME,
                    provider_version=_PROVIDER_VERSION,
                    duration_ms=1.0,
                    error_code="MOCK_ERROR",
                    operation="extract_id_portrait",
                ),
            )
        return _portrait(scenario)

    async def analyze(self, selfie: bytes) -> LivenessResult:
        scenario = await _apply_controls()
        if scenario is MockScenario.ERROR:
            return cast(
                "LivenessResult",
                error_result(
                    AIComponent.LIVENESS,
                    provider_name=_PROVIDER_NAME,
                    provider_version=_PROVIDER_VERSION,
                    duration_ms=1.0,
                    error_code="MOCK_ERROR",
                ),
            )
        return _liveness(scenario)
