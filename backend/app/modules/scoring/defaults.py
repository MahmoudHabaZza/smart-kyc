"""Sensible default scoring configuration seeded for every new bank."""

from __future__ import annotations

# Weights are normalised in the scoring engine (Step 10); these sum to 1.0.
DEFAULT_SCORING_WEIGHTS: dict[str, float] = {
    "image_quality": 0.10,
    "ocr": 0.15,
    "forgery": 0.15,
    "liveness": 0.20,
    "face_match": 0.25,
    "government": 0.10,
    "blacklist": 0.05,
}

DEFAULT_APPROVAL_THRESHOLD: float = 0.80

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
