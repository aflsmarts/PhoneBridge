"""Installed apps on either phone, read-only, with a CSV export. No Qt."""

from __future__ import annotations

import asyncio
import csv
from collections.abc import Callable
from pathlib import Path

from phonebridge.devices.adb import Adb
from phonebridge.devices.app_list import AppInfo, android_apps, iphone_apps_from
from phonebridge.services.device_info_service import PhoneRef


class AppListService:
    def __init__(self, iphone_backend, adb_provider: Callable[[], Adb | None]):
        self.iphone_backend = iphone_backend
        self.adb_provider = adb_provider

    def list(self, phone: PhoneRef, include_system: bool = False) -> list[AppInfo]:
        if phone.kind == "iphone":
            return iphone_apps_from(asyncio.run(self.iphone_backend.browse(phone.id)))
        adb = self.adb_provider()
        if adb is None:
            from phonebridge.domain import guidance
            from phonebridge.domain.guidance import PhoneBridgeError

            raise PhoneBridgeError(guidance.ADB_MISSING)
        return android_apps(adb, phone.id, include_system)


def save_csv(apps: list[AppInfo], path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Name", "ID", "Version", "Size (bytes)", "System app"])
        for a in apps:
            writer.writerow([a.name, a.id, a.version or "", a.size_bytes or "",
                             "yes" if a.system else "no"])


def matches(app: AppInfo, text: str) -> bool:
    text = text.strip().lower()
    return not text or text in app.name.lower() or text in app.id.lower()
