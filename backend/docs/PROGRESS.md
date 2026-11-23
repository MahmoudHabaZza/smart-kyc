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
