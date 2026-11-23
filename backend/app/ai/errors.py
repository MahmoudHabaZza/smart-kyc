"""Stable, non-PII error codes produced by the AI invocation wrapper."""

from __future__ import annotations


class AiInvocationError(Exception):
    """Raised only inside the wrapper before it converts failures to results."""

    def __init__(self, error_code: str) -> None:
        super().__init__(error_code)
        self.error_code = error_code


AI_TIMEOUT = "AI_TIMEOUT"
AI_EXCEPTION = "AI_EXCEPTION"
AI_INVALID_RESULT = "AI_INVALID_RESULT"
AI_INVALID_IMAGE_INPUT = "AI_INVALID_IMAGE_INPUT"
