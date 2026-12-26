# Smart e-KYC Platform — Backend Status

Status checked 2026-12-26. Every statement below is labelled with the evidence
scope used for it.

## Current-session verification

- **Verified on `ebef193` in this session:** the masked Compose suite reported
  597 passed and 1 warning, including all five PostgreSQL integration tests.
- **Documented earlier:** host suite 592 passed, 5 skipped; Ruff, format and
  mypy passed on Step 14 host code.
- **Verified on `ebef193` in this session:** current migration is
  `c45a91e8b732`; fresh-database upgrade/check/downgrade/upgrade/check passed.
- **Verified on `ebef193` in this session:** N=1/2/10 mock-AI runs had 0
  failures and p95 values 3.553/3.904/10.086 seconds.
- **Verified on `ebef193` in this session:** backup/restore passed and the
  restored audit chain was valid (2,205 entries, 0 outbox rows). Role-matrix
  and log-privacy tests and retention dry-run passed.
- **Verified on `ebef193` in this session:** seven Compose services were up;
  API, mock bank and PostgreSQL reported healthy. The webhook permanent-failure
  / requeue smoke failed twice to reach terminal failure.
- **Not run this session:** complete admin HTTP demo, dependency audit, idle
  transaction/advisory lock counts, and peak outbox lag sampling.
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
