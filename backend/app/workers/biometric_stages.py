"""Ordered Step 8 biometric stages backed only by deterministic mock providers.

One encrypted selfie feeds both passive liveness and ID-portrait face matching.
Every stage stops at its first non-PASS outcome, writes only non-PII telemetry,
and uses the bank's own validated thresholds. AI ERROR/timeout results and
borderline/ambiguous outcomes always route to manual review, never to PASS.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, cast

from sqlalchemy import select

from app.ai.invoker import invoke_ai
from app.ai.registry import get_provider_registry
from app.ai.results import (
    SELFIE_QUALITY_KEYS,
    AIComponent,
    AiResult,
    AnyAiResult,
    FaceMatchResult,
    ImageQualityResult,
    Indicator,
    LivenessResult,
    error_result,
)
from app.core.enums import (
    AIStatus,
    DocumentKind,
    DocumentStatus,
    RetryStage,
    StageType,
)
from app.core.errors import AppError, ErrorCode
from app.modules.cases.models import CaseStatus, Document
from app.modules.scoring.defaults import validate_biometric_thresholds
from app.modules.scoring.models import BiometricThreshold
from app.workers.pipeline import (
    AI_PROCESSING_FAILURE,
    InfrastructureError,
    Stage,
    StageContext,
    StageOutcome,
    StageOutcomeKind,
)

_QUALITY_THRESHOLD_KEYS: dict[str, str] = {
    "face_visibility": "face_visibility_min",
    "resolution": "resolution_min",
    "lighting": "lighting_min",
    "blur": "blur_min",
    "face_position": "position_min",
    "face_presence": "presence_min",
}
_QUALITY_ERROR_CODES: dict[str, ErrorCode] = {
    "face_visibility": ErrorCode.SELFIE_FACE_NOT_VISIBLE,
    "resolution": ErrorCode.SELFIE_LOW_RESOLUTION,
    "lighting": ErrorCode.SELFIE_TOO_DARK,
    "blur": ErrorCode.SELFIE_BLURRY,
    "face_position": ErrorCode.SELFIE_FACE_OFF_CENTER,
    "face_presence": ErrorCode.SELFIE_NO_FACE,
}


async def _thresholds(context: StageContext) -> dict[str, float]:
    """Load one bank's validated thresholds; never fall back on bad config."""
    row = (
        await context.session.execute(
            select(BiometricThreshold).where(BiometricThreshold.bank_id == context.bank_id)
        )
    ).scalar_one_or_none()
    if row is None or not isinstance(row.thresholds, dict):
        raise AppError(
            ErrorCode.BIOMETRIC_THRESHOLDS_INVALID,
            "Biometric threshold configuration is invalid.",
            status_code=500,
            details={"reason": "missing", "bank_id": str(context.bank_id)},
        )
    return validate_biometric_thresholds(row.thresholds)


async def _active_document(context: StageContext, *, kind: DocumentKind) -> Document | None:
    result = await context.session.execute(
        select(Document)
        .where(
            Document.case_id == context.case.id,
            Document.kind == kind,
            Document.status == DocumentStatus.ACTIVE,
        )
        .order_by(Document.version.desc())
    )
    return result.scalars().first()


async def _document_bytes(context: StageContext, *, kind: DocumentKind) -> bytes:
    """Decrypt the newest active document; only bytes cross the provider line."""
    document = await _active_document(context, kind=kind)
    if document is None:
        raise InfrastructureError(f"active {kind.value} document is missing")
    if context.store is None:
        raise InfrastructureError("encrypted document store is unavailable")
    try:
        return await context.store.read(document.storage_key, document.key_version)
    except Exception as exc:
        raise InfrastructureError(f"{kind.value} could not be decrypted") from exc


async def _call_provider(
    context: StageContext,
    *,
    component: AIComponent,
    operation: str,
    images: tuple[bytes, ...],
) -> AnyAiResult:
    registry = get_provider_registry()
    return await invoke_ai(
        component,
        registry.method(component, operation),
        *images,
        case_id=context.case.id,
    )


