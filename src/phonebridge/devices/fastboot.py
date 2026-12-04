"""A fastboot wrapper that can only list devices and restart them.

Version 2, item 7: for a phone stuck on its bootloader (fastboot) screen. The only command
PhoneBridge may send to a phone in fastboot is ``reboot``: no flashing, unlocking, erasing
or ``oem`` commands, ever. fastboot comes with Google's platform-tools, next to adb.
"""

from __future__ import annotations

import logging
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path

from phonebridge.devices.adb import Runner, RunResult, UnsafeCommandError, subprocess_runner

log = logging.getLogger(__name__)

ALLOWED = (["devices"], ["reboot"])


def fastboot_executable_name() -> str:
    return "fastboot.exe" if sys.platform == "win32" else "fastboot"


def find_fastboot(adb_path: str | Path | None) -> Path | None:
    if adb_path:
        beside = Path(adb_path).with_name(fastboot_executable_name())
        if beside.is_file():
            return beside
    found = shutil.which("fastboot")
    return Path(found) if found else None


class Fastboot:
    def __init__(self, path: str | Path, runner: Runner = subprocess_runner):
        self.path = str(path)
        self._run = runner

    def _call(self, args: Sequence[str], serial: str | None = None) -> RunResult:
        if list(args) not in ALLOWED:
            raise UnsafeCommandError(f"Refusing fastboot {' '.join(args)!r}")
        cmd = [self.path] + (["-s", serial] if serial else []) + list(args)
        log.info("fastboot %s", " ".join(cmd[1:]))
        return self._run(cmd, 30)

    def devices(self) -> list[str]:
        result = self._call(["devices"])
        return [line.split()[0] for line in result.stdout.splitlines()
                if line.strip() and line.split()[-1] in {"fastboot", "bootloader"}]

    def reboot(self, serial: str, *, user_confirmed: bool) -> RunResult:
        if not user_confirmed:
            raise PermissionError("Restarting the phone needs the user's confirmation")
        return self._call(["reboot"], serial)
