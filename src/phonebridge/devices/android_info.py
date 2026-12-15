"""Read-only device information for an Android phone over ADB.

Uses only ``getprop``, ``dumpsys battery``, ``df`` and reading a few battery files under
``/sys/class/power_supply`` (``cat``). Nothing on the phone changes.
"""

from __future__ import annotations

import logging
import re

from phonebridge.devices.adb import Adb, AdbError
from phonebridge.domain.device_info import BatteryInfo, DeviceInfo, StorageInfo

log = logging.getLogger(__name__)

_HEALTH = {"1": "Unknown", "2": "Good", "3": "Overheating", "4": "Worn out (dead)",
           "5": "Over voltage", "6": "Failure", "7": "Cold"}
_STATUS_CHARGING = {"2", "5"}  # 2 = charging, 5 = full (still on the charger)
_POWER_SUPPLY = "/sys/class/power_supply/battery"

ANDROID_NOTES = (
    "Battery health and cycle count only show where the phone reports them (often Android "
    "14 and newer, and some makers hide them).",
    "Replaced or non-genuine parts can't be checked reliably over USB.",
)


def parse_dumpsys_battery(text: str) -> dict[str, str]:
    """``  key: value`` lines from ``dumpsys battery``, keys lower-cased."""
    values: dict[str, str] = {}
    for line in text.splitlines():
        key, sep, value = line.strip().partition(":")
        if sep and key and value.strip():
            values[key.strip().lower()] = value.strip()
    return values


def _int(value: str | None) -> int | None:
    if value is None:
        return None
    match = re.match(r"-?\d+", value.strip())
    return int(match.group()) if match else None


def battery_from(values: dict[str, str], sysfs: dict[str, str] | None = None) -> BatteryInfo:
    sysfs = sysfs or {}
    level, scale = _int(values.get("level")), _int(values.get("scale")) or 100
    percent = round(level * 100 / scale) if level is not None and scale else None
    plugged = any(values.get(k) == "true" for k in ("ac powered", "usb powered",
                                                    "wireless powered", "dock powered"))
    status = values.get("status")
    temp = _int(values.get("temperature"))
    cycles = _int(values.get("charge cycle count") or values.get("cycle count")
                  or sysfs.get("cycle_count"))
    design = _uah_to_mah(sysfs.get("charge_full_design"))
    full = _uah_to_mah(sysfs.get("charge_full"))
    health = round(full * 100 / design) if design and full else None
    if health is not None and not 20 <= health <= 120:
        health = None  # Odd units on this phone: better shown as not available.
    capacity = _int(values.get("state of health") or values.get("battery health percent"))
    if capacity is not None and 0 < capacity <= 100:
        health = capacity
    return BatteryInfo(
        level_percent=percent,
        charging=None if status is None else status in _STATUS_CHARGING,
        plugged_in=plugged if values else None,
        health_percent=health,
        health_text=_HEALTH.get(values.get("health", "")),
        cycle_count=cycles if cycles is not None and cycles >= 0 else None,
        temperature_c=temp / 10 if temp is not None else None,
        voltage_mv=_int(values.get("voltage")),
        design_capacity_mah=design,
        full_capacity_mah=full,
    )


def _uah_to_mah(value: str | None) -> int | None:
    number = _int(value)
    if not number or number <= 0:
        return None
    return number // 1000 if number > 100_000 else number  # Most phones report µAh.


def parse_df(text: str) -> StorageInfo:
    """``df`` output in 1K blocks: the last data line."""
    for line in reversed(text.strip().splitlines()):
        parts = line.split()
        if len(parts) >= 4 and parts[1].isdigit() and parts[3].isdigit():
            return StorageInfo(int(parts[1]) * 1024, int(parts[3]) * 1024)
    return StorageInfo()


class AndroidInfoReader:
    def __init__(self, adb: Adb):
        self.adb = adb

    def _shell(self, serial: str, command: str) -> str:
        try:
            result = self.adb.shell(serial, command, timeout=30)
        except AdbError as exc:
            log.info("%s failed: %s", command.split()[0], exc)
            return ""
        return result.stdout if result.returncode == 0 else ""

    def read(self, serial: str) -> DeviceInfo:
        props = self.adb.getprops(serial)
        sysfs = {}
        for name in ("cycle_count", "charge_full", "charge_full_design"):
            value = self._shell(serial, f"cat {_POWER_SUPPLY}/{name}").strip()
            if value:
                sysfs[name] = value
        battery = battery_from(parse_dumpsys_battery(self._shell(serial, "dumpsys battery")),
                               sysfs)
        storage = parse_df(self._shell(serial, "df -k /data"))
        model = props.get("ro.product.model")
        return DeviceInfo(
            kind="android", id=serial,
            manufacturer=(props.get("ro.product.manufacturer") or "").title() or None,
            model=model,
            os_name="Android", os_version=props.get("ro.build.version.release"),
            build=props.get("ro.build.display.id"), serial_number=serial,
            storage=storage, battery=battery, notes=ANDROID_NOTES)
