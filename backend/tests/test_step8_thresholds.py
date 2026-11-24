"""Per-bank biometric threshold defaults and fail-fast validation."""

from __future__ import annotations

import pytest

from app.core.errors import AppError, ErrorCode
from app.modules.scoring.defaults import (
    DEFAULT_BIOMETRIC_THRESHOLDS,
    validate_biometric_thresholds,
)


def test_default_biometric_thresholds_are_valid() -> None:
    validated = validate_biometric_thresholds(DEFAULT_BIOMETRIC_THRESHOLDS)
    assert validated == DEFAULT_BIOMETRIC_THRESHOLDS
    assert validated["liveness_suspicious_max"] < validated["liveness_pass_min"]
    assert validated["face_match_ambiguous_min"] < validated["face_match_match_min"]


@pytest.mark.parametrize(
    "mutation",
    [
        {"liveness_suspicious_max": 0.80},
        {"liveness_pass_min": 0.40},
        {"face_match_ambiguous_min": 0.80},
        {"face_match_match_min": 0.60},
        {"blur_min": 1.5},
        {"blur_min": "high"},
        {"unexpected_key": 0.5},
    ],
)
def test_inconsistent_biometric_thresholds_fail_loudly(
    mutation: dict[str, object],
) -> None:
    candidate: dict[str, object] = {**DEFAULT_BIOMETRIC_THRESHOLDS, **mutation}
    if "unexpected_key" in mutation:
        candidate.pop("blur_min")
    with pytest.raises(AppError) as exc_info:
        validate_biometric_thresholds(candidate)
    assert exc_info.value.code is ErrorCode.BIOMETRIC_THRESHOLDS_INVALID
    assert exc_info.value.status_code == 500
