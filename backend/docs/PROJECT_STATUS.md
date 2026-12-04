# Smart e-KYC Platform — Backend Status

## 1. Summary

The repository contains a substantial backend implementation for a bank initiated Egyptian e-KYC flow: tenant scoped sessions and cases, consent and personal information capture, encrypted document handling, ordered identity and biometric pipelines, automated checks, deterministic scoring, signed decisions and bank delivery, and a tenant scoped manual review workflow. The AI and government/blacklist integrations are scenario driven mocks by design, behind provider interfaces; no real model or external registry runs. The checked in docs and focused test history cover most implemented stages, but the current full suite and Docker end to end path were not run in this environment, and Step 13, real providers, user interfaces, deployment hardening and load testing remain open.

## 2. Implemented end-to-end flow

```mermaid
flowchart LR
    B[Bank creates session] --> C[Client redeems launch token]
    C --> D[Consent]
    D -->|accepted| P[Personal information and case]
    D -->|declined| X[Signed CANCELLED decision]
    P --> U[Encrypted ID upload]
    U --> I[ID pipeline: quality, OCR, forgery, comparison, portrait]
    I -->|passed| BI[Biometric: selfie quality, liveness, face match]
    I -->|retryable result/error| MR[Pending manual review]
    I -->|retry limit exhausted| RJ
    BI -->|passed| BL[Blacklist mock]
    BI -->|retryable result/error| MR
    BI -->|retry limit exhausted| RJ
    BL -->|match| RJ[REJECTED]
    BL -->|clear| G[Government mock]
    BL -->|unavailable/ambiguous| MR
    G -->|match| S[Deterministic scoring]
    G -->|not found, mismatch, error| MR
    S -->|clear all rules| V[VERIFIED]
    S -->|risk, incomplete evidence, low score, engine error| MR
    MR -->|reviewer action; approval rechecks blacklist CLEAR| M[Signed manual decision or resubmission]
    V --> SD[Signed Ed25519 decision and delivery outbox]
    RJ --> SD
    X --> SD
    M --> SD
    SD --> WH[Webhook to bank and bank pull]
    SD --> R[Client redirect: opaque status hint]
```

Diagram/status vocabulary is mapped in [status-mapping.md](status-mapping.md). Session statuses track the launch/consent lifecycle; case statuses track verification. The UI polls `GET /client/session` for `current_step`, `required_action`, generic outcome and (where relevant) `redirect`. Internal pipeline states include `id_verification_in_progress`, `biometric_verification_in_progress`, `automated_verification_in_progress`, and `decision_in_progress`; terminal/review states include `verified`, `rejected`, and `pending_manual_review`. Public client outcomes stay generic (`VERIFIED`, `VERIFICATION_REJECTED`, `PENDING_REVIEW`); scores, provider details, and internal reason codes are hidden.

## 3. What was built, step by step

Each step below is represented by a repository tag. Endpoints are the key public surface for that increment; internal worker steps do not add a client-triggered endpoint.

### Step 1 — Scaffold

- FastAPI application layout, configuration, health probe, structured errors/logging, and local tooling.
- **Tag:** `step-1-scaffold`.
- **Key endpoint:** `GET /health`.

### Step 2 — Tenant scoped encrypted schema

- SQLAlchemy models and Alembic setup; bank ownership is enforced through tenant context and encrypted types.
- **Tag:** `step-2-schema`.
- **Key endpoints:** none; schema and tenant guards underpin later routes.

### Step 3 — Auth, RBAC, audit

- Password login, role checks, tenant identity from persisted users, and append only tamper evident audit events.
- **Tag:** `step-3-auth-audit`.
- **Key endpoints:** `POST /auth/login`, `GET /auth/me`, `GET /audit/logs`, `GET /audit/verify`.

### Step 4 — Bank sessions, consent, personal info

