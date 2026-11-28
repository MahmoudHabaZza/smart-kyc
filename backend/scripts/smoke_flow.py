"""Real-worker Step 9/10 smoke flow.

Usage (from the backend directory, with the Compose stack running):

    uv run --extra dev python scripts/smoke_flow.py happy
    uv run --extra dev python scripts/smoke_flow.py happy \
        --expect pending_manual_review --approval-threshold 0.99
    uv run --extra dev python scripts/smoke_flow.py blacklist_id_match
    uv run --extra dev python scripts/smoke_flow.py government_not_found
    uv run --extra dev python scripts/smoke_flow.py government_temporary_error
    uv run --extra dev python scripts/smoke_flow.py happy --ai-scenario low_quality

The script provisions a disposable bank, drives the real HTTP API with a mock
client, lets the real Celery workers execute Steps 7, 8, 9 and 10, and prints
only non-sensitive progress/evidence. It never calls a task coroutine directly.
Dev-only overrides use the same tenant-scoped tables as the CLI scenario tool.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
import uuid
from io import BytesIO
from typing import Any, cast

import httpx
from PIL import Image
from sqlalchemy import select

from app.ai.scenario_store import ALL_COMPONENTS
from app.ai.scenario_store import set_override as set_ai_override
from app.ai.scenarios import parse_scenario
from app.core.disclosure import internal_terms_in_payload
from app.core.enums import StageType
from app.core.errors import ErrorCode
from app.db.session import SessionFactory, engine
from app.db.tenancy import platform_scope, tenant_scope
from app.external.enums import ExternalService
from app.external.scenario_store import set_override
from app.modules.banks.service import create_api_key, create_bank
from app.modules.cases.models import CaseStatus, StageResult, VerificationCase
from app.modules.consent.notices import CONSENT_NOTICE_VERSION
from app.modules.decisions.models import Decision
from app.modules.scoring.defaults import DEFAULT_APPROVAL_THRESHOLD
from app.modules.scoring.models import ScoreEvaluation, ScoringConfig

API_BASE_URL = os.getenv("SMOKE_API_BASE_URL", "http://localhost:8000")
FULL_NAME = "Smoke Applicant"
DATE_OF_BIRTH = "1995-05-01"
ADDRESS = "12 Nile Street, Cairo"
NATIONAL_ID = "29505011412379"
GENDER = "male"
RETURN_URL = "https://smoke.example/return"

SCENARIOS: dict[str, dict[ExternalService, str]] = {
    "happy": {
        ExternalService.GOVERNMENT: "match",
        ExternalService.BLACKLIST: "clear",
    },
    "blacklist_id_match": {ExternalService.BLACKLIST: "id_match"},
    "government_not_found": {ExternalService.GOVERNMENT: "not_found"},
    "government_temporary_error": {ExternalService.GOVERNMENT: "temporary_error"},
}

EXPECTED_STATUS: dict[str, str] = {
    "happy": CaseStatus.VERIFIED.value,
    "blacklist_id_match": CaseStatus.REJECTED.value,
    "government_not_found": CaseStatus.PENDING_MANUAL_REVIEW.value,
    "government_temporary_error": CaseStatus.PENDING_MANUAL_REVIEW.value,
}

EXPECTED_REASON: dict[str, str] = {
    "happy": "",
    "blacklist_id_match": "BLACKLIST_MATCH",
    "government_not_found": "GOV_RECORD_NOT_FOUND",
    "government_temporary_error": "GOV_UNAVAILABLE",
}

FORBIDDEN_CLIENT_TOKENS = (
    "BLACKLIST_",
    "GOV_",
    "EXTERNAL_",
    "INCOMPLETE_",
    "SCORING_",
    "LOW_OVERALL_SCORE",
    "GATE_NOT_CLEAR",
    FULL_NAME,
    NATIONAL_ID,
)
CLIENT_PATH_PREFIX = "/client/"


def _png_bytes() -> bytes:
    image = Image.new("RGB", (640, 640), (48, 96, 144))
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


async def _request_json(
    client: httpx.AsyncClient,
    method: str,
    path: str,
    *,
    client_responses: list[Any] | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    response = await client.request(method, path, **kwargs)
    try:
        payload: Any = response.json()
    except ValueError:
        payload = {"text": response.text}
    if path.startswith(CLIENT_PATH_PREFIX):
        if client_responses is not None:
            client_responses.append(payload)
        leaked = internal_terms_in_payload(payload)
        if leaked:
            raise RuntimeError(f"Client response leaked internal automated terms: {leaked}")
    if response.status_code >= 400:
        raise RuntimeError(f"{method} {path} failed: {response.status_code} {response.text}")
    return cast("dict[str, Any]", payload)


async def _provision_bank(scenario: str) -> tuple[uuid.UUID, str]:
    """Create a unique bank and raw API key through the platform-scoped service."""
    async with SessionFactory() as session:
        with platform_scope():
            suffix = uuid.uuid4().hex[:8].upper()
            bank = await create_bank(
                session,
                name=f"Smoke Bank {scenario} {suffix}",
                code=f"S9{suffix}",
                allowed_redirect_urls=[RETURN_URL],
                default_language="en",
            )
            _, raw_key = await create_api_key(session, bank_id=bank.id, label="smoke-flow")
            await session.commit()
            return bank.id, raw_key


async def _set_scenario(
    bank_id: uuid.UUID, case_id: uuid.UUID, service: ExternalService, scenario: str
) -> None:
    async with SessionFactory() as session:
        with tenant_scope(bank_id):
            await set_override(
                session,
                bank_id=bank_id,
                case_id=case_id,
                service=service,
                scenario=scenario,
            )
            await session.commit()


async def _set_ai_scenario(bank_id: uuid.UUID, case_id: uuid.UUID, scenario: str | None) -> None:
    """Apply one dev-only mock AI scenario to every component for a case."""
    if scenario is None:
        return
    parsed = parse_scenario(scenario)
    async with SessionFactory() as session:
        with tenant_scope(bank_id):
            await set_ai_override(
                session,
                bank_id=bank_id,
                case_id=case_id,
                component=ALL_COMPONENTS,
                scenario=parsed.value,
            )
            await session.commit()


async def _set_approval_threshold(bank_id: uuid.UUID, threshold: float | None) -> None:
    """Override the bank's Step 10 approval threshold for one smoke run."""
    if threshold is None:
        return
    if not 0.0 <= threshold <= 1.0:
        raise RuntimeError("--approval-threshold must be between 0 and 1")
    async with SessionFactory() as session:
        with tenant_scope(bank_id):
            config = (
                await session.execute(select(ScoringConfig).where(ScoringConfig.bank_id == bank_id))
            ).scalar_one()
            config.approval_threshold = threshold
            await session.commit()


