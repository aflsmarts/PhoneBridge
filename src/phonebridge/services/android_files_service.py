"""Version 2, items 3 and 4: two-way file management for an Android phone.

- Browsing is read-only (``find … -exec stat``) and limited to shared storage.
- Adding files from the PC uses the transfer engine: a taken name gets a new one, nothing
  is replaced, every file is verified, and a pulled cable resumes without duplicates.
- Copying to the PC uses ``adb pull -a`` (keeps dates) and never replaces a PC file.
No Qt here.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
from collections.abc import Callable
from pathlib import Path

from phonebridge.backup.categories import Category
from phonebridge.devices.adb import Adb
from phonebridge.devices.android_files import AndroidBrowser, PhoneEntry
from phonebridge.devices.android_source import AndroidSource, RemoteFile
from phonebridge.devices.android_target import AndroidTarget
from phonebridge.services.iphone_files_service import FileResult, FilesReport, Progress
from phonebridge.services.transfer_service import TransferService
from phonebridge.transfer.engine import unique_name
from phonebridge.transfer.models import ItemStatus, TransferItem
from phonebridge.transfer.plan import TransferPlan
from phonebridge.transfer.target import DeviceDisconnected

log = logging.getLogger(__name__)


class AndroidFilesService:
    def __init__(self, adb_provider: Callable[[], Adb | None], work_dir: Path):
        self.adb_provider = adb_provider
        self.transfers = TransferService(work_dir)

    def _adb(self) -> Adb:
        adb = self.adb_provider()
        if adb is None:
            from phonebridge.domain import guidance
            from phonebridge.domain.guidance import PhoneBridgeError

            raise PhoneBridgeError(guidance.ADB_MISSING)
        return adb

    def list(self, serial: str, folder: str, show_hidden: bool = False) -> list[PhoneEntry]:
        return AndroidBrowser(self._adb(), serial).list(folder, show_hidden)

    def add(self, serial: str, folder: str, files: list[Path],
            progress: Callable[[Progress], None]) -> FilesReport:
        """Add files to a folder on the phone. Raises TransferInterrupted on a cable pull."""
        items, by_id = [], {}
        for local in (f for f in files if f.is_file()):
            stat = local.stat()
            key = f"{local.resolve()}|{stat.st_size}|{int(stat.st_mtime)}|{folder}"
            item_id = "pc:" + hashlib.sha1(key.encode()).hexdigest()

            def prepare(_staging: Path, local=local) -> Path:
                return local

            items.append(TransferItem(item_id, Category.FILES, local.name, folder, local.name,
                                      stat.st_size, prepare))
            by_id[item_id] = local
        target = AndroidTarget(self._adb(), serial)
        journal = self.transfers.journal_for("pc-files", serial)

        def tick(p) -> None:
            progress(Progress(p.done_bytes, p.total_bytes, p.current or ""))

        outcome = self.transfers.run(TransferPlan(items), target, journal, tick)
        report = FilesReport()
        for result in outcome.report.results:
            local = by_id.get(result.item_id, Path(result.label))
            status = {ItemStatus.COPIED: "added", ItemStatus.SKIPPED: "already there"}.get(
                result.status, "failed")
            name = (result.dest_path or "").rsplit("/", 1)[-1] or result.label
            reason = result.reason
            if status == "added" and "earlier run" in reason:
                status = "already there"
            elif status == "added" and name != result.label:
                reason = "Renamed: that name was already taken"
            report.results.append(FileResult(local, name, status, reason))
        return report

    def copy_to_pc(self, serial: str, entries: list[PhoneEntry], destination: Path,
                   progress: Callable[[Progress], None]) -> FilesReport:
        report = FilesReport()
        destination.mkdir(parents=True, exist_ok=True)
        source = AndroidSource(self._adb(), serial)
        files = [e for e in entries if not e.is_dir]
        total, done = sum(e.size for e in files), 0
        for entry in files:
            name = unique_name(entry.name, set(os.listdir(destination)))
            temp = destination / f".{name}.part"
            progress(Progress(done, total, entry.name))
            try:
                source.pull(RemoteFile(entry.path, entry.size, entry.mtime), temp)
                shutil.move(str(temp), str(destination / name))
                report.results.append(FileResult(destination / name, entry.name, "copied"))
            except DeviceDisconnected:
                temp.unlink(missing_ok=True)
                raise
            except OSError as exc:
                temp.unlink(missing_ok=True)
                report.results.append(FileResult(destination / name, entry.name, "failed",
                                                 str(exc)))
            done += entry.size
        progress(Progress(total, total, ""))
        return report
