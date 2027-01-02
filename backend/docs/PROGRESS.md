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

## Step 7 — ID verification

- Commits:
  - `af3a708` `feat(step-7): add ID verification schema and settings`
  - `673e042` `feat(step-7): add ordered ID verification stage pipeline`
  - `17ddccc` `feat(step-7): add client ID verification flow`
  - `docs(step-7): record final ID verification evidence` (this commit)
- Tag: `step-7-id-verification` (annotated, on this commit).
- `step-6-ai-pipeline` remains on `1220484a682ba79f2a13502190c06f0102c41a1f`.
- Alembic migrations:
  - Step 7: `d7e9b4c1a3f6` (add Step 7 ID verification metadata).
  - Full consecutive chain used by the final cycle: `e7842d51544d`,
    `9f1c2a7b4d3e`, `5bfb63da55a7`, `b9e4a1c7d2f8`, `c7f3a9b12e64`,
    `f4a7c2e9b1d8`, `6a1c4d8e2b7f`, `c9e2a4b7d6f1`, `b3f8d5a1c7e2`,
    `d7e9b4c1a3f6`.
- Tests after Step 7: **323 passed** locally and **323 passed** via
  `docker compose exec -T api pytest -q`.
- Quality gates: `ruff check .` passed, `ruff format --check .` passed
  (141 files), `mypy app` passed (100 source files).
- New test module: `tests/test_step7_id_verification.py` covers the full mock
  scenario matrix, encrypted OCR/portrait artifacts, retry exhaustion,
  correction history, total-upload cap, rate-limit exclusion, per-bank
  thresholds, progress payload safety and direct Celery task execution.
- New endpoints:
  - `POST /client/personal-info/correction`: full replacement payload,
    `RESUBMISSION_REQUIRED` only, encrypted before/after snapshots, progress
    reset and verification re-dispatch.
  - `GET /client/session` extended with `id_current_stage`, `id_failure_codes`,
    `id_mismatched_fields`, `required_action` and `total_uploads_remaining`.
  - `POST /client/id-document` now enforces `MAX_TOTAL_ID_UPLOADS` before
    validation and returns `409 TOTAL_UPLOAD_LIMIT_EXCEEDED` on the over-cap
    attempt.
- Stage order: `image_quality` → `ocr_extraction` → `data_comparison` →
  `forgery_detection` → `portrait_extraction` → `id_result`; execution stops at
  the first non-`PASSED` gate.
- New settings: `MAX_TOTAL_ID_UPLOADS` default `6`. The Step 6.1 controls
  `AI_CALL_TIMEOUT_SECONDS=10.0`, `STUCK_CASE_AFTER_SECONDS=300`,
  `STUCK_CASE_SCAN_SECONDS=60.0` and `MAX_CASE_REDISPATCHES=2` remain in force.
  `MAX_STAGE_ATTEMPTS=3` governs the persistent-mismatch path.
- Error codes: `IMAGE_BLURRY`, `IMAGE_TOO_DARK`, `DOCUMENT_NOT_VISIBLE`,
  `DOCUMENT_INCOMPLETE`, `LOW_RESOLUTION`, `OCR_INSUFFICIENT`,
  `OCR_FIELD_MISSING:<field>`, `OCR_NATIONAL_ID_INVALID`, `DATA_MISMATCH`,
  `AI_PROCESSING_FAILURE`, `FORGERY_SUSPECTED`, `ID_PORTRAIT_NOT_FOUND`,
  `RETRY_LIMIT_EXCEEDED`, `DATA_MISMATCH_PERSISTENT`,
  `TOTAL_UPLOAD_LIMIT_EXCEEDED`.
- Audit events: `id_stage_started`, `image_quality_passed`,
  `image_quality_failed`, `ocr_passed`, `ocr_failed`,
  `data_comparison_passed`, `data_comparison_mismatch`,
  `forgery_check_passed`, `forgery_check_suspicious`,
  `portrait_extracted`, `portrait_not_found`, `id_verification_passed`,
  `id_verification_manual_review`, `id_verification_resubmission_required`,
  `data_correction_submitted` and `total_upload_limit_exceeded`.
- Mock scenarios exercised: `HAPPY`, `LOW_QUALITY`, `OCR_MISSING_FIELDS`,
  `OCR_LOW_CONFIDENCE`, `OCR_MISMATCH`, `FORGERY_SUSPICIOUS`, `NO_FACE_FOUND`,
  `PORTRAIT_MULTIPLE_FACES`, `PORTRAIT_LOW_CONFIDENCE`, `TIMEOUT`, `EXCEPTION`
  and `ERROR`.
- PostgreSQL verification: a temporary `kyc_migration_step7` database ran
  `alembic heads` → `upgrade head` → `alembic check` → `downgrade base` →
  `upgrade head` → `alembic check`. The head is `d7e9b4c1a3f6`, and both checks
  reported `No new upgrade operations detected.` The temporary database was
  dropped. The main Compose database was upgraded from `6a1c4d8e2b7f` to
  `d7e9b4c1a3f6`.
- Container verification: rebuilt/recreated the `api`, `worker`, `ai_worker`
  and `beat` services after the migrations/code became available. All six
  services are up; `GET /health` returned `200` with `database: ok` and
  `redis: ok`.
- Decisions not in the prompt:
  - `StageType` adds `OCR_EXTRACTION`, `DATA_COMPARISON`, `FORGERY_DETECTION`,
    `PORTRAIT_EXTRACTION` and `ID_RESULT`; all pre-existing labels are retained
    for historical `stage_results` rows and PostgreSQL enum safety.
  - `ScoringConfig.id_thresholds` is per-bank JSON, seeded from
    `DEFAULT_ID_VERIFICATION_THRESHOLDS`. Pipelines read but never write it;
    only a future platform admin API may edit it.
  - `VerificationCase` progress columns store only stage names, stable codes
    and field names. No OCR values, image bytes or storage keys are exposed in
    progress or audit metadata.
  - OCR values are stored only in the encrypted `VerificationCase.ocr_data`
    snapshot; the portrait crop is stored only as an encrypted `ID_PORTRAIT`
    `Document`, never in indicators or stage telemetry.
  - Progress fields are written after audit flushes and immediately before the
    status transition, so optimistic-lock `version` increments once per stage.
    `_audit_case` takes `failure_codes`/`mismatched_fields` explicitly instead
    of reading a stale case object.
  - The generic runner gained `StageContext.session/store/state`,
    `StageOutcome.consume_retry`, optional `Stage.component` and store
    injection. Generic Step 6 audits are unchanged; only `Stage.id_stage=True`
    emits the named Step 7 events.
  - All ID stages use `PENDING_MANUAL_REVIEW` as `rejected_status`; no ID gate
    auto-rejects a case. Persistent data mismatch reaches manual review with
    `DATA_MISMATCH_PERSISTENT`, never `REJECTED`.
  - `data_comparison` consumes `RetryStage.DATA_CORRECTION` itself and sets
    `consume_retry=False`, so the generic runner does not double-count the
    retry. After `max_stage_attempts`, the stage fails safe.
  - `ID_VERIFICATION_STAGES` is exported from `app/workers/id_stages.py` and
    imported by `app/workers/tasks.py`; the task body therefore contains no
    business gate logic.
  - The total-upload counter increments after the uploadable-status check but
    before image validation, so invalid attempts count; rate-limited requests
    never reach the service and do not count. The over-cap attempt is counted,
    audited with `TOTAL_UPLOAD_LIMIT_EXCEEDED`, committed and refused with 409.
  - `required_action` maps `TOTAL_UPLOAD_LIMIT_EXCEEDED` to `NONE`,
    `DATA_MISMATCH*` in ready/resubmission to `CORRECT_PERSONAL_DATA`, other
    ready/resubmission cases to `UPLOAD_NEW_ID_IMAGE`, and in-progress/passed/
    manual/automated cases to `WAIT`. The limit code is also excluded when
    deriving a correction `reason_code`.
  - Correction reuses the full `PersonalInfoRequest` validation, persists
    encrypted before/after snapshots in `PersonalInfoCorrection`, records only
    stable changed field names, preserves the existing encrypted OCR snapshot,
    clears stale progress/failure codes only, reuses the personal-information
    limiter and re-dispatches only from `RESUBMISSION_REQUIRED`, resuming at
    `data_comparison` (see Step 7.1 below).
  - `MockScenario.OCR_MISMATCH` now returns structurally valid but different
    PII. This lets `ocr_extraction` pass so `data_comparison` is the failing
    gate, while the Step 6 assertion that the extracted national ID differs
    from the expected value remains true.
  - Step 7 stage-row assertions filter out the Step 5 `file_upload` stage, so
    the ordered ID pipeline is measured independently of onboarding telemetry.
  - During final verification the Docker host C: volume filled and BuildKit
    reported a read-only metadata filesystem. Only disposable pip and browser
    temp caches were cleared and Docker Desktop was restarted; no source,
    configuration, Compose volume or credential file was changed.
- Open TODOs: real ID/biometric providers, a platform admin API for
  `id_thresholds`, reviewer/manual-decision APIs and bank callback delivery
  remain out of scope for this mock-only step.

### Step 7.1 — Housekeeping

- Commits:
  - `320e35d` `fix(step-7.1): resume correction at data comparison only`
    (housekeeping a)
  - `test(step-7.1): document and prove the requested Step 7 evidence`
    (this commit, housekeeping b)
  - `docs(step-7.1): add dev disk hygiene note` (housekeeping c, follows this
    commit)
- No new tag; `step-7-id-verification` remains on the final Step 7 commit.

#### 7.1a — Correction flow: exact behaviour and proof

- Before the fix, `correct_personal_info` set `case.ocr_data = None`, cleared
  `id_current_stage`/`id_failure_codes`/`id_mismatched_fields`, and called
  `enqueue_id_verification(session, case.id)` with no start stage. The worker
  consequently ran the full pipeline again:
  `image_quality` → `ocr_extraction` → `data_comparison` →
  `forgery_detection` → `portrait_extraction` → `id_result`. That re-called the
  OCR provider, appended new image-quality/OCR stage rows and could consume
  their retry counters.
- Today, correction keeps the existing encrypted OCR snapshot, clears only the
  stale failure codes and mismatched field names, sets `id_current_stage` to
  `data_comparison`, and queues `start_stage="data_comparison"`.
  `PipelineRunner.run(start_from=...)` skips earlier registered stages entirely;
  only `data_comparison` and the stages after it execute. The corrected personal
  values are compared against the OCR values from the original ID image. No
  re-OCR, re-quality check or re-forgery check happens, and only the
  `data_correction` counter can change on that run.
- Proof test (all three required assertions in one test):
  `tests/test_step7_id_verification.py::test_correction_endpoint_reencrypts_history_and_redispatchs`.
  It records provider calls and asserts no `ocr` component / `extract`
  operation after correction, asserts the complete counter map is exactly
  `{"data_correction": 1}`, and asserts the post-correction stage history
  appends only `data_comparison`, `forgery_detection`, `portrait_extraction`
  and `id_result` with still exactly one earlier `image_quality` and one
  `ocr_extraction` row.
- Supporting payload/safety assertion:
  `tests/test_step7_id_verification.py::test_correction_requires_resubmission_and_full_validation`.

#### 7.1b — Requested Step 7 evidence (exact test names)

1. Arabic name variants that MUST match and MUST NOT match:
   - MUST match:
     `tests/test_client_validation.py::test_arabic_name_variants_that_must_match_normalize_identically`.
     It asserts that `أحمد محمد` equals `أَحْمَدُ مُحَمَّدٌ`, `أحمد   محمد`
     and `أحمد\u200f محمد` after diacritic/format-mark removal and whitespace
     collapsing, and that all four spellings validate successfully.
   - MUST NOT match:
     `tests/test_client_validation.py::test_arabic_name_variants_that_must_not_match_are_rejected`.
     It asserts that `أحمد محمود`, `محمد أحمد`, `أحمد محمد علي` and
     `أحمد ١٢٣` are different from `أحمد محمد`; the first three remain valid
     but distinct names, while the Arabic-Indic digit variant returns
     `NAME_FORMAT`.
   - Earlier matrix retained:
     `tests/test_client_validation.py::test_name_validation_and_normalisation`.
2. Stuck-case redispatch success and max-redispatch manual-review fallback:
   - Success:
     `tests/test_step6_watchdog.py::test_stale_case_is_redispatched_with_its_persisted_bank`.
   - Maximum exceeded:
     `tests/test_step6_watchdog.py::test_limit_exceeded_fails_safe_and_does_not_redispatch`.
   - Per-bank scope and ignored cases:
     `tests/test_step6_watchdog.py::test_redispatches_are_scoped_per_case_bank`
     and `tests/test_step6_watchdog.py::test_fresh_and_non_in_progress_cases_are_ignored`.
   - Defaults and Beat registration:
     `tests/test_step6_watchdog.py::test_watchdog_settings_have_safe_defaults`
     and `tests/test_step6_watchdog.py::test_watchdog_is_registered_on_beat`.
3. End-to-end HTTP tests and execution mode:
   - `tests/test_step7_id_verification.py::test_scenario_stops_at_the_first_non_passed_gate`
   - `tests/test_step7_id_verification.py::test_happy_path_encrypts_ocr_snapshot_and_portrait_crop`
   - `tests/test_step7_id_verification.py::test_data_comparison_consumes_its_own_retry_and_fails_safe`
   - `tests/test_step7_id_verification.py::test_correction_endpoint_reencrypts_history_and_redispatchs`
   - `tests/test_step7_id_verification.py::test_correction_requires_resubmission_and_full_validation`
   - `tests/test_step7_id_verification.py::test_upload_cap_counts_invalid_attempts_and_refuses_the_next_one`
   - `tests/test_step7_id_verification.py::test_rate_limited_uploads_never_reach_the_upload_counter`
   - `tests/test_step7_id_verification.py::test_id_thresholds_are_loaded_per_bank`
   - `tests/test_step7_id_verification.py::test_celery_task_executes_the_pipeline_directly`
   - Execution mode: **neither Celery eager mode nor a real worker**. These use
     the in-process `TestClient`; `tests/conftest.py::dispatched_id_verifications`
     replaces `document_upload.dispatch_id_verification`, and each test's
     `_patch_task` replaces `tasks.SessionFactory` / `tasks.get_document_store`.
     The stage coroutine is then invoked directly through
     `tasks._run_id_verification(...)` (or the in-process Celery task object in
     `test_celery_task_executes_the_pipeline_directly`). No
     `task_always_eager` setting exists in the repository.
