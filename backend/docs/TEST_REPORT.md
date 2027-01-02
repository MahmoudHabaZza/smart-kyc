# Backend test and verification report

## Current-session evidence — Step 15 (2026-12-28)

Verified on `a44ab1f` in this session:

- Pre-push checks passed: `git check-ignore -v backend/.env` matched
  `backend/.gitignore:22:.env`; no `.env*` file is tracked except
  `backend/.env.example`; no PEM private-key headers or real-looking key
  material appear in tracked files outside documented dev-only
  placeholders.
- Backup branch `backup/backend-main` was pushed (never force).
- One Compose build was used (0 before). Seven services started; API,
  mock bank and PostgreSQL healthy. `alembic current` and `alembic heads`
  both reported `c45a91e8b732 (head)`.
- The masked Compose suite with `RUN_POSTGRES_INTEGRATION=1` reported
  **604 passed, 1 warning** in 137.04 s; all five PostgreSQL integration
  tests ran and passed.
- The temporary-database migration cycle passed upgrade, check,
  downgrade, upgrade, check through `c45a91e8b732`.
- Pre-smoke DB checks: idle-in-transaction sessions 0, granted advisory
  locks 0; audit drain CLI reported `{"drained": 0}`; outbox pending 0.
- Mock bank setup ran inside the api container
  (`{"db_path": "/var/lib/mock-bank/mock_bank.sqlite3", "status": "ready"}`);
  `backend/.env` key names now match `backend/.env.example`; a git-ignored
  backup copy was kept; only the mock_bank service was recreated.
- `tests/test_step14_2_mock_bank_launch.py` passed (6 tests), proving
  `POST /applications` returns 201 with a masked `verification_url`,
  the single-use launch token redeems once (200) and then fails (409).
- Smokes passed: happy; blacklist ID match (signed `automated_checks:false`,
  reason `BLACKLIST_MATCH`); consent_declined (cancelled,
  `CONSENT_DECLINED`); government_not_found (pending_manual_review,
  `GOV_RECORD_NOT_FOUND`); happy with `--tamper-check` (401
  `SIGNATURE_INVALID`, stored outcome unchanged); government-origin
  approve (signed `decision_source=manual`, outcome verified); reject
  (signed `MANUAL_REJECTION`); request-resubmission (generic
  `UPLOAD_NEW_ID_IMAGE` client action); ID-origin forgery approval
  through biometric to verified with `decision_source=manual`; liveness
  reject (signed `MANUAL_REJECTION`); face-ambiguous resubmission (generic
  `CAPTURE_NEW_SELFIE` client action); blacklist flip on approve (signed
  `BLACKLIST_MATCH` rejection). Each review smoke also passed cross-bank
  404 and tipping-off assertions.
- The `--webhook-down 2` retry-then-success smoke passed: `delivery_attempts`
  was 3 (two injected 503 failures, then success), the mock bank decision
  verified and its signature verified.
- The long outage (`--webhook-down 8 --requeue-failed`) passed after the
  Step 15.3 fix: delivery reached `permanent_failure` after 8 attempts
  (503 / CALLBACK_FAILED), the signed FINAL decision was still pullable,
  and requeue returned `sent` (total 9 delivery attempts). Root cause of
  the earlier stall: `deliver_one` and `delivery.cli.requeue` committed
  the tenant-scoped delivery row outside `platform_scope()`; on PostgreSQL
  the audit outbox deferred its flush until commit, where the tenant write
  guard raised `MissingTenantContextError` and rolled back every attempt.
  A `smoke_flow.py` requeue-path call also omitted `api_key=raw_key`.
- Load checks (mock AI only): n=1 1 flow, p50/p95 4.182/4.182 s, 0
  failures; n=2 p50 4.234 / p95 4.237 s, 0 failures; n=10 p50 13.654 /
  p95 14.374 s, 0 failures; each automated path under 60 s
  (`target_under_60_seconds_met: true`).
- After each load: audit drain CLI reported 0 rows; outbox pending 0;
  chain verification valid (14128 entries checked); idle-in-transaction
  count 0; granted advisory locks 0.
- Role-matrix and log-privacy tests passed (2).
- Retention CLI dry-run reported 0 documents, 0 cases, 0 blind indexes.
- Admin HTTP demo passed this session (throwaway admin created with a
  password passed only via the exec environment, login, bank and API
  key creation with the raw key not printed, bank_reviewer creation,
  scoring config version update 1 -> 2 followed by a stale-version 409,
  fake mock record, admin stats including outbox metrics, signing-key
  list, bounded auditor export, and suspension of the throwaway admin).
