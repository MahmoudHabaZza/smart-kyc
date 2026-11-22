"""Explicit state machine for bank verification sessions."""

from __future__ import annotations

from app.core.errors import InvalidStateTransitionError
from app.modules.sessions.models import SessionStatus, VerificationSession

ALLOWED_SESSION_TRANSITIONS: dict[SessionStatus, frozenset[SessionStatus]] = {
    SessionStatus.INITIATED: frozenset(
        {SessionStatus.CONSUMED, SessionStatus.EXPIRED, SessionStatus.CANCELLED_CONSENT_DECLINED}
    ),
    SessionStatus.CONSUMED: frozenset(
        {
            SessionStatus.CONSENT_PENDING,
            SessionStatus.EXPIRED,
            SessionStatus.CANCELLED_CONSENT_DECLINED,
        }
    ),
    SessionStatus.CONSENT_PENDING: frozenset(
        {SessionStatus.CONSENTED, SessionStatus.EXPIRED, SessionStatus.CANCELLED_CONSENT_DECLINED}
    ),
    SessionStatus.CONSENTED: frozenset(
        {
            SessionStatus.PERSONAL_INFO_SUBMITTED,
            SessionStatus.REJECTED,
            SessionStatus.EXPIRED,
            SessionStatus.CANCELLED_CONSENT_DECLINED,
        }
    ),
    SessionStatus.PERSONAL_INFO_SUBMITTED: frozenset(
        {SessionStatus.LINKED_TO_CASE, SessionStatus.REJECTED, SessionStatus.EXPIRED}
    ),
    SessionStatus.LINKED_TO_CASE: frozenset(
        {SessionStatus.COMPLETED, SessionStatus.REJECTED, SessionStatus.EXPIRED}
    ),
    SessionStatus.COMPLETED: frozenset(),
    SessionStatus.CANCELLED_CONSENT_DECLINED: frozenset(),
    SessionStatus.REJECTED: frozenset(),
    SessionStatus.EXPIRED: frozenset(),
}


def assert_valid_session_transition(current: SessionStatus, target: SessionStatus) -> None:
    """Raise a domain error when ``current -> target`` is not permitted."""
    if target not in ALLOWED_SESSION_TRANSITIONS.get(current, frozenset()):
        raise InvalidStateTransitionError(current.value, target.value)


def transition_session(entity: VerificationSession, target: SessionStatus) -> None:
    """Validate and apply a session status change."""
    assert_valid_session_transition(entity.status, target)
    entity.status = target
