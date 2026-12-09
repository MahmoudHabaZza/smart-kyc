"""Explicit state machine for verification cases (Decision 4)."""

from __future__ import annotations

from app.core.errors import InvalidStateTransitionError
from app.modules.cases.models import CaseStatus, ResubmissionGroup, VerificationCase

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
    # keeps the client on the same stage without a spurious state change.
    CaseStatus.RESUBMISSION_REQUIRED: frozenset(
        {
            CaseStatus.READY_FOR_ID_VERIFICATION,
            CaseStatus.ID_VERIFICATION_IN_PROGRESS,
            CaseStatus.BIOMETRIC_AWAITING_SELFIE,
            CaseStatus.BIOMETRIC_VERIFICATION_IN_PROGRESS,
            CaseStatus.RESUBMISSION_REQUIRED,
            CaseStatus.PENDING_MANUAL_REVIEW,
            CaseStatus.REJECTED,
        }
    ),
    CaseStatus.ID_VERIFICATION_PASSED: frozenset(
        {
            CaseStatus.BIOMETRIC_AWAITING_SELFIE,
            CaseStatus.BIOMETRIC_VERIFICATION_IN_PROGRESS,
            CaseStatus.BIOMETRIC_VERIFICATION_PASSED,
            CaseStatus.RESUBMISSION_REQUIRED,
            CaseStatus.PENDING_MANUAL_REVIEW,
            CaseStatus.REJECTED,
        }
    ),
    CaseStatus.BIOMETRIC_AWAITING_SELFIE: frozenset(
        {
            CaseStatus.BIOMETRIC_AWAITING_SELFIE,
            CaseStatus.BIOMETRIC_VERIFICATION_IN_PROGRESS,
            CaseStatus.RESUBMISSION_REQUIRED,
            CaseStatus.PENDING_MANUAL_REVIEW,
            CaseStatus.REJECTED,
        }
    ),
    CaseStatus.BIOMETRIC_VERIFICATION_IN_PROGRESS: frozenset(
        {
            CaseStatus.BIOMETRIC_AWAITING_SELFIE,
            CaseStatus.BIOMETRIC_VERIFICATION_IN_PROGRESS,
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
            # The automated stage stops here; Step 10 signs and finalises.
            CaseStatus.AUTOMATED_CHECKS_PASSED,
            CaseStatus.PENDING_MANUAL_REVIEW,
            CaseStatus.REJECTED,
        }
    ),
    CaseStatus.AUTOMATED_CHECKS_PASSED: frozenset(
        {
            # Step 10 locks the case here before evaluating; VERIFIED/PENDING
            # remain legal for a reviewer-driven finalisation.
            CaseStatus.DECISION_IN_PROGRESS,
            CaseStatus.VERIFIED,
            CaseStatus.PENDING_MANUAL_REVIEW,
            CaseStatus.REJECTED,
        }
    ),
    # The decision engine only produces VERIFIED or PENDING_MANUAL_REVIEW. A
    # score never rejects an applicant; a redelivery is a no-op in the task.
    CaseStatus.DECISION_IN_PROGRESS: frozenset(
        {
            CaseStatus.VERIFIED,
            CaseStatus.PENDING_MANUAL_REVIEW,
        }
    ),
    CaseStatus.PENDING_MANUAL_REVIEW: frozenset(
        {
            CaseStatus.REJECTED,
            CaseStatus.RESUBMISSION_REQUIRED,
        }
    ),
    CaseStatus.VERIFIED: frozenset(),
    CaseStatus.REJECTED: frozenset(),
}


def assert_valid_case_transition(
    current: CaseStatus, target: CaseStatus, *, reviewer_override: bool = False
) -> None:
    """Raise a domain error when ``current -> target`` is not permitted."""
    reviewer_targets = {
        CaseStatus.ID_VERIFICATION_IN_PROGRESS,
        CaseStatus.ID_VERIFICATION_PASSED,
        CaseStatus.BIOMETRIC_VERIFICATION_PASSED,
        CaseStatus.BIOMETRIC_VERIFICATION_IN_PROGRESS,
        CaseStatus.VERIFIED,
    }
    if target not in ALLOWED_CASE_TRANSITIONS.get(current, frozenset()) and not (
        reviewer_override
        and current is CaseStatus.PENDING_MANUAL_REVIEW
        and target in reviewer_targets
    ):
        raise InvalidStateTransitionError(current.value, target.value)


def transition_case(
    entity: VerificationCase,
    target: CaseStatus,
    *,
    resubmission_group: ResubmissionGroup | None = None,
    reviewer_override: bool = False,
) -> None:
    """Validate and apply a case status change.

    A resubmission group is recorded only when moving into
    ``RESUBMISSION_REQUIRED``; it tells the frontend whether the client must
    upload a new ID or a new selfie.
    """
    assert_valid_case_transition(entity.status, target, reviewer_override=reviewer_override)
    entity.status = target
    if target is CaseStatus.RESUBMISSION_REQUIRED:
        entity.resubmission_group = (
            resubmission_group.value
            if resubmission_group is not None
            else ResubmissionGroup.ID.value
        )