- START_BIOMETRIC live print: covered by the web live run, pending (the
  contract is asserted in `tests/test_review.py` and exercised by the happy
  smoke after the ID pass).
- Backup/restore passed (see verification matrix).
- Dependency audit: a temporary venv on D: installed `pip-audit` 2.10.1
  and audited the `uv.lock` set with `uvloop` excluded (uvloop 0.23.0
  cannot build on Windows). One known vulnerability: pillow 13.0.0
  (CVE-2026-137940 / GHSA-rr9w-vmjp-9cg9; no fixed version published on
  PyPI). Full-set resolution was impossible because of uvloop.
- Step 15.3 disk free at start: C: 49,115,353,088 bytes; D: 166,914,670,592
  bytes. End: C: 49,055,006,720 bytes; D: 166,861,238,272 bytes. One build
  used for the proven delivery-commit bug.

## Historical test-count record

Counts below are copied from dated records in `docs/PROGRESS.md`; they are not
all current-session reruns.

| Step | Recorded suite evidence |
| --- | --- |
| 1 | 5 passed |
| 2 | 43 passed |
| 3 | 67 passed |
| 4 | 109 passed |
| 5 / 5.1 | 172 passed; then 186 passed |
| 6 / housekeeping | 291 passed; separate snapshots list 303 and 291 |
| 7 | 323 passed |
| 8 | 393 passed |
| 9 / 9.1 | 437 passed; then 442 passed |
| 10 | 455 passed |
| 11A / 11B | 498 passed; then 524 passed |
| 12 | 560 passed with PostgreSQL tests enabled in recorded Compose run |
| 13D | Host 588 passed, 5 skipped; Compose 593 passed |
| 13.3 build 2 | Host 589 passed, 5 skipped; Compose 594 passed |
| 13.3 follow-up (2026-12-20) | Compose 595 passed |
| Step 14 host run | 590 passed, 5 skipped before the two identity tests were added; identity + retention subset 5 passed |

## Verification matrix

