# Progress

This file is updated in the same commit as each finished step. Test counts are
`pytest -q` counts measured from the step's annotated tag using the project
virtual environment.

## Step 1 — Scaffold

- Commits:
  - `eb0e68b` `chore: scaffold backend project with FastAPI, Celery and Docker`
- Tag: `step-1-scaffold`
- Alembic migration: none (Alembic configuration only)
- Tests: **5 passed**
- Decisions not in the prompt:
  - Alembic lives in `backend/alembic/` rather than inside `app/db/`.
  - Structured JSON logging and a single stable error envelope were introduced
    from the start.
- Open TODOs: none recorded.

## Step 2 — Tenant-scoped encrypted schema

- Commits:
  - `05216a9` `feat(db): implement tenant-scoped encrypted schema and migrations`
  - `462efc6` `fix(security): harden task tenancy, transitions and token redemption`
- Tag: `step-2-schema`
- Alembic migrations: `e7842d51544d`, `9f1c2a7b4d3e`
- Tests: **43 passed**
- Decisions not in the prompt:
  - Tenant guards fail closed without a bank context; platform tables use an
    explicit `PlatformManaged` marker and `platform_scope()`.
  - Encrypted strings/JSON use a versioned PII key ring; blind indexes use a
    separate HMAC key.
  - PostgreSQL enum values are never removed on downgrade.
- Open TODOs: real auth, audit, and client flows.

## Step 3 — Auth, RBAC and audit

- Commits:
  - `885e58d` `feat(auth): add JWT login, RBAC and tamper-evident audit log`
- Tag: `step-3-auth-audit`
- Alembic migration: `5bfb63da55a7`
- Tests: **67 passed**
- Decisions not in the prompt:
  - Platform and client JWT types are disjoint (`aud`/`typ`) so a token cannot
    cross API boundaries.
  - Audit append uses a PostgreSQL advisory lock plus a locked chain-head row;
    SQLite tests use an in-process mutex.
  - Failed logins return a generic code and are rate-limited by IP and hashed
    email.
- Open TODOs: bank integration, client flow, document storage.

## Step 4 — Sessions, consent, personal information and case creation

- Commits:
  - `47cdd6f` `feat(validation): add national ID structure rules without check digit`
  - `8a0dcfe` `feat(client): add bank API keys, sessions, consent and case creation`
- Tag: `step-4-sessions-consent`
- Alembic migration: `b9e4a1c7d2f8`
- Tests: **109 passed**
- Decisions not in the prompt:
  - The Egyptian national ID validator checks only published structure; no
    check digit is invented.
  - Launch-token redemption is atomic and single-use; a reissued token
    invalidates the previous one.
  - Consent decisions are final and idempotent; personal information, case
    creation and audit events share one transaction.
  - `BLIND_INDEX_KEY` **is** the national-ID HMAC key; no overlapping
    `NATIONAL_ID_HMAC_KEY` setting was introduced.
  - Pre-case rejections store an unsigned `Decision` with `case_id = NULL`.
- Open TODOs: encrypted ID upload, AI stages, callback delivery.

## Step 5 — Encrypted ID document upload

- Commits:
  - `690e06c` `fix(client): scope id abuse counts per bank` (pre-step fix)
  - `98dfa58` `test(platform): document startup and mock-table invariants` (pre-step tests/docs)
  - `469c5de` `docs(decisions): note pre-case rejection delivery hook` (pre-step docs)
  - `db207f9` `feat(documents): add encrypted ID document upload pipeline`
