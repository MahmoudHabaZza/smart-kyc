"""Enums for external verification services and their dev-only scenarios."""

from __future__ import annotations

from enum import StrEnum

from app.core.errors import AppError, ErrorCode


class ExternalService(StrEnum):
    """The two I/O-backed verification services used by Step 9."""

    GOVERNMENT = "government"
    BLACKLIST = "blacklist"


class ExternalErrorKind(StrEnum):
    """Whether an error may succeed on a later in-task retry."""

    TEMPORARY = "temporary"
    PERMANENT = "permanent"


class GovResultStatus(StrEnum):
    FOUND = "found"
    NOT_FOUND = "not_found"
    ERROR = "error"


class BlacklistResultStatus(StrEnum):
    CLEAR = "clear"
    MATCH = "match"
    ERROR = "error"


class BlacklistListType(StrEnum):
    CRIMINAL = "criminal"
    TERRORISM = "terrorism"
    FINANCIAL_COMPLIANCE = "financial_compliance"


class BlacklistMatchType(StrEnum):
    ID_EXACT = "id_exact"
    NAME_ONLY = "name_only"


class GovernmentScenario(StrEnum):
    """Controllable mock government outcomes (development only)."""

    MATCH = "match"
    MISMATCH_NAME = "mismatch_name"
    MISMATCH_DOB = "mismatch_dob"
    MISMATCH_GENDER = "mismatch_gender"
    NOT_FOUND = "not_found"
    TEMPORARY_ERROR = "temporary_error"
    PERMANENT_ERROR = "permanent_error"
    INVALID_RESPONSE = "invalid_response"
    TIMEOUT = "timeout"


class BlacklistScenario(StrEnum):
    """Controllable mock blacklist outcomes (development only)."""

    CLEAR = "clear"
    ID_MATCH = "id_match"
    NAME_MATCH = "name_match"
    ERROR = "error"
    INVALID_RESPONSE = "invalid_response"
    TIMEOUT = "timeout"


def parse_government_scenario(value: str | GovernmentScenario) -> GovernmentScenario:
    """Parse a government scenario with a stable error for bad CLI input."""
    if isinstance(value, GovernmentScenario):
        return value
    try:
        return GovernmentScenario(value)
    except ValueError as exc:
        allowed = ", ".join(item.value for item in GovernmentScenario)
        raise AppError(
            ErrorCode.EXTERNAL_SCENARIO_INVALID,
            f"Unknown government scenario {value!r}; allowed values: {allowed}.",
            status_code=422,
        ) from exc


def parse_blacklist_scenario(value: str | BlacklistScenario) -> BlacklistScenario:
    """Parse a blacklist scenario with a stable error for bad CLI input."""
    if isinstance(value, BlacklistScenario):
        return value
    try:
        return BlacklistScenario(value)
    except ValueError as exc:
        allowed = ", ".join(item.value for item in BlacklistScenario)
        raise AppError(
            ErrorCode.EXTERNAL_SCENARIO_INVALID,
            f"Unknown blacklist scenario {value!r}; allowed values: {allowed}.",
            status_code=422,
        ) from exc


def parse_scenario(service: ExternalService | str, value: str) -> str:
    """Parse a scenario for one service, returning its stored string value."""
    parsed_service = ExternalService(service)
    if parsed_service is ExternalService.GOVERNMENT:
        return parse_government_scenario(value).value
    return parse_blacklist_scenario(value).value