- Bank API keys create single use launch sessions; client redemption, versioned consent and case creation are implemented.
- **Tag:** `step-4-sessions-consent`.
- **Key endpoints:** `POST /bank/sessions`, `POST /client/session/redeem`, `GET /client/consent-notice`, `POST /client/consent`, `POST /client/personal-info`, `GET /client/session`.

### Step 5 — Encrypted ID upload

- Validates and normalizes uploaded ID images, strips metadata, checks duplicate uploads, and stores encrypted files.
- **Tag:** `step-5-id-upload`.
- **Key endpoint:** `POST /client/id-document`.

### Step 6 — AI provider boundary and pipeline foundation

- Typed provider interfaces, safe invocation, timeout/error handling, scenario mocks, worker routing, and fail safe pipeline runner.
- **Tag:** `step-6-ai-pipeline`.
- **Key endpoints:** none; provider and worker contracts are internal.

### Step 7 — ID verification

- Mock stages implement image quality, OCR, forgery checks, data comparison and portrait extraction, with correction and bounded resubmission paths.
- **Tag:** `step-7-id-verification`.
- **Key endpoints:** `POST /client/id-document`, `POST /client/personal-info/correction`, `GET /client/session`.

### Step 8 — Biometric verification

- One encrypted selfie feeds mock selfie quality, liveness and face match stages; thresholds and retry counters are tenant configurable.
- **Tag:** `step-8-biometric`.
- **Key endpoints:** `POST /client/biometric/start`, `POST /client/selfie`, `GET /client/session`.

### Step 9 — Automated checks

- Completeness, blacklist and government checks run on backend workers. Blacklist match can hard reject; unclear outcomes fail safe to review.
- **Tag:** `step-9-automated-checks`.
- **Key endpoint:** `GET /client/session` for generic progress; checks are not client-triggered.

### Step 10 — Scoring and decision engine

- Deterministic weighted scoring, bank owned thresholds, internal reason codes and risk indicators. A score can verify or route to review, never reject by itself.
- **Tag:** `step-10-decision-engine`.
- **Key endpoint:** `GET /client/session` exposes only a generic outcome; scoring is internal.

### Step 11 — Signed decisions and bank delivery

- Ed25519 signed canonical decisions, durable outbox delivery with callback safety checks, bank pull, public keys, redirect, and an independent dev mock bank verifier.
- **Tag:** `step-11-signed-delivery` (includes the independent mock bank receiver).
- **Key endpoints:** `GET /.well-known/ekyc-keys`, `GET /bank/sessions/{session_id}/decision`, `GET /client/session/redirect`; the separate mock bank has `/applications`, `/webhook`, and `/decisions` routes.

### Step 12 — Manual review

- Tenant scoped reviewer tasks, queue/detail/document access, approve/reject/resubmission, notifications and reviewer action history. Approval rechecks blacklist status and fails closed.
- **Tag:** `step-12-manual-review`.
- **Key endpoints:** `/review/cases`, `/review/cases/{case_id}` and its actions, `/review/notifications`, `/review/my-decisions`.

## 4. Key design decisions and diagram deviations