- Tag: `step-5-id-upload`
- Alembic migration: `c7f3a9b12e64`
- Tests: **172 passed**
- Decisions not in the prompt:
  - Multipart field is `file`; uploads are normalized to metadata-free JPEG.
  - Added `CaseStatus.ID_VERIFICATION_IN_PROGRESS`,
    `DocumentStatus.active/superseded/deleted` and `DocumentKind.ID_FRONT`.
  - Invalid uploads move `ready_for_id_verification` to
    `resubmission_required`; a third failure rejects case and session with an
    unsigned `Decision`.
  - Storage envelope is
    `magic | header length | JSON header | file nonce | AES-GCM ciphertext`,
    with per-file data keys wrapped by versioned `STORAGE_MASTER_KEYS`.
  - Storage keys are `{bank_id}/{case_id}/{uuid}`; orphan-audit `target_id` is
    SHA-256 of the storage key because `AuditLog.target_id` is `String(64)`.
  - Duplicate hashes are checked only against other cases of the same bank.
  - Step 5's `enqueue_id_verification` hook logs and transitions status; Step 6
    replaces its body with Celery dispatch.
- Open TODOs: remove legacy `DocumentKind.ID_IMAGE`; Step 6 AI pipeline and
  transactional dispatch.

## Step 5.1 — Housekeeping

- Commits:
  - `690e06c` `fix(client): scope id abuse counts per bank` (housekeeping b,
    already on `main`; kept as-is because it has been seen)
  - `98dfa58` `test(platform): document startup and mock-table invariants`
    (housekeeping c, already on `main`; kept as-is because it has been seen)
  - `469c5de` `docs(decisions): note pre-case rejection delivery hook`
    (housekeeping d, already on `main`; kept as-is because it has been seen)
  - `45f2fc3` `chore(step-5.1): backfill progress history and tag map`
    (housekeeping a)
  - `d972831` `test(step-5.1): enforce mock table and audit key invariants`
    (housekeeping c additions)
  - `refactor(step-5.1): remove legacy document kind` (this commit,
    housekeeping e)
- Tags created retroactively: `step-1-scaffold` → `eb0e68b`,
  `step-2-schema` → `05216a9`, `step-3-auth-audit` → `885e58d`,
  `step-4-sessions-consent` → `8a0dcfe`, `step-5-id-upload` → `db207f9`.
- National-ID abuse counting evidence: `app/modules/client/service.py::_recent_case_count`
  applies `require_bank_id()` together with `national_id_blind_index`; the
  bank-local rule is exercised by
  `tests/test_step4.py::test_national_id_attempt_limit_is_scoped_to_the_active_bank`
  and documented in `docs/data-ownership.md`. No cross-bank counter exists.
- Startup/mock/audit evidence:
  - Platform mock tables: `docs/data-ownership.md` ("Future mock services")
    plus `tests/conftest.py::assert_platform_managed_model` and
    `tests/test_models.py::test_platform_managed_helper_enforces_the_future_mock_table_rule`.
  - Required startup keys: `tests/test_hardening.py` tests cover encryption,
    national-ID HMAC (`BLIND_INDEX_KEY`), audit HMAC (`AUDIT_HMAC_KEY`) and
    storage master keys, including missing/placeholder/reused values and
    clean-process import of `app.main`.
  - Audit chain: `tests/test_audit.py::test_verify_chain_detects_tampering_and_reports_the_sequence`
    and `tests/test_audit.py::test_concurrent_appends_do_not_fork_the_chain`.
- Decisions not in the prompt:
  - The three earlier housekeeping commits were already visible on `main`, so
    they were not amended or reworded; this section records their subjects and
    evidence, and this commit supplies the required `(step-5.1)` commit.
  - No cross-bank national-ID counter was added: the requirement is satisfied
    by tenant-scoped counting through the blind index.
  - The `id_image` → `id_front` migration rewrites data on upgrade, but its
    downgrade only restores the legacy enum label; it does not rewrite valid
    `id_front` rows back to a value that Step 5 never writes.
- Alembic migration: `f4a7c2e9b1d8` (remove legacy document kind)
- Tests after housekeeping: **186 passed**
- Migration verification: clean PostgreSQL `upgrade head` → `alembic check`
  → `downgrade base` → `upgrade head` passed; a seeded `id_image` row was
  observed as `id_front` after upgrade, with enum labels
  `{id_front,selfie,extracted_portrait}`.
- Open TODOs: Step 6 AI provider layer, Celery pipeline and transactional
  dispatch; no step-5.1 TODOs remain.

## Step 6 — AI provider layer and pipeline framework

