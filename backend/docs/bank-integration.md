# Bank integration: signed decision delivery

This document is the authoritative contract for banks consuming verification
decisions. There are **two trusted channels** — the signed webhook and the
signed pull response. The client redirect is **not** a decision channel.

```mermaid
sequenceDiagram
    participant Applicant
    participant API as e-KYC API
    participant Outbox as Delivery outbox
    participant Bank as Bank webhook / API
    participant JWKS as /.well-known/ekyc-keys

    Applicant->>API: complete verification
    API->>API: create decision + canonical payload
    API->>API: sign payload with active Ed25519 kid
    API->>Outbox: atomically queue delivery (UUIDv5 id)
    Outbox->>JWKS: cache public keys (refetch on unknown kid)
    Outbox->>Bank: POST raw canonical JSON + X-EKYC-* headers
    Bank->>JWKS: resolve kid, verify signature, check window
    Bank-->>Outbox: 2xx (idempotent) or retryable/non-retryable status
    Note over Bank: bank may also poll GET /bank/sessions/{id}/decision
    Note over Applicant,API: GET /client/session returns an untrusted redirect hint only
```

## Trust boundary

- The **signed payload** is the only authoritative decision. A bank must not
  approve, reject or report a result from `GET /client/session` or from its
  query string: that redirect is controlled by the applicant's browser and is
  deliberately unauthenticated.
- `redirect.redirect_url` and `GET /client/session/redirect` contain **only**
  `session_id` and a lowercase `outcome` (`verified`, `rejected`,
  `pending_review`, `cancelled`). They carry no signature, decision id, reason
  code, score or threshold, and they are an allow-listed hint, not proof.
- Every signed payload is PII-free: no name, address, national id, score,
  threshold, provider or image is present. `reason_codes` appear only for
  `rejected` and `cancelled` and are drawn from the application's stable
  `ErrorCode` allow-list.

## Key discovery: `GET /.well-known/ekyc-keys`

```json
{
  "keys": [
    {
      "kty": "OKP",
      "crv": "Ed25519",
      "kid": "sk-dev-compose",
      "x": "QjW0AiTJOzDMbPdfCqJh_4k6XcCzy2bu1GVqxJeRnRs",
      "alg": "EdDSA",
      "use": "sig",
      "status": "active"
    },
    {
      "kty": "OKP",
      "crv": "Ed25519",
      "kid": "sk-dev-retired",
      "x": "<base64url public key>",
      "alg": "EdDSA",
      "use": "sig",
      "status": "retired"
    }
  ]
}
```

Keys are sorted by `kid`. `status` is `active` for the only key allowed to
sign new payloads and `retired` for every other published key. Retired keys
stay published so old signatures remain verifiable. An unknown `kid` must
cause a **fresh JWKS fetch** before the webhook is rejected; never fall back to
the active key.

## Webhook: `POST <bank callback_url>`

The body is the **exact raw bytes** of the canonical JSON payload
(`Content-Type: application/json`). Do not re-serialize it: whitespace and key
order are part of the signed byte string. Redirects are never followed.

| Header | Meaning |
| --- | --- |
| `X-EKYC-Decision-Id` | Decision UUID; equals `payload.decision_id`. |
| `X-EKYC-Delivery-Id` | Stable UUIDv5 derived from the decision id; identical on every retry. Use it as the idempotency key. |
| `X-EKYC-Timestamp` | UTC send time, microsecond ISO-8601 ending in `Z`, e.g. `2026-11-28T10:00:05.000000Z`. Reject outside a ±300 s window. |
| `X-EKYC-Kid` | Signing key id; must exist in JWKS and match `payload.kid`. |
| `X-EKYC-Signature` | Unpadded base64url Ed25519 signature over the raw body. |
| `X-EKYC-Nonce` | UUID nonce; equals `payload.nonce`. |

Acceptance rules for a receiver:

1. Require HTTPS outside development, exact allow-listed host and no redirect.
2. Read the body as bytes; canonicalize/validate the JSON separately.
3. Verify `kid` and `payload.kid` agree; resolve the key from a cached JWKS,
   refetching once on an unknown `kid`.
