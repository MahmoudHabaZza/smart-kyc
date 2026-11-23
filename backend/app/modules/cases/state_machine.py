"""Explicit state machine for verification cases (Decision 4)."""

from __future__ import annotations

from app.core.errors import InvalidStateTransitionError
from app.modules.cases.models import CaseStatus, VerificationCase

ALLOWED_CASE_TRANSITIONS: dict[CaseStatus, frozenset[CaseStatus]] = {
    CaseStatus.CREATED: frozenset({CaseStatus.READY_FOR_ID_VERIFICATION, CaseStatus.REJECTED}),
    CaseStatus.READY_FOR_ID_VERIFICATION: frozenset(
        {
            CaseStatus.ID_VERIFICATION_IN_PROGRESS,
            CaseStatus.ID_VERIFICATION_PASSED,
            CaseStatus.RESUBMISSION_REQUIRED,
            CaseStatus.PENDING_MANUAL_REVIEW,
            CaseStatus.REJECTED,
        }
    ),
    CaseStatus.ID_VERIFICATION_IN_PROGRESS: frozenset(
        {
            CaseStatus.ID_VERIFICATION_PASSED,
            CaseStatus.RESUBMISSION_REQUIRED,
            CaseStatus.PENDING_MANUAL_REVIEW,  # NFR-12 fail-safe, never auto-approve
            CaseStatus.REJECTED,
        }
    ),
    # An invalid upload can occur while already in resubmission; staying there
    # keeps the client on the same ID stage without a spurious state change.
    CaseStatus.RESUBMISSION_REQUIRED: frozenset(
        {
            CaseStatus.READY_FOR_ID_VERIFICATION,
            CaseStatus.ID_VERIFICATION_IN_PROGRESS,
            CaseStatus.RESUBMISSION_REQUIRED,
            CaseStatus.PENDING_MANUAL_REVIEW,
            CaseStatus.REJECTED,
        }
    ),
    CaseStatus.ID_VERIFICATION_PASSED: frozenset(
        {
            CaseStatus.BIOMETRIC_VERIFICATION_PASSED,
            CaseStatus.RESUBMISSION_REQUIRED,
            CaseStatus.PENDING_MANUAL_REVIEW,
            CaseStatus.REJECTED,
        }
    ),
    CaseStatus.BIOMETRIC_VERIFICATION_PASSED: frozenset(
        {
            CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS,
            CaseStatus.RESUBMISSION_REQUIRED,
            CaseStatus.PENDING_MANUAL_REVIEW,
            CaseStatus.REJECTED,
        }
    ),
    CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS: frozenset(
        {
            CaseStatus.VERIFIED,
            CaseStatus.PENDING_MANUAL_REVIEW,
            CaseStatus.REJECTED,
        }
    ),
    CaseStatus.PENDING_MANUAL_REVIEW: frozenset(
        {
            CaseStatus.VERIFIED,
            CaseStatus.REJECTED,
            CaseStatus.RESUBMISSION_REQUIRED,
        }
    ),
    CaseStatus.VERIFIED: frozenset(),
    CaseStatus.REJECTED: frozenset(),
}


def assert_valid_case_transition(current: CaseStatus, target: CaseStatus) -> None:
    """Raise a domain error when ``current -> target`` is not permitted."""
    if target not in ALLOWED_CASE_TRANSITIONS.get(current, frozenset()):
        raise InvalidStateTransitionError(current.value, target.value)


def transition_case(entity: VerificationCase, target: CaseStatus) -> None:
    """Validate and apply a case status change."""
    assert_valid_case_transition(entity.status, target)
    entity.status = target