- Commits:
  - `7be3b2a` `feat(step-6): add swappable AI provider layer and mocks`
  - `9546bcf` `feat(step-6): add fail-safe pipeline and post-commit dispatch`
  - `2b16cb7` `test(step-6): cover AI contracts, pipeline and dispatch`
  - `8dcdeef` `docs(step-6): document provider controls and AI queue`
  - `docs(step-6): record final progress and tag evidence` (this commit)
- Tag: `step-6-ai-pipeline` (annotated, on this commit)
- Alembic migration: `6a1c4d8e2b7f` (add AI pipeline metadata)
- Tests after Step 6: **291 passed**
- Quality gates: `ruff check .` passed, `ruff format --check .` passed
  (134 files), `mypy app` passed (98 source files).
- Migration verification: clean PostgreSQL temporary database `upgrade head` →
  `alembic check` → `downgrade base` → `upgrade head` → `alembic check`
  completed with `6a1c4d8e2b7f (head)` and no new upgrade operations detected.
- Documentation/config touched: `README.md`, `docs/ai-provider-guide.md` (new),
  `docs/flow-mapping.md`, `docs/status-mapping.md`, `.env.example` and
  `docker-compose.yml`. Compose now runs a dedicated `ai_worker` on the `ai`
  queue while `worker` keeps the `default` queue.
- New settings: `AI_PROVIDER_IMAGE_QUALITY`, `AI_PROVIDER_OCR`,
  `AI_PROVIDER_FORGERY`, `AI_PROVIDER_FACE_MATCH`, `AI_PROVIDER_LIVENESS`,
  `AI_CALL_TIMEOUT_SECONDS`, `AI_TASK_SOFT_TIME_LIMIT_SECONDS`,
  `AI_TASK_TIME_LIMIT_SECONDS`, `AI_WORKER_CONCURRENCY`,
  `AI_DEFAULT_MOCK_SCENARIO`, `ALLOW_MOCK_AI_IN_PROD`.
- Decisions not in the prompt:
  - `invoke_ai` uses `asyncio.wait_for` with `AI_CALL_TIMEOUT_SECONDS=10.0`;
    async providers are cancelled, sync providers run via `asyncio.to_thread`
    and are discarded on overrun, and Celery soft/hard limits are backstops.
  - Mock-only controls live in `app/ai/context.py::MockContext` outside every
    provider signature. Happy OCR can therefore echo entered case fields
    without passing case IDs or PII to a provider or persisting extracted
    values in `stage_results`.
  - `ai_scenario_overrides` is tenant-scoped and stores only IDs, component,
    scenario and timestamps. Reads/writes through the CLI are refused outside
    development unless `ALLOW_MOCK_AI_IN_PROD=true`; mock providers use the
    same gate.
  - Only provider name `"mock"` is registered. Unknown provider names and
    unknown default scenarios fail `Settings` validation at startup; registry
    warm-up also runs in the API lifespan and Celery `worker_ready`.
  - `AIStatus.ERROR` was added; downgrade keeps the PostgreSQL enum value and
    only removes the Step 6 columns/table. Timestamp columns are explicitly
    non-nullable so `alembic check` has no drift.
  - Mid-verification case statuses may fail safe to `PENDING_MANUAL_REVIEW`,
    so a crash or exhausted infrastructure retry never auto-approves or
    deadlocks the case.
  - After-commit callbacks are stored in `session.info` and broker failures are
    logged/swallowed, so a committed upload does not become a false 500; a
    rollback discards the dispatch callback.
  - `ID_VERIFICATION_STAGES` is deliberately empty. The queue, runner, retry
    and fail-safe framework ships without business decision logic.
  - A single `FaceMatchResult` has fixed indicators and no image/portrait
    bytes; `extract_id_portrait` is not an allowed registry operation.
    `LivenessResult` uses the common `indicators` map with
    `LIVENESS_ATTACK_KEYS`.
  - The Celery task uses manual exponential backoff (1s, 2s) and a final
    fail-safe instead of `autoretry_for`; AI ERROR/REVIEW verdicts are never
    retried. It accepts only string IDs, reloads the bank from the case row,
    and uses `acks_late`/`reject_on_worker_lost`.
  - `ai_default_mock_scenario` validation converts `AiInvocationError` to
    `ValueError` so bad configuration fails as a Pydantic `ValidationError`.
  - Worker commits occur inside `tenant_scope(bank_id)` because SQLAlchemy's
    ORM flush at `session.commit()` still enforces tenant guards.
  - Tests set `ALLOW_MOCK_AI_IN_PROD=true` via `os.environ.setdefault` and
    intercept broker dispatch with `tests/conftest.py::dispatched_id_verifications`.
