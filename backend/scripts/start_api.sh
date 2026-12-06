#!/bin/sh
set -u

startup_log=$(mktemp)
if alembic upgrade head >"$startup_log" 2>&1; then
  cat "$startup_log"
  rm -f "$startup_log"
else
  startup_status=$?
  cat "$startup_log"
  if grep -Eqi 'password authentication failed|InvalidPasswordError' "$startup_log"; then
    printf '%s\n' 'Hint: PostgreSQL credentials in the existing data volume may differ from POSTGRES_PASSWORD; see README Troubleshooting.' >&2
  fi
  rm -f "$startup_log"
  exit "$startup_status"
fi

exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-access-log
