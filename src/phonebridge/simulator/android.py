"""A simulated Android phone that answers PhoneBridge's ADB commands.

Storage lives in a real folder (``root``) standing in for ``/sdcard``. Faults can be
injected: cable pulled after N pushes (leaving a partial file), storage full, corrupted
copies, no ``sha256sum``, USB debugging not yet allowed.
"""

from __future__ import annotations

import hashlib
import os
import shlex
import shutil
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from phonebridge.devices.adb import RunResult, check_shell_command_is_safe

SDCARD = "/sdcard"


@dataclass
class AndroidFaults:
    disconnect_after_pushes: int | None = None  # Pull the cable during push number N+1.
    partial_bytes_on_disconnect: int = 1000
    corrupt_pushes: int = 0  # The next N pushes write a truncated file.
    capacity_bytes: int = 64 * 10**9
    has_sha256sum: bool = True
    unauthorized: bool = False


@dataclass
class SimulatedAndroid:
    root: Path
    serial: str = "SIMANDROID01"
    manufacturer: str = "Google"
    model: str = "Pixel 6a"
    release: str = "14"
    sdk: int = 34
    faults: AndroidFaults = field(default_factory=AndroidFaults)
    connected: bool = True
    shell_log: list[str] = field(default_factory=list)
    pushes: int = 0
    opened_intents: list[str] = field(default_factory=list)
    media_scans: int = 0

    def __post_init__(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)

    # Helpers ------------------------------------------------------------------------------

    def local(self, remote: str) -> Path:
        storage = remote.replace("/storage/emulated/0", SDCARD, 1)
        if not storage.startswith(SDCARD):
            raise PermissionError(remote)
        rel = storage[len(SDCARD):].lstrip("/")
        return self.root / rel if rel else self.root

    def used_bytes(self) -> int:
        return sum(p.stat().st_size for p in self.root.rglob("*") if p.is_file())

    def files(self) -> dict[str, bytes]:
        """Every file on the phone: remote path -> contents (for assertions)."""
        return {
            f"{SDCARD}/{p.relative_to(self.root).as_posix()}": p.read_bytes()
            for p in self.root.rglob("*") if p.is_file()
        }

    def reconnect(self) -> None:
        self.connected = True
        self.faults.disconnect_after_pushes = None

    # The ADB runner interface ---------------------------------------------------------------

    def __call__(self, args: Sequence[str], timeout: float) -> RunResult:
        args = list(args)[1:]
        if args[:1] == ["-s"]:
            if not self.connected:
                return RunResult(1, "", f"error: device '{args[1]}' not found")
            args = args[2:]
        if args == ["start-server"]:
            return RunResult(0, "", "")
        if args == ["devices", "-l"]:
            if not self.connected:
                return RunResult(0, "List of devices attached\n\n", "")
            state = "unauthorized" if self.faults.unauthorized else "device"
            model = self.model.replace(" ", "_")
            return RunResult(0, f"List of devices attached\n{self.serial} {state} usb:1-1 "
                                f"model:{model} transport_id:1\n", "")
        if not self.connected:
            return RunResult(1, "", "error: no devices/emulators found")
        if args[:1] == ["push"]:
            return self._push(Path(args[1]), args[2])
        if args[:1] == ["shell"]:
            command = args[1]
            check_shell_command_is_safe(command)  # The simulator enforces the same rule.
            self.shell_log.append(command)
            return self._shell(shlex.split(command))
        return RunResult(1, "", f"unsupported: {args}")

    def _push(self, local: Path, remote: str) -> RunResult:
        target = self.local(remote)
        data = local.read_bytes()
        self.pushes += 1
        limit = self.faults.disconnect_after_pushes
        if limit is not None and self.pushes > limit:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data[: self.faults.partial_bytes_on_disconnect])
            self.connected = False
            return RunResult(1, "", "adb: error: failed to copy: connection reset")
        if self.used_bytes() + len(data) > self.faults.capacity_bytes:
            return RunResult(1, "", f"adb: error: failed to copy '{local}' to '{remote}': "
                                    "remote No space left on device")
        target.parent.mkdir(parents=True, exist_ok=True)
        if self.faults.corrupt_pushes > 0:
            self.faults.corrupt_pushes -= 1
            data = data[: max(0, len(data) - 7)]
        target.write_bytes(data)
        stat = local.stat()
        os.utime(target, (stat.st_atime, stat.st_mtime))  # adb push keeps the mtime
        return RunResult(0, f"{local}: 1 file pushed, 0 skipped.\n", "")

    def _shell(self, words: list[str]) -> RunResult:
        program = words[0]
        if program == "getprop":
            props = {
                "ro.product.manufacturer": self.manufacturer, "ro.product.model": self.model,
                "ro.build.version.release": self.release, "ro.build.version.sdk": str(self.sdk),
            }
            return RunResult(0, "".join(f"[{k}]: [{v}]\n" for k, v in props.items()), "")
        if program == "df":
            free = max(0, self.faults.capacity_bytes - self.used_bytes())
            total = self.faults.capacity_bytes // 1024
            return RunResult(0, "Filesystem 1K-blocks Used Available Use% Mounted on\n"
                                f"/dev/fuse {total} {self.used_bytes() // 1024} {free // 1024} "
                                "10% /storage/emulated\n", "")
        if program == "mkdir":
            self.local(words[-1]).mkdir(parents=True, exist_ok=True)
            return RunResult(0, "", "")
        if program == "find":
            folder = self.local(words[1])
            if not folder.is_dir():
                return RunResult(1, "", f"find: {words[1]}: No such file or directory")
            lines = [f"{p.stat().st_size}|{words[1].rstrip('/')}/{p.name}"
                     for p in sorted(folder.iterdir()) if p.is_file()]
            return RunResult(0, "\n".join(lines) + ("\n" if lines else ""), "")
        if program == "stat":
            path = self.local(words[-1])
            if not path.is_file():
                return RunResult(1, "", f"stat: '{words[-1]}': No such file or directory")
            return RunResult(0, f"{path.stat().st_size}\n", "")
        if program == "sha256sum":
            if not self.faults.has_sha256sum:
                return RunResult(127, "", "/system/bin/sh: sha256sum: not found")
            path = self.local(words[-1])
            if not path.is_file():
                return RunResult(1, "", "No such file")
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            return RunResult(0, f"{digest}  {words[-1]}\n", "")
        if program == "content" and words[1] == "call":
            self.media_scans += 1
            return RunResult(0, "Result: Bundle[{}]\n", "")
        if program == "content" and words[1] == "query":
            return RunResult(0, "Row: 0 _id=4242\n", "")
        if program == "am":
            if words[1] == "broadcast":
                self.media_scans += 1
            else:
                self.opened_intents.append(words[-1])
            return RunResult(0, "Starting: Intent { }\n", "")
        return RunResult(127, "", f"{program}: not found")


def wipe(root: Path) -> None:
    """Reset the simulated phone's storage (test helper, PC-side folder only)."""
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
