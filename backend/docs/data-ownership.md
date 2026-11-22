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

Background tasks pass `bank_id` **and** `case_id` explicitly. The case is
loaded under platform scope only to verify ownership
(`app/modules/cases/service.py::case_tenant_scope`), then the tenant context is
installed from the persisted `case.bank_id` before any business query runs.

The only deliberate platform-scope read in Step 4 is resolving a launch token
(bank not known until the row is found). The national-ID abuse limit is counted
in the active tenant scope: it matches the keyed blind index but only cases
owned by the current bank, and there is no cross-bank counter. A pre-case
rejection is a `decisions` row with `session_id` set and `case_id = NULL`, still
owned by the session's bank.

## Platform-managed tables

These tables are **not** tenant-scoped; they are administered by the platform
and opt out of the automatic `bank_id` filter (`PlatformManaged` marker).

- `banks`
- `bank_api_keys`
- `users`
- `audit_logs` (`bank_id` is an optional nullable attribute, not a filter)
- `audit_chain_head` (singleton hash-chain head used to serialise appends)

### Future mock services (Step 9)

The mock **government ID registry** and **blacklist** datasets are
**platform-managed reference data**. They will be marked `PlatformManaged`,
never `TenantScoped`: all banks query the same mock records, and no automatic
`bank_id` predicate will be applied to them. Any per-bank configuration for
these lookups belongs in `scoring_configs` (already tenant-scoped), not in the
mock datasets themselves. This is an enforced test contract, not just a naming
convention: future models must pass `assert_platform_managed_model` from
`tests/conftest.py` and must never be added to `EXPECTED_TENANT_TABLES` in
`tests/test_models.py`.
