"""What the Device info tab shows about a phone. Pure data, read-only.

Every value can be missing: phones differ in what they report over USB, and a missing value
is shown as "Not available on this phone" rather than guessed.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class BatteryInfo:
    level_percent: int | None = None
    charging: bool | None = None
    plugged_in: bool | None = None
    # Remaining capacity compared with when new, as the phone estimates it.
    health_percent: int | None = None
    health_text: str | None = None  # Android's own rating, e.g. "Good" or "Overheat".
    cycle_count: int | None = None
    temperature_c: float | None = None
    voltage_mv: int | None = None
    design_capacity_mah: int | None = None
    full_capacity_mah: int | None = None


@dataclass(frozen=True)
class StorageInfo:
    total_bytes: int | None = None
    free_bytes: int | None = None

    @property
    def used_bytes(self) -> int | None:
        if self.total_bytes is None or self.free_bytes is None:
            return None
        return max(self.total_bytes - self.free_bytes, 0)


@dataclass(frozen=True)
class DeviceInfo:
    kind: str  # "iphone" or "android"
    id: str  # UDID or ADB serial (shown only when the user asks)
    name: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    model_number: str | None = None  # e.g. iPhone "MLPF3" or Android "SM-G973F"
    os_name: str = ""
    os_version: str | None = None
    build: str | None = None
    serial_number: str | None = None
    imei: str | None = None  # Only where the phone shares it over USB (iPhone does).
    storage: StorageInfo = field(default_factory=StorageInfo)
    battery: BatteryInfo = field(default_factory=BatteryInfo)
    notes: tuple[str, ...] = ()  # Plain statements of what can't be read over USB.

    @property
    def title(self) -> str:
        return self.name or " ".join(p for p in (self.manufacturer, self.model) if p) or (
            "iPhone" if self.kind == "iphone" else "Android phone")
