"""An opened backup together with what's in it."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from phonebridge.backup.categories import Category, CategoryStats, inventory
from phonebridge.backup.reader import Backup, open_backup


@dataclass
class OpenedBackup:
    backup: Backup
    stats: dict[Category, CategoryStats]

    def close(self) -> None:
        self.backup.close()


def open_and_inventory(folder: Path, password: str | None) -> OpenedBackup:
    backup = open_backup(folder, password=password)
    try:
        return OpenedBackup(backup, inventory(backup.manifest))
    except Exception:
        backup.close()
        raise
