# Operations reference

## Generated route inventory

The inventory is generated from the FastAPI route table by
`tests/test_admin_13a.py::test_routes_have_auth_or_explicit_public_allowlist`.
The audience groups are:

| Audience | Route inventory |
| --- | --- |
| Public | `GET /health`; `POST /auth/login`; `GET /.well-known/ekyc-keys`; `GET /client/consent-notice`; `POST /client/session/redeem` (one-time launch token required) |
| Client | `GET /client/session`, `GET /client/session/redirect`, `POST /client/consent`, `/client/personal-info*`, `/client/id-document`, `/client/biometric/start`, `/client/selfie` |
| Bank | `POST /bank/sessions`, `GET /bank/sessions/{session_id}/decision` |
| Reviewer | `GET /auth/me` (shared platform identity); `/review/cases*`, `/review/notifications*`, `/review/my-decisions` |
| Admin | `GET /auth/me` (shared platform identity); `/admin/banks*`, `/admin/users*`, `/admin/keys*`, `/admin/mock*`, `/admin/signing-keys`, `GET /admin/stats` |
| Auditor | `GET /auth/me` (shared platform identity); `GET /audit/logs`, `GET /audit/verify`, `GET /audit/export`, `GET /admin/stats` |

The inventory test requires an explicit public allow-list or an authentication
or role dependency for every registered route. Run it with `pytest -s
 tests/test_admin_13a.py::test_routes_have_auth_or_explicit_public_allowlist`
to print the current grouped list.

## Rate limits

Values below are the application defaults; deployments can override the same
settings through their environment.

| Endpoint family | Limit | Window / consequence |
| --- | --- | --- |
| `POST /auth/login` | 5 failed attempts per IP and email | 300 seconds; lockout 900 seconds |
| Bank API key requests | 60 requests per key | 60 seconds |
| `POST /client/session/redeem` | 10 redemptions per source IP | 300 seconds |
| `POST /client/personal-info*` | 10 attempts per session | 300 seconds |
| `POST /client/id-document` | 20 requests per session and per source IP | 300 seconds |
| `POST /client/selfie` | 20 requests per session and per source IP | 300 seconds |

## Fake mock reference data

`mock_gov_records` and `mock_blacklist_entries` contain FAKE demo data only.
Never enter real national identifiers, names, addresses, or screening records.
The admin mock-data API and `python -m app.external.cli seed-demo` refuse writes
in staging or production unless the explicit `ALLOW_MOCK_DATA_IN_NONDEV=true`
setting is enabled.

## Scoring configuration

Use `GET /admin/banks/{bank_id}/config` to read the bank configuration, then
`PUT` the complete payload with its current `version`. A successful mutation
increments the version. A stale version returns `409 CONFLICT`. Each evaluation
stores its weights and thresholds at decision time; later edits do not rewrite
past evaluations. Every change is audited with changed key names and hashes of
the old and new configuration, without configuration values.


## Admin and auditor route role matrix

The generated matrix lists each admin or auditor route, the allowed roles, and the principal classes tested for denial. The role-matrix pytest iterates each route against anonymous, client JWT, bank API key, reviewer JWT, auditor JWT and admin JWT; a principal outside the allowed set must receive 403, and anonymous must receive 401. Route parameters use safe synthetic identifiers; valid request bodies are supplied for create/update routes.

| Route family | Allowed | Denied and asserted |
| --- | --- | --- |
| `GET/POST/PATCH /admin/banks*` | admin | anonymous, client, bank API key, reviewer, auditor |
| `GET/PUT /admin/banks/{bank_id}/config` | admin | anonymous, client, bank API key, reviewer, auditor |
| `GET/POST/PUT/DELETE /admin/mock/*` | admin | anonymous, client, bank API key, reviewer, auditor |
| `GET/POST /admin/banks/{bank_id}/keys`; `POST /admin/keys/*` | admin | anonymous, client, bank API key, reviewer, auditor |
| `GET/POST/PATCH/PUT /admin/users*` | admin | anonymous, client, bank API key, reviewer, auditor |
| `GET /admin/signing-keys` | admin | anonymous, client, bank API key, reviewer, auditor |
| `GET /admin/stats` | admin, auditor | anonymous, client, bank API key, reviewer |
| `GET /audit/logs`, `/audit/verify`, `/audit/export` | admin, auditor | anonymous, client, bank API key, reviewer |

The route matrix test is generated from `app.openapi()` and prints the concrete paths and method rows during the gate run. `GET /auth/me` is shared by platform staff roles and is covered by its own role checks.

## Privacy retention

