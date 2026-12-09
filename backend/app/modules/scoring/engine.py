"""Pure, deterministic Step 10 scoring and decision rules.

This module performs no I/O and never sees a case object, PII or a provider
payload. The caller adapts persisted, PII-free stage telemetry into
:class:`Evidence`; the engine returns only fixed component keys, numeric
scores, stable reason codes and fixed risk-indicator labels.

Rule order is deliberately stable: hard gates -> incomplete evidence -> component
floors -> risk indicators -> low overall score -> verified. A score never
rejects an applicant; every non-verified rule routes to manual review.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.core.enums import AIStatus, DecisionOutcome, StageType
from app.core.errors import AppError, ErrorCode
from app.modules.cases.models import BlacklistStatus, GovernmentStatus
from app.modules.scoring.defaults import DEFAULT_RISK_INDICATOR_ACTIONS

ENGINE_VERSION = "1.0"

COMPONENTS: tuple[str, ...] = (
    "image_quality",
    "ocr_confidence",
    "data_consistency",
    "forgery_authenticity",
    "liveness",
    "face_match",
)

_COMPONENT_STAGES: dict[str, tuple[StageType, ...]] = {
    "image_quality": (StageType.IMAGE_QUALITY, StageType.SELFIE_QUALITY),
    "ocr_confidence": (StageType.OCR_EXTRACTION, StageType.OCR),
    "data_consistency": (StageType.DATA_COMPARISON, StageType.DATA_MATCH),
    "forgery_authenticity": (StageType.FORGERY_DETECTION, StageType.FORGERY),
    "liveness": (StageType.LIVENESS,),
    "face_match": (StageType.FACE_MATCH,),
}

# Public view for the task adapter. Only these persisted stage rows are allowed
# to become scoring evidence.
COMPONENT_STAGES: Mapping[str, tuple[StageType, ...]] = _COMPONENT_STAGES
COMPONENT_STAGE_TYPES: frozenset[StageType] = frozenset(
    stage for stages in _COMPONENT_STAGES.values() for stage in stages
)
_FORGERY_RISK_KEYS = ("tampering", "altered_text_or_fields", "suspicious_editing")
_LIVENESS_RISK_KEYS = ("spoof_attempt", "screen_replay", "mask")
_FACE_MATCH_SAFETY_KEYS = ("face_presence", "face_detection", "pose")


@dataclass(frozen=True)
class StageEvidence:
    """PII-free telemetry adapted from one persisted stage result."""

    stage: StageType
    score: float
    status: AIStatus
    indicators: Mapping[str, Any]


@dataclass(frozen=True)
class Evidence:
    """Everything the engine may inspect for one case."""

    blacklist_status: str
    government_status: str
    stages: Mapping[StageType, StageEvidence]


@dataclass(frozen=True)
class ScoringConfig:
    """Validated, normalised configuration for one bank."""

    weights: dict[str, float]
    approval_threshold: float
    component_floors: dict[str, float]
    risk_indicator_actions: dict[str, str]


@dataclass(frozen=True)
class Evaluation:
    """A complete, client-independent evaluation result."""

    outcome: DecisionOutcome
    overall_score: float
    component_scores: dict[str, float]
    normalized_weights: dict[str, float]
    thresholds: dict[str, Any]
    reason_codes: tuple[str, ...]
    risk_indicators: tuple[str, ...]


def _number(value: Any, key: str, *, reason: str) -> float:
    """Return a bounded number or fail with the stable configuration error."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AppError(
            ErrorCode.SCORING_CONFIG_INVALID,
            "Scoring configuration is invalid.",
            status_code=500,
            details={"reason": reason, "key": key},
        )
    result = float(value)
    if not 0.0 <= result <= 1.0:
        raise AppError(
            ErrorCode.SCORING_CONFIG_INVALID,
            "Scoring configuration is invalid.",
            status_code=500,
            details={"reason": "out_of_range", "key": key},
        )
    return result