4. Ciphertext checks for OCR data and corrected values:
   - OCR and portrait at rest:
     `tests/test_step7_id_verification.py::test_happy_path_encrypts_ocr_snapshot_and_portrait_crop`
     asserts the decrypted OCR contains the national ID/name while the raw
     `verification_cases.ocr_data` column contains neither, and that the raw
     portrait blob is neither a JPEG nor equal to the decrypted crop.
   - Corrected values:
     `tests/test_step7_id_verification.py::test_correction_endpoint_reencrypts_history_and_redispatchs`
     asserts both `personal_info_corrections.previous_values` and
     `corrected_values` are ciphertext at rest while the ORM reads them back
     as plaintext.
   - Supporting encryption coverage:
     `tests/test_step4.py::test_personal_info_is_encrypted_at_rest_and_absent_from_audit`,
     `tests/test_encrypted_types.py::test_pii_columns_are_encrypted_at_rest`
     and `tests/test_storage.py::test_encrypted_file_is_not_an_image_and_contains_no_plaintext`.

- Decisions not in the prompt:
  - The correction resume point is carried as an optional stable stage label
    (`data_comparison`) in the Celery payload; no case data, PII, storage key
    or score crosses the queue boundary.
  - The corrected-value test simulates OCR having extracted the newly corrected
    address before correction, because the `OCR_MISMATCH` mock intentionally
    emits structurally valid but mutually inconsistent PII that cannot be
    submitted through field validation. The test therefore exercises the real
    rule: correction changes entered data and comparison reuses the original
    OCR snapshot.
- Open TODOs: no Step 7.1 TODOs remain.

## Step 8 — Mock-only biometric verification

- Commits:
  - `8cdaeea` `feat(step-8): add biometric schema and thresholds`
  - `eea8de5` `feat(step-8): add biometric start and selfie upload`
  - `1ddb073` `feat(step-8): add mock biometric verification pipeline`
  - `docs(step-8): record final biometric verification evidence` (this commit)
- Tag: `step-8-biometric` (annotated, on this commit).
- `step-7-id-verification` remains on `005b91e`; the Step 7.1 housekeeping
  commits (`320e35d`, `1a49117`, `5d97f17`) did not move it.
- Alembic migrations:
  - Step 8: `e4b7c1a9d3f2` (add Step 8 biometric verification metadata),
    revises the Step 7 head `d7e9b4c1a3f6`.
  - `alembic heads` reported `e4b7c1a9d3f2 (head)`. The known full chain is
    `e7842d51544d`, `9f1c2a7b4d3e`, `5bfb63da55a7`, `b9e4a1c7d2f8`,
    `c7f3a9b12e64`, `f4a7c2e9b1d8`, `6a1c4d8e2b7f`, `c9e2a4b7d6f1`,
    `b3f8d5a1c7e2`, `d7e9b4c1a3f6`, `e4b7c1a9d3f2`.
  - Verification note: `alembic heads` was checked and the full test suite
    passed; no full PostgreSQL upgrade/downgrade cycle was run for Step 8.
- Tests after Step 8 housekeeping: **393 passed** with `pytest -q`; the
  Step 8 client, biometric, threshold and file-validation subset is **79 passed**.
- Quality gates: `ruff check .` passed, `ruff format --check .` passed
  (148 files), `mypy app` passed (103 source files).
- Test coverage:
  - `tests/test_step8_biometric.py` (30 tests) covers the ordered mock stages,
    every quality/liveness/face-match branch, provider ERROR/timeout, shared
    retry exhaustion, full restart on a new selfie, bank-scoped duplicate hash,
    total-upload cap, per-bank thresholds, invalid threshold fail-loud,
    reviewer resume, duplicate delivery, in-process concurrency, cross-bank
    denial and the end-to-end privacy boundary.
  - `tests/test_step8_client.py` (7 tests) covers start eligibility/idempotency,
    encrypted selfie versioning, three invalid uploads with an unsigned
    rejection, ineligible sessions/cases, upload hardening reason codes,
    fixed-window rate limits and the flag-only selfie/ID-image equality check.
  - `tests/test_step8_thresholds.py` covers valid defaults and inconsistent
    configuration. `tests/test_step6_ai.py`, `tests/test_step6_watchdog.py` and
    `tests/test_file_validation.py` were extended for the new mock scenarios,
    biometric watchdog dispatch and independent selfie validation.
- New endpoints:
  - `POST /client/biometric/start` — client JWT. Requires a linked session and
    case, an eligible pre-biometric status, an active encrypted `ID_PORTRAIT`
    and no ID resubmission. The first call moves to
    `biometric_awaiting_selfie`, audits `biometric_started` and returns
    `idempotent: false`; repeats return `idempotent: true` without a new audit.
    Invalid session/no case, terminal and post-biometric-ineligible states
    return `BIOMETRIC_NOT_ALLOWED`; pre-ID states, ID resubmission and a missing
    portrait return `ID_VERIFICATION_REQUIRED`.
  - `POST /client/selfie` — client JWT and one multipart field `file`. It
    validates with independent `SELFIE_*` limits, encrypts a metadata-free
    image, marks the previous version `SUPERSEDED`, resumes biometric progress
    at `selfie_quality` and dispatches `run_biometric_verification` after
    commit. The response contains only document id, case status, version,
    checksum, two boolean replay flags and `next_step`.
  - `GET /client/session` — adds `biometric_current_stage`,
    `biometric_failure_codes`, `biometric_attempts_remaining`
    (`selfie_upload`, `selfie_quality`, `liveness_face_match`),
    `total_selfie_uploads` and `required_action`. No PII, storage key or score
    is exposed.
- Ordered stages: `selfie_quality` → `liveness` → `face_match` →
  `biometric_result`; `selfie_upload` is upload telemetry, not a provider gate.
  `BIOMETRIC_VERIFICATION_STAGES` stops at the first non-`PASSED` outcome.
- Statuses and counters: `biometric_awaiting_selfie` and
  `biometric_verification_in_progress`; retry stages `selfie_upload`,
  `selfie_quality` and the shared `liveness_face_match`; stage types
  `selfie_upload`, `selfie_quality`, `liveness`, `face_match` and
  `biometric_result`; `resubmission_group` values `id` and `biometric`.
  `MAX_STAGE_ATTEMPTS=3` applies to each retry stage.
- Thresholds: per-bank `biometric_thresholds` JSON, seeded for existing banks
  and `create_bank`. Defaults are `selfie_quality_min_score`, `face_visibility_min`,
  `resolution_min`, `lighting_min`, `blur_min`, `position_min`, `presence_min`
  all `0.70`; `liveness_pass_min=0.80`, `liveness_suspicious_max=0.40`,
  `face_match_match_min=0.80` and `face_match_ambiguous_min=0.60`. Unknown
  keys, non-numeric/out-of-range values, `suspicious_max >= pass_min` and
  `ambiguous_min >= match_min` raise `500 BIOMETRIC_THRESHOLDS_INVALID`.
- Routing: clearly suspicious liveness (score <= `liveness_suspicious_max`) and
  ambiguous face match go to `PENDING_MANUAL_REVIEW`; borderline liveness
  (`LIVENESS_UNCERTAIN`), low face similarity (`FACE_MISMATCH`), no detected
  face and indicator-level selfie-quality failures request a new selfie
  (`RESUBMISSION_REQUIRED`, group `biometric`). Exhausted retry stages reject
  directly with an unsigned `Decision`; provider `ERROR`/timeout at any stage
  goes to `PENDING_MANUAL_REVIEW` with `AI_PROCESSING_FAILURE`, never PASS. A
  clean run ends at `BIOMETRIC_VERIFICATION_PASSED`; no scoring, government
  registry, blacklist check or final automated decision runs in this step.
- Settings: `selfie_max_upload_bytes` (8 MB), `selfie_min_width`/
  `selfie_min_height` (300), `selfie_max_width`/`selfie_max_height` (8000),
  `selfie_max_pixels` (40,000,000), `selfie_max_aspect_ratio` (4.0),
  `selfie_allowed_formats` (JPEG/PNG/WEBP), `selfie_retention_days` (90),
  `selfie_upload_max_requests` (20), `selfie_upload_window_seconds` (300) and
  `max_total_selfie_uploads` (6).
- Error codes: `BIOMETRIC_NOT_ALLOWED`, `ID_VERIFICATION_REQUIRED`,
  `BIOMETRIC_THRESHOLDS_INVALID`, `SELFIE_NO_FACE`, `SELFIE_FACE_NOT_VISIBLE`,
  `SELFIE_LOW_RESOLUTION`, `SELFIE_TOO_DARK`, `SELFIE_BLURRY`,
  `SELFIE_FACE_OFF_CENTER`, `SELFIE_QUALITY_INSUFFICIENT`, `LIVENESS_SUSPECTED`,
  `LIVENESS_UNCERTAIN`, `FACE_NOT_DETECTED`, `FACE_MISMATCH` and
  `FACE_MATCH_AMBIGUOUS`; reused `INVALID_FILE`,
  `RATE_LIMITED`, `RETRY_LIMIT_EXCEEDED`, `TOTAL_UPLOAD_LIMIT_EXCEEDED` and
  `AI_PROCESSING_FAILURE`. Capture guidance codes are
  `CAPTURE_ONE_CLEAR_FACE_SELFIE`, `LOOK_STRAIGHT_AT_CAMERA`,
  `ENSURE_EVEN_LIGHTING` and `REMOVE_FACE_COVERINGS`.
- Audit events: `biometric_started`,
  `selfie_document_uploaded`, `selfie_document_rejected_invalid`,
  `selfie_document_superseded`, `biometric_total_upload_limit_exceeded`,
  `biometric_stage_started`, `selfie_quality_passed`, `selfie_quality_failed`,
  `liveness_passed`, `liveness_failed`, `face_match_passed`, `face_match_failed`,
  `biometric_result_passed`, `biometric_result_failed`,
  `biometric_verification_passed`, `biometric_verification_manual_review`,
  `biometric_verification_resubmission_required`, `biometric_automated_handoff`,
  `reviewer_resubmission_no_retry` and reused `retry_limit_exceeded`.
- New mock scenarios: `selfie_no_face`, `selfie_face_not_visible`,
  `selfie_low_resolution`, `selfie_poor_lighting`, `selfie_blurry`,
  `selfie_face_not_centered` and `selfie_quality_borderline`. They are selected
  only through the dev-gated `ai_scenario_overrides` table/`MockContext`.
  Stable capture codes and stage telemetry contain no applicant data.
- Execution mode: the end-to-end tests use in-process `TestClient`, monkeypatched
  dispatch and direct `tasks._run_biometric_verification(...)` invocation.
  Neither Celery eager mode nor a real worker is used; no `task_always_eager`
  setting exists.
- Housekeeping a/b answers retained from Step 7.1:
  - a) Before the fix, `correct_personal_info` set `case.ocr_data = None`,
    cleared progress fields and queued `enqueue_id_verification` with no start
    stage, so rerunning produced
    `image_quality` → `ocr_extraction` → `data_comparison` →
    `forgery_detection` → `portrait_extraction` → `id_result`. Today it preserves
    the OCR snapshot, clears only `id_failure_codes`/`id_mismatched_fields`,
    sets `id_current_stage=data_comparison`, queues
    `start_stage=data_comparison`, and `PipelineRunner.run(start_from=...)`
    skips earlier stages.
  - b) Arabic MUST match:
    `tests/test_client_validation.py::test_arabic_name_variants_that_must_match_normalize_identically`;
    MUST NOT match:
    `tests/test_client_validation.py::test_arabic_name_variants_that_must_not_match_are_rejected`.
    Watchdog success/limit:
    `tests/test_step6_watchdog.py::test_stale_case_is_redispatched_with_its_persisted_bank`
    and `tests/test_step6_watchdog.py::test_limit_exceeded_fails_safe_and_does_not_redispatch`.
    E2E mode is `TestClient` plus monkeypatched dispatch and direct task
    invocation, as stated above.
- Decisions not in the prompt:
  - Prior retained decisions: `BLIND_INDEX_KEY` is the national-ID HMAC key
    (there is no `NATIONAL_ID_HMAC_KEY`); Egyptian national IDs validate only
    the published structure, with no invented check digit; PostgreSQL enum
    values are retained on downgrade.
  - Step 6 retains `asyncio.wait_for`, `AI_CALL_TIMEOUT_SECONDS=10.0`,
    synchronous providers via `asyncio.to_thread` that are discarded on return,
    and Celery limits as backstops only.
  - Mock-only controls stay in `MockContext` outside provider signatures; only
    provider `"mock"` is registered; `ai_scenario_overrides` is dev-gated unless
    `ALLOW_MOCK_AI_IN_PROD=true`; mid-verification failures fail safe; broker
    failures after commit are logged and swallowed; workers commit inside
    `tenant_scope(bank_id)`.
  - Watchdog defaults remain `STUCK_CASE_AFTER_SECONDS=300`,
    `STUCK_CASE_SCAN_SECONDS=60.0` and `MAX_CASE_REDISPATCHES=2`, with
    `case.redispatch_queued`/`case.redispatch_limit_exceeded` audits.
  - Step 7 stage order and fail-safe gates are unchanged; persistent mismatch
    still uses `DATA_MISMATCH_PERSISTENT`; OCR remains encrypted in
    `VerificationCase.ocr_data` and portrait bytes only in encrypted
    `ID_PORTRAIT` documents.
  - Team product choices for Step 8: exactly one selfie feeds liveness and face
    match; every new selfie restarts the whole biometric pipeline; only
    exhausted attempts reject directly; every other non-clean outcome is
    manual review; no government, blacklist, scoring-engine or final-decision
    work is included.
  - `StageType` adds `selfie_upload`, `selfie_quality`, `liveness`, `face_match`
    and `biometric_result`; prior labels stay for historical rows and enum
    safety. `selfie_upload` is telemetry only.
  - Liveness and face match deliberately share `liveness_face_match`; quality
    failures consume only `selfie_quality`; upload validation consumes only
    `selfie_upload`.
  - `SELFIE_QUALITY_KEYS` uses `position_min` for `face_position` and
    `presence_min` for `face_presence`, mapping to
    `SELFIE_FACE_OFF_CENTER`/`SELFIE_NO_FACE`.
  - `duplicate_selfie_hash` compares other cases in the same bank only and
    `selfie_equals_id_image` compares active `ID_FRONT`/`ID_PORTRAIT`
    checksums; both are flag-only and never reject or auto-pass.
  - Invalid-file `FileErrorCode` reasons are also copied into
    `case.biometric_failure_codes`; client-triggered audits use
    `AuditActorType.SYSTEM`.
  - Loop-scoped locks in `tasks._biometric_run_lock` and
    `biometric_upload._selfie_upload_lock` serialize duplicate in-process work;
    the partial unique index `uq_documents_active_selfie_per_case` is the
    cross-worker guarantee.
  - The previous active selfie is marked `SUPERSEDED` and flushed before the
    next active selfie is inserted, so an ordinary retry is never rejected by
    that partial unique index.
  - `PENDING_MANUAL_REVIEW → BIOMETRIC_VERIFICATION_IN_PROGRESS` is allowed only
    through the biometric reviewer hook; it reuses the captured selfie and
    consumes no retry counters.
  - Provider telemetry (scores, similarity, indicator values) lives only in
    `stage_results`; progress fields, audit metadata and logs carry stable
    codes, stage names and counts only.
  - `AuditAction.BIOMETRIC_NOT_ALLOWED` is reserved in the enum, but refused
    start/upload requests return the stable error envelope without writing an
    extra client-triggered audit row.
  - Per-bank thresholds are seeded both by migration `e4b7c1a9d3f2` and by
    `create_bank`; `validate_biometric_thresholds` requires exactly the known
    keys and ordered bounds.
  - `enqueue_automated_verification(case_id)` is a log-only handoff hook; it
    leaves the case at `BIOMETRIC_VERIFICATION_PASSED`.
  - Biometric rejection `Decision` rows are unsigned; signing and callback
    delivery remain later-step work.
  - Stage-result rows are sorted by registered stage order in tests because
    `created_at`/UUID ordering is not deterministic.
  - A bad `AppError` from threshold validation is re-raised loudly and is not
    swallowed by the pipeline's generic fail-safe path.
  - Docker volumes were preserved; no `docker compose down -v` or
    `docker volume prune` was used, and only disposable host caches were
    cleaned during earlier housekeeping.
