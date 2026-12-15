"""Turns :class:`DeviceInfo` into the rows the Device info tab shows. Pure Python, tested."""

from __future__ import annotations

from dataclasses import dataclass

from phonebridge.backup.categories import format_size
from phonebridge.domain.device_info import BatteryInfo, DeviceInfo
from phonebridge.ui.theme import Tone

NOT_AVAILABLE = "Not available on this phone"


@dataclass(frozen=True)
class Section:
    title: str
    rows: list[tuple[str, str]]


def _or_na(value) -> str:
    return NOT_AVAILABLE if value is None or value == "" else str(value)


def battery_tone(battery: BatteryInfo) -> Tone:
    if battery.health_percent is None:
        return Tone.NEUTRAL
    if battery.health_percent >= 80:
        return Tone.SUCCESS
    return Tone.WARNING if battery.health_percent >= 70 else Tone.DANGER


def battery_state(battery: BatteryInfo) -> str:
    if battery.charging:
        return "Charging"
    if battery.plugged_in:
        return "Plugged in, not charging"
    if battery.plugged_in is False or battery.charging is False:
        return "On battery"
    return NOT_AVAILABLE


def health_line(battery: BatteryInfo, kind: str) -> str:
    if battery.health_percent is not None:
        text = f"{battery.health_percent}% of its original capacity (estimate)"
        if battery.health_percent < 80:
            text += ". Below 80% usually means a battery replacement would help."
        return text
    if battery.health_text:
        return f"{battery.health_text} (the phone's own rating; no percentage reported)"
    return NOT_AVAILABLE


def sections(info: DeviceInfo, show_serial: bool = False) -> list[Section]:
    overview = [("Name", info.name)] if info.name else []
    overview.append(("Model", _or_na(info.model)))
    if info.model_number:
        overview.append(("Model number", info.model_number))
    overview += [(info.os_name or "Software", _or_na(info.os_version))]
    if info.build:
        overview.append(("Build", info.build))
    overview.append(("Serial number", (info.serial_number or NOT_AVAILABLE) if show_serial
                     else "Hidden (tick \"Show serial number\")"))
    storage = info.storage
    if storage.total_bytes:
        used = storage.used_bytes or 0
        storage_rows = [("Capacity", format_size(storage.total_bytes)),
                        ("Used", f"{format_size(used)} ({round(used * 100 / storage.total_bytes)}%)"),
                        ("Free", format_size(storage.free_bytes or 0))]
    else:
        storage_rows = [("Capacity", NOT_AVAILABLE)]
    b = info.battery
    battery_rows = [
        ("Charge", f"{b.level_percent}%" if b.level_percent is not None else NOT_AVAILABLE),
        ("State", battery_state(b)),
        ("Health", health_line(b, info.kind)),
        ("Charge cycles", _or_na(b.cycle_count)),
        ("Temperature", f"{b.temperature_c:.1f} °C" if b.temperature_c is not None else NOT_AVAILABLE),
    ]
    if b.design_capacity_mah and b.full_capacity_mah:
        battery_rows.append(("Capacity now / new",
                             f"{b.full_capacity_mah:,} / {b.design_capacity_mah:,} mAh"))
    return [Section("About this phone", overview), Section("Storage", storage_rows),
            Section("Battery", battery_rows)]


def storage_fraction(info: DeviceInfo) -> float | None:
    s = info.storage
    if not s.total_bytes or s.used_bytes is None:
        return None
    return s.used_bytes / s.total_bytes
