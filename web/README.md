# Smart e-KYC web client (applicant, reviewer, demo bank)

Mobile-first Arabic/English Next.js App Router client for the FastAPI service in
`../backend`, plus a bank reviewer dashboard (`/[locale]/reviewer`) and an
optional Demo Bank mobile-app stand-in (`/demo-bank`, `/return`).

The applicant browser talks only to same-origin `/api/platform/*`; Next.js
forwards those requests server-side using `PLATFORM_API_URL` (rewrite in
`next.config.ts`). Mock bank calls from the browser also go only to same-origin
`/api/...` route handlers (`/api/dev-applications` and `/api/demo-bank/*`) which
read `MOCK_BANK_URL` on the server. Never put a bank API key in this app or its
environment.

## Run locally

1. Start the backend stack and mock bank separately (this app does not start or
   manage Docker services). Normally the API is at `http://127.0.0.1:8000` and
   the mock bank at `http://127.0.0.1:9000`.
2. Create `web/.env.local` from `web/.env.example` (`.env*` files other than
   `.env.example` are gitignored and must never be committed):
   ```sh
   cp .env.example .env.local
   npm ci
   npm run dev
   ```
3. Open `http://localhost:3000` (redirects to `/client/redeem`), or
   `/dev/start`, `/demo-bank`, `/ar/reviewer` (see below). Override the port with
   `npm run dev -- --port 3000` or the `PORT` environment variable.

## Environment variables

| Variable | Where read | Default (if unset) | Description |
| --- | --- | --- | --- |
| `PLATFORM_API_URL` | Server (`next.config.ts` rewrites) | `http://127.0.0.1:8000` | FastAPI platform origin. Also used at build time for standalone rewrites manifest; at runtime in standalone mode ensure it is set when starting the server so route handlers/proxy match your environment. |
| `MOCK_BANK_URL` | Server only (`/api/dev-applications`, `/api/demo-bank/*`) | unset (those handlers return 503) | Mock bank origin, normally `http://127.0.0.1:9000` or `http://localhost:9000`. |
| `NEXT_PUBLIC_DEV_TOOLS` | Client + `/api/dev-applications` | off (`!= "true"`) | Set `true` (non-production only) to enable `/dev/start` and `/api/dev-applications`. |
| `DEMO_BANK_ENABLED` | Server only (runtime) | `false` (off) | Preferred server-side demo-bank flag (request-time). Also accepts legacy `NEXT_PUBLIC_DEMO_BANK=true`. |
| `NEXT_PUBLIC_DEMO_BANK` | Build-time (inlined into client/server bundles); also read in dev | `false` (off) | Legacy/compat flag; server gate also accepts `true`. Because Next.js inlines `NEXT_PUBLIC_*` at build time, use `DEMO_BANK_ENABLED` for runtime-only toggles of a prebuilt image. |
| `DEMO_BANK_ALLOW_PRODUCTION` | Server only (runtime) | `false` (off) | Required in production **in addition** to `DEMO_BANK_ENABLED`/`NEXT_PUBLIC_DEMO_BANK`. Default off; when enabled in production the server logs one warning line. |
| `DEMO_BANK_RETURN_URL` | Server only, optional | unset (omit `return_url`) | Server-side return URL override passed to mock bank `POST /applications`. Must be an exact URL in the platform bank's `allowed_redirect_urls`. Never set `NEXT_PUBLIC_` on it. |
| `NEXT_PUBLIC_DEFAULT_LOCALE` | Client + server | `ar` | Initial locale (`ar` or `en`). After mount `LocaleProvider` reads `sessionStorage.getItem("locale")` and persists the language toggle there. |
| `NEXT_PUBLIC_REVIEWER_IDLE_MINUTES` | Client | `15` | Reviewer inactivity logout timeout in minutes. |
| `PORT` / `HOSTNAME` | Standalone server runtime | `3000` / `0.0.0.0` in Docker | Listen port and bind address for `node server.js`. |