def validate_scoring_config(
    weights: Mapping[str, Any],
    approval_threshold: Any,
    decision_thresholds: Mapping[str, Any],
) -> ScoringConfig:
    """Validate bank config and normalise weights to exactly 1.0.

    Normalisation (rather than requiring an exact 1.0 sum) is a deliberate Step
    10 decision: a bank can change relative priorities without invalidating the
    engine. Missing, negative or all-zero weights still fail closed.
    """
    invalid = "Scoring configuration is invalid."
    if set(weights) != set(COMPONENTS):
        raise AppError(
            ErrorCode.SCORING_CONFIG_INVALID,
            invalid,
            status_code=500,
            details={"reason": "unexpected_weights"},
        )
    checked = {key: _number(weights[key], key, reason="non_numeric") for key in COMPONENTS}
    total = sum(checked.values())
    if total <= 0.0:
        raise AppError(
            ErrorCode.SCORING_CONFIG_INVALID,
            invalid,
            status_code=500,
            details={"reason": "zero_total_weight"},
        )
    normalized = {key: round(value / total, 6) for key, value in checked.items()}
    # Rounding six components can leave a residual around 1e-6. Assign it to
    # the last component so snapshots always sum to exactly 1.0.
    normalized[COMPONENTS[-1]] = round(1.0 - sum(normalized[key] for key in COMPONENTS[:-1]), 6)

    threshold = _number(approval_threshold, "approval_threshold", reason="non_numeric")

    floors_raw = decision_thresholds.get("component_floors")
    allowed_threshold_keys = {"component_floors", "risk_indicator_actions"}
    if set(decision_thresholds) - allowed_threshold_keys or not isinstance(floors_raw, Mapping):
        raise AppError(
            ErrorCode.SCORING_CONFIG_INVALID,
            invalid,
            status_code=500,
            details={"reason": "unexpected_decision_thresholds"},
        )
    if set(floors_raw) != set(COMPONENTS):
        raise AppError(
            ErrorCode.SCORING_CONFIG_INVALID,
            invalid,
            status_code=500,
            details={"reason": "unexpected_component_floors"},
        )
    floors = {key: _number(floors_raw[key], key, reason="non_numeric_floor") for key in COMPONENTS}
    actions_raw = decision_thresholds.get("risk_indicator_actions", DEFAULT_RISK_INDICATOR_ACTIONS)
    if not isinstance(actions_raw, Mapping) or set(actions_raw) != set(
        DEFAULT_RISK_INDICATOR_ACTIONS
    ):
        raise AppError(
            ErrorCode.SCORING_CONFIG_INVALID,
            invalid,
            status_code=500,
            details={"reason": "unexpected_risk_indicator_actions"},
        )
    if any(
        not isinstance(value, str) or value not in {"manual_review", "reject"}
        for value in actions_raw.values()
    ):
        raise AppError(
            ErrorCode.SCORING_CONFIG_INVALID,
            invalid,
            status_code=500,
            details={"reason": "invalid_risk_indicator_action"},
        )
    return ScoringConfig(
        weights=normalized,
        approval_threshold=threshold,
        component_floors=floors,
        risk_indicator_actions=dict(actions_raw),
    )


def _indicator_number(value: Any) -> float | None:
    """Return a numeric indicator value from either an Indicator or raw JSON."""
    if isinstance(value, Mapping):
        value = value.get("value")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _component_value(component: str, stage: StageEvidence) -> float:
    """Convert one passing stage score into a higher-is-better component score."""
    if stage.indicators.get("manually_passed") is True:
        return 1.0
    if component == "forgery_authenticity":
        authenticity = _indicator_number(stage.indicators.get("authenticity_indicators"))
        return authenticity if authenticity is not None else round(1.0 - stage.score, 6)
    return stage.score


def _component_scores(evidence: Evidence) -> dict[str, float]:
    """Average the passing stage scores that back each scoring component."""
    scores: dict[str, float] = {}
    for component, stages in _COMPONENT_STAGES.items():
        values = [
            _component_value(component, row)
            for stage in stages
            if (row := evidence.stages.get(stage)) is not None and row.status is AIStatus.PASS
        ]
        if values:
            scores[component] = round(sum(values) / len(values), 6)
    return scores


def _flagged(stage: StageEvidence, key: str) -> bool:
    """Whether a fixed telemetry key carries an explicit failure flag."""
    indicator = stage.indicators.get(key)
    return isinstance(indicator, Mapping) and indicator.get("passed") is False


def _risk_indicators(evidence: Evidence, scores: Mapping[str, float]) -> tuple[str, ...]:
    """Detect residual risk that an aggregate score can hide."""
    risks: list[str] = []
    if any(
        _flagged(row, key)
        for stage in _COMPONENT_STAGES["image_quality"]
        if (row := evidence.stages.get(stage)) is not None and row.status is AIStatus.PASS
        for key in row.indicators
    ):
        risks.append("image_quality_risk")
    forgery = evidence.stages.get(StageType.FORGERY_DETECTION) or evidence.stages.get(
        StageType.FORGERY
    )
    if forgery is not None and forgery.status is AIStatus.PASS:
        elevated = [
            key
            for key in _FORGERY_RISK_KEYS
            if (_indicator_number(forgery.indicators.get(key)) or 0.0) > 0.5
            or _flagged(forgery, key)
        ]
        if elevated or scores.get("forgery_authenticity", 1.0) < 0.5:
            risks.append("forgery_risk")
    liveness = evidence.stages.get(StageType.LIVENESS)
    if (
        liveness is not None
        and liveness.status is AIStatus.PASS
        and (
            any(_flagged(liveness, key) for key in _LIVENESS_RISK_KEYS)
            or scores.get("liveness", 1.0) < 0.8
        )
    ):
        risks.append("liveness_risk")
    face = evidence.stages.get(StageType.FACE_MATCH)
    if (
        face is not None
        and face.status is AIStatus.PASS
        and (
            any(_flagged(face, key) for key in _FACE_MATCH_SAFETY_KEYS)
            or scores.get("face_match", 1.0) < 0.8
        )
    ):
        risks.append("face_match_risk")
    return tuple(risks)


