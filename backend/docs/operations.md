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
