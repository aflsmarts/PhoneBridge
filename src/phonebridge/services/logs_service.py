"""Version 2, item 6: live logs and crash reports, saved to a folder on the PC.

- Android: ``logcat -d`` (a copy of the log so far; ``-c``, which clears it, is refused by
  the ADB guard) and the crash and freeze entries from ``dumpsys dropbox``.
- iPhone: crash reports, copied only (never cleared from the phone), and the system log
  for a set number of seconds.

Logs can hold personal data (names, messages' previews, places), so the UI warns before the
user shares the folder, and nothing is ever uploaded. No Qt here.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from phonebridge.devices.adb import Adb, AdbError
from phonebridge.domain import guidance
from phonebridge.domain.guidance import Guidance, PhoneBridgeError
from phonebridge.services.device_info_service import PhoneRef
from phonebridge.transfer.target import DeviceDisconnected

log = logging.getLogger(__name__)

PRIVACY = Guidance(
    "Logs can contain personal information",
    "They can include names, phone numbers, places, Wi-Fi names and bits of what was on "
    "screen. PhoneBridge never uploads them. Only send them to someone you trust, such as a "
    "repair shop or an app's support team.")


@dataclass
class LogsResult:
    folder: Path
    files: list[Path] = field(default_factory=list)
    crash_reports: int = 0
    syslog_lines: int = 0


def report_folder(root: Path, phone: PhoneRef, when: datetime | None = None) -> Path:
    when = when or datetime.now()
    safe = re.sub(r"[^\w\- ]+", "", phone.label).strip() or phone.kind
    folder = root / f"{safe} logs {when:%Y-%m-%d %H.%M.%S}"
    n = 2
    while folder.exists():
        folder = root / f"{safe} logs {when:%Y-%m-%d %H.%M.%S} ({n})"
        n += 1
    folder.mkdir(parents=True)
    return folder


class LogsService:
    def __init__(self, adb_provider: Callable[[], Adb | None], iphone_diagnostics, root: Path):
        self.adb_provider = adb_provider
        self.iphone = iphone_diagnostics
        self.root = root

    def save(self, phone: PhoneRef, syslog_seconds: float = 20) -> LogsResult:
        result = LogsResult(report_folder(self.root, phone))
        if phone.kind == "iphone":
            self._iphone(phone, result, syslog_seconds)
        else:
            self._android(phone, result)
        log.info("Saved %d log file(s) for a %s to %s", len(result.files), phone.kind,
                 result.folder)
        return result

    def _android(self, phone: PhoneRef, result: LogsResult) -> None:
        adb = self.adb_provider()
        if adb is None:
            raise PhoneBridgeError(guidance.ADB_MISSING)
        jobs = (("logcat.txt", "logcat -d -v threadtime", 120),
                ("crashes.txt", "dumpsys dropbox --print data_app_crash", 60),
                ("freezes (ANR).txt", "dumpsys dropbox --print data_app_anr", 60))
        for name, command, timeout in jobs:
            try:
                out = adb.shell(phone.id, command, timeout=timeout)
            except AdbError as exc:
                raise DeviceDisconnected(str(exc)) from exc
            if out.returncode != 0 and not out.stdout:
                if "no devices" in out.stderr or "not found" in out.stderr:
                    raise DeviceDisconnected(out.stderr.strip())
                continue
            path = result.folder / name
            path.write_text(out.stdout, encoding="utf-8")
            result.files.append(path)

    def _iphone(self, phone: PhoneRef, result: LogsResult, seconds: float) -> None:
        crash_dir = result.folder / "Crash reports"
        try:
            result.crash_reports = asyncio.run(self.iphone.crash_reports(phone.id, crash_dir))
        except Exception as exc:  # noqa: BLE001
            raise DeviceDisconnected(str(exc)) from exc
        if result.crash_reports:
            result.files.append(crash_dir)
        syslog = result.folder / "system log.txt"
        try:
            result.syslog_lines = asyncio.run(self.iphone.syslog(phone.id, seconds, syslog))
        except Exception as exc:  # noqa: BLE001
            raise DeviceDisconnected(str(exc)) from exc
        result.files.append(syslog)
