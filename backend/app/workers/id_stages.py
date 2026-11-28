"""Ordered Step 7 ID-verification stages backed only by mock AI providers.

Every stage returns telemetry-only results. OCR field values are persisted to
the encrypted ``VerificationCase.ocr_data`` column; the portrait crop is
written through :class:`EncryptedFileStore` as an ``ID_PORTRAIT`` document.
Neither OCR values, image bytes nor storage keys enter stage indicators, audit
metadata, progress fields or logs.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import select

from app.ai.invoker import invoke_ai
from app.ai.registry import get_provider_registry
from app.ai.results import (
    OCR_FIELD_KEYS,
    AIComponent,
    AiResult,
    AnyAiResult,
    ForgeryResult,
    ImageQualityResult,
    Indicator,
    OcrResult,
    PortraitExtractionResult,
)
from app.core.config import get_settings
from app.core.enums import (
    AIStatus,
    DocumentKind,
    DocumentStatus,
    RetryStage,
    StageType,
)
from app.core.errors import ErrorCode
from app.core.national_id import NationalIdIssue, normalize_digits, parse_national_id
from app.modules.cases.models import CaseStatus, Document
from app.modules.cases.service import register_failure
from app.modules.client.validation import normalize_name
from app.modules.scoring.defaults import DEFAULT_ID_VERIFICATION_THRESHOLDS
from app.modules.scoring.models import ScoringConfig
from app.workers.pipeline import (
    AI_PROCESSING_FAILURE,
    InfrastructureError,
    Stage,
    StageContext,
    StageOutcome,
    StageOutcomeKind,
)

_QUALITY_THRESHOLD_KEYS: dict[str, str] = {
    "blur": "image_blur_min",
    "resolution": "image_resolution_min",
    "brightness": "image_brightness_min",
    "contrast": "image_contrast_min",
    "document_visibility": "document_visibility_min",
    "document_completeness": "document_completeness_min",
}
_QUALITY_ERROR_CODES: dict[str, ErrorCode] = {
    "blur": ErrorCode.IMAGE_BLURRY,
    "resolution": ErrorCode.LOW_RESOLUTION,
    "brightness": ErrorCode.IMAGE_TOO_DARK,
    "contrast": ErrorCode.IMAGE_TOO_DARK,
    "document_visibility": ErrorCode.DOCUMENT_NOT_VISIBLE,
    "document_completeness": ErrorCode.DOCUMENT_INCOMPLETE,
}
_PORTRAIT_OPERATION = "extract_id_portrait"
log = logging.getLogger(__name__)


async def _thresholds(context: StageContext) -> dict[str, float]:
    """Read the bank's ID gates, falling back to shipped defaults per key."""
    values = dict(DEFAULT_ID_VERIFICATION_THRESHOLDS)
    config = (
        await context.session.execute(
            select(ScoringConfig).where(ScoringConfig.bank_id == context.bank_id)
        )
    ).scalar_one_or_none()
    if config is not None and isinstance(config.id_thresholds, dict):
        for key in values:
            candidate = config.id_thresholds.get(key)
            if isinstance(candidate, (int, float)) and not isinstance(candidate, bool):
                values[key] = float(candidate)
    return values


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


async def _id_image_bytes(context: StageContext) -> bytes:
    """Load and decrypt the active ID front through the injected store."""
    document = await _active_document(context, kind=DocumentKind.ID_FRONT)
    if document is None:
        raise InfrastructureError("active ID document is missing")
    if context.store is None:
        raise InfrastructureError("encrypted document store is unavailable")
    try:
        return await context.store.read(document.storage_key, document.key_version)
    except Exception as exc:
        raise InfrastructureError("ID document could not be decrypted") from exc


async def _call_provider(
    context: StageContext,
    *,
    component: AIComponent,
    operation: str,
    image: bytes,
) -> AnyAiResult:
    registry = get_provider_registry()
    return await invoke_ai(
        component,
        registry.method(component, operation),
        image,
        case_id=context.case.id,
        operation=operation if operation == _PORTRAIT_OPERATION else None,
    )


def _pipeline_result(
    component: AIComponent | None,
    *,
    status: AIStatus,
    score: float,
    error_code: str | None = None,
) -> AiResult:
    """Build a PII-free result for deterministic (non-provider) stages."""
    return AiResult(
        component=component or AIComponent.FACE_MATCH,
        status=status,
        score=score,
        indicators={},
        provider_name="pipeline",
        provider_version="1.0.0",
        duration_ms=0.0,
        error_code=error_code,
    )


