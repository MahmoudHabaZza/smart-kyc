"""Step 5 encrypted storage, document access and orphan-cleanup tests."""

from __future__ import annotations

import asyncio
import hashlib
import os
import uuid
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, UnidentifiedImageError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.enums import AuditAction, DocumentKind, DocumentStatus, Gender
from app.core.errors import AppError, CryptographyError, ErrorCode, TenantAccessDeniedError
from app.db.tenancy import platform_scope, tenant_scope
from app.modules.audit.models import AuditLog
from app.modules.cases.models import CaseStatus, Document, VerificationCase
from app.modules.documents.service import DocumentActor, DocumentActorKind, DocumentService
from app.modules.sessions.models import SessionStatus, VerificationSession
from app.storage.cleanup import delete_orphaned_files
from app.storage.envelope import decrypt_bytes, encrypt_bytes
from app.storage.local import LocalFileSystemStorage
from app.storage.service import EncryptedFileStore

_PLAINTEXT = b"secret-id-front-image-bytes"


def _key_ring(*secrets: str) -> dict[str, bytes]:
    return {
        f"v{index}": hashlib.sha256(secret.encode("utf-8")).digest()
        for index, secret in enumerate(secrets, start=1)
    }


def test_encryption_roundtrip_and_rotation_keeps_old_files_readable(tmp_path: Path) -> None:
    """A new master-key version must not make existing files unreadable."""
    old_ring = _key_ring("old-storage-master")
    new_ring = _key_ring("old-storage-master", "new-storage-master")
    stored_before = EncryptedFileStore(
        LocalFileSystemStorage(tmp_path), key_ring=old_ring, active_key_version="v1"
    )
    stored_after = EncryptedFileStore(
        LocalFileSystemStorage(tmp_path), key_ring=new_ring, active_key_version="v2"
    )
    bank_id, case_id = uuid.uuid4(), uuid.uuid4()

    old_file = asyncio.run(stored_before.write(bank_id, case_id, _PLAINTEXT))
    new_file = asyncio.run(stored_after.write(bank_id, case_id, b"new-key-bytes"))

    assert old_file.key_version == "v1"
    assert new_file.key_version == "v2"
    assert asyncio.run(stored_after.read(old_file.storage_key, "v1")) == _PLAINTEXT
    assert asyncio.run(stored_after.read(new_file.storage_key, "v2")) == b"new-key-bytes"


def test_encrypted_file_is_not_an_image_and_contains_no_plaintext(tmp_path: Path) -> None:
    """Ciphertext on disk is opaque and authenticated."""
    image = Image.new("RGB", (320, 240), "blue")
    buffer = BytesIO()
    image.save(buffer, format="JPEG")
    raw_image = buffer.getvalue()
    store = EncryptedFileStore(LocalFileSystemStorage(tmp_path))
    stored = asyncio.run(store.write(uuid.uuid4(), uuid.uuid4(), raw_image))
    on_disk = (tmp_path / stored.storage_key).read_bytes()

    assert raw_image not in on_disk
    assert not on_disk.startswith(b"\xff\xd8\xff")
    with pytest.raises(UnidentifiedImageError):
        Image.open(BytesIO(on_disk))
    assert asyncio.run(store.read(stored.storage_key, stored.key_version)) == raw_image
    with pytest.raises(CryptographyError, match="decrypt"):
        decrypt_bytes(on_disk[:-1], expected_version=stored.key_version)


def test_storage_key_leaks_no_filename_or_pii(tmp_path: Path) -> None:
    """Paths are bank/case identifiers plus a random UUID only."""
    store = EncryptedFileStore(LocalFileSystemStorage(tmp_path))
    bank_id, case_id = uuid.uuid4(), uuid.uuid4()
    key = store.new_storage_key(bank_id, case_id)

    parts = key.split("/")
    assert len(parts) == 3
    assert uuid.UUID(parts[0]) == bank_id
    assert uuid.UUID(parts[1]) == case_id
    assert uuid.UUID(parts[2])
    assert "secret" not in key.lower()
    assert "id-front.jpg" not in key.lower()
    assert encrypt_bytes(b"x").data.startswith(b"EKYCFS1")


