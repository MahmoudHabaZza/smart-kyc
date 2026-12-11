"""Print configuration text with credential-like values masked."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

_SENSITIVE_KEY = re.compile(
    r"PASSWORD|PASSWD|SECRET|TOKEN|KEY|DSN|CREDENTIAL|SIGNING|HMAC", re.IGNORECASE
)
_ASSIGNMENT = re.compile(
    r"^(?P<prefix>\s*(?:-\s*)?)(?P<key>[A-Za-z_][A-Za-z0-9_.-]*)(?P<sep>\s*:\s*|\s*=\s*)(?P<value>.*?)(?P<ending>\r?\n)?$"
)
_URL_USERINFO = re.compile(r"(\b[a-zA-Z][a-zA-Z0-9+.-]*://)[^/@\s]+@")
_LONG_BINARY = re.compile(
    r"(?<![A-Za-z0-9])[A-Fa-f0-9]{24,}(?![A-Za-z0-9])"
    r"|(?<![A-Za-z0-9])[A-Za-z0-9+/]{24,}={0,2}(?![A-Za-z0-9])"
)
_PEM_BEGIN = re.compile(r"-----BEGIN [^-]+-----")
_PEM_END = re.compile(r"-----END [^-]+-----")


def _mask_value(value: str) -> str:
    value = _URL_USERINFO.sub(r"\1****@", value)
    return _LONG_BINARY.sub("[REDACTED]", value)


def mask_text(content: str) -> str:
    """Mask sensitive assignments, URL credentials and long encoded values."""
    result: list[str] = []
    block_indent: int | None = None
    pem_active = False

    for line in content.splitlines(keepends=True):
        raw = line.rstrip("\r\n")
        ending = line[len(raw) :]
        indent = len(raw) - len(raw.lstrip())

        if pem_active:
            if _PEM_END.search(raw):
                result.append("[REDACTED]" + ending)
                pem_active = False
            else:
                result.append("[REDACTED]" + ending)
            continue

        if block_indent is not None:
            if not raw.strip():
                result.append(ending)
                continue
            if indent > block_indent:
                result.append(raw[:indent] + "[REDACTED]" + ending)
                continue
            block_indent = None

        match = _ASSIGNMENT.match(line)
        if match is None:
            result.append(_mask_value(line))
            continue

        key = match.group("key")
        value = match.group("value")
        prefix = match.group("prefix") + key + match.group("sep")
        if _SENSITIVE_KEY.search(key):
            if _PEM_BEGIN.search(value) and not _PEM_END.search(value):
                result.append(prefix + "[REDACTED]" + ending)
                pem_active = True
            else:
                result.append(prefix + "[REDACTED]" + ending)
                if value.strip() in {"|", ">", "|-", ">-", "|+", ">+"}:
                    block_indent = indent
            continue

        safe_value = _mask_value(value)
        result.append(prefix + safe_value + ending)
        if _PEM_BEGIN.search(value) and not _PEM_END.search(value):
            pem_active = True

    return "".join(result)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    print(mask_text(args.file.read_text(encoding="utf-8")), end="")


if __name__ == "__main__":
    main()
