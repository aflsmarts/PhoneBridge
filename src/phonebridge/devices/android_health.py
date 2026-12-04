"""Read-only Android health readings over ADB: storage hogs, crashing apps, battery use.

Every command here only reads. Output formats differ between Android versions, so each
parser takes what it recognises and leaves the rest; a missing reading is shown as "not
available on this phone", never guessed.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from dataclasses import dataclass

from phonebridge.devices.adb import Adb, AdbError

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class FolderSize:
    name: str
    bytes: int


@dataclass(frozen=True)
class AppCount:
    package: str
    count: int


@dataclass(frozen=True)
class AppPower:
    package: str
    mah: float


def parse_du(text: str) -> list[FolderSize]:
    """``du -s -k /sdcard/*`` lines: ``12345<TAB>/sdcard/DCIM``. Biggest first."""
    out = []
    for line in text.splitlines():
        parts = line.split(None, 1)
        if len(parts) != 2 or not parts[0].isdigit():
            continue
        name = parts[1].rstrip("/").rsplit("/", 1)[-1]
        if name and not name.startswith("."):
            out.append(FolderSize(name, int(parts[0]) * 1024))
    return sorted(out, key=lambda f: -f.bytes)


_PROCESS = re.compile(r"^Process:\s*(\S+)", re.MULTILINE)


def parse_dropbox(text: str) -> list[AppCount]:
    """``dumpsys dropbox --print TAG`` output: each entry has a ``Process: pkg`` line."""
    counts = Counter(m.group(1) for m in _PROCESS.finditer(text))
    return [AppCount(p, n) for p, n in counts.most_common()]


_UID_POWER = re.compile(r"^\s*(?:Uid|UID)\s+(u\d+a\d+|\d+):\s*([\d.]+)", re.MULTILINE)
_PACKAGE_UID = re.compile(r"^package:(\S+)\s+uid:(\d+)", re.MULTILINE)


def _uid_number(uid: str) -> int | None:
    """``u0a171`` is app 171 of user 0, i.e. UID 10171."""
    if uid.isdigit():
        return int(uid)
    match = re.fullmatch(r"u(\d+)a(\d+)", uid)
    if not match:
        return None
    return int(match.group(1)) * 100_000 + 10_000 + int(match.group(2))


def parse_batterystats(text: str, packages: str) -> list[AppPower]:
    """The "Estimated power use" section of ``dumpsys batterystats``, mapped to package
    names with ``pm list packages -U``. Biggest first; system UIDs are left out."""
    start = text.find("Estimated power use")
    if start < 0:
        return []
    section = text[start:start + 20_000]
    by_uid: dict[int, str] = {}
    for match in _PACKAGE_UID.finditer(packages):
        by_uid.setdefault(int(match.group(2)), match.group(1))
    found: dict[str, float] = {}
    for match in _UID_POWER.finditer(section):
        uid = _uid_number(match.group(1))
        package = by_uid.get(uid) if uid is not None else None
        if package is None:
            continue
        found[package] = found.get(package, 0.0) + float(match.group(2))
    return sorted((AppPower(p, round(m, 1)) for p, m in found.items() if m > 0),
                  key=lambda a: -a.mah)


class AndroidHealthReader:
    def __init__(self, adb: Adb):
        self.adb = adb

    def _shell(self, serial: str, command: str, timeout: float = 60) -> str | None:
        try:
            result = self.adb.shell(serial, command, timeout=timeout)
        except AdbError as exc:
            log.info("%s failed: %s", command, exc)
            return None
        # du exits non-zero when some folders are private but still prints the rest.
        return result.stdout if result.stdout.strip() else None

    def big_folders(self, serial: str) -> list[FolderSize] | None:
        text = self._shell(serial, "du -s -k /sdcard/*", timeout=120)
        return None if text is None else parse_du(text)

    def crashes(self, serial: str) -> list[AppCount] | None:
        texts = [self._shell(serial, f"dumpsys dropbox --print {tag}")
                 for tag in ("data_app_crash", "data_app_anr")]
        if all(t is None for t in texts):
            return None
        return parse_dropbox("\n".join(t or "" for t in texts))

    def battery_use(self, serial: str) -> list[AppPower] | None:
        stats = self._shell(serial, "dumpsys batterystats --charged", timeout=120)
        packages = self._shell(serial, "pm list packages -U")
        if stats is None or packages is None:
            return None
        return parse_batterystats(stats, packages)
