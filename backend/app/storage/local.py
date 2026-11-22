"""Local-filesystem implementation of :class:`FileStorage`."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

from app.storage.base import FileStorage


class LocalFileSystemStorage(FileStorage):
    """Store opaque keys beneath a configured root directory.

    No HTTP route serves this directory. Keys are validated so a caller cannot
    escape the root with ``..`` or an absolute path.
    """

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    def _resolve(self, key: str) -> Path:
        if not key or key.startswith(("/", "\\")) or "\x00" in key:
            raise ValueError("Invalid storage key.")
        relative = Path(key)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("Invalid storage key.")
        root = self.root.resolve()
        target = (root / relative).resolve()
        if target == root or not target.is_relative_to(root):
            raise ValueError("Invalid storage key.")
        return target

    def put(self, key: str, data: bytes) -> None:
        target = self._resolve(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def get(self, key: str) -> bytes:
        return self._resolve(key).read_bytes()

    def delete(self, key: str) -> None:
        self._resolve(key).unlink(missing_ok=True)

    def exists(self, key: str) -> bool:
        return self._resolve(key).is_file()

    def iter_keys(self) -> Iterator[tuple[str, datetime]]:
        if not self.root.exists():
            return
        root = self.root.resolve()
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            stat = path.stat()
            yield path.relative_to(root).as_posix(), datetime.fromtimestamp(stat.st_mtime, UTC)
