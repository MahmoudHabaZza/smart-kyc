"""Run the full Alembic cycle against a disposable PostgreSQL database."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import uuid

import asyncpg
from sqlalchemy.engine import make_url


async def main() -> int:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        print(
            "DATABASE_URL must be set (inside Compose, use the API environment).", file=sys.stderr
        )
        return 2

    base_url = make_url(database_url)
    if base_url.get_backend_name() != "postgresql":
        print("Migration cycle requires PostgreSQL.", file=sys.stderr)
        return 2

    temporary_database = f"smart_kyc_migration_{uuid.uuid4().hex[:12]}"
    admin_url = base_url.set(database="postgres")
    connection = await asyncpg.connect(
        host=admin_url.host,
        port=admin_url.port or 5432,
        user=admin_url.username,
        password=admin_url.password,
        database=admin_url.database,
    )
    try:
        print(f"$ CREATE DATABASE {temporary_database}", flush=True)
        await connection.execute(f'CREATE DATABASE "{temporary_database}"')

        migration_url = base_url.set(database=temporary_database)
        child_env = os.environ.copy()
        child_env["DATABASE_URL"] = migration_url.render_as_string(hide_password=False)
        commands = (
            ("upgrade head", "upgrade", "head"),
            ("check", "check"),
            ("downgrade base", "downgrade", "base"),
            ("upgrade head", "upgrade", "head"),
            ("check", "check"),
        )
        for label, *args in commands:
            print(f"\n$ python -m alembic {label}", flush=True)
            result = subprocess.run(
                [sys.executable, "-m", "alembic", *args],
                env=child_env,
                check=False,
            )
            if result.returncode:
                return result.returncode
        print("\nMigration cycle passed through d3b8a19f5c42.", flush=True)
        return 0
    finally:
        await connection.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = $1 AND pid <> pg_backend_pid()",
            temporary_database,
        )
        print(f"\n$ DROP DATABASE {temporary_database}", flush=True)
        await connection.execute(f'DROP DATABASE IF EXISTS "{temporary_database}"')
        await connection.close()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