`PII_RETENTION_DAYS` defaults to 365 days. `NATIONAL_ID_WINDOW_SECONDS` (default 86400) controls when the national-ID blind index can be dropped after PII tombstoning. `RETENTION_BATCH_SIZE` defaults to 100 cases, capped at 1000. Celery Beat runs the retention task daily. Operators can preview with `python -m app.modules.retention.cli run --dry-run` and apply with `python -m app.modules.retention.cli run`. Audit logs and signed decisions are preserved. Each terminal case is processed in its own tenant-scoped transaction.

## Backup and restore

From the repository's `backend` directory, run `./scripts/backup_restore.ps1 backup -Directory D:\smart-ekyc-backups`, then `./scripts/backup_restore.ps1 verify -Directory D:\smart-ekyc-backups -TemporaryDatabase smart_kyc_restore_check`. The script uses `pg_dump`, archives the encrypted storage volume, restores into a newly created temporary database, compares counts for banks, cases, decisions and audit logs, verifies the restored audit hash chain, then drops only the database it created. Backups contain sensitive encrypted documents and database contents; restrict directory access and retention. The measured restore duration and row counts are recorded in `docs/PROGRESS.md`; the four-hour RTO remains a target, not a measured guarantee.

## Load check

Inside Compose run `python scripts/load_check.py --n 10`. It uses mock AI providers, clears only stale disposable launch-redemption limiter keys before the run, and reports each flow, p50/p95, failures, final status and Celery queue observations. Results do not measure real-model performance.

## Signing key rotation

Generate a new Ed25519 key with `python -m app.modules.signing.cli generate --kid <new-kid>` in a protected operator environment. Add its returned private material to `SIGNING_KEYS`, set `SIGNING_ACTIVE_KID` to the new kid, then restart API and workers together. Keep prior public keys available for signature verification until all decisions signed by them have expired and consumers have refreshed JWKS. Never put generated key output in shell history, logs, docs or commits.

### Generated endpoint-by-role matrix

| Endpoint | Allowed | Denied |
| --- | --- | --- |
| `DELETE /admin/mock/blacklist-entries/{row_id}` | admin | anonymous,auditor,bank_api_key,client,reviewer |
| `DELETE /admin/mock/gov-records/{row_id}` | admin | anonymous,auditor,bank_api_key,client,reviewer |
| `GET /admin/banks` | admin | anonymous,auditor,bank_api_key,client,reviewer |
| `GET /admin/banks/{bank_id}` | admin | anonymous,auditor,bank_api_key,client,reviewer |
| `GET /admin/banks/{bank_id}/config` | admin | anonymous,auditor,bank_api_key,client,reviewer |
| `GET /admin/banks/{bank_id}/keys` | admin | anonymous,auditor,bank_api_key,client,reviewer |
| `GET /admin/mock/blacklist-entries` | admin | anonymous,auditor,bank_api_key,client,reviewer |
| `GET /admin/mock/gov-records` | admin | anonymous,auditor,bank_api_key,client,reviewer |
| `GET /admin/signing-keys` | admin | anonymous,auditor,bank_api_key,client,reviewer |
| `GET /admin/stats` | admin,auditor | anonymous,bank_api_key,client,reviewer |
| `GET /admin/users` | admin | anonymous,auditor,bank_api_key,client,reviewer |
| `GET /audit/export` | admin,auditor | anonymous,bank_api_key,client,reviewer |
| `GET /audit/logs` | admin,auditor | anonymous,bank_api_key,client,reviewer |
| `GET /audit/verify` | admin,auditor | anonymous,bank_api_key,client,reviewer |
| `GET /auth/me` | admin,auditor,reviewer | anonymous,bank_api_key,client |
| `PATCH /admin/banks/{bank_id}` | admin | anonymous,auditor,bank_api_key,client,reviewer |
| `PATCH /admin/users/{user_id}/status` | admin | anonymous,auditor,bank_api_key,client,reviewer |
| `POST /admin/banks` | admin | anonymous,auditor,bank_api_key,client,reviewer |
| `POST /admin/banks/{bank_id}/keys` | admin | anonymous,auditor,bank_api_key,client,reviewer |
| `POST /admin/keys/{key_id}/revoke` | admin | anonymous,auditor,bank_api_key,client,reviewer |
| `POST /admin/keys/{key_id}/rotate` | admin | anonymous,auditor,bank_api_key,client,reviewer |
| `POST /admin/mock/blacklist-entries` | admin | anonymous,auditor,bank_api_key,client,reviewer |
| `POST /admin/mock/gov-records` | admin | anonymous,auditor,bank_api_key,client,reviewer |
| `POST /admin/users` | admin | anonymous,auditor,bank_api_key,client,reviewer |
| `PUT /admin/banks/{bank_id}/config` | admin | anonymous,auditor,bank_api_key,client,reviewer |
| `PUT /admin/mock/blacklist-entries/{row_id}` | admin | anonymous,auditor,bank_api_key,client,reviewer |
| `PUT /admin/mock/gov-records/{row_id}` | admin | anonymous,auditor,bank_api_key,client,reviewer |
| `PUT /admin/users/{user_id}/password` | admin | anonymous,auditor,bank_api_key,client,reviewer |