4. Verify the Ed25519 signature over the raw bytes.
5. Check `version == 1`, the timestamp window (±300 s), `expires_at` not in the
   past, and the decision/session/nonce/header cross-checks.
6. Dedupe on `X-EKYC-Delivery-Id`. An exact duplicate returns **2xx** and must
   not create a second record. A different payload with the same delivery id
   is a `400`/`401` security event.

The platform treats 2xx as `sent`; 408 and 429 are retried with capped
exponential backoff; other 3xx/4xx are permanent failures; 5xx and transport
errors are retried. Redirects are never followed. Retried deliveries keep the
same delivery id but carry a fresh `X-EKYC-Timestamp`.

## Pull endpoint: `GET /bank/sessions/{session_id}/decision`

Authenticated with the bank app's `X-API-Key`. A session outside the
authenticated bank's tenant returns `404 DECISION_NOT_AVAILABLE`.

`PENDING` (no decision yet, or not yet signed):

```json
{"state": "PENDING", "session_id": "22222222-2222-4222-8222-222222222222"}
```

`PENDING_REVIEW` (manual review in progress):

```json
{"state": "PENDING_REVIEW", "session_id": "22222222-2222-4222-8222-222222222222"}
```

`FINAL` (signed and unexpired):

```json
{
  "state": "FINAL",
  "decision_id": "11111111-1111-4111-8111-111111111111",
  "session_id": "22222222-2222-4222-8222-222222222222",
  "status": "verified",
  "kid": "sk-6e12d8d8db07b7e5",
  "algorithm": "Ed25519",
  "signature": "lWfwCceFNhYJhgmnvyUFEboRks5kxJf3xdt2VU1sax1Sf55pOE5jsmEMGx_N65yL7Ukl6Ko8FYZIpNuO-uzHBg",
  "payload": {
    "version": 1,
    "decision_id": "11111111-1111-4111-8111-111111111111",
    "session_id": "22222222-2222-4222-8222-222222222222",
    "client_reference": "client-123",
    "bank_id": "33333333-3333-4333-8333-333333333333",
    "decided_at": "2026-11-28T10:00:00.000000Z",
    "issued_at": "2026-11-28T10:00:05.000000Z",
    "expires_at": "2026-11-28T10:05:05.000000Z",
    "nonce": "44444444-4444-4444-8444-444444444444",
    "kid": "sk-6e12d8d8db07b7e5",
    "outcome": "verified",
    "summary": {"id_document": false, "biometric": false, "automated_checks": false}
  }
}
```

`payload` and `signature` are present **only** in `FINAL`; they are absent from
`PENDING` and `PENDING_REVIEW`. An expired signed decision returns `404` rather
than a stale payload. Verify the FINAL response exactly like a webhook.

## Canonical payload and frozen vectors

Canonical bytes are `json.dumps(payload, sort_keys=True, separators=(",", ":"),
ensure_ascii=False).encode("utf-8")`: recursively sorted keys, no whitespace,
UTF-8, no escape of non-ASCII. Timestamps are UTC with microsecond precision
and a `Z` suffix. `expires_at = issued_at + SIGNATURE_PAYLOAD_TTL_SECONDS`.

Allowed top-level fields are exactly `version`, `decision_id`, `session_id`,
`client_reference`, `bank_id`, `outcome`, `decided_at`, `issued_at`,
`expires_at`, `nonce`, `kid`, `summary`, and optionally `reason_codes` or
`decision_source` (`automated` or `manual`). The optional source field is
backward compatible with version 1 payloads. Reviewer id and justification are
never signed or delivered.
`summary` contains exactly the three booleans `id_document`, `biometric` and
`automated_checks`. `client_reference` is opaque (`^[A-Za-z0-9][A-Za-z0-9._:-]{0,254}$`).
Each summary flag is true only when that area reached its terminal result stage
and passed. Earlier passing sub-stages do not make the flag true when the area
later failed or did not run. For example, `BLACKLIST_MATCH` signs
`automated_checks: false`.
Unknown, missing or wrongly typed fields invalidate the signature.

