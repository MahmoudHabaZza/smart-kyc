"""Public key publication for banks that verify signed decisions."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.modules.signing.keys import get_key_ring

router = APIRouter(tags=["signing"])


@router.get(
    "/.well-known/ekyc-keys",
    summary="Published Ed25519 public keys",
)
async def ekyc_keys() -> dict[str, list[dict[str, Any]]]:
    """Return the JWKS; retired keys remain listed until explicitly removed."""
    return get_key_ring().jwks()