- **Multi tenancy:** tenant scoped database access derives bank identity from authenticated persisted records and fails closed without tenant context. Shared reference tables are explicitly platform managed.
- **Encryption at rest:** personal fields use versioned authenticated encryption; files use envelope encryption with a separate storage key. National ID lookup uses a dedicated keyed blind index.
- **Audit integrity:** append only, sequence numbered audit rows form a dedicated key HMAC chain; database triggers reject mutation/deletion, and verification is exposed for authorized operators.
- **State machine and retries:** explicit session/case states reject invalid transitions. Per stage counters allow three client attempts by default. Worker/service retries are separately bounded and do not silently consume client retry counts.
- **Fail safe decisions:** only a blacklist match or exhausted client retry limit directly rejects. Non-clear government results, insufficient evidence, low scoring, provider errors, and signing failure route to manual review. An error never auto approves.
- **Signed decisions:** terminal decisions use canonical payloads signed with Ed25519. The score breakdown and personal data are excluded. A tenant scoped outbox handles delivery and retry; bank pull and webhook share the signature contract.
- **Anti tipping off:** client progress uses generic outcomes and required actions. Redirects are untrusted hints with only opaque session ID and generic outcome; banks must rely on signed delivery/pull.
- **Reviewer safety:** reviewers cannot approve without a fresh clear blacklist recheck; exact matches and configured name only rejection policy block approval, provider errors leave the task open.
- **Deliberate analysis diagram deviation:** blacklist screening precedes government lookup so a known blacklist hit is rejected without querying the government mock. `docs/ai-provider-guide.md` and `docs/flow-mapping.md` identify this as a deviation from Activity Diagram 4.
- **Additional manual review flow:** review is an out of diagram side flow entered from ID, biometric, automated, scoring, or signing failure. `docs/flow-mapping.md` calls this out under “Manual review deviations”; review actions and resubmission are explicit backend extensions.
- Step 10 uses a bank configurable approval threshold (default documented as `0.80`) and fixed component floors; this makes the scoring policy configurable while preserving deterministic ordering. See [scoring.md](scoring.md).

## 5. Security and privacy features

| Feature | Evidence location |
| --- | --- |
| Tenant isolation and fail closed queries | `app/db/tenancy.py`; `tests/test_tenancy.py`, `tests/test_hardening.py` |
| Encrypted PII and versioned keys; national ID blind index | `app/db/types.py`, `app/core/crypto.py`; `tests/test_encrypted_types.py`, `tests/test_crypto.py`, `tests/test_national_id.py` |
| Encrypted files, tenant/role checks, safe keys | `app/storage/`; `tests/test_storage.py` |
| Upload type/size/dimension validation; metadata stripping and re-encoding | `app/modules/client/file_validation.py`; `tests/test_file_validation.py` |
| Argon2 passwords, JWT role enforcement, generic login failure, lockout | `app/modules/auth/`; `tests/test_auth.py` |
| Audit sanitization, hash chain, append only trigger | `app/modules/audit/`, migration files; `tests/test_audit.py` |
| Single use and expiry for launch tokens; transition concurrency | `app/modules/sessions/`, `app/modules/cases/state_machine.py`; `tests/test_hardening.py`, `tests/test_state_machine.py` |
| Client disclosure and anti tipping off | `app/core/disclosure.py`, client services; `tests/test_step9_pipeline.py`, `tests/test_step11_signed_delivery.py` |
| SSRF and callback delivery safeguards | `app/modules/delivery/`; `tests/test_step11_signed_delivery.py` |
| Ed25519 signature contract, immutability and independent receiver checks | `app/modules/signing/`, `mock_bank/`; `tests/test_step11_signed_delivery.py`, `tests/test_step11b_mock_bank.py`, `tests/vectors/signing_vectors.json` |
| Reviewer tenant scoping and blacklist recheck before approval | `app/modules/review/`; `tests/test_review.py` |

These references identify code and test coverage, not an independent security audit or deployment certification.

## 6. Repository measurements

Measured from this checkout on 2026-12-05. Commit count below is before this report commit.

| Measure | Result |
| --- | ---: |
| `git log --oneline \| wc -l` equivalent | 75 commits before this report; 76 including this report commit |
| Tags | 12 step tags, `step-1-scaffold` through `step-12-manual-review` (see `git tag -n`) |
| Alembic migration scripts | 16 Python migration files under `backend/alembic/versions` |
| pytest collection | 546 tests collected with `backend/.venv/Scripts/python.exe -m pytest --collect-only -q` |
| Platform HTTP operations | 28 from `backend/docs/openapi.json` |
| Celery task definitions | 13 in `app/workers/tasks.py` |
| Celery queues | 2: `default` and `ai` |
| Compose services | 7: `postgres`, `redis`, `api`, `worker`, `ai_worker`, `beat`, `mock_bank` |

Platform routes grouped from the checked in OpenAPI artifact:

