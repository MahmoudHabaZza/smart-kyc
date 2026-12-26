# Smart e-KYC Platform — backend

AI-powered remote identity verification for banks (Egyptian national ID).
This repository is developed in steps. The backend implements Steps 1–13:
signed decisions, manual review, admin/auditor controls, privacy operations,
and the transactional audit outbox. The Step 14 closure work adds handover,
architecture, traceability, test-report, and limitations documentation. Automated
checks and decisions are backend-triggered only. Current verification status is
in [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md); dated evidence is in
[docs/PROGRESS.md](docs/PROGRESS.md).
Terminal decisions are signed with Ed25519, delivered through a durable outbox,
can be pulled by the bank and are independently verified by a dev-only mock bank
service. Reviewers can inspect cases, approve, reject, request resubmission, poll notifications and view their own action history; see `docs/review.md`.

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
  dedicated `ai` queue/worker for `run_id_verification` and
  `run_biometric_verification`, a `default`-queue `run_automated_verification`
  task for Step 9 I/O checks, and the periodic `expire_stale_sessions`,
  `cleanup_orphan_documents`, `redispatch_stuck_cases` and daily retention tasks.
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
  ordered stages, independent retry counters and per-bank thresholds. A clean
  pass now hands off to Step 9 in the same transaction.
- Step 9 automated checks: ordered completeness, blacklist and government
  stages with deterministic mock services, fail-safe routing and a real
  post-commit dispatch to the `default` queue. Hard rejections create terminal
  decisions that are signed and queued by Step 11A; the clean result hands off
  to Step 10.
- Step 10 decision engine: pure deterministic scoring, tenant-owned weights and
  floors, one PII-free `score_evaluations` row per case and watchdog coverage for
  `decision_in_progress`. A low score, bad config or engine error never
  auto-approves and never rejects by itself; all route to manual review.
- Step 11A/11B signed delivery: every terminal `VERIFIED`, `REJECTED` or
  `CANCELLED` decision carries a versioned, PII-free canonical payload and
  Ed25519 signature; one durable tenant-scoped outbox row retries public HTTPS
  callbacks with SSRF pinning. Banks pull decisions by session, clients receive
  only an untrusted redirect hint, and a separate mock bank service verifies the
  raw webhook bytes against its own JWKS cache and SQLite store. Manual-review
  decisions remain unsigned.
- Docker Compose stack: `api`, `worker`, `ai_worker`, `beat`, `postgres`,
  `redis`, `mock_bank`.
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
      scoring/             ID/biometric/external thresholds and the Step 10 engine
      decisions/           canonical signing, terminal decisions and bank pull
      signing/             Ed25519 key ring, JWKS, payload and operator CLI
      delivery/            authenticated callback outbox and SSRF guards
      review/ ...          remaining domain modules
    ai/                   provider interfaces, mocks, wrapper, registry, CLI
    external/             mock government/blacklist clients, wrapper, scenarios, CLI
    workers/              Celery app, tasks, pipeline runner, ID/biometric/automated stages and hooks
    storage/              encrypted storage, envelope encryption and cleanup
  mock_bank/              independent dev-only webhook receiver, verifier and SQLite store
  alembic/                migration environment and versions
  docs/                   status-mapping.md, flow-mapping.md, scoring.md, data-ownership.md, ai-provider-guide.md, bank-integration.md, openapi.json
  scripts/                operator CLIs, smoke_flow.py, setup_mock_bank.py, export_openapi.py
  tests/
  Dockerfile, docker-compose.yml, pyproject.toml, uv.lock, .env.example
