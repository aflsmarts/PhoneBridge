"""iPhone to iPhone: what the set-up screen shows. Pure Python (no Qt), unit-tested."""

from __future__ import annotations

from dataclasses import dataclass

from phonebridge.backup.reader import BackupInfo
from phonebridge.domain import guidance as messages
from phonebridge.domain.devices import IPhoneInfo, IPhoneStatus
from phonebridge.domain.guidance import Guidance
from phonebridge.services.restore_service import restore_problems


@dataclass(frozen=True)
class CheckRow:
    text: str
    ok: bool


@dataclass(frozen=True)
class RestoreModel:
    rows: list[CheckRow]
    can_restore: bool
    problem: Guidance | None  # The first thing to fix, shown as a banner.


def restore_model(backup: BackupInfo, new: IPhoneInfo | None) -> RestoreModel:
    problems = restore_problems(backup, new)
    version = backup.ios_version or "the backup's version"
    plugged = new is not None and messages.RESTORE_ONTO_OLD_IPHONE not in problems
    trusted = plugged and new.status is IPhoneStatus.READY
    rows = [
        CheckRow("The old iPhone's backup is complete",
                 messages.RESTORE_BACKUP_INCOMPLETE not in problems),
        CheckRow("The new iPhone is plugged in and trusts this PC", trusted),
        CheckRow("The new iPhone is still on its setup screens, so nothing on it is replaced",
                 trusted and new.is_fresh),
        CheckRow(f"The new iPhone has iOS {version} or newer",
                 trusted and messages.NEW_IPHONE_TOO_OLD not in problems
                 and new.ios_version is not None),
    ]
    return RestoreModel(rows, not problems, problems[0] if problems else None)


def backup_line(backup: BackupInfo) -> str:
    name = backup.device_name or "the old iPhone"
    when = f" on {backup.last_backup:%d %B %Y at %H:%M}" if backup.last_backup else ""
    lock = "encrypted" if backup.encrypted else "not encrypted"
    return f"Backup of {name}{when} ({lock}), kept in {backup.folder}"


def confirm_text(backup: BackupInfo, new: IPhoneInfo) -> tuple[str, str]:
    target = new.name or new.display_model
    return ("Restore onto the new iPhone?",
            f"PhoneBridge will put the backup of {backup.device_name or 'the old iPhone'} onto "
            f"{target}. It hasn't been set up yet, so nothing on it is replaced. The old "
            "iPhone and the backup on this PC aren't changed.\n\nKeep the new iPhone plugged "
            "in until it restarts.")