def _expected_status(scenario: str, expect: str | None) -> str:
    return expect if expect is not None else EXPECTED_STATUS[scenario]


def _expected_reason(
    *,
    scenario: str,
    expect: str | None,
    approval_threshold: float | None,
) -> str:
    """Infer the one reason code a smoke run should observe internally."""
    if expect == CaseStatus.VERIFIED.value:
        return EXPECTED_REASON["happy"]
    scenario_reason = EXPECTED_REASON[scenario]
    if scenario_reason:
        return scenario_reason
    if (
        expect == CaseStatus.PENDING_MANUAL_REVIEW.value
        and approval_threshold is not None
        and approval_threshold > DEFAULT_APPROVAL_THRESHOLD
    ):
        return ErrorCode.LOW_OVERALL_SCORE.value
    return ""


def _progress_subset(body: dict[str, Any]) -> dict[str, Any]:
    return {
        "case_status": body.get("case_status"),
        "current_step": body.get("current_step"),
        "automated_current_stage": body.get("automated_current_stage"),
        "verification_outcome": body.get("verification_outcome"),
    }


async def _poll(
    client: httpx.AsyncClient,
    token: str,
    label: str,
    predicate: Any,
    *,
    client_responses: list[Any],
    timeout_seconds: float = 180.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_seconds
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        body = await _request_json(
            client,
            "GET",
            "/client/session",
            headers={"Authorization": f"Bearer {token}"},
            client_responses=client_responses,
        )
        last = body
        if predicate(body):
            return body
        await asyncio.sleep(0.5)
    raise RuntimeError(f"Timed out waiting for {label}: {_progress_subset(last)}")


async def _evidence(bank_id: uuid.UUID, case_id: uuid.UUID) -> dict[str, Any]:
    async with SessionFactory() as session:
        with tenant_scope(bank_id):
            case = await session.get(VerificationCase, case_id)
            assert case is not None
            rows = (
                (await session.execute(select(StageResult).where(StageResult.case_id == case_id)))
                .scalars()
                .all()
            )
            decisions = (
                (await session.execute(select(Decision).where(Decision.case_id == case_id)))
                .scalars()
                .all()
            )
            evaluation = (
                await session.execute(
                    select(ScoreEvaluation).where(ScoreEvaluation.case_id == case_id)
                )
            ).scalar_one_or_none()
            order = {stage: index for index, stage in enumerate(StageType)}
            stages = sorted(rows, key=lambda row: order.get(row.stage, len(order)))
            attempts: dict[str, int] = {}
            for row in stages:
                for key in ("blacklist_attempts", "government_attempts"):
                    value = row.indicators.get(key)
                    if isinstance(value, int) and key not in attempts:
                        attempts[key] = value
            score_breakdown: dict[str, Any] | None = None
            if evaluation is not None:
                score_breakdown = {
                    "engine_version": evaluation.engine_version,
                    "outcome": evaluation.outcome.value,
                    "overall_score": evaluation.overall_score,
                    "component_scores": dict(evaluation.component_scores),
                    "normalized_weights": dict(evaluation.normalized_weights),
                    "thresholds": dict(evaluation.thresholds),
                    "reason_codes": list(evaluation.reason_codes),
                    "risk_indicators": list(evaluation.risk_indicators),
                }
            return {
                "stages": [row.stage.value for row in stages],
                "external_attempts": attempts,
                "blacklist_status": case.blacklist_status,
                "government_status": case.government_status,
                "decision_outcomes": [row.decision.value for row in decisions],
                "decision_reason_codes": [code for row in decisions for code in row.reason_codes],
                "score_evaluation": score_breakdown,
            }


_EXPECTED_OUTCOME = {
    CaseStatus.VERIFIED.value: "VERIFIED",
    CaseStatus.PENDING_MANUAL_REVIEW.value: "PENDING_REVIEW",
    CaseStatus.REJECTED.value: "VERIFICATION_REJECTED",
}
_STOP_STATUSES = frozenset(
    {
        CaseStatus.PENDING_MANUAL_REVIEW.value,
        CaseStatus.REJECTED.value,
        CaseStatus.VERIFIED.value,
        CaseStatus.RESUBMISSION_REQUIRED.value,
    }
)


async def _run(
    scenario: str,
    *,
    expect: str | None,
    ai_scenario: str | None,
    approval_threshold: float | None,
) -> dict[str, Any]:
    bank_id, raw_key = await _provision_bank(scenario)
    client_responses: list[Any] = []
    async with httpx.AsyncClient(base_url=API_BASE_URL, timeout=30.0) as client:
        created = await _request_json(
            client,
            "POST",
            "/bank/sessions",
            json={
                "client_reference": f"smoke-{scenario}-{uuid.uuid4()}",
                "return_url": RETURN_URL,
                "language": "en",
            },
            headers={"X-API-Key": raw_key},
        )
        redeemed = await _request_json(
            client,
            "POST",
            "/client/session/redeem",
            json={"launch_token": created["launch_token"]},
            client_responses=client_responses,
        )
        token = redeemed["access_token"]
        client_headers = {"Authorization": f"Bearer {token}"}
        await _request_json(
            client,
            "POST",
            "/client/consent",
            json={"decision": "accepted", "notice_version": CONSENT_NOTICE_VERSION},
            headers=client_headers,
            client_responses=client_responses,
        )
        personal = await _request_json(
            client,
            "POST",
            "/client/personal-info",
            json={
                "full_name": FULL_NAME,
                "date_of_birth": DATE_OF_BIRTH,
                "address": ADDRESS,
                "national_id": NATIONAL_ID,
                "gender": GENDER,
            },
            headers=client_headers,
            client_responses=client_responses,
        )
        case_id = uuid.UUID(personal["case_id"])

        for service, value in SCENARIOS[scenario].items():
            await _set_scenario(bank_id, case_id, service, value)
        await _set_ai_scenario(bank_id, case_id, ai_scenario)
        await _set_approval_threshold(bank_id, approval_threshold)

        image = _png_bytes()
        await _request_json(
            client,
            "POST",
            "/client/id-document",
            files={"file": ("id.png", image, "image/png")},
            headers=client_headers,
            client_responses=client_responses,
        )
        id_progress = await _poll(
            client,
            token,
            "ID stage to finish",
            lambda body: (
                body.get("case_status") == CaseStatus.ID_VERIFICATION_PASSED.value
                or body.get("case_status") in _STOP_STATUSES
            ),
            client_responses=client_responses,
            timeout_seconds=120.0,
        )
        final = id_progress
        if id_progress.get("case_status") == CaseStatus.ID_VERIFICATION_PASSED.value:
            await _request_json(
                client,
                "POST",
                "/client/biometric/start",
                headers=client_headers,
                client_responses=client_responses,
            )
            await _request_json(
                client,
                "POST",
                "/client/selfie",
                files={"file": ("selfie.png", image, "image/png")},
                headers=client_headers,
                client_responses=client_responses,
            )
            started = await _poll(
                client,
                token,
                "automated checks to start",
                lambda body: (
                    bool(body.get("automated_current_stage"))
                    or body.get("case_status") in _STOP_STATUSES
                ),
                client_responses=client_responses,
                timeout_seconds=120.0,
            )
            final = started
            if started.get("case_status") not in _STOP_STATUSES:
                expected_status = _expected_status(scenario, expect)
                final = await _poll(
                    client,
                    token,
                    "terminal decision outcome",
                    lambda body: body.get("case_status") == expected_status,
                    client_responses=client_responses,
                    timeout_seconds=180.0,
                )

    evidence = await _evidence(bank_id, case_id)
    for payload in client_responses:
        leaked_terms = internal_terms_in_payload(payload)
        if leaked_terms:
            raise RuntimeError(f"Client response leaked internal terms: {leaked_terms}")
    serialised = json.dumps(final, sort_keys=True)
    leaked = [token for token in FORBIDDEN_CLIENT_TOKENS if token in serialised]
    if leaked:
        raise RuntimeError("Client response leaked internal or personal data.")

    expected_status = _expected_status(scenario, expect)
    actual_status = final.get("case_status")
    if actual_status != expected_status:
        raise RuntimeError(f"Expected case status {expected_status}, got {actual_status}")
    expected_outcome = _EXPECTED_OUTCOME[expected_status]
    if final.get("verification_outcome") != expected_outcome:
        raise RuntimeError(
            f"Expected client outcome {expected_outcome}, got {final.get('verification_outcome')}"
        )

    expected_reason = _expected_reason(
        scenario=scenario,
        expect=expect,
        approval_threshold=approval_threshold,
    )
    reasons = [
        *evidence["decision_reason_codes"],
        *(
            (evidence["score_evaluation"] or {}).get("reason_codes", [])
            if evidence["score_evaluation"] is not None
            else []
        ),
    ]
    if expected_reason and expected_reason not in reasons:
        raise RuntimeError(f"Expected reason {expected_reason}, got {reasons}")
    if not expected_reason and reasons:
        raise RuntimeError(f"Unexpected decision reasons on happy path: {reasons}")

    return {
        "scenario": scenario,
        "bank_id": str(bank_id),
        "case_id": str(case_id),
        "expect": expected_status,
        "overrides": {
            "ai_scenario": ai_scenario,
            "approval_threshold": approval_threshold,
        },
        "client": _progress_subset(final),
        "client_response_keys": sorted(final),
        "client_responses_checked": len(client_responses),
        "internal_evidence": evidence,
        "tipping_off_check": "pass",
    }


async def _main(
    scenario: str,
    *,
    expect: str | None,
    ai_scenario: str | None,
    approval_threshold: float | None,
) -> dict[str, Any]:
    """Run one scenario and dispose pooled connections on the same event loop."""
    try:
        return await _run(
            scenario,
            expect=expect,
            ai_scenario=ai_scenario,
            approval_threshold=approval_threshold,
        )
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=sorted(SCENARIOS))
    parser.add_argument(
        "--expect",
        choices=sorted(_EXPECTED_OUTCOME),
        help="Override the default final case status for this scenario",
    )
    parser.add_argument(
        "--ai-scenario",
        help="Dev-only mock AI scenario applied to every component for this case",
    )
    parser.add_argument(
        "--approval-threshold",
        type=float,
        help="Dev-only per-bank Step 10 approval threshold in [0, 1]",
    )
    args = parser.parse_args()
    if args.ai_scenario is not None:
        parse_scenario(args.ai_scenario)  # fail fast with the shared allowed list
    result = asyncio.run(
        _main(
            args.scenario,
            expect=args.expect,
            ai_scenario=args.ai_scenario,
            approval_threshold=args.approval_threshold,
        )
    )
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
