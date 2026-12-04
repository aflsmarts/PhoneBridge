"""iPhone troubleshooting over USB through pymobiledevice3: asking for Trust again, copying
crash reports, recording the system log, and leaving a stuck recovery mode.

- Crash reports are **copied only** (``erase=False``); nothing on the iPhone is cleared.
- The system log is read for a fixed time and written to a file on the PC.
- Leaving recovery mode only sets "auto-boot" and restarts. It never restores or erases.
  *Windows:* talking to an iPhone in recovery mode needs Apple's recovery-mode USB driver
  (installed with Apple Devices or iTunes), so this may not work on every PC.
"""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import Protocol

log = logging.getLogger(__name__)


class IPhoneDiagnosticsBackend(Protocol):
    async def pair(self, udid: str) -> None: ...

    async def crash_reports(self, udid: str, out: Path) -> int: ...

    async def syslog(self, udid: str, seconds: float, out: Path) -> int: ...

    def exit_recovery(self) -> bool: ...

    def syslog_stream(self, udid: str): ...  # An async iterator of log lines.


class PyMobileDeviceDiagnosticsBackend:
    async def _lockdown(self, udid: str):
        from pymobiledevice3.lockdown import create_using_usbmux

        return await create_using_usbmux(serial=udid, autopair=False, connection_type="USB")

    async def pair(self, udid: str) -> None:
        """Shows "Trust This Computer?" on the iPhone again (it must be unlocked)."""
        lockdown = await self._lockdown(udid)
        try:
            await lockdown.pair(timeout=60)
        finally:
            await lockdown.close()

    async def crash_reports(self, udid: str, out: Path) -> int:
        from pymobiledevice3.services.crash_reports import CrashReportsManager

        out.mkdir(parents=True, exist_ok=True)
        lockdown = await self._lockdown(udid)
        try:
            manager = CrashReportsManager(lockdown)
            try:
                # erase=False: copy only. PhoneBridge never clears the iPhone's reports.
                await manager.pull(str(out), erase=False, progress_bar=False)
            finally:
                await manager.aclose()
        finally:
            await lockdown.close()
        return sum(1 for p in out.rglob("*") if p.is_file())

    async def syslog(self, udid: str, seconds: float, out: Path) -> int:
        from pymobiledevice3.services.syslog import SyslogService

        lockdown = await self._lockdown(udid)
        lines = 0
        deadline = time.monotonic() + seconds
        try:
            with out.open("w", encoding="utf-8", errors="replace") as handle:
                stream = SyslogService(lockdown).watch()
                try:
                    while True:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            break
                        try:
                            line = await asyncio.wait_for(stream.__anext__(), remaining)
                        except (TimeoutError, StopAsyncIteration):
                            break
                        if isinstance(line, bytes):
                            line = line.decode("utf-8", "replace")
                        handle.write(line.rstrip("\n") + "\n")
                        lines += 1
                finally:
                    await stream.aclose()
        finally:
            await lockdown.close()
        return lines

    async def syslog_stream(self, udid: str):
        """Live system log lines until the caller stops (cancels) it."""
        from pymobiledevice3.services.syslog import SyslogService

        lockdown = await self._lockdown(udid)
        try:
            stream = SyslogService(lockdown).watch()
            try:
                async for line in stream:
                    if isinstance(line, bytes):
                        line = line.decode("utf-8", "replace")
                    yield line.rstrip("\n")
            finally:
                await stream.aclose()
        finally:
            await lockdown.close()

    def exit_recovery(self) -> bool:
        """True if an iPhone in recovery mode was found and told to start normally."""
        from pymobiledevice3.irecv import IRecv, Mode

        try:
            device = IRecv(timeout=5)
        except Exception as exc:  # noqa: BLE001 - no device in recovery, or no driver
            log.info("No iPhone in recovery mode found: %s", exc)
            return False
        if device.mode not in (Mode.RECOVERY_MODE_1, Mode.RECOVERY_MODE_2,
                               Mode.RECOVERY_MODE_3, Mode.RECOVERY_MODE_4):
            log.info("iPhone found but not in recovery mode (%s)", device.mode)
            return False
        device.set_autoboot(True)
        device.reboot()
        log.info("Asked the iPhone to leave recovery mode")
        return True