def _evaluation(
    *,
    outcome: DecisionOutcome,
    overall_score: float,
    component_scores: dict[str, float],
    config: ScoringConfig,
    reason_codes: tuple[str, ...] = (),
    risk_indicators: tuple[str, ...] = (),
    extra_thresholds: Mapping[str, Any] | None = None,
) -> Evaluation:
    """Build one PII-free evaluation with a stable threshold snapshot."""
    thresholds: dict[str, Any] = {
        "approval_threshold": config.approval_threshold,
        "component_floors": dict(config.component_floors),
        "risk_indicator_actions": dict(config.risk_indicator_actions),
    }
    if extra_thresholds:
        thresholds.update(extra_thresholds)
    return Evaluation(
        outcome=outcome,
        overall_score=round(overall_score, 6),
        component_scores=component_scores,
        normalized_weights=dict(config.weights),
        thresholds=thresholds,
        reason_codes=reason_codes,
        risk_indicators=risk_indicators,
    )


def evaluate(evidence: Evidence, config: ScoringConfig) -> Evaluation:
    """Apply the fixed rule order and return one deterministic evaluation."""
    components = dict.fromkeys(COMPONENTS, 0.0)
    if (
        evidence.blacklist_status != BlacklistStatus.CLEAR.value
        or evidence.government_status != GovernmentStatus.MATCH.value
    ):
        return _evaluation(
            outcome=DecisionOutcome.PENDING_MANUAL_REVIEW,
            overall_score=0.0,
            component_scores=components,
            config=config,
            reason_codes=(ErrorCode.GATE_NOT_CLEAR.value,),
        )

    scores = _component_scores(evidence)
    risks = _risk_indicators(evidence, scores)
    incomplete = [key for key in COMPONENTS if key not in scores]
    if incomplete:
        return _evaluation(
            outcome=DecisionOutcome.PENDING_MANUAL_REVIEW,
            overall_score=0.0,
            component_scores=scores,
            config=config,
            reason_codes=(ErrorCode.SCORING_EVIDENCE_INCOMPLETE.value,),
            risk_indicators=risks,
            extra_thresholds={"missing_components": incomplete},
        )

    overall = sum(config.weights[key] * scores[key] for key in COMPONENTS)
    failed_floors = {
        key: config.component_floors[key]
        for key in COMPONENTS
        if scores[key] < config.component_floors[key]
    }
    if failed_floors:
        return _evaluation(
            outcome=DecisionOutcome.PENDING_MANUAL_REVIEW,
            overall_score=overall,
            component_scores=scores,
            config=config,
            reason_codes=(ErrorCode.SCORING_COMPONENT_FLOOR_FAILED.value,),
            risk_indicators=risks,
            extra_thresholds={"failed_floors": failed_floors},
        )
    if risks:
        if any(config.risk_indicator_actions[risk] == "reject" for risk in risks):
            return _evaluation(
                outcome=DecisionOutcome.REJECTED,
                overall_score=overall,
                component_scores=scores,
                config=config,
                reason_codes=(ErrorCode.SCORING_RISK_INDICATOR_DETECTED.value,),
                risk_indicators=risks,
            )
        return _evaluation(
            outcome=DecisionOutcome.PENDING_MANUAL_REVIEW,
            overall_score=overall,
            component_scores=scores,
            config=config,
            reason_codes=(ErrorCode.SCORING_RISK_INDICATOR_DETECTED.value,),
            risk_indicators=risks,
        )
    if overall < config.approval_threshold:
        return _evaluation(
            outcome=DecisionOutcome.PENDING_MANUAL_REVIEW,
            overall_score=overall,
            component_scores=scores,
            config=config,
            reason_codes=(ErrorCode.LOW_OVERALL_SCORE.value,),
            risk_indicators=risks,
        )
    return _evaluation(
        outcome=DecisionOutcome.VERIFIED,
        overall_score=overall,
        component_scores=scores,
        config=config,
        risk_indicators=risks,
    )
