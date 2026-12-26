"""Dev-only FastAPI receiver implementing the signed webhook contract."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import uuid4

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from mock_bank.settings import MockBankSettings
from mock_bank.store import (
    DecisionConflictError,
    DecisionRecord,
    MockBankStore,
)
from mock_bank.verifier import JwksCache, VerificationError, verify_webhook

CLIENT_REFERENCE_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,254}$"


@dataclass(frozen=True)
class MockBankContext:
    """All collaborators for one request; tests replace this dependency."""

    settings: MockBankSettings
    store: MockBankStore
    jwks: JwksCache
    platform_transport: httpx.AsyncBaseTransport | None = None


@lru_cache(maxsize=1)
def get_context() -> MockBankContext:
    """Build the process-wide receiver context from the environment."""
    settings = MockBankSettings.from_env()
    settings.validate()
    store = MockBankStore(settings.db_path)
    store.initialize()
    return MockBankContext(
        settings=settings,
        store=store,
        jwks=JwksCache(settings.jwks_url, settings.jwks_cache_seconds),
    )


class ApplicationRequest(BaseModel):
    """Register an opaque application and optionally arm dev failure injection."""

    client_reference: str = Field(pattern=CLIENT_REFERENCE_PATTERN)
    failures_remaining: int = Field(default=0, ge=0, le=20)
    return_url: str | None = Field(default=None, min_length=1, max_length=2048)


class ApplicationResponse(BaseModel):
    """The registered application's non-secret state."""

    client_reference: str
    application_id: str
    failures_remaining: int
    attempts: int
    created_at: str
    session_id: str
    expires_at: str
    verification_url: str


class WebhookResponse(BaseModel):
    """Acknowledgement for an accepted or duplicate signed decision."""

    status: str
    signature_verified: bool = True
    delivery_id: str
    decision_id: str
    session_id: str
    outcome: str
    kid: str
    delivery_attempts: int


class DecisionSummary(BaseModel):
    """Non-PII summary of one accepted decision."""

    delivery_id: str
    decision_id: str
    session_id: str
    client_reference: str
    outcome: str
    kid: str
    signature_verified: bool
    received_at: str
    delivery_attempts: int


class DecisionDetail(DecisionSummary):
    """Accepted decision including its PII-free canonical payload."""

    payload: dict[str, Any]
    signature: str
    canonical_json: str


class HealthResponse(BaseModel):
    """Receiver readiness and non-secret counters."""

    status: str
    service: str = "mock-bank"
    environment: str
    counts: dict[str, int]
    jwks: dict[str, Any]


def _absolute_verification_url(client_web_url: str, launch_path: str) -> str:
    """Join a platform launch path to the browser app origin without losing encoding."""
    base = urlsplit(client_web_url)
    launch = urlsplit(launch_path)
    if base.scheme not in {"http", "https"} or not base.netloc:
        raise ValueError("Client web URL must be absolute.")
    if launch.scheme or launch.netloc or not launch.path.startswith("/"):
        raise ValueError("Platform launch URL must be a relative absolute-path reference.")
    query = urlencode(parse_qsl(launch.query, keep_blank_values=True), doseq=True)
    return urlunsplit((base.scheme, base.netloc, launch.path, query, ""))


async def _create_platform_session(
    context: MockBankContext, client_reference: str, *, api_key: str, return_url: str
) -> tuple[str, str, str]:
    if not api_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Mock bank platform credentials are not configured.",
        )
    try:
        async with httpx.AsyncClient(
            base_url=context.settings.platform_api_url.rstrip("/"),
            timeout=10.0,
            transport=context.platform_transport,
        ) as client:
            response = await client.post(
                "/bank/sessions",
                headers={"X-API-Key": api_key},
                json={
                    "client_reference": client_reference,
                    "return_url": return_url,
                    "language": "ar",
                },
            )
            response.raise_for_status()
            result = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not create a verification session.",
        ) from exc
    launch_path = result.get("launch_url")
    session_id = result.get("session_id")
    expires_at = result.get("expires_at")
    if not all(isinstance(value, str) and value for value in (launch_path, session_id, expires_at)):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Platform returned an incomplete session response.",
        )
    try:
        verification_url = _absolute_verification_url(context.settings.client_web_url, launch_path)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Platform returned an invalid launch path.",
        ) from exc
    return session_id, expires_at, verification_url


def _summary(record: DecisionRecord) -> DecisionSummary:
    return DecisionSummary(**record.as_dict())


def _detail(record: DecisionRecord) -> DecisionDetail:
    return DecisionDetail(**record.as_dict(include_payload=True))


app = FastAPI(title="Mock Bank Receiver (development only)", version="0.1.0")


@app.exception_handler(VerificationError)
async def verification_error_handler(_request: Request, exc: VerificationError) -> JSONResponse:
    """Return a stable public error envelope without body or header contents."""
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": {"code": exc.code, "message": exc.detail}},
    )


@app.get("/health", response_model=HealthResponse, summary="Mock bank readiness")
async def health(context: MockBankContext = Depends(get_context)) -> HealthResponse:
    """Report readiness without exposing payloads or secrets."""
    return HealthResponse(
        status="ok",
        environment=context.settings.environment,
        counts=context.store.counts(),
        jwks=context.jwks.snapshot(),
    )


