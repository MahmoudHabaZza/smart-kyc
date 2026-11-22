# Smart e-KYC Platform — backend

AI-powered remote identity verification for banks (Egyptian national ID).
This repository is developed **one step per commit**; the current state is
**Step 1: project scaffolding**.

## What exists today

- FastAPI ASGI app with structured JSON logging and a stable error envelope
  (`{"error": {"code", "message", "details"}}`).
- `GET /health` — probes PostgreSQL and Redis; returns `200` when healthy and
  `503` with code `SERVICE_UNAVAILABLE` when either dependency is down.
- SQLAlchemy 2.0 async engine/session factory and Alembic configuration
  (no domain tables yet — they arrive in Step 2).
- Celery app + two smoke-test tasks (`add`, `ping`).
- Docker Compose stack: `api`, `worker`, `postgres`, `redis`.
- pytest, ruff, mypy and pre-commit configuration.

## Layout

I kept the requested `backend/` layout with one adaptation: Alembic lives in
`backend/alembic/` (the standard location) rather than inside `app/db/`, which
keeps migration tooling out of the importable application package.

```text
backend/
  app/
    main.py             ASGI app, lifespan, routers
    core/               config, logging, errors, deps, health
    db/                 base, session (models + migrations in Step 2)
    modules/            banks, sessions, cases, review, ... (empty placeholders)
    ai/                 provider interfaces + mocks (Step 6)
    workers/            Celery app and tasks
    storage/            encrypted storage abstraction (Step 5)
  alembic/              migration environment and versions
  docs/status-mapping.md
  tests/
  Dockerfile, docker-compose.yml, pyproject.toml, .env.example
```

## Prerequisites

- Python 3.11+ (3.12 used in Docker)
- Docker 24+ with the Compose v2 plugin (for the full stack)

## Run with Docker (recommended)

```bash
cd backend
cp .env.example .env        # optional: override dev defaults
docker compose up -d --build
curl http://localhost:8000/health
docker compose logs -f api worker
docker compose down         # add -v to erase dev data
```

The Compose file works without a `.env` file by using development defaults;
copying `.env.example` lets you change ports/passwords. Never commit `.env`.

Run the tests and tooling inside the API container:

```bash
docker compose exec api pytest
docker compose exec api ruff check app tests
docker compose exec api ruff format --check app tests
docker compose exec api mypy app
docker compose exec api alembic upgrade head
```

## Run locally (without Docker)

Start PostgreSQL and Redis yourself, then:

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate    |    macOS/Linux: source .venv/bin/activate
python -m pip install -e ".[dev]"
cp .env.example .env        # set DATABASE_URL/REDIS_URL to localhost values
uvicorn app.main:app --reload
```

In another shell:

```bash
pytest
ruff check app tests && ruff format --check app tests
mypy app
pre-commit install && pre-commit run --all-files
```

## API errors

All errors share one shape so the frontend can localise messages:

```json
{"error": {"code": "VALIDATION_ERROR", "message": "...", "details": {}}}
```

Codes are defined once in `app/core/errors.py` (`ErrorCode`).

## Roadmap

1. **Step 1 (current)** — scaffolding, health check, tooling.
2. DB models, migrations, multi-tenancy base and status mapping.
3. Auth, RBAC and hash-chained audit log.
4. Bank sessions, consent, personal info and national ID validator.
5. Encrypted storage, ID upload and file validation.
6. AI interfaces, mock providers and Celery pipeline.
7. ID verification stage with retry counters.
8. Biometric stage (single selfie).
9. Mock government and blacklist services.
10. Scoring and decision engine.
11. Signed decisions, bank callback and mock bank client.
12. Manual review APIs and reviewer notifications.
13. Admin/auditor APIs, seed script, retention job and final docs.