- Open TODOs: real AI providers, a platform admin API for biometric thresholds,
  reviewer/manual-decision APIs, signed decisions and callbacks, bank callback
  delivery, and the later scoring/government/blacklist/final-decision engine
  remain out of scope for this mock-only step. A full PostgreSQL migration
  cycle for `e4b7c1a9d3f2` was not performed here.

### Step 8.1 — Housekeeping: align stage outcomes with the team decisions

- Commits:
  - `fix(step-8.1): align liveness and face-match outcomes with spec`
  - `docs(step-8.1): record biometric outcome corrections` (this commit)
- The original Step 8 implementation inverted the liveness thresholds: a score
  <= `liveness_suspicious_max` requested a new selfie and a borderline score
  went to manual review. The requested behaviour is the opposite, so
  `liveness_stage` now sends a clearly suspicious result to
  `PENDING_MANUAL_REVIEW` with `LIVENESS_SUSPECTED` (no counter consumed) and a
  borderline result to `RESUBMISSION_REQUIRED` with `LIVENESS_UNCERTAIN`
  (consuming `liveness_face_match`). The third borderline attempt rejects with
  `RETRY_LIMIT_EXCEEDED`.
- Stable codes were renamed to the names requested by the client contract:
  `SELFIE_FACE_NOT_PRESENT` → `SELFIE_NO_FACE`, `SELFIE_POOR_LIGHTING` →
  `SELFIE_TOO_DARK`, `SELFIE_FACE_NOT_CENTERED` → `SELFIE_FACE_OFF_CENTER`,
  `LIVENESS_SUSPICIOUS` → `LIVENESS_SUSPECTED`, `LIVENESS_BORDERLINE` →
  `LIVENESS_UNCERTAIN` and `FACE_MATCH_LOW` → `FACE_MISMATCH`. These are not
  persisted database enum values, so no migration is needed; historical rows
  keep their old strings.
- New proof test:
  `tests/test_step8_biometric.py::test_third_borderline_liveness_rejects`
  asserts two borderline retries with `LIVENESS_UNCERTAIN`, the biometric
  `RESUBMISSION_REQUIRED` group, and a third attempt that rejects with an
  unsigned `Decision` and `RETRY_LIMIT_EXCEEDED`. Existing liveness/face-match
  branch and counter-isolation tests were updated for the corrected mapping.
- Decision not in the prompt: a face-match result with no detectable face still
  takes the retry path (`FACE_NOT_DETECTED`, shared counter) rather than manual
  review; a missing portrait document or provider ERROR/timeout fails safe to
  manual review with `AI_PROCESSING_FAILURE`. Selfie quality indicator failures
  retry with the six stable codes, while an overall low confidence without a
  failing indicator goes to manual review (`SELFIE_QUALITY_INSUFFICIENT`).
- No new migration, endpoint, status or setting. The annotated
  `step-8-biometric` tag was moved to this final documentation commit.

### Step 8.2 — Housekeeping: migration cycle and requested evidence

- Commits:
  - `test(step-8.2): add boundary and provider-order regression tests`
  - `docs(step-8.2): record migration cycle and boundary evidence` (this commit)
- The `step-8-biometric` tag stays on `ebcb30b`; housekeeping does not move it.
- Full PostgreSQL migration cycle on a fresh temporary `kyc_migration_step8`
  database with Docker PostgreSQL 16: `alembic upgrade head` applied all eleven
  revisions through `e4b7c1a9d3f2`; `alembic check` reported
  `No new upgrade operations detected.`; `alembic downgrade base` reversed all
  eleven; a second `alembic upgrade head` reapplied them; the second
  `alembic check` again reported `No new upgrade operations detected.` and
  `alembic current` showed `e4b7c1a9d3f2 (head)`. The temporary database was
  dropped. The retained PostgreSQL enum labels caused no downgrade failure.
- Requested Step 8 evidence (exact test names):
  1. Liveness boundaries (score == `liveness_suspicious_max`, == `liveness_pass_min`
     and strictly in between):
     `tests/test_step8_biometric.py::test_liveness_threshold_boundaries`.
  2. Face-match boundaries (similarity == `face_match_ambiguous_min` and ==
     `face_match_match_min`):
     `tests/test_step8_biometric.py::test_face_match_threshold_boundaries`.
  3. The face matcher never receives an image that skipped liveness:
     `tests/test_step8_biometric.py::test_face_matcher_only_sees_liveness_checked_selfie`.
     It records every provider call, asserts no `compare` after a borderline
     retry, and after a new selfie asserts the compared selfie bytes equal those
     of the immediately preceding liveness `analyze` call. The full-restart
     history is also covered by
     `::test_new_selfie_restarts_entire_pipeline`.
  4. ID and biometric counters never mix:
     `tests/test_step8_biometric.py::test_counter_isolation_across_selfie_quality_and_liveness_face_match`,
     `::test_shared_counter_exhaustion_rejects_once`, `::test_third_borderline_liveness_attempt_rejects`
     and the Step 7 `::test_correction_endpoint_reencrypts_history_and_redispatchs`
     counter-map assertion (only `data_correction` changes on correction).
  5. Threshold validation fails loudly:
     `tests/test_step8_biometric.py::test_invalid_bank_threshold_fails_loudly_without_a_pass`
     and `tests/test_step8_thresholds.py::test_inconsistent_biometric_thresholds_fail_loudly`.
  - Step 8.1 mapping regression:
    `tests/test_step8_biometric.py::test_step8_1_outcome_mapping_regression`
    (suspicious/ambiguous → manual review, uncertain/low → retry) plus
    `::test_third_borderline_liveness_attempt_rejects`.
- No new migration, endpoint, status or setting; no remote was added and nothing
  was pushed.

## Step 9 — Automated checks (backend-triggered, mock services only)

- Commits:
  - `feat(step-9): add automated verification schema and mock providers`
  - `feat(step-9): run automated verification through Celery`
  - `test(step-9): cover external checks and real-worker smoke flow`
  - `docs(step-9): document automated verification contract`
  - `docs(step-9): record automated verification evidence` (this commit)
- Annotated tag: `step-9-automated-checks` is created once on this final
  documentation commit. `step-8-biometric` stays on `ebcb30b`; no earlier tag,
  commit or remote was changed and nothing was pushed.
- Scope: completeness → blacklist → government → result, triggered only by a
  clean Step 8 handoff. No Score/decision engine, signing, bank callback or
  manual-review API was added; `enqueue_decision(case_id)` remains log-only.
- Migration: `f7c2a9d4b6e1` (revises `e4b7c1a9d3f2`) adds automated progress
  columns, `scoring_configs.external_thresholds`, tenant-scoped
  `external_scenario_overrides`, platform-managed `mock_gov_records` and
  `mock_blacklist_entries`, plus the `automated_checks_passed` case status and
  four new `StageType` labels. Enum labels remain on downgrade. Existing banks
  receive `{"gov_name_similarity_min": 0.80, "blacklist_name_only_action":
  "reject"}`; `create_bank` seeds the same defaults.
- Full PostgreSQL migration cycle on a fresh temporary `kyc_migration_step9`
  database: `upgrade head` applied `e7842d51544d`, `9f1c2a7b4d3e`,
  `5bfb63da55a7`, `b9e4a1c7d2f8`, `c7f3a9b12e64`, `f4a7c2e9b1d8`,
  `6a1c4d8e2b7f`, `c9e2a4b7d6f1`, `b3f8d5a1c7e2`, `d7e9b4c1a3f6`,
  `e4b7c1a9d3f2`, `f7c2a9d4b6e1`; `alembic check` reported
  `No new upgrade operations detected.`; `downgrade base` reversed all twelve;
  the second `upgrade head` reapplied them; the second `alembic check` again
  reported `No new upgrade operations detected.`; `alembic current` showed
  `f7c2a9d4b6e1 (head)`. The temporary database was dropped. The retained
  development database `kyc` was upgraded through `e4b7c1a9d3f2` and
  `f7c2a9d4b6e1`.
- Endpoints/CLI/settings: no new HTTP endpoint starts the checks.
  `GET /client/session` adds only `automated_current_stage` and generic
  `verification_outcome` (`NONE`, `VERIFICATION_REJECTED`, `PENDING_REVIEW`).
  Dev CLI: `python -m app.external.cli set-scenario --case-id <uuid> --service
  government|blacklist|all --scenario <label>`, `list-scenario --case-id <uuid>`
  and `clear-scenario --case-id <uuid> --service ...`. New settings are
  `GOV_PROVIDER=mock`, `BLACKLIST_PROVIDER=mock`,
  `EXTERNAL_CALL_TIMEOUT_SECONDS=5.0`, `EXTERNAL_SERVICE_MAX_RETRIES=2` and
  `EXTERNAL_RETRY_BACKOFF_SECONDS=1.0`.
- Internal codes: `INCOMPLETE_VERIFICATION`, `BLACKLIST_MATCH`,
  `BLACKLIST_NAME_ONLY_REVIEW`, `BLACKLIST_UNAVAILABLE`,
  `GOV_IDENTITY_MISMATCH`, `GOV_RECORD_NOT_FOUND`, `GOV_UNAVAILABLE`,
  `GOV_VERIFICATION_FAILED`, `EXTERNAL_THRESHOLDS_INVALID`, `EXTERNAL_ERROR`,
  `EXTERNAL_TIMEOUT`, `EXTERNAL_INVALID_RESPONSE` and
  `EXTERNAL_SCENARIO_INVALID`. None is sent to the client.
- Real-worker smoke evidence (`scripts/smoke_flow.py`, host API plus two host
  Celery workers against containerised PostgreSQL/Redis; `--pool=solo` on
  Windows). Printed JSON was captured for all four scenarios:
  - `happy`: `automated_checks_passed` / `verification_outcome=NONE`,
    `blacklist_status=clear`, `government_status=match`, attempts 1/1, no
    decision reasons.
  - `blacklist_id_match`: `rejected` / `VERIFICATION_REJECTED`,
    `blacklist_status=match`, `government_status=not_run`, one blacklist
    attempt, `BLACKLIST_MATCH`.
  - `government_not_found`: `pending_manual_review` / `PENDING_REVIEW`,
    `blacklist_status=clear`, `government_status=not_found`, attempts 1/1,
    `GOV_RECORD_NOT_FOUND`.
  - `government_temporary_error`: `pending_manual_review` / `PENDING_REVIEW`,
    `government_status=unavailable`, attempts 1/3, `GOV_UNAVAILABLE`.
  Every run reported `tipping_off_check=pass`; the client response keys never
  included screening statuses, `GOV_*`/`BLACKLIST_*` codes, PII or scores.
- Quality gates after the final edits: `uv run --extra dev pytest -q` →
  `437 passed, 1 warning in 58.88s`; `uv run --extra dev mypy app` →
  `Success: no issues found in 115 source files`; `uv run --extra dev ruff check
  app tests alembic scripts` → `All checks passed!`; `uv run --extra dev ruff
  format --check app tests alembic scripts` → `158 files already formatted`.
- Housekeeping a/b/c answers:
  - a) Scope stayed backend-triggered. No client-start endpoint, scoring
    engine, decision signing, callback or manual-review API was added.
  - b) All Python quality and smoke commands used `uv run --extra dev`. The
    rebuilt Docker app images were unusable (unrelated `uvicorn.main` and
    `vine.promise` import errors), so the API and workers were launched on the
    host against the healthy Compose PostgreSQL/Redis; workers used
    `--pool=solo` because Windows prefork failed. No Docker volume was removed.
  - c) Redis broker/result DB 1 and DB 2 were flushed only after stopping the
    old workers; the untracked `backend/uv.lock` was deleted; the annotated tag
    was created once; no commit was amended, no remote was added and the final
    `git status --short` is clean.
