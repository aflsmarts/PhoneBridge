"""pymobiledevice3 implementation of :class:`IPhoneFilesBackend` (add-only app folders).

Only these AFC operations are used: list a folder, stat, open *our own* part file for
appending, rename it to a name that's free, and read. There is no delete or truncate.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from phonebridge.services.iphone_files_service import (
    CHUNK,
    PART_PREFIX,
    RemoteEntry,
    SharingApp,
)

log = logging.getLogger(__name__)


class _AfcAppFolder:
    def __init__(self, afc):
        self.afc = afc

    async def entries(self, folder: str) -> list[RemoteEntry]:
        found = []
        for name in await self.afc.listdir(folder):
            try:
                info = await self.afc.stat(f"{folder}/{name}")
            except Exception:  # noqa: BLE001 - skip entries that vanish
                continue
            found.append(RemoteEntry(name, int(info.get("st_size", 0)),
                                     info.get("st_ifmt") == "S_IFDIR"))
        return found

    async def size_of(self, path: str) -> int | None:
        try:
            return int((await self.afc.stat(path)).get("st_size", 0))
        except Exception:  # noqa: BLE001 - not there
            return None

    async def append(self, path: str, local: Path, offset: int,
                     progress: Callable[[int], None]) -> None:
        if not path.rsplit("/", 1)[-1].startswith(PART_PREFIX):
            raise PermissionError("PhoneBridge only writes to its own part files")
        handle = await self.afc.fopen(path, "a")
        try:
            with local.open("rb") as source:
                source.seek(offset)
                written = offset
                while chunk := source.read(CHUNK):
                    await self.afc.fwrite(handle, chunk)
                    written += len(chunk)
                    progress(written)
        finally:
            await self.afc.fclose(handle)

    async def rename_to_new(self, source: str, destination: str) -> None:
        if not source.rsplit("/", 1)[-1].startswith(PART_PREFIX):
            raise PermissionError("PhoneBridge only renames its own part files")
        if await self.afc.exists(destination):
            raise FileExistsError(destination)
        await self.afc.rename(source, destination)

    async def read_to(self, path: str, local: Path, progress: Callable[[int], None]) -> None:
        handle = await self.afc.fopen(path, "r")
        try:
            with local.open("wb") as target:
                done = 0
                while True:
                    chunk = await self.afc.fread(handle, CHUNK)
                    if not chunk:
                        break
                    target.write(chunk)
                    done += len(chunk)
                    progress(done)
        finally:
            await self.afc.fclose(handle)


class PyMobileDeviceFilesBackend:
    async def list_apps(self, udid: str) -> list[SharingApp]:
        from pymobiledevice3.lockdown import create_using_usbmux
        from pymobiledevice3.services.installation_proxy import InstallationProxyService

        lockdown = await create_using_usbmux(serial=udid, autopair=False, connection_type="USB")
        try:
            async with InstallationProxyService(lockdown) as proxy:
                apps = await proxy.browse(
                    options={"ApplicationType": "User"},
                    attributes=["CFBundleIdentifier", "CFBundleDisplayName", "CFBundleName",
                                "UIFileSharingEnabled"])
        finally:
            await lockdown.close()
        return [SharingApp(a["CFBundleIdentifier"],
                           a.get("CFBundleDisplayName") or a.get("CFBundleName")
                           or a["CFBundleIdentifier"])
                for a in apps if a.get("UIFileSharingEnabled") and a.get("CFBundleIdentifier")]

    @asynccontextmanager
    async def open(self, udid: str, bundle_id: str) -> AsyncIterator[_AfcAppFolder]:
        from pymobiledevice3.lockdown import create_using_usbmux
        from pymobiledevice3.services.house_arrest import HouseArrestService

        lockdown = await create_using_usbmux(serial=udid, autopair=False, connection_type="USB")
        try:
            afc = await HouseArrestService.create(lockdown, bundle_id, documents_only=True)
            try:
                yield _AfcAppFolder(afc)
            finally:
                await afc.close()
        finally:
            await lockdown.close()