Frozen examples live in `tests/vectors/signing_vectors.json` and are shared by
the platform and the mock bank. The `verified` vector must serialize to:

```text
{"bank_id":"33333333-3333-4333-8333-333333333333","client_reference":"client-123","decided_at":"2026-11-28T10:00:00.000000Z","decision_id":"11111111-1111-4111-8111-111111111111","expires_at":"2026-11-28T10:05:05.000000Z","issued_at":"2026-11-28T10:00:05.000000Z","kid":"sk-6e12d8d8db07b7e5","nonce":"44444444-4444-4444-8444-444444444444","outcome":"verified","session_id":"22222222-2222-4222-8222-222222222222","summary":{"automated_checks":false,"biometric":false,"id_document":false},"version":1}
```

Its signature is
`lWfwCceFNhYJhgmnvyUFEboRks5kxJf3xdt2VU1sax1Sf55pOE5jsmEMGx_N65yL7Ukl6Ko8FYZIpNuO-uzHBg`
and its public key (`x` in JWKS form) is
`QmORN9ekUopK2ou1fDjZrqF3oIogrm4ooONpZlP4bzs`. Changing any byte, key or field
must make verification fail.

### Python verification

```python
import base64, json
from datetime import UTC, datetime
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat


def b64url_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def canonical(payload: dict) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def verify(raw_body: bytes, signature: str, jwk: dict) -> bool:
    key = Ed25519PublicKey.from_public_bytes(b64url_decode(jwk["x"]))
    try:
        key.verify(b64url_decode(signature), raw_body)
    except InvalidSignature:
        return False
    payload = json.loads(raw_body)
    if payload["kid"] != jwk["kid"] or payload["version"] != 1:
        return False
    expiry = datetime.fromisoformat(payload["expires_at"].replace("Z", "+00:00"))
    return datetime.now(UTC) < expiry.astimezone(UTC)
```

### Node.js verification

```javascript
import { createPublicKey, verify } from "node:crypto";

const b64url = (value) => Buffer.from(value.replace(/-/g, "+").replace(/_/g, "/"), "base64");
const jwk = { kty: "OKP", crv: "Ed25519", x: "<x from JWKS>" };
const key = createPublicKey({ key: jwk, format: "jwk" });
const rawBody = await request.text(); // never re-stringify
const payload = JSON.parse(rawBody);
if (payload.kid !== jwk.kid || payload.version !== 1) throw new Error("bad payload");
if (Date.parse(payload.expires_at) <= Date.now()) throw new Error("expired");
if (!verify(null, rawBody, key, b64url(signatureHeader))) throw new Error("bad signature");
```

## Local mock receiver (Step 11B)

`mock_bank` is a dev-only FastAPI service on port `9000` implementing this
contract with its own SQLite store. It is useful for end-to-end smoke tests;
it is not a production bank system. It imports nothing from `app`, cannot sign
payloads, and receives the public JWKS URL. Its optional development bank API
credential authorizes session creation only and is kept server-side. Its
acceptance is independent evidence that the platform's exported decision
contract is complete.

### Ownership and endpoints

The service owns the `mock_bank_data` Compose volume and creates these tables
idempotently (`scripts/setup_mock_bank.py` runs before Uvicorn):

| Table | Contents |
| --- | --- |
| `applications` | Opaque `client_reference`, `application_id`, dev `failures_remaining`, attempt count. |
| `webhook_attempts` | One row per delivery attempt with status code and non-sensitive detail. |
| `decisions` | One row per `session_id`, keyed by the stable `delivery_id`, with canonical JSON and verified signature. |

| Endpoint | Auth | Result |
| --- | --- | --- |
| `GET /health` | none | `status`, environment, counts and JWKS cache diagnostics. |
| `POST /applications` | demo-only; server credential or `X-Platform-API-Key` | Creates a fresh application reference and platform session; returns `client_reference`, `application_id`, `failures_remaining`, `attempts`, `created_at`, `session_id`, `expires_at`, and absolute `verification_url`. `failures_remaining` only in development. |
| `POST /webhook` | signed body | `200` accepted or duplicate; `400`/`401` for contract/signature failures. |
| `GET /decisions` | none | Non-PII summaries, newest first. |
| `GET /decisions/{session_id}` | none | One decision with `payload`, `signature`, `kid`, `signature_verified`, `delivery_attempts`. |