- Decisions not in the prompt:
  - `run_automated_verification` uses the `default` queue because these are
    I/O-bound lookups, not AI inference.
  - Blacklist runs before the government lookup, a deliberate deviation from
    Activity Diagram 4, so a known bad actor is rejected without querying the
    fake registry.
  - Missing evidence or a missing prior passed stage routes to
    `PENDING_MANUAL_REVIEW` with `INCOMPLETE_VERIFICATION`, not
    `RESUBMISSION_REQUIRED`.
  - `ID_EXACT` blacklist hits always reject; `NAME_ONLY` rejects by default and
    may route to manual review through a per-bank
    `blacklist_name_only_action="manual_review"` override.
  - Malformed blacklist payloads are non-retryable; transient blacklist
    `ERROR`/timeout results retry in-task with backoff. Retries never consume
    `RetryStage` counters.
  - A future reviewer must not approve unless `blacklist_status == clear`; no
    reviewer endpoint exists in this step.
  - `PipelineRunner` may skip an automated stage already `PASSED` for the
    current attempt, making redelivery idempotent without bypassing status
    guards.
  - `EXTERNAL_RETRY_BACKOFF_SECONDS=1.0` was added as a new setting.
  - Government results intentionally exclude address; `mock_gov_records` keeps
    an optional `registered_address`, and blacklist `notes` never enter a
    result, telemetry row, audit, decision or client response.
  - Scenario control writes/dev CLI are gated by development plus
    `ALLOW_MOCK_AI_IN_PROD`; `external_scenario_overrides` is tenant-scoped,
    while both mock datasets are platform-managed.
  - `warm_up_external_providers()` exists but is not wired into FastAPI or
    Celery startup; providers load lazily.
  - Celery now reuses one event loop per worker and registers every ORM model
    at import time; portrait `Document` rows set `width=0`/`height=0`
    explicitly because the migrated PostgreSQL table has no server default for
    those NOT NULL columns. These fixes were required for real-worker smoke
    runs on this host.

## Step 9.1 — Housekeeping before Step 10

- Commits:
  - `e1d2ac3` `fix(step-9.1): repair Docker builds with locked uv installs`
    (housekeeping a)
  - `c8a5219` `fix(step-9.1): remove automated check tipping-off signals`
    (housekeeping b)
  - `6ccd640` `style(step-9.1): format generic client stage expression`
    (formatting follow-up; the earlier commits were already seen and were not
    amended)
  - `docs(step-9.1): record housekeeping evidence` (this commit, housekeeping c)
- Housekeeping a — Docker diagnosis and repair:
  - The stale images contained zero-byte `uvicorn/main.py` and
    `vine/__init__.py`; `pip check` also reported platform mismatch metadata.
    The Docker daemon filesystem had become read-only after the earlier C-drive
    full incident, so builds could not clean or rewrite buildkit metadata.
  - Safe disposable caches were cleared (`uv cache clean --force` removed
    2.0GiB; `npm cache clean --force`; `docker builder prune -af`;
    `docker image prune -af`) and Docker Desktop was restarted. **No**
    `docker compose down -v` and **no** `docker volume prune` was used; the
    PostgreSQL/Redis/document volumes were retained.
  - Final `docker system df`:

    ```text
    TYPE            TOTAL     ACTIVE    SIZE      RECLAIMABLE
    Images          7         7         3.536GB   2.122GB (60%)
    Containers      8         6         2.72MB    8.192kB (0%)
    Local Volumes   5         3         147.7MB   64.73MB (43%)
    Build Cache     27        0         2.386GB   2.386GB
    ```

  - `docker compose build --no-cache` then `docker compose up -d` succeeded.
    Final `docker compose ps` showed all six services running: `api`,
    `worker`, `ai_worker`, `beat` (all `Up`), plus `postgres` and `redis`
    (`Up (healthy)`). Compose uses normal Linux prefork Celery workers.
  - `docker compose exec api pytest -q` → **442 passed, 1 warning in 89.78s**.
  - Four full smoke scenarios were run inside Compose with the real Linux
    workers: `happy` → `automated_checks_passed`, `blacklist_id_match` →
    `rejected`, `government_not_found` → `pending_manual_review`, and
    `government_temporary_error` → `pending_manual_review` with three government
    attempts.
  - Installer: the Dockerfile uses **uv** 0.11.9. Pip is used only to bootstrap
    uv inside the image; application and dev dependencies come from the
    committed `backend/uv.lock` via `uv sync --frozen`. The Step 9 deletion of
    `backend/uv.lock` was a hygiene mistake — the project genuinely uses uv —
    so the lockfile is now committed and README setup/test commands were changed
    from `pip`/`python -m` to `uv sync --frozen --extra dev` / `uv run ...`.
    Host-on-Windows Celery prefork is documented as needing `--pool=solo`;
    Docker is the supported way to run the full stack.
- Housekeeping b — tipping-off audit and fix:
  - `GET /client/session` now returns exactly one generic automated stage,
    `automated_checks`, for every internal automated stage. Internal names stay
    in `stage_results` and platform audit logs only.
  - Field audit: `case_status` uses only generic values (`verification_in_progress`,
    `pending_manual_review`, `rejected` family); `current_step` collapses all
    automated states to `verification_in_progress`; `verification_outcome` is
    one of `NONE`/`VERIFICATION_REJECTED`/`PENDING_REVIEW`;
    `required_action` is only `WAIT`/`NONE` for automated states;
    `last_error_codes`, `id_failure_codes` and `biometric_failure_codes` carry
    only upload/biometric codes, never gate codes; all outcomes use the same
    `SessionStatusResponse` shape and all fields are always present.
  - `scripts/smoke_flow.py` checks every `/client/*` response (keys and string
    values) case-insensitively for `blacklist`, `government`, `gov`,
    `screening` and `watchlist`, with alphanumeric boundaries so the legitimate
    field `governorate` is not a false positive. The pytest counterpart covers
    all automated outcomes and asserts an identical response key set.
- Housekeeping c — quoted test names:

  > `tests/test_step9_pipeline.py::test_watchdog_includes_the_automated_progress_status`
  >
  > `tests/test_step9_pipeline.py::test_already_passed_stages_are_skipped_on_safe_redelivery`
  >
  > `tests/test_step9_external.py::test_government_mock_reads_only_platform_reference_data`
  >
  > `tests/test_step9_external.py::test_blacklist_mock_returns_only_list_and_match_descriptors`
  >
  > `tests/test_step9_pipeline.py::test_hard_blacklist_hits_reject_before_the_registry_is_queried`

- Quality gates after housekeeping: `uv run pytest -q` → **442 passed, 1
  warning**; `uv run mypy app` → **Success: no issues found in 116 source
  files**; `uv run ruff check app tests alembic scripts` → **All checks
  passed!**; `uv run ruff format --check app tests alembic scripts` → **159
  files already formatted**.
- Decisions not in the prompt:
  - The forbidden-word check uses word boundaries rather than substring
    matching so internal codes are caught without rejecting legitimate field
    names such as `governorate`.
  - `automated_current_stage` keeps its field name for API compatibility, but
    its value is now the single generic `automated_checks` label.
  - A formatting-only commit was added instead of amending the already-visible
    tipping-off commit.
- Open TODOs: Step 10 scoring/decision engine.

## Step 10 — Deterministic scoring and decision engine

- Commits:
  - `dae73a3` `feat(step-10): add decision schema and scoring configuration`
  - `ca476cc` `style(step-10): format migration and enum file`
  - `f1a3492` `feat(step-10): implement deterministic scoring engine`
  - `6bb08d2` `feat(step-10): dispatch decisions after automated checks`
  - `a8fd665` `feat(step-10): expose verified outcome without scoring disclosure`
  - `5d6913d` `test(step-10): cover scoring, finalization and disclosure`
  - `d945dae` `feat(step-10): add dev smoke expectations and breakdown`
  - `docs(step-10): document scoring, statuses and evidence` (this commit)
- Annotated tag: `step-10-decision-engine` is created once on this final
  documentation commit. No earlier commit was amended, no tag was moved, no
  remote was added and nothing was pushed.
- Scope: the clean Step 9 result now dispatches a real Step 10 decision on the
  `default` queue. The pure engine scores six components and returns only
  `VERIFIED` or `PENDING_MANUAL_REVIEW`; a score never rejects. Signing, bank
  callbacks/redirects, reviewer APIs, `RESUBMISSION_REQUIRED` from the engine
  and auto-approval on error remain out of scope. Step 9.1 housekeeping
  evidence, including the five quoted test names, remains in the preceding
  section.
- Migration: `a6d9f1c3b7e2` revises `f7c2a9d4b6e1`. It adds
  `scoring_configs.decision_thresholds`, the tenant-scoped `score_evaluations`
  table (`uq_score_evaluations_case_id`, score range check, `engine_version`
  default `1.0`) and the `decision_in_progress` case-status label. Existing
  banks' seven-key placeholder weights are replaced with the six Step 10
  weights and validated floors; PostgreSQL enum labels are retained on
  downgrade.
- Full PostgreSQL migration cycle on the retained Compose database:
  `alembic upgrade head` applied `f7c2a9d4b6e1 -> a6d9f1c3b7e2`; `alembic check`
  reported `No new upgrade operations detected.`; `alembic downgrade
  f7c2a9d4b6e1` reversed it; `alembic upgrade head` reapplied it; the second
  `alembic check` again reported `No new upgrade operations detected.` No
  `docker compose down -v` or `docker volume prune` was used.
- Configuration: `weights` has exactly `image_quality=0.15`,
  `ocr_confidence=0.15`, `data_consistency=0.15`,
  `forgery_authenticity=0.15`, `liveness=0.20`, `face_match=0.20`;
  `approval_threshold=0.80`; `decision_thresholds.component_floors` uses
  `0.70` for the four document/OCR/consistency/forgery components and `0.80`
  for `liveness` and `face_match`. Weights are normalised to sum to exactly
  1.0 rather than being required to already sum to 1.0. Missing/extra keys,
  booleans, non-numeric or out-of-range values and zero total weight produce
  `SCORING_CONFIG_INVALID` and manual review.
- Reason codes: `GATE_NOT_CLEAR`, `SCORING_CONFIG_INVALID`,
  `SCORING_EVIDENCE_INCOMPLETE`, `SCORING_COMPONENT_FLOOR_FAILED`,
  `SCORING_RISK_INDICATOR_DETECTED`, `LOW_OVERALL_SCORE`, and reused
  `AI_PROCESSING_FAILURE` for an unexpected engine error. Rule order is gates →
  incomplete → floors → risk indicators → low score → verified. Audit actions
  are `DECISION_STARTED`, `DECISION_SCORED`, `DECISION_VERIFIED`,
  `DECISION_MANUAL_REVIEW` and `DECISION_DELIVERY_QUEUED`.
- Persistence and privacy: one PII-free `score_evaluations` row per case; one
  unsigned `Decision` only for `VERIFIED` with `source=automated`; the linked
  session becomes `completed`; `enqueue_decision_delivery(case_id)` stays
  log-only. `GET /client/session` gains only `verification_outcome="VERIFIED"`
  and `current_step="completed"`; no score, reason, indicator, weight,
  threshold or breakdown is disclosed. The disclosure guard extends the Step
  9.1 forbidden-term check to the Step 10 vocabulary for every automated
  client payload.
- Real-worker smoke evidence (`scripts/smoke_flow.py`, host API plus host
  Celery workers against Compose PostgreSQL/Redis, `--pool=solo` on Windows):
  - `happy` → `verified` / `VERIFIED`; internal overall score `0.96` with
    `data_consistency=1.0`, `face_match=0.94`, `forgery_authenticity=0.96`,
    `image_quality=0.94`, `liveness=0.95`, `ocr_confidence=0.98`.
  - `happy --expect pending_manual_review --approval-threshold 0.99` →
    `pending_manual_review` / `PENDING_REVIEW` with `LOW_OVERALL_SCORE`.
  - `blacklist_id_match` → `rejected`; no `score_evaluation` because Step 9
    rejects before the registry and before scoring.
  - `government_not_found` → `pending_manual_review`; no `score_evaluation`
    because the gate is not clear.
  - Every run reported `tipping_off_check=pass` and identical client keys.
- Docker verification: `docker compose build --no-cache` succeeded;
  `docker compose up -d` recreated `api`, `worker`, `ai_worker` and `beat`;
  `docker compose ps` showed all six services up with `postgres` and `redis`
  healthy. `docker compose exec api pytest -q` → **455 passed, 1 warning in
  105.30s**. The same smoke outcomes above were observed with the real Linux
  prefork workers in Compose.
- Quality gates after the final code edits: `uv run pytest -q` → **455 passed,
  1 warning in 86.13s**; `uv run ruff check app scripts tests alembic` →
  `All checks passed!`; `uv run ruff format --check app scripts tests alembic` →
  `162 files already formatted`; `uv run mypy app` → `Success: no issues found
  in 117 source files`.
- Decisions not in the prompt:
  - Weights are normalised rather than requiring an exact configured sum, so a
    bank can change relative priorities without invalidating the engine; the
    persisted snapshot still sums to exactly 1.0.
  - The engine re-checks `blacklist_status == clear` and
    `government_status == match` even after a clean Step 9 run; a failed gate
    is `GATE_NOT_CLEAR`, not a rejection.
  - External checks run before scoring, so blacklist/government terminal Step
    9 outcomes have no `ScoreEvaluation` and no Step 10 `Decision`.
  - The decision task accepts only an opaque `case_id`, resolves the tenant from
    the locked case row and uses the persisted evaluation on redelivery; final
    statuses are idempotent no-ops.
  - `DECISION_IN_PROGRESS` joins the watchdog redispatch set via
    `dispatch_decision`, closing the lost-dispatch gap for the new queue hop.
  - Every non-verified route is `PENDING_MANUAL_REVIEW`, including config
    failure and an unexpected exception; only `VERIFIED` writes a `Decision`
    and delivery is still only a log event.
  - `hard_rules`, `id_thresholds` and `external_thresholds` remain prior-stage
    configuration; the scoring engine reads only its six weights, approval
    threshold and component floors.
  - Dev-only `--approval-threshold` and `--ai-scenario` overrides touch only
    the disposable smoke bank through the existing tenant-scoped tables; the
    internal breakdown is printed by the smoke harness, never by the API.
- Open TODOs: decision signing, bank callback delivery, reviewer/manual-decision
  APIs, real AI/external providers and any future product decision to allow a
  reviewer to approve a non-clear gate.

## Step 10.1 — Housekeeping

- Commits:
  - `d195768` `docs(step-10.1): clarify scoring defaults and reason-code aliases`
  - `59f9d1a` `test(step-10.1): enforce lowercase audit action names`
- (a) Weight/floor defaults are explicitly documented in `docs/scoring.md` and
  `README.md`; the alias contract is documented as
  `SCORING_COMPONENT_FLOOR_FAILED = COMPONENT_BELOW_FLOOR`,
  `SCORING_RISK_INDICATOR_DETECTED = RISK_INDICATOR:<name>` and
  `SCORING_EVIDENCE_INCOMPLETE = INCOMPLETE_VERIFICATION`.
- (b) `docker compose ps` showed all six services up: `api`, `worker`,
  `ai_worker`, `beat`, `postgres` and `redis`.
- (c) No data migration was needed: every stored `audit_logs.action` value was
  already lowercase, and a regression test now fails if an `AuditAction` value
  breaks the lowercase convention.