def _indicator_value(indicator: Any) -> float:
    """Return an indicator's numeric value without leaking its other fields."""
    if isinstance(indicator, Indicator):
        return indicator.value
    return float(indicator)


def _processing_failure(component: AIComponent | None, stage: StageType) -> StageOutcome:
    """Map an AI ERROR payload to the mid-verification fail-safe."""
    return StageOutcome(
        kind=StageOutcomeKind.MANUAL_REVIEW,
        result=_pipeline_result(
            component,
            status=AIStatus.ERROR,
            score=0.0,
            error_code=AI_PROCESSING_FAILURE,
        ),
        error_codes=(AI_PROCESSING_FAILURE,),
        reason_code=f"{stage.value}:{AI_PROCESSING_FAILURE}",
        consume_retry=False,
    )


async def image_quality_stage(context: StageContext) -> StageOutcome:
    """Gate the ID image on per-bank quality thresholds."""
    component = AIComponent.IMAGE_QUALITY
    image = await _id_image_bytes(context)
    result = await _call_provider(
        context, component=component, operation="analyze_document", image=image
    )
    if result.status is AIStatus.ERROR:
        return _processing_failure(component, StageType.IMAGE_QUALITY)
    quality = cast("ImageQualityResult", result)

    thresholds = await _thresholds(context)
    codes: list[str] = []
    for key, indicator in quality.indicators.items():
        threshold_key = _QUALITY_THRESHOLD_KEYS.get(key)
        if threshold_key is None:
            continue
        value = _indicator_value(indicator)
        if value < thresholds[threshold_key] or not getattr(indicator, "passed", True):
            codes.append(_QUALITY_ERROR_CODES[key].value)
    if result.status is not AIStatus.PASS and not codes:
        codes.append(ErrorCode.LOW_RESOLUTION.value)

    if codes:
        return StageOutcome(
            kind=StageOutcomeKind.RETRY_REQUIRED,
            result=result,
            error_codes=tuple(dict.fromkeys(codes)),
            reason_code="IMAGE_QUALITY_INSUFFICIENT",
        )
    return StageOutcome(kind=StageOutcomeKind.PASSED, result=result)


async def ocr_extraction_stage(context: StageContext) -> StageOutcome:
    """Extract structured ID fields and persist an encrypted snapshot."""
    component = AIComponent.OCR
    image = await _id_image_bytes(context)
    result = await _call_provider(context, component=component, operation="extract", image=image)
    if result.status is AIStatus.ERROR:
        return _processing_failure(component, StageType.OCR_EXTRACTION)
    ocr = cast("OcrResult", result)

    thresholds = await _thresholds(context)
    codes: list[str] = []
    if ocr.status is not AIStatus.PASS:
        codes.append(ErrorCode.OCR_INSUFFICIENT.value)
    for field in OCR_FIELD_KEYS:
        extracted = ocr.fields[field]
        value = extracted.value.strip()
        if not value:
            codes.append(f"{ErrorCode.OCR_FIELD_MISSING.value}:{field}")
        elif field == "national_id" and isinstance(parse_national_id(value), NationalIdIssue):
            codes.append(ErrorCode.OCR_NATIONAL_ID_INVALID.value)
        if (
            extracted.confidence < thresholds["ocr_min_confidence"]
            and ErrorCode.OCR_INSUFFICIENT.value not in codes
        ):
            codes.append(ErrorCode.OCR_INSUFFICIENT.value)

    if codes:
        return StageOutcome(
            kind=StageOutcomeKind.RETRY_REQUIRED,
            result=result,
            error_codes=tuple(dict.fromkeys(codes)),
            reason_code="OCR_INSUFFICIENT",
        )

    snapshot: dict[str, str] = {field: ocr.fields[field].value for field in OCR_FIELD_KEYS}
    context.case.ocr_data = snapshot
    context.state["ocr_snapshot"] = snapshot
    await context.session.flush()
    return StageOutcome(kind=StageOutcomeKind.PASSED, result=result)


def _normalise(field: str, value: Any) -> str:
    text = "" if value is None else str(value)
    if field in {"national_id", "date_of_birth"}:
        return normalize_digits(text)
    if field == "full_name":
        return normalize_name(text)
    if field == "gender":
        return text.lower()
    return " ".join(text.split())


