"""iPhone to iPhone: restoring the old iPhone's backup onto a *new, not yet set up* iPhone.

This is the only place PhoneBridge writes to an iPhone, and it is fenced in on purpose:

- The target must still be on its setup screens (``setup_done`` is False), checked from the
  phone itself right before the restore starts. An iPhone in that state has nothing of the
  user's on it, so nothing is replaced. If the state can't be read, the restore is refused.
- The target must not be the iPhone the backup came from.
- The target's iOS must be the same as or newer than the backup's (iOS refuses otherwise).
- The user must have confirmed. The restore never removes files that aren't in the backup
  (``remove=False``) and works from a copy of the backup, so the PC backup is unchanged.
- The backup password, for an encrypted backup, is passed straight to the phone and never
  kept or logged.

Apple's Quick Start is the recommended way; this is the fallback when it can't be used.
No Qt here.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from phonebridge.backup.reader import BackupInfo, is_backup_folder
from phonebridge.domain import guidance
from phonebridge.domain.devices import IPhoneInfo, IPhoneStatus
from phonebridge.domain.guidance import Guidance, PhoneBridgeError
from phonebridge.services.backup_service import ProgressCallback, _looks_like_disconnect

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class NewIPhoneState:
    """Read from the target iPhone itself, right before restoring."""

    setup_done: bool | None
    ios_version: str | None


class IPhoneRestoreBackend(Protocol):
    async def state(self, udid: str) -> NewIPhoneState: ...

    async def restore(self, udid: str, backup_folder: Path, source_udid: str,
                      password: str | None, progress: ProgressCallback) -> None: ...


class RestoreInterrupted(PhoneBridgeError):
    """The new iPhone disconnected. It goes back to setup; restoring again is safe."""


class WrongRestorePassword(PhoneBridgeError):
    pass


def version_tuple(version: str | None) -> tuple[int, ...] | None:
    if not version:
        return None
    parts = []
    for part in version.split("."):
        if not part.isdigit():
            return None
        parts.append(int(part))
    return tuple(parts)


def restore_problems(backup: BackupInfo, new: IPhoneInfo | None,
                     state: NewIPhoneState | None = None) -> list[Guidance]:
    """Everything that stops a safe restore, most important first. Empty means go.

    ``state``, when given, is the phone's live answer and wins over the polled ``new``.
    """
    if new is None:
        return [guidance.NEW_IPHONE_NOT_FOUND]
    if backup.udid and new.udid == backup.udid:
        return [guidance.RESTORE_ONTO_OLD_IPHONE]
    problems: list[Guidance] = []
    if not is_backup_folder(backup.folder):
        problems.append(guidance.RESTORE_BACKUP_INCOMPLETE)
    if new.status is not IPhoneStatus.READY:
        problems.append(new.guidance or guidance.NEW_IPHONE_NOT_TRUSTED)
        return problems
    setup_done = state.setup_done if state is not None else new.setup_done
    if setup_done is True:
        problems.append(guidance.NEW_IPHONE_ALREADY_SET_UP)
    elif setup_done is None:
        problems.append(guidance.NEW_IPHONE_SETUP_UNKNOWN)
    target = version_tuple(state.ios_version if state is not None else new.ios_version)
    source = version_tuple(backup.ios_version)
    if target is not None and source is not None and target < source:
        problems.append(guidance.NEW_IPHONE_TOO_OLD)
    return problems


class RestoreService:
    def __init__(self, backend: IPhoneRestoreBackend):
        self.backend = backend

    async def run(self, backup: BackupInfo, new: IPhoneInfo, password: str | None,
                  progress: ProgressCallback, *, user_confirmed: bool) -> None:
        if not user_confirmed:
            raise PermissionError("Restoring onto an iPhone needs the user's confirmation")
        if backup.encrypted and not password:
            raise PhoneBridgeError(guidance.BACKUP_PASSWORD_NEEDED)
        # Ask the phone itself, not the last poll: it might have been set up meanwhile.
        try:
            state = await self.backend.state(new.udid)
        except Exception as exc:  # noqa: BLE001 - can't confirm, so don't write
            log.warning("Couldn't read the new iPhone's setup state: %s", exc)
            state = NewIPhoneState(None, None)
        problems = restore_problems(backup, new, state)
        if problems:
            log.warning("Restore refused: %s", problems[0].title)
            raise PhoneBridgeError(problems[0])
        log.info("Restoring backup %s (iOS %s) onto new iPhone %s (iOS %s)", backup.folder.name,
                 backup.ios_version, new.udid, state.ios_version)
        try:
            await self.backend.restore(new.udid, backup.folder, backup.folder.name, password,
                                       progress)
        except PhoneBridgeError:
            raise
        except (ConnectionError, EOFError) as exc:
            log.warning("Restore interrupted: %s", exc)
            raise RestoreInterrupted(guidance.RESTORE_INTERRUPTED, str(exc)) from exc
        except Exception as exc:
            if _looks_like_disconnect(exc):
                log.warning("Restore interrupted: %s", exc)
                raise RestoreInterrupted(guidance.RESTORE_INTERRUPTED, str(exc)) from exc
            if "password" in str(exc).lower():
                log.info("The new iPhone rejected the backup password")
                raise WrongRestorePassword(guidance.RESTORE_WRONG_PASSWORD) from None
            log.exception("Restore failed")
            raise PhoneBridgeError(guidance.RESTORE_FAILED, str(exc)) from exc
        log.info("Restore finished; the new iPhone restarts to finish setup")
