"""pymobiledevice3 implementation of :class:`IPhoneRestoreBackend` (iPhone to iPhone).

See ``services/restore_service.py`` for the safety rules; this file only talks to the phone.
"""

from __future__ import annotations

import logging
from pathlib import Path

from phonebridge.services.backup_service import ProgressCallback
from phonebridge.services.restore_service import NewIPhoneState

log = logging.getLogger(__name__)


async def read_setup_done(lockdown) -> bool | None:
    """True once the iPhone has finished its setup screens; None if it won't say."""
    try:
        value = await lockdown.get_value("com.apple.purplebuddy", "SetupDone")
    except Exception as exc:  # noqa: BLE001 - unknown is a safe answer
        log.info("Couldn't read the iPhone's setup state: %s", exc)
        return None
    return bool(value) if isinstance(value, bool) else None


class PyMobileDeviceRestoreBackend:
    async def _lockdown(self, udid: str):
        from pymobiledevice3.lockdown import create_using_usbmux

        return await create_using_usbmux(serial=udid, autopair=False, connection_type="USB")

    async def state(self, udid: str) -> NewIPhoneState:
        lockdown = await self._lockdown(udid)
        try:
            values = lockdown.all_values or {}
            return NewIPhoneState(await read_setup_done(lockdown), values.get("ProductVersion"))
        finally:
            await lockdown.close()

    async def restore(self, udid: str, backup_folder: Path, source_udid: str,
                      password: str | None, progress: ProgressCallback) -> None:
        from pymobiledevice3.services.mobilebackup2 import Mobilebackup2Service

        lockdown = await self._lockdown(udid)
        try:
            async with Mobilebackup2Service(lockdown) as service:
                # remove=False: never delete anything that isn't in the backup.
                # copy=True: the phone works from a copy, so the PC backup stays as it was.
                # system=False: leave iOS system files alone.
                await service.restore(
                    backup_directory=backup_folder.parent, source=backup_folder.name,
                    system=False, reboot=True, copy=True, settings=True, remove=False,
                    password=password or "",
                    progress_callback=lambda pct: progress(float(pct)))
        finally:
            await lockdown.close()
