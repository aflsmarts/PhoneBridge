"""pymobiledevice3 implementation of :class:`IPhoneBackupBackend`."""

from __future__ import annotations

import logging
from pathlib import Path

from phonebridge.services.backup_service import DeviceBackupFacts, ProgressCallback

log = logging.getLogger(__name__)


class PyMobileDeviceBackupBackend:
    async def _lockdown(self, udid: str):
        from pymobiledevice3.lockdown import create_using_usbmux

        # The iPhone must already trust this PC (checked on the Connect screen).
        return await create_using_usbmux(serial=udid, autopair=False, connection_type="USB")

    async def facts(self, udid: str) -> DeviceBackupFacts:
        from pymobiledevice3.services.mobilebackup2 import Mobilebackup2Service

        lockdown = await self._lockdown(udid)
        try:
            will_encrypt = await Mobilebackup2Service(lockdown).get_will_encrypt()
            used = None
            try:
                usage = await lockdown.get_value("com.apple.disk_usage")
                capacity = int(usage.get("TotalDataCapacity") or 0)
                available = int(usage.get("TotalDataAvailable") or 0)
                if capacity:
                    used = max(capacity - available, 0)
            except Exception:  # noqa: BLE001 - an estimate is optional
                log.info("Couldn't read iPhone disk usage; skipping the space estimate")
            return DeviceBackupFacts(will_encrypt=will_encrypt, used_bytes=used)
        finally:
            await lockdown.close()

    async def backup(
        self, udid: str, directory: Path, full: bool, progress: ProgressCallback
    ) -> None:
        from pymobiledevice3.services.mobilebackup2 import Mobilebackup2Service

        lockdown = await self._lockdown(udid)
        try:
            async with Mobilebackup2Service(lockdown) as service:
                await service.backup(
                    full=full,
                    backup_directory=directory,
                    progress_callback=lambda pct: progress(float(pct)),
                )
        finally:
            await lockdown.close()