- (d) `git remote -v` produced no output; no remote existed or was added and
  nothing was pushed.
- The Step 9.1 quoted tests were re-run, and the four Step 10 Compose smokes
  still produced `verified`/`VERIFIED` (`0.96`), high-threshold
  `pending_manual_review` with `LOW_OVERALL_SCORE`, `blacklist_id_match` →
  `rejected` with `BLACKLIST_MATCH`, and `government_not_found` →
  `pending_manual_review` with `GOV_RECORD_NOT_FOUND`; `tipping_off_check=pass`
  in every run. A formatting-only commit was used instead of amending a visible
  commit.

## Step 11A — Signed decisions and the bank delivery outbox

- Commit: `feat(step-11): add signed decisions and bank delivery outbox`
  (this commit). No tag is created in 11A; `step-11-signed-delivery` is deferred
  until 11B. No earlier commit was amended, no remote was added and nothing was
  pushed.
- Scope: every terminal `VERIFIED`, `REJECTED` or `CANCELLED` decision is signed
  with Ed25519 in the same transaction that writes its canonical payload and
  one durable tenant-scoped outbox row. `PENDING_MANUAL_REVIEW` and
  `RESUBMISSION_REQUIRED` remain unsigned. Reviewer APIs, admin APIs and the
  mock bank service/docs are deferred to 11B.
- Migration: `c1f4a7b92e63` revises `a6d9f1c3b7e2`. It adds the
  `cancelled` decision label, signing/retry bookkeeping columns on `decisions`,
  the `decision_deliveries` table with the `delivery_status` enum, immutable
  signed-row triggers for PostgreSQL and an eligible retry time for legacy
  unsigned terminal rows. Enum labels are retained on downgrade.
- Fresh PostgreSQL cycle on temporary database `kyc_step11a_cycle`:
  `upgrade head` applied `a6d9f1c3b7e2 -> c1f4a7b92e63`; `alembic check`
  reported `No new upgrade operations detected.`; `alembic downgrade
  a6d9f1c3b7e2` reversed it; `upgrade head` reapplied it; the second
  `alembic check` again reported `No new upgrade operations detected.`
  The temporary database was dropped afterwards; no
  `docker compose down -v` or `docker volume prune` was used.
- Signing contract: canonical version-1 JSON has sorted keys, compact UTF-8 and
  microsecond UTC timestamps ending in `Z`. It contains only ids, the opaque
  bank `client_reference`, outcome, timestamps, nonce, kid, three boolean
  evidence flags and (for `REJECTED`/`CANCELLED`) allow-listed reason codes;
  scores, thresholds, PII and images are excluded. `client_reference` must match
  a narrow opaque-identifier pattern. Frozen vectors cover verified, rejected
  and cancelled payloads and exact signatures. Signing failure routes an
  intended `VERIFIED` row to `PENDING_MANUAL_REVIEW` with `SIGNATURE_FAILURE`;
  `REJECTED`/`CANCELLED` keep their outcome and retry with capped jitter up to
  `SIGNATURE_MAX_RETRIES`, then audit `signature_failed_persistent`. Repeated
  `create_decision` calls cannot bypass backoff or the retry ceiling.
- Delivery contract: one deterministic UUIDv5 outbox row per decision, statuses
  `pending`, `processing`, `sent`, `failed`, `permanent_failure` and `expired`.
  The POST sends raw canonical JSON with `Content-Type: application/json` and
  `X-EKYC-Decision-Id`, `X-EKYC-Kid`, `X-EKYC-Signature`, `X-EKYC-Nonce`;
  redirects are never followed, only 2xx succeeds, 408/429 and transport errors
  retry, redirects/most 4xx are permanent, stale `processing` rows are reclaimed
  after a lease of at least 30 seconds, and `delivery_max_age_seconds` expires
  old rows. Callback URLs are validated at bank creation and again before each
  send; DNS is resolved to public IPs, the connection is pinned, and `Host`/TLS
  SNI preserve the bank name. Plain HTTP and `CALLBACK_ALLOW_PRIVATE_HOSTS` are
  development-only. Missing callback URLs create a tenant-scoped
  `permanent_failure` row with `CALLBACK_URL_MISSING`.
- Endpoints and CLI: `GET /.well-known/ekyc-keys`,
  `GET /bank/sessions/{session_id}/decision`, `GET /client/session/redirect`,
  `python -m app.modules.signing.cli generate --kid <kid>` and
  `python -m app.modules.signing.cli show`. The bank pull requires an API key
  and returns `state` (`PENDING`, `PENDING_REVIEW` or `FINAL`), `session_id`,
  and — only for `FINAL` — `decision_id`, `status`, `kid`, `algorithm`,
  `signature` and the parsed `payload`. The client receives an untrusted
  `redirect.redirect_url` from `GET /client/session` and a `303` from
  `GET /client/session/redirect`, both to the exact registered `return_url`
  with only `session_id` and lowercase `outcome`; no signature, decision id,
  blacklist, government, scoring or reason-code detail is disclosed.
- Configuration: `SIGNING_KEYS`, `SIGNING_ACTIVE_KID`, `DECISION_TTL_SECONDS`,
  `DELIVERY_TIMEOUT_SECONDS`, `DELIVERY_MAX_ATTEMPTS`,
  `DELIVERY_BACKOFF_BASE_SECONDS`, `DELIVERY_BACKOFF_MAX_SECONDS`,
  `DELIVERY_MAX_AGE_SECONDS`, `DELIVERY_SCAN_SECONDS`, `SIGNATURE_MAX_RETRIES`
  and `CALLBACK_ALLOW_PRIVATE_HOSTS` are documented in `.env.example` and passed
  to every Compose process. The key ring is parsed from one source so a `.env`
  value cannot be merged into a deployment ring; staging/production reject
  documented example keys and private-host callbacks.
- Audit actions: `decision_signed`, `signature_failed`,
  `signature_failed_persistent`, `decision_delivered`,
  `decision_delivery_attempted`, `decision_delivery_failed`,
  `decision_delivery_permanent_failure`, `decision_delivery_expired`,
  `callback_url_rejected`, `decision_pulled_by_bank` and
  `client_redirect_issued`.
  Reason/error codes added or reused: `CONSENT_DECLINED`, `SIGNATURE_FAILURE`,
  `SIGNATURE_FAILED_PERSISTENT`, `DECISION_NOT_AVAILABLE`,
  `CALLBACK_URL_MISSING` and `CALLBACK_UNSAFE`.
- Docker verification: `docker compose config --quiet` passed and
  `docker compose ps` showed all six services up (`api`, `worker`, `ai_worker`,
  `beat`, `postgres`, `redis`).
- Quality gates after the final code edits: `uv run pytest -q` → **498 passed,
  1 warning in 77.72s**; `uv run ruff check .` → `All checks passed!`;
  `uv run ruff format --check .` → `186 files already formatted`;
  `uv run mypy app` → `Success: no issues found in 131 source files`.
- Decisions not in the prompt:
  - Consent decline is represented as a pre-case `CANCELLED` decision with
    `case_id = NULL`; existing `PENDING_MANUAL_REVIEW` rows remain unsigned.
  - The canonical timestamp uses UTC microseconds ending in `Z`; a payload
    version bump is required for any future field change.
  - `reason_codes` are signed only for `REJECTED`/`CANCELLED`; all other
    outcomes omit them, and only stable application codes are accepted.
  - A stale `processing` outbox row is recovered after
    `max(delivery_timeout_seconds * 4, 30)` seconds and audited as a failed
    delivery before being retried.
  - The key ring uses an explicit JSON source so a stale development key cannot
    be deep-merged into a deployment's active ring.
- Open TODOs: Step 11B reviewer/manual-decision APIs, mock bank service/docs,
  final tag and real AI/external providers.

### Step 11.1 evidence tests (quoted verbatim)

Housekeeping `11.1a`–`11.1e` was committed separately with `(step-11.1)` in
each subject. The concrete evidence is these test names:

- Signing-failure routing (from `tests/test_step11_signed_delivery.py`):
  `"test_verified_signature_failure_routes_to_manual_review"`,
  `"test_rejected_signature_retries_and_then_signs"`,
  `"test_persistent_signature_failure_stops_retrying"`,
  `"test_create_decision_does_not_bypass_signature_backoff"` and
  `"test_expired_and_unsafe_deliveries_never_send"`.
- SSRF, DNS rebinding and redirects (same file):
  `"test_callback_urls_are_validated_at_storage_and_send"`,
  `"test_dns_rebinding_is_rejected_on_the_pre_send_check"`,
  `"test_dns_rebinding_after_validation_still_sends_to_the_pinned_ip"`,
  `"test_delivery_classification_and_http_contract"` (the `302` case proves
  redirects are never followed),
  `"test_plain_http_callbacks_are_development_only"` and
  `"test_create_bank_rejects_unsafe_callback_urls"`.
- Two-worker dedupe and lease recovery (same file):
  `"test_two_workers_claim_and_deliver_one_decision_once"` and
  `"test_claim_and_deliver_due_recovers_stale_processing_rows"`.
- Immutability (same file): `"test_signed_decision_rows_are_immutable"`.
- Tipping-off checks for the new client fields (same file, plus
  `tests/test_step9_pipeline.py`):
  `"test_client_redirect_object_is_minimal_for_every_outcome"`,
  `"test_client_redirect_never_trusts_an_unregistered_url"`,
  `"test_client_never_receives_internal_reason_codes"`,
  `"test_consent_decline_signs_cancellation_and_redirects_safely"`,
  `"test_bank_pull_states_have_no_payload_or_signature"` and
  `"test_client_responses_hide_internal_automated_terms_for_every_outcome"`.

## Step 11B — Independent mock bank receiver

- Commits (in order, none amending an earlier commit):
  - `1c70334` `feat(step-11): add independent mock bank receiver`
  - `a7f2510` `feat(step-11): extend smoke flow with signed delivery evidence`
  - `c38da85` `test(step-11): cover mock bank verification and end-to-end delivery`
  - `46798ec` `test(step-11): isolate callback setting from compose environment`
  - `c67fd38` `fix(step-11): map manual review to the client redirect outcome`
  - `8e2f42e` `fix(step-11): collect case decisions in smoke evidence`
  - `88fdf02` `fix(step-11): keep the bank API client open for pull evidence`
  - `docs(step-11): document the independent mock bank and export OpenAPI`
    (this commit). The annotated tag `step-11-signed-delivery` is created only
    after all local gates, Compose smokes and this docs commit pass. No remote
    was added and nothing was pushed.
- Scope: a separate dev-only FastAPI `mock_bank` service on Compose port `9000`
  verifies the exported signed-webhook contract with its own SQLite database,
  JWKS cache, Ed25519 verifier, schema setup script and failure injection. It
  imports nothing from `app`, receives no platform secrets and cannot sign.
  Compose now runs seven services (`api`, `worker`, `ai_worker`, `beat`,
  `postgres`, `redis`, `mock_bank`) with a dedicated `mock_bank_data` volume.
- New settings: `ENVIRONMENT`, `MOCK_BANK_PORT`, `MOCK_BANK_DB_PATH`,
  `MOCK_BANK_JWKS_URL`, `MOCK_BANK_JWKS_CACHE_SECONDS`,
  `MOCK_BANK_TIMESTAMP_TOLERANCE` and `MOCK_BANK_VECTOR_PATH`. Compose sets
  `CALLBACK_ALLOW_PRIVATE_HOSTS: "true"` literally in development only because
  `.env` keeps `false` for other deployments.
- New receiver endpoints: `GET /health`, `POST /applications`,
  `POST /webhook`, `GET /decisions` and `GET /decisions/{session_id}`. Tables
  are `applications`, `webhook_attempts` and `decisions`; `decisions.session_id`
  is unique and `delivery_id` is the stable UUIDv5 primary key. Invalid
  deliveries return `400`/`401` and are never stored; exact duplicates return
  `2xx` without a second record. `failures_remaining=N` injects N `503`
  `INJECTED_FAILURE` responses only when `ENVIRONMENT=development`.
- Contract checks: all six `X-EKYC-*` headers and ±300 s timestamp window are
  validated before body parsing; the receiver independently canonicalizes the
  parsed JSON and requires exact raw-byte equality; header/payload cross-checks
  and UUIDv5 delivery id are enforced; an unknown kid triggers exactly one
  forced JWKS refetch; the raw body is verified with Ed25519; expiry and
  timestamp consistency are checked last. Frozen shared vectors in
  `tests/vectors/signing_vectors.json` pass on both sides.
- Smoke CLI additions: `--via-mock-bank`, `--tamper-check`, `--webhook-down N`
  and lowercase `--expect verified|rejected|pending_manual_review|cancelled`.
  Every result prints `outcome`, `kid`, `signature_verified`,
  `delivery_attempts` and `client_redirect_url`; a tampered shape-valid body
  with the original signature returns `401 SIGNATURE_INVALID` and leaves the
  stored outcome unchanged. `pending_manual_review` has no signed decision, so
  it prints null `kid`/`signature_verified`, zero delivery attempts and a
  `PENDING_REVIEW` pull with no payload or signature.
- Decisions not in the prompt:
  - The receiver uses its own SQLite file and its own JWKS HTTP cache rather
    than any platform repository, DB session or signing key material.
  - Verification reports stable public error codes without echoing bodies,
    headers or secrets; missing headers are `400 MISSING_HEADER` instead of a
    FastAPI schema `422`.
  - `scripts/setup_mock_bank.py` creates the schema idempotently before Uvicorn,
    and the service also initializes it on first use so a fresh volume works.
  - `backend/docs/openapi.json` is a checked-in generated artifact refreshed by
    `scripts/export_openapi.py`; it does not replace the authoritative prose
    contract in `docs/bank-integration.md`.
  - The two test-key-ring entries remain synthetic; no real private key was
    committed. Reviewer/admin APIs and real providers remain out of scope.
- Local gates (host): `uv run ruff check app mock_bank scripts tests` → all
  checks passed; `uv run ruff format --check app mock_bank scripts tests` → all
  files formatted; `uv run pytest -q` → **524 passed, 1 warning**;
  `uv run mypy app mock_bank` → `Success: no issues found in 136 source files`.
  `uv run mypy app scripts tests` still has pre-existing test-only errors, so
  the supported gate is `app mock_bank`.
