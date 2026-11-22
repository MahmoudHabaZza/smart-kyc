"""Internal document access services (no public file-serving endpoint)."""

from app.modules.documents.service import DocumentAccess, DocumentActor, DocumentActorKind

__all__ = ["DocumentAccess", "DocumentActor", "DocumentActorKind"]
