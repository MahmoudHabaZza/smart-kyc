"""Print configuration text with credential-like values masked."""

from __future__ import annotations

import argparse
import ast
import io
import re
import tokenize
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


def outline_python(content: str) -> str:
    """Keep Python structure while replacing every string/bytes literal.

    Token replacement covers ordinary, bytes, docstring and f-string literal
    text. Parsing first ensures malformed input is not presented as an outline.
    """
    ast.parse(content)
    lines = content.splitlines(keepends=True)
    offsets: list[int] = []
    total = 0
    for line in lines:
        offsets.append(total)
        total += len(line)

    edits: list[tuple[int, int, str]] = []
    for token in tokenize.generate_tokens(io.StringIO(content).readline):
        if token.type == tokenize.STRING:
            start = offsets[token.start[0] - 1] + token.start[1]
            end = offsets[token.end[0] - 1] + token.end[1]
            edits.append((start, end, '"…"'))
        elif token.type == getattr(tokenize, "FSTRING_MIDDLE", -1):
            start = offsets[token.start[0] - 1] + token.start[1]
            end = offsets[token.end[0] - 1] + token.end[1]
            edits.append((start, end, "…"))

    outlined = content
    for start, end, replacement in reversed(edits):
        outlined = outlined[:start] + replacement + outlined[end:]
    return outlined


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--outline", action="store_true", help="Outline Python source literals")
    args = parser.parse_args()
    content = args.file.read_text(encoding="utf-8")
    if args.outline or args.file.suffix.lower() == ".py":
        print(outline_python(content), end="")
    else:
        print(mask_text(content), end="")


if __name__ == "__main__":
    main()