- Evidence tests (quoted verbatim from `tests/test_step11b_mock_bank.py`):
  `"test_mock_bank_verifies_shared_signing_vectors"`,
  `"test_mock_bank_rejects_non_canonical_and_tampered_bytes"`,
  `"test_mock_bank_enforces_timestamp_window_and_expiry"`,
  `"test_mock_bank_refetches_jwks_once_for_a_rotated_kid"`,
  `"test_missing_headers_return_a_contract_error"`,
  `"test_webhook_is_idempotent_and_delivery_id_conflicts_are_rejected"`,
  `"test_application_registration_is_idempotent_and_exposes_no_secrets"`,
  `"test_dev_failure_injection_is_refused_outside_development"`,
  `"test_mock_bank_retries_injected_outages_then_accepts"`,
  `"test_e2e_consent_decline_is_delivered_and_verified_by_the_mock_bank"` and
  `"test_e2e_signed_webhook_and_tenant_scoped_pull_agree"`.
- Open TODOs: reviewer/manual-decision APIs, admin/auditor APIs, real AI and
  external providers.


## Step 12 - Manual review (12A and 12B)

- Central review-origin derivation and ordered reason-code capture run in the
  case transition helper. Existing pending cases can be repaired with the
  idempotent reviewer-task backfill CLI.
- Added tenant-scoped tasks (one open task per case), reviewer account creation,
  queue/detail/document endpoints, encrypted reviewer justifications, locked
  approve/reject/resubmission actions, signed manual decisions, polling
  notifications with per-reviewer read receipts, and reviewer-only history.
- Approval always re-screens the submitted identity. Exact ID matches and
  name-only matches under reject policy block approval; errors fail closed.
- Added `decision_source` as an optional field in canonical payload v1, keeping
  old v1 signatures backward compatible. Reviewer identity and justification
  are never part of the signed payload.
- Added `docs/review.md`, updated status/flow/bank integration docs and README,
  regenerated `docs/openapi.json`, and extended `scripts/smoke_flow.py` with
  review and delivery-requeue modes.
- New migration head: `d3b8a19f5c42` (`e2b8c4f6a1d9` ->
  `d3b8a19f5c42`). The required fresh-database upgrade/check/downgrade/upgrade
  cycle could not run because Docker Desktop's Linux engine is unavailable.
  Offline SQL rendering is also blocked by an earlier migration that queries
  live bank rows. The migration head resolves and `alembic heads` succeeds.
- Local checks: Ruff and mypy pass; focused review, signing and mock-bank
  suites pass (73 passed). Full-suite execution was attempted but did not
  complete cleanly in this environment; Docker-based end-to-end review/outage
  smoke scenarios therefore remain unexecuted.
- Step 11.2 bundle backup verified at `../ekyc-backup-step11.bundle` (684,420
  bytes). The CLI, signed FINAL pull assertion and short-backoff outage/requeue
  smoke mode are implemented; live outage/pull/requeue evidence could not be
  captured while the Docker engine is unavailable.

### Step 12 verification follow-up — historical status before Step 12.1

- Timeout-bounded full suite outputs:
  - `docker compose exec -T api pytest -q --durations=15 --timeout=120`:
    **524 passed, 1 warning in 131.38s**. This ran against the pre-refresh image,
    which did not contain the current Step 12 migration or all host tests.
  - `uv run --with pytest-timeout pytest -q --durations=15 --timeout=120`:
    **552 passed, 1 warning in 99.09s**. The initial host run exposed
    `test_concurrent_reviewers_exactly_one_action_wins`; SQLite's in-memory
    `StaticPool` shares one connection across sessions. Review action handling
    now maps SQLAlchemy `StaleDataError` races to the normal 409 conflict, and
    the test serializes its use of that shared SQLite connection while checking
    exactly one committed action.
- A fresh temporary PostgreSQL database ran upgrade/check/downgrade/upgrade/check
  successfully through `e2b8c4f6a1d9` in the stale API image. It did not include
  `d3b8a19f5c42`, so it does not complete the required Step 12 migration cycle.
  The earlier bank-row backfills in `e4b7c1a9d3f2` and
  `f7c2a9d4b6e1` iterate the result of `SELECT id FROM banks`; an empty `banks`
  table produces an empty iteration and requires no existing rows. Executing
  those live selects prevents `alembic upgrade --sql` offline rendering, which
  is why online PostgreSQL migration verification is required.
- Quoted Step 12 regression tests present in the host suite:
  - Blacklist gate and error fail-closed: `"test_blacklist_exact_match_blocks_approval_and_signs_rejection"`,
    `"test_blacklist_rescreen_name_policy_and_service_failure"`.
  - Cross-bank notifications/history and documents: `"test_bank_reviewers_cannot_read_foreign_notifications_or_history"`,
    `"test_review_document_content_is_case_scoped_and_has_safe_headers"`,
    `"test_reviewer_queue_blinds_pii_searches_by_blind_index_and_hides_other_bank"`.
  - Resubmission counters and concurrent actions:
    `"test_review_resubmission_is_idempotent_and_does_not_consume_retry"`,
    `"test_concurrent_reviewers_exactly_one_action_wins"`.
  - Signature/audit and client disclosure:
    `"test_review_rejection_is_signed_manual_and_excludes_justification"`,
    `"test_client_progress_stays_generic_after_each_review_action"`,
    `"test_start_biometric_action_is_not_exposed_for_non_review_id_pass"`.
- The client-action leak was `START_BIOMETRIC` appearing as a `required_action`
  in `/client/session` for any `ID_VERIFICATION_PASSED` case. It is now limited
  to cases whose `review_origin` is `id`; the non-review regression assertion is
  `"test_start_biometric_action_is_not_exposed_for_non_review_id_pass"`.
- At the time of this note, Compose could not recreate containers because
  Docker Desktop returned `read-only file system` while writing containerd
  metadata. The current verification below supersedes that environment state.

### Step 12.1 verification — current Compose gates

#### Step 12.2 correction (2026-12-09)

The three specifically requested review-origin smokes were **not run** in the
Step 12.1 verification above; the government-origin cases listed there do not
cover them. At the start of Step 12.2, the requested `forgery_suspected`
ID-origin approval smoke was attempted and exposed a continuation defect:
review approval advanced to biometrics without first extracting an ID portrait.
The fix queues portrait extraction on approval when no active portrait exists.
Post-fix live Compose results:

- `happy --ai-scenario liveness_suspicious --review reject --via-mock-bank`:
  biometric-origin review, `rejected`, signed mock-bank decision present,
  `client_tipping_off_check=pass`, one client response checked.
- `happy --ai-scenario face_ambiguous --review request-resubmission
  --via-mock-bank`: biometric-origin review, `resubmission_required`, generic
  `CAPTURE_NEW_SELFIE` action, `client_tipping_off_check=pass`, one client
  response checked; review reason disclosure assertions passed.
- `happy --ai-scenario forgery_suspicious --review approve --via-mock-bank`:
  **failed**. It reached automated scoring but returned to manual review because
  the approved forgery score still fell below the scoring floor. The final
  source change now records the reviewer override as score `1.0`; the required
  Compose rerun is unrun because this task has consumed both allowed build
  attempts. This smoke is not marked passed.

- Commits: `70809fe` adds review regression coverage; `e97b9db` contains the
  harmless formatting-only cleanup; `1d85857` shares the API/worker image,
  adds log rotation and packages the mock-bank setup script, shared signing
  vectors and OpenAPI export artifact.
- Host quality gates: Ruff check and format check passed; mypy passed on
  `app mock_bank`; pytest reported **558 passed, 2 skipped, 1 warning**. The
  skipped cases are the PostgreSQL integration tests, which require the Compose
  integration flag.
- Compose quality gate: `docker compose exec -T -e RUN_POSTGRES_INTEGRATION=1
  api pytest -q` reported **560 passed, 1 warning**, including both PostgreSQL
  integration tests:
  `test_postgres_concurrent_reviewers_create_one_decision_and_delivery` and
  `test_postgres_same_reviewer_double_submit_is_idempotent`.
- The seven Compose services started; API and mock bank passed health checks,
  PostgreSQL and Redis passed their health checks, and all four Celery/API
  services were running. The API reported migration head
  `d3b8a19f5c42 (head)`. `scripts/migration_cycle.py` passed upgrade head,
  check, downgrade base, upgrade head and check on its own temporary database.
  The project database was not used for the migration cycle.
- `scripts/setup_mock_bank.py` succeeded in the mock-bank container.
- Step 11 real-worker smoke flows passed through the independent mock bank:
  `happy` → `verified`; `blacklist_id_match` → `rejected` with signed summary
  `automated_checks: false`; `consent_declined` → `cancelled`;
  `government_not_found` → `pending_manual_review`. Each reported
  `tipping_off_check=pass`.
- Six review smoke flows passed:
  `government_not_found --review approve` → `verified`;
  `government_not_found --review reject` → `rejected`;
  `government_not_found --review request-resubmission` → `resubmission_required`;
  and the same three actions for `government_temporary_error`, with the same
  respective outcomes. All six reported `client_tipping_off_check=pass`, checked
  the post-action client response and returned 404 for a cross-bank reviewer.
  Approve/reject cases produced a signature-verified manual decision and a
  signed FINAL bank pull. A separate
  `government_not_found --review approve --review-blacklist-flip` smoke passed
  by rejecting the newly matched applicant. The `government_temporary_error`
  resubmission smoke was rerun through the Compose service address after the
  shared loopback address reached its configured launch-redemption rate limit.
- Named regression tests passed in the host and Compose full suites:
  `test_blacklist_exact_match_blocks_approval_and_signs_rejection`,
  `test_blacklist_rescreen_name_policy_and_service_failure`,
  `test_bank_reviewers_cannot_read_foreign_notifications_or_history`,
  `test_review_document_content_is_case_scoped_and_has_safe_headers`,
  `test_reviewer_queue_blinds_pii_searches_by_blind_index_and_hides_other_bank`,
  `test_review_resubmission_is_idempotent_and_does_not_consume_retry`,
  `test_concurrent_reviewers_exactly_one_action_wins`,
  `test_review_rejection_is_signed_manual_and_excludes_justification`,
  `test_client_progress_stays_generic_after_each_review_action`,
  `test_start_biometric_action_is_not_exposed_for_non_review_id_pass`,
  `test_e2e_consent_decline_is_delivered_and_verified_by_the_mock_bank`,
  `test_e2e_signed_webhook_and_tenant_scoped_pull_agree`,
  `test_bank_pull_states_have_no_payload_or_signature` and
  `test_client_never_receives_internal_reason_codes`.

## Step 13 implementation status — 2026-12-09 (partial)

### Delivered in this worktree

- Added platform-admin routes for bank create/list/get/update/suspend/reactivate,
  bank API-key create/list/rotate/revoke, reviewer/auditor/admin user create/list,
  user suspend/reactivate/password reset, and signing-key kid/status listing.
  Mutations record actor, target and changed-key names. Raw API keys are returned
  only on create/rotate; the model stores hashes.
- Added a bounded auditor JSON-lines/CSV export that omits audit metadata, IP and
  user-agent fields. Existing audit log/verify routes remain role restricted.
- Added nosniff, frame-deny, referrer and authenticated JSON no-store headers.
- Regenerated `docs/openapi.json`.
- New audit action names: `admin_bank_created`, `admin_bank_updated`,
  `admin_user_created`, `admin_user_status_changed`,
  `admin_user_password_changed`. Bank key lifecycle uses existing
  `api_key_created` and `api_key_revoked` actions.
- No migration or new setting was added.

### Verification outputs

- Host: Ruff check passed; format check passed (210 files); mypy passed (139
  source files); pytest **558 passed, 2 skipped** (PostgreSQL tests require the
  Compose flag).
- Compose: seven services running; API, mock bank, PostgreSQL and Redis healthy;
  Alembic current `d3b8a19f5c42 (head)`. Compose pytest reported **558 passed,
  2 skipped**; with `RUN_POSTGRES_INTEGRATION=1`, **560 passed**, including both
  PostgreSQL review integration tests.
- Live review smokes: liveness-suspicious biometric rejection passed with a
  signature-verified `MANUAL_REJECTION`; ambiguous face match resubmission
  passed with generic `CAPTURE_NEW_SELFIE`; both checked client responses for
  tipping-off disclosures. Forgery-suspected ID approval did not reach verified:
  the run returned to review at the scoring component floor. Source now assigns
  full score to the manually approved origin stage, but that last correction
  was not rebuilt or live-verified within the two-compose-build limit.
- Current `docker system df -v` volume sizes: postgres 69.42 MB, Redis 2.178 MB,
  document storage 147.2 kB, mock-bank 53.25 kB. No pre-load-check snapshot
  exists; the load check was not run.

### Not implemented or not verified

Per-bank scoring configuration/versioning, mock-data CRUD/seed guard, stats,
retention task/CLI and retention tests, route-inventory test, endpoint role
matrices, CORS checks, structured-log PII test, dependency audit, load-check
script, backup/restore proof, rate-limit/key-rotation operations documentation,
complete README endpoint/role/troubleshooting documentation, and a fresh
migration cycle were not completed. No annotated Step 13 tag was created.

## Step 13A verification addendum - 2026-12-09

This addendum supersedes the earlier Step 13 partial verification above for the 13A work delivered in this worktree. Verification was run against Compose build 3 of 3 (the final build in this part), except where an earlier build is stated.

- Host quality gates on the final source: Ruff passed; format check reported 216 files already formatted; mypy passed for 142 source files; pytest reported 569 passed and 2 skipped. The skips are PostgreSQL integration tests, which were enabled in Compose.
- Compose build 3 started seven services. `docker compose ps` showed API, mock bank, PostgreSQL and Redis healthy, with worker, AI worker and beat running; API Alembic reported `a13f0c9b7e21 (head)`. Compose pytest with `RUN_POSTGRES_INTEGRATION=1` reported 571 passed and 1 deprecation warning.
- The fresh-database migration cycle passed through `a13f0c9b7e21`, ran `alembic check` with no operations detected, downgraded to base, upgraded again, and dropped only its temporary database.
- Build 1's ID-origin approval smoke timed out at automated checks and returned to manual review. Diagnosis: the approved forgery stage score of 1.0 was interpreted as suspicion. Build 2 corrected that component interpretation; the smoke then exposed the requirement that the final signed decision carry `decision_source=manual`. Build 3 preserves the reviewer on a verified result. Against build 3, `happy --ai-scenario forgery_suspicious --review approve` passed: origin `id`, status `verified`, current step `completed`, signed `decision_source=manual`, 7 post-action client responses checked for tipping-off, and cross-bank status 404.
- Against build 3, Step 11 smokes passed: `happy` -> verified; `blacklist_id_match` -> rejected with signed `automated_checks: false`; `consent_declined` -> cancelled; `government_not_found` -> `pending_manual_review`. Mock-bank setup reported success.
- The live HTTP demo passed: admin login, bank creation, one-time API-key creation, reviewer creation, config update to version 2, fake mock record creation, and platform stats read. Key/password/token values were not recorded here or printed.
- Dependency audit against the host lockfile found 76 advisories affecting Pillow 11.3.0; no dependency update was made because the project pins Pillow below 12 and upgrading safely needs compatibility work.
- The active demo database contains fake test records created by the live smoke/demo flows. No volumes were removed.

