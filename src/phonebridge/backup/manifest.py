"""Reading an iPhone backup's file index (``Manifest.db``).

Every file in an iTunes-style backup is stored under a hashed name. ``Manifest.db`` maps
each one back to its iOS *domain* (e.g. ``CameraRollDomain``) and *relative path*
(e.g. ``Media/DCIM/100APPLE/IMG_0001.HEIC``). Its ``Files.file`` column holds a binary
plist (an NSKeyedArchiver ``MBFile``) with the size and timestamps.

The database is always opened read-only: PhoneBridge never changes a backup.
"""

from __future__ import annotations

import plistlib
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

# Values of the Files.flags column.
FLAG_FILE = 1
FLAG_DIRECTORY = 2
FLAG_SYMLINK = 4


class ManifestError(Exception):
    """The backup index is missing, damaged or not a Manifest.db."""


@dataclass(frozen=True)
class FileMetadata:
    size: int = 0
    modified: datetime | None = None
    created: datetime | None = None
    protection_class: int | None = None
    encrypted: bool = False


@dataclass(frozen=True)
class BackupEntry:
    file_id: str  # SHA-1 of "domain-relativePath"; also the file's name inside the backup.
    domain: str
    relative_path: str
    flags: int
    metadata: FileMetadata

    @property
    def is_file(self) -> bool:
        return self.flags == FLAG_FILE

    @property
    def size(self) -> int:
        return self.metadata.size

    @property
    def name(self) -> str:
        return self.relative_path.rsplit("/", 1)[-1]

    @property
    def stored_path(self) -> str:
        """Location inside the backup folder, e.g. ``ab/ab12…``."""
        return f"{self.file_id[:2]}/{self.file_id}"


def _timestamp(value: object) -> datetime | None:
    if isinstance(value, int | float) and value > 0:
        try:
            return datetime.fromtimestamp(value, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    return None


def parse_file_metadata(blob: bytes | None) -> FileMetadata:
    """Decode the NSKeyedArchiver ``MBFile`` plist stored in ``Files.file``.

    Missing or malformed blobs give empty metadata rather than an error: a single odd
    entry must never stop a whole transfer.
    """
    if not blob:
        return FileMetadata()
    try:
        archive = plistlib.loads(blob)
        objects = archive["$objects"]
        root = objects[archive["$top"]["root"].data]
    except (plistlib.InvalidFileException, KeyError, IndexError, TypeError, AttributeError,
            ValueError):
        return FileMetadata()
    if not isinstance(root, dict):
        return FileMetadata()
    try:
        size = int(root.get("Size", 0) or 0)
    except (TypeError, ValueError):
        size = 0
    return FileMetadata(
        size=max(size, 0),
        modified=_timestamp(root.get("LastModified")),
        created=_timestamp(root.get("Birth")),
        protection_class=root.get("ProtectionClass"),
        encrypted="EncryptionKey" in root,
    )


def _like_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class Manifest:
    """Read-only queries over a (decrypted) ``Manifest.db``."""

    def __init__(self, db_path: Path):
        if not db_path.is_file():
            raise ManifestError(f"Manifest database not found: {db_path}")
        uri = f"{db_path.resolve().as_uri()}?mode=ro"
        try:
            self._conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
            self._conn.execute("SELECT fileID, domain, relativePath, flags, file FROM Files LIMIT 1")
        except sqlite3.DatabaseError as exc:
            raise ManifestError("This backup's file index can't be read.") from exc
        self.path = db_path

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> Manifest:
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def _rows(self, where: str, params: tuple) -> Iterator[BackupEntry]:
        query = (
            "SELECT fileID, domain, relativePath, flags, file FROM Files "
            f"WHERE {where} ORDER BY domain, relativePath"
        )
        try:
            cursor = self._conn.execute(query, params)
        except sqlite3.DatabaseError as exc:
            raise ManifestError("This backup's file index can't be read.") from exc
        for file_id, domain, relative_path, flags, blob in cursor:
            yield BackupEntry(
                file_id=file_id,
                domain=domain,
                relative_path=relative_path or "",
                flags=int(flags or 0),
                metadata=parse_file_metadata(blob),
            )

    def files(
        self,
        domain: str | None = None,
        *,
        domain_prefix: str | None = None,
        path_prefix: str | None = None,
    ) -> Iterator[BackupEntry]:
        """Regular files, optionally limited to a domain (exact or prefix) and path prefix."""
        clauses = ["flags = ?"]
        params: list[object] = [FLAG_FILE]
        if domain is not None:
            clauses.append("domain = ?")
            params.append(domain)
        if domain_prefix is not None:
            clauses.append("domain LIKE ? ESCAPE '\\'")
            params.append(_like_escape(domain_prefix) + "%")
        if path_prefix is not None:
            clauses.append("relativePath LIKE ? ESCAPE '\\'")
            params.append(_like_escape(path_prefix) + "%")
        return self._rows(" AND ".join(clauses), tuple(params))

    def find(self, domain: str, relative_path: str) -> BackupEntry | None:
        rows = self._rows("domain = ? AND relativePath = ? AND flags = ?",
                          (domain, relative_path, FLAG_FILE))
        return next(rows, None)

    def domains(self) -> dict[str, int]:
        """Number of files in each domain."""
        cursor = self._conn.execute(
            "SELECT domain, COUNT(*) FROM Files WHERE flags = ? GROUP BY domain", (FLAG_FILE,)
        )
        return dict(cursor.fetchall())