| Audience | Count | Routes |
| --- | ---: | --- |
| Client | 10 | `POST /client/session/redeem`, `GET /client/session`, `GET /client/session/redirect`, `GET /client/consent-notice`, `POST /client/consent`, `POST /client/personal-info`, `POST /client/personal-info/correction`, `POST /client/id-document`, `POST /client/biometric/start`, `POST /client/selfie` |
| Bank | 2 | `POST /bank/sessions`, `GET /bank/sessions/{session_id}/decision` |
| Reviewer | 10 | `GET /review/cases`, `GET /review/cases/{case_id}`, `GET /review/cases/{case_id}/documents/{document_id}/content`, `POST /review/cases/{case_id}/approve`, `POST /review/cases/{case_id}/reject`, `POST /review/cases/{case_id}/request-resubmission`, `GET /review/notifications`, `POST /review/notifications/{notification_id}/read`, `POST /review/notifications/read-all`, `GET /review/my-decisions` |
| Public | 2 | `GET /health`, `GET /.well-known/ekyc-keys` |
| Platform staff | 4 | `POST /auth/login`, `GET /auth/me`, `GET /audit/logs`, `GET /audit/verify` |

The separately deployed mock bank is not part of the 28 platform OpenAPI operations. It exposes five operations: `GET /health`, `POST /applications`, `POST /webhook`, `GET /decisions`, `GET /decisions/{session_id}`. The 13 Celery tasks include smoke tasks and maintenance/delivery tasks as well as verification stages; queues are not one-per-task.

## 7. Run it and try it

Commands below are from `backend/README.md` and `scripts/smoke_flow.py`. Configure required values in a local, untracked `.env` before startup; this report intentionally contains no key material.

```bash
cd backend
cp .env.example .env
# Set the required local development values in .env.
docker compose up -d --build
docker compose exec api alembic upgrade head
curl http://localhost:8000/health
```

Swagger UI is at `http://localhost:8000/docs`; the checked in API contract is `docs/openapi.json`. With the stack up, run mock scenarios from `backend/`:

```bash
docker compose exec -T -e DEBUG=false -e LOG_LEVEL=WARNING api python scripts/smoke_flow.py happy --via-mock-bank
docker compose exec -T -e DEBUG=false -e LOG_LEVEL=WARNING api python scripts/smoke_flow.py blacklist_id_match --via-mock-bank
docker compose exec -T -e DEBUG=false -e LOG_LEVEL=WARNING api python scripts/smoke_flow.py government_not_found --via-mock-bank
docker compose exec -T -e DEBUG=false -e LOG_LEVEL=WARNING api python scripts/smoke_flow.py consent_declined --via-mock-bank
```

The dev-only mock bank listens on port `9000`; these commands exercise the real API/workers against deterministic mock providers and the independent signature verifier. `happy` is expected to verify; blacklist match to reject; government not found to manual review; consent decline to cancellation. For live logs, README documents `docker compose logs -f api worker ai_worker beat mock_bank`. To stop the stack use `docker compose down` (without volume deletion flags).

## 8. Verification status

