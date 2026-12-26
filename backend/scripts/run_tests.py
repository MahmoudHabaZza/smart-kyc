"""Run pytest while emitting only masked, bounded diagnostics."""

from __future__ import annotations

import contextlib
import io
import re
import sys
from pathlib import Path
from typing import Any

from scripts.safe_show import mask_text

_SENSITIVE_NAME = re.compile(
    r"PASSWORD|PASSWD|SECRET|TOKEN|KEY|CREDENTIAL|SIGNING|HMAC", re.IGNORECASE
)
_FAILURE_HEADER = re.compile(r"^FAILED\s+(\S+)\s+-\s+(.+)$")
_EXCEPTION = re.compile(r"^([A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception))(?::\s*(.*))?$")
_SQL_OUTPUT = re.compile(
    r"(?i)(\[SQL:|\bSELECT\b|\bINSERT\s+INTO\b|\bUPDATE\s+[a-z_]|\bDELETE\s+FROM\b|\bFROM\s+[a-z_]+)"
)


def _masked_values() -> list[str]:
    """Collect known fixture and settings credentials without displaying them."""
    values: set[str] = set()
    from scripts.test_secrets import Secret

    values.update(Secret.masked_values())
    try:
        from app.core.config import get_settings

        settings = get_settings()
        for name in type(settings).model_fields:
            if not _SENSITIVE_NAME.search(name):
                continue
            value: Any = getattr(settings, name)
            if isinstance(value, bytes):
                value = value.decode(errors="ignore")
            if isinstance(value, str) and value:
                values.add(value)
            elif isinstance(value, dict):
                values.update(str(item) for item in value.values() if item)
    except Exception:
        pass
    return sorted(values, key=len, reverse=True)


def mask_line(line: str, masked_values: list[str]) -> str:
    masked = mask_text(line)
    if _SQL_OUTPUT.search(masked):
        prefix = masked.split("[SQL:", 1)[0] if "[SQL:" in masked else ""
        return f"{prefix}[SQL statement redacted]"[:300]
    for value in masked_values:
        masked = masked.replace(value, "[REDACTED]")
    return masked[:300]


def summarize(output: str, masked_values: list[str]) -> tuple[list[str], str, list[str]]:
    lines = output.splitlines()
    safe_lines = [mask_line(line, masked_values) for line in lines]
    summary = next(
        (
            line
            for line in reversed(safe_lines)
            if re.search(r"\b\d+ (?:passed|failed|error|skipped)\b", line)
        ),
        "pytest summary unavailable",
    )
    failures: list[str] = []
    for index, line in enumerate(lines):
        match = _FAILURE_HEADER.match(line)
        if not match:
            continue
        test_name = mask_line(match.group(1), masked_values)
        exception_class = "UnknownException"
        message = ""
        for candidate in lines[index + 1 : index + 12]:
            exc = _EXCEPTION.match(candidate.strip())
            if exc:
                exception_class = exc.group(1)
                message = exc.group(2) or ""
                break
        inline = _EXCEPTION.match(match.group(2).strip())
        if inline:
            exception_class = inline.group(1)
            message = inline.group(2) or ""
        failures.append(
            f"{test_name} :: {exception_class}: {mask_line(message, masked_values)[:200]}"
        )
    return safe_lines[-40:], summary, failures


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    import os

    os.chdir(root)
    import pytest

    stdout = io.StringIO()
    stderr = io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        exit_code = int(pytest.main(["-q", "--tb=short", *sys.argv[1:]]))
    output = f"{stdout.getvalue()}\n{stderr.getvalue()}"
    tail, summary, failures = summarize(output, _masked_values())
    print("--- pytest output (masked, last 40 lines) ---")
    for line in tail:
        print(line)
    print("--- summary ---")
    print(summary)
    if failures:
        print("--- failing tests ---")
        for failure in failures:
            print(failure[:300])
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