@app.post(
    "/applications",
    response_model=ApplicationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a mock bank application",
)
async def create_application(
    payload: ApplicationRequest,
    context: MockBankContext = Depends(get_context),
    x_platform_api_key: str | None = Header(None, alias="X-Platform-API-Key"),
) -> ApplicationResponse:
    """Register an opaque application; failure injection requires development."""
    if payload.failures_remaining and not context.settings.failure_injection_allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Failure injection is only available in development.",
        )
    # Every demo launch is distinct, even when a caller repeats a reference.
    client_reference = f"{payload.client_reference[:64]}-{uuid4().hex}"
    record = context.store.register_application(
        client_reference=client_reference,
        failures_remaining=payload.failures_remaining,
    )
    api_key = x_platform_api_key or context.settings.platform_api_key
    return_url = payload.return_url or context.settings.return_url
    session_id, expires_at, verification_url = await _create_platform_session(
        context, record.client_reference, api_key=api_key, return_url=return_url
    )
    return ApplicationResponse(
        **record.as_dict(),
        session_id=session_id,
        expires_at=expires_at,
        verification_url=verification_url,
    )


@app.post("/webhook", response_model=WebhookResponse, summary="Receive a signed decision")
async def webhook(
    request: Request,
    context: MockBankContext = Depends(get_context),
    x_ekyc_decision_id: str | None = Header(None, alias="X-EKYC-Decision-Id"),
    x_ekyc_delivery_id: str | None = Header(None, alias="X-EKYC-Delivery-Id"),
    x_ekyc_timestamp: str | None = Header(None, alias="X-EKYC-Timestamp"),
    x_ekyc_kid: str | None = Header(None, alias="X-EKYC-Kid"),
    x_ekyc_signature: str | None = Header(None, alias="X-EKYC-Signature"),
    x_ekyc_nonce: str | None = Header(None, alias="X-EKYC-Nonce"),
) -> Any:
    """Verify raw bytes, dedupe by delivery id and persist an accepted decision."""
    raw_body = await request.body()
    supplied = {
        "decision_id": x_ekyc_decision_id,
        "delivery_id": x_ekyc_delivery_id,
        "timestamp": x_ekyc_timestamp,
        "kid": x_ekyc_kid,
        "signature": x_ekyc_signature,
        "nonce": x_ekyc_nonce,
    }
    # Missing headers are a 400 contract error, not FastAPI's 422 schema error.
    headers = {name: value for name, value in supplied.items() if value is not None}
    verified = verify_webhook(
        raw_body,
        headers,
        context.jwks,
        tolerance_seconds=context.settings.timestamp_tolerance_seconds,
    )
    client_reference = verified.payload["client_reference"]
    if not isinstance(client_reference, str):
        msg = "Webhook has no registered application."
        raise VerificationError(400, "UNREGISTERED_APPLICATION", msg)
    if context.store.get_application(client_reference) is None:
        msg = "Webhook has no registered application."
        raise VerificationError(400, "UNREGISTERED_APPLICATION", msg)

    injected, attempts = context.store.claim_attempt(
        client_reference=client_reference,
        delivery_id=verified.delivery_id,
    )
    if injected:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "error": {"code": "INJECTED_FAILURE", "message": "Dev-only webhook outage."},
                "delivery_attempts": attempts,
            },
        )

    try:
        record, duplicate = context.store.store_decision(
            delivery_id=verified.delivery_id,
            decision_id=str(verified.payload["decision_id"]),
            session_id=str(verified.payload["session_id"]),
            client_reference=client_reference,
            outcome=str(verified.payload["outcome"]),
            kid=verified.kid,
            signature=verified.signature,
            canonical_json=verified.canonical.decode("utf-8"),
            delivery_attempts=attempts,
        )
    except DecisionConflictError as exc:
        context.store.complete_attempt(
            delivery_id=verified.delivery_id, status_code=400, detail="delivery_conflict"
        )
        raise VerificationError(400, "DELIVERY_CONFLICT", str(exc)) from exc

    context.store.complete_attempt(
        delivery_id=verified.delivery_id,
        status_code=200,
        detail="duplicate" if duplicate else "accepted",
    )
    return WebhookResponse(
        status="duplicate" if duplicate else "accepted",
        delivery_id=record.delivery_id,
        decision_id=record.decision_id,
        session_id=record.session_id,
        outcome=record.outcome,
        kid=record.kid,
        delivery_attempts=attempts,
    )


@app.get("/decisions", response_model=list[DecisionSummary], summary="List accepted decisions")
async def list_decisions(
    context: MockBankContext = Depends(get_context),
) -> list[DecisionSummary]:
    """Return all accepted decisions, newest first."""
    return [_summary(record) for record in context.store.list_decisions()]


@app.get(
    "/decisions/{session_id}",
    response_model=DecisionDetail,
    summary="Get one accepted decision by session id",
)
async def get_decision(
    session_id: str,
    context: MockBankContext = Depends(get_context),
) -> DecisionDetail:
    """Return one accepted decision or 404 when the webhook never succeeded."""
    record = context.store.get_decision(session_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No accepted decision for this session.",
        )
    return _detail(record)
