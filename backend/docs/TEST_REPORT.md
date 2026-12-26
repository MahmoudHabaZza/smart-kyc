# Backend test and verification report

## Current-session host evidence

The required masked runner is `python -m scripts.run_tests`. The final host run
reported **592 passed, 5 skipped, 1 warning**. The five skips are PostgreSQL
integration tests requiring `RUN_POSTGRES_INTEGRATION=1`. The synthetic-identity
and retention subset reported **5 passed**; the focused role-matrix and
log-privacy subset reported **2 passed**. The combined runner, identity,
retention, role-matrix and log-privacy subset reported **11 passed**. Ruff
check, format, and mypy passed after the runner output fix; mypy checked 152
source files and Ruff reported 240 Python files already formatted.

`alembic heads` reported `c45a91e8b732 (head)` in this session. `docker info`
and `docker compose ps` could not connect to the daemon, so current-session
container/live gates are **NOT RUN**.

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
| Host full suite | PASS | This session: 592 passed, 5 skipped; masked runner. |
| Ruff check | PASS | This session: all checks passed after formatting the runner. |
| Ruff format check | PASS | This session: 240 files already formatted. |
| Mypy `app mock_bank` | PASS | This session: no issues in 152 source files. |
| Alembic head | PASS | This session: `c45a91e8b732 (head)` from `alembic heads`. |
| Container suite | NOT RUN | Docker daemon unavailable; latest earlier recorded suite 595 passed. |
| PostgreSQL integration | NOT RUN | Five tests skipped on host; earlier Compose evidence is in PROGRESS. |
| Fresh database migration cycle | NOT RUN | Historical Step 13.3 record says upgrade/check/downgrade/upgrade/check passed at `c45a91e8b732`. |
| Step 11 smokes | NOT RUN | Historical Step 13.3 record says happy/tamper, blacklist ID, consent decline and government-not-found passed. |
| Review smokes | NOT RUN | Historical Step 13.3 and 2026-12-20 follow-up record review scenarios and blacklist flip passing. |
| Admin HTTP demo | NOT RUN | Earlier build had an HTTP 500; later Step 13.3 docs record a complete pass. |
| Role matrix and log privacy | PASS (host tests) | Targeted masked runner: route allowlist and full-flow log-privacy tests passed. |
| Retention | PASS (host tests) | `tests/test_retention.py` passed in current host suite/subset. Live CLI dry-run/run NOT RUN. |
| Backup/restore | NOT RUN | Historical Step 13.3 record reports successful restore and valid audit chain. |
| Dependency audit | NOT RUN | Historical Step 13.3 record reports no known locked dependency advisories; local project package was not indexed. |
| Pillow | PASS (version inspection) | This session runtime version `13.0.0`; this is not a dependency audit. |

## Mock-AI load results

Historical Step 13.3 build 2 records: N=1 passed in 3.56 s; N=2 passed with
p50 3.592 s / p95 3.613 s; N=10 passed 10/10 with p50 9.965 s / p95 10.290 s.
The recorded load was mock AI only. The post-run drain had zero pending rows
and the chain verified; peak outbox age during the run was not sampled.

Earlier Step 13D recorded N=10 with 3 verified and 7 `AUDIT_LOCK_TIMEOUT`
failures, elapsed 120.057 s, p50 29.697 s, p95 120.021 s. Pool 30+30 still
failed 6/10, so the configured pool ceiling alone was not the explanation.
Exact request ownership and any pool contribution remained unconfirmed.

## What tests cannot show

Mocks cannot measure requested OCR, face, liveness or forgery accuracy, nor real
model latency. Host tests do not verify PostgreSQL triggers, live Celery
delivery, container health, restore time, HTTPS deployment or availability.
See `docs/LIMITATIONS.md`.
