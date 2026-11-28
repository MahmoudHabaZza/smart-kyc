"""Next-step hand-off hooks invoked by the verification pipelines.

Both hooks are called from after-commit callbacks, so the owning transaction is
already durable when work is published. Step 9 dispatches the automated checks
and the Step 10 decision task for real; decision delivery stays log-only until
the signing/callback step.

Only an opaque case id crosses the queue boundary. The decision task resolves
the tenant from the persisted case row rather than trusting a caller-supplied
bank id.
"""

from __future__ import annotations

import uuid

from app.core.logging import get_logger

log = get_logger(__name__)


def enqueue_automated_verification(case_id: uuid.UUID, bank_id: uuid.UUID) -> None:
    """Publish automated checks to the I/O ``default`` queue after commit."""
    # Imported lazily so API startup does not import the worker task registry.
    from app.workers.tasks import run_automated_verification

    run_automated_verification.apply_async(args=[str(bank_id), str(case_id)], queue="default")
    log.info(
        "hook.enqueue_automated_verification",
        case_id=str(case_id),
        bank_id=str(bank_id),
        queue="default",
    )


def enqueue_decision(case_id: uuid.UUID) -> None:
    """Publish the Step 10 decision to the ``default`` queue after commit."""
    from app.workers.tasks import run_decision

    run_decision.apply_async(args=[str(case_id)], queue="default")
    log.info(
        "hook.enqueue_decision",
        case_id=str(case_id),
        queue="default",
    )


def enqueue_decision_delivery(case_id: uuid.UUID) -> None:
    """Log-only placeholder for the later signing/callback delivery step."""
    log.info("hook.enqueue_decision_delivery", case_id=str(case_id))
