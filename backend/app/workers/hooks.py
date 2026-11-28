"""Next-step hand-off hooks invoked by the verification pipelines.

All hooks are called from after-commit callbacks, so the owning transaction is
already durable when work is published. Step 11A publishes a stable outbox id;
the delivery worker resolves the signed decision and target itself. Only opaque
identifiers cross the queue boundary.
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


def enqueue_decision_delivery(delivery_id: uuid.UUID) -> None:
    """Publish one durable outbox row for its first delivery attempt."""
    from app.workers.tasks import deliver_signed_decision

    deliver_signed_decision.apply_async(args=[str(delivery_id)], queue="default")
    log.info(
        "hook.enqueue_decision_delivery",
        delivery_id=str(delivery_id),
        queue="default",
    )
