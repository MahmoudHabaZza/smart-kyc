# Open questions and contract discrepancies

1. `docs/frontend-guide.md` presents the bank launch URL as an illustrative
   `/start` URL and describes the token in the URL without naming the parameter.
   The backend implementation (and the current mock bank
   `POST /applications` response field `verification_url`) returns
   `/client/redeem?token=<one-time-token>`. The web client supports `token` and
   `launch_token` query names and strips either immediately. `/dev/start` and
   `/demo-bank` redirect to `verification_url` returned by
   `POST /api/dev-applications` / `POST /api/demo-bank/applications`.
2. The session progress response exposes `id_mismatched_fields` but no editable
   personal-information values. After a refresh, correction fields therefore
   cannot be prefilled without adding a scoped API response. This app keeps
   values only in memory and otherwise starts the correction form blank.
3. OpenAPI describes no upload-progress protocol. The displayed progress is
   staged around the request and is not a measured byte-transfer percentage.
4. The requested OpenAPI exhaustive state combinations are not expressible as
   a finite enum schema: several response fields are open strings and the
   guide supplies a recommended mapping. Unknown values safely map to help.
5. The backend default minimum age is 18, but `MIN_AGE_YEARS` is configurable.
   The client mirrors the documented default; the backend remains authoritative
   if an environment overrides it.
6. Return path of the demo bank: resolved in code (`/return`), with an operator
   configuration step still required for live use. The platform appends
   `session_id` and `outcome` to the session's `return_url` (see
   `client/router.py` `_build_redirect_info`), and the mock bank uses
   `return_url` from `POST /applications` or its `MOCK_BANK_RETURN_URL`
   (default `https://bank.example.test/return`). This app implements `/return`
   outside `[locale]` and reads signed decisions only from mock bank
   `GET /decisions/{session_id}` (browser redirect query is treated as
   untrusted hints). For live local demos, `http://localhost:<port>/return`
   must be added to the bank's `allowed_redirect_urls` and set either as mock
   bank `MOCK_BANK_RETURN_URL` or as server-only `DEMO_BANK_RETURN_URL` in
   `web/.env.local`. Live verification of that redirect against the real stack
   is not yet run.
7. `package.json` lists `@next/swc-win32-x64-msvc` as a required dependency
   (added for local Windows development), so `npm ci` on Linux fails with
   `EBADPLATFORM`. `web/Dockerfile` works around this **only inside the `deps`
   stage** by rewriting that single entry to `optionalDependencies` before
   `npm ci`, leaving the checked-in Windows package.json/lockfile untouched.
   Permanent fix: drop the explicit Windows SWC package from `package.json` and
   rely on `next`'s platform-specific optional SWC dependencies on Windows too.
