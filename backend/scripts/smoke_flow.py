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
from datetime import UTC, datetime
from io import BytesIO
from typing import Any, cast
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

import httpx
from PIL import Image
from sqlalchemy import or_, select

from app.ai.scenario_store import ALL_COMPONENTS
from app.ai.scenario_store import set_override as set_ai_override
from app.ai.scenarios import parse_scenario
from app.core.config import get_settings
from app.core.disclosure import internal_terms_in_payload
from app.core.enums import StageType
from app.core.errors import ErrorCode
from app.db.session import SessionFactory, engine
from app.db.tenancy import platform_scope, tenant_scope
from app.external.enums import ExternalService
from app.external.scenario_store import set_override
from app.modules.banks.service import create_api_key, create_bank
from app.modules.cases.models import CaseStatus, StageResult, VerificationCase
from app.modules.client.security import create_client_token
from app.modules.consent.notices import CONSENT_NOTICE_VERSION
from app.modules.decisions.models import Decision
from app.modules.delivery.models import DecisionDelivery, DeliveryStatus
from app.modules.scoring.defaults import DEFAULT_APPROVAL_THRESHOLD
from app.modules.scoring.models import ScoreEvaluation, ScoringConfig
from app.modules.sessions.models import SessionStatus

API_BASE_URL = os.getenv("SMOKE_API_BASE_URL", "http://localhost:8000")
MOCK_BANK_BASE_URL = os.getenv("SMOKE_MOCK_BANK_URL", "http://mock_bank:9000")
FULL_NAME = "Smoke Applicant"
DATE_OF_BIRTH = "1995-05-01"
ADDRESS = "12 Nile Street, Cairo"
NATIONAL_ID = os.getenv("SMOKE_NATIONAL_ID", "29505011412379")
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
    # Consent is declined before a case exists; the signed CANCELLED decision
    # is delivered exactly like the other terminal outcomes.
    "consent_declined": {},
}

EXPECTED_OUTCOME: dict[str, str] = {
    "happy": "verified",
    "blacklist_id_match": "rejected",
    "government_not_found": "pending_manual_review",
    "government_temporary_error": "pending_manual_review",
    "consent_declined": "cancelled",
}

CASE_STATUS_FOR_OUTCOME: dict[str, str] = {
    "verified": CaseStatus.VERIFIED.value,
    "rejected": CaseStatus.REJECTED.value,
    "pending_manual_review": CaseStatus.PENDING_MANUAL_REVIEW.value,
}

CLIENT_OUTCOME_FOR_EXPECT: dict[str, str] = {
    "verified": "VERIFIED",
    "rejected": "VERIFICATION_REJECTED",
    "pending_manual_review": "PENDING_REVIEW",
    # A declined applicant has no case, so only the generic NONE is shown.
    "cancelled": "NONE",
}