- Open TODOs: register real ID/biometric stages in later steps; add real
  provider implementations beyond `mock`; add reviewer/manual-decision APIs and
  bank callback delivery.

## Step 6.1 — Housekeeping

- Commits:
  - `af508e4` `fix(step-6.1): make legacy enum migration safe on fresh PostgreSQL`
  - `d5925f4` `test(step-6.2): isolate pytest secrets from Compose environment`
    (recorded in the Step 6.2 section; part of the overall housekeeping sequence)
  - `d5b1402` `feat(step-6.1): add ID portrait provider operation`
  - `81cb498` `feat(step-6.1): add stuck-case redispatch watchdog`
  - `docs(step-6.1): document housekeeping evidence and timeout limits` (this commit)
- Tag: no new tag; `step-6-ai-pipeline` remains on the Step 6 commit `1220484`.
- Alembic migrations involved: `c7f3a9b12e64`, `f4a7c2e9b1d8`, `6a1c4d8e2b7f`,
  `c9e2a4b7d6f1`, `b3f8d5a1c7e2`
- Tests after housekeeping: **303 passed**
- Quality gates: `ruff check .` passed, `ruff format --check .` passed
  (137 files), `mypy app` passed (98 source files).
- Docker/PostgreSQL verification:
  - Removed stale `smart-kyc-redis-1` and `smart-kyc-postgres-1` containers
    that held `127.0.0.1:6379` and `127.0.0.1:5432`; their volumes were kept.
  - Rebuilt/recreated the `smart-ekyc` `api`, `worker`, `ai_worker` and `beat`
    services; all six services are up and API health reports database and Redis
    as `ok`.
  - Temporary database `kyc_migration_fix` was used for the first full
    upgrade/downgrade/upgrade cycle after `af508e4`; temporary database
    `kyc_migration_step61` was used for the full cycle through `b3f8d5a1c7e2`
    with the local Alembic files, then dropped.
  - The final cycle was `upgrade head` → `alembic check` → `downgrade base` →
    `upgrade head` → `alembic check`, ending at `b3f8d5a1c7e2 (head)` with
    `No new upgrade operations detected.` after both upgrades.
- Step 6 §0.c evidence (quoted verbatim from the Step 5.1 record):
  > - Platform mock tables: `docs/data-ownership.md` ("Future mock services")
  >   plus `tests/conftest.py::assert_platform_managed_model` and
  >   `tests/test_models.py::test_platform_managed_helper_enforces_the_future_mock_table_rule`.
  > - Required startup keys: `tests/test_hardening.py` tests cover encryption,
  >   national-ID HMAC (`BLIND_INDEX_KEY`), audit HMAC (`AUDIT_HMAC_KEY`) and
  >   storage master keys, including missing/placeholder/reused values and
  >   clean-process import of `app.main`.
  > - Audit chain: `tests/test_audit.py::test_verify_chain_detects_tampering_and_reports_the_sequence`
  >   and `tests/test_audit.py::test_concurrent_appends_do_not_fork_the_chain`.