Never add a bank API key (`MOCK_BANK_PLATFORM_API_KEY` or otherwise) to this
client. The mock bank keeps its platform API key on its own server.

## Demo flows

### Applicant flow (`/client/redeem`)

1. The bank server creates a session with `POST /bank/sessions` and receives a
   single-use, short-lived `launch_url` of the form
   `<client-base>/client/redeem?token=<one-time-token>`.
2. The mock bank `POST /applications` also creates a platform session and returns
   `verification_url` (an absolute launch URL with `?token=...`) together with
   `session_id`, `expires_at` and application fields.
3. `/client/redeem` accepts `token` or `launch_token` in the query, exchanges it
   once via `/api/platform/client/session/redeem`, stores the returned client
   bearer in `sessionStorage` (`client-token`), and immediately removes the query
   token from the browser URL.
4. Subsequent screens are derived from `/api/platform/client/session`
   (`deriveScreen`), never guessed locally. Camera capture uses
   `getUserMedia` with file-picker fallback; capture tracks are stopped when
   leaving capture screens; photos are downscaled before upload.

### Local dev launcher (`/dev/start`)

Available only when `NODE_ENV !== "production"` and
`NEXT_PUBLIC_DEV_TOOLS=true`. Clicking **Start demo** calls
`POST /api/dev-applications` (which calls mock bank `POST /applications`) and
navigates to the returned `verification_url`.

### Demo Bank (`/demo-bank` and `/return`)

Off by default. Enabled at server request time when `DEMO_BANK_ENABLED=true`
(or legacy `NEXT_PUBLIC_DEMO_BANK=true`) and, for `NODE_ENV=production`, only
when `DEMO_BANK_ALLOW_PRODUCTION=true` is also set (logs one startup warning).

1. Open `/demo-bank` — a mobile phone frame with Arabic default and an English
   toggle.
2. Click **Open new account** (`فتح حساب جديد`). The browser calls
   `POST /api/demo-bank/applications` (server-side mock bank `POST /applications`)
   and is redirected to `verification_url`.
3. After verification, the platform redirects to the session's allow-listed
   return URL (`/return` on this app). The return URL must be registered in the
   bank's `allowed_redirect_urls` and configured via mock bank
   `MOCK_BANK_RETURN_URL` or server-only `DEMO_BANK_RETURN_URL` (see
   [`docs/DEMO.md`](./docs/DEMO.md)).
4. `/return` treats `session_id` and `outcome` in the query as **untrusted
   hints**, remembers `session_id` in `sessionStorage` (`demoBank.sessionId`),
   strips the query from the address bar, and polls
   `GET /api/demo-bank/decisions/{session_id}` (2 s → 4 s → 8 s backoff, pausing
   in hidden tabs). It renders verified (with a `Signature verified` badge only
   when the mock bank reports `signature_verified: true`), rejected (generic
   message only, never reason codes), pending review / pending (keeps polling,
   with "Come back later" and resume from `sessionStorage`), cancelled, or a
   safe generic unknown/unavailable state.

### Reviewer dashboard (`/[locale]/reviewer`)

Routes `/ar/reviewer` and `/en/reviewer` (`/reviewer` redirects to `/ar/reviewer`).
Login with a `bank_reviewer` account; non-reviewer or inactive accounts are sent
to `not-authorized`. See [`docs/REVIEWER.md`](./docs/REVIEWER.md).

## Camera on a phone via an HTTPS tunnel

Browsers restrict `getUserMedia` (camera access) to secure contexts (`https://`
or `http://localhost`). Opening a LAN IP like `http://192.168.1.20:3000` on a
physical phone blocks the camera (the app falls back to the file picker). To test
real camera capture on a phone:

1. Start Next.js listening on all interfaces:
   `npm run dev -- --hostname 0.0.0.0 --port 3000`.
2. Expose port 3000 with an HTTPS tunnel (for example `ngrok http 3000` or
   `cloudflared tunnel --url http://localhost:3000` or `ssh -R` to an HTTPS
   endpoint). Use only a tunnel URL you trust; tunnel traffic traverses that
   third-party provider, so use **synthetic identities and documents only**.
