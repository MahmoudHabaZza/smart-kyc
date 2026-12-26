# Smart e-KYC applicant web client

Mobile-first Arabic/English Next.js App Router client for the FastAPI service in
`../backend`. The browser talks only to same-origin `/api/platform/*`; Next.js
forwards those requests server-side using `PLATFORM_API_URL`.

## Run locally

```sh
cp .env.example .env.local
npm install
npm run dev
```

Set `PLATFORM_API_URL` to the backend origin (normally `http://127.0.0.1:8000`)
and `MOCK_BANK_URL` to the development receiver (`http://127.0.0.1:9000`).
`NEXT_PUBLIC_DEFAULT_LOCALE` accepts `ar` or `en`. The language toggle is kept
in `sessionStorage`. Never add a bank API key to this app or its environment.

The local backend needs its documented development environment and services
running separately. This app does not start or manage those services.

## Demo flow

The bank server creates a session with `POST /bank/sessions`, then opens the
returned `launch_url` in this app. The current backend implementation builds
`/client/redeem?token=...`; the page immediately removes that query parameter,
redeems the one-time token, stores the resulting client bearer token in
`sessionStorage`, then resumes from `GET /client/session` after refresh. A
redirect query is only a navigation signal; the bank server confirms the
signed final status.

`/dev/start` is gated by `NEXT_PUBLIC_DEV_TOOLS=true` and hidden in production
builds. It asks the server route to create a synthetic Mock Bank application.
The current mock-bank `/applications` response contains an application record,
not a platform launch URL; see `OPEN_QUESTIONS.md`. Therefore this page reports
that the integration needs the backend contract follow-up instead of inventing
a session or embedding a bank credential.

## Camera on a phone

`getUserMedia` requires a secure context: localhost is allowed, otherwise serve
the web app over HTTPS (for example, a trusted development tunnel). For a phone
on the same network, bind Next.js to `0.0.0.0`, use the computer's LAN address,
and use HTTPS. File input with `capture` is available when camera permission is
denied or the device has no camera API. Camera tracks are stopped when leaving
capture screens.

## Commands

```sh
npm run lint
npm run typecheck
npm run test
npm run build
npm run test:e2e
npm run api:check
```

`api:check` reads the checked-in backend OpenAPI document and fails if a client
endpoint or field used here is absent. Unit tests use synthetic values. E2E
tests run against the local Next dev server and route-level mock responses.
