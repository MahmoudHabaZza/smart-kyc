"""Sensible default scoring configuration seeded for every new bank."""

from __future__ import annotations

from collections.abc import Mapping

from app.core.errors import AppError, ErrorCode

# Step 10 components. Weights are normalised (not required to sum to exactly
# 1.0) by the pure engine, so a bank may edit relative weights safely; these
# defaults already sum to 1.0. The two Step 9 gates are hard gates, not score
# components, and are deliberately absent here.
DEFAULT_SCORING_WEIGHTS: dict[str, float] = {
    "image_quality": 0.15,
    "ocr_confidence": 0.15,
    "data_consistency": 0.15,
    "forgery_authenticity": 0.15,
    "liveness": 0.20,
    "face_match": 0.20,
}

DEFAULT_APPROVAL_THRESHOLD: float = 0.80

# Minimum component score for an automated verification. These are independent
# of the stage gates in ``id_thresholds``/``biometric_thresholds``: a stage may
# pass its gate yet still be too weak for an unattended decision.
DEFAULT_DECISION_THRESHOLDS: dict[str, dict[str, float]] = {
    "component_floors": {
        "image_quality": 0.70,
        "ocr_confidence": 0.70,
        "data_consistency": 0.70,
        "forgery_authenticity": 0.70,
        "liveness": 0.80,
        "face_match": 0.80,
    }
}

DEFAULT_RISK_INDICATOR_ACTIONS: dict[str, str] = {
    "image_quality_risk": "manual_review",
    "forgery_risk": "manual_review",
    "liveness_risk": "manual_review",
    "face_match_risk": "manual_review",
}

# Step 7 ID-stage gates are per-bank and stored in ``scoring_configs``. They
# are thresholds only, not a scoring model; Step 10 owns the weighted engine.
# Every indicator value is a quality/confidence score where higher is better.
DEFAULT_ID_VERIFICATION_THRESHOLDS: dict[str, float] = {
    "image_quality_min_score": 0.70,
    "image_blur_min": 0.70,
    "image_resolution_min": 0.70,
    "image_brightness_min": 0.70,
    "image_contrast_min": 0.70,
    "document_visibility_min": 0.70,
    "document_completeness_min": 0.70,
    "ocr_min_confidence": 0.70,
    "forgery_risk_max": 0.50,
    "portrait_detection_min_confidence": 0.70,
}

# Hard rules are toggles only; the engine reads them from the DB per bank.
DEFAULT_HARD_RULES: dict[str, bool] = {
    "blacklist_match_rejects": True,
    "retry_limit_rejects": True,
    "government_not_found_manual_review": True,
    "missing_ai_result_manual_review": True,
    "component_failure_manual_review": True,
    "signature_failure_manual_review": True,
}

# Step 8 biometric gates are per-bank and stored in ``biometric_thresholds``.
# These are confidence scores in [0, 1], never a weighted scoring model; the
# later scoring step still owns the final decision engine.
DEFAULT_BIOMETRIC_THRESHOLDS: dict[str, float] = {
    "selfie_quality_min_score": 0.70,
    "face_visibility_min": 0.70,
    "resolution_min": 0.70,
    "lighting_min": 0.70,
    "blur_min": 0.70,
    "position_min": 0.70,
    "presence_min": 0.70,
    "liveness_pass_min": 0.80,
    "liveness_suspicious_max": 0.40,
    "face_match_match_min": 0.80,
    "face_match_ambiguous_min": 0.60,
}


# Step 9 gates are per-bank and stored in ``scoring_configs.external_thresholds``.
# The name minimum matches the Step 8 confident face-match minimum; the
# blacklist default implements the team decision that a NAME_ONLY hit rejects.
DEFAULT_EXTERNAL_THRESHOLDS: dict[str, object] = {
    "gov_name_similarity_min": 0.80,
    "blacklist_name_only_action": "reject",
}
_BLACKLIST_NAME_ONLY_ACTIONS = frozenset({"reject", "manual_review"})


def validate_external_thresholds(values: Mapping[str, object]) -> dict[str, object]:
    """Validate Step 9 gates; invalid configuration must fail loudly."""
    invalid = "External threshold configuration is invalid."
    details: dict[str, object] = {"keys": sorted(DEFAULT_EXTERNAL_THRESHOLDS)}
    if set(values) != set(DEFAULT_EXTERNAL_THRESHOLDS):
        raise AppError(
            ErrorCode.EXTERNAL_THRESHOLDS_INVALID,
            invalid,
            status_code=500,
            details={**details, "reason": "unexpected_keys"},
        )

    similarity = values["gov_name_similarity_min"]
    if isinstance(similarity, bool) or not isinstance(similarity, (int, float)):
        raise AppError(
            ErrorCode.EXTERNAL_THRESHOLDS_INVALID,
            invalid,
            status_code=500,
            details={**details, "reason": "non_numeric", "key": "gov_name_similarity_min"},
        )
    if not 0.0 <= float(similarity) <= 1.0:
        raise AppError(
            ErrorCode.EXTERNAL_THRESHOLDS_INVALID,
            invalid,
            status_code=500,
            details={**details, "reason": "out_of_range", "key": "gov_name_similarity_min"},
        )

    action = values["blacklist_name_only_action"]
    if action not in _BLACKLIST_NAME_ONLY_ACTIONS:
        raise AppError(
            ErrorCode.EXTERNAL_THRESHOLDS_INVALID,
            invalid,
            status_code=500,
            details={**details, "reason": "invalid_action", "key": "blacklist_name_only_action"},
        )
    return {
        "gov_name_similarity_min": float(similarity),
        "blacklist_name_only_action": str(action),
    }


def validate_biometric_thresholds(values: Mapping[str, object]) -> dict[str, float]:
    """Return a validated copy of one bank's biometric thresholds.

    Invalid configuration fails loudly: a misconfigured bank must never fall
    back to defaults and silently approve or reject an applicant.
    """
    invalid = "Biometric threshold configuration is invalid."
    details: dict[str, object] = {"keys": sorted(DEFAULT_BIOMETRIC_THRESHOLDS)}
    if set(values) != set(DEFAULT_BIOMETRIC_THRESHOLDS):
        raise AppError(
            ErrorCode.BIOMETRIC_THRESHOLDS_INVALID,
            invalid,
            status_code=500,
            details={**details, "reason": "unexpected_keys"},
        )
    validated: dict[str, float] = {}
    for key in DEFAULT_BIOMETRIC_THRESHOLDS:
        value = values[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise AppError(
                ErrorCode.BIOMETRIC_THRESHOLDS_INVALID,
                invalid,
                status_code=500,
                details={**details, "reason": "non_numeric", "key": key},
            )
        candidate = float(value)
        if not 0.0 <= candidate <= 1.0:
            raise AppError(
                ErrorCode.BIOMETRIC_THRESHOLDS_INVALID,
                invalid,
                status_code=500,
                details={**details, "reason": "out_of_range", "key": key},
            )
        validated[key] = candidate
    if validated["liveness_suspicious_max"] >= validated["liveness_pass_min"]:
        raise AppError(
            ErrorCode.BIOMETRIC_THRESHOLDS_INVALID,
            invalid,
            status_code=500,
            details={**details, "reason": "liveness_range"},
        )
    if validated["face_match_ambiguous_min"] >= validated["face_match_match_min"]:
        raise AppError(
            ErrorCode.BIOMETRIC_THRESHOLDS_INVALID,
            invalid,
            status_code=500,
            details={**details, "reason": "face_match_range"},
        )
    return validated
