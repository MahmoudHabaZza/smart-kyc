"""After-commit callbacks for transactional side effects such as dispatch."""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.core.logging import get_logger

log = get_logger(__name__)

AfterCommit = Callable[[], None]
AnySession = Session | AsyncSession
_CALLBACKS_KEY = "after_commit_callbacks"


def queue_after_commit(session: AnySession, callback: AfterCommit) -> None:
    """Run ``callback`` only after this session's transaction commits."""
    session.info.setdefault(_CALLBACKS_KEY, []).append(callback)


def _drain(session: Session) -> list[AfterCommit]:
    callbacks = session.info.pop(_CALLBACKS_KEY, [])
    return list(callbacks)


@event.listens_for(Session, "after_commit")
def _run_after_commit(session: Session) -> None:
    for callback in _drain(session):
        try:
            callback()
        except Exception:
            # The DB transaction is already committed; a broker failure must not
            # make the HTTP response claim the commit failed. The task can be
            # recovered by the existing outbox/beat maintenance work.
            log.exception("after_commit_callback_failed")


@event.listens_for(Session, "after_rollback")
@event.listens_for(Session, "after_soft_rollback")
def _discard_after_rollback(session: Session, *_args: object) -> None:
    # ``after_soft_rollback`` also supplies the SessionTransaction.
    session.info.pop(_CALLBACKS_KEY, None)
