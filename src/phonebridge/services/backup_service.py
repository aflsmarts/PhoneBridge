"""Creating (and resuming) a local iPhone backup.

The service is independent of Qt and of pymobiledevice3: it talks to the phone through the
:class:`IPhoneBackupBackend` protocol, which ``devices/iphone_backup.py`` implements.

Resume: iPhone backups are incremental. If a backup is interrupted (cable pulled, PC
asleep), the session file says so and the next run continues into the same folder instead
of starting from scratch.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Protocol

from phonebridge.backup.reader import BackupInfo, is_backup_folder, read_backup_info
from phonebridge.domain import guidance
from phonebridge.domain.guidance import PhoneBridgeError

log = logging.getLogger(__name__)

ProgressCallback = Callable[[float], None]  # 0-100
SPACE_MARGIN = 1.1  # Ask for 10% more than the estimate.


class BackupState(Enum):
    NONE = "none"
    IN_PROGRESS = "in_progress"  # Started but not finished: the next run resumes.
    COMPLETE = "complete"


@dataclass(frozen=True)
class DeviceBackupFacts:
    will_encrypt: bool
    used_bytes: int | None  # Space used on the iPhone, if it told us.


class IPhoneBackupBackend(Protocol):
    async def facts(self, udid: str) -> DeviceBackupFacts: ...

    async def backup(
        self, udid: str, directory: Path, full: bool, progress: ProgressCallback
    ) -> None: ...


class BackupInterrupted(PhoneBridgeError):
    """The connection dropped during the backup. Resuming is safe."""


@dataclass(frozen=True)
class BackupPlan:
    udid: str
    root: Path  # pymobiledevice3 writes into root/<udid>
    will_encrypt: bool
    resume: bool  # True: continue/update the backup already in the folder (incremental).
    previous: BackupState
    estimated_bytes: int | None
    free_bytes: int

    @property
    def folder(self) -> Path:
        return self.root / self.udid

    @property
    def enough_space(self) -> bool:
        if self.estimated_bytes is None:
            return True
        return self.free_bytes >= self.estimated_bytes


def _folder_size(folder: Path) -> int:
    total = 0
    for dirpath, _dirs, files in os.walk(folder):
        for name in files:
            try:
                total += (Path(dirpath) / name).stat().st_size
            except OSError:
                pass
    return total


class SessionStore:
    """Small JSON file remembering backup progress per iPhone. Never holds secrets."""

    def __init__(self, work_dir: Path):
        self.work_dir = work_dir

    def _path(self, udid: str) -> Path:
        return self.work_dir / "sessions" / f"{udid}.json"

    def load(self, udid: str) -> dict:
        try:
            return json.loads(self._path(udid).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def save(self, udid: str, data: dict) -> None:
        path = self._path(udid)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
        os.replace(tmp, path)  # Atomic: a crash never leaves a half-written file.

    def backup_state(self, udid: str) -> BackupState:
        value = self.load(udid).get("backup", {}).get("state", BackupState.NONE.value)
        try:
            return BackupState(value)
        except ValueError:
            return BackupState.NONE

    def set_backup_state(self, udid: str, state: BackupState, **extra) -> None:
        data = self.load(udid)
        backup = data.setdefault("backup", {})
        backup["state"] = state.value
        backup[f"{state.value}_at"] = datetime.now(timezone.utc).isoformat()
        backup.update(extra)
        self.save(udid, data)


class BackupService:
    def __init__(
        self,
        backend: IPhoneBackupBackend,
        work_dir: Path,
        disk_free: Callable[[Path], int] = lambda p: shutil.disk_usage(p).free,
    ):
        self.backend = backend
        self.work_dir = work_dir
        self.sessions = SessionStore(work_dir)
        self._disk_free = disk_free

    def default_root(self) -> Path:
        return self.work_dir / "backups"

    def existing_backup(self, udid: str, root: Path | None = None) -> BackupInfo | None:
        """A finished backup of this iPhone from an earlier session, if there is one."""
        folder = (root or self.default_root()) / udid
        if self.sessions.backup_state(udid) is BackupState.COMPLETE and is_backup_folder(folder):
            return read_backup_info(folder)
        return None

    async def plan(self, udid: str, root: Path | None = None) -> BackupPlan:
        root = root or self.default_root()
        root.mkdir(parents=True, exist_ok=True)
        facts = await self.backend.facts(udid)
        folder = root / udid
        previous = self.sessions.backup_state(udid) if folder.is_dir() else BackupState.NONE
        resume = previous is not BackupState.NONE
        estimate = None
        if facts.used_bytes:
            estimate = int(facts.used_bytes * SPACE_MARGIN)
            if resume:
                estimate = max(0, estimate - _folder_size(folder))
        plan = BackupPlan(
            udid=udid,
            root=root,
            will_encrypt=facts.will_encrypt,
            resume=resume,
            previous=previous,
            estimated_bytes=estimate,
            free_bytes=self._disk_free(root),
        )
        log.info(
            "Backup plan: folder=%s encrypted=%s resume=%s estimate=%s free=%s",
            plan.folder, plan.will_encrypt, plan.resume, plan.estimated_bytes, plan.free_bytes,
        )
        return plan

    async def run(self, plan: BackupPlan, progress: ProgressCallback) -> BackupInfo:
        """Create or resume the backup. Raises :class:`PhoneBridgeError` with guidance."""
        self.sessions.set_backup_state(plan.udid, BackupState.IN_PROGRESS, folder=str(plan.folder))
        log.info("Starting %s backup of %s", "incremental" if plan.resume else "full", plan.udid)
        try:
            await self.backend.backup(plan.udid, plan.root, full=not plan.resume, progress=progress)
        except PhoneBridgeError:
            raise
        except (ConnectionError, OSError, EOFError) as exc:
            log.warning("Backup interrupted: %s", exc)
            raise BackupInterrupted(guidance.BACKUP_INTERRUPTED, str(exc)) from exc
        except Exception as exc:
            if _looks_like_disconnect(exc):
                log.warning("Backup interrupted: %s", exc)
                raise BackupInterrupted(guidance.BACKUP_INTERRUPTED, str(exc)) from exc
            log.exception("Backup failed")
            raise PhoneBridgeError(guidance.BACKUP_FAILED, str(exc)) from exc

        if not is_backup_folder(plan.folder):
            raise PhoneBridgeError(guidance.BACKUP_FAILED, "Backup finished without Manifest files")
        self.sessions.set_backup_state(plan.udid, BackupState.COMPLETE, folder=str(plan.folder))
        log.info("Backup complete in %s", plan.folder)
        return read_backup_info(plan.folder)

    def delete_backup(self, udid: str, folder: Path, *, user_confirmed: bool) -> None:
        """Delete the PC copy of a backup. Only ever called after the user has said yes.

        This touches files on the PC only; nothing on any phone is affected.
        """
        if not user_confirmed:
            raise PermissionError("Deleting a backup needs the user's confirmation")
        if not is_backup_folder(folder) and folder.exists():
            raise ValueError(f"{folder} doesn't look like a backup; refusing to delete it")
        if folder.exists():
            shutil.rmtree(folder)
        self.sessions.set_backup_state(udid, BackupState.NONE, deleted=str(folder))
        log.info("Deleted backup %s at the user's request", folder)


def _looks_like_disconnect(exc: BaseException) -> bool:
    names = {cls.__name__ for cls in type(exc).__mro__}
    return bool(names & {
        "ConnectionTerminatedError", "StreamClosedError", "ConnectionAbortedError",
        "DeviceNotFoundError", "NoDeviceConnectedError", "MuxException", "IncompleteReadError",
    })
