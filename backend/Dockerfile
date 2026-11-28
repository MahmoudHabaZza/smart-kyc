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
COPY pyproject.toml uv.lock README.md alembic.ini ./
COPY app ./app
COPY mock_bank ./mock_bank
COPY alembic ./alembic
RUN uv sync --frozen --no-dev --no-editable
ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]

# Development image (used by docker-compose): pytest/ruff/mypy are in the lock.
FROM base AS dev
COPY pyproject.toml uv.lock README.md alembic.ini ./
COPY app ./app
COPY mock_bank ./mock_bank
COPY alembic ./alembic
COPY scripts ./scripts
COPY tests ./tests
RUN uv sync --frozen --extra dev --no-editable
ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
