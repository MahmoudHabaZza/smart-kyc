"""Next-step hand-off hooks invoked by the AI pipelines.

Step 8 stops at ``BIOMETRIC_VERIFICATION_PASSED``: the automated scoring/
government/blacklist pipeline is a later step. The hook is deliberately a
log-only placeholder so no stage can accidentally advance the case state.
"""

from __future__ import annotations

import uuid

from app.core.logging import get_logger

log = get_logger(__name__)


def enqueue_automated_verification(case_id: uuid.UUID) -> None:
    """Log the future hand-off; leave the case status untouched."""
    log.info("hook.enqueue_automated_verification", case_id=str(case_id))