EXPECTED_REASON: dict[str, str] = {
    "happy": "",
    "blacklist_id_match": "BLACKLIST_MATCH",
    "government_not_found": "GOV_RECORD_NOT_FOUND",
    "government_temporary_error": "GOV_UNAVAILABLE",
    "consent_declined": ErrorCode.CONSENT_DECLINED.value,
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
MOCK_CALLBACK_URL = "http://mock_bank:9000/webhook"


def _png_bytes() -> bytes:
    image = Image.new("RGB", (640, 640), (48, 96, 144))
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _mask_launch_link(url: str) -> str:
    parsed = urlsplit(url)
    query = parse_qs(parsed.query, keep_blank_values=True)
    token_values = query.get("token", [])
    if token_values:
        token_values[0] = f"{token_values[0][:4]}****"
        query["token"] = token_values
    return urlunsplit(
        (parsed.scheme, parsed.netloc, parsed.path, urlencode(query, doseq=True, safe="*"), "")
    )


def _safe_smoke_output(value: Any, *, field_name: str = "") -> Any:
    if field_name.lower() in {"signature", "launch_token", "access_token", "api_key"}:
        return "[REDACTED]"
    if field_name.lower() == "verification_url" and isinstance(value, str):
        return _mask_launch_link(value)
    if isinstance(value, dict):
        return {key: _safe_smoke_output(item, field_name=key) for key, item in value.items()}
    if isinstance(value, list):
        return [_safe_smoke_output(item, field_name=field_name) for item in value]
    return value


async def _request_json(
    client: httpx.AsyncClient,
    method: str,
    path: str,
    *,
    client_responses: list[Any] | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    response = await client.request(method, path, **kwargs)
    if os.getenv("LOAD_CHECK") == "1":
        print(
            f"load_stage=request:{method}:{path}:http={response.status_code}",
            flush=True,
        )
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
        raise RuntimeError(f"{method} {path} failed with HTTP {response.status_code}.")
    return cast("dict[str, Any]", payload)


async def _provision_bank(scenario: str, *, via_mock_bank: bool) -> tuple[uuid.UUID, str]:
    """Create a unique bank and raw API key through the platform-scoped service."""
    async with SessionFactory() as session:
        with platform_scope():
            suffix = uuid.uuid4().hex[:8].upper()
            bank = await create_bank(
                session,
                name=f"Smoke Bank {scenario} {suffix}",
                code=f"S9{suffix}",
                allowed_redirect_urls=[RETURN_URL],
                callback_url=MOCK_CALLBACK_URL if via_mock_bank else None,
                default_language="en",
            )
            _, raw_key = await create_api_key(session, bank_id=bank.id, label="smoke-flow")
            await session.commit()
            return bank.id, raw_key


async def _register_mock_application(
    client_reference: str, webhook_down: int, *, api_key: str
) -> dict[str, Any]:
    """Register the opaque application and arm dev-only webhook failures."""
    async with httpx.AsyncClient(base_url=MOCK_BANK_BASE_URL, timeout=10.0) as client:
        response = await client.post(
            "/applications",
            json={
                "client_reference": client_reference,
                "failures_remaining": webhook_down,
                "return_url": RETURN_URL,
            },
            headers={"X-Platform-API-Key": api_key},
        )
    if response.status_code >= 400:
        raise RuntimeError(
            f"Mock bank application registration failed with HTTP {response.status_code}."
        )
    payload: dict[str, Any] = response.json()
    return payload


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


def _expected_outcome(scenario: str, expect: str | None) -> str:
    return expect if expect is not None else EXPECTED_OUTCOME[scenario]


def _expected_reason(
    *,
    scenario: str,
    expect: str,
    approval_threshold: float | None,
) -> str:
    """Infer the one reason code a smoke run should observe internally."""
    scenario_reason = EXPECTED_REASON[scenario]
    if scenario_reason:
        return scenario_reason
    if (
        expect == "pending_manual_review"
        and approval_threshold is not None
        and approval_threshold > DEFAULT_APPROVAL_THRESHOLD
    ):
        return ErrorCode.LOW_OVERALL_SCORE.value
    return ""


def _progress_subset(body: dict[str, Any]) -> dict[str, Any]:
    return {
        "session_status": body.get("session_status"),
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
    if os.getenv("LOAD_CHECK") == "1":
        print(f"load_stage=wait:{label}", flush=True)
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


async def _evidence(
    bank_id: uuid.UUID, session_id: uuid.UUID, case_id: uuid.UUID | None
) -> dict[str, Any]:
    """Collect platform-side evidence without ever logging payload bytes."""
    async with SessionFactory() as session:
        with tenant_scope(bank_id):
            case = await session.get(VerificationCase, case_id) if case_id is not None else None
            rows = (
                (await session.execute(select(StageResult).where(StageResult.case_id == case_id)))
                .scalars()
                .all()
                if case_id is not None
                else []
            )
            # Case-based decisions (including unsigned manual reviews) may not
            # carry session_id; consent declines have no case_id. Collect both.
            decision_filters = [Decision.session_id == session_id]
            if case_id is not None:
                decision_filters.append(Decision.case_id == case_id)
            decisions = (
                (await session.execute(select(Decision).where(or_(*decision_filters))))
                .scalars()
                .all()
            )
            decision_ids = [row.id for row in decisions]
            deliveries = (
                (
                    await session.execute(
                        select(DecisionDelivery).where(
                            DecisionDelivery.decision_id.in_(decision_ids)
                        )
                    )
                )
                .scalars()
                .all()
                if decision_ids
                else []
            )
            evaluation = (
                (
                    await session.execute(
                        select(ScoreEvaluation).where(ScoreEvaluation.case_id == case_id)
                    )
                ).scalar_one_or_none()
                if case_id is not None
                else None
            )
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
                "blacklist_status": case.blacklist_status if case is not None else None,
                "government_status": case.government_status if case is not None else None,
                "decision_ids": [str(value) for value in decision_ids],
                "decision_outcomes": [row.decision.value for row in decisions],
                "decision_kids": [row.signing_kid or "" for row in decisions],
                "decision_reason_codes": [code for row in decisions for code in row.reason_codes],
                "score_evaluation": score_breakdown,
                "deliveries": [
                    {
                        "delivery_id": str(row.id),
                        "status": row.status.value,
                        "attempts": row.attempts,
                        "last_status_code": row.last_status_code,
                        "error_code": row.error_code,
                    }
                    for row in deliveries
                ],
            }


_STOP_STATUSES = frozenset(
    {
        CaseStatus.PENDING_MANUAL_REVIEW.value,
        CaseStatus.REJECTED.value,
        CaseStatus.VERIFIED.value,
        CaseStatus.RESUBMISSION_REQUIRED.value,
    }
)


def _iso_utc_now() -> str:
    """Return a microsecond UTC timestamp ending in ``Z``."""
    return datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


async def _wait_for_mock_decision(
    session_id: str, *, timeout_seconds: float = 150.0
) -> dict[str, Any]:
    """Poll the independent receiver until the signed webhook is accepted."""
    deadline = time.monotonic() + timeout_seconds
    async with httpx.AsyncClient(base_url=MOCK_BANK_BASE_URL, timeout=10.0) as mock_client:
        while time.monotonic() < deadline:
            response = await mock_client.get(f"/decisions/{session_id}")
            if response.status_code == 200:
                body: dict[str, Any] = response.json()
                return body
            if response.status_code >= 400 and response.status_code != 404:
                raise RuntimeError(f"Mock bank lookup failed with HTTP {response.status_code}.")
            await asyncio.sleep(0.5)
    raise RuntimeError(f"Timed out waiting for mock bank decision {session_id}")


async def _pull_non_final_state(
    client: httpx.AsyncClient,
    session_id: uuid.UUID,
    raw_key: str,
    *,
    allow_pending: bool = False,
) -> dict[str, Any]:
    """Prove a non-final pull carries no signed payload or signature."""
    body = await _request_json(
        client,
        "GET",
        f"/bank/sessions/{session_id}/decision",
        headers={"X-API-Key": raw_key},
    )
    allowed_states = {"PENDING_REVIEW", "PENDING"} if allow_pending else {"PENDING_REVIEW"}
    if body.get("state") not in allowed_states:
        expected = ", ".join(sorted(allowed_states))
        raise RuntimeError(f"Expected {expected} pull, got {body.get('state')}")
    if "payload" in body or "signature" in body:
        raise RuntimeError("A non-final pull disclosed signed decision material.")
    return body


async def _pull_final_state(session_id: uuid.UUID, raw_key: str) -> dict[str, Any]:
    """Prove the bank pull endpoint returns the signed terminal decision."""
    async with httpx.AsyncClient(base_url=API_BASE_URL, timeout=30.0) as client:
        body = await _request_json(
            client,
            "GET",
            f"/bank/sessions/{session_id}/decision",
            headers={"X-API-Key": raw_key},
        )
    if body.get("state") != "FINAL" or not body.get("payload") or not body.get("signature"):
        raise RuntimeError("FINAL pull did not include the signed decision payload and signature.")
    return body


async def _tamper_check(decision: dict[str, Any]) -> dict[str, Any]:
    """Send a modified body with the original signature and prove rejection."""
    payload = dict(decision["payload"])
    original_outcome = str(payload["outcome"])
    # Keep the canonical shape valid so the request reaches signature checking:
    # reason_codes are only allowed for rejected/cancelled payloads.
    if original_outcome == "rejected":
        payload["outcome"] = "cancelled"
    elif original_outcome == "cancelled":
        payload["outcome"] = "rejected"
    elif original_outcome == "verified":
        payload["outcome"] = "pending_manual_review"
    else:
        payload["outcome"] = "verified"
    body = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )
    headers = {
        "X-EKYC-Decision-Id": str(payload["decision_id"]),
        "X-EKYC-Delivery-Id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"smoke-tamper-{uuid.uuid4()}")),
        "X-EKYC-Timestamp": _iso_utc_now(),
        "X-EKYC-Kid": str(decision["kid"]),
        "X-EKYC-Signature": str(decision["signature"]),
        "X-EKYC-Nonce": str(payload["nonce"]),
    }
    async with httpx.AsyncClient(base_url=MOCK_BANK_BASE_URL, timeout=10.0) as mock_client:
        response = await mock_client.post("/webhook", content=body, headers=headers)
        if response.status_code != 401:
            raise RuntimeError(f"Tampered webhook was not rejected: {response.status_code}")
        code = response.json().get("error", {}).get("code")
        if code != "SIGNATURE_INVALID":
            raise RuntimeError(f"Tampered webhook failed with unexpected code: {code}")
        after = await mock_client.get(f"/decisions/{decision['session_id']}")
        if after.status_code != 200 or after.json()["outcome"] != original_outcome:
            raise RuntimeError("Tampered webhook changed the stored decision.")
    return {
        "status": "pass",
        "http_status": response.status_code,
        "error_code": code,
        "stored_outcome_unchanged": True,
    }


async def _run(
    scenario: str,
    *,
    expect: str | None,
    ai_scenario: str | None,
    approval_threshold: float | None,
    via_mock_bank: bool,
    tamper_check: bool,
    webhook_down: int,
    review_smoke: bool = False,
    requeue_failed: bool = False,
) -> dict[str, Any]:
    outcome = _expected_outcome(scenario, expect)
    client_reference = f"smoke-{scenario}-{uuid.uuid4()}"
    bank_id, raw_key = await _provision_bank(scenario, via_mock_bank=via_mock_bank)
    registration: dict[str, Any] | None = None
    if via_mock_bank:
        registration = await _register_mock_application(
            client_reference, webhook_down, api_key=raw_key
        )

    client_responses: list[Any] = []
    case_id: uuid.UUID | None = None
    pull_state: dict[str, Any] | None = None
    async with httpx.AsyncClient(base_url=API_BASE_URL, timeout=30.0) as client:
        if registration is not None:
            launch = urlsplit(str(registration["verification_url"]))
            launch_tokens = parse_qs(launch.query).get("token", [])
            if len(launch_tokens) != 1:
                raise RuntimeError("Mock bank returned an invalid verification link.")
            created = {
                "session_id": registration["session_id"],
                "launch_token": launch_tokens[0],
            }
            client_reference = registration["client_reference"]
        else:
            created = await _request_json(
                client,
                "POST",
                "/bank/sessions",
                json={
                    "client_reference": client_reference,
                    "return_url": RETURN_URL,
                    "language": "en",
                },
                headers={"X-API-Key": raw_key},
            )
        session_id = uuid.UUID(created["session_id"])
        redeemed = await _request_json(
            client,
            "POST",
            "/client/session/redeem",
            json={"launch_token": created["launch_token"]},
            client_responses=client_responses,
        )
        token = redeemed["access_token"]
        client_headers = {"Authorization": f"Bearer {token}"}

        if scenario == "consent_declined":
            await _request_json(
                client,
                "POST",
                "/client/consent",
                json={"decision": "declined", "notice_version": CONSENT_NOTICE_VERSION},
                headers=client_headers,
                client_responses=client_responses,
            )
            final = await _poll(
                client,
                token,
                "cancelled session and untrusted redirect",
                lambda body: (
                    body.get("session_status") == SessionStatus.CANCELLED_CONSENT_DECLINED.value
                    and bool((body.get("redirect") or {}).get("redirect_url"))
                ),
                client_responses=client_responses,
                timeout_seconds=120.0,
            )
        else:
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
            if review_smoke:
                # Exhaust retryable ID failures through the public client flow
                # so the live review smoke reaches a real ID-origin review task.
                for _ in range(get_settings().max_stage_attempts):
                    if id_progress.get("case_status") != CaseStatus.RESUBMISSION_REQUIRED.value:
                        break
                    await _request_json(
                        client,
                        "POST",
                        "/client/id-document",
                        files={"file": ("id-resubmission.png", image, "image/png")},
                        headers=client_headers,
                        client_responses=client_responses,
                    )
                    id_progress = await _poll(
                        client,
                        token,
                        "ID resubmission to enter its worker stage",
                        lambda body: (
                            body.get("case_status") != CaseStatus.RESUBMISSION_REQUIRED.value
                        ),
                        client_responses=client_responses,
                        timeout_seconds=120.0,
                    )
                    if (
                        id_progress.get("case_status")
                        == CaseStatus.ID_VERIFICATION_IN_PROGRESS.value
                    ):
                        id_progress = await _poll(
                            client,
                            token,
                            "ID resubmission stage to finish",
                            lambda body: body.get("case_status") in _STOP_STATUSES,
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
                    expected_status = CASE_STATUS_FOR_OUTCOME[outcome]
                    final = await _poll(
                        client,
                        token,
                        "terminal decision outcome",
                        lambda body: body.get("case_status") == expected_status,
                        client_responses=client_responses,
                        timeout_seconds=180.0,
                    )
        if via_mock_bank and outcome == "pending_manual_review":
            # The bank API client is still open here; a pending review has
            # no signed delivery for the mock receiver to verify.
            pull_state = await _pull_non_final_state(
                client, session_id, raw_key, allow_pending=review_smoke
            )

    for payload in client_responses:
        leaked_terms = internal_terms_in_payload(payload)
        if leaked_terms:
            raise RuntimeError(f"Client response leaked internal terms: {leaked_terms}")
    serialised = json.dumps(final, sort_keys=True)
    leaked = [term for term in FORBIDDEN_CLIENT_TOKENS if term in serialised]
    if leaked:
        raise RuntimeError("Client response leaked internal or personal data.")

    expected_client_outcome = CLIENT_OUTCOME_FOR_EXPECT[outcome]
    if final.get("verification_outcome") != expected_client_outcome:
        raise RuntimeError(
            f"Expected client outcome {expected_client_outcome}, "
            f"got {final.get('verification_outcome')}"
        )
    redirect_info = final.get("redirect")
    if not isinstance(redirect_info, dict) or not redirect_info.get("redirect_url"):
        raise RuntimeError("Client response has no untrusted redirect hint.")
    redirect_url = str(redirect_info["redirect_url"])
    query = parse_qs(urlsplit(redirect_url).query)
    # The redirect uses the short untrusted outcome vocabulary; manual review
    # is not a decision outcome exposed to the applicant's browser.
    expected_redirect_outcome = "pending_review" if outcome == "pending_manual_review" else outcome
    if query != {"session_id": [str(session_id)], "outcome": [expected_redirect_outcome]}:
        raise RuntimeError(f"Unexpected client redirect query: {query}")

    evidence = await _evidence(bank_id, session_id, case_id)
    expected_reason = (
        None
        if review_smoke
        else _expected_reason(
            scenario=scenario,
            expect=outcome,
            approval_threshold=approval_threshold,
        )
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
    if not review_smoke and not expected_reason and reasons:
        raise RuntimeError(f"Unexpected decision reasons on happy path: {reasons}")

    mock_decision: dict[str, Any] | None = None
    pull_final: dict[str, Any] | None = None
    tamper_result: dict[str, Any] | None = None
    outage_delivery_status: str | None = None
    delivery_requeue_status: str | None = None
    if via_mock_bank and outcome != "pending_manual_review":
        if requeue_failed:
            settings = get_settings()
            retry_wait = sum(
                min(
                    settings.delivery_backoff_base_seconds * (2**attempt),
                    settings.delivery_backoff_max_seconds,
                )
                for attempt in range(settings.delivery_max_attempts - 1)
            )
            # Celery beat polls the outbox periodically, so every retry can
            # arrive up to one scan interval after its backoff expires.
            scan_wait = settings.delivery_scan_seconds * settings.delivery_max_attempts
            deadline = time.monotonic() + retry_wait + scan_wait + 30
            while time.monotonic() < deadline:
                evidence = await _evidence(bank_id, session_id, case_id)
                statuses = [row["status"] for row in evidence["deliveries"]]
                if statuses and statuses[0] in {"permanent_failure", "expired"}:
                    outage_delivery_status = statuses[0]
                    break
                await asyncio.sleep(0.5)
            if outage_delivery_status is None:
                raise RuntimeError("Outage smoke did not reach a terminal delivery failure.")
            pull_final = await _pull_final_state(session_id, raw_key)
            await _register_mock_application(client_reference, 0, api_key=raw_key)
            decision_id = uuid.UUID(evidence["decision_ids"][0])
            from app.modules.delivery.cli import requeue as requeue_delivery

            requeued_status = await requeue_delivery(decision_id)
            if requeued_status is not DeliveryStatus.SENT:
                raise RuntimeError(f"Delivery requeue ended in {requeued_status}.")
            delivery_requeue_status = requeued_status.value
            mock_decision = await _wait_for_mock_decision(str(session_id))
        else:
            mock_decision = await _wait_for_mock_decision(str(session_id))
        if mock_decision.get("signature_verified") is not True:
            raise RuntimeError("Mock bank did not verify the decision signature.")
        if mock_decision.get("outcome") != outcome:
            raise RuntimeError(
                f"Expected mock bank outcome {outcome}, got {mock_decision.get('outcome')}"
            )
        if mock_decision.get("kid") not in evidence["decision_kids"]:
            raise RuntimeError("Mock bank kid does not match the platform decision.")
        pull_final = await _pull_final_state(session_id, raw_key)
        delivery_ids = {row["delivery_id"] for row in evidence["deliveries"]}
        if mock_decision.get("delivery_id") not in delivery_ids:
            raise RuntimeError("Mock bank delivery id does not match the platform outbox.")
        if not requeue_failed and int(mock_decision.get("delivery_attempts", 0)) < webhook_down + 1:
            raise RuntimeError("Webhook-down injection was not retried to success.")
        if tamper_check:
            tamper_result = await _tamper_check(mock_decision)

    platform_attempts = max((int(row["attempts"]) for row in evidence["deliveries"]), default=0)
    mock_attempts = int(mock_decision["delivery_attempts"]) if mock_decision else 0
    return {
        "scenario": scenario,
        "outcome": outcome,
        "bank_id": str(bank_id),
        "session_id": str(session_id),
        "case_id": str(case_id) if case_id is not None else None,
        "via_mock_bank": via_mock_bank,
        "webhook_down": webhook_down,
        "mock_application": (
            {
                **registration,
                "verification_url": _mask_launch_link(str(registration["verification_url"])),
            }
            if registration is not None
            else None
        ),
        "kid": mock_decision["kid"] if mock_decision else None,
        "signature_verified": (mock_decision["signature_verified"] if mock_decision else None),
        "delivery_attempts": max(platform_attempts, mock_attempts),
        "client_redirect_url": redirect_url,
        "client": _progress_subset(final),
        "client_response_keys": sorted(final),
        "client_responses_checked": len(client_responses),
        "internal_evidence": evidence,
        "mock_bank_decision": mock_decision,
        "pull_state": pull_state,
        "pull_final": pull_final,
        "delivery_status_before_requeue": outage_delivery_status,
        "delivery_requeue_status": delivery_requeue_status,
        "tamper_check": tamper_result,
        "tipping_off_check": "pass",
    }


async def _create_pull_key(bank_id: uuid.UUID) -> str:
    """Create an additional short-lived smoke bank key for final pull proof."""
    async with SessionFactory() as session:
        with platform_scope():
            _, raw_key = await create_api_key(session, bank_id=bank_id, label="review-smoke-pull")
            await session.commit()
            return raw_key


async def _run_review(
    scenario: str,
    *,
    action: str,
    ai_scenario: str | None,
    review_blacklist_flip: bool,
) -> dict[str, Any]:
    """Drive one complete review action over HTTP and verify the bank result."""
    pending = await _run(
        scenario,
        expect="pending_manual_review",
        ai_scenario=ai_scenario,
        approval_threshold=None,
        via_mock_bank=True,
        tamper_check=False,
        webhook_down=0,
        review_smoke=True,
    )
    bank_id = uuid.UUID(str(pending["bank_id"]))
    case_id = uuid.UUID(str(pending["case_id"]))
    session_id = uuid.UUID(str(pending["session_id"]))
    reviewer_password = f"Smk!{uuid.uuid4().hex}"
    reviewer_email = f"reviewer-{uuid.uuid4().hex[:12]}@smoke.invalid"
    from app.modules.auth.cli import _create_reviewer

    reviewer_id = await _create_reviewer(bank_id, reviewer_email, reviewer_password)
    async with httpx.AsyncClient(base_url=API_BASE_URL, timeout=30.0) as client:
        login = await _request_json(
            client,
            "POST",
            "/auth/login",
            json={"email": reviewer_email, "password": reviewer_password},
        )
        reviewer_headers = {"Authorization": f"Bearer {login['access_token']}"}
        queue = await _request_json(client, "GET", "/review/cases", headers=reviewer_headers)
        detail = await _request_json(
            client, "GET", f"/review/cases/{case_id}", headers=reviewer_headers
        )
        if not any(item["case_id"] == str(case_id) for item in queue["items"]):
            raise RuntimeError("The pending case was missing from the review queue.")

        if review_blacklist_flip:
            await _set_scenario(bank_id, case_id, ExternalService.BLACKLIST, "id_match")
        if action == "request-resubmission":
            group = "biometric" if detail["task"]["origin"] == "biometric" else "id"
            path = f"/review/cases/{case_id}/request-resubmission"
            body = {"group": group, "justification": "A new capture is needed for review."}
        else:
            path = f"/review/cases/{case_id}/{action}"
            body = {"justification": "Reviewed the evidence and recorded the decision."}
        result = await _request_json(client, "POST", path, headers=reviewer_headers, json=body)

        client_token = create_client_token(session_id)
        client_headers = {"Authorization": f"Bearer {client_token}"}
        review_client_responses: list[Any] = []
        if action == "approve" and detail["task"]["origin"] == "id" and not review_blacklist_flip:
            if result.get("status") == CaseStatus.ID_VERIFICATION_IN_PROGRESS.value:
                final_progress = await _poll(
                    client,
                    client_token,
                    "reviewed ID case to finish portrait extraction",
                    lambda body: (
                        body.get("case_status")
                        in {CaseStatus.ID_VERIFICATION_PASSED.value, *(_STOP_STATUSES)}
                    ),
                    client_responses=review_client_responses,
                    timeout_seconds=120.0,
                )
                if final_progress.get("case_status") != CaseStatus.ID_VERIFICATION_PASSED.value:
                    raise RuntimeError("Reviewed ID case did not produce an active portrait.")
            # Re-enable a clean biometric mock after the targeted ID-forgery scenario.
            await _set_ai_scenario(bank_id, case_id, "happy")
            await _request_json(
                client,
                "POST",
                "/client/biometric/start",
                headers=client_headers,
                client_responses=review_client_responses,
            )
            await _request_json(
                client,
                "POST",
                "/client/selfie",
                files={"file": ("selfie.png", _png_bytes(), "image/png")},
                headers=client_headers,
                client_responses=review_client_responses,
            )
            final_progress = await _poll(
                client,
                client_token,
                "approved ID case to reach terminal verification",
                lambda body: (
                    body.get("case_status")
                    in {CaseStatus.VERIFIED.value, CaseStatus.REJECTED.value}
                ),
                client_responses=review_client_responses,
                timeout_seconds=180.0,
            )
        else:
            final_progress = await _request_json(
                client,
                "GET",
                "/client/session",
                headers=client_headers,
                client_responses=review_client_responses,
            )
        for response_payload in review_client_responses:
            leaked = internal_terms_in_payload(response_payload)
            if leaked:
                raise RuntimeError(f"Client response leaked review internals: {leaked}")
            rendered = json.dumps(response_payload, sort_keys=True).lower()
            if any(
                term in rendered
                for term in ("review_reason_codes", "test_review", "manual_rejection")
            ):
                raise RuntimeError("Client response exposed review-only reason information.")
        expected_action = (
            "CAPTURE_NEW_SELFIE"
            if detail["task"]["origin"] == "biometric"
            else "UPLOAD_NEW_ID_IMAGE"
        )
        if (
            action == "request-resubmission"
            and final_progress.get("required_action") != expected_action
        ):
            raise RuntimeError("Client did not receive the generic resubmission action.")

    cross_bank_id, _ = await _provision_bank("cross-bank-review", via_mock_bank=False)
    cross_email = f"reviewer-{uuid.uuid4().hex[:12]}@smoke.invalid"
    cross_password = f"Smk!{uuid.uuid4().hex}"
    await _create_reviewer(cross_bank_id, cross_email, cross_password)
    async with httpx.AsyncClient(base_url=API_BASE_URL, timeout=30.0) as client:
        cross_login = await _request_json(
            client,
            "POST",
            "/auth/login",
            json={"email": cross_email, "password": cross_password},
        )
        cross = await client.get(
            f"/review/cases/{case_id}",
            headers={"Authorization": f"Bearer {cross_login['access_token']}"},
        )
    if cross.status_code != 404:
        raise RuntimeError(f"Cross-bank reviewer received {cross.status_code}, expected 404.")

    mock_decision = None
    bank_pull = None
    expected_final = action != "request-resubmission"
    if expected_final:
        mock_decision = await _wait_for_mock_decision(str(session_id))
        detail_url = f"/decisions/{session_id}"
        async with httpx.AsyncClient(base_url=MOCK_BANK_BASE_URL, timeout=10.0) as mock:
            response = await mock.get(detail_url)
            if response.status_code != 200:
                raise RuntimeError("Mock bank did not store the signed review decision.")
            mock_detail = response.json()
        if mock_detail["signature_verified"] is not True:
            raise RuntimeError("Mock bank did not verify the reviewer decision signature.")
        if mock_detail["payload"].get("decision_source") != "manual":
            raise RuntimeError("Signed review decision is missing decision_source=manual.")
        if action == "reject" and mock_detail["payload"].get("reason_codes") != [
            "MANUAL_REJECTION"
        ]:
            raise RuntimeError("Reviewer rejection did not carry MANUAL_REJECTION.")
        pull_key = await _create_pull_key(bank_id)
        async with httpx.AsyncClient(base_url=API_BASE_URL, timeout=20.0) as client:
            bank_pull = await _request_json(
                client,
                "GET",
                f"/bank/sessions/{session_id}/decision",
                headers={"X-API-Key": pull_key},
            )
        if (
            bank_pull.get("state") != "FINAL"
            or not bank_pull.get("payload")
            or not bank_pull.get("signature")
        ):
            raise RuntimeError("Bank pull did not return the signed FINAL review decision.")

    if review_blacklist_flip and result.get("status") != CaseStatus.REJECTED.value:
        raise RuntimeError("Blacklist flip did not reject the review approval.")
    return {
        "scenario": scenario,
        "requested_action": action,
        "bank_id": str(bank_id),
        "case_id": str(case_id),
        "session_id": str(session_id),
        "reviewer_id": str(reviewer_id),
        "queue_item_count": len(queue["items"]),
        "origin": detail["task"]["origin"],
        "action_result": result,
        "client_progress": _progress_subset(final_progress),
        "client_required_action": final_progress.get("required_action"),
        "client_tipping_off_check": "pass",
        "client_responses_checked_after_action": len(review_client_responses),
        "mock_bank_decision": mock_decision,
        "bank_pull_final": bank_pull,
        "cross_bank_status": cross.status_code,
    }


async def _main(
    scenario: str,
    *,
    expect: str | None,
    ai_scenario: str | None,
    approval_threshold: float | None,
    via_mock_bank: bool,
    tamper_check: bool,
    webhook_down: int,
    requeue_failed: bool,
) -> dict[str, Any]:
    """Run one scenario and dispose pooled connections on the same event loop."""
    try:
        return await _run(
            scenario,
            expect=expect,
            ai_scenario=ai_scenario,
            approval_threshold=approval_threshold,
            via_mock_bank=via_mock_bank,
            tamper_check=tamper_check,
            webhook_down=webhook_down,
            requeue_failed=requeue_failed,
        )
    finally:
        await engine.dispose()


async def _main_review(
    scenario: str,
    *,
    action: str,
    ai_scenario: str | None,
    review_blacklist_flip: bool,
) -> dict[str, Any]:
    """Run reviewer work and dispose DB connections on this event loop."""
    try:
        return await _run_review(
            scenario,
            action=action,
            ai_scenario=ai_scenario,
            review_blacklist_flip=review_blacklist_flip,
        )
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=sorted(SCENARIOS))
    parser.add_argument(
        "--expect",
        choices=sorted(CLIENT_OUTCOME_FOR_EXPECT),
        help="Override the default final signed outcome for this scenario",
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
    parser.add_argument(
        "--via-mock-bank",
        action="store_true",
        help="Provision the dev mock bank callback and verify its accepted decision",
    )
    parser.add_argument(
        "--tamper-check",
        action="store_true",
        help="Prove the mock bank rejects a modified body with the original signature",
    )
    parser.add_argument(
        "--webhook-down",
        type=int,
        default=0,
        metavar="N",
        help="Dev-only: make the mock bank return 503 for the first N attempts",
    )
    parser.add_argument(
        "--review",
        choices=("approve", "reject", "request-resubmission"),
        help="Run this pending case through the reviewer queue and selected action",
    )
    parser.add_argument(
        "--review-blacklist-flip",
        action="store_true",
        help="Dev-only: return a blacklist match at approval time and prove safe rejection",
    )
    parser.add_argument(
        "--requeue-failed",
        action="store_true",
        help="Dev-only outage proof: wait for permanent failure, requeue, and verify recovery",
    )
    args = parser.parse_args()
    if args.ai_scenario is not None:
        parse_scenario(args.ai_scenario)  # fail fast with the shared allowed list
    if args.webhook_down < 0:
        parser.error("--webhook-down cannot be negative")
    if args.webhook_down > 20:
        parser.error("--webhook-down cannot exceed the mock bank limit of 20")
    if args.webhook_down and not args.via_mock_bank:
        parser.error("--webhook-down requires --via-mock-bank")
    if args.tamper_check and not args.via_mock_bank:
        parser.error("--tamper-check requires --via-mock-bank")
    if args.review_blacklist_flip and args.review != "approve":
        parser.error("--review-blacklist-flip requires --review approve")
    if args.requeue_failed and (not args.via_mock_bank or args.webhook_down < 1):
        parser.error("--requeue-failed requires --via-mock-bank and --webhook-down N")
    if args.review:
        result = asyncio.run(
            _main_review(
                args.scenario,
                action=args.review,
                ai_scenario=args.ai_scenario,
                review_blacklist_flip=args.review_blacklist_flip,
            )
        )
    else:
        result = asyncio.run(
            _main(
                args.scenario,
                expect=args.expect,
                ai_scenario=args.ai_scenario,
                approval_threshold=args.approval_threshold,
                via_mock_bank=args.via_mock_bank,
                tamper_check=args.tamper_check,
                webhook_down=args.webhook_down,
                requeue_failed=args.requeue_failed,
            )
        )
    print(json.dumps(_safe_smoke_output(result), sort_keys=True))


if __name__ == "__main__":
    main()