```

## Prerequisites

- Python 3.11+ (3.12 used in Docker)
- [uv](https://docs.astral.sh/uv/) 0.11.9 (the project installer; `uv.lock` is committed)
- Docker 24+ with the Compose v2 plugin (the supported way to run the full stack)

## Run with Docker (recommended)

The security keys have **no defaults in application code**. Copy the example
environment file and replace the placeholder values before starting the stack:

```powershell
cd backend
if (-not (Test-Path -LiteralPath .env)) { Copy-Item .env.example .env }
# Set local secrets in .env before startup; use real secrets outside development.
docker compose up -d --build
docker compose exec -T mock_bank python -m scripts.setup_mock_bank
curl.exe -fsS http://localhost:8000/health
docker compose ps
docker compose down         # optional; preserves volumes, never add -v
```

`docker compose` fails fast with a clear message if any required key is
missing. Never commit `.env`. The images install with **uv** using the committed
`uv.lock` (`uv sync --frozen`); pip is used only to install uv itself inside the
build image. Docker Compose runs real Linux Celery prefork workers and is the
supported way to run API, workers, beat, PostgreSQL, Redis and the dev mock bank.

### Host-on-Windows note

The Windows host is useful for editing and unit tests, but Celery's prefork pool
does not start reliably there. If you must run a worker directly on Windows, add
`--pool=solo`. This is a host-only workaround: the Docker services use the
normal Linux prefork pool. Do not use the host workaround to judge the Compose
stack.

### Docker disk hygiene

Check free space before and after image builds. Keep at least 7 GB free on C:
and 30 GB free on D:. The small `Docker\wsl\main\ext4.vhdx` on C: is expected;
Docker's `docker_data.vhdx` belongs on D:. Leave both files in place for Docker
Desktop to manage. Do not delete, move or rename either VHDX file.

Use `docker system df -v` to review image, build-cache and volume use. To reclaim
disposable build artifacts, `docker builder prune -f` clears build cache and
`docker image prune -f` removes dangling images. These commands preserve named
volumes. `docker compose down` also preserves the PostgreSQL, Redis, document
storage and mock-bank volumes. Do not use `docker compose down -v`,
`docker volume prune`, `docker volume rm` or `docker system prune` for routine
cleanup.

### Security keys and startup

`ENCRYPTION_KEYS`, `ENCRYPTION_ACTIVE_KEY_VERSION`, `STORAGE_MASTER_KEYS`,
`STORAGE_ACTIVE_KEY_VERSION`, `BLIND_INDEX_KEY`, `AUDIT_HMAC_KEY` and (outside
development) `SIGNING_KEYS`/`SIGNING_ACTIVE_KID` have no usable defaults in
application code. `app.main` resolves `Settings` at import time, so a missing
key fails startup in every environment; staging and production also
reject placeholder values and wildcard CORS origins. `STORAGE_MASTER_KEYS` is
dedicated to wrapping random per-file data keys and must differ from the PII,
HMAC and JWT secrets. Rotate it by adding a new version and switching
`STORAGE_ACTIVE_KEY_VERSION`; files written with an old version stay readable.
`BLIND_INDEX_KEY` is deliberately the single dedicated HMAC key for national-ID
blind indexes (which the abuse counter uses) — there is no separate
`NATIONAL_ID_HMAC_KEY` setting — and it must differ from the AES encryption keys
and the audit HMAC key. Tests use synthetic values under `ENVIRONMENT=testing`.

`SIGNING_KEYS` is a JSON map of `kid` → base64url-encoded raw 32-byte Ed25519
private key. Generate one with
`python -m app.modules.signing.cli generate --kid <kid>` and inspect the public
ring with `python -m app.modules.signing.cli show`. Only `SIGNING_ACTIVE_KID`
signs new payloads; retired kids remain published at `GET /.well-known/ekyc-keys`
so old signatures stay verifiable. No usable key is hard-coded in application
code, and development-only example keys must be replaced before deployment.
`mock_bank` receives only the public JWKS URL; it imports nothing from `app`,
receives no platform secrets and cannot sign anything.

For the local development quick start, keep the full template in
`backend/.env.example` and copy it to the untracked `.env` file before startup.
The application requires these six settings to be present even in development:
`ENCRYPTION_KEYS`, `ENCRYPTION_ACTIVE_KEY_VERSION`, `BLIND_INDEX_KEY`,
`STORAGE_MASTER_KEYS`, `STORAGE_ACTIVE_KEY_VERSION`, and `AUDIT_HMAC_KEY`.
The example file contains development-only placeholders for them. Outside
development, supply operator-managed values and a complete `SIGNING_KEYS` ring
plus `SIGNING_ACTIVE_KID`; never reuse the example values.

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

### External verification services (Step 9)

Step 9 uses the same deterministic-mock gate for two I/O-backed services:
`GOV_PROVIDER=mock` and `BLACKLIST_PROVIDER=mock`. Unknown provider names fail
startup. `EXTERNAL_CALL_TIMEOUT_SECONDS` (5.0), `EXTERNAL_SERVICE_MAX_RETRIES`
(2) and `EXTERNAL_RETRY_BACKOFF_SECONDS` (1.0) bound each call and its in-task
retries; unlike client retries, these do not consume `RetryStage` counters.
Per-case scenario overrides are dev-only and use the `ALLOW_MOCK_AI_IN_PROD`
gate. See `docs/ai-provider-guide.md` for the wrapper contract, scenario labels,
CLI commands and the `default`-queue difference.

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
uv sync --frozen --extra dev
cp .env.example .env        # set DATABASE_URL/REDIS_URL to localhost values
uv run alembic upgrade head
uv run uvicorn app.main:app --reload
```

## Troubleshooting

### PostgreSQL password authentication fails after a password change

PostgreSQL reads `POSTGRES_PASSWORD` only when its data directory is initialized.
Changing `.env` later updates the password sent by Compose but does not update the
role password already stored in the existing `postgres_data` volume. Check that
`POSTGRES_USER`, `POSTGRES_DB`, `POSTGRES_PASSWORD`, and `DATABASE_URL` agree,
including any `.env` values overriding the Compose defaults.

First repair the existing development database through its local socket, passing
the password through the container environment rather than putting it in shell
history:

```bash
docker compose exec -T postgres sh -c \
  'psql -U "$POSTGRES_USER" -d postgres -v user="$POSTGRES_USER" -v pw="$POSTGRES_PASSWORD"' \
  <<'SQL'
ALTER USER :"user" WITH PASSWORD :'pw';
SQL
docker compose exec -T postgres sh -c \
  'PGPASSWORD="$POSTGRES_PASSWORD" psql -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "select 1"'
```

