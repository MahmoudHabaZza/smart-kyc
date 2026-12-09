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
| Admin | `GET /auth/me` (shared platform identity); `/admin/banks*`, `/admin/users*`, `/admin/keys*`, `/admin/mock*`, `/admin/signing-keys` |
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
| `POST /client/session/redeem` | 10 failed redemptions | 300 seconds |
| `POST /client/personal-info*` | 10 attempts per session | 300 seconds |
| `POST /client/id-document` | 20 requests per session | 300 seconds |
| `POST /client/selfie` | 20 requests per session | 300 seconds |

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
