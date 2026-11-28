"""Step 10.1 housekeeping: lowercase snake_case audit action names."""

from __future__ import annotations

import re
import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.enums import AuditAction, UserRole
from app.modules.audit.models import AuditLog
from app.modules.audit.service import record
from app.modules.auth.security import create_access_token

# Existing namespaced actions (``auth.login.success``, ``ai.stage.started`` and
# ``case.redispatch_queued``) use lowercase dot-separated snake_case segments.
_UPPER_OR_NON_SNAKE = re.compile(r"[^a-z0-9_.]")


def test_every_audit_action_constant_uses_lowercase_snake_case() -> None:
    """A new UPPERCASE or non-snake action constant must fail this test."""
    offending = [
        action.value
        for action in AuditAction
        if not action.value
        or action.value.startswith((".", "_"))
        or action.value.endswith((".", "_"))
        or ".." in action.value
        or any(
            not segment or not segment[0].isalpha() or _UPPER_OR_NON_SNAKE.search(segment)
            for segment in action.value.split(".")
        )
    ]
    assert offending == []


async def test_step10_actions_are_stored_as_lowercase_snake_case(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """The reported UPPERCASE names were labels; the stored values are lowercase."""
    expected = [
        AuditAction.DECISION_STARTED.value,
        AuditAction.DECISION_SCORED.value,
        AuditAction.DECISION_VERIFIED.value,
        AuditAction.DECISION_MANUAL_REVIEW.value,
        AuditAction.DECISION_DELIVERY_QUEUED.value,
    ]
    async with session_factory() as session:
        for action in expected:
            await record(session, action=action, target_type="decision", target_id=uuid.uuid4())
        await session.commit()

    async with session_factory() as session:
        rows = (
            (
                await session.execute(
                    select(AuditLog.action)
                    .where(AuditLog.action.in_(expected))
                    .order_by(AuditLog.sequence_number)
                )
            )
            .scalars()
            .all()
        )
    assert rows == expected


async def test_audit_log_filter_uses_the_exact_stored_lowercase_action(
    api_client: TestClient,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    """``/audit/logs`` matches the stored value, so UPPERCASE must not match."""
    action = AuditAction.DECISION_DELIVERY_QUEUED.value
    async with session_factory() as session:
        await record(session, action=action, target_type="decision", target_id=uuid.uuid4())
        await session.commit()

    headers = {
        "Authorization": f"Bearer {create_access_token(seeded['auditor'], UserRole.AUDITOR)}"
    }
    response = api_client.get("/audit/logs", params={"action": action}, headers=headers)
    assert response.status_code == 200
    assert [row["action"] for row in response.json()] == [action]

    upper = api_client.get("/audit/logs", params={"action": action.upper()}, headers=headers)
    assert upper.status_code == 200
    assert upper.json() == []