Passwords containing URL-reserved characters must be percent-encoded in
`DATABASE_URL` (for example, `@` becomes `%40`); the raw value remains in
`POSTGRES_PASSWORD`. The supplied development password is alphanumeric plus
underscores so the example URL needs no encoding.

Only as a last resort, and only for disposable local development/test data, stop
Compose with plain `docker compose down`, verify the exact project-scoped
`<compose-project>_postgres_data` volume, then remove only that PostgreSQL data
volume and start Compose again. This deletes that database's contents. Never
remove Redis, document-storage, or mock-bank volumes to repair PostgreSQL auth.

If Docker reports a read-only filesystem or containerd metadata write failure,
restart Docker Desktop, free disk space on C:, then run `wsl --shutdown` from an
elevated Windows terminal if needed. Do not prune or recreate application data
volumes to work around a broken Docker engine.

### Fresh PostgreSQL migration verification

With Compose running, use the reusable cycle script. It reads the effective
`DATABASE_URL` from the API container, creates a uniquely named temporary DB,
runs both schema comparisons around a full downgrade/upgrade, and drops only
that temporary DB:

```bash
docker compose exec -T api python scripts/migration_cycle.py
```

Set `BOOTSTRAP_ADMIN_PASSWORD` in your shell and run
`uv run python -m app.modules.auth.bootstrap_admin --email ... --full-name ...`
to create the first admin.

## Tests and static checks

```bash
uv run pytest -q
uv run ruff check app scripts tests alembic
uv run ruff format --check app scripts tests alembic
uv run mypy app
```

The same commands work inside Compose, for example
`docker compose exec api uv run pytest -q`.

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
| `platform_admin` | `/auth/me`, bank/key/user administration, scoring configuration, mock demo data, stats and all `/audit/*` reads | Platform-wide; mock mutations are environment guarded |
| `bank_reviewer` | `/auth/me`, tenant context from their bank | Tenant-scoped case review and manual decisions (Steps 11–12) |
| `auditor` | `/auth/me`, `/audit/*` reads/export and `GET /admin/stats` (read-only) | Platform-wide aggregates and audit events |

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
- `GET /.well-known/ekyc-keys` — public JWKS for banks verifying signed
  decisions (no credentials needed).
- `GET /bank/sessions/{session_id}/decision` — bank API key; returns an
  unexpired signed decision with its canonical payload, kid and signature.
- `GET /client/session`, `GET /client/consent-notice`, `POST /client/consent`,
  `POST /client/personal-info` — client JWT flow; consent decisions are final
  and idempotent, personal information is encrypted and the case is created in
  one transaction. A declined consent writes a pre-case `CANCELLED` decision.
  `GET /client/session` also returns the current step,
  `file_upload` attempts remaining, whether an ID document is present, its
  version and the latest stable error codes. For Step 9 it exposes only
  `automated_current_stage` (a `StageType` value) plus the generic
  `verification_outcome` (`NONE`, `VERIFICATION_REJECTED`, `PENDING_REVIEW`);
  screening statuses, reason codes, list/match types and PII stay server-side.
- `GET /client/session/redirect` — client JWT; `303` to the exact registered
  `return_url` with only `session_id` and lowercase `outcome`
  (`verified|rejected|pending_review|cancelled`). It carries no signature,
  decision id, reason code or score and must be treated as untrusted.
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
retry counter; the third failure rejects the case and session, stores a signed
`Decision` with `RETRY_LIMIT_EXCEEDED` and audits it. A repeated image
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
The Step 8 gates themselves are unchanged; a clean pass still sets
`BIOMETRIC_VERIFICATION_PASSED`, then moves to
`AUTOMATED_VERIFICATION_IN_PROGRESS` in the same transaction and queues Step 9
after commit. The backend-triggered Step 9/10/11A chain then signs any terminal
decision.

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
uploads reject the case and session with a signed `Decision` carrying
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
stages reject with a signed `Decision`, and provider `ERROR`/timeout at any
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

## Automated verification (Step 9)

No new client endpoint starts these checks. A clean `biometric_result` moves the
case to `automated_verification_in_progress` and the after-commit hook enqueues
`run_automated_verification` on the `default` queue (only `bank_id` and `case_id`
as strings). The watchdog also rediscovers that in-progress status. The final
`enqueue_decision` hook dispatches Step 10; Step 11A then signs and delivers
terminal decisions. Reviewer APIs remain out of scope.

`AUTOMATED_VERIFICATION_STAGES` runs in this fixed order:

1. `completeness_check`
2. `blacklist_screening`
3. `government_check`
4. `automated_checks_result`

The names are `StageType` values. Blacklist is deliberately screened before the
government lookup so a known bad actor is rejected without querying the fake
registry (a deviation from Activity Diagram 4). Historical labels such as
`data_match`, `forgery`, `ocr_extraction`, `data_comparison`,
`forgery_detection`, `portrait_extraction`, `id_result`, `government` and
`blacklist` remain for older `stage_results` rows and must not be renamed.

### Service wrapper and mocks

