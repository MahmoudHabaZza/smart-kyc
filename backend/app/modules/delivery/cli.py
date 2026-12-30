"""Operator commands for the signed-decision delivery outbox."""

from __future__ import annotations

import argparse
import asyncio
import uuid
from datetime import UTC, datetime

from sqlalchemy import select

import app.main  # noqa: F401 - register all ORM models for standalone CLI use
from app.core.enums import AuditAction, AuditActorType
from app.db.session import SessionFactory
from app.db.tenancy import platform_scope
from app.modules.audit.service import record
from app.modules.auth.models import User as _User  # noqa: F401 - registers audit foreign keys
from app.modules.decisions.models import Decision
from app.modules.delivery.models import DecisionDelivery, DeliveryStatus
from app.modules.delivery.service import send_one_delivery


async def requeue(decision_id: uuid.UUID) -> DeliveryStatus | None:
    """Reset a terminal failed delivery and make one immediate attempt."""
    async with SessionFactory() as session:
        with platform_scope():
            delivery = await session.scalar(
                select(DecisionDelivery)
                .join(Decision, Decision.id == DecisionDelivery.decision_id)
                .where(Decision.id == decision_id)
                .with_for_update()
            )
            if delivery is None:
                return None
            if delivery.status not in {DeliveryStatus.PERMANENT_FAILURE, DeliveryStatus.EXPIRED}:
                return delivery.status
            delivery.status = DeliveryStatus.PENDING
            delivery.attempts = 0
            delivery.next_attempt_at = datetime.now(UTC)
            delivery.error_code = None
            delivery.last_status_code = None
            delivery.sent_at = None
            await record(
                session,
                action=AuditAction.DECISION_DELIVERY_REQUEUED.value,
                target_type="decision_delivery",
                target_id=delivery.id,
                bank_id=delivery.bank_id,
                actor_type=AuditActorType.SYSTEM,
                metadata={"decision_id": str(decision_id)},
            )
            delivery_id = delivery.id
            await session.commit()
        with platform_scope():
            await send_one_delivery(session, delivery_id)
            await session.commit()
            current = await session.get(DecisionDelivery, delivery_id)
            return current.status if current is not None else None


def main(argv: list[str] | None = None) -> int:
    """Requeue one delivery by its decision UUID."""
    parser = argparse.ArgumentParser(description="Operate the decision delivery outbox.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    requeue_parser = subparsers.add_parser("requeue", help="retry a terminal delivery")
    requeue_parser.add_argument("--decision-id", required=True, type=uuid.UUID)
    args = parser.parse_args(argv)
    status = asyncio.run(requeue(args.decision_id))
    if status is None:
        print("decision delivery not found")
        return 1
    print(f"decision_id={args.decision_id} status={status.value}")
    return 0 if status is DeliveryStatus.SENT else 2


if __name__ == "__main__":
    raise SystemExit(main())
