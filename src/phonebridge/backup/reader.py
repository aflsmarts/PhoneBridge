"""Opening a backup folder and getting files out of it, encrypted or not.

Usage::

    with open_backup(folder, password=password) as backup:
        for entry in backup.manifest.files("CameraRollDomain", path_prefix="Media/DCIM/"):
            backup.extract(entry, target_folder / entry.name)

The password is passed straight to the decryption library and is never stored, logged or
written anywhere by PhoneBridge.
"""

from __future__ import annotations

import logging
import os
import plistlib
import shutil
import sqlite3
import tempfile
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol

from phonebridge.backup.manifest import BackupEntry, Manifest, ManifestError
from phonebridge.domain import guidance
from phonebridge.domain.guidance import PhoneBridgeError

log = logging.getLogger(__name__)


class BackupPasswordRequired(Exception):
    """The backup is encrypted and no password was given."""


class NotABackupError(Exception):
    """The folder doesn't contain an iPhone backup."""


@dataclass(frozen=True)
class BackupInfo:
    folder: Path
    encrypted: bool
    device_name: str | None = None
    product_type: str | None = None
    ios_version: str | None = None
    udid: str | None = None
    last_backup: datetime | None = None


def _load_plist(path: Path) -> dict:
    try:
        with path.open("rb") as handle:
            data = plistlib.load(handle)
    except (OSError, plistlib.InvalidFileException, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def is_backup_folder(folder: Path) -> bool:
    return (folder / "Manifest.plist").is_file() and (folder / "Manifest.db").is_file()


def read_backup_info(folder: Path) -> BackupInfo:
    """Read basic facts about a backup without needing its password."""
    if not is_backup_folder(folder):
        raise NotABackupError(f"No iPhone backup in {folder}")
    manifest = _load_plist(folder / "Manifest.plist")
    info = _load_plist(folder / "Info.plist")
    lockdown = manifest.get("Lockdown", {}) if isinstance(manifest.get("Lockdown"), dict) else {}
    last = info.get("Last Backup Date")
    return BackupInfo(
        folder=folder,
        encrypted=bool(manifest.get("IsEncrypted")),
        device_name=info.get("Device Name") or lockdown.get("DeviceName"),
        product_type=info.get("Product Type") or lockdown.get("ProductType"),
        ios_version=info.get("Product Version") or lockdown.get("ProductVersion"),
        udid=info.get("Unique Identifier") or lockdown.get("UniqueDeviceID"),
        last_backup=last if isinstance(last, datetime) else None,
    )


def _apply_times(path: Path, entry: BackupEntry) -> None:
    """Give the extracted copy the original file's modification time."""
    modified = entry.metadata.modified
    if modified is not None:
        stamp = modified.timestamp()
        os.utime(path, (stamp, stamp))


class Backup(Protocol):
    info: BackupInfo
    manifest: Manifest

    def extract(self, entry: BackupEntry, destination: Path) -> Path: ...

    def close(self) -> None: ...


class _BaseBackup:
    info: BackupInfo
    manifest: Manifest

    def __enter__(self):
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def close(self) -> None:  # pragma: no cover - overridden
        raise NotImplementedError

    @staticmethod
    def _prepare_destination(destination: Path) -> Path:
        if destination.exists():
            raise FileExistsError(f"Refusing to overwrite {destination}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        return destination.with_name(destination.name + ".partial")


class PlainBackup(_BaseBackup):
    """An unencrypted backup: files are stored as-is under their hashed names."""

    def __init__(self, info: BackupInfo):
        self.info = info
        self.manifest = Manifest(info.folder / "Manifest.db")

    def extract(self, entry: BackupEntry, destination: Path) -> Path:
        source = self.info.folder / entry.stored_path
        if not source.is_file():
            raise FileNotFoundError(f"{entry.domain}/{entry.relative_path} is missing from the backup")
        partial = self._prepare_destination(destination)
        shutil.copyfile(source, partial)
        os.replace(partial, destination)
        _apply_times(destination, entry)
        return destination

    def close(self) -> None:
        self.manifest.close()


class EncryptedBackupReader(_BaseBackup):
    """An encrypted backup, decrypted on the fly with iphone_backup_decrypt."""

    def __init__(self, info: BackupInfo, password: str):
        from iphone_backup_decrypt import EncryptedBackup
        from iphone_backup_decrypt.exceptions import IncorrectPassphraseError

        self.info = info
        self._index_dir = Path(tempfile.mkdtemp(prefix="phonebridge-index-"))
        try:
            self._backup = EncryptedBackup(backup_directory=str(info.folder), passphrase=password)
            index = self._index_dir / "Manifest.db"
            self._backup.save_manifest_file(str(index))
            self._allow_other_threads()
        except IncorrectPassphraseError as exc:
            self._cleanup_index()
            raise PhoneBridgeError(guidance.WRONG_BACKUP_PASSWORD) from exc
        except Exception:
            self._cleanup_index()
            raise
        self.manifest = Manifest(index)

    def _allow_other_threads(self) -> None:
        """The backup is opened on one worker thread and read on others (planning, the
        transfer). iphone_backup_decrypt keeps a thread-bound sqlite connection, so swap it
        for one that may be shared; :attr:`_lock` keeps access to it one thread at a time."""
        self._lock = threading.Lock()
        conn = getattr(self._backup, "_temp_manifest_db_conn", None)
        db_path = getattr(self._backup, "_temp_decrypted_manifest_db_path", None)
        if conn is not None and db_path:
            conn.close()
            self._backup._temp_manifest_db_conn = sqlite3.connect(db_path, check_same_thread=False)

    def extract(self, entry: BackupEntry, destination: Path) -> Path:
        partial = self._prepare_destination(destination)
        # Files with no encryption key (empty files) can't go through the decryptor.
        if not entry.metadata.encrypted:
            partial.write_bytes(b"")
        else:
            with self._lock:
                self._backup.extract_file(
                    relative_path=entry.relative_path,
                    domain_like=entry.domain,
                    output_filename=str(partial),
                )
        os.replace(partial, destination)
        _apply_times(destination, entry)
        return destination

    def _cleanup_index(self) -> None:
        shutil.rmtree(self._index_dir, ignore_errors=True)

    def close(self) -> None:
        try:
            self.manifest.close()
            backup = getattr(self, "_backup", None)
            if backup is not None:
                # Closes the library's connection and removes its own temporary copy. This
                # must come first: Windows can't delete a file sqlite still has open.
                backup._cleanup()
        finally:
            # The decrypted index lists file names; don't leave it behind.
            self._cleanup_index()


def open_backup(folder: Path, password: str | None = None) -> PlainBackup | EncryptedBackupReader:
    """Open a backup folder. Raises :class:`BackupPasswordRequired` if a password is needed."""
    info = read_backup_info(folder)
    if not info.encrypted:
        return PlainBackup(info)
    if not password:
        raise BackupPasswordRequired()
    log.info("Opening encrypted backup in %s", folder)  # Never log the password.
    try:
        return EncryptedBackupReader(info, password)
    except ManifestError:
        raise