async def _seed_document(
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
    store: EncryptedFileStore,
) -> dict[str, Any]:
    bank_id = seeded["bank_a"]
    written = await store.write(bank_id, uuid.uuid4(), _PLAINTEXT)
    async with session_factory() as session:
        with tenant_scope(bank_id):
            verification_session = VerificationSession(
                bank_id=bank_id,
                token_hash=uuid.uuid4().hex,
                status=SessionStatus.LINKED_TO_CASE,
                expires_at=datetime.now(UTC) + timedelta(minutes=10),
            )
            session.add(verification_session)
            await session.flush()
            case = VerificationCase(
                bank_id=bank_id,
                session_id=verification_session.id,
                status=CaseStatus.ID_VERIFICATION_IN_PROGRESS,
                full_name="Document Test",
                date_of_birth="1995-05-01",
                address="Cairo",
                national_id="29505011412379",
                national_id_blind_index=uuid.uuid4().hex,
                gender=Gender.MALE,
            )
            session.add(case)
            await session.flush()
            document = Document(
                bank_id=bank_id,
                case_id=case.id,
                kind=DocumentKind.ID_FRONT,
                storage_key=written.storage_key,
                key_version=written.key_version,
                content_type="image/jpeg",
                size_bytes=len(_PLAINTEXT),
                checksum_sha256=hashlib.sha256(_PLAINTEXT).hexdigest(),
                status=DocumentStatus.ACTIVE,
            )
            session.add(document)
            await session.commit()
    return {
        "bank_id": bank_id,
        "document_id": document.id,
        "storage_key": written.storage_key,
    }


async def test_document_service_enforces_tenant_and_role(
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
    document_store: EncryptedFileStore,
) -> None:
    """Same-bank reviewers may read; other-bank reviewers and clients may not."""
    data = await _seed_document(session_factory, seeded, document_store)
    service = DocumentService(document_store)

    async with session_factory() as session:
        allowed = await service.read_content(
            session,
            data["document_id"],
            DocumentActor(
                kind=DocumentActorKind.BANK_REVIEWER,
                bank_id=data["bank_id"],
                actor_id=seeded["reviewer_a"],
            ),
        )
        assert allowed.content == _PLAINTEXT
        assert allowed.case_id
        await session.commit()

    async with session_factory() as session:
        with pytest.raises(TenantAccessDeniedError):
            await service.read_content(
                session,
                data["document_id"],
                DocumentActor(
                    kind=DocumentActorKind.BANK_REVIEWER,
                    bank_id=seeded["bank_b"],
                    actor_id=seeded["reviewer_b"],
                ),
            )
        await session.rollback()

    async with session_factory() as session:
        with pytest.raises(AppError) as denied:
            await service.read_content(
                session,
                data["document_id"],
                DocumentActor(kind=DocumentActorKind.CLIENT, bank_id=data["bank_id"]),
            )
        assert denied.value.code is ErrorCode.FORBIDDEN
        await session.rollback()

    async with session_factory() as session:
        with platform_scope():
            actions = (await session.execute(select(AuditLog.action))).scalars().all()
        assert AuditAction.DOCUMENT_ACCESSED.value in actions


async def test_orphan_cleanup_deletes_only_older_files_without_rows(
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
    document_store: EncryptedFileStore,
) -> None:
    """The beat task removes stale orphans and keeps files with a DB row."""
    data = await _seed_document(session_factory, seeded, document_store)
    backend = document_store.backend
    bank_id = seeded["bank_a"]
    case_id = uuid.uuid4()
    orphan_key = document_store.new_storage_key(bank_id, case_id)
    backend.put(orphan_key, b"orphaned-encrypted-bytes")
    old = datetime.now(UTC) - timedelta(hours=2)
    for key in (data["storage_key"], orphan_key):
        path = backend.root / key
        os.utime(path, (old.timestamp(), old.timestamp()))

    async with session_factory() as session:
        deleted = await delete_orphaned_files(
            session, backend, older_than_seconds=60, now=datetime.now(UTC)
        )
        assert deleted == [orphan_key]
        await session.commit()

    assert not backend.exists(orphan_key)
    assert backend.exists(data["storage_key"])

    async with session_factory() as session:
        with platform_scope():
            actions = (await session.execute(select(AuditLog.action))).scalars().all()
        assert AuditAction.DOCUMENT_ORPHAN_DELETED.value in actions


def test_storage_master_key_is_configured_and_distinct() -> None:
    """The dedicated storage key is required and cannot reuse another secret."""
    settings = get_settings()
    assert settings.storage_master_keys
    assert settings.storage_active_key_version in settings.storage_master_keys
    assert not set(settings.storage_master_keys.values()) & {
        *settings.encryption_keys.values(),
        settings.blind_index_key,
        settings.audit_hmac_key,
    }


def test_storage_backend_rejects_traversal_keys(document_store: EncryptedFileStore) -> None:
    """Opaque keys must not escape the configured root."""
    backend = document_store.backend
    with pytest.raises(ValueError, match="Invalid storage key"):
        backend.put("../escape", b"bad")
    with pytest.raises(ValueError, match="Invalid storage key"):
        backend.get("/absolute")