### Remaining 13A gaps

The full admin/auditor endpoint-by-role matrix and the structured-log PII capture over a complete client flow were not implemented or run. The dependency audit has the Pillow findings above. The rate-limit table and grouped route inventory were added to `docs/operations.md`; the endpoint audience overview was added to README and OpenAPI was regenerated. These remaining gaps mean the `step-13a-admin-config` tag was not created.

## Step 13B final verification addendum - 2026-12-09

This addendum records the Part 13B work and supersedes earlier Step 13 statements that these gates were not implemented. No Step 13B work remains in progress after this report.

### Changes and build evidence

- Build 1 was run after the complete initial code batch. The retention CLI dry-run worked, but its real run exposed a fresh-process SQLAlchemy metadata bug (`NoReferencedTableError` for the `banks` foreign key during audit insertion). I imported the shared `app.db.models` registry from the retention service, reran Ruff, format, mypy and 31 focused tests, then used build 2 to include that fix. Build 2's seven Compose services all started; API, mock bank, PostgreSQL and Redis were healthy and the workers/beat were running. API Alembic current: `b14f22c9d730 (head)`. Compose tests after build 2: **575 passed, 1 warning**, including PostgreSQL integration tests. Total Part 13B compose builds used: **2 of 3**.
- Fresh PostgreSQL migration cycle passed through `b14f22c9d730`: upgrade head, `alembic check` (no operations), downgrade base, upgrade head, `alembic check` (no operations), drop only the temporary migration database. The project database was not used for the cycle.
- Final host quality gates: Ruff passed, format check reported 223 files already formatted, mypy passed (145 source files), and pytest reported **573 passed, 2 skipped**. The two skips are PostgreSQL-only integration tests; Compose ran them and reported 575 passed.

### Live regression smokes against build 2

- Step 11: `happy` -> verified, signed; `blacklist_id_match` -> rejected, signed summary `automated_checks=false`; `consent_declined` -> cancelled; `government_not_found` -> pending manual review. Tipping-off assertion passed in all four.
- Review: `government_not_found` approve -> verified/manual signed decision; reject -> rejected/manual signed `MANUAL_REJECTION`; request-resubmission -> `resubmission_required` with generic `UPLOAD_NEW_ID_IMAGE`. API reported origin `automated` for these government-not-found cases.
- ID origin: `happy --ai-scenario forgery_suspicious --review approve` -> origin `id`, action response `id_verification_in_progress`, final verified, signed `decision_source=manual`; six client responses checked for tipping-off after the action and biometric steps.
- Biometric origin: liveness-suspicious reject -> rejected, signed manual `MANUAL_REJECTION`; ambiguous face resubmission -> `resubmission_required` and only generic `CAPTURE_NEW_SELFIE` to the client.
- Blacklist flip on a pending government-not-found case -> reviewer approval was safely converted to signed rejection with `BLACKLIST_MATCH`. Each review smoke checked tipping-off and cross-bank case access returned 404.
- Mock-bank setup succeeded. README quick start commands were run: mock-bank setup, health request, `docker compose ps`, plain `docker compose down`, then `docker compose up -d`; all succeeded and named volumes were preserved.

### Privacy, backup and load evidence

- Retention CLI dry-run and real run on an expired fake terminal case each reported 1 case erased, 1 blind index dropped and 1 document deleted. Follow-up checked one `retention_erased` audit event, one tombstoned case, a deleted document row and the backing storage file absent. The host retention tests also passed for dry-run/no changes, terminal-only scope, idempotency, audit immutability, signed-decision preservation and bank pull after erasure.
- Backup wrote a PostgreSQL logical dump and encrypted-storage archive to D:. Restore created a temporary database, matched counts (80 banks, 44 cases, 35 decisions, 3,547 audit logs), verified the restored chain (`audit_chain_valid=true`, 3,547 entries) and dropped only its temporary database. Measured restore duration: 4.75 seconds. The four-hour RTO is a target, not a production guarantee.
- Load check ran once with N=10 and mock AI. Total 35.624 seconds; p50 35.533; p95 35.618; failures 10; all three Celery queue lengths were 0 before and after. The under-60-second target did not pass. The script did not retain child failure details, so the cause is unconfirmed. This is not a real-model performance measurement.
- Named storage files and backup dumps are ignored by `.gitignore`/`.dockerignore`; the exercised backup directory was outside the repository on D:.

### Remaining findings and gates

- Host dependency audit after upgrading Pillow to 12.3.0 found 42 Pillow advisories. The audit identifies Pillow 13.0.0 as the fix for all 42; the requested update was limited to latest 12.x, so findings remain. No unrelated dependency was upgraded. Image-hardening and mock-provider image tests passed on Pillow 12.3.0 (182 passed, 1 warning).
- The admin HTTP demo was not rerun after build 2: the API runtime exposes no admin/bootstrap credential variable, and no admin password was available in the task context. I did not reset an account outside the admin API or print a credential.
- No annotated Step 13 tags were created because the load target failed, Pillow advisories remain, and the admin HTTP demo was not run.
- During the first live retention fixture setup, verbose SQL echo printed generated synthetic fixture identifiers and an opaque storage key. It printed no `.env`, password, token, signing material or API key. Subsequent operational commands disabled SQL echo and emitted only aggregate evidence.
- The generated route inventory test passed and printed the six groups (public, client, bank, reviewer, admin, auditor). The 28-endpoint admin/auditor matrix ran every listed endpoint against anonymous, client, bank-key, reviewer, auditor and admin principals. Named coverage includes `test_admin_auditor_route_role_matrix_is_generated_from_inventory`, `test_routes_have_auth_or_explicit_public_allowlist`, `test_security_headers_and_authenticated_cache_policy` and `test_wildcard_cors_is_rejected_outside_development`.
- Full-flow structured-log privacy coverage passed as `test_complete_client_flow_logs_do_not_contain_pii_or_secrets`; it covers session through delivered decision, checks identity/credential/storage patterns, and includes a synthetic leak negative control.
- Pillow image compatibility on 12.3.0: **182 passed, 1 warning** across image magic-byte validation, bomb limits, EXIF removal, animation rejection, JPEG re-encoding, dimension limits and mock-provider image generation.

- Remaining Pillow advisories from the host lockfile audit (package/version: `Pillow 12.3.0`; fixed release reported by the audit: `13.0.0`, which is outside the requested 12.x range): `PYSEC-2026-4327`, `PYSEC-2026-4328`, `PYSEC-2026-4326`, `PYSEC-2026-4339`, `PYSEC-2026-4340`, `PYSEC-2026-4343`, `PYSEC-2026-4334`, `PYSEC-2026-4337`, `PYSEC-2026-4341`, `PYSEC-2026-4330`, `PYSEC-2026-4338`, `PYSEC-2026-4335`, `PYSEC-2026-4336`, `PYSEC-2026-4331`, `PYSEC-2026-4332`, `PYSEC-2026-4329`, `PYSEC-2026-4333`, `PYSEC-2026-4342`, `PYSEC-2026-4363`, `CVE-2026-112895`, `CVE-2026-112400`, `CVE-2026-112897`, `CVE-2026-112395`, `CVE-2026-112404`, `CVE-2026-112899`, `CVE-2026-112900`, `CVE-2026-112893`, `CVE-2026-112891`, `CVE-2026-112390`, `CVE-2026-112401`, `CVE-2026-112391`, `CVE-2026-112894`, `CVE-2026-112406`, `CVE-2026-112399`, `CVE-2026-112892`, `CVE-2026-112393`, `CVE-2026-96638`, `CVE-2026-96640`, `CVE-2026-96778`, `GHSA-78g4-xqwv-q3g8`, `CVE-2026-128067`, `CVE-2026-128066`.
# Step 13D load diagnosis (current-image observation)

- A single current-image N=10 run failed all 10 flows in 38.7 seconds. Nine failed after consent returned HTTP 200; one failed after redeem returned HTTP 200. This was mock-AI test traffic.
- During sampling, one idle-in-transaction backend held the audit-chain advisory lock after an audit insert, one backend waited on that advisory lock, and nine other backends were idle in transaction for more than 50 seconds after verification-session updates. After the run, aged orphan backends were terminated and the idle-in-transaction count returned to zero.
- Confirmed: the advisory lock was transaction-scoped in the observed image and remained held until the caller ended its transaction. Static tracing found automated verification auditing its start event before running the pipeline and committing; ID/selfie upload paths queued work before commit; external retries audited before sleeping.
- Still unconfirmed: which request owned the sampled lock, whether the 9 idle transactions were themselves orphaned during the active run, and whether the API pool was exhausted. Observed pool settings were size 5, overflow 10, timeout 30 seconds; PostgreSQL `max_connections` was 100.
- The mitigation was included in the single 13D rebuild. It eliminated lingering idle-in-transaction sessions after the load run, but the N=10 completion target still failed; see final results below.

## Step 13D final build results

- Build count: **1**. Seven Compose services were running; API, mock bank, Postgres, and Redis were healthy. `alembic current` reported `b14f22c9d730 (head)`.
- Host gates: ruff, format and mypy passed; the masked host runner reported **588 passed, 5 skipped**. Compose tests with `RUN_POSTGRES_INTEGRATION=1` reported **593 passed**, including the five PostgreSQL integration tests.
- Mock-AI load checks: N=1 passed in **3.986 s**. N=2 passed with p50 **7.534 s** and p95 **8.022 s**. N=10 failed **7/10**: 3 verified, 7 returned `AUDIT_LOCK_TIMEOUT`; elapsed **120.057 s**, p50 **29.697 s**, p95 **120.021 s**. One child reached the 120-second harness timeout. Afterward the idle-in-transaction count was **0**. This does not meet the all-flows-under-60-second target and says nothing about real-model performance.
- Step 11 smokes: happy signed delivery/tamper check passed; blacklist ID match returned rejected and the signed payload had `automated_checks=false`; consent declined returned cancelled; government not found returned pending manual review.
- Review smokes: ID-origin forgery approval completed to verified with `decision_source=manual`, signature status verified, cross-bank status 404 and tipping-off check pass. Liveness rejection, face-ambiguous resubmission and blacklist-flip-on-approve did not pass; each returned an unclassified child runtime failure in the harness. These remain failed/unconfirmed gates.
- Admin HTTP demo: throwaway admin login passed and the account was suspended during cleanup. A key was returned once without printing, but the session probe returned HTTP 400 due to redirect configuration. A subsequent bank creation returned HTTP 500; reviewer creation, config version/stale-write checks, mock record, stats, signing-key listing and bounded export were not completed.
- Retention dry-run and real run each reported zero documents deleted, zero cases erased and zero blind indexes dropped.
- Backup/restore passed on D:. Restored counts matched: banks **186**, cases **83**, decisions **71**, audit logs **6,531**; restored audit-chain verification was valid. Only the temporary restore database was dropped.
- Dependency audit: no known vulnerabilities found; the local `smart-ekyc-backend` project was not indexed by PyPI and could not be audited.
- The N=10 run confirms bounded lock failures instead of minutes-long orphaned transactions. The precise backend-to-route owner and whether pool exhaustion contributed remain unconfirmed. No final tag was created because required gates failed.

# Step 13.3 — audit outbox work

Evidence leading to this change: N=10 failed 8/10 on the default pool
(10 API backends observed after the run against a 15-connection limit). Raising
the pool to 30 + 30 still failed 6/10 (p50 25.396 s, p95 31.362 s), refuting
the configured pool ceiling as the sole cause. A deliberately tiny pool
(size 2, overflow 0) also failed one of two requests with HTTP 503. The exact
pool wait path was not conclusively measured. Repeated failures were audit-lock
timeouts, and the chain-head row lock remained transaction-scoped. The
architecture therefore moved toward an audit outbox rather than additional
pool tuning.

Implementation adds atomic outbox enqueue, ordered chain draining, migration,
Celery beat and post-commit nudge, pending/age health and stats fields, a drain
CLI, and PostgreSQL tests for rollback, small-pool concurrent enqueue, chain
validity, crash rollback, and idempotent redrain. Runtime build, migration
cycle, PostgreSQL tests, load results, and smokes are pending verification;
this entry does not claim those gates passed.

## Step 13.3 final build verification

Two compose builds were used. The first outbox image built successfully, but its
N=1 run timed out at 120 seconds. The drain CLI had not imported the full ORM
registry, and the Celery chainer used a fresh asyncio loop per invocation,
which caused `InterfaceError` failures with pooled async connections. The CLI
registry import and persistent worker-loop task runner were corrected in the
second build.

On build 2, Alembic current was `c45a91e8b732 (head)`. The fresh temporary
database cycle passed upgrade, `alembic check`, downgrade, upgrade, and a second
`alembic check`. Host gates: Ruff, format, mypy passed; 589 passed and 5
PostgreSQL-only skips. Container tests with PostgreSQL integration enabled:
594 passed. One deprecation warning remained.

Load results on build 2: N=1 passed 1/1 in 3.56 s; N=2 passed 2/2 (p50
3.592 s, p95 3.613 s); N=10 passed 10/10 (p50 9.965 s, p95 10.290 s). Each
run was followed by a drain (0 additional rows), valid chain verification,
zero pending rows, zero idle-in-transaction sessions, and zero granted
advisory locks. Pending age was zero after each drain; peak age while a load was
in progress was not sampled. This measures mock AI only, not real models.

The admin HTTP demo passed all steps: temporary admin login; bank creation; API
key returned once and verified usable without printing it; reviewer creation;
threshold version 1 to 2 and stale write 409; fake record; stats including
outbox metrics; signing-key list; bounded auditor export; and temporary admin
suspension. Step 11's four smokes passed. Government-origin approve, reject,
and resubmission passed; ID-origin forgery approval reached verified with
manual decision source; liveness reject and face-ambiguous resubmission passed.
Every review smoke had zero-idle/zero-advisory prechecks, cross-bank 404, and
tipping-off assertions. The blacklist-flip approval smoke still failed its
final rejection assertion.

