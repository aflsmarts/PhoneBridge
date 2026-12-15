"""Browsing an Android phone's shared storage, for the toolkit's file manager. Read-only.

Adding files goes through the transfer engine (``services/android_files_service.py``), so it
gets the same add-only names, verification and resume as a phone move.
"""

from __future__ import annotations

import shlex
from dataclasses import dataclass

from phonebridge.devices.adb import Adb, AdbError
from phonebridge.transfer.target import DeviceDisconnected

SDCARD = "/sdcard"


@dataclass(frozen=True)
class PhoneEntry:
    path: str
    size: int
    mtime: float
    is_dir: bool

    @property
    def name(self) -> str:
        return self.path.rstrip("/").rsplit("/", 1)[-1]


def parse_listing(output: str) -> list[PhoneEntry]:
    """Lines of ``size|mtime|rawmode|path`` from ``find … -exec stat -c '%s|%Y|%f|%n'``."""
    entries = []
    for line in output.splitlines():
        parts = line.strip().split("|", 3)
        if len(parts) != 4 or not parts[0].isdigit():
            continue
        size, mtime, mode, path = parts
        try:
            is_dir = (int(mode, 16) & 0o170000) == 0o040000
            entries.append(PhoneEntry(path, int(size), float(mtime), is_dir))
        except ValueError:
            continue
    return entries


class AndroidBrowser:
    def __init__(self, adb: Adb, serial: str):
        self.adb = adb
        self.serial = serial

    def list(self, folder: str, show_hidden: bool = False) -> list[PhoneEntry]:
        if not folder.startswith(SDCARD):
            raise PermissionError("Only shared storage (/sdcard) can be browsed")
        try:
            result = self.adb.shell(
                self.serial,
                f"find {shlex.quote(folder)} -mindepth 1 -maxdepth 1 "
                f"-exec stat -c '%s|%Y|%f|%n' {{}} +", timeout=120)
        except AdbError as exc:
            raise DeviceDisconnected(str(exc)) from exc
        entries = [e for e in parse_listing(result.stdout)
                   if show_hidden or not e.name.startswith(".")]
        return sorted(entries, key=lambda e: (not e.is_dir, e.name.lower()))