3. Set the platform bank's client base URL / launch host and `return_url` so they
   match the tunnel origin:
   - mock bank `MOCK_BANK_CLIENT_WEB_URL=https://<tunnel-host>` (so
     `verification_url` points at the tunnel);
   - an exact allow-listed `return_url` such as
     `https://<tunnel-host>/return` registered in the bank's
     `allowed_redirect_urls` and set via mock bank `MOCK_BANK_RETURN_URL` or
     server-only `DEMO_BANK_RETURN_URL` in `web/.env.local`.
4. If the browser warns about cross-origin dev origins for `/_next/*` assets,
   open the tunnel origin consistently (do not mix `localhost` and the tunnel
   hostname in one flow). Allow camera permission when prompted; if denied or
   unavailable, the app keeps the file upload fallback.

## Docker image (Next.js standalone)

The app builds Next.js standalone output (`output: "standalone"` in
`next.config.ts`). `web/Dockerfile` is multi-stage, runs as a non-root `nextjs`
user (uid 1001), and defines a Docker `HEALTHCHECK` against `GET /api/health`.

Build from the repository root:
```sh
docker build -t smart-kyc-web:local web/
```

Build-time vs runtime environment (no secrets baked into the image):
- Build-time `ARG` (`--build-arg ...`):
  - `NEXT_PUBLIC_DEFAULT_LOCALE` (default `ar`)
  - `NEXT_PUBLIC_DEMO_BANK` (default `false`; legacy flag also accepted at runtime)
  - `PLATFORM_API_URL` (default `http://127.0.0.1:8000`; baked into Next's
    rewrite manifest at build time — set it correctly for your runtime API
    address at build time or rebuild when it changes)
- Runtime (`docker run -e ...`):
  - `PORT` (default `3000`), `HOSTNAME` (default `0.0.0.0`)
  - `MOCK_BANK_URL` (server-only, e.g. `http://host.docker.internal:9000` on
    Docker Desktop for reaching the host's mock bank)
  - `DEMO_BANK_ENABLED=true` (server-only, request-time enable flag; default off)
  - `DEMO_BANK_ALLOW_PRODUCTION=true` (server-only explicit opt-in for
    production mode; also default off, logs one warning when enabled)
  - `DEMO_BANK_RETURN_URL` (optional server-only return URL override)

Example local container run:
```sh
docker run --rm -p 3101:3000 \
  -e MOCK_BANK_URL=http://host.docker.internal:9000 \
  smart-kyc-web:local
```
Health check without `curl` in the slim image:
`GET http://127.0.0.1:3101/api/health` → `{"status":"ok"}`.

## Commands

```sh
npm run lint
npm run typecheck
npm run test
npm run build
npm run test:e2e
npm run api:check
```

`api:check` reads the checked-in backend OpenAPI document (`../backend/docs/openapi.json`)
and fails if a client endpoint or field used by the applicant and reviewer API
client is absent. Unit/component tests use synthetic values (Vitest + Testing
Library). E2E tests run against the local Next dev server on port 3100 and
route-level mock responses; `playwright.config.ts` enables
`NEXT_PUBLIC_DEMO_BANK=true` for that dev server.

## Documentation

- [`docs/SCREENS.md`](./docs/SCREENS.md): applicant screen derivation table.
- [`docs/REVIEWER.md`](./docs/REVIEWER.md): reviewer routes, roles, actions,
  privacy rules and error mapping.
- [`docs/DEMO.md`](./docs/DEMO.md): Demo Bank reference and presenter walkthrough.
- [`docs/ERROR_CODES.md`](./docs/ERROR_CODES.md): bilingual error/action catalog.
- [`docs/WEB_PROGRESS.md`](./docs/WEB_PROGRESS.md): coverage status and remaining
  PARTIAL items.
- [`OPEN_QUESTIONS.md`](./OPEN_QUESTIONS.md): contract discrepancies and open
  questions.