Retention dry-run reported zero changes but emitted an event-loop shutdown
traceback; it is not a pass, and a real retention run was not performed.
Backup/restore on D: passed with the outbox included: business counts and total
audit counts matched, restored chain valid with 9,595 entries, and restored
outbox count 0. Dependency audit reported no known vulnerabilities in locked
dependencies. The final database chain later verified at 9,619 entries, with
zero pending outbox rows and zero idle/advisory locks. Disk and volume readings
are recorded in the execution report; no VHDX was touched.

## Step 13.3 follow-up verification - 2026-12-20

- Fixed retention CLI shutdown: retention execution and `engine.dispose()` now
  run inside the same `asyncio.run()` event loop. Added a regression test that
  asserts both operations use the same loop. The retention test module passed
  (3 tests), including the expired terminal-case dry-run, erase, storage
  deletion, audit, idempotency, and signed-decision preservation test.
- Started Docker Desktop and built the current source. Seven Compose services
  became healthy/running; Alembic reported `c45a91e8b732 (head)`. On this new,
  empty database, the retention CLI dry-run and real run both exited cleanly
  with zero eligible cases, indexes, or documents. Expired-record behavior was
  covered by the retention test above.
- The live `government_not_found --review approve --review-blacklist-flip`
  regression smoke passed. Approval became a signed rejection with
  `BLACKLIST_MATCH`; the mock bank verified the Ed25519 signature, bank pull
  returned `FINAL`, the client tipping-off assertion passed, and cross-bank
  reviewer access returned 404.
- Compose test suite with PostgreSQL integration enabled: **595 passed**, one
  existing Starlette/httpx deprecation warning. Ruff check and format check
  passed for the changed Python files.

## Step 14 closure checks — 2026-12-26

- Verified this session: Alembic reports `c45a91e8b732 (head)` with
  `alembic heads`.
- Verified this session: Ruff check and format check passed; mypy passed for
  `app mock_bank` (152 source files). The masked host suite passed **592** and
  skipped **5** PostgreSQL integration tests, with one deprecation warning.
- Verified this session: the identity/retention subset passed 5 tests; the
  targeted role-matrix and log-privacy subset passed 2 tests. After tightening
  the masked runner to report only summaries, a combined focused subset passed
  11 tests and the full suite passed again with the counts above.
- Verified this session: Docker was unreachable (`docker info` and
  `docker compose ps` could not connect). No container suite, PostgreSQL
  integration run, migration cycle, smoke, load check, retention CLI, backup,
  dependency audit, or volume measurement ran. No Compose build was started.
- Verified this session: `docs/openapi.json` was regenerated from the running
  application schema; the generated file had no diff. The Step 14 handover,
  architecture, traceability, test-report, limitations and demo documents were
  added from repository contracts and recorded evidence.
- Verified this session: the retention CLI loop fix and masked-runner formatting
  fix were committed separately. With Docker unreachable, no tags were created
  and no push was attempted.
# Step 14.1 — live verification session (2026-12-26)

Verified on `ebef193` in this session:

- One Compose build was performed. Seven services started; API, mock bank and
  PostgreSQL reported healthy. Container `alembic current` and `alembic heads`
  both reported `c45a91e8b732`.
- The masked Compose suite with `RUN_POSTGRES_INTEGRATION=1` reported 597
  passed and 1 warning. All five PostgreSQL integration tests ran. A host-side
  attempt with the flag set reported five errors because it was outside the
  integration tests' Compose execution context; it is not the container gate.
- The temporary-database migration cycle passed upgrade, check, downgrade,
  upgrade, check through `c45a91e8b732`.
- Mock-AI load: N=1 p50/p95 3.553/3.553 s; N=2 3.859/3.904 s; N=10
  9.381/10.086 s; each 0 failures and each automated path under 60 s. This says
  nothing about real models. Outbox health sampled 0 pending / 0.0 s age after
  N=2 and N=10; CLI drain reported 0 rows. Peak lag and idle-transaction / lock
  counts were not captured.
- Happy/tamper, blacklist-ID signed rejection (`automated_checks=false`),
  consent-declined and government-not-found smokes passed. Government-origin
  approve/reject/resubmission, ID-origin forgery approval through biometric,
  liveness rejection, face-ambiguous resubmission, and blacklist-flip approval
  smokes passed. Successful review smokes passed their tipping-off assertions;
  blacklist flip also passed signature and cross-bank checks.
- Webhook outage with one transient failure recovered and passed. The
  permanent-failure/requeue smoke failed twice with
  `Outage smoke did not reach a terminal delivery failure.` The retry policy
  remains unverified by that smoke.
- Role-matrix and log-privacy tests passed (2). Retention dry-run completed.
  Backup/restore passed: restored counts matched (39 banks, 29 cases, 29
  decisions, 2,205 audit rows, 0 outbox rows), restored chain valid, temporary
  restore database removed. Runtime Pillow was 13.0.0.
- Admin HTTP demo and dependency audit were NOT RUN. `pip-audit` is absent and
  installed `uv` does not match the repository's required version. Idle
  transaction/advisory lock counts and peak outbox age were NOT RUN.
- Disk free at start: C: 50,721,837,056 bytes; D: 185,509,400,576 bytes. At
  end: C: 50,735,865,856 bytes; D: 183,791,030,272 bytes. One Compose build.
  Volumes before/after: document storage 7.675 kB / 259.1 kB; mock bank
  40.96 kB / 61.44 kB; PostgreSQL 68.15 MB / 71.15 MB; Redis 723.8 kB /
  12.99 MB.

No final tags are eligible because not every live gate passed. No tag or push
has been made as of this record.


# Step 15 — final closure session (2026-12-28)

Verified on `a44ab1f` in this session:

- One Compose build (the first in this session; 0 before). Seven services
  started; API, mock bank and PostgreSQL healthy.
- `alembic current` and `alembic heads` both reported
  `c45a91e8b732 (head)`.
- Masked Compose suite with `RUN_POSTGRES_INTEGRATION=1`: 604 passed,
  1 warning in 137.04 s; five PostgreSQL integration tests ran.
- Temporary-database migration cycle passed upgrade, check, downgrade,
  upgrade, check.
- Pre-smoke DB checks: idle-in-transaction 0, granted advisory locks 0;
  audit drain CLI `{"drained": 0}`; outbox pending 0.
- Mock bank setup output `{"db_path": "/var/lib/mock-bank/mock_bank.sqlite3",
  "status": "ready"}`; `backend/.env` key names now match
  `backend/.env.example`; a git-ignored backup copy was kept; only the
  mock_bank service was recreated.
- Mock bank launch tests (6) passed: `POST /applications` returns 201
  with a masked `verification_url`; the single-use token redeems once
  (200) and then fails (409).
- Smokes passed: happy; blacklist ID match (signed
  `automated_checks=false`, reason `BLACKLIST_MATCH`); consent_declined
  (cancelled, `CONSENT_DECLINED`); government_not_found (pending
  manual review, `GOV_RECORD_NOT_FOUND`); happy with `--tamper-check`
  (401 `SIGNATURE_INVALID`, stored outcome unchanged); government-origin
  approve (signed `decision_source=manual`, outcome verified); reject
  (signed `MANUAL_REJECTION`); request-resubmission (generic
  `UPLOAD_NEW_ID_IMAGE` client action); ID-origin forgery approval
  through biometric to verified with `decision_source=manual`; liveness
  reject (signed `MANUAL_REJECTION`); face-ambiguous resubmission (generic
  `CAPTURE_NEW_SELFIE` client action); blacklist flip on approve (signed
  `BLACKLIST_MATCH` rejection). Every successful review smoke also
  passed cross-bank 404 and tipping-off assertions.
- The `--webhook-down 2` retry-then-success smoke passed: `delivery_attempts`
  was 3 (two injected 503 failures then success), the mock bank decision
  verified and its signature verified.
- The long `--webhook-down 8` run with a runtime-only tiny backoff/scan
  override did not reach a terminal delivery failure in this session.
- Load checks (mock AI only): n=1 1 flow, p50/p95 4.182/4.182 s, 0
  failures; n=2 p50 4.234/p95 4.237 s, 0 failures; n=10 p50 13.654/p95
  14.374 s, 0 failures; each automated path under 60 s.
- After each load: drain CLI 0 rows; health 0 pending / 0.0 s oldest
  age; chain verification valid (14128 entries checked); idle-in-
  transaction 0; granted advisory locks 0.
- Role-matrix and log-privacy tests passed (2). Retention CLI dry-run
  reported 0 documents, 0 cases, 0 blind indexes.
- Admin HTTP demo passed this session (throwaway admin created with a
  password passed only via the exec environment, login, bank and API
  key creation with the raw key not printed, bank_reviewer creation,
  scoring config version update 1 -> 2 followed by a stale-version 409,
  fake mock record, admin stats including outbox metrics, signing-key
  list, bounded auditor export, and suspension of the throwaway admin).
- Not run: the explicit START_BIOMETRIC contract live print.
- Backup/restore passed (row counts matched; restored audit chain valid;
  elapsed 5.76 s).
- Disk free at build time: C: 50,304,585,728 bytes; D: 171,082,366,976
  bytes. Builds used: 1.
- Disk free at end: C: 50,290,368,512 bytes; D: 169,606,537,216 bytes.

## Step 15.3 — permanent outage root cause, fix and final tags (2026-12-30)

Verified on `main` in the `D:\temp\opencode\smart-kyc-main` worktree:

- Root cause of the three stalled long-outage runs was a real bug, not a
  harness limitation. `deliver_one` in `app/modules/delivery/service.py`
  and `requeue` in `app/modules/delivery/cli.py` committed the
  tenant-scoped `DecisionDelivery` row outside `platform_scope()`. On
  PostgreSQL the audit outbox defers its flush until commit, so the tenant
  write guard raised `MissingTenantContextError` during commit and rolled
  back every delivery attempt; rows stayed `processing` with `attempts=0`.
  Reproduced directly with `claim_and_deliver_due()` inside the API
  container (`MissingTenantContextError` at `app/db/tenancy.py:136`).
- Beat scheduled and worker executed `deliver_due_decisions` every 1 s
  with the runtime override; the mock bank's `failures_remaining` counter
  was armed (8). All three containers (api, worker, beat) reported the
  same valid delivery settings (`0.1 / 0.5 / 1.0 / 8`).
- Fix (one build): wrap commit in `platform_scope()` in `deliver_one` and
  `requeue`, register all ORM models in the standalone CLI
  (`import app.main`), fix `smoke_flow.py` requeue call to pass
  `api_key=raw_key`, and add regression test
  `test_deliver_one_commits_inside_platform_scope_with_deferred_audit_flush`.
- Live permanent outage PASS with the tiny backoff/scan runtime override:
  `python -m scripts.smoke_flow happy --via-mock-bank --webhook-down 8
  --requeue-failed` reported `delivery_status_before_requeue:
  permanent_failure`, `delivery_attempts: 9`, `delivery_requeue_status:
  sent`, `pull_final.state: FINAL`, `signature_verified: true`.
- Exhaustion tests with `RUN_POSTGRES_INTEGRATION=1`: 4 named tests passed
  (including `test_exhausted_transient_delivery_becomes_requeueable_permanent_failure`
  and the new regression test); full Step 11 file 44 passed, 1 warning.
- Standalone CLI check on a fresh exhausted delivery row (8 attempts,
  503 / CALLBACK_FAILED): `GET /bank/sessions/{id}/decision` returned HTTP
  200 with `state: FINAL`, stored signature match, and
  `python -m app.modules.delivery.cli requeue --decision-id <id>` returned
  `status=sent`.
- Normal settings restored (base 2.0 / max 300.0 / scan 30.0,
  `DELIVERY_MAX_ATTEMPTS=8`), api/worker/beat recreated without override;
  7 services up, `GET /health` ok, `audit_outbox_pending=0`.
- START_BIOMETRIC live print: covered by the web live run, pending.
- Disk free at start: C: 49,115,353,088 bytes; D: 166,914,670,592 bytes.
  End: C: 49,055,006,720 bytes; D: 166,861,238,272 bytes. Builds used: 1.

## Step 16 - mock bank live demo config and background scope fixes (2026-01-02)

Verified on `main` in `D:\temp\opencode\smart-kyc-main`:

- Configured mock bank for headerless live web demos: `.env.example` documents
  `MOCK_BANK_PLATFORM_API_KEY` (set locally only), `MOCK_BANK_CLIENT_WEB_URL=http://localhost:3000`,
  and `MOCK_BANK_RETURN_URL=http://localhost:3000/return`; `mock_bank/README.md` and
  `docs/demo-script.md` updated. Added idempotent `scripts/setup_mock_bank_demo.py` to
  provision/rotate the demo bank row and write raw key to a local file (key not printed).
  Local `.env` updated and only `mock_bank` recreated.
- Live proofs (this session): headerless `POST /applications` -> 201 with localhost
  `verification_url`; launch token redeem 200 then replay 409 `SESSION_CONSUMED`; declined
  consent redirected to `http://localhost:3000/return?session_id=...&outcome=cancelled`; mock
  bank signed CANCELLED decision `signature_verified: true` (`kid=sk-dev-compose`);
  `smoke_flow.py happy --via-mock-bank` PASS.
- Background audit/fixes (real PostgreSQL bugs): `_create_delivery` reuses existing stable
  delivery row on signature retry (prevents duplicate PK); `_expire_sessions` and orphan-cleanup
  task commits wrapped in `platform_scope()`; review backfill CLI final commit wrapped in
  `platform_scope()`. Added `tests/test_step16_postgres_integration.py` (5 tests) covering
  signature-retry reuse, expire/orphan cleanup scope + outbox drain, backfill CLI scope, real
  non-dry-run retention, and stuck-case redispatch.
- Gates (this session): `ruff check .` PASS; `ruff format --check .` PASS (228 files);
  `mypy app mock_bank` PASS (152 source files); container `scripts.run_tests` with
  `RUN_POSTGRES_INTEGRATION=1` PASS (`610 passed, 1 warning in 172.80s (0:02:52)`, masked runner).
  Host suite not runnable on this host (Python lacks pytest). Alembic current == heads
  (`c45a91e8b732`). DB: idle-in-transaction 0, granted advisory locks 0, audit_outbox pending 0.
  Docker: 7 services up (api/mock_bank healthy). `docker compose ls` shows one project
  (`smart-ekyc`) listing two config files (worktree and D:\projects\smart-kyc backend compose).
- Builds used in Step 16: 1 (image rebuild after proven bug fixes). No `down -v`, no volume
  prune/rm, no force push, no tags moved before push step.

