"""Reading device information for the toolkit's Device info tab. Read-only, no Qt."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass

from phonebridge.devices.adb import Adb
from phonebridge.devices.android_info import AndroidInfoReader
from phonebridge.devices.iphone_info import IPhoneInfoReader
from phonebridge.domain import guidance
from phonebridge.domain.device_info import DeviceInfo
from phonebridge.domain.guidance import PhoneBridgeError

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class PhoneRef:
    """A connected phone the user can pick: ``kind`` is "iphone" or "android"."""

    kind: str
    id: str
    label: str


class DeviceInfoService:
    def __init__(self, iphone_backend, adb_provider: Callable[[], Adb | None]):
        self.iphone = IPhoneInfoReader(iphone_backend)
        self.adb_provider = adb_provider

    def read(self, phone: PhoneRef) -> DeviceInfo:
        if phone.kind == "iphone":
            info = asyncio.run(self.iphone.read(phone.id))
        else:
            adb = self.adb_provider()
            if adb is None:
                raise PhoneBridgeError(guidance.ADB_MISSING)
            info = AndroidInfoReader(adb).read(phone.id)
        log.info("Device info: %s %s %s, battery %s%%", info.kind, info.model, info.os_version,
                 info.battery.level_percent)
        return info


def phones_in(snapshot) -> list[PhoneRef]:
    """Every phone that is ready to be read (trusted iPhones, authorised Androids)."""
    from phonebridge.domain.devices import AndroidStatus, IPhoneStatus

    refs = []
    for p in snapshot.iphone_result.devices:
        if p.status is IPhoneStatus.READY:
            refs.append(PhoneRef("iphone", p.udid, p.name or p.display_model))
    for a in snapshot.android_result.devices:
        if a.status is AndroidStatus.READY:
            refs.append(PhoneRef("android", a.serial, a.display_model))
    return refs
