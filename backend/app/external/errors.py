"""Errors raised by external service clients.

These stay inside the wrapper. They are translated into typed ERROR results by
``invoke_external`` and never carry personal data.
"""

from __future__ import annotations

from app.external.enums import ExternalErrorKind


class ExternalServiceError(Exception):
    """A service rejected the call; ``kind`` controls whether a retry is safe."""

    def __init__(self, kind: ExternalErrorKind = ExternalErrorKind.TEMPORARY) -> None:
        super().__init__("external service error")
        self.kind = kind


class ExternalServiceTimeout(Exception):
    """The service did not answer within the configured timeout."""
