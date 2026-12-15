"""Version 2, item 3: backups on the PC.

- **iPhone backups, browsed without restoring.** Finds the backups PhoneBridge made and the
  ones Apple Devices / iTunes made, opens one (asking for its password if it's encrypted,
  never storing it), and copies a category's original files out to a PC folder.
- **Android media backup.** Copies the phone's photos, videos, music, recordings,
  downloads and documents to a PC folder, keeping folders and dates. Running it again only
  copies what's new. App data isn't reachable without root, so it isn't included.

Everything here writes only to the PC; phones are only read. No Qt.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from phonebridge.backup.categories import SPEC_BY_CATEGORY, Category, entries_for
from phonebridge.backup.reader import BackupInfo, is_backup_folder, read_backup_info
from phonebridge.backup.session import OpenedBackup
from phonebridge.devices.adb import Adb
from phonebridge.devices.android_source import AndroidSource, RemoteFile, is_hidden
from phonebridge.services.iphone_files_service import FileResult, FilesReport, Progress
from phonebridge.transfer.android_plan import FOLDERS
from phonebridge.transfer.engine import unique_name
from phonebridge.transfer.target import DeviceDisconnected

log = logging.getLogger(__name__)

_UNSAFE = re.compile(r'[<>:"\\|?*\x00-\x1f]')


def apple_backup_roots() -> list[Path]:
    """Where Apple Devices and iTunes keep backups on Windows."""
    roots = []
    for env, *parts in (("APPDATA", "Apple Computer", "MobileSync", "Backup"),
                        ("USERPROFILE", "Apple", "MobileSync", "Backup")):
        base = os.environ.get(env)
        if base:
            roots.append(Path(base, *parts))
    return roots


def find_iphone_backups(roots: list[Path]) -> list[BackupInfo]:
    found, seen = [], set()
    for root in roots:
        if not root.is_dir():
            continue
        for folder in sorted(root.iterdir()):
            key = str(folder.resolve()).lower()
            if key in seen or not folder.is_dir() or not is_backup_folder(folder):
                continue
            seen.add(key)
            try:
                found.append(read_backup_info(folder))
            except Exception as exc:  # noqa: BLE001 - one unreadable backup shouldn't hide others
                log.info("Skipping %s: %s", folder, exc)
    return sorted(found, key=lambda b: (b.last_backup is None, -(b.last_backup.timestamp())
                                        if b.last_backup else 0))


def safe_relative(path: str) -> Path:
    """A backup path as a safe relative PC path (no drive letters, no '..', no bad chars)."""
    parts = [_UNSAFE.sub("_", p).rstrip(". ") or "_" for p in PurePosixPath(path).parts
             if p not in ("", ".", "..", "/")]
    return Path(*parts) if parts else Path("_")


def _place(destination: Path, relative: Path, size: int) -> tuple[Path, bool]:
    """Where a file goes on the PC, and whether the same file is already there."""
    target = destination / relative
    if target.is_file() and target.stat().st_size == size:
        return target, True
    target.parent.mkdir(parents=True, exist_ok=True)
    name = unique_name(target.name, set(os.listdir(target.parent)))
    return target.parent / name, False


def export_category(opened: OpenedBackup, category: Category, destination: Path,
                    progress: Callable[[Progress], None]) -> FilesReport:
    """Copy one category's original files out of an iPhone backup, keeping their folders."""
    spec = SPEC_BY_CATEGORY[category]
    entries = entries_for(opened.backup.manifest, spec)
    report = FilesReport()
    total, done = sum(e.size for e in entries), 0
    for entry in entries:
        relative = safe_relative(entry.relative_path)
        target, there = _place(destination, relative, entry.size)
        progress(Progress(done, total, entry.name))
        if there:
            report.results.append(FileResult(target, entry.name, "already there"))
        else:
            try:
                opened.backup.extract(entry, target)
                report.results.append(FileResult(target, entry.name, "copied"))
            except Exception as exc:  # noqa: BLE001 - reported per file
                report.results.append(FileResult(target, entry.name, "failed", str(exc)))
        done += entry.size
    progress(Progress(total, total, ""))
    log.info("Exported %d %s files from %s", len(report.by("copied")), category.value,
             opened.backup.info.folder.name)
    return report


def backup_android_media(adb: Adb, serial: str, destination: Path,
                         progress: Callable[[Progress], None]) -> FilesReport:
    """Copy the phone's own files to the PC. Raises DeviceDisconnected on a cable pull;
    running again carries on (files already copied are skipped)."""
    source = AndroidSource(adb, serial)
    folders = [f"/sdcard/{f}" for group in FOLDERS.values() for f in group]
    files = [f for f in source.list_files(folders) if not is_hidden(f.relative)]
    report = FilesReport()
    total, done = sum(f.size for f in files), 0
    for remote in sorted(files, key=lambda f: f.path):
        target, there = _place(destination, safe_relative(remote.relative), remote.size)
        progress(Progress(done, total, remote.name))
        if there:
            report.results.append(FileResult(target, remote.name, "already there"))
        else:
            temp = target.with_name(f".{target.name}.part")
            try:
                source.pull(RemoteFile(remote.path, remote.size, remote.mtime), temp)
                shutil.move(str(temp), str(target))
                report.results.append(FileResult(target, remote.name, "copied"))
            except DeviceDisconnected:
                temp.unlink(missing_ok=True)
                raise
            except OSError as exc:
                temp.unlink(missing_ok=True)
                report.results.append(FileResult(target, remote.name, "failed", str(exc)))
        done += remote.size
    progress(Progress(total, total, ""))
    return report
