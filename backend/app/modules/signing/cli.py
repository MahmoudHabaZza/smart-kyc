"""Operator CLI for generating and inspecting Ed25519 signing keys.

Run as ``python -m app.modules.signing.cli generate --kid <kid>``. The private
key is printed once; copy it into ``SIGNING_KEYS`` in the deployment secret
store and keep it out of logs and source control.
"""

from __future__ import annotations

import argparse
import json

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.modules.signing.keycodec import b64url, validate_kid
from app.modules.signing.keys import get_key_ring


def _generate(kid: str) -> dict[str, str]:
    """Create one raw 32-byte Ed25519 key pair in base64url form."""
    private_key = Ed25519PrivateKey.generate()
    return {
        "kid": validate_kid(kid),
        "private_key_b64url": b64url(private_key.private_bytes_raw()),
        "public_key_b64url": b64url(private_key.public_key().public_bytes_raw()),
    }


def main(argv: list[str] | None = None) -> int:
    """Parse arguments and print JSON for the requested operation."""
    parser = argparse.ArgumentParser(description="Manage Ed25519 decision signing keys.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    generate_parser = subparsers.add_parser("generate", help="generate a new key pair")
    generate_parser.add_argument("--kid", required=True)
    subparsers.add_parser("show", help="print the active public JWKS")
    args = parser.parse_args(argv)

    if args.command == "generate":
        print(json.dumps(_generate(args.kid), indent=2))
        return 0
    if args.command == "show":
        print(json.dumps(get_key_ring().jwks(), indent=2))
        return 0
    parser.error("Unknown command")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
