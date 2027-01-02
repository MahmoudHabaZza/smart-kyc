# Development mock bank

This FastAPI service receives and verifies signed platform decisions. Its
`POST /applications` demo endpoint also creates a platform session and returns
a ready-to-open client link. The endpoint preserves its application response
fields and adds `session_id`, `expires_at`, and absolute `verification_url`.
Each call gets a fresh unique `client_reference`.

Set `MOCK_BANK_CLIENT_WEB_URL` to the client app base URL. It defaults to
`http://localhost:3000` for development and must be HTTPS outside development.
Set `MOCK_BANK_PLATFORM_API_KEY` only in the mock bank server environment (in
the git-ignored `backend/.env`), with a development bank key. The key is not
returned or logged. The bank's `MOCK_BANK_RETURN_URL` defaults to
`http://localhost:3000/return` and must be on that bank's registered redirect
allow-list, with `callback_url=http://mock_bank:9000/webhook`.

For headerless live web demos, provision the bank row and rotate its key
idempotently from the `api` container, then copy the one-time key straight into
`backend/.env` and recreate only `mock_bank`:

```powershell
docker compose exec -T api python -m scripts.setup_mock_bank_demo --key-out /tmp/mock_bank_demo_key
docker compose cp api:/tmp/mock_bank_demo_key <temp-key-file>
# Write the file contents to MOCK_BANK_PLATFORM_API_KEY in backend/.env; do not print it.
docker compose up -d --force-recreate mock_bank
```

The client URL uses the platform's relative launch path; its token is
single-use and short-lived, so do not log or store the full link. Real banks
use their own client web base URL to create an absolute link.

Run the receiver with the repository's development Compose service. The
OpenAPI contract is exported to `mock_bank/openapi.json` by:

```powershell
python -m scripts.export_mock_bank_openapi
```

`POST /applications` accepts `client_reference`, optional
`failures_remaining`, and optional `return_url`. It creates a platform session
using the server credential (or the demo-only `X-Platform-API-Key` request
header) and returns the application fields plus the session fields above.
Never put a bank API key in a mobile client. A bank should confirm final
outcomes from its verified signed decision, not from the browser redirect.
