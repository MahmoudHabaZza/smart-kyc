"""Creating a bank seeds a usable per-bank scoring configuration."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.tenancy import platform_scope
from app.modules.scoring.defaults import DEFAULT_APPROVAL_THRESHOLD, DEFAULT_SCORING_WEIGHTS
from app.modules.scoring.models import ScoringConfig


async def test_bank_creation_seeds_default_scoring_config(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    async with session_factory() as session:
        with platform_scope():
            configs = (await session.execute(select(ScoringConfig))).scalars().all()

    assert len(configs) == 2
    for config in configs:
        assert config.bank_id in {seeded["bank_a"], seeded["bank_b"]}
        assert config.weights == DEFAULT_SCORING_WEIGHTS
        assert abs(sum(config.weights.values()) - 1.0) < 1e-9
        assert config.approval_threshold == DEFAULT_APPROVAL_THRESHOLD
        assert config.hard_rules["blacklist_match_rejects"] is True