| Area | Status | Evidence / missing check |
| --- | --- | --- |
| Repository inventory and OpenAPI route count | **DONE AND VERIFIED** | Read current files; counted 28 platform operations and 5 mock bank operations. |
| Test inventory | **DONE AND VERIFIED** | Current local collection completed successfully: 546 tests collected. This is a collection count, not a test pass result. |
| Docker Compose runtime | **DONE AND VERIFIED: stack not running** | Docker engine is available, but `docker compose ps` returned only its header (no running services). Requested `docker compose exec api pytest -q` was attempted and returned `service "api" is not running`; no container tests or smoke flows ran. |
| Current full test suite | **DONE BUT NOT FULLY VERIFIED** | Not run. `docs/PROGRESS.md` reports Step 12 focused suites passed (73); it also says the full suite did not complete cleanly in that development environment. |
| Step 1–11 historical gates | **DONE BUT NOT FULLY VERIFIED in this checkout** | `docs/PROGRESS.md` records stage-specific test, lint, typecheck, migration and Compose evidence, but those older command outputs were not reproduced here. |
| Step 12 review behavior | **DONE BUT NOT FULLY VERIFIED** | Review endpoints and focused tests exist; progress doc reports focused review/signing/mock-bank tests passed. Full suite, Docker end-to-end review/outage and PostgreSQL migration cycle remain unverified per progress doc. |
| Migration head | **DONE BUT NOT FULLY VERIFIED** | Migration files exist and docs report `alembic heads` succeeds; fresh PostgreSQL upgrade/check/downgrade/upgrade could not run in recorded Step 12 environment. |
| Cross-document status consistency | **DONE BUT NOT FULLY VERIFIED** | Later Step 12 documentation says reviewer APIs exist, while older paragraphs at `docs/flow-mapping.md` lines 10 and 311 and `docs/status-mapping.md` line 76 still say they are unimplemented. This report follows the later Step 12 entry and `docs/review.md`; those older statements need reconciliation. |
| Real AI and government/blacklist integrations | **MOCKED** | Only deterministic scenario providers are registered; no real model or registry is contacted. |
| Step 13 | **NOT STARTED** | Admin/auditor APIs, retention job and final polish are future work. |

## 9. Not done yet

- Step 13: admin/auditor APIs, retention job, and final polish.
- Real image quality, OCR, forgery, liveness, face matching and portrait extraction models. The AI provider interfaces are swappable; only mock providers are registered now.
- Real government registry and blacklist/sanctions integrations; both are scenario mocks.
- All user interfaces: mock bank app UI, applicant web/mobile UI, and reviewer dashboard UI. The independent mock bank receiver is a backend test/development service, not a polished bank app.
- Real deployment and operational hardening, production integration review, and load/performance testing.
- Accuracy measurement: NFR accuracy targets cannot be measured until real models and representative evaluation data are plugged in.

## 10. What teammates need and what I need

### Frontend/mobile developers

- Use [openapi.json](openapi.json), [bank-integration.md](bank-integration.md), [flow-mapping.md](flow-mapping.md), and [status-mapping.md](status-mapping.md) as contracts.
- Client routes are listed in Section 6. Poll `GET /client/session` for `current_step`, `required_action`, generic verification outcome and the redirect hint; do not treat the redirect as bank proof.
- Localize stable validation and error codes in Arabic and English using the API error envelope. Coordinate the final copy and exact screen behavior with backend before freezing client handling.
- Coordinate allowed development origins with me for CORS. Production rejects wildcard origins; no UI is currently included here.

### AI/ML engineers

- Start with [ai-provider-guide.md](ai-provider-guide.md), `app/ai/interfaces.py`, `app/ai/results.py`, `app/ai/invoker.py`, and `app/ai/registry.py`.
- Implement existing interfaces and result contracts, including fixed per-component indicator keys. Portrait bytes belong only in the dedicated portrait result field; never put PII or image content into indicators or telemetry.
- Extend the contract tests and deterministic scenarios when proposing a provider. Current scenarios and mocks are registered through the scenario stores/CLIs and are development gated.
- Respect the timeout guidance: a synchronous CPU bound provider that times out in a thread keeps consuming CPU. Real CPU-bound inference needs isolated Celery prefork workers and must not hold global locks across inference.
- I need provider choices, runtime/dependency needs, model resource estimates, confidence/threshold semantics, evaluation datasets, and an agreed measurement plan for the NFR accuracy targets.

### Analysts/documentation authors

- I need the canonical requirements source containing the text for UR-1–UR-21 and the NFR set. No such requirements document or UR/NFR list is present in this checkout; only an isolated `NFR-12` comment appears in code. Therefore the table below is an ID-level repository trace, not a claim about requirement wording. Please provide the approved requirements and diagram revision so each ID can be mapped accurately.
- Existing implementation references include [flow-mapping.md](flow-mapping.md), [status-mapping.md](status-mapping.md), [scoring.md](scoring.md), [review.md](review.md), and [PROGRESS.md](PROGRESS.md).

