# Smart e-KYC Platform — backend

AI-powered remote identity verification for banks (Egyptian national ID).
This repository is developed **one step per commit**; the current state is
**Step 8: mock-only biometric verification from one encrypted selfie**.

## What exists today

- FastAPI ASGI app with structured JSON logging and a stable error envelope
  (`{"error": {"code", "message", "details"}}`).
- `GET /health` — probes PostgreSQL and Redis; returns `200` when healthy and
  `503` with code `SERVICE_UNAVAILABLE` when either dependency is down.
- SQLAlchemy 2.0 async engine/session factory, Alembic migrations and the full
  tenant-scoped encrypted schema from Step 2.
- Central multi-tenancy guards: tenant-scoped queries fail closed without a
  bank context; platform tables are explicitly marked `PlatformManaged`.
- Celery app with smoke-test tasks, a tenant-safe `process_case` template,
  dedicated `ai` queue/worker for `run_id_verification`, and the periodic
  `expire_stale_sessions` and `cleanup_orphan_documents` tasks.
- JWT login with Argon2 password hashing, Redis-backed per-IP/per-email
  lockout, `get_current_user`, `require_roles(...)` and `GET /auth/me`.
- Append-only `audit_logs` with a monotonic sequence, dedicated-key HMAC hash
  chain, database triggers, PII sanitizer, read endpoints and a verification
  CLI.
- Bank-app API keys (hash-only storage, rate limits, CLI provisioning),
  single-use launch tokens, client JWTs, versioned consent and an encrypted
  personal-information flow that creates the verification case in one
  transaction.
- National ID structure validation without an invented check digit (14 digits,
  century, real non-future date, governorate including 88, gender parity and
  DOB/gender cross-checks).
- Backend-agnostic encrypted file storage (`put/get/delete/exists`) with AES-256-GCM
  envelopes, a dedicated versioned storage master key and a swappable local/S3
  boundary. No static or public file-serving route exists.
- Client `POST /client/id-document`: magic-byte and Pillow validation, EXIF/GPS
  stripping, re-encoded metadata-free JPEG, per-bank duplicate hashing and
  atomic encrypted-file/DB-row persistence.
- Step 6 AI provider interfaces, typed bounded results, a single safe
  `invoke_ai` wrapper, lazy per-process registry, deterministic mock scenarios,
  a dev-only per-case scenario CLI, and a fail-safe `PipelineRunner` framework.
- Step 7 ID verification: ordered id stages, encrypted OCR/portrait artifacts,
  correction resume at `data_comparison`, per-bank thresholds and retry counters.
- Step 8 mock-only biometrics: one encrypted selfie for liveness and face match,
  ordered stages, independent retry counters, per-bank thresholds, a log-only
  handoff and no automated final decision.
- Docker Compose stack: `api`, `worker`, `ai_worker`, `beat`, `postgres`,
  `redis`.
- pytest, ruff, mypy and pre-commit configuration.

## Layout

I kept the requested `backend/` layout with one adaptation: Alembic lives in
`backend/alembic/` (the standard location) rather than inside `app/db/`, which
keeps migration tooling out of the importable application package.

```text
backend/
  app/
    main.py               ASGI app, lifespan, routers
    core/                 config, logging, errors, deps, health
    db/                   base, tenancy, session, models registry
    modules/
      audit/              append-only hash-chained audit log
      auth/               users, JWT login, RBAC, bootstrap CLI
      banks/               bank provisioning, API keys, bank-app auth
      sessions/            launch tokens, state machine, expiry
      client/              session, consent, personal-info, ID and biometric upload
      documents/           internal tenant/role-controlled document access
      cases/               case state machine and retry counters
      scoring/             ID/biometric thresholds (engine added in a later step)
      review/ ...          remaining domain modules
    ai/                   provider interfaces, mocks, wrapper, registry, CLI
    workers/              Celery app, tasks, pipeline runner, ID/biometric stages and hooks
    storage/              encrypted storage, envelope encryption and cleanup
  alembic/                migration environment and versions
  docs/                   status-mapping.md, flow-mapping.md, data-ownership.md
  tests/
  Dockerfile, docker-compose.yml, pyproject.toml, .env.example
```

## Prerequisites

- Python 3.11+ (3.12 used in Docker)
- Docker 24+ with the Compose v2 plugin (for the full stack)

## Run with Docker (recommended)

The security keys have **no defaults in application code**. Copy the example
environment file and replace the placeholder values before starting the stack:

```bash
cd backend
cp .env.example .env        # set real secrets (at least outside development)
docker compose up -d --build
curl http://localhost:8000/health
docker compose logs -f api worker ai_worker beat
docker compose down         # add -v to erase dev data
```

`docker compose` fails fast with a clear message if any required key is
missing. Never commit `.env`.

### Dev disk hygiene

`docker builder prune` is safe for reclaiming disposable build cache. Never run
`docker compose down -v` or `docker volume prune` unless you intend to erase
local development database, Redis and uploaded-document data.

### Security keys and startup

`ENCRYPTION_KEYS`, `ENCRYPTION_ACTIVE_KEY_VERSION`, `STORAGE_MASTER_KEYS`,
`STORAGE_ACTIVE_KEY_VERSION`, `BLIND_INDEX_KEY` and `AUDIT_HMAC_KEY` have no
defaults in application code. `app.main` resolves `Settings` at import time, so
a missing key fails startup in every environment; staging and production also
reject placeholder values and wildcard CORS origins. `STORAGE_MASTER_KEYS` is
dedicated to wrapping random per-file data keys and must differ from the PII,
HMAC and JWT secrets. Rotate it by adding a new version and switching
`STORAGE_ACTIVE_KEY_VERSION`; files written with an old version stay readable.
`BLIND_INDEX_KEY` is deliberately the single dedicated HMAC key for national-ID
blind indexes (which the abuse counter uses) — there is no separate
`NATIONAL_ID_HMAC_KEY` setting — and it must differ from the AES encryption keys
and the audit HMAC key. Tests use synthetic values under `ENVIRONMENT=testing`.

### AI providers and pipeline (Step 6)

Only the deterministic `mock` provider is registered. Each component has its
own `AI_PROVIDER_*` setting; an unknown provider or default mock scenario fails
startup. `AI_CALL_TIMEOUT_SECONDS` (default 10s) bounds each call through
`invoke_ai`; Celery soft/hard limits (`AI_TASK_SOFT_TIME_LIMIT_SECONDS` /
`AI_TASK_TIME_LIMIT_SECONDS`) are only backstops. The `ai_worker` service
consumes the `ai` queue with `AI_WORKER_CONCURRENCY`; the existing `worker`
continues to consume `default`.

Mocks and the per-case scenario CLI are confined to development unless
`ALLOW_MOCK_AI_IN_PROD=true` is set explicitly for a demo. Scenario overrides
store IDs and labels only — no PII or image data. See
`docs/ai-provider-guide.md` for interfaces, result contracts, all scenario
names, CLI usage and fail-safe behavior.

Apply migrations and bootstrap the first platform admin:

```bash
docker compose exec api alembic upgrade head
docker compose exec -e BOOTSTRAP_ADMIN_PASSWORD='a-strong-password' api \
  python -m app.modules.auth.bootstrap_admin \
  --email admin@example.com --full-name "Platform Admin"
```

The bootstrap command has **no default password** and refuses to create a
second platform admin.

## Run locally (without Docker)