`app/external/invoker.py::invoke_external` is the single call path. Provider
methods take no arguments: case fields and the DB session live in a
`ContextVar`, Pydantic strict models validate every payload, and exceptions,
timeouts and malformed payloads become typed `ERROR` results. `mock` clients
read only the platform-owned fake tables `mock_gov_records` and
`mock_blacklist_entries`; they never contact a real registry. Transient service
failures are retried inside the Celery task with exponential backoff
(`EXTERNAL_RETRY_BACKOFF_SECONDS * 2**retry_index`, at most
`EXTERNAL_SERVICE_MAX_RETRIES` extra attempts) and do not consume client retry
counters. Malformed payloads (`EXTERNAL_INVALID_RESPONSE`) are not retried.
`ERROR` and timeout outcomes always route to manual review, never auto-approval.
Only `mock` providers are registered; unknown `GOV_PROVIDER` or
`BLACKLIST_PROVIDER` values fail startup, and mocks/scenario writes refuse to
run outside development unless `ALLOW_MOCK_AI_IN_PROD=true`.

### Mock data and dev CLI

Per-case scenario overrides are tenant-scoped rows in
`external_scenario_overrides` (IDs and labels only). Write/clear commands reuse
the AI demo gate. Government labels: `match`, `mismatch_name`, `mismatch_dob`,
`mismatch_gender`, `not_found`, `temporary_error`, `permanent_error`,
`invalid_response`, `timeout`. Blacklist labels: `clear`, `id_match`,
`name_match`, `error`, `invalid_response`, `timeout`. The CLI also accepts the
`all` service shortcut, which accepts labels from either list.

```bash
python -m app.external.cli set-scenario --case-id <uuid> --service government --scenario mismatch_name
python -m app.external.cli set-scenario --case-id <uuid> --service blacklist --scenario id_match
python -m app.external.cli list-scenario --case-id <uuid>
python -m app.external.cli clear-scenario --case-id <uuid> --service government
```

### Per-bank gates and routing

`scoring_configs.external_thresholds` is tenant-scoped, seeded by `create_bank`
and migration `f7c2a9d4b6e1`. It has exactly two keys:
`gov_name_similarity_min=0.80` and
`blacklist_name_only_action=reject` (or `manual_review`). Unknown keys,
non-numeric/out-of-range similarity or any other action raise
`EXTERNAL_THRESHOLDS_INVALID` (HTTP 500) before stage writes; there is no silent
fallback.

| Outcome | Case result |
| --- | --- |
| Missing personal info, OCR data, ID portrait or passed ID/biometric result | `pending_manual_review` with `INCOMPLETE_VERIFICATION`; this is a system-integrity gap, not `resubmission_required` |
| Blacklist `ID_EXACT` hit | `rejected` with `BLACKLIST_MATCH`; the registry is not queried |
| Blacklist `NAME_ONLY` hit | `rejected` with `BLACKLIST_MATCH` by default, or `pending_manual_review` with `BLACKLIST_NAME_ONLY_REVIEW` for a bank override |
| Blacklist `ERROR`/timeout | `pending_manual_review` with `BLACKLIST_UNAVAILABLE` |
| Registry `ERROR`/timeout (temporary) | `pending_manual_review` with `GOV_UNAVAILABLE` |
| Registry permanent/invalid response | `pending_manual_review` with `GOV_VERIFICATION_FAILED` |
| Registry `NOT_FOUND` | `pending_manual_review` with `GOV_RECORD_NOT_FOUND` |
| Registry identity mismatch | `pending_manual_review` with `GOV_IDENTITY_MISMATCH`; only field names such as `full_name` are stored |
| All four stages pass | `automated_checks_passed`; `enqueue_decision` dispatches Step 10 |

A future reviewer must not approve a case unless `blacklist_status == clear`;
that is a forward constraint for Step 12, not an implemented manual-review API.

`GET /client/session` adds only `automated_current_stage` (a stage name) and
`verification_outcome`. The outcome is `NONE`, `VERIFICATION_REJECTED` or
`PENDING_REVIEW`; the response never contains `BLACKLIST_*`/`GOV_*` codes,
screening statuses, list/match types, similarity scores, names, addresses or
national IDs. Stage results, audit rows, decisions and logs likewise carry only
identifiers, stage names, stable codes, counts, field/list/match-type labels and
the non-PII `name_similarity` ratio - never field values.

## Signed decisions and delivery (Steps 11A/11B)

Every terminal `Decision` (`verified`, `rejected` or `cancelled`) is signed in
the same transaction that persists it and creates its outbox row. Signing uses
Ed25519 and a canonical JSON payload with sorted keys, no whitespace, UTF-8 and
microsecond UTC timestamps ending in `Z`. The version-1 payload contains only
`version`, `decision_id`, `session_id`, `client_reference`, `bank_id`, `outcome`,
`decided_at`, `issued_at`, `expires_at`, `nonce`, `kid`, `summary`, plus
`reason_codes` for `rejected`/`cancelled`. No score, threshold, PII or image is
ever signed or disclosed to the applicant. `decision_ttl_seconds` (900) bounds
replay by both the bank pull and the delivery worker, and keeps the signed
payload valid through the default callback retry schedule. The exact contract,
frozen vectors and Python/Node examples are in `docs/bank-integration.md`.

