"""Bank provisioning: creating a bank also seeds its scoring configuration."""

from __future__ import annotations

import hashlib

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.banks.models import Bank
from app.modules.scoring.defaults import (
    DEFAULT_APPROVAL_THRESHOLD,
    DEFAULT_HARD_RULES,
    DEFAULT_SCORING_WEIGHTS,
)
from app.modules.scoring.models import ScoringConfig


def hash_api_key(raw_key: str) -> str:
    """Return the SHA-256 digest stored instead of a raw bank API key."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


async def create_bank(
    session: AsyncSession,
    *,
    name: str,
    code: str,
    is_active: bool = True,
) -> Bank:
    """Create a bank and its default per-bank scoring configuration.

    Platform-level code must call this inside ``platform_scope()``.
    """
    bank = Bank(name=name, code=code, is_active=is_active)
    session.add(bank)
    await session.flush()

    session.add(
        ScoringConfig(
            bank_id=bank.id,
            weights=dict(DEFAULT_SCORING_WEIGHTS),
            approval_threshold=DEFAULT_APPROVAL_THRESHOLD,
            hard_rules=dict(DEFAULT_HARD_RULES),
        )
    )
    await session.flush()
    return bank
