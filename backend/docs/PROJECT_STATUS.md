# Smart e-KYC Platform — Backend Status

Status checked 2026-12-26. Every statement below is labelled with the evidence
scope used for it.

## Current-session verification

- **Verified on `a44ab1f` in this session:** the masked Compose suite
  reported 604 passed and 1 warning with
  `RUN_POSTGRES_INTEGRATION=1`; all five PostgreSQL integration tests ran.
- **Documented earlier:** host suite 592 passed, 5 skipped; Ruff, format
  and mypy passed on Step 14 host code.
- **Verified on `a44ab1f` in this session:** current migration is
  `c45a91e8b732`; fresh-database upgrade/check/downgrade/upgrade/check passed.
- **Verified on `a44ab1f` in this session:** N=1/N=2/N=10 mock-AI runs
  had 0 failures (n=1 p50/p95 4.182/4.182 s; n=2 p50 4.234/p95 4.237 s;
  n=10 p50 13.654/p95 14.374 s) and each automated path under 60 s.
- **Verified on `a44ab1f` in this session:** role-matrix and log-privacy
  tests (2) and retention CLI dry-run (0 documents, 0 cases, 0 blind
  indexes) passed; after each load the drain CLI reported 0 rows, the
  audit chain verified (14128 entries checked), idle-in-transaction count
  was 0 and granted advisory locks were 0.
- **Verified on `a44ab1f` in this session:** seven Compose services were
  up; API, mock bank and PostgreSQL reported healthy.
- **Verified on `a44ab1f` in this session:** backup/restore passed
  (row counts matched: banks=114 cases=78 decisions=77 audit_logs=18267
  audit_outbox=0; restored audit chain valid; elapsed 5.76 s).
- **Verified on `a44ab1f` in this session:** the `--webhook-down 2`
  retry-then-success smoke passed with 3 delivery attempts (two
  injected 503 failures then success), the mock bank decision verified
  and its signature verified.
- **Verified on `701f66a` in this session:** complete admin HTTP demo
  (throwaway admin created with a password passed only via the exec
  environment, login, bank and API key creation with the raw key not
  printed, bank_reviewer creation, scoring config version update 1 -> 2
  followed by a stale-version 409, fake mock record, admin stats including
  outbox metrics, signing-key list, bounded auditor export, and
  suspension of the throwaway admin).
- **Verified in the Step 15.3 session (this branch lineage):** the long
  webhook permanent outage passed after fixing the tenant-scope commit
  boundary in `deliver_one` and `delivery.cli.requeue` and the smoke
  requeue call's `api_key`. With a runtime-only tiny backoff/scan override
  on api/worker/beat, `--webhook-down 8 --requeue-failed` reported
  `permanent_failure` after 8 attempts (503 / CALLBACK_FAILED), signed
  FINAL pull with `signature_verified: true`, and requeue `sent`
  (9 delivery attempts total). Standalone CLI requeue on a fresh
  exhausted row returned `status=sent` and signed FINAL pull returned
  HTTP 200 with stored-signature match. Exhaustion tests
  `test_exhausted_transient_delivery_becomes_requeueable_permanent_failure`
  and `test_deliver_one_commits_inside_platform_scope_with_deferred_audit_flush`
  passed with `RUN_POSTGRES_INTEGRATION=1` (4 named tests, 1 warning;
  full Step 11 file 44 passed, 1 warning). Normal delivery settings were
  restored and the 7-service stack is healthy (`GET /health` ok,
  `audit_outbox_pending=0`).
- START_BIOMETRIC live print: covered by the web live run, pending.
- **Verified in the Step 15.2 session:** `step-13a-admin-config` tagged
  on `9b9d873` and pushed; main pushed to `ecd7c00`.

## Implemented backend scope

- **Documented earlier:** Steps 1–3 provide FastAPI setup, tenant-scoped
  persistence, encryption primitives, authentication/RBAC, and the HMAC audit
  chain. See the step records and test names in `docs/PROGRESS.md`.
- **Documented earlier:** Steps 4–8 implement bank sessions, consent, personal
  information, encrypted ID/selfie uploads, ID verification and mock biometric
  stages. Client progress is returned by `GET /client/session`.
- **Documented earlier:** Steps 9–10 implement deterministic mock government
  and blacklist checks plus bank-configured scoring and decision handoff.