def _pipeline_result(component: AIComponent | None, *, status: AIStatus, score: float) -> AiResult:
    """Build a PII-free result for the deterministic final stage."""
    return AiResult(
        component=component or AIComponent.FACE_MATCH,
        status=status,
        score=score,
        indicators={},
        provider_name="pipeline",
        provider_version="1.0.0",
        duration_ms=0.0,
    )


def _processing_failure(component: AIComponent, stage: StageType) -> StageOutcome:
    """Every provider ERROR/timeout becomes manual review, never a PASS."""
    return StageOutcome(
        kind=StageOutcomeKind.MANUAL_REVIEW,
        result=error_result(
            component,
            provider_name="pipeline",
            provider_version="1.0.0",
            duration_ms=0.0,
            error_code=AI_PROCESSING_FAILURE,
        ),
        error_codes=(AI_PROCESSING_FAILURE,),
        reason_code=f"{stage.value}:{AI_PROCESSING_FAILURE}",
        consume_retry=False,
    )


def _indicator_value(indicator: Any) -> float:
    if isinstance(indicator, Indicator):
        return indicator.value
    return float(indicator)


async def selfie_quality_stage(context: StageContext) -> StageOutcome:
    """Gate the selfie on per-bank quality indicators and overall confidence."""
    component = AIComponent.IMAGE_QUALITY
    image = await _document_bytes(context, kind=DocumentKind.SELFIE)
    result = await _call_provider(
        context, component=component, operation="analyze_selfie", images=(image,)
    )
    if result.status is AIStatus.ERROR:
        return _processing_failure(component, StageType.SELFIE_QUALITY)
    quality = cast("ImageQualityResult", result)

    thresholds = await _thresholds(context)
    codes: list[str] = []
    for key in SELFIE_QUALITY_KEYS:
        indicator = quality.indicators[key]
        value = _indicator_value(indicator)
        if value < thresholds[_QUALITY_THRESHOLD_KEYS[key]] or not indicator.passed:
            codes.append(_QUALITY_ERROR_CODES[key].value)
    if codes:
        return StageOutcome(
            kind=StageOutcomeKind.RETRY_REQUIRED,
            result=result,
            error_codes=tuple(dict.fromkeys(codes)),
            reason_code="SELFIE_QUALITY_INSUFFICIENT",
        )
    if result.status is not AIStatus.PASS or quality.score < thresholds["selfie_quality_min_score"]:
        # A borderline-but-usable image needs a human, not another auto attempt.
        return StageOutcome(
            kind=StageOutcomeKind.MANUAL_REVIEW,
            result=result,
            error_codes=(ErrorCode.SELFIE_QUALITY_INSUFFICIENT.value,),
            reason_code="SELFIE_QUALITY_INSUFFICIENT",
            consume_retry=False,
        )
    return StageOutcome(kind=StageOutcomeKind.PASSED, result=result)


async def liveness_stage(context: StageContext) -> StageOutcome:
    """Pass only confident liveness; clearly suspicious goes to human review.

    A borderline result is uncertain rather than suspicious: the applicant may
    retry with a new selfie, consuming the shared ``liveness_face_match``
    counter. A provider ERROR is handled before thresholds are read.
    """
    component = AIComponent.LIVENESS
    image = await _document_bytes(context, kind=DocumentKind.SELFIE)
    result = await _call_provider(
        context, component=component, operation="analyze", images=(image,)
    )
    if result.status is AIStatus.ERROR:
        return _processing_failure(component, StageType.LIVENESS)
    liveness = cast("LivenessResult", result)
    thresholds = await _thresholds(context)
    confidence = liveness.liveness_confidence

    if result.status is AIStatus.PASS and confidence >= thresholds["liveness_pass_min"]:
        return StageOutcome(kind=StageOutcomeKind.PASSED, result=result)
    if result.status is AIStatus.FAIL or confidence <= thresholds["liveness_suspicious_max"]:
        return StageOutcome(
            kind=StageOutcomeKind.MANUAL_REVIEW,
            result=result,
            error_codes=(ErrorCode.LIVENESS_SUSPECTED.value,),
            reason_code="LIVENESS_SUSPECTED",
            consume_retry=False,
        )
    return StageOutcome(
        kind=StageOutcomeKind.RETRY_REQUIRED,
        result=result,
        error_codes=(ErrorCode.LIVENESS_UNCERTAIN.value,),
        reason_code="LIVENESS_UNCERTAIN",
    )


