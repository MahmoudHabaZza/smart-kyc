"""Deterministic mock government registry and blacklist clients.

Provider methods take **no arguments**: all case data stays in the wrapper-only
context, so the payload crossing the service boundary is strictly minimised.
Only fake reference rows from the platform-owned ``mock_*`` tables are read.
"""

from __future__ import annotations

from time import perf_counter
from typing import Any

from sqlalchemy import select

from app.ai.normalization import normalize_digits
from app.core.enums import Gender
from app.db.tenancy import platform_scope
from app.external.context import current_external_mock_context
from app.external.enums import (
    BlacklistListType,
    BlacklistMatchType,
    BlacklistResultStatus,
    BlacklistScenario,
    ExternalErrorKind,
    ExternalService,
    GovernmentScenario,
    GovResultStatus,
)
from app.external.errors import ExternalServiceError, ExternalServiceTimeout
from app.external.models import MockBlacklistEntry, MockGovRecord
from app.modules.client.validation import normalize_name

_MOCK_NAME = "mock"
_MOCK_VERSION = "1.0.0"
_FAKE_NAME = "Different Registered Person"
_FAKE_DOB = "1900-01-01"


def _context_fields() -> dict[str, str]:
    context = current_external_mock_context()
    if context is None or context.expected_fields is None or context.session is None:
        # This is a wrapper bug, not a service failure; fail loudly.
        msg = "External mock call is missing its wrapper context."
        raise RuntimeError(msg)
    return {key: str(value) for key, value in context.expected_fields.items()}


def _duration_ms(started: float) -> float:
    return round((perf_counter() - started) * 1000, 3)


def _scenario() -> str | None:
    context = current_external_mock_context()
    return context.scenario if context is not None else None


def _raise_configured_error(scenario: str | None, *, government: bool) -> None:
    """Simulate the retryable and non-retryable service failures."""
    if scenario in {"timeout", "timeout_error"}:
        raise ExternalServiceTimeout
    if scenario == "invalid_response":
        return
    if government and scenario == "temporary_error":
        raise ExternalServiceError(ExternalErrorKind.TEMPORARY)
    if government and scenario == "permanent_error":
        raise ExternalServiceError(ExternalErrorKind.PERMANENT)
    if not government and scenario == "error":
        raise ExternalServiceError(ExternalErrorKind.TEMPORARY)


class MockGovernmentClient:
    """A fake registry lookup backed by ``mock_gov_records`` only."""

    provider_name = _MOCK_NAME
    provider_version = _MOCK_VERSION

    def __init__(self) -> None:
        self.service = ExternalService.GOVERNMENT

    async def lookup(self) -> Any:
        """Return a raw response; the invoker validates it before use."""
        started = perf_counter()
        scenario = _scenario()
        _raise_configured_error(scenario, government=True)
        if scenario == "invalid_response":
            # Contradictory payload: FOUND without mandatory identity fields.
            return {"status": GovResultStatus.FOUND.value, "extra": "ignored"}
        if scenario == GovernmentScenario.NOT_FOUND.value:
            return {
                "status": GovResultStatus.NOT_FOUND.value,
                "provider_name": _MOCK_NAME,
                "provider_version": _MOCK_VERSION,
                "duration_ms": _duration_ms(started),
            }

        fields = _context_fields()
        national_id = normalize_digits(fields["national_id"])
        full_name = normalize_name(fields["full_name"])
        dob = normalize_digits(fields["date_of_birth"])
        gender = fields["gender"]

        context = current_external_mock_context()
        assert context is not None and context.session is not None
        with platform_scope():
            row = (
                await context.session.execute(
                    select(MockGovRecord).where(MockGovRecord.national_id == national_id)
                )
            ).scalar_one_or_none()

        if scenario == GovernmentScenario.MISMATCH_NAME.value:
            full_name = _FAKE_NAME
        elif scenario == GovernmentScenario.MISMATCH_DOB.value:
            dob = _FAKE_DOB
        elif scenario == GovernmentScenario.MISMATCH_GENDER.value:
            gender = Gender.FEMALE.value if gender == Gender.MALE.value else Gender.MALE.value
        elif row is not None:
            # Only the fake registry row can override the claimed identity.
            full_name = normalize_name(row.full_name)
            dob = normalize_digits(row.date_of_birth)
            gender = row.gender

        return {
            "status": GovResultStatus.FOUND.value,
            "registered_full_name": full_name,
            "date_of_birth": dob,
            "gender": gender,
            "provider_name": _MOCK_NAME,
            "provider_version": _MOCK_VERSION,
            "duration_ms": _duration_ms(started),
        }


class MockBlacklistClient:
    """A fake sanctions screen backed by ``mock_blacklist_entries`` only."""

    provider_name = _MOCK_NAME
    provider_version = _MOCK_VERSION

    def __init__(self) -> None:
        self.service = ExternalService.BLACKLIST

    async def screen(self) -> Any:
        """Return a raw response; the invoker validates it before use."""
        started = perf_counter()
        scenario = _scenario()
        _raise_configured_error(scenario, government=False)
        meta = {
            "provider_name": _MOCK_NAME,
            "provider_version": _MOCK_VERSION,
            "duration_ms": _duration_ms(started),
        }
        if scenario == "invalid_response":
            # A MATCH without a descriptor is invalid.
            return {"status": BlacklistResultStatus.MATCH.value, "matches": [], **meta}
        if scenario == BlacklistScenario.ID_MATCH.value:
            return {
                "status": BlacklistResultStatus.MATCH.value,
                "matches": [
                    {
                        "list_type": BlacklistListType.CRIMINAL.value,
                        "match_type": BlacklistMatchType.ID_EXACT.value,
                    }
                ],
                **meta,
            }
        if scenario == BlacklistScenario.NAME_MATCH.value:
            return {
                "status": BlacklistResultStatus.MATCH.value,
                "matches": [
                    {
                        "list_type": BlacklistListType.FINANCIAL_COMPLIANCE.value,
                        "match_type": BlacklistMatchType.NAME_ONLY.value,
                    }
                ],
                **meta,
            }
        if scenario == BlacklistScenario.CLEAR.value:
            return {"status": BlacklistResultStatus.CLEAR.value, **meta}

        fields = _context_fields()
        national_id = normalize_digits(fields["national_id"])
        full_name = normalize_name(fields["full_name"])
        context = current_external_mock_context()
        assert context is not None and context.session is not None
        with platform_scope():
            rows = (await context.session.execute(select(MockBlacklistEntry))).scalars().all()
        exact_id = next((row for row in rows if row.national_id == national_id), None)
        exact_name = next(
            (
                row
                for row in rows
                if row.full_name is not None and normalize_name(row.full_name) == full_name
            ),
            None,
        )
        hit = exact_id or exact_name
        if hit is None:
            return {"status": BlacklistResultStatus.CLEAR.value, **meta}
        return {
            "status": BlacklistResultStatus.MATCH.value,
            "matches": [
                {
                    "list_type": hit.list_type,
                    "match_type": (
                        BlacklistMatchType.ID_EXACT.value
                        if exact_id is not None
                        else BlacklistMatchType.NAME_ONLY.value
                    ),
                }
            ],
            **meta,
        }


# Re-exported for type annotations in the invoker and stage telemetry.
AnyExternalClient = MockGovernmentClient | MockBlacklistClient