- **Documented earlier:** Steps 11–12 implement Ed25519 decisions, bank pull
  and callback delivery, an independent development mock bank, and tenant-bound
  reviewer queues/actions/history.
- **Documented earlier:** Step 13 implements admin/auditor controls, privacy
  retention/recovery tools, and the transactional audit outbox. The outbox is
  included in migration `c45a91e8b732`; the migration head was independently
  confirmed with `alembic heads` this session.
- **Documented earlier:** AI, government and blacklist providers are mocks;
  there is no frontend in this repository and no real-model accuracy evidence.

## Historical live evidence (not re-run this session)

- **Documented earlier:** `docs/PROGRESS.md` records the 2026-12-20 Compose
  suite at 595 passed, PostgreSQL integration enabled, and the retention and
  blacklist-flip follow-up smokes passing.
- **Documented earlier:** Step 13.3 records a fresh-database migration cycle
  through `c45a91e8b732`, then N=1/N=2/N=10 mock-AI load runs. The N=10 run
  completed with zero failures; see the exact p50/p95 values in `PROGRESS.md`.
- **Documented earlier:** Step 13D records earlier N=10 failures and an
  incomplete admin demo. Those failures were followed by later documented
  passing outbox/admin runs; none was re-run here.
- **Documented earlier:** backup/restore and locked-dependency audit passed in
  the Step 13.3 build record. The four-hour recovery objective remains a target,
  not a measured production guarantee.

## Remaining limits

- **Documented earlier:** production AI, government registry and blacklist
  connections are not implemented; real accuracy is not measurable with mocks.
- **Verified on `ebef193` in this session:** the Compose stack was available;
  live health and migration state are recorded above.
- **Documented earlier:** no applicant/reviewer UI or production deployment is
  included. The audit outbox has a pre-chain database trust window, and the
  recorded load run did not sample peak pending age.
- **Historical (`ebef193`):** migration, load and backup/restore passed; that
  earlier long-outage run failed before the Step 15.3 tenant-scope commit fix
  and is superseded by the verified result above.

## Handover documents

- **Documented earlier:** `docs/frontend-guide.md` describes the client API and
  applicant screens.
- **Documented earlier:** `docs/ARCHITECTURE.md`, `docs/TRACEABILITY.md`,
  `docs/TEST_REPORT.md`, `docs/LIMITATIONS.md`, and `docs/demo-script.md` are
  the Step 14 architecture, requirement, verification, limitation, and demo
  references. Treat each evidence label in those documents as authoritative.


## Step 16 addendum (2026-01-02)

- Mock bank headerless live-demo config is documented and scripted (`scripts/setup_mock_bank_demo.py`); local `.env` was configured and only `mock_bank` recreated.
- Live proofs passed: headerless application create, one-time launch redeem + replay 409, declined-consent localhost return redirect, signed CANCELLED decision verified by mock bank, and happy mock-bank smoke.
- Real background-scope bugs fixed with PostgreSQL regressions: signature-retry delivery reuse, session-expiry/orphan-cleanup platform-scope commits, review backfill CLI platform-scope commit.
- Gates PASS this session: ruff, ruff format, mypy, container suite+Postgres integration (610 passed, 1 warning), alembic head match, DB locks/outbox clean, 7 services healthy.
- Host pytest suite not runnable on this machine (pytest not installed). `backend-v1.0.1` created for application-code fixes (see tags).


## Step 16 status (2026-01-02)

- Mock bank headerless live-demo config is in place (`local-web-demo` bank row,
  localhost:3000 return allow-list, mock bank callback, idempotent setup script). Live proofs
  passed: headerless `POST /applications` 201, single-use launch redeem 200 then 409, declined
  consent redirect to localhost:3000/return with cancelled outcome, signed CANCELLED decision
  verified by mock bank, and happy mock-bank smoke.
- Background audit/fixes: signature retry reuses an existing delivery row; expired-session and
  orphan-cleanup task commits run inside `platform_scope()`; review backfill CLI commit runs
  inside `platform_scope()`. PostgreSQL regressions added and passed (5 tests).
- Gates (this session): ruff/mypy/format PASS; container suite with `RUN_POSTGRES_INTEGRATION=1`
  PASS (`610 passed, 1 warning`); alembic current==heads `c45a91e8b732`; DB checks 0/0/0.
- Host pytest suite not runnable on this machine (host Python lacks pytest).