An exact retry with the same delivery id returns `2xx` with `status: duplicate`
and does not create a second decision. A different body with the same delivery
id returns `400 DELIVERY_CONFLICT`. Missing headers are `400 MISSING_HEADER`
rather than FastAPI's schema `422`. Invalid deliveries are never persisted.

For the client demo, `POST /applications` creates a new unique
`client_reference`, calls the unchanged platform `POST /bank/sessions`, and
joins its relative `launch_url` to `MOCK_BANK_CLIENT_WEB_URL`. The returned
`verification_url` is ready to open in the client web app. Its token is a
single-use bearer credential with the platform's short session lifetime; do
not log or persist it. The mock bank API key is supplied only server-to-server
and is never included in the response. Configure the development bank key and
its allow-listed `MOCK_BANK_RETURN_URL` locally. Real banks use their own
client web base URL when turning the platform's relative launch path into a
link for their apps.

### Verification order

1. Require all six `X-EKYC-*` headers and check `X-EKYC-Timestamp` within
   `MOCK_BANK_TIMESTAMP_TOLERANCE` (default ±300 s).
2. Decode the body as UTF-8 JSON, validate the exact field allow-list and
   independently canonicalize it; require the canonical bytes to equal the raw
   bytes byte-for-byte (`NON_CANONICAL_BODY` otherwise).
3. Cross-check `kid`, `decision_id` and `nonce` against the payload, and require
   a UUIDv5 `X-EKYC-Delivery-Id`.
4. Resolve the kid from its own time-bounded JWKS cache; an unknown kid triggers
   exactly one forced refetch before `UNKNOWN_KID` is returned. JWKS entries
   must carry `status: active|retired`.
5. Verify the unpadded base64url Ed25519 signature over the **raw body**.
6. Check `expires_at` and internal timestamp consistency, then dedupe by
   delivery id and persist only the PII-free payload and transport metadata.

### Settings and failure injection

| Setting | Default | Notes |
| --- | --- | --- |
| `ENVIRONMENT` | `development` | `failures_remaining` is refused outside development. |
| `MOCK_BANK_PORT` | `9000` | Compose host port. |
| `MOCK_BANK_DB_PATH` | `mock_bank.sqlite3` | Receiver-owned database. |
| `MOCK_BANK_JWKS_URL` | `http://api:8000/.well-known/ekyc-keys` | Public keys only. |
| `MOCK_BANK_JWKS_CACHE_SECONDS` | `300` | Cache TTL. |
| `MOCK_BANK_TIMESTAMP_TOLERANCE` | `300` | Replay window seconds. |
| `MOCK_BANK_CLIENT_WEB_URL` | `http://localhost:3000` | Client web base; HTTPS required outside development. |
| `MOCK_BANK_PLATFORM_API_URL` | `http://api:8000` | Internal platform API URL. |
| `MOCK_BANK_PLATFORM_API_KEY` | unset | Server-only development bank credential; never returned or logged. |
| `MOCK_BANK_RETURN_URL` | `https://bank.example.test/return` | Must be allow-listed for the configured development bank. |
| `MOCK_BANK_VECTOR_PATH` | `tests/vectors/signing_vectors.json` | Shared frozen vectors. |

`POST /applications` with `failures_remaining=N` makes the next N webhook
attempts return `503 INJECTED_FAILURE` so the platform outbox must retry; the
receiver still records each attempt. The smoke tool's `--webhook-down N` arms
this automatically, while `--tamper-check` sends a shape-valid modified outcome
with the original signature and proves `401 SIGNATURE_INVALID` leaves the
stored outcome unchanged. PENDING_REVIEW pull responses have no signed payload,
so no delivery reaches the receiver for `pending_manual_review`.


## Retention of completed cases

The platform may erase terminal-case PII after its configured retention period.
This does not alter the signed decision payload, signature, delivery record or
bank pull result. Banks should retain the signed decision and their own case
reference under their applicable retention schedule.
