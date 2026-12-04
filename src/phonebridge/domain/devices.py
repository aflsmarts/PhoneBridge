"""Domain model for connected phones. Pure data: no device libraries, no Qt."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from phonebridge.domain import guidance as messages
from phonebridge.domain.guidance import Guidance

# Android API levels we care about.
MIN_ANDROID_SDK = 21  # Android 5.0: the oldest version WhatsApp supports.
WHATSAPP_MIGRATION_MIN_SDK = 31  # Android 12: needed for WhatsApp's official iPhone migration.


class IPhoneStatus(Enum):
    READY = "ready"
    WAITING_FOR_TRUST = "waiting_for_trust"
    TRUST_DENIED = "trust_denied"
    LOCKED = "locked"
    ERROR = "error"


class AndroidStatus(Enum):
    READY = "ready"
    UNAUTHORIZED = "unauthorized"
    OFFLINE = "offline"
    TOO_OLD = "too_old"
    ERROR = "error"


@dataclass(frozen=True)
class IPhoneInfo:
    udid: str
    status: IPhoneStatus
    name: str | None = None
    model: str | None = None  # Marketing name, e.g. "iPhone 13".
    product_type: str | None = None  # e.g. "iPhone14,5".
    ios_version: str | None = None
    detail: str | None = None  # Technical detail for the log when status is ERROR.
    # False while the iPhone is still on its setup screens (nothing on it yet); None if
    # it couldn't be read (for example before it trusts this PC).
    setup_done: bool | None = None

    @property
    def trusted(self) -> bool:
        return self.status is IPhoneStatus.READY

    @property
    def display_model(self) -> str:
        return self.model or self.product_type or "iPhone"

    @property
    def is_fresh(self) -> bool:
        """Still on its setup screens, so restoring a backup replaces nothing."""
        return self.setup_done is False

    @property
    def guidance(self) -> Guidance | None:
        return {
            IPhoneStatus.WAITING_FOR_TRUST: messages.IPHONE_WAITING_FOR_TRUST,
            IPhoneStatus.TRUST_DENIED: messages.IPHONE_TRUST_DENIED,
            IPhoneStatus.LOCKED: messages.IPHONE_LOCKED,
        }.get(self.status)


@dataclass(frozen=True)
class AndroidInfo:
    serial: str
    status: AndroidStatus
    manufacturer: str | None = None
    model: str | None = None
    android_version: str | None = None  # e.g. "14"
    sdk: int | None = None  # API level, e.g. 34
    usb_debugging: bool = True  # If ADB can see it at all, USB debugging is on.
    detail: str | None = None

    @property
    def display_model(self) -> str:
        parts = [p for p in (self.manufacturer, self.model) if p]
        if len(parts) == 2 and parts[1].lower().startswith(parts[0].lower()):
            parts = parts[1:]
        return " ".join(parts) or "Android phone"

    @property
    def supports_whatsapp(self) -> bool | None:
        return None if self.sdk is None else self.sdk >= MIN_ANDROID_SDK

    @property
    def supports_whatsapp_migration(self) -> bool | None:
        return None if self.sdk is None else self.sdk >= WHATSAPP_MIGRATION_MIN_SDK

    @property
    def guidance(self) -> Guidance | None:
        return {
            AndroidStatus.UNAUTHORIZED: messages.ANDROID_UNAUTHORIZED,
            AndroidStatus.OFFLINE: messages.ANDROID_OFFLINE,
            AndroidStatus.TOO_OLD: messages.ANDROID_TOO_OLD,
        }.get(self.status)


@dataclass(frozen=True)
class DetectionResult:
    """Outcome of one detection pass for one side (iPhone or Android).

    ``problem`` is set when we couldn't even look for devices (driver or tool missing);
    otherwise ``devices`` lists what was found (possibly empty).
    """

    devices: tuple = ()
    problem: Guidance | None = None

    @property
    def first(self):
        return self.devices[0] if self.devices else None
