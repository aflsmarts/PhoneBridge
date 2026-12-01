"""Version 2, item 7: charging and cable/port telemetry. Read-only.

- iPhone: battery current, voltage and the adapter the phone reports, from the diagnostics
  IORegistry (AppleSmartBattery: ``InstantAmperage``, ``Voltage``, ``AdapterDetails``).
- Android: ``dumpsys battery`` (max charging current and voltage) and, where the phone
  exposes them, ``current_now`` and ``voltage_now`` under ``/sys/class/power_supply``.

*Limits*, shown in the UI:
- While it's plugged into the PC, the phone charges from the PC's USB port, so this tests
  the cable and port, not a wall charger.
- Fast charging only shows as the adapter wattage the phone reports.
- Many Android phones hide ``current_now`` or use odd units, so an implausible value is
  shown as "not available on this phone" rather than a wrong number.
- USB link speed can't be read reliably per device on Windows, so it isn't shown.
No Qt here.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from phonebridge.devices.adb import Adb, AdbError
from phonebridge.devices.android_info import parse_dumpsys_battery
from phonebridge.domain import guidance
from phonebridge.domain.guidance import PhoneBridgeError
from phonebridge.services.device_info_service import PhoneRef

log = logging.getLogger(__name__)

PC_PORT_NOTE = ("Plugged into this PC, the phone charges from the PC's USB port. These "
                "numbers test the cable and the port, not a wall charger.")


@dataclass(frozen=True)
class ChargingSample:
    charging: bool | None = None
    current_ma: int | None = None  # Positive: into the battery.
    voltage_mv: int | None = None
    adapter_watts: float | None = None
    adapter_name: str | None = None
    max_current_ma: int | None = None  # What the charger offers (Android)
    max_voltage_mv: int | None = None

    @property
    def watts(self) -> float | None:
        if self.current_ma is None or self.voltage_mv is None:
            return None
        return round(abs(self.current_ma) * self.voltage_mv / 1_000_000, 2)


def _int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def iphone_sample(power: dict[str, Any]) -> ChargingSample:
    current = _int(power.get("InstantAmperage", power.get("Amperage")))
    if current is not None and current > 2**31:
        current -= 2**32  # Some iOS versions report a signed value as unsigned.
    voltage = _int(power.get("Voltage") or power.get("AppleRawBatteryVoltage"))
    adapter = power.get("AdapterDetails") or {}
    watts = adapter.get("Watts") if isinstance(adapter, dict) else None
    name = None
    if isinstance(adapter, dict):
        name = adapter.get("Description") or adapter.get("Name")
    charging = power.get("IsCharging")
    return ChargingSample(
        charging if isinstance(charging, bool) else None,
        current if current is not None and abs(current) <= 10_000 else None,
        voltage if voltage is not None and 2_500 <= voltage <= 5_000 else None,
        float(watts) if isinstance(watts, (int, float)) and watts > 0 else None,
        str(name) if name else None)


def android_current_ma(raw: str | None) -> int | None:
    """``current_now`` is meant to be µA; only clearly plausible values are believed."""
    value = _int(raw)
    if value is None or value == 0:
        return None
    if abs(value) >= 20_000:  # µA: 20 mA or more.
        ma = value // 1000
        return ma if abs(ma) <= 10_000 else None
    return None  # Small numbers could be mA or µA: not shown rather than guessed.


def android_voltage_mv(raw: str | None) -> int | None:
    value = _int(raw)
    if value is None:
        return None
    if 2_500_000 <= value <= 5_000_000:
        return value // 1000  # µV
    if 2_500 <= value <= 5_000:
        return value  # mV
    return None


def android_sample(battery: str, current_now: str | None,
                   voltage_now: str | None) -> ChargingSample:
    values = parse_dumpsys_battery(battery)
    status = values.get("status")
    max_current = _int(values.get("max charging current"))
    max_voltage = _int(values.get("max charging voltage"))
    current = android_current_ma(current_now)
    # Android's sign convention varies: positive or negative while charging. Show it as
    # "into the battery" when the phone says it's charging.
    charging = status in {"2", "5"} if status else None
    if current is not None and charging:
        current = abs(current)
    plugged = [k for k in ("ac powered", "usb powered", "wireless powered")
               if values.get(k) == "true"]
    return ChargingSample(
        charging, current,
        android_voltage_mv(voltage_now) or (_int(values.get("voltage"))
                                            if _int(values.get("voltage")) else None),
        None, plugged[0].replace(" powered", "").upper() if plugged else None,
        max_current // 1000 if max_current and max_current >= 1000 else None,
        max_voltage // 1000 if max_voltage and max_voltage >= 1000 else None)


class ChargingService:
    def __init__(self, adb_provider: Callable[[], Adb | None], iphone_info_backend):
        self.adb_provider = adb_provider
        self.iphone = iphone_info_backend

    def sample(self, phone: PhoneRef) -> ChargingSample:
        if phone.kind == "iphone":
            raw = asyncio.run(self.iphone.raw(phone.id))
            return iphone_sample(raw.power)
        adb = self.adb_provider()
        if adb is None:
            raise PhoneBridgeError(guidance.ADB_MISSING)

        def read(command: str) -> str | None:
            try:
                result = adb.shell(phone.id, command, timeout=20)
            except AdbError as exc:
                log.info("%s: %s", command, exc)
                return None
            return result.stdout.strip() if result.returncode == 0 else None

        battery = read("dumpsys battery")
        if battery is None:
            from phonebridge.transfer.target import DeviceDisconnected

            raise DeviceDisconnected("dumpsys battery failed")
        return android_sample(battery, read("cat /sys/class/power_supply/battery/current_now"),
                              read("cat /sys/class/power_supply/battery/voltage_now"))