## PostgreSQL audit and pool safety

Application database pools default to `DB_POOL_SIZE=10`, `DB_MAX_OVERFLOW=5`, and `DB_POOL_TIMEOUT_SECONDS=5`. The API and worker processes use the same settings; tune the combined process pool capacity against PostgreSQL `max_connections` before increasing them.

Audit-chain append waits are bounded by `DB_AUDIT_LOCK_TIMEOUT_MS=3000`. A lock wait timeout returns the stable `AUDIT_LOCK_TIMEOUT` API code with HTTP 503. PostgreSQL connections set `idle_in_transaction_session_timeout` from `DB_IDLE_TRANSACTION_TIMEOUT_MS=30000`; this closes a connection left idle inside a transaction after 30 seconds. The chain-head row lock serializes transaction-level hash updates; a session advisory lock is taken immediately before the audit flush and explicitly released immediately after it. Keep external provider, Redis, and queue work outside the transaction that appends an audit entry. Pipeline stages commit their start record before provider work and commit stage results before continuing.

The 13D diagnosis observed one idle-in-transaction backend holding the audit advisory lock after an audit insert and one advisory waiter. Nine other idle-in-transaction connections had last executed verification-session updates. The N=10 run failed 10/10 in 38.7 seconds. Static tracing found the automated verification task originally held its transaction across the full pipeline; upload and correction paths also appended audit entries before additional work. The exact database backend-to-request route mapping and per-process pool status were not observable from the permitted PostgreSQL fields, so the direct route identity and any concurrent pool-exhaustion contribution remain unconfirmed.

### 13D rebuilt verification

The single rebuilt image used pool size 10, max overflow 5, pool timeout 5 seconds, audit lock timeout 3 seconds and idle-in-transaction timeout 30 seconds. Host tests reported 588 passed and 5 PostgreSQL tests skipped; Compose tests with integration enabled reported 593 passed. The migration head remained `b14f22c9d730`.

Mock-AI load results: N=1 passed in 3.986 seconds; N=2 passed with p50 7.534 seconds and p95 8.022 seconds; N=10 had 3 verified and 7 failed with `AUDIT_LOCK_TIMEOUT`, elapsed 120.057 seconds, p50 29.697 seconds and p95 120.021 seconds. One child reached the 120-second timeout. The idle-in-transaction count afterward was zero. The automated path did not meet the 10-flow under-60-second target. This measures mock providers only, not real models. The observed stable timeout failure is now confirmed; which request owns the longest lock and whether pool exhaustion contributes remain unconfirmed.

The Step 11 happy signed-delivery/tamper, blacklist ID match (`automated_checks=false` in the signed payload), consent-declined and government-not-found smokes passed. The ID-origin forgery approval reached verified with manual decision source, cross-bank 404 and tipping-off assertions passing. Liveness reject, face-ambiguous resubmission and blacklist-flip-on-approve did not pass: the harness returned a child runtime failure without a safely attributable cause. The admin demo login succeeded and the throwaway admin was suspended during cleanup; bank creation later returned HTTP 500, and the earlier API-key session probe returned HTTP 400, so remaining admin-demo actions were not completed.

Retention dry-run and real run each reported zero eligible documents, cases and blind indexes. The D: backup restored to a temporary database with matching counts (186 banks, 83 cases, 71 decisions, 6,531 audit logs) and valid audit-chain verification; the temporary database was dropped. The host dependency audit found no known vulnerabilities; the local project package was not indexed and could not be audited.
# Audit outbox (Step 13.3)

Audit events are inserted into `audit_outbox` in the same transaction as the
business mutation. A Celery chainer drains rows in `outbox_seq` order, computes
the existing HMAC chain, inserts append-only `audit_logs` rows and deletes the
outbox rows in one short transaction. `/audit/logs`, `/audit/export`, and
`/audit/verify` expose chained entries only; audit rows may lag business
responses by up to the beat interval (default 3 seconds) plus one batch
transaction (`AUDIT_CHAIN_BATCH`, default 200 rows). An after-commit task nudge
usually reduces that lag. `GET /admin/stats` and `/health` expose pending count
and oldest age. A warning is logged when oldest age exceeds
`AUDIT_OUTBOX_ALERT_SECONDS` (default 30 seconds). Operators can force a drain
with `python -m app.modules.audit.cli drain`.