async def face_match_stage(context: StageContext) -> StageOutcome:
    """Compare the encrypted selfie with the encrypted ID portrait."""
    component = AIComponent.FACE_MATCH
    portrait = await _document_bytes(context, kind=DocumentKind.ID_PORTRAIT)
    selfie = await _document_bytes(context, kind=DocumentKind.SELFIE)
    result = await _call_provider(
        context, component=component, operation="compare", images=(portrait, selfie)
    )
    if result.status is AIStatus.ERROR:
        return _processing_failure(component, StageType.FACE_MATCH)
    match = cast("FaceMatchResult", result)
    thresholds = await _thresholds(context)

    if not match.source_face_detected or not match.target_face_detected:
        return StageOutcome(
            kind=StageOutcomeKind.RETRY_REQUIRED,
            result=result,
            error_codes=(ErrorCode.FACE_NOT_DETECTED.value,),
            reason_code="FACE_NOT_DETECTED",
        )
    if result.status is AIStatus.PASS and match.similarity >= thresholds["face_match_match_min"]:
        return StageOutcome(kind=StageOutcomeKind.PASSED, result=result)
    if result.status is AIStatus.FAIL or match.similarity < thresholds["face_match_ambiguous_min"]:
        return StageOutcome(
            kind=StageOutcomeKind.RETRY_REQUIRED,
            result=result,
            error_codes=(ErrorCode.FACE_MISMATCH.value,),
            reason_code="FACE_MISMATCH",
        )
    return StageOutcome(
        kind=StageOutcomeKind.MANUAL_REVIEW,
        result=result,
        error_codes=(ErrorCode.FACE_MATCH_AMBIGUOUS.value,),
        reason_code="FACE_MATCH_AMBIGUOUS",
        consume_retry=False,
    )


async def biometric_result_stage(context: StageContext) -> StageOutcome:
    """Final gate: commit the biometric pass and hand off to the next step."""
    del context
    return StageOutcome(
        kind=StageOutcomeKind.PASSED,
        result=_pipeline_result(None, status=AIStatus.PASS, score=1.0),
    )


def _stage(
    *,
    name: StageType,
    component: AIComponent | None,
    run: Callable[[StageContext], Awaitable[StageOutcome]],
    retry_stage: RetryStage,
    passed_status: CaseStatus | None = None,
) -> Stage:
    return Stage(
        name=name,
        component=component,
        allowed_entry_status=CaseStatus.BIOMETRIC_VERIFICATION_IN_PROGRESS,
        run=run,
        passed_status=passed_status,
        retry_status=CaseStatus.RESUBMISSION_REQUIRED,
        retry_stage=retry_stage,
        # Only exhausted retries reject directly; every other non-clean
        # outcome is routed by the stage to manual review.
        rejected_status=CaseStatus.REJECTED,
        biometric_stage=True,
    )


# Order is contractual: the first non-PASSED stage stops the pipeline. A new
# selfie starts again at ``selfie_quality`` because no start stage is passed.
BIOMETRIC_VERIFICATION_STAGES: tuple[Stage, ...] = (
    _stage(
        name=StageType.SELFIE_QUALITY,
        component=AIComponent.IMAGE_QUALITY,
        run=selfie_quality_stage,
        retry_stage=RetryStage.SELFIE_QUALITY,
    ),
    _stage(
        name=StageType.LIVENESS,
        component=AIComponent.LIVENESS,
        run=liveness_stage,
        retry_stage=RetryStage.LIVENESS_FACE_MATCH,
    ),
    _stage(
        name=StageType.FACE_MATCH,
        component=AIComponent.FACE_MATCH,
        run=face_match_stage,
        retry_stage=RetryStage.LIVENESS_FACE_MATCH,
    ),
    _stage(
        name=StageType.BIOMETRIC_RESULT,
        component=None,
        run=biometric_result_stage,
        retry_stage=RetryStage.LIVENESS_FACE_MATCH,
        passed_status=CaseStatus.BIOMETRIC_VERIFICATION_PASSED,
    ),
)