| Gate | Status | Evidence and source |
| --- | --- | --- |
| Host full suite | NOT RUN (host Python lacks pytest) | Step 16 session: host `python -m scripts.run_tests -q` failed with `ModuleNotFoundError: No module named 'pytest'`; container suite used as evidence. |
| Ruff check | PASS | Step 16 session (`b314ed0`..`77be732`): `ruff check .` all checks passed in `api`. |
| Ruff format check | PASS | Step 16 session: `ruff format --check .` reported 228 files already formatted in `api`. |
| Mypy `app mock_bank` | PASS | Step 16 session: no issues in 152 source files in `api`. |
| Alembic head | PASS | Step 16 session: `alembic current` == `alembic heads` == `c45a91e8b732`. |
| Container suite + PostgreSQL integration | PASS | Step 16 session (`77be732`): 610 passed, 1 warning via masked runner in `api` with `RUN_POSTGRES_INTEGRATION=1`; includes 5 new Step 16 PostgreSQL regressions. |
| Fresh database migration cycle | PASS | Verified on `a44ab1f` in this session: temporary database upgraded, checked, downgraded, upgraded, checked through `c45a91e8b732`. |
| Step 11 smokes | PASS | Verified on `a44ab1f` in this session: happy, blacklist ID match (signed `automated_checks=false`), consent decline and government-not-found all passed. |
| Review smokes | PASS | Verified on `a44ab1f` in this session: government approve (signed `decision_source=manual`, outcome verified), reject (signed `MANUAL_REJECTION`, outcome rejected), request-resubmission (generic `UPLOAD_NEW_ID_IMAGE` client action), ID-origin forgery approval through biometric to verified (`decision_source=manual`), liveness reject (signed `MANUAL_REJECTION`, outcome rejected), face-ambiguous resubmission (generic `CAPTURE_NEW_SELFIE` client action), and blacklist flip on approve (signed `BLACKLIST_MATCH`, outcome rejected); cross-bank 404 and tipping-off pass in every successful review flow. |
| Webhook outage (retry-then-success) | PASS | Verified in this session: `--webhook-down 2` smoke reported `delivery_attempts: 3` (two injected 503 failures then success), mock decision verified with signature verified. |
| Webhook permanent outage | PASS | Verified on the Step 15.3 fix with a runtime-only tiny backoff/scan override: `--webhook-down 8 --requeue-failed` reported `delivery_status_before_requeue: permanent_failure`, `delivery_attempts: 9`, `delivery_requeue_status: sent`, `pull_final.state: FINAL`, `signature_verified: true`; standalone `python -m app.modules.delivery.cli requeue` on a fresh exhausted row returned `status=sent`, and the signed FINAL pull returned HTTP 200 with stored-signature match. Exhaustion tests `test_exhausted_transient_delivery_becomes_requeueable_permanent_failure` and `test_deliver_one_commits_inside_platform_scope_with_deferred_audit_flush` passed (4 named tests, 1 warning; full Step 11 file 44 passed, 1 warning) with `RUN_POSTGRES_INTEGRATION=1`. |
| Admin HTTP demo | PASS | Verified in this session: throwaway admin bootstrap (password passed only via the exec env), login, bank + API key creation (raw key not printed; key list works via the returned key), bank_reviewer creation, scoring config version update 1 -> 2 followed by stale-version 409, fake mock record, admin stats including outbox metrics, signing-key list (kid/status only), bounded auditor export (limit=3), and suspension of the throwaway admin (login then 401). |
| Role matrix and log privacy | PASS | Verified on `a44ab1f` in this session: two named tests passed through the masked container runner. |
| Retention | PASS (dry-run only) | Verified on `a44ab1f` in this session: retention CLI dry-run completed; output reported 0 documents deleted, 0 cases erased and 0 blind indexes dropped. |
| Backup/restore | PASS | Verified in this session: repo `backup_restore.ps1 verify` restored row counts banks=114 cases=78 decisions=77 audit_logs=18267 audit_outbox=0, restored audit chain valid (entries matched), elapsed 5.76 s; temporary database dropped. |
| Dependency audit | PARTIAL | Temporary venv on D: installed `pip-audit` 2.10.1; audited the `uv.lock` set with `uvloop` excluded (uvloop 0.23.0 cannot build on Windows). One known vulnerability: pillow 13.0.0 (CVE-2026-137940 / GHSA-rr9w-vmjp-9cg9; no fixed version on PyPI). |
| Pillow | PASS (version inspection) | Verified on `ebef193`: runtime version `13.0.0`; this is not a dependency audit. |
| Outbox drain / lag | PASS | Verified on `a44ab1f` in this session: each load run was followed by a drain CLI result of 0 rows, health reported 0 pending / 0.0 s oldest age, and the chain verified (14128 entries checked). Peak lag during each run was not sampled. |
| Idle-in-transaction / advisory locks | PASS | Verified on `a44ab1f` in this session: idle-in-transaction count 0 and granted advisory locks 0 after the load checks. |

## Mock-AI load results

Historical Step 13.3 build 2 records: N=1 passed in 3.56 s; N=2 passed with
p50 3.592 s / p95 3.613 s; N=10 passed 10/10 with p50 9.965 s / p95 10.290 s.
The recorded load was mock AI only. The post-run drain had zero pending rows
and the chain verified; peak outbox age during the run was not sampled.

Earlier Step 13D recorded N=10 with 3 verified and 7 `AUDIT_LOCK_TIMEOUT`
failures, elapsed 120.057 s, p50 29.697 s, p95 120.021 s. Pool 30+30 still
failed 6/10, so the configured pool ceiling alone was not the explanation.
Exact request ownership and any pool contribution remained unconfirmed.

Verified on `ebef193` in this session, mock AI only: N=1 p50/p95 3.553/3.553
seconds, 0 failures; N=2 3.859/3.904 seconds, 0 failures; N=10 9.381/10.086
seconds, 0 failures. Each automated run reported under 60 seconds. Outbox health
sampling reported zero pending and 0.0 seconds oldest age after the N=2 and
N=10 runs; the drain CLI reported zero rows. No peak-lag or lock-count sample
was captured. These numbers say nothing about real models.

## What tests cannot show

Mocks cannot measure requested OCR, face, liveness or forgery accuracy, nor real
model latency. Host tests do not verify PostgreSQL triggers, live Celery
delivery, container health, restore time, HTTPS deployment or availability.
See `docs/LIMITATIONS.md`.
