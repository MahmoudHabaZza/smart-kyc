from scripts.run_tests import mask_line, summarize


def test_runner_masks_config_patterns_and_fixture_literals() -> None:
    literal = "known-fixture-password"
    line = "DATABASE_URL=postgresql://user:db-password@host/db token=known-fixture-password"
    result = mask_line(line, [literal])
    assert "db-password" not in result
    assert literal not in result
    assert "postgresql://****@host/db" in result


def test_runner_masks_failure_summary_and_limits_line_length() -> None:
    output = (
        "FAILED tests/test_auth.py::test_login - AssertionError: known-fixture-password\n"
        "2 failed, 5 passed in 1.2s\n"
    )
    tail, summary, failures = summarize(output, ["known-fixture-password"])
    assert "2 failed" in summary
    assert failures == ["tests/test_auth.py::test_login :: AssertionError: [REDACTED]"]
    assert all(len(line) <= 300 for line in tail)


def test_runner_masks_long_encoded_values() -> None:
    encoded = "0123456789abcdef0123456789abcdef"
    assert encoded not in mask_line(f"value={encoded}", [])


def test_runner_redacts_multiline_sql_output() -> None:
    first = mask_line("E sqlalchemy [SQL: SELECT sensitive_column", [])
    second = mask_line("FROM private_table WHERE id = 1]", [])
    assert "SELECT" not in first
    assert "private_table" not in second
    assert "SQL statement redacted" in first
    assert "SQL statement redacted" in second
