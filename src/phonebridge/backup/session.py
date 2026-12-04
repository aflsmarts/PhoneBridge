"""An opened backup together with what's in it."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from phonebridge.backup.categories import Category, CategoryStats, inventory
from phonebridge.backup.reader import Backup, open_backup


@dataclass
class OpenedBackup:
    """An iPhone backup on this PC, as the source of a transfer."""

    backup: Backup
    stats: dict[Category, CategoryStats]

    kind = "iphone-backup"

    @property
    def source_id(self) -> str:
        info = self.backup.info
        return info.udid or info.folder.name

    @property
    def device_name(self) -> str:
        return self.backup.info.device_name or "iPhone"

    @property
    def pc_folder(self) -> Path | None:
        """The backup folder on this PC (which the user may delete at the end)."""
        return self.backup.info.folder

    def describe(self) -> tuple[str | None, str | None, str | None, str]:
        """(name, model, OS version, OS) for the review screen's "From" line."""
        info = self.backup.info
        return info.device_name, None, info.ios_version, "iOS"

    def plan(self, selection, work_dir: Path):
        from phonebridge.transfer.plan import build_plan

        return build_plan(self.backup, selection, work_dir)

    def close(self) -> None:
        self.backup.close()


def open_and_inventory(folder: Path, password: str | None) -> OpenedBackup:
    backup = open_backup(folder, password=password)
    try:
        return OpenedBackup(backup, inventory(backup.manifest))
    except Exception:
        backup.close()
        raise
