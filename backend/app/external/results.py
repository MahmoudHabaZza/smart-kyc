"""Pydantic-validated results for every external service response.

A malformed response is an ERROR result, never a success. These models are
deliberately narrow: the government result carries only the three fields needed
for comparison, and a blacklist result carries only list/match types. No name
or national-ID value from a blacklist response ever enters the pipeline.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, model_validator

from app.core.enums import AIStatus, Gender
from app.external.enums import (
    BlacklistListType,
    BlacklistMatchType,
    BlacklistResultStatus,
    ExternalErrorKind,
    GovResultStatus,
)


class _StrictResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class GovernmentResult(_StrictResult):
    """Normalised registry response; ``ERROR`` never means "no record"."""

    status: GovResultStatus
    error_kind: ExternalErrorKind | None = None
    registered_full_name: str | None = None
    date_of_birth: str | None = None
    gender: Gender | None = None
    provider_name: str = "unknown"
    provider_version: str = "unknown"
    duration_ms: float = 0.0
    error_code: str | None = None

    @model_validator(mode="after")
    def validate_shape(self) -> GovernmentResult:
        """Reject contradictory payloads so they become typed ERROR results."""
        if self.status is GovResultStatus.FOUND:
            if not self.registered_full_name or not self.date_of_birth or self.gender is None:
                raise ValueError("FOUND requires name, date of birth and gender")
        elif self.status is GovResultStatus.NOT_FOUND:
            if self.registered_full_name or self.date_of_birth or self.gender is not None:
                raise ValueError("NOT_FOUND must not carry identity fields")
        elif self.error_kind is None:
            raise ValueError("ERROR requires an error kind")
        return self


class BlacklistMatch(_StrictResult):
    """A PII-free description of one blacklist hit."""

    list_type: BlacklistListType
    match_type: BlacklistMatchType


class BlacklistResult(_StrictResult):
    """Normalised screening response with PII-free match descriptors."""

    status: BlacklistResultStatus
    matches: list[BlacklistMatch] = []
    error_kind: ExternalErrorKind | None = None
    provider_name: str = "unknown"
    provider_version: str = "unknown"
    duration_ms: float = 0.0
    error_code: str | None = None

    @model_validator(mode="after")
    def validate_shape(self) -> BlacklistResult:
        """A MATCH needs a descriptor; CLEAR/ERROR never carry one."""
        if self.status is BlacklistResultStatus.MATCH and not self.matches:
            raise ValueError("MATCH requires at least one match descriptor")
        if self.status is not BlacklistResultStatus.MATCH and self.matches:
            raise ValueError("Only MATCH may carry match descriptors")
        if self.status is BlacklistResultStatus.ERROR and self.error_kind is None:
            raise ValueError("ERROR requires an error kind")
        return self


class AutomatedCheckResult(_StrictResult):
    """Non-PII telemetry for checks that do not call an external provider."""

    status: AIStatus
    # Only stable field names and list/match types are allowed here.
    checks: list[str] = []
    provider_name: str = "pipeline"
    provider_version: str = "1.0.0"
    duration_ms: float = 0.0
    error_code: str | None = None

    @model_validator(mode="after")
    def validate_error_code(self) -> AutomatedCheckResult:
        if self.status is AIStatus.ERROR and not self.error_code:
            raise ValueError("ERROR requires an error code")
        return self


AnyExternalResult = GovernmentResult | BlacklistResult | AutomatedCheckResult
