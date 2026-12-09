# syntax=docker/dockerfile:1

FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never
WORKDIR /app

RUN apt-get update \
  && apt-get install -y --no-install-recommends libpq5 \
  && rm -rf /var/lib/apt/lists/* \
  && python -m pip install --no-cache-dir uv==0.11.9

# Production-style image: runtime dependencies only, resolved from uv.lock.
FROM base AS runtime
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY alembic.ini ./
COPY app ./app
COPY mock_bank ./mock_bank
COPY alembic ./alembic
RUN uv sync --frozen --no-dev --no-editable
ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]

# Development image (used by docker-compose): pytest/ruff/mypy are in the lock.
FROM base AS dev
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --extra dev --no-install-project
COPY alembic.ini ./
COPY app ./app
COPY mock_bank ./mock_bank
COPY alembic ./alembic
COPY scripts ./scripts
COPY tests ./tests
COPY docs/openapi.json ./docs/openapi.json
RUN uv sync --frozen --extra dev --no-editable
ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]

FROM base AS mock_bank_deps
COPY pyproject.toml uv.lock README.md ./
RUN uv export --frozen --no-dev --no-emit-project --no-hashes -o /tmp/constraints.txt \
  && uv venv /opt/mock-bank-venv \
  && uv pip install --python /opt/mock-bank-venv/bin/python -c /tmp/constraints.txt \
       fastapi 'uvicorn[standard]' httpx cryptography

FROM python:3.12-slim AS mock_bank
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/mock-bank-venv/bin:$PATH"
WORKDIR /app
COPY --from=mock_bank_deps /opt/mock-bank-venv /opt/mock-bank-venv
COPY mock_bank ./mock_bank
COPY scripts/setup_mock_bank.py ./scripts/setup_mock_bank.py
COPY tests/vectors/signing_vectors.json ./tests/vectors/signing_vectors.json
EXPOSE 9000
CMD ["uvicorn", "mock_bank.app:app", "--host", "0.0.0.0", "--port", "9000", "--no-access-log"]