Start PostgreSQL and Redis yourself, then:

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate    |    macOS/Linux: source .venv/bin/activate
python -m pip install -e ".[dev]"
cp .env.example .env        # set DATABASE_URL/REDIS_URL to localhost values
alembic upgrade head
uvicorn app.main:app --reload
```

Set `BOOTSTRAP_ADMIN_PASSWORD` in your shell and run
`python -m app.modules.auth.bootstrap_admin --email ... --full-name ...` to
create the first admin.

## Tests and static checks

```bash
python -m pytest -q
python -m ruff check app tests alembic
python -m ruff format --check app tests alembic
python -m mypy app
```

## Authentication and RBAC

`POST /auth/login` accepts `{"email", "password"}` and returns a short-lived
bearer token (`JWT_ACCESS_TOKEN_TTL_SECONDS`, default 900 seconds). Passwords
are stored as Argon2id hashes; refresh tokens are deliberately deferred.

- Failed logins return the generic `AUTH_INVALID_CREDENTIALS` error so an
  attacker cannot tell whether the email exists.
- Redis counters are keyed by both IP and a hash of the email. After
  `LOGIN_MAX_FAILURES` failures, both are locked out for
  `LOGIN_LOCKOUT_SECONDS`.
- `GET /auth/me` returns DB-sourced identity. The JWT `role`/`bank_id` claims
  are informational only: RBAC and tenant context always come from the user
  row (and the bank row is checked for suspension).
- Inactive users and users of suspended banks are rejected with
  `AUTH_ACCOUNT_INACTIVE`.

### Roles and permissions

| Role | Permissions today | Future steps |
| --- | --- | --- |
| `platform_admin` | `/auth/me`, all `/audit/*` reads and verification, user management services | Bank provisioning, scoring configuration, all admin APIs |
| `bank_reviewer` | `/auth/me`, tenant context from their bank | Tenant-scoped case review and manual decisions (Steps 11–12) |
| `auditor` | `/auth/me`, all `/audit/*` reads and verification (read-only) | Read-only case evidence exports |

Reviewers receive `403 FORBIDDEN` on both audit endpoints.

Platform-user JWTs (`typ=platform`, `aud=ekyc-platform`) cannot be used on
client endpoints; client JWTs (`typ=client`, `aud=ekyc-client`) cannot be used on
platform endpoints.

## Bank integration and client flow (Steps 4–5)

Provision a bank (including its exact redirect allow-list) and an API key with
the operator CLI; raw keys are printed once and only SHA-256 hashes are stored:

```bash
python -m app.modules.banks.cli create-bank --name "Bank A" --code BKA \
  --allowed-redirect-url "https://bank-a.example/return" \
  --callback-url "https://bank-a.example/callback" --default-language ar
python -m app.modules.banks.cli create-api-key --bank-id <bank-id> --label bank-a
# Also available: revoke-api-key, rotate-api-key
```

Endpoints (full contract, curl flow and error codes in
`docs/flow-mapping.md`):

- `POST /bank/sessions` (`X-API-Key`) — idempotent per bank + `client_reference`;
  reissue invalidates the previous launch token. `return_url` must be in the
  bank's allow-list.
- `POST /client/session/redeem` — single-use, atomic launch-token redemption in
  exchange for a short-lived client JWT.
- `GET /client/session`, `GET /client/consent-notice`, `POST /client/consent`,
  `POST /client/personal-info` — client JWT flow; consent decisions are final
  and idempotent, personal information is encrypted and the case is created in
  one transaction. `GET /client/session` also returns the current step,
  `file_upload` attempts remaining, whether an ID document is present, its
  version and the latest stable error codes.
- `POST /client/id-document` — client JWT and one multipart `file` field;
  validates and encrypts the ID front, stores only opaque metadata and moves
  the case to `id_verification_in_progress`.

Sessions expire lazily on client requests and via the `beat` service running
`app.workers.tasks.expire_stale_sessions`. Rate limits are Redis-backed per API
key, per redeeming IP and per session. Responses expose only a masked national
ID (`29**********79`); audit metadata never contains PII.

The national ID validator (`app/core/national_id.py`) checks only officially
published structure — no check digit is invented. See `docs/flow-mapping.md`
for the full rule list and `docs/status-mapping.md` for the `rejected` session
status used by pre-case and retry-limit rejections.

## ID document upload (Step 5)

Uploads are accepted only while the case is `ready_for_id_verification` or
`resubmission_required`; any other status returns `SESSION_NOT_READY`. The
single multipart field is named `file`. The server ignores the client filename
and declared content type, enforces the 8 MB default cap while streaming,
detects JPEG/PNG/WebP from magic bytes, decodes with a pixel ceiling, rejects
corrupt/truncated/animated/extreme-ratio images and applies EXIF orientation.
It then re-encodes a metadata-free JPEG and stores its SHA-256 plus non-PII
indicators. The original bytes, filename and EXIF/GPS metadata are never stored.

```bash
curl -s -X POST http://localhost:8000/client/id-document \
  -H "Authorization: Bearer <client-jwt>" \
  -F 'file=@/path/to/id-front.png;type=image/png'
```

Invalid files return `INVALID_FILE` with
`details.reason_code` (for example `FILE_UNSUPPORTED_FORMAT`) and
`details.attempts_remaining`. Invalid uploads consume only the `file_upload`
retry counter; the third failure rejects the case and session, stores an
unsigned `Decision` with `RETRY_LIMIT_EXCEEDED` and audits it. A repeated image
is reported via `duplicate_document_hash` only when another case of the **same
bank** has the same normalised hash; other banks' cases never match.

Files are encrypted with a fresh data key wrapped by the versioned
`STORAGE_MASTER_KEYS` key ring and written under `{bank_id}/{case_id}/{uuid}`.
The DB row is written only after the encrypted file succeeds; any later failure
deletes the file. An internal `DocumentService.read_content(document_id, actor)`
allows only same-bank reviewers and audits `document_accessed`; there is no
reviewer HTTP endpoint yet. `enqueue_id_verification(case_id)` still sets
`id_verification_in_progress` in the upload transaction, but Step 6 now queues
`run_id_verification` **after commit** on the `ai` queue with only `bank_id` and
`case_id` as string arguments.

## Biometric verification (Step 8)

One encrypted selfie serves both passive liveness and ID-portrait face match.
No government registry, blacklist, scoring engine or final decision runs in this
step. `BIOMETRIC_VERIFICATION_PASSED` is the terminal status here; the automated
next-step hook only logs and leaves the case status untouched.

### Endpoints

- `POST /client/biometric/start` — client JWT. Requires a session linked to a
  pre-biometric case, ID verification passed (or a biometric resubmission), and
  an active encrypted `ID_PORTRAIT`. Returns stable capture instruction codes,
  attempts remaining and `idempotent`. The first call audits
  `biometric_started`; repeats are idempotent.
  - `BIOMETRIC_NOT_ALLOWED`: session not linked/no case, or a terminal/
    post-biometric case state.
  - `ID_VERIFICATION_REQUIRED`: pre-ID states, an ID resubmission group, or a
    missing active `ID_PORTRAIT`.
- `POST /client/selfie` — client JWT and one multipart field named `file`. The
  newest selfie supersedes the previous encrypted version, clears stale
  biometric failure codes and restarts the whole biometric pipeline from
  `selfie_quality`. Responses contain only document id, case status, version,
  checksum, two boolean replay flags and `next_step`; never keys, image bytes,
  scores or PII.
- `GET /client/session` — adds `biometric_current_stage`,
  `biometric_failure_codes`, `biometric_attempts_remaining`
  (`selfie_upload`, `selfie_quality`, `liveness_face_match`),
  `total_selfie_uploads` and `required_action`. Permitted actions are
  `CAPTURE_NEW_SELFIE`, `WAIT`, `CORRECT_PERSONAL_DATA`, `UPLOAD_NEW_ID_IMAGE`
  and `NONE` (the last one also covers exhausted upload limits).

Capture instruction codes are fixed: `CAPTURE_ONE_CLEAR_FACE_SELFIE`,
`LOOK_STRAIGHT_AT_CAMERA`, `ENSURE_EVEN_LIGHTING`, `REMOVE_FACE_COVERINGS`.

### Upload hardening and counters

Selfie validation is Step 5-style but reads only `SELFIE_*` settings:
`SELFIE_MAX_UPLOAD_BYTES` (8 MB), `SELFIE_MIN_WIDTH`/`SELFIE_MIN_HEIGHT` (300),
`SELFIE_MAX_WIDTH`/`SELFIE_MAX_HEIGHT` (8000), `SELFIE_MAX_PIXELS`
(40,000,000), `SELFIE_MAX_ASPECT_RATIO` (4.0), `SELFIE_ALLOWED_FORMATS`
(JPEG/PNG/WEBP), `SELFIE_RETENTION_DAYS` (90),
`SELFIE_UPLOAD_MAX_REQUESTS` (20), `SELFIE_UPLOAD_WINDOW_SECONDS` (300) and
`MAX_TOTAL_SELFIE_UPLOADS` (6). Rate limits are Redis fixed windows keyed by
both session and client IP and are checked before the service; rate-limited
requests do not consume a retry counter.

Every attempt reaching the service counts toward the per-case total, including
an invalid image. Attempt 7 returns `409 TOTAL_UPLOAD_LIMIT_EXCEEDED`, is
audited with biometric metadata and is committed before refusal. Invalid files
return `INVALID_FILE` with `details.reason_code` from `FileErrorCode` and
`details.attempts_remaining`, and consume only `selfie_upload`. Three invalid
uploads reject the case and session with an unsigned `Decision` carrying
`RETRY_LIMIT_EXCEEDED`. `duplicate_selfie_hash` compares other cases in the
same bank only; `selfie_equals_id_image` compares the active `ID_FRONT`/
`ID_PORTRAIT` checksum. Both are flag-only and stored in stage indicators.

### Stages, thresholds and routing

`BIOMETRIC_VERIFICATION_STAGES` runs in this fixed order and stops at the first
non-`PASSED` stage:

1. `selfie_quality` (`selfie_upload` is upload telemetry, not a provider gate)
2. `liveness`
3. `face_match`
4. `biometric_result` (sets `BIOMETRIC_VERIFICATION_PASSED`)

Retry counters are independent: `selfie_upload`, `selfie_quality` and the
shared `liveness_face_match` (used by liveness and face match), each with
`MAX_STAGE_ATTEMPTS=3`. `liveness` and `face_match` share the counter by
product decision; quality failures consume only `selfie_quality`. A new selfie
always restarts every stage, while a reviewer resubmission from
`PENDING_MANUAL_REVIEW` reuses the captured selfie and consumes no counter.

Per-bank `biometric_thresholds` JSON is seeded with safe defaults for existing
banks and for `create_bank`: quality minima `0.70`
(`face_visibility`, `resolution`, `lighting`, `blur`, `position`, `presence`
and `selfie_quality_min_score`), `liveness_pass_min=0.80`,
`liveness_suspicious_max=0.40`, `face_match_match_min=0.80` and
`face_match_ambiguous_min=0.60`. `validate_biometric_thresholds` rejects
unknown keys, non-numeric/out-of-range values,
`suspicious_max >= pass_min` and `ambiguous_min >= match_min` with
`BIOMETRIC_THRESHOLDS_INVALID` (HTTP 500). A bad configuration fails loudly;
it never falls back to defaults or silently passes a case.

Routing is fail-safe: definite low/suspicious results request a new selfie
(`RESUBMISSION_REQUIRED` with resubmission group `biometric`), REVIEW/
borderline/ambiguous results go to `PENDING_MANUAL_REVIEW`, exhausted retry
stages reject with an unsigned `Decision`, and provider `ERROR`/timeout at any
stage goes to `PENDING_MANUAL_REVIEW` with `AI_PROCESSING_FAILURE` — never to
PASS. Audit events are `biometric_started`, `selfie_document_uploaded`, `selfie_document_rejected_invalid`,
`selfie_document_superseded`, `biometric_total_upload_limit_exceeded`,
`biometric_stage_started`, `selfie_quality_passed`, `selfie_quality_failed`,
`liveness_passed`, `liveness_failed`, `face_match_passed`, `face_match_failed`,
`biometric_result_passed`, `biometric_result_failed`,
`biometric_verification_passed`, `biometric_verification_manual_review`,
`biometric_verification_resubmission_required`, `biometric_automated_handoff`,
`reviewer_resubmission_no_retry` and the reused `retry_limit_exceeded`.
Metadata contains stable codes, stage names, counts and ids only.

## Audit log

`audit_logs` stores: `id`, `sequence_number`, `actor_type`, `actor_id`,
`bank_id` (nullable attribute, not a tenant filter), `action`, `target_type`,
`target_id`, `metadata`, `ip`, `user_agent`, `created_at`, `prev_hash`, `hash`.

- `hash = HMAC-SHA256(AUDIT_HMAC_KEY, canonical_entry + prev_hash)`. The key is
  dedicated and distinct from encryption/blind-index keys; there is no default.
- Appends are serialised by a PostgreSQL advisory lock plus a locked singleton
  chain-head row. SQLite tests additionally use an in-process mutex.
- PostgreSQL triggers block `UPDATE` and `DELETE` on `audit_logs`; the service
  is the only append path.
- `app.modules.audit.record(...)` (alias `record_audit`) is the reusable
  service; `record_request(...)` is the HTTP helper that fills IP/user-agent.
- The sanitizer redacts PII-like keys and values (names, national IDs, emails,
  phone numbers, addresses, document images, raw OCR) from `metadata`. Store
  IDs and reason codes only.
- `GET /audit/logs` supports filters `action`, `actor`, `target`, `bank_id`,
  `from`, `to`, plus `limit`/`offset` pagination.
- `GET /audit/verify` returns
  `{valid, entries_checked, first_broken_sequence, reason}`.
- `python -m app.modules.audit.verify_chain` prints the same result and exits
  non-zero when tampering is detected.

Implemented actions through Step 5: `auth.login.success`, `auth.login.failure`,
`auth.lockout`, `user.created`, `user.updated`, `user.suspended`,
`bank_session_created`, `launch_token_redeemed`, `launch_token_rejected`,
`consent_accepted`, `consent_declined`, `personal_info_rejected_validation`,
`personal_info_accepted`, `case_created`, `session_expired`,
`national_id_attempt_limit_exceeded`, `api_key_created`, `api_key_revoked`,
`api_key_used_failed`, `id_document_uploaded`, `id_document_rejected_invalid`,
`id_document_superseded`, `document_accessed`, `document_orphan_deleted` and
`retry_limit_exceeded`.

Step 6/6.1: `ai.stage.started`, `ai.stage.completed`, `ai.stage.failed`,
`ai.pipeline.noop`, `case.redispatch_queued` and
`case.redispatch_limit_exceeded`.

Step 7: `id_stage_started`, `image_quality_passed`, `image_quality_failed`,
`ocr_passed`, `ocr_failed`, `data_comparison_passed`,
`data_comparison_mismatch`, `data_correction_submitted`,
`forgery_check_passed`, `forgery_check_suspicious`, `portrait_extracted`,
`portrait_not_found`, `id_verification_passed`,
`id_verification_manual_review`, `id_verification_resubmission_required` and
`total_upload_limit_exceeded`.

Step 8: `biometric_started`, `selfie_document_uploaded`, `selfie_document_rejected_invalid`,
`selfie_document_superseded`, `biometric_total_upload_limit_exceeded`,
`biometric_stage_started`, `selfie_quality_passed`, `selfie_quality_failed`,
`liveness_passed`, `liveness_failed`, `face_match_passed`, `face_match_failed`,
`biometric_result_passed`, `biometric_result_failed`,
`biometric_verification_passed`, `biometric_verification_manual_review`,
`biometric_verification_resubmission_required`, `biometric_automated_handoff`
and `reviewer_resubmission_no_retry`.

Actions planned for later steps (documented now so we do not invent ad-hoc
strings): `decision.issued`, `manual_review.opened`, `manual_review.submitted`,
`callback.sent`, `callback.failed`.

## Data ownership

See `docs/data-ownership.md`. Tenant-owned tables carry a mandatory `bank_id`;
banks, users, API keys and the audit tables are platform-managed. `documents`
metadata is tenant-scoped, while encrypted bytes live under opaque
`{bank_id}/{case_id}/{uuid}` storage keys outside the database. The future mock
government registry and blacklist datasets will also be platform-managed
reference data.

## API errors

All errors share one shape so the frontend can localise messages:

```json
{"error": {"code": "VALIDATION_ERROR", "message": "...", "details": {}}}
```

Codes are defined once in `app/core/errors.py` (`ErrorCode`,
`FieldErrorCode` for per-field validation details and `FileErrorCode` for
`INVALID_FILE.details.reason_code`).

Step 8 adds `BIOMETRIC_NOT_ALLOWED`, `ID_VERIFICATION_REQUIRED`,
`BIOMETRIC_THRESHOLDS_INVALID`, `SELFIE_FACE_NOT_PRESENT`,
`SELFIE_FACE_NOT_VISIBLE`, `SELFIE_LOW_RESOLUTION`, `SELFIE_POOR_LIGHTING`,
`SELFIE_BLURRY`, `SELFIE_FACE_NOT_CENTERED`, `SELFIE_QUALITY_INSUFFICIENT`,
`LIVENESS_SUSPICIOUS`, `LIVENESS_BORDERLINE`, `FACE_NOT_DETECTED`,
`FACE_MATCH_LOW` and `FACE_MATCH_AMBIGUOUS`. It reuses `INVALID_FILE`,
`RATE_LIMITED`, `RETRY_LIMIT_EXCEEDED`, `TOTAL_UPLOAD_LIMIT_EXCEEDED` and
`AI_PROCESSING_FAILURE` for upload and pipeline failures.

## Roadmap

1. Step 1 — scaffolding, health check, tooling.
2. Step 2 — DB models, migrations, multi-tenancy base and status mapping.
3. Auth, RBAC and hash-chained audit log.
4. Step 4 — bank API keys, sessions, consent, personal info, case creation and
   the national ID structure validator.
5. Step 5 — encrypted storage, ID upload and file validation.
6. AI interfaces, deterministic mocks and the Celery pipeline framework.
7. ID verification stage with retry counters.
8. **Step 8 (current)** — mock-only biometric stage (single selfie).
9. Mock government and blacklist services.
10. Scoring and decision engine.
11. Signed decisions, bank callback and mock bank client.
12. Manual review APIs and reviewer notifications.
13. Admin/auditor APIs, seed script, retention job and final docs.