`create_decision` is idempotent per case/session. A signing failure for
`verified` downgrades to `pending_manual_review` with `SIGNATURE_FAILURE` and no
delivery; `rejected`/`cancelled` keep their outcome and retry up to
`SIGNATURE_MAX_RETRIES` with bounded jitter, then audit
`signature_failed_persistent`. A signed decision row is immutable at the
database level; only delivery bookkeeping columns remain mutable. Manual-review
and resubmission decisions stay unsigned. Consent decline writes a pre-case
`cancelled` decision with `CONSENT_DECLINED` and `case_id = NULL`.

One tenant-scoped `decision_deliveries` row uses a deterministic UUID derived
from the decision id. Statuses are `pending`, `processing`, `sent`, `failed`,
`permanent_failure` and `expired`. A bank without a callback URL gets a
`permanent_failure` row with `CALLBACK_URL_MISSING`. The POST sends the raw
canonical JSON with `Content-Type: application/json` and these headers:

| Header | Meaning |
| --- | --- |
| `X-EKYC-Decision-Id` | Equals `payload.decision_id`. |
| `X-EKYC-Delivery-Id` | Stable UUIDv5 from the decision id; identical on every retry. |
| `X-EKYC-Timestamp` | UTC send time; a fresh value is sent on each attempt. |
| `X-EKYC-Kid` | Signing key id; matches `payload.kid`. |
| `X-EKYC-Signature` | Unpadded base64url Ed25519 signature of the raw body. |
| `X-EKYC-Nonce` | Equals `payload.nonce`. |

Redirects are never followed. Only 2xx is success: 408/429 and transport errors
retry with exponential backoff, redirects and most 4xx are permanent, and
`delivery_max_age_seconds` (86400) expires stale rows. Callback URLs are
validated when stored and resolved again immediately before each send; only
public IP literals are dialled, with the original `Host` and TLS SNI preserved.
`CALLBACK_ALLOW_PRIVATE_HOSTS=true` is a development-only mock-receiver escape
hatch; Compose sets it explicitly for `mock_bank` even when `.env` says `false`.

A bank app pulls `GET /bank/sessions/{session_id}/decision` with its API key.
`PENDING` and `PENDING_REVIEW` expose only `state` and `session_id`; `FINAL`
alone includes `payload`, `signature`, `kid`, `algorithm`, `decision_id` and
`status`. An unavailable, unsigned or expired decision returns
`DECISION_NOT_AVAILABLE`, and another bank's session returns `404`. Applicants
call `GET /client/session/redirect` with their client JWT and receive a `303` to
the exact registered `return_url` carrying only `session_id` and a lowercase
`outcome` (`verified|rejected|pending_review|cancelled`). `GET /client/session`
carries the same untrusted hint as `redirect.redirect_url`. Blacklist,
government, scoring, signature and reason-code details never enter the redirect
or any client response.

## Mock bank receiver (Step 11B)

`mock_bank` is a separate dev-only FastAPI process on port `9000`. It imports
nothing from `app`, receives no platform secrets and owns an independent SQLite
database in the `mock_bank_data` volume. Its tables are `applications` (opaque
client references plus dev outage counters), `webhook_attempts` (status-code
history, including injected failures) and `decisions` (one row per unique
`session_id`, keyed by the stable `delivery_id`). Only PII-free signed payloads
and transport metadata are stored.

| Setting | Default | Purpose |
| --- | --- | --- |
| `ENVIRONMENT` | `development` | Failure injection is refused outside development. |
| `MOCK_BANK_PORT` | `9000` | Host port published by Compose. |
| `MOCK_BANK_DB_PATH` | `mock_bank.sqlite3` | Receiver-owned SQLite file. |
| `MOCK_BANK_JWKS_URL` | `http://api:8000/.well-known/ekyc-keys` | Public key source; no private keys. |
| `MOCK_BANK_JWKS_CACHE_SECONDS` | `300` | JWKS cache TTL; unknown kids force one refetch. |
| `MOCK_BANK_TIMESTAMP_TOLERANCE` | `300` | Replay window in seconds. |
| `MOCK_BANK_VECTOR_PATH` | `tests/vectors/signing_vectors.json` | Shared frozen vectors used by receiver tests. |

Receiver endpoints:

- `GET /health` — readiness, environment, non-secret counts and JWKS cache state.
- `POST /applications` — register an opaque `client_reference`; optional
  `failures_remaining` (0–20) is development-only failure injection and returns
  `403` elsewhere. Re-registration is idempotent and resets the counter.
- `POST /webhook` — verify and accept a signed decision; missing headers are
  `400 MISSING_HEADER`, invalid signatures are `401 SIGNATURE_INVALID`, exact
  duplicates return `2xx` with `status: duplicate`, and a changed body with the
  same delivery id is `400 DELIVERY_CONFLICT`.
- `GET /decisions` — list non-PII decision summaries.
- `GET /decisions/{session_id}` — one accepted decision with its canonical
  payload, signature, verified kid and attempt count.

