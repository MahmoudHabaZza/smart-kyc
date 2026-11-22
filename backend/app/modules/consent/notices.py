"""Versioned consent/privacy notice texts.

Notices live in the repository, not in a database table, so a deployment's
localised text is reviewable in source control. Each language has a stable
content hash recorded with the applicant's consent.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from app.core.errors import AppError, ErrorCode

CONSENT_NOTICE_VERSION = "2026-01"

_NOTICE_TEXTS: dict[str, str] = {
    "ar": (
        "إخلاء الموافقة والخصوصية\n"
        "بموافقتك، تسمح للمنصة بمعالجة بياناتك الشخصية وصور مستنداتك للتحقق من هويتك "
        "لصالح البنك الذي طلب الخدمة. تُخزن البيانات مشفرة، ولا تستخدم إلا لأغراض التحقق "
        "والامتثال، ويمكنك سحب موافقتك بالتواصل مع البنك."
    ),
    "en": (
        "Consent and privacy notice\n"
        "By accepting, you allow the platform to process your personal data and document "
        "images to verify your identity for the bank that requested the service. Data is "
        "stored encrypted and used only for verification and compliance purposes; you may "
        "withdraw consent by contacting the bank."
    ),
}


@dataclass(frozen=True)
class ConsentNotice:
    """A localised, versioned notice with a verifiable content hash."""

    version: str
    language: str
    text: str
    content_hash: str


def notice_content_hash(version: str, language: str, text: str) -> str:
    """Return the canonical SHA-256 hash of a versioned notice."""
    canonical = f"{version}\n{language}\n{text}".encode()
    return hashlib.sha256(canonical).hexdigest()


def get_notice(language: str) -> ConsentNotice:
    """Return the current notice in ``language`` or fail with a stable code."""
    normalized = language.strip().lower()
    text = _NOTICE_TEXTS.get(normalized)
    if text is None:
        raise AppError(
            ErrorCode.INVALID_LANGUAGE,
            "Language must be 'ar' or 'en'.",
            details={"errors": [{"field": "lang", "code": "INVALID_LANGUAGE"}]},
        )
    return ConsentNotice(
        version=CONSENT_NOTICE_VERSION,
        language=normalized,
        text=text,
        content_hash=notice_content_hash(CONSENT_NOTICE_VERSION, normalized, text),
    )
