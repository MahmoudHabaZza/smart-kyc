"""SSRF guards for bank callback URLs.

Validation happens when the URL is stored and again immediately before each
send. The second check resolves DNS afresh and the request is then made to the
validated IP while preserving the original HTTP ``Host`` header and TLS SNI,
which prevents DNS rebinding between validation and connection.
"""

from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

from app.core.config import get_settings
from app.core.errors import AppError, ErrorCode

_ALLOWED_SCHEMES = frozenset({"http", "https"})


class UnsafeCallbackError(Exception):
    """Raised when a callback target fails pre-send validation."""


@dataclass(frozen=True)
class CallbackTarget:
    """A validated destination pinned to one resolved IP address."""

    host: str
    port: int
    pinned_ip: str
    scheme: str
    send_url: str
    host_header: str


def _private_hosts_allowed() -> bool:
    """Private-host callbacks are only acceptable in local development."""
    return get_settings().callback_allow_private_hosts


def _parse(value: str) -> tuple[str, str, int, str, str]:
    try:
        parsed = urlsplit(value)
    except ValueError as exc:
        msg = "Callback URL is malformed."
        raise AppError(ErrorCode.CALLBACK_UNSAFE, msg, status_code=400) from exc
    # Plain HTTP is only usable against a local mock receiver in development.
    # The setting validator refuses CALLBACK_ALLOW_PRIVATE_HOSTS elsewhere; this
    # transport check independently refuses cleartext callbacks there too.
    allowed = (
        _ALLOWED_SCHEMES if get_settings().environment == "development" else frozenset({"https"})
    )
    if parsed.scheme not in allowed or not parsed.hostname:
        msg = "Callback URL must be an absolute https URL."
        raise AppError(ErrorCode.CALLBACK_UNSAFE, msg, status_code=400)
    if parsed.username is not None or parsed.password is not None or parsed.fragment:
        msg = "Callback URL must not contain credentials or a fragment."
        raise AppError(ErrorCode.CALLBACK_UNSAFE, msg, status_code=400)
    host = parsed.hostname
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as exc:
        msg = "Callback URL port is invalid."
        raise AppError(ErrorCode.CALLBACK_UNSAFE, msg, status_code=400) from exc
    if not 1 <= port <= 65535:
        msg = "Callback URL port is out of range."
        raise AppError(ErrorCode.CALLBACK_UNSAFE, msg, status_code=400)
    return parsed.scheme, host, port, parsed.path or "/", parsed.query


def _assert_public_ip(candidate: ipaddress.IPv4Address | ipaddress.IPv6Address) -> None:
    if _private_hosts_allowed():
        return
    # ``is_global`` rejects loopback, private, link-local, multicast, reserved
    # and unspecified addresses on both IP versions.
    if not candidate.is_global:
        msg = "Callback URL must resolve to a public IP address."
        raise AppError(ErrorCode.CALLBACK_UNSAFE, msg, status_code=400)


def validate_callback_url_for_storage(value: str) -> str:
    """Reject unsafe callback URLs before they are persisted on a bank."""
    _scheme, host, _port, _path, _query = _parse(value)
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        # Hostnames are fully validated and pinned immediately before each send.
        return value
    _assert_public_ip(literal)
    return value


def resolve_callback_target(value: str) -> CallbackTarget:
    """Resolve and validate a callback URL, returning a pinned send target."""
    scheme, host, port, path, query = _parse(value)
    try:
        literal = ipaddress.ip_address(host)
        addresses = [literal]
    except ValueError:
        try:
            records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            msg = "Callback URL hostname could not be resolved."
            raise UnsafeCallbackError(msg) from exc
        addresses = list({ipaddress.ip_address(record[4][0]) for record in records})
        if not addresses:
            msg = "Callback URL hostname has no address records."
            raise UnsafeCallbackError(msg) from None
    for address in addresses:
        try:
            _assert_public_ip(address)
        except AppError as exc:
            raise UnsafeCallbackError(str(exc)) from exc
    pinned = addresses[0]
    formatted = f"[{pinned}]" if pinned.version == 6 else str(pinned)
    send_url = urlunsplit((scheme, f"{formatted}:{port}", path, query, ""))
    host_header = host if port in (80, 443) else f"{host}:{port}"
    return CallbackTarget(
        host=host,
        port=port,
        pinned_ip=str(pinned),
        scheme=scheme,
        send_url=send_url,
        host_header=host_header,
    )