Verification order is: require all six headers and the ±300 s timestamp window,
parse the body, independently canonicalize it and require an exact raw-byte
match, cross-check header/payload ids, kid and nonce, require a UUIDv5 delivery
id, resolve the kid from its own JWKS cache (one forced refetch on a miss),
verify the Ed25519 signature over the raw bytes, then check payload expiry and
timestamp consistency. Invalid deliveries are never stored; the smoke
`--tamper-check` proves this with a shape-valid changed outcome and the original
signature.

`scripts/setup_mock_bank.py` creates the schema idempotently before Uvicorn
starts, and the service also calls `initialize()` on first use. To drive the
complete real-worker flow from `backend` while Compose is running:

```bash
docker compose exec -T -e DEBUG=false -e LOG_LEVEL=WARNING api \
  python scripts/smoke_flow.py happy --via-mock-bank
docker compose exec -T -e DEBUG=false -e LOG_LEVEL=WARNING api \
  python scripts/smoke_flow.py happy --via-mock-bank --webhook-down 2 --tamper-check
docker compose exec -T -e DEBUG=false -e LOG_LEVEL=WARNING api \
  python scripts/smoke_flow.py blacklist_id_match --via-mock-bank
docker compose exec -T -e DEBUG=false -e LOG_LEVEL=WARNING api \
  python scripts/smoke_flow.py government_not_found --via-mock-bank
docker compose exec -T -e DEBUG=false -e LOG_LEVEL=WARNING api \
  python scripts/smoke_flow.py consent_declined --via-mock-bank
```

Every result prints `outcome`, `kid`, `signature_verified`, `delivery_attempts`
and `client_redirect_url`, plus the independent mock-bank evidence. `--expect`
accepts lowercase `verified|rejected|pending_manual_review|cancelled`; pending
manual review has no signed decision, so `kid`/`signature_verified` are `null`
and no delivery is attempted. The generated platform OpenAPI schema is checked
in at `docs/openapi.json` and can be refreshed inside Compose with
`docker compose exec -T api python scripts/export_openapi.py --output /app/docs/openapi.json`.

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

Step 9: `automated_verification_started`, `completeness_passed`,
`completeness_incomplete`, `blacklist_screened_clear`, `blacklist_match`,
`blacklist_unavailable`, `government_check_passed`,
`government_identity_mismatch`, `government_record_not_found`,
`government_unavailable`, `government_verification_failed`,
`external_call_retried`, `automated_checks_passed`,
`automated_verification_manual_review` and
`automated_verification_rejected`. Generic `ai.stage.*`,
`ai.pipeline.noop` and watchdog events are still emitted.

Step 10: `decision_started`, `decision_scored`, `decision_verified`,
`decision_manual_review` and `decision_delivery_queued`. Step 11A adds
`decision_signed`, `signature_failed`, `signature_failed_persistent`,
`decision_delivered`, `decision_delivery_attempted`,
`decision_delivery_failed`, `decision_delivery_permanent_failure`,
`decision_delivery_expired`, `callback_url_rejected`,
`decision_pulled_by_bank` and `client_redirect_issued`. The progress reports
used UPPERCASE enum member labels, but the values persisted in
`audit_logs.action` and accepted by `GET /audit/logs?action=...` are the exact
lowercase snake_case strings above (namespaced values such as `ai.stage.started`
use lowercase dot-separated snake_case segments). A test fails if any
`AuditAction` constant breaks that convention.

Delivery audit mapping (all values lowercase snake_case):

| Action | Emitted when | Metadata keys |
| --- | --- | --- |
| `decision_delivery_queued` | The outbox row is created atomically with the signature. | `delivery_id`, `transport` |
| `decision_delivery_attempted` | Each HTTP attempt leaves the worker, before the outcome is applied. | `attempt`, `status_code` |
| `callback_url_rejected` | The bank has no callback, or storage/send-time SSRF validation rejects it. | `error_code`, `transport` or `reason_code` |
| `decision_pulled_by_bank` | An authenticated bank pulls a FINAL signed decision. | `decision_id`, `session_id`, `kid` |

Related terminal events: `decision_delivered`, `decision_delivery_failed`,
`decision_delivery_permanent_failure` and `decision_delivery_expired`. Metadata
never includes payload bytes, webhook headers, response bodies or PII.

Actions planned for later steps (documented now so we do not invent ad-hoc
strings): `manual_review.opened` and `manual_review.submitted`.

## Data ownership

See `docs/data-ownership.md`. Tenant-owned tables carry a mandatory `bank_id`;
banks, users, API keys and the audit tables are platform-managed. `documents`
metadata is tenant-scoped, while encrypted bytes live under opaque
`{bank_id}/{case_id}/{uuid}` storage keys outside the database. Step 9 adds the
platform-managed fake datasets `mock_gov_records` and `mock_blacklist_entries`,
plus tenant-scoped `external_scenario_overrides` and
`scoring_configs.external_thresholds`. Step 11B's `mock_bank` SQLite database is
a separate receiver-owned store on a separate Compose volume; it is neither a
tenant-scoped platform table nor platform-managed reference data and contains
no applicant PII or platform secrets.