Outbox settings are `AUDIT_CHAIN_BATCH`, `AUDIT_OUTBOX_ALERT_SECONDS`, and
`AUDIT_BEAT_INTERVAL_SECONDS`. Database pool limits and bounded
`DB_AUDIT_LOCK_TIMEOUT_MS` / `DB_IDLE_TRANSACTION_TIMEOUT_MS` remain defense in
depth. SQL echo is off by default; `SQL_ECHO=true` is accepted only when
`ENVIRONMENT=development`.

The audit hash chain protects an event after it is chained. Before that point,
the outbox is a short-lived database trust window: a database superuser could
alter or remove pending data. The database trigger rejects outbox updates and
requires the chainer transaction context for deletes; append-only triggers on
`audit_logs` remain enabled. Keep database superuser credentials restricted,
monitor `audit_outbox_oldest_age_seconds`, and alert on sustained outbox growth.
Backup/restore includes the outbox table and its pending-row count; retention
does not modify it. Downgrade refuses while pending rows exist, so drain before
downgrading.

Step 13.3 verification on the second and final build: the PostgreSQL migration
cycle completed upgrade, `alembic check`, downgrade, upgrade, and a second
`alembic check` with no new upgrade operations. The container suite passed 594
tests. Load checks completed N=1 (3.56 s), N=2 (p50 3.592 s, p95 3.613 s), and
N=10 (p50 9.965 s, p95 10.290 s), with zero failures. After each load, the
manual drain reported zero rows, the chain verified, and idle-transaction and
granted-advisory-lock counts were zero. The post-drain pending age was zero;
peak pending age during load was not sampled. These timings use mock AI only.
Increasing pool limits alone had not fixed the prior failures (30 + 30 still
failed 6/10), so the outbox was retained.

The Celery drain task must use the worker's persistent event loop. A first
outbox build exposed `InterfaceError` from a task wrapper creating a fresh loop
for each call, and the CLI needed the complete ORM registry imported before
draining. Both were corrected in the second build. The first build's N=1 timed
out after 120 seconds; it is not a passing result.

The HTTP admin demo passed bank creation, one-time API-key return and use,
reviewer creation, config version 1 to 2, stale-version 409, fake government
record creation, stats with outbox fields, signing-key listing, bounded auditor
export, and suspension of the temporary admin. The regression smokes passed
for the four Step 11 cases, government-origin approve/reject/resubmission,
ID-origin forgery approval through verified, liveness rejection, and
face-ambiguous resubmission. Each review run had a zero-lock/zero-idle precheck,
cross-bank 404, and tipping-off assertion. The blacklist-flip approval smoke
still failed its final rejection assertion; do not treat that regression as
closed. Retention dry-run returned zero work but emitted an event-loop shutdown
traceback; the retention gate remains failed. Backup/restore included the
outbox count, matched business and total audit counts, and verified the
restored chain (9,595 entries, 0 pending outbox rows). Dependency audit found
no known vulnerabilities in the locked dependencies.

### Follow-up verification - 2026-12-20

The retention CLI now runs retention and disposes its async engine in the same
event loop. Its regression test and all three retention tests passed. On a new
Compose database, the dry-run and real CLI commands exited cleanly with zero
eligible rows; the test suite exercised deletion of an expired terminal case.
The blacklist-flip approval smoke now passes with a signed `BLACKLIST_MATCH`
rejection, verified mock-bank signature, successful final bank pull, client
tipping-off check, and cross-bank 404. The Compose suite passed 595 tests with
PostgreSQL integration enabled. Ruff and format checks passed for changed
files.

## Step 14 closure session — 2026-12-26

Verified this session: `alembic heads` reported `c45a91e8b732 (head)`. Host
Ruff check, Ruff format check and mypy `app mock_bank` passed. The masked host
suite reported 592 passed, 5 PostgreSQL integration tests skipped, and one
deprecation warning. The role-matrix/log-privacy targeted run passed 2 tests.

Docker was not reachable in this session: `docker info` and `docker compose ps`
could not connect to the daemon. All live/container gates were therefore not
run; no Compose build was started. The test report distinguishes this session's
host evidence from historical Compose, load, backup and smoke evidence. See
`docs/TEST_REPORT.md` and `docs/PROJECT_STATUS.md`.