async def data_comparison_stage(context: StageContext) -> StageOutcome:
    """Compare encrypted OCR values with entered data without exposing either."""
    snapshot = context.state.get("ocr_snapshot")
    if not isinstance(snapshot, dict):
        snapshot = context.case.ocr_data
    if not isinstance(snapshot, dict):
        return _processing_failure(AIComponent.OCR, StageType.DATA_COMPARISON)

    expected: dict[str, str] = {
        "national_id": context.case.national_id,
        "full_name": context.case.full_name,
        "date_of_birth": context.case.date_of_birth,
        "gender": context.case.gender.value,
        "address": context.case.address,
    }
    mismatched = [
        field
        for field in OCR_FIELD_KEYS
        if _normalise(field, snapshot.get(field)) != _normalise(field, expected[field])
    ]
    if not mismatched:
        return StageOutcome(
            kind=StageOutcomeKind.PASSED,
            result=_pipeline_result(AIComponent.OCR, status=AIStatus.PASS, score=1.0),
        )

    context.state["mismatched_fields"] = mismatched
    exhausted = await register_failure(context.session, context.case, RetryStage.DATA_CORRECTION)
    code = ErrorCode.DATA_MISMATCH_PERSISTENT if exhausted else ErrorCode.DATA_MISMATCH
    kind = StageOutcomeKind.MANUAL_REVIEW if exhausted else StageOutcomeKind.RETRY_REQUIRED
    return StageOutcome(
        kind=kind,
        result=_pipeline_result(
            AIComponent.OCR,
            status=AIStatus.FAIL,
            score=0.0,
        ),
        error_codes=(code.value,),
        reason_code="DATA_MISMATCH",
        # register_failure above is the single owner of this counter.
        consume_retry=False,
    )


async def forgery_detection_stage(context: StageContext) -> StageOutcome:
    """Gate on document tampering risk without retaining raw indicators."""
    component = AIComponent.FORGERY
    image = await _id_image_bytes(context)
    result = await _call_provider(context, component=component, operation="detect", image=image)
    if result.status is AIStatus.ERROR:
        return _processing_failure(component, StageType.FORGERY_DETECTION)
    forgery = cast("ForgeryResult", result)

    thresholds = await _thresholds(context)
    max_risk = thresholds["forgery_risk_max"]
    suspicious = forgery.status is not AIStatus.PASS
    for key, indicator in forgery.indicators.items():
        value = _indicator_value(indicator)
        if key == "authenticity_indicators":
            if value < 1.0 - max_risk:
                suspicious = True
        elif value > max_risk:
            suspicious = True
    if suspicious:
        return StageOutcome(
            kind=StageOutcomeKind.RETRY_REQUIRED,
            result=result,
            error_codes=(ErrorCode.FORGERY_SUSPECTED.value,),
            reason_code="FORGERY_SUSPECTED",
        )
    return StageOutcome(kind=StageOutcomeKind.PASSED, result=result)


async def _store_portrait(context: StageContext, result: PortraitExtractionResult) -> None:
    """Encrypt one portrait crop and supersede any previous active crop."""
    if context.store is None:
        raise InfrastructureError("encrypted document store is unavailable")
    payload = result.portrait_jpeg
    if payload is None:
        raise InfrastructureError("portrait result has no crop")

    previous = await _active_document(context, kind=DocumentKind.ID_PORTRAIT)
    # A failed flush expires the ORM instance; keep the identifier before the
    # try block so the exception log cannot trigger a second database query.
    case_id = str(context.case.id)
    stored_key: str | None = None
    try:
        written = await context.store.write(context.case.bank_id, context.case.id, payload)
        stored_key = written.storage_key
        document = Document(
            bank_id=context.case.bank_id,
            case_id=context.case.id,
            kind=DocumentKind.ID_PORTRAIT,
            version=1,
            attempt_number=context.attempt_number,
            storage_key=written.storage_key,
            key_version=written.key_version,
            content_type="image/jpeg",
            # The mock crop is a fixed JPEG payload with no reported pixel
            # dimensions; set the NOT NULL columns explicitly because the
            # migrated PostgreSQL table has no server default for them.
            width=0,
            height=0,
            size_bytes=len(payload),
            checksum_sha256=hashlib.sha256(payload).hexdigest(),
            status=DocumentStatus.ACTIVE,
            delete_after=datetime.now(UTC) + timedelta(days=get_settings().document_retention_days),
        )
        context.session.add(document)
        await context.session.flush()
        if previous is not None:
            previous.status = DocumentStatus.SUPERSEDED
            await context.session.flush()
    except Exception as exc:
        log.exception(
            "id.portrait_persist_failed",
            extra={"case_id": case_id, "stage": StageType.PORTRAIT_EXTRACTION.value},
        )
        if stored_key is not None:
            await context.store.delete(stored_key)
        raise InfrastructureError("portrait could not be persisted") from exc