## API errors

All errors share one shape so the frontend can localise messages:

```json
{"error": {"code": "VALIDATION_ERROR", "message": "...", "details": {}}}
```

Codes are defined once in `app/core/errors.py` (`ErrorCode`,
`FieldErrorCode` for per-field validation details and `FileErrorCode` for
`INVALID_FILE.details.reason_code`).

Step 8 adds `BIOMETRIC_NOT_ALLOWED`, `ID_VERIFICATION_REQUIRED`,
`BIOMETRIC_THRESHOLDS_INVALID`, `SELFIE_NO_FACE`, `SELFIE_FACE_NOT_VISIBLE`,
`SELFIE_LOW_RESOLUTION`, `SELFIE_TOO_DARK`, `SELFIE_BLURRY`,
`SELFIE_FACE_OFF_CENTER`, `SELFIE_QUALITY_INSUFFICIENT`, `LIVENESS_SUSPECTED`,
`LIVENESS_UNCERTAIN`, `FACE_NOT_DETECTED`, `FACE_MISMATCH` and
`FACE_MATCH_AMBIGUOUS`. It reuses `INVALID_FILE`,
`RATE_LIMITED`, `RETRY_LIMIT_EXCEEDED`, `TOTAL_UPLOAD_LIMIT_EXCEEDED` and
`AI_PROCESSING_FAILURE` for upload and pipeline failures.

Step 9 adds internal reason codes `INCOMPLETE_VERIFICATION`, `BLACKLIST_MATCH`,
`BLACKLIST_NAME_ONLY_REVIEW`, `BLACKLIST_UNAVAILABLE`, `GOV_IDENTITY_MISMATCH`,
`GOV_RECORD_NOT_FOUND`, `GOV_UNAVAILABLE`, `GOV_VERIFICATION_FAILED`,
`EXTERNAL_THRESHOLDS_INVALID`, `EXTERNAL_ERROR`, `EXTERNAL_TIMEOUT`,
`EXTERNAL_INVALID_RESPONSE` and `EXTERNAL_SCENARIO_INVALID`. Wrapper calls use
`EXTERNAL_ERROR`, `EXTERNAL_TIMEOUT` and `EXTERNAL_INVALID_RESPONSE`; CLI labels
use `EXTERNAL_SCENARIO_INVALID`; bad bank config uses
`EXTERNAL_THRESHOLDS_INVALID`. These reason codes never appear in client
responses; only the generic `verification_outcome` does.

Step 11A adds internal signing/reason codes `CONSENT_DECLINED`,
`SIGNATURE_FAILURE`, `SIGNATURE_FAILED_PERSISTENT`, `DECISION_NOT_AVAILABLE`,
`CALLBACK_URL_MISSING` and `CALLBACK_UNSAFE`. `DECISION_NOT_AVAILABLE` is the
bank-facing 404 for an unavailable, unsigned or expired decision; the rest stay
in decisions, the outbox and audit metadata. Step 11B adds only receiver-side
public codes (`MISSING_HEADER`, `INVALID_PAYLOAD`, `NON_CANONICAL_BODY`,
`TIMESTAMP_OUT_OF_WINDOW`, `KID_MISMATCH`, `DECISION_ID_MISMATCH`,
`NONCE_MISMATCH`, `INVALID_DELIVERY_ID`, `UNKNOWN_KID`, `SIGNATURE_INVALID`,
`EXPIRED_DECISION`, `INVALID_TIMESTAMPS`, `UNREGISTERED_APPLICATION`,
`DELIVERY_CONFLICT`, `JWKS_UNAVAILABLE`, `JWKS_MALFORMED`, `INJECTED_FAILURE`
and `INVALID_SIGNATURE`); they never disclose body or header contents.

## Manual review

Reviewer queue, detail, document, action, notification and history endpoints
are under `/review`; see [docs/review.md](docs/review.md) for their tenant and
disclosure rules. Create a bank reviewer with
`python -m app.modules.auth.cli create-reviewer --bank-id <id> --email <email>`.
Set `REVIEWER_PASSWORD` or enter a password at the prompt. Repair existing
pending cases with `python -m app.modules.review.cli backfill`.

## Roadmap

1. Step 1 — scaffolding, health check, tooling.
2. Step 2 — DB models, migrations, multi-tenancy base and status mapping.
3. Auth, RBAC and hash-chained audit log.
4. Step 4 — bank API keys, sessions, consent, personal info, case creation and
   the national ID structure validator.
5. Step 5 — encrypted storage, ID upload and file validation.
6. AI interfaces, deterministic mocks and the Celery pipeline framework.
7. ID verification stage with retry counters.
8. Mock-only biometric stage (single selfie).
9. Automated completeness, mock blacklist and mock government checks.
10. Deterministic scoring and final decision engine.
11. Signed decisions and bank delivery — Ed25519 signatures, decision delivery
   outbox, bank pull, untrusted client redirect and an independent mock bank.
