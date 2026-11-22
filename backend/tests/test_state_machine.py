"""Every allowed status transition works; forbidden ones raise a domain error."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.core.enums import Gender
from app.core.errors import InvalidStateTransitionError
from app.modules.cases.models import CaseStatus, VerificationCase
from app.modules.cases.state_machine import (
    ALLOWED_CASE_TRANSITIONS,
    assert_valid_case_transition,
    transition_case,
)
from app.modules.sessions.models import SessionStatus, VerificationSession
from app.modules.sessions.state_machine import (
    ALLOWED_SESSION_TRANSITIONS,
    assert_valid_session_transition,
    transition_session,
)


def test_every_allowed_case_transition_is_accepted() -> None:
    for current, targets in ALLOWED_CASE_TRANSITIONS.items():
        for target in targets:
            assert_valid_case_transition(current, target)


def test_every_allowed_session_transition_is_accepted() -> None:
    for current, targets in ALLOWED_SESSION_TRANSITIONS.items():
        for target in targets:
            assert_valid_session_transition(current, target)


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (CaseStatus.CREATED, CaseStatus.VERIFIED),
        (CaseStatus.CREATED, CaseStatus.BIOMETRIC_VERIFICATION_PASSED),
        (CaseStatus.READY_FOR_ID_VERIFICATION, CaseStatus.PENDING_MANUAL_REVIEW),
        (CaseStatus.RESUBMISSION_REQUIRED, CaseStatus.VERIFIED),
        (CaseStatus.ID_VERIFICATION_PASSED, CaseStatus.CREATED),
        (CaseStatus.BIOMETRIC_VERIFICATION_PASSED, CaseStatus.VERIFIED),
        (CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS, CaseStatus.RESUBMISSION_REQUIRED),
        (CaseStatus.PENDING_MANUAL_REVIEW, CaseStatus.ID_VERIFICATION_PASSED),
        (CaseStatus.VERIFIED, CaseStatus.REJECTED),
        (CaseStatus.REJECTED, CaseStatus.CREATED),
    ],
)
def test_forbidden_case_transitions_raise(current: CaseStatus, target: CaseStatus) -> None:
    with pytest.raises(InvalidStateTransitionError):
        assert_valid_case_transition(current, target)


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (SessionStatus.INITIATED, SessionStatus.CONSENTED),
        (SessionStatus.CONSUMED, SessionStatus.LINKED_TO_CASE),
        (SessionStatus.CONSENTED, SessionStatus.COMPLETED),
        (SessionStatus.COMPLETED, SessionStatus.EXPIRED),
        (SessionStatus.EXPIRED, SessionStatus.INITIATED),
        (
            SessionStatus.CANCELLED_CONSENT_DECLINED,
            SessionStatus.CONSENT_PENDING,
        ),
    ],
)
def test_forbidden_session_transitions_raise(current: SessionStatus, target: SessionStatus) -> None:
    with pytest.raises(InvalidStateTransitionError):
        assert_valid_session_transition(current, target)


def test_transition_helpers_apply_valid_changes_and_reject_invalid_ones() -> None:
    bank_id = uuid.uuid4()
    session_entity = VerificationSession(
        id=uuid.uuid4(),
        bank_id=bank_id,
        token_hash="a" * 64,
        expires_at=datetime.now(UTC) + timedelta(minutes=15),
        status=SessionStatus.INITIATED,
    )
    case = VerificationCase(
        id=uuid.uuid4(),
        bank_id=bank_id,
        session_id=session_entity.id,
        status=CaseStatus.CREATED,
        full_name="Test",
        date_of_birth="1990-01-01",
        address="Cairo",
        national_id="12345678901234",
        national_id_blind_index="b" * 64,
        gender=Gender.MALE,
    )

    transition_session(session_entity, SessionStatus.CONSUMED)
    transition_case(case, CaseStatus.READY_FOR_ID_VERIFICATION)
    assert session_entity.status is SessionStatus.CONSUMED
    assert case.status is CaseStatus.READY_FOR_ID_VERIFICATION

    with pytest.raises(InvalidStateTransitionError):
        transition_case(case, CaseStatus.VERIFIED)
    assert case.status is CaseStatus.READY_FOR_ID_VERIFICATION
