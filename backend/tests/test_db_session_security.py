from __future__ import annotations

import logging

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError

from app.core.config import get_settings
from app.db.session import _echo_enabled
from app.db.session import engine as app_engine


def test_application_engine_hides_parameters() -> None:
    assert app_engine.sync_engine.hide_parameters is True
    settings = get_settings()
    pool = app_engine.sync_engine.pool
    assert pool.size() == settings.db_pool_size
    assert pool._max_overflow == settings.db_max_overflow
    assert pool._timeout == settings.db_pool_timeout_seconds


@pytest.mark.parametrize(
    ("sql_echo", "environment", "expected"),
    [
        (False, "development", False),
        (True, "development", True),
        (True, "testing", False),
        (True, "production", False),
    ],
)
def test_sql_echo_is_development_only(sql_echo: bool, environment: str, expected: bool) -> None:
    assert _echo_enabled(sql_echo=sql_echo, environment=environment) is expected


def test_failed_statement_hides_bound_values_from_exception_and_sql_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    bound_value = "synthetic-sensitive-bound-value"
    test_engine = create_engine("sqlite+pysqlite:///:memory:", echo=True, hide_parameters=True)
    caplog.set_level(logging.INFO, logger="sqlalchemy.engine.Engine")
    try:
        with pytest.raises(OperationalError) as error, test_engine.connect() as connection:
            connection.execute(
                text("SELECT secret_column FROM missing_table WHERE token = :token"),
                {"token": bound_value},
            )
    finally:
        test_engine.dispose()

    assert bound_value not in str(error.value)
    assert bound_value not in caplog.text
    assert "[SQL parameters hidden due to hide_parameters=True]" in str(error.value)
