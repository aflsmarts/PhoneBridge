"""Reading from an Android phone over ADB (the *old* phone in an Android-to-Android move).

Read-only by construction: this class only lists files (``find … -exec stat``), copies them
to the PC (``adb pull -a``, which keeps their dates) and reads contacts through Android's
contacts provider (``content query``). It has no method that writes to the phone, and every
shell line still goes through the ADB safety guard.

Only shared storage is reachable without root: photos, videos, downloads, documents, music
and recordings. App data (including WhatsApp's chats) is private to each app on Android,
so those move with the apps' own tools; PhoneBridge explains how.
"""

from __future__ import annotations

import logging
import os
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from phonebridge.devices.adb import Adb, AdbError, RunResult
from phonebridge.transfer.target import DeviceDisconnected

log = logging.getLogger(__name__)

SDCARD = "/sdcard"
_DISCONNECT_MARKERS = ("no devices", "device not found", "device offline", "unauthorized",
                       "closed", "protocol fault", "connection reset", "no such device")


@dataclass(frozen=True)
class RemoteFile:
    path: str  # Absolute, e.g. /sdcard/DCIM/Camera/IMG_1.jpg
    size: int
    mtime: float

    @property
    def relative(self) -> str:
        """Path under /sdcard, e.g. ``DCIM/Camera/IMG_1.jpg``."""
        return self.path[len(SDCARD) + 1:] if self.path.startswith(SDCARD + "/") else self.path

    @property
    def name(self) -> str:
        return PurePosixPath(self.path).name


def is_hidden(relative: str) -> bool:
    """Hidden folders hold thumbnails, the gallery's trash (``.trashed-…``), half-saved
    files (``.pending-…``) and app caches: never the user's own files."""
    return any(part.startswith(".") for part in PurePosixPath(relative).parts)


# --- Contacts ----------------------------------------------------------------------------

# Accounts that sync on their own: copying them would give duplicates on the new phone.
SYNCED_ACCOUNT_PREFIXES = ("com.google", "com.android.exchange", "com.microsoft",
                           "com.whatsapp", "org.telegram", "com.facebook", "com.skype",
                           "com.samsung.android.exchange", "com.osp.app.signin")
_CONTACT_KEYS = ("raw_contact_id", "account_type", "mimetype", "data1", "data2", "data3",
                 "data4", "data5", "data6", "data7", "data8", "data9")
_ROW = re.compile(r"^Row: \d+ ")
_SPLIT = re.compile(r", (?=(?:" + "|".join(_CONTACT_KEYS) + r")=)")


@dataclass
class RawContactRow:
    raw_contact_id: str
    account_type: str
    mimetype: str
    data: dict[str, str] = field(default_factory=dict)


def parse_content_rows(output: str) -> list[dict[str, str]]:
    """Rows from ``content query`` output: ``Row: 0 key=value, key=value, …``.

    Values can themselves contain ", ", so rows are split only before a known column name.
    ``NULL`` becomes an empty string.
    """
    rows = []
    for line in output.splitlines():
        if not _ROW.match(line):
            continue
        body = _ROW.sub("", line, count=1)
        row = {}
        for part in _SPLIT.split(body):
            key, sep, value = part.partition("=")
            if sep:
                row[key.strip()] = "" if value == "NULL" else value
        rows.append(row)
    return rows


def is_local_account(account_type: str) -> bool:
    """Saved on the phone or SIM, not in an account that syncs by itself."""
    kind = (account_type or "").lower()
    return not any(kind.startswith(prefix) for prefix in SYNCED_ACCOUNT_PREFIXES)


class AndroidSource:
    def __init__(self, adb: Adb, serial: str):
        self.adb = adb
        self.serial = serial

    def _shell(self, command: str, timeout: float = 120) -> RunResult:
        try:
            result = self.adb.shell(self.serial, command, timeout=timeout)
        except AdbError as exc:
            raise DeviceDisconnected(str(exc)) from exc
        self._check(result, command.split()[0])
        return result

    @staticmethod
    def _check(result: RunResult, what: str) -> None:
        text = f"{result.stdout}\n{result.stderr}".lower()
        if result.returncode != 0 and any(m in text for m in _DISCONNECT_MARKERS):
            raise DeviceDisconnected(f"{what}: {result.stderr.strip()}")

    def list_files(self, folders: list[str]) -> list[RemoteFile]:
        """Every file under the given /sdcard folders (missing folders are fine)."""
        files: list[RemoteFile] = []
        for folder in folders:
            result = self._shell(
                f"find {shlex.quote(folder)} -type f -exec stat -c '%s %Y %n' {{}} +", timeout=600)
            if result.returncode != 0 and not result.stdout:
                continue  # Folder doesn't exist on this phone.
            for line in result.stdout.splitlines():
                size, _, rest = line.strip().partition(" ")
                mtime, _, path = rest.partition(" ")
                if size.isdigit() and path:
                    try:
                        files.append(RemoteFile(path, int(size), float(mtime)))
                    except ValueError:
                        continue
        return files

    def pull(self, remote: RemoteFile, local: Path) -> Path:
        """Copy one file to the PC, keeping its date, and check it arrived whole."""
        local.parent.mkdir(parents=True, exist_ok=True)
        local.unlink(missing_ok=True)
        try:
            result = self.adb.run("pull", "-a", remote.path, str(local), serial=self.serial,
                                  timeout=3600)
        except AdbError as exc:
            raise DeviceDisconnected(str(exc)) from exc
        self._check(result, "pull")
        if result.returncode != 0 or not local.is_file():
            raise OSError(result.stderr.strip() or "adb pull failed")
        if local.stat().st_size != remote.size:
            raise OSError(f"read {local.stat().st_size} bytes instead of {remote.size}")
        os.utime(local, (remote.mtime, remote.mtime))  # Older adb versions ignore -a.
        return local

    def contact_rows(self) -> list[RawContactRow] | None:
        """Every contact data row, or None if Android won't let ADB read contacts."""
        result = self._shell(
            "content query --uri content://com.android.contacts/data --projection "
            + ":".join(_CONTACT_KEYS), timeout=300)
        if result.returncode != 0 or "Error" in result.stdout or "Exception" in result.stdout:
            log.info("Contacts can't be read over USB on this phone")
            return None
        rows = []
        for row in parse_content_rows(result.stdout):
            rows.append(RawContactRow(row.get("raw_contact_id", ""), row.get("account_type", ""),
                                      row.get("mimetype", ""),
                                      {k: v for k, v in row.items() if k.startswith("data")}))
        return rows
