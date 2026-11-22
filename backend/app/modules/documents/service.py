"""Tenant- and role-controlled access to decrypted document bytes."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import AuditAction, AuditActorType
from app.core.errors import AppError, ErrorCode, TenantAccessDeniedError
from app.db.tenancy import platform_scope, tenant_scope
from app.modules.audit.service import record
from app.modules.cases.models import Document
from app.storage.service import EncryptedFileStore


class DocumentActorKind(StrEnum):
    """Actor categories allowed to request document bytes internally."""

    BANK_REVIEWER = "bank_reviewer"
    CLIENT = "client"
    SYSTEM = "system"


@dataclass(frozen=True)
class DocumentActor:
    """Caller identity supplied by an authenticated service, never by a body."""

    kind: DocumentActorKind
    bank_id: uuid.UUID | None = None
    actor_id: uuid.UUID | None = None


@dataclass(frozen=True)
class DocumentAccess:
    """Decrypted bytes plus the minimal metadata needed by callers."""

    content: bytes
    document_id: uuid.UUID
    case_id: uuid.UUID
    content_type: str


class DocumentService:
    """Internal service; callers remain responsible for authentication."""

    def __init__(self, store: EncryptedFileStore) -> None:
        self.store = store

    async def read_content(
        self,
        session: AsyncSession,
        document_id: uuid.UUID,
        actor: DocumentActor,
    ) -> DocumentAccess:
        """Return decrypted bytes only for a same-bank reviewer."""
        with platform_scope():
            document = await session.get(Document, document_id)
        if document is None:
            raise AppError(ErrorCode.NOT_FOUND, "Document not found.", status_code=404)

        if actor.bank_id != document.bank_id:
            raise TenantAccessDeniedError()
        if actor.kind is not DocumentActorKind.BANK_REVIEWER or actor.actor_id is None:
            raise AppError(
                ErrorCode.FORBIDDEN,
                "This actor may not read document content.",
                status_code=403,
            )

        with tenant_scope(document.bank_id):
            content = await self.store.read(document.storage_key, document.key_version)
            await record(
                session,
                action=AuditAction.DOCUMENT_ACCESSED,
                target_type="document",
                target_id=document.id,
                bank_id=document.bank_id,
                actor_type=AuditActorType.USER,
                actor_id=actor.actor_id,
                metadata={
                    "document_kind": document.kind.value,
                    "version": document.version,
                    "key_version": document.key_version,
                },
            )
        return DocumentAccess(
            content=content,
            document_id=document.id,
            case_id=document.case_id,
            content_type=document.content_type,
        )
