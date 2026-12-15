"""Version 2, item 6: the health check. Read-only.

Shows what takes up space, battery wear and temperature, and (Android only) the apps that
crash or use the most battery. It never deletes or stops anything; each issue says where
on the phone to look. *iPhone:* over USB only storage, battery and crash reports are
readable, with no per-app battery use, and the report says so. No Qt here.
"""

from __future__ import annotations

import asyncio
import logging
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from phonebridge.backup.categories import format_size
from phonebridge.devices.adb import Adb
from phonebridge.devices.android_health import (
    AndroidHealthReader,
    AppCount,
    AppPower,
    FolderSize,
)
from phonebridge.devices.android_info import AndroidInfoReader
from phonebridge.devices.iphone_info import IPhoneInfoReader
from phonebridge.domain import guidance
from phonebridge.domain.device_info import DeviceInfo
from phonebridge.domain.guidance import PhoneBridgeError
from phonebridge.services.device_info_service import PhoneRef

log = logging.getLogger(__name__)

LOW_SPACE_FRACTION = 0.10
WORN_BATTERY_PERCENT = 80
HOT_C = 40.0
CRASHY = 3


@dataclass(frozen=True)
class Issue:
    warning: bool
    title: str
    detail: str


@dataclass
class HealthReport:
    info: DeviceInfo
    big_folders: list[FolderSize] | None = None
    crashes: list[AppCount] | None = None
    battery_use: list[AppPower] | None = None
    crash_report_count: int | None = None  # iPhone
    issues: list[Issue] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def find_issues(report: HealthReport) -> list[Issue]:
    info, issues = report.info, []
    storage = info.storage
    if storage.total_bytes and storage.free_bytes is not None:
        if storage.free_bytes < storage.total_bytes * LOW_SPACE_FRACTION:
            where = ("Settings > General > iPhone Storage" if info.kind == "iphone"
                     else "Settings > Storage")
            biggest = ""
            if report.big_folders:
                top = report.big_folders[0]
                biggest = f" The biggest folder is {top.name} ({format_size(top.bytes)})."
            issues.append(Issue(True, "Storage is almost full",
                                f"Only {format_size(storage.free_bytes)} is free.{biggest} "
                                f"See what to remove in {where}."))
    battery = info.battery
    if battery.health_percent is not None and battery.health_percent < WORN_BATTERY_PERCENT:
        issues.append(Issue(True, "The battery is worn",
                            f"It holds about {battery.health_percent}% of its original charge. "
                            "A battery replacement would help it last longer."))
    if battery.health_text and battery.health_text.lower() not in {"good", "unknown"}:
        issues.append(Issue(True, f"The phone rates its battery \"{battery.health_text}\"",
                            "Have the battery checked by a repair shop."))
    if battery.temperature_c is not None and battery.temperature_c >= HOT_C:
        issues.append(Issue(True, "The battery is hot",
                            f"It's at {battery.temperature_c:.0f} °C. Unplug it, close busy "
                            "apps and let it cool down."))
    for app in report.crashes or []:
        if app.count >= CRASHY:
            issues.append(Issue(True, f"{app.package} keeps crashing",
                                f"It crashed or froze {app.count} times recently. Update it "
                                "from the Play Store, or clear its cache in Settings > Apps."))
    if report.battery_use:
        top = report.battery_use[0]
        issues.append(Issue(False, f"{top.package} uses the most battery",
                            f"About {top.mah:g} mAh since the last full charge. Check it in "
                            "Settings > Battery."))
    if report.crash_report_count:
        issues.append(Issue(False, f"{report.crash_report_count} crash reports on the iPhone",
                            "Copy them with \"Logs and crash reports\" to see which apps "
                            "crash. They stay on the phone."))
    return issues


class HealthCheckService:
    def __init__(self, adb_provider: Callable[[], Adb | None], iphone_info_backend,
                 iphone_diagnostics):
        self.adb_provider = adb_provider
        self.iphone_info = IPhoneInfoReader(iphone_info_backend)
        self.iphone_diagnostics = iphone_diagnostics

    def check(self, phone: PhoneRef) -> HealthReport:
        if phone.kind == "iphone":
            report = HealthReport(asyncio.run(self.iphone_info.read(phone.id)))
            with tempfile.TemporaryDirectory(prefix="phonebridge-crash-") as tmp:
                try:
                    report.crash_report_count = asyncio.run(
                        self.iphone_diagnostics.crash_reports(phone.id, Path(tmp)))
                except Exception as exc:  # noqa: BLE001 - shown as not available
                    log.info("Couldn't count crash reports: %s", exc)
            report.notes.append("An iPhone doesn't share per-app battery use or crash counts "
                                "over USB. See Settings > Battery and Settings > Privacy & "
                                "Security > Analytics & Improvements > Analytics Data.")
        else:
            adb = self.adb_provider()
            if adb is None:
                raise PhoneBridgeError(guidance.ADB_MISSING)
            health = AndroidHealthReader(adb)
            report = HealthReport(AndroidInfoReader(adb).read(phone.id),
                                  health.big_folders(phone.id), health.crashes(phone.id),
                                  health.battery_use(phone.id))
            if report.battery_use is None:
                report.notes.append("This phone doesn't share battery use per app over USB.")
            if report.crashes is None:
                report.notes.append("This phone doesn't share its crash history over USB.")
        report.issues = find_issues(report)
        log.info("Health check on %s: %d issue(s)", phone.kind, len(report.issues))
        return report
