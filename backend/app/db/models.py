"""Import every ORM model so ``Base.metadata`` is complete for Alembic.

Add new model modules here (or in alembic/env.py) when introducing a table.
"""

from __future__ import annotations

from app.ai.scenario_store import AiScenarioOverride  # noqa: F401
from app.external.models import (  # noqa: F401
    ExternalScenarioOverride,
    MockBlacklistEntry,
    MockGovRecord,
)
from app.modules.audit.models import AuditChainHead, AuditLog, AuditOutbox  # noqa: F401
from app.modules.auth.models import User  # noqa: F401
from app.modules.banks.models import Bank, BankApiKey  # noqa: F401
from app.modules.cases.models import (  # noqa: F401
    CaseStageAttempt,
    Document,
    StageResult,
    VerificationCase,
)
from app.modules.client.correction import PersonalInfoCorrection  # noqa: F401
from app.modules.consent.models import Consent  # noqa: F401
from app.modules.decisions.models import Decision  # noqa: F401
from app.modules.delivery.models import DecisionDelivery  # noqa: F401
from app.modules.review.models import (  # noqa: F401
    ReviewAction,
    ReviewNotification,
    ReviewNotificationReceipt,
    ReviewTask,
)
from app.modules.scoring.models import (  # noqa: F401
    BiometricThreshold,
    ScoreEvaluation,
    ScoringConfig,
)
from app.modules.sessions.models import VerificationSession  # noqa: F401