12. Manual review, reviewer actions, notifications and history.
13. Admin/auditor APIs, privacy retention, recovery tools and transactional
   audit outbox (implemented; see dated verification in `docs/PROGRESS.md`).
14. Backend closure and Flutter/web handover materials (documentation and
   synthetic demo tooling; see the Step 14 guides under `docs/`).

## Step 13 endpoint overview

| Audience | Route families | Access |
| --- | --- | --- |
| Public | `GET /health`, `POST /auth/login`, `GET /.well-known/ekyc-keys`, `GET /client/consent-notice`, `POST /client/session/redeem` | Public status/JWKS/login and one-time launch-token redemption |
| Client | `GET /client/session*`, `POST /client/consent`, `/client/personal-info*`, `/client/id-document`, `/client/biometric/start`, `/client/selfie` | One-time launch token for redemption, then client JWT |
| Bank | `POST /bank/sessions`, `GET /bank/sessions/{session_id}/decision` | Bank API key; bank-scoped data |
| Reviewer | `/review/cases*`, `/review/notifications*`, `/review/my-decisions`, `GET /auth/me` | Platform JWT with `bank_reviewer`; tenant scoped |
| Admin | `/admin/banks*` (including config and keys), `/admin/users*`, `/admin/keys*`, `/admin/mock/*`, `GET /admin/signing-keys`, `GET /admin/stats`, `GET /auth/me` | Platform JWT with `platform_admin`; platform-level mutations are audited |
| Auditor | `/audit/logs`, `/audit/verify`, `/audit/export`, `GET /admin/stats`, `GET /auth/me` | Platform JWT with `auditor`; read-only |

| Role | Permissions |
| --- | --- |
| Client | Read own verification progress; submit consent, identity details and images. |
| Bank API key | Create sessions and pull final decisions for that bank. |
| Reviewer | Read and resolve cases for the assigned bank; no platform administration or audit access. |
| Admin | Manage banks, keys, users, per-bank scoring, demo mock data and platform statistics. |
| Auditor | Read audit records, verify/export the audit chain and read aggregate statistics. |

Scoring configuration is `GET/PUT /admin/banks/{bank_id}/config`; updates use the
returned `version` and stale writes return `409 CONFLICT`. Configuration edits
apply to new evaluations; each persisted score evaluation retains its original
weights and threshold snapshot. Mock reference tables are fake demo fixtures
only. Never enter real identity or screening data. Mock mutations are refused
in staging and production unless `ALLOW_MOCK_DATA_IN_NONDEV=true` is explicitly
set.


### Retention and backups

Celery Beat runs privacy retention daily. Preview with
`docker compose exec -T api python -m app.modules.retention.cli run --dry-run`;
apply with the same command and `run` without `--dry-run`. `PII_RETENTION_DAYS`
defaults to 365 days and `NATIONAL_ID_WINDOW_SECONDS` controls blind-index
retention.

Run `scripts/backup_restore.ps1 backup -Directory D:\smart-ekyc-backups` from
PowerShell to save a PostgreSQL logical dump and an archive of encrypted
document storage on D:. Run `scripts/backup_restore.ps1 verify -Directory
D:\smart-ekyc-backups -TemporaryDatabase smart_kyc_restore_check` to restore the
latest dump into a new temporary database, compare key table counts, verify the
audit chain and drop only that temporary database. Backup files are sensitive
and remain outside the repository. The 4-hour recovery target is not a measured
RTO guarantee; measure restore duration for the deployment before relying on it.

### Smoke commands

- `docker compose exec -T api python scripts/smoke_flow.py happy --via-mock-bank`
- `docker compose exec -T api python scripts/smoke_flow.py blacklist_id_match --via-mock-bank`
- `docker compose exec -T api python scripts/smoke_flow.py happy --ai-scenario forgery_suspicious --review approve`
- `docker compose exec -T api python scripts/load_check.py --n 10`

The mock bank setup entry point is `python -m scripts.setup_mock_bank`. Use
`docs/operations.md` for the full route inventory, role matrix, rate limits, key
rotation and recovery procedures.

## Handover and architecture

- `docs/frontend-guide.md` — applicant and reviewer API contract, localized
  generic messages, state mapping and mock-bank behavior.
- `docs/api-examples.http` — REST Client examples for bank, client, reviewer
  and mock-bank calls.
- `docs/ARCHITECTURE.md` — Mermaid components, flow, state machine, data
  ownership and documented diagram deviations.
- `docs/TRACEABILITY.md` — requirement-by-requirement status and evidence.
- `docs/TEST_REPORT.md` and `docs/LIMITATIONS.md` — dated evidence, what was
  not measured, and known product/operational limits.
- `docs/demo-script.md` — mock-backed presenter commands and expected outcomes.
- `python scripts/make_test_identity.py --write-jpegs <directory>` — create a
  structurally valid synthetic ID fixture and illustrative JPEGs. Never use
  the synthetic fixture as a real identity.

The quick-start commands above were run from `backend`: Compose build/start,
mock-bank setup, the health request, `docker compose ps`, and plain
`docker compose down` followed by `docker compose up -d` all succeeded. The
existing `.env` was already present, so the conditional copy command was not
needed.
