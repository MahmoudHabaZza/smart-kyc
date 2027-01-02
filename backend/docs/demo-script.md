# Backend demo script

Commands below run from `backend` with the development Compose stack already
started. This is a presenter recipe, not a record of runs from this Step 14
session. Replace the reviewer decision ID placeholder with the non-secret
synthetic decision identifier printed by the smoke. Do not copy credentials
into slides or terminal recordings.

## Opening

Say: “This is a backend demo. AI, government registry and screening responses
are deterministic mocks; the mock bank is an independent development receiver.
The redirect is only a hint. The bank trusts a final signed decision.”

Bring up the documented development stack and receiver schema:

```powershell
docker compose up -d
docker compose exec -T mock_bank python -m scripts.setup_mock_bank
```

For the headerless web demo, configure the mock bank's server-only
`MOCK_BANK_PLATFORM_API_KEY` with a development bank key, set
`MOCK_BANK_CLIENT_WEB_URL=http://localhost:3000`, and set
`MOCK_BANK_RETURN_URL=http://localhost:3000/return`. That return URL must be
allow-listed on the bank row, whose `callback_url` must be
`http://mock_bank:9000/webhook`. With those settings, `POST /applications`
needs no `X-Platform-API-Key` header and no `return_url` body field. Its
response includes the current application fields plus `session_id`,
`expires_at`, and an absolute `verification_url` on `http://localhost:3000`.
Open that URL promptly: its token is single-use and short-lived. The key stays
in the mock bank server and must not be passed to the browser. A real bank
constructs the absolute link from its own client web base URL and the
platform's relative launch path.

Provision or rotate the dedicated local demo bank and key idempotently (the
script writes the one-time raw key only to `--key-out`; copy it straight into
git-ignored `backend/.env` and never paste it into the web app or logs):

```powershell
docker compose exec -T api python -m scripts.setup_mock_bank_demo --key-out /tmp/mock_bank_demo_key
```

Set `MOCK_BANK_PLATFORM_API_KEY` to that one-time key,
`MOCK_BANK_CLIENT_WEB_URL=http://localhost:3000`, and
`MOCK_BANK_RETURN_URL=http://localhost:3000/return` in `backend/.env`, then
recreate only the mock bank service:

```powershell
docker compose up -d --force-recreate mock_bank
```

## Verified application

```powershell
docker compose exec -T api python scripts/smoke_flow.py happy --via-mock-bank
```

Expected: final `verified`, signature verified by mock bank, and a client
redirect containing only session ID and generic outcome. Explain that the
platform used mock AI and a mock bank receiver.

## Rejected application with generic client view

```powershell
docker compose exec -T api python scripts/smoke_flow.py blacklist_id_match --via-mock-bank
```

Expected: signed `rejected`; signed payload reports automated checks false for
this direct-rejection path. The client sees only generic rejection and must not
see a list/screening reason. Say explicitly that this is a synthetic mock case.

## Consent declined

```powershell
docker compose exec -T api python scripts/smoke_flow.py consent_declined --via-mock-bank
```

Expected: `cancelled`, with no verification work after refusal.

## Pending review and reviewer approval

For each review action, the smoke harness should check a cross-bank case lookup
returns 404 and that client responses contain no internal reason details.
Present those as test assertions, not as applicant-visible behavior.

```powershell
docker compose exec -T api python scripts/smoke_flow.py government_not_found --via-mock-bank
docker compose exec -T api python scripts/smoke_flow.py government_not_found --review approve --via-mock-bank
```

Expected: first run reaches pending manual review with no final signature;
approval rechecks the blacklist mock and a clear case can become a signed
manual decision. Show the reviewer UI/API only to an authorized same-bank
reviewer. Never tell the applicant the internal review origin.

## Resubmission

```powershell
docker compose exec -T api python scripts/smoke_flow.py happy --ai-scenario face_ambiguous --review request-resubmission
```

Expected: pending-review task requests biometric resubmission and the client
gets the generic `CAPTURE_NEW_SELFIE` action. The mock scenario is synthetic.

## ID-origin approval through biometric verification

```powershell
docker compose exec -T api python scripts/smoke_flow.py happy --ai-scenario forgery_suspicious --review approve --via-mock-bank
```

Expected: review origin `id`, continuation through biometric verification, then
verified. The final signed decision has `decision_source=manual`; reviewer
identity and justification are not in the signed payload.

## Liveness rejection

```powershell
docker compose exec -T api python scripts/smoke_flow.py happy --ai-scenario liveness_suspicious --review reject --via-mock-bank
```

Expected: a signed `MANUAL_REJECTION`; the client receives a generic rejected
outcome. The screen should not disclose internal stage reasons.

## Blacklist changes between review opening and approval

```powershell
docker compose exec -T api python scripts/smoke_flow.py government_not_found --review approve --review-blacklist-flip --via-mock-bank
```

Expected: approval-time recheck sees the changed synthetic match and becomes a
signed rejection. The mock bank verifies the signature. The harness checks
cross-bank access returns 404 and client responses pass tipping-off assertions.

## Webhook outage, retry, and tamper check

```powershell
docker compose exec -T api python scripts/smoke_flow.py happy --via-mock-bank --webhook-down 2 --tamper-check
```

Expected: injected receiver failures are retried and the valid delivery is
accepted; the tampered body is rejected and does not replace the stored
decision. For a permanently failed delivery, the operator CLI can requeue it:

```powershell
docker compose exec -T api python -m app.modules.delivery.cli requeue --decision-id <synthetic-decision-uuid>
```

## Close

Say: “The demo proves contract wiring and fail-safe behavior with mocks. It
does not establish production accuracy, availability, latency, or real-provider
behavior. A production bank verifies the Ed25519 decision at its trusted
backend; it does not trust the browser redirect.”