- Decisions not in the prompt:
  - Housekeeping 0a needed no new platform tables: the future government/blacklist
    mock rule, startup key refusal and audit-chain invariants were already
    implemented and tested; this section quotes that evidence verbatim so the
    Step 6 prerequisite is explicit rather than implicit.
  - PostgreSQL forbids using an enum value added by an earlier Alembic revision
    until that revision's transaction commits. Because one `upgrade head`
    command runs all revisions in one transaction, `f4a7c2e9b1d8` casts
    `documents.kind` to `text` before rewriting `id_image` to `id_front`, then
    rebuilds the enum from its complete definition. The downgrade still keeps
    the legacy label without rewriting valid `id_front` rows.
  - The watchdog scans platform-wide for stale `ID_VERIFICATION_IN_PROGRESS`
    and `AUTOMATED_VERIFICATION_IN_PROGRESS` cases, then commits each case in
    its own `tenant_scope(bank_id)`. Defaults are `STUCK_CASE_AFTER_SECONDS=300`,
    `STUCK_CASE_SCAN_SECONDS=60.0` and `MAX_CASE_REDISPATCHES=2`. Exhausting the
    limit moves the case to `PENDING_MANUAL_REVIEW` with
    `AI_PROCESSING_FAILURE`; audits use `case.redispatch_queued` and
    `case.redispatch_limit_exceeded`.
  - `b3f8d5a1c7e2` backfills `redispatch_count` with a server default and then
    drops the default so new rows rely on the ORM default. The portrait enum
    migration `c9e2a4b7d6f1` retains the new label on downgrade.
  - Housekeeping 0c reverses Step 6's no-portrait decision:
    `DocumentKind.ID_PORTRAIT` is a new encrypted document kind,
    `PortraitExtractionResult.portrait_jpeg` is the only image-bearing result
    field, and `invoke_ai(..., operation="extract_id_portrait")` selects that
    result shape. JPEG bytes are base64 in JSON dumps and never copied into
    indicators, audit metadata or stage telemetry. The mock crop is generated
    deterministically with Pillow.
  - `docs/ai-provider-guide.md` now warns that `asyncio.wait_for` cannot kill a
    running sync thread: real CPU-bound providers need Celery hard limits with
    prefork isolation and must not hold global locks across inference.
  - The API container image still contained the pre-housekeeping Alembic files
    during the first temporary-database cycle, so the authoritative final cycle
    used the local virtual environment's Alembic and connected to the same
    PostgreSQL container. No credential was printed; the URL was built from the
    local `.env` value in-process.
  - The local PostgreSQL role password was synchronized with the Compose
    environment inside the existing volume; no credential source file was
    changed and no secret was logged.
  - Earlier visible housekeeping commits were not amended or reworded; they are
    referenced by their existing hashes.
- Open TODOs: Step 7 ID verification stages, correction endpoint, re-upload cap,
  per-bank thresholds and their migrations.

## Step 6.2 — Housekeeping

- Commits:
  - `test(step-6.2): isolate pytest secrets from Compose environment`
    (this commit)
- Tag: no new tag; `step-6-ai-pipeline` remains on `1220484`.
- Tests after housekeeping: **291 passed** locally and **291 passed** via
  `docker compose exec -T api pytest -q`.
- Quality gates: `ruff check .` passed, `ruff format --check .` passed
  (134 files), `mypy app` passed (98 source files).
- Regression evidence: the full suite also passes with a simulated Compose
  environment containing only one encryption/storage key version and
  `ALLOW_MOCK_AI_IN_PROD=false`; previously that combination failed
  `tests/test_crypto.py::test_decrypt_uses_the_version_embedded_in_the_envelope`.
- Decisions not in the prompt:
  - `tests/conftest.py` now installs its synthetic environment unconditionally
    before importing `app`. `setdefault` allowed Compose or shell values to win,
    and `Settings` is cached at import time, so a deployment key ring silently
    removed the `v2` rotation key from the test suite.
  - The test environment pins `ENVIRONMENT`, both key rings and versions,
    `BLIND_INDEX_KEY`, `AUDIT_HMAC_KEY`, a long synthetic `JWT_SECRET_KEY`, and
    `ALLOW_MOCK_AI_IN_PROD=true`. Tests that need other values override them
    with `monkeypatch` or `model_copy`.
  - No production configuration or application code changed; the API image was
    rebuilt only because test files are copied into the dev image.
- Open TODOs: unchanged from Step 6.
