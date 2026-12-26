# Backend test and verification report

## Current-session evidence — Step 14.1 (2026-12-26)

Host evidence from the previous Step 14 session remains historical: the masked
host suite reported **592 passed, 5 skipped, 1 warning**, Ruff and format
passed, and mypy checked 152 source files. In this session the masked runner
inside Compose reported **597 passed, 1 warning** with
`RUN_POSTGRES_INTEGRATION=1`; all five PostgreSQL integration tests ran.
`alembic current` and `alembic heads` both reported
`c45a91e8b732 (head)`. The fresh-database migration cycle passed upgrade,
check, downgrade, upgrade, check.

The Compose stack had seven services up; API, mock bank and PostgreSQL were
healthy. The full suite, migration cycle, load checks, selected smokes,
role-matrix/log-privacy tests, retention dry-run, and backup/restore were run
in this session. The admin HTTP demo and dependency audit were not run. The
webhook permanent-failure/requeue smoke failed twice because the harness did
not observe a terminal delivery failure; the second run used a longer
smoke-side wait. The dependency audit tool was unavailable (`pip-audit` is not
installed; the installed `uv` does not satisfy the repository pin).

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
| Container suite + PostgreSQL integration | PASS | Verified on `ebef193` in this session: 597 passed, 1 warning via masked runner in `api`; five integration tests ran. |
| Fresh database migration cycle | PASS | Verified on `ebef193`: temporary database upgraded, checked, downgraded, upgraded, checked through `c45a91e8b732`. |
| Step 11 smokes | PARTIAL | Happy/tamper, blacklist with signed `automated_checks=false`, consent decline and government-not-found passed. |
| Review smokes | PARTIAL | Government approve/reject/resubmission, ID-forgery approval through biometric, liveness rejection, face-ambiguous resubmission, and blacklist flip passed; webhook permanent-failure/requeue failed to reach terminal failure. Tipping-off checks passed in successful review flows. |
| Admin HTTP demo | NOT RUN | No complete HTTP demo this session. Earlier Step 13D record documents a bank-create HTTP 500; later pass remains historical. |
| Role matrix and log privacy | PASS | Verified on `ebef193`: two named tests passed through the masked container runner. |
| Retention | PASS (dry-run only) | Verified on `ebef193`: retention CLI dry-run completed; output reported 1 blind-index candidate and zero case/document deletions. |
| Backup/restore | PASS | Verified on `ebef193`: restore counts matched; restored audit chain valid with 2,205 entries and 0 outbox rows; temporary restore database removed. |
| Dependency audit | NOT RUN | `pip-audit` unavailable; installed `uv` version mismatches the project pin. |
| Pillow | PASS (version inspection) | Verified on `ebef193`: runtime version `13.0.0`; this is not a dependency audit. |
| Outbox drain / lag | PARTIAL | CLI drained 0 rows and health reported 0 pending / 0.0 s oldest age after sampled runs; peak lag during each run was not captured. |
| Idle-in-transaction / advisory locks | NOT RUN | No live count was collected. |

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
