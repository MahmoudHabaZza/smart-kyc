# Smart e-KYC Platform — Backend Status

Status checked 2026-12-26. Every statement below is labelled with the evidence
scope used for it.

## Current-session verification

- **Verified this session:** masked host suite: 590 passed, 5 PostgreSQL-only
  tests skipped, 1 deprecation warning.
- **Verified this session:** `ruff check .`, `ruff format --check .`, and
  `mypy app mock_bank` pass after the Step 14 runner-format fix; mypy checked
  152 source files. These are host checks, not container checks.
- **Verified this session:** `alembic heads` reports `c45a91e8b732 (head)`.
- **Verified this session:** `docker info` and `docker compose ps` could not
  connect to the Docker daemon. No container, migration, smoke, load, backup,
  dependency-audit, or volume-size live gate was run in this session.
- **Verified this session:** the repository has five uncommitted documentation
  edits at the time this status was written; see `git status` for exact names.
- **Verified this session:** current code contains the retention CLI same-loop
  disposal fix, and the masked host suite includes its regression tests.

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
- **Verified this session:** live PostgreSQL and Compose state could not be
  checked because Docker was unavailable.
- **Documented earlier:** no applicant/reviewer UI or production deployment is
  included. The audit outbox has a pre-chain database trust window, and the
  recorded load run did not sample peak pending age.
- **Verified this session:** the host PostgreSQL integration tests remain
  skipped; current live migration, load and backup/restore state is unknown.

## Handover documents

- **Documented earlier:** `docs/frontend-guide.md` describes the client API and
  applicant screens.
- **Documented earlier:** `docs/ARCHITECTURE.md`, `docs/TRACEABILITY.md`,
  `docs/TEST_REPORT.md`, `docs/LIMITATIONS.md`, and `docs/demo-script.md` are
  the Step 14 architecture, requirement, verification, limitation, and demo
  references. Treat each evidence label in those documents as authoritative.
