"""Read-only lists of installed apps, for both phones.

Android: ``pm list packages -f`` (``-3`` for apps the user installed, ``-s`` for system apps),
with version codes where the phone supports ``--show-versioncode`` (Android 9+).
iPhone: installation_proxy ``Browse`` for user apps. Nothing is installed or removed here.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from phonebridge.devices.adb import Adb

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class AppInfo:
    id: str  # Package name or bundle ID
    name: str
    version: str | None = None
    size_bytes: int | None = None
    system: bool = False
    apk_path: str | None = None  # Android only: where the APK is (for backing it up)


def parse_pm_packages(output: str, system: bool) -> list[AppInfo]:
    """``package:/data/app/…/base.apk=com.example versionCode:42`` lines."""
    apps = []
    for line in output.splitlines():
        line = line.strip()
        if not line.startswith("package:"):
            continue
        body = line[len("package:"):]
        version = None
        if " versionCode:" in body:
            body, _, version = body.partition(" versionCode:")
        path, eq, package = body.rpartition("=")
        if not eq:
            path, package = "", body
        package = package.strip()
        if package:
            apps.append(AppInfo(package, package, version or None, None, system, path or None))
    return apps


def android_apps(adb: Adb, serial: str, include_system: bool = False) -> list[AppInfo]:
    apps: list[AppInfo] = []
    for flag, system in (("-3", False), ("-s", True)):
        if system and not include_system:
            continue
        result = adb.shell(serial, f"pm list packages -f {flag} --show-versioncode", timeout=60)
        if result.returncode != 0 or "Unknown option" in result.stdout + result.stderr:
            result = adb.shell(serial, f"pm list packages -f {flag}", timeout=60)
        apps += parse_pm_packages(result.stdout, system)
    return sorted(apps, key=lambda a: (a.system, a.id))


def iphone_apps_from(browse: list[dict]) -> list[AppInfo]:
    apps = []
    for a in browse:
        bundle = a.get("CFBundleIdentifier")
        if not bundle:
            continue
        size = sum(int(a.get(k) or 0) for k in ("StaticDiskUsage", "DynamicDiskUsage")) or None
        apps.append(AppInfo(bundle, a.get("CFBundleDisplayName") or a.get("CFBundleName") or bundle,
                            a.get("CFBundleShortVersionString"), size))
    return sorted(apps, key=lambda a: a.name.lower())


IPHONE_APP_ATTRIBUTES = ["CFBundleIdentifier", "CFBundleDisplayName", "CFBundleName",
                         "CFBundleShortVersionString", "StaticDiskUsage", "DynamicDiskUsage"]


class PyMobileDeviceAppsBackend:
    async def browse(self, udid: str) -> list[dict]:
        from pymobiledevice3.lockdown import create_using_usbmux
        from pymobiledevice3.services.installation_proxy import InstallationProxyService

        lockdown = await create_using_usbmux(serial=udid, autopair=False, connection_type="USB")
        try:
            async with InstallationProxyService(lockdown) as proxy:
                return await proxy.browse(options={"ApplicationType": "User"},
                                          attributes=IPHONE_APP_ATTRIBUTES)
        finally:
            await lockdown.close()