| Requirement ID | Repository status | Where / why |
| --- | --- | --- |
| UR-1 | Not yet traceable | Requirement text absent from repository; backend flow overview in `docs/flow-mapping.md`. |
| UR-2 | Not yet traceable | Requirement text absent; session and consent routes documented in `docs/flow-mapping.md`. |
| UR-3 | Not yet traceable | Requirement text absent; personal info and ID flow documented in `docs/flow-mapping.md`. |
| UR-4 | Not yet traceable | Requirement text absent; upload validation in `app/modules/client/file_validation.py`. |
| UR-5 | Not yet traceable | Requirement text absent; provider guide describes mock AI pipeline. |
| UR-6 | Not yet traceable | Requirement text absent; ID stage flow in `docs/flow-mapping.md`. |
| UR-7 | Not yet traceable | Requirement text absent; biometric flow in `docs/flow-mapping.md`. |
| UR-8 | Not yet traceable | Requirement text absent; automated checks in `docs/ai-provider-guide.md`. |
| UR-9 | Not yet traceable | Requirement text absent; scoring rules in `docs/scoring.md`. |
| UR-10 | Not yet traceable | Requirement text absent; signed delivery in `docs/bank-integration.md`. |
| UR-11 | Not yet traceable | Requirement text absent; reviewer flow in `docs/review.md`. |
| UR-12 | Not yet traceable | Requirement text absent; reviewer notification routes in `docs/review.md`. |
| UR-13 | Not yet traceable | Requirement text absent; client/status mapping in `docs/status-mapping.md`. |
| UR-14 | Not yet traceable | Requirement text absent; audit routes and controls in `app/modules/audit/`. |
| UR-15 | Not yet traceable | Requirement text absent; tenant guards in `app/db/tenancy.py`. |
| UR-16 | Not yet traceable | Requirement text absent; encrypted storage in `app/storage/`. |
| UR-17 | Not yet traceable | Requirement text absent; authentication and roles in `app/modules/auth/`. |
| UR-18 | Not yet traceable | Requirement text absent; no admin/auditor API is recorded for Step 13. |
| UR-19 | Not yet traceable | Requirement text absent; no UI is included in this repository. |
| UR-20 | Not yet traceable | Requirement text absent; real AI and external providers are not implemented. |
| UR-21 | Not yet traceable | Requirement text absent; full acceptance criteria cannot be assessed without source requirements. |
| NFR-12 | Partially evidenced | Fail safe “never auto-approve” invariant is documented in `app/modules/cases/state_machine.py` and exercised by state/pipeline tests; full NFR text is not present. |
| Other NFRs | Not yet traceable | NFR source document and IDs are not in this checkout. Security and privacy controls are listed in Section 5, but cannot be assigned to missing NFR IDs. |

## 11. Known limitations and risks

- Mock outputs are deterministic functional fixtures, not evidence of model accuracy or suitability for a real customer population.
- Government and blacklist mocks use platform controlled synthetic reference data. Real connectivity, data agreements, freshness, matching policy, outage behavior, and operational approvals remain open.
- The signed webhook and local mock bank validate the integration contract, not a partner bank’s production network, key operations, reconciliation or incident process.
- Full current pytest execution, PostgreSQL migration cycle and Docker end to end flows have not been confirmed in this checkout/session. The recorded Step 12 full suite and Compose checks have explicit gaps in `docs/PROGRESS.md`.
- `docs/openapi.json` is checked in and generated from the API; re-export after endpoint changes and keep prose contracts aligned.
- Some pre-Step 12 paragraphs in `flow-mapping.md` and `status-mapping.md` are stale about review API availability; reconcile them to avoid confusing integrators.
- No UR/NFR source is checked in, limiting analyst traceability and acceptance review. NFR accuracy targets await real providers and evaluation data.