async def portrait_extraction_stage(context: StageContext) -> StageOutcome:
    """Extract one face from the ID and store the crop encrypted at rest."""
    component = AIComponent.FACE_MATCH
    image = await _id_image_bytes(context)
    result = await _call_provider(
        context, component=component, operation=_PORTRAIT_OPERATION, image=image
    )
    if result.status is AIStatus.ERROR:
        return _processing_failure(component, StageType.PORTRAIT_EXTRACTION)
    if not isinstance(result, PortraitExtractionResult):
        return _processing_failure(component, StageType.PORTRAIT_EXTRACTION)

    thresholds = await _thresholds(context)
    usable = (
        result.status is AIStatus.PASS
        and result.face_detected
        and result.face_count == 1
        and result.detection_confidence >= thresholds["portrait_detection_min_confidence"]
        and result.portrait_jpeg is not None
    )
    if not usable:
        return StageOutcome(
            kind=StageOutcomeKind.RETRY_REQUIRED,
            result=result,
            error_codes=(ErrorCode.ID_PORTRAIT_NOT_FOUND.value,),
            reason_code="ID_PORTRAIT_NOT_FOUND",
        )

    await _store_portrait(context, result)
    return StageOutcome(kind=StageOutcomeKind.PASSED, result=result)


async def id_result_stage(context: StageContext) -> StageOutcome:
    """Final no-op gate that commits the ID verification pass verdict."""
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
) -> Stage:
    return Stage(
        name=name,
        component=component,
        allowed_entry_status=CaseStatus.ID_VERIFICATION_IN_PROGRESS,
        run=run,
        passed_status=None,
        retry_status=CaseStatus.RESUBMISSION_REQUIRED,
        retry_stage=retry_stage,
        # A failed ID gate never auto-rejects; it fails safe to manual review.
        rejected_status=CaseStatus.PENDING_MANUAL_REVIEW,
        id_stage=True,
    )


# The order is contractual: stop at the first non-PASSED stage.
ID_VERIFICATION_STAGES: tuple[Stage, ...] = (
    _stage(
        name=StageType.IMAGE_QUALITY,
        component=AIComponent.IMAGE_QUALITY,
        run=image_quality_stage,
        retry_stage=RetryStage.IMAGE_QUALITY,
    ),
    _stage(
        name=StageType.OCR_EXTRACTION,
        component=AIComponent.OCR,
        run=ocr_extraction_stage,
        retry_stage=RetryStage.OCR,
    ),
    _stage(
        name=StageType.DATA_COMPARISON,
        component=AIComponent.OCR,
        run=data_comparison_stage,
        retry_stage=RetryStage.DATA_CORRECTION,
    ),
    _stage(
        name=StageType.FORGERY_DETECTION,
        component=AIComponent.FORGERY,
        run=forgery_detection_stage,
        retry_stage=RetryStage.IMAGE_QUALITY,
    ),
    _stage(
        name=StageType.PORTRAIT_EXTRACTION,
        component=AIComponent.FACE_MATCH,
        run=portrait_extraction_stage,
        retry_stage=RetryStage.IMAGE_QUALITY,
    ),
    Stage(
        name=StageType.ID_RESULT,
        component=None,
        allowed_entry_status=CaseStatus.ID_VERIFICATION_IN_PROGRESS,
        run=id_result_stage,
        passed_status=CaseStatus.ID_VERIFICATION_PASSED,
        retry_status=CaseStatus.RESUBMISSION_REQUIRED,
        retry_stage=RetryStage.FILE_UPLOAD,
        rejected_status=CaseStatus.PENDING_MANUAL_REVIEW,
        id_stage=True,
    ),
)
