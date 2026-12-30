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
- **Not run this session:** the explicit START_BIOMETRIC contract live
  print; the long webhook permanent outage.
- **Not run this session:** no tag or push has been made yet.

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
- **Verified on `ebef193` in this session:** migration, load and backup/restore
  passed; the permanent delivery requeue smoke failed and admin HTTP demo was
  not run.

## Handover documents

- **Documented earlier:** `docs/frontend-guide.md` describes the client API and
  applicant screens.
- **Documented earlier:** `docs/ARCHITECTURE.md`, `docs/TRACEABILITY.md`,
  `docs/TEST_REPORT.md`, `docs/LIMITATIONS.md`, and `docs/demo-script.md` are
  the Step 14 architecture, requirement, verification, limitation, and demo
  references. Treat each evidence label in those documents as authoritative.
