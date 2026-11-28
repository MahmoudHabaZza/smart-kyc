# Data ownership and tenancy

Every table is either **tenant-scoped** or explicitly **platform-managed**.

## Tenant-scoped tables

These tables carry a mandatory `bank_id` and are automatically filtered by the
active bank context (`app/db/tenancy.py`). A query without a context fails
closed with `MissingTenantContextError`; it never returns all banks' rows.

- `verification_sessions`
- `consents`
- `verification_cases`
- `case_stage_attempts`
- `stage_results`
- `documents`
- `decisions`
- `scoring_configs`
- `external_scenario_overrides` (Step 9 per-case dev scenario labels)

Background tasks pass `bank_id` **and** `case_id` explicitly. The case is
loaded under platform scope only to verify ownership
(`app/modules/cases/service.py::case_tenant_scope`), then the tenant context is
installed from the persisted `case.bank_id` before any business query runs.

Deliberate platform-scope reads are limited to resolving a launch token (the
bank is not known until the row is found), loading a document to verify its
owner in `DocumentService.read_content`, and listing all `documents.storage_key`
values during orphan cleanup (an orphan has no row from which to obtain a
tenant). After those ownership checks, work continues in the row's tenant scope.
The national-ID abuse limit and the ID-document duplicate-hash check are counted
in the active tenant scope: they only match cases owned by the current bank,
and no cross-bank counter or cross-bank duplicate match exists. A pre-case
rejection is a `decisions` row with `session_id` set and `case_id = NULL`, still
owned by the session's bank; a post-case retry-limit rejection has `case_id`
set. Both decisions are unsigned until later steps.

Encrypted document bytes are outside the database under opaque
`{bank_id}/{case_id}/{uuid}` keys. The storage master key ring is application
configuration, not a tenant table; each file has a random data key wrapped by
that ring, and old key versions remain readable after rotation.

## Platform-managed tables

These tables are **not** tenant-scoped; they are administered by the platform
and opt out of the automatic `bank_id` filter (`PlatformManaged` marker).

- `banks`
- `bank_api_keys`
- `users`
- `audit_logs` (`bank_id` is an optional nullable attribute, not a filter)
- `audit_chain_head` (singleton hash-chain head used to serialise appends)
- `mock_gov_records` (Step 9 FAKE government registry rows)
- `mock_blacklist_entries` (Step 9 FAKE blacklist rows)

### Implemented mock services (Step 9)

Step 9 adds three external-verification tables. `mock_gov_records` and
`mock_blacklist_entries` are **platform-managed reference data**: they are
marked `PlatformManaged`, never `TenantScoped`, so every bank queries the same
shared FAKE rows and no automatic `bank_id` predicate is applied. The mock
clients read them under `platform_scope()` from a wrapper-only DB handle that
is never a provider argument, never logged and never persisted. `registered_address`
and blacklist `notes` are never copied into service results, stage telemetry or
client responses.

The third table, `external_scenario_overrides`, is **tenant-scoped** like the
case it controls: it stores only `bank_id`, `case_id`, a service/component label
and a dev scenario label (plus timestamps). Per-bank gates live in
`scoring_configs.external_thresholds`, already tenant-scoped. Scenario writes and
clears are refused outside development unless `ALLOW_MOCK_AI_IN_PROD=true`.

The ownership split is an enforced test contract, not just a naming convention:
mock models must pass `assert_platform_managed_model` from
`tests/conftest.py`, `external_scenario_overrides` stays in
`EXPECTED_TENANT_TABLES` in `tests/test_models.py`, and
`tests/test_models.py::test_mock_prefixed_tables_must_be_platform_managed` fails
if any table whose name starts with `mock_` is mapped as `TenantScoped`.

### Independent mock bank store (Step 11B)

`mock_bank` is a separate dev-only service that never imports `app` and never
receives platform secrets. Its SQLite file lives in its own `mock_bank_data`
Compose volume and is deliberately outside both categories above: it is
receiver-owned, not a platform-managed table and not tenant-scoped. It contains
three tables:

| Table | Contents |
| --- | --- |
| `applications` | Opaque `client_reference`, generated application id, dev-only `failures_remaining`, attempt count. |
| `webhook_attempts` | Delivery id, status code and non-sensitive detail for every attempt. |
| `decisions` | One row per `session_id`, keyed by the stable UUIDv5 `delivery_id`, with the PII-free canonical payload, signature and verified kid. |

No national ID, name, address, score, threshold, image, signing private key or
platform database/Redis credential is written there. The receiver uses only the
public `MOCK_BANK_JWKS_URL`, and the platform outbox never reads this database.
