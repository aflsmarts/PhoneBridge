"""Read-only device information for an iPhone over USB (pymobiledevice3).

Sources: lockdown values (name, model, iOS, serial), the ``com.apple.disk_usage`` and
``com.apple.mobile.battery`` domains, and the diagnostics service's power-source entry in
the IORegistry for battery health and cycle count. Battery health is an estimate (full
charge capacity compared with the design capacity) and can differ from Settings > Battery.
Nothing on the iPhone changes.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from phonebridge.domain.device_info import BatteryInfo, DeviceInfo, StorageInfo

log = logging.getLogger(__name__)

IPHONE_NOTES = (
    "Battery health and cycle count are estimates read over USB. They can differ slightly "
    "from Settings > Battery > Battery Health.",
    "Replaced or non-genuine parts can't be read reliably over USB. On the iPhone, open "
    "Settings > General > About and look for \"Parts and Service History\" (iOS 15.2 and "
    "newer; it only appears if a part was replaced).",
)


@dataclass
class IPhoneRaw:
    """Everything read from the iPhone, before it's turned into :class:`DeviceInfo`."""

    values: dict[str, Any]
    disk: dict[str, Any] = field(default_factory=dict)
    battery: dict[str, Any] = field(default_factory=dict)  # com.apple.mobile.battery
    power: dict[str, Any] = field(default_factory=dict)  # IORegistry IOPMPowerSource


def _int(value: Any) -> int | None:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def battery_from(battery: dict[str, Any], power: dict[str, Any]) -> BatteryInfo:
    level = _int(battery.get("BatteryCurrentCapacity"))
    if level is None and _int(power.get("MaxCapacity")) == 100:
        level = _int(power.get("CurrentCapacity"))
    design = _int(power.get("DesignCapacity"))
    full = _int(power.get("NominalChargeCapacity")) or _int(power.get("AppleRawMaxCapacity"))
    health = round(full * 100 / design) if design and full else None
    if health is not None and not 20 <= health <= 120:
        health = None
    temp = _int(power.get("Temperature"))
    charging = battery.get("BatteryIsCharging", power.get("IsCharging"))
    plugged = battery.get("ExternalConnected", power.get("ExternalConnected"))
    return BatteryInfo(
        level_percent=level,
        charging=charging if isinstance(charging, bool) else None,
        plugged_in=plugged if isinstance(plugged, bool) else None,
        health_percent=min(health, 100) if health is not None else None,
        cycle_count=_int(power.get("CycleCount")),
        temperature_c=temp / 100 if temp is not None else None,
        voltage_mv=_int(power.get("Voltage")),
        design_capacity_mah=design,
        full_capacity_mah=full,
    )


def iphone_info_from(udid: str, raw: IPhoneRaw) -> DeviceInfo:
    values, disk = raw.values, raw.disk
    total = _int(disk.get("TotalDiskCapacity")) or _int(disk.get("TotalDataCapacity"))
    free = _int(disk.get("TotalDataAvailable"))
    model_number = values.get("ModelNumber")
    region = values.get("RegionInfo")
    return DeviceInfo(
        kind="iphone", id=udid, name=values.get("DeviceName"), manufacturer="Apple",
        model=values.get("MarketingName") or values.get("ProductType"),
        model_number=f"{model_number}{region or ''}" if model_number else None,
        os_name="iOS", os_version=values.get("ProductVersion"), build=values.get("BuildVersion"),
        serial_number=values.get("SerialNumber"),
        imei=values.get("InternationalMobileEquipmentIdentity"),
        storage=StorageInfo(total, free), battery=battery_from(raw.battery, raw.power),
        notes=IPHONE_NOTES)


class PyMobileDeviceInfoBackend:
    async def raw(self, udid: str) -> IPhoneRaw:
        from pymobiledevice3.lockdown import create_using_usbmux
        from pymobiledevice3.services.diagnostics import DiagnosticsService

        lockdown = await create_using_usbmux(serial=udid, autopair=False, connection_type="USB")
        try:
            raw = IPhoneRaw(dict(lockdown.all_values or {}))
            raw.values.setdefault("MarketingName", lockdown.display_name)
            for domain, target in (("com.apple.disk_usage", "disk"),
                                   ("com.apple.mobile.battery", "battery")):
                try:
                    setattr(raw, target, dict(await lockdown.get_value(domain) or {}))
                except Exception as exc:  # noqa: BLE001 - shown as not available
                    log.info("Couldn't read %s: %s", domain, exc)
            try:
                raw.power = dict(await DiagnosticsService(lockdown).get_battery() or {})
            except Exception as exc:  # noqa: BLE001
                log.info("Couldn't read battery diagnostics: %s", exc)
            return raw
        finally:
            await lockdown.close()


    async def management(self, udid: str) -> tuple[dict, list[str]]:
        """Supervision/MDM state and the names of installed configuration profiles.

        Only the two read calls of MobileConfigService are used; it also has calls that
        change or erase the iPhone, which PhoneBridge never makes.
        """
        from pymobiledevice3.lockdown import create_using_usbmux
        from pymobiledevice3.services.mobile_config import MobileConfigService

        lockdown = await create_using_usbmux(serial=udid, autopair=False, connection_type="USB")
        try:
            service = MobileConfigService(lockdown)
            cloud = dict(await service.get_cloud_configuration() or {})
            listing = await service.get_profile_list() or {}
            meta = listing.get("ProfileMetadata", {}) if isinstance(listing, dict) else {}
            names = [str(v.get("PayloadDisplayName") or k) for k, v in meta.items()
                     if isinstance(v, dict)]
            return cloud, names
        finally:
            await lockdown.close()


class IPhoneInfoReader:
    def __init__(self, backend):
        self.backend = backend

    async def read(self, udid: str) -> DeviceInfo:
        return iphone_info_from(udid, await self.backend.raw(udid))
