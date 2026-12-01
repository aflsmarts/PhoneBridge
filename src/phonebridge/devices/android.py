"""Detecting Android phones through ADB."""

from __future__ import annotations

import logging
from collections.abc import Callable

from phonebridge.devices.adb import Adb, AdbDeviceEntry, AdbError
from phonebridge.domain import guidance
from phonebridge.domain.devices import MIN_ANDROID_SDK, AndroidInfo, AndroidStatus, DetectionResult

log = logging.getLogger(__name__)
_last_logged: set[str] = set()


def _log_once(message: str) -> None:
    """Detection runs every few seconds; log each distinct state once, not every poll."""
    if message not in _last_logged:
        _last_logged.add(message)
        log.info("%s", message)


def _parse_sdk(value: str | None) -> int | None:
    try:
        return int(value) if value else None
    except ValueError:
        return None


class AndroidDetector:
    """Finds Android phones. Emulators and non-USB (Wi-Fi) connections are ignored."""

    def __init__(self, adb_provider: Callable[[], Adb | None]):
        # A provider rather than an Adb, so ADB downloaded mid-session is picked up.
        self._adb_provider = adb_provider
        self.adb: Adb | None = None

    def detect(self) -> DetectionResult:
        self.adb = self._adb_provider()
        if self.adb is None:
            return DetectionResult(problem=guidance.ADB_MISSING)
        try:
            entries = self.adb.devices()
        except AdbError as exc:
            log.warning("ADB device listing failed: %s", exc)
            return DetectionResult(problem=guidance.ADB_MISSING)

        phones = tuple(
            self._describe(entry) for entry in entries if not entry.serial.startswith("emulator-")
            and ":" not in entry.serial  # host:port means a Wi-Fi connection
        )
        return DetectionResult(devices=phones)

    def _describe(self, entry: AdbDeviceEntry) -> AndroidInfo:
        model_hint = entry.attributes.get("model", "").replace("_", " ") or None
        if entry.state == "unauthorized":
            return AndroidInfo(entry.serial, AndroidStatus.UNAUTHORIZED, model=model_hint)
        if entry.state != "device":
            return AndroidInfo(
                entry.serial, AndroidStatus.OFFLINE, model=model_hint, detail=entry.state
            )
        try:
            props = self.adb.getprops(entry.serial)
        except AdbError as exc:
            log.warning("Reading properties of %s failed: %s", entry.serial, exc)
            return AndroidInfo(
                entry.serial, AndroidStatus.ERROR, model=model_hint, detail=str(exc)
            )

        sdk = _parse_sdk(props.get("ro.build.version.sdk"))
        status = AndroidStatus.READY
        if sdk is not None and sdk < MIN_ANDROID_SDK:
            status = AndroidStatus.TOO_OLD
        info = AndroidInfo(
            serial=entry.serial,
            status=status,
            manufacturer=(props.get("ro.product.manufacturer") or "").strip().title() or None,
            model=(props.get("ro.product.model") or "").strip() or model_hint,
            android_version=props.get("ro.build.version.release") or None,
            sdk=sdk,
        )
        _log_once(f"Android: {info.display_model}, Android {info.android_version} "
                  f"(API {info.sdk}), status {info.status.value}")
        return info
