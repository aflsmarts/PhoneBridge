"""Combines iPhone and Android detection into one snapshot the UI can render.

This layer knows nothing about Qt or about how devices are reached; it depends only on the
:class:`Detector` protocol, so it is easy to test and to reuse from a command line.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum
from typing import Protocol

from phonebridge.domain import guidance
from phonebridge.domain.devices import (
    AndroidInfo,
    AndroidStatus,
    DetectionResult,
    IPhoneInfo,
    IPhoneStatus,
)
from phonebridge.domain.guidance import Guidance

log = logging.getLogger(__name__)


class Detector(Protocol):
    def detect(self) -> DetectionResult: ...


class Readiness(Enum):
    READY = "ready"  # Exactly one usable iPhone and one usable Android phone.
    NEEDS_ATTENTION = "needs_attention"


@dataclass(frozen=True)
class DeviceSnapshot:
    iphone_result: DetectionResult
    android_result: DetectionResult

    @property
    def iphone(self) -> IPhoneInfo | None:
        return self.iphone_result.first

    @property
    def android(self) -> AndroidInfo | None:
        return self.android_result.first

    @property
    def iphone_problem(self) -> Guidance | None:
        result = self.iphone_result
        if result.problem:
            return result.problem
        if not result.devices:
            return guidance.IPHONE_NOT_FOUND
        if len(result.devices) > 1:
            return guidance.MULTIPLE_IPHONES
        return result.devices[0].guidance

    @property
    def android_problem(self) -> Guidance | None:
        result = self.android_result
        if result.problem:
            return result.problem
        if not result.devices:
            return guidance.ANDROID_NOT_FOUND
        if len(result.devices) > 1:
            return guidance.MULTIPLE_ANDROIDS
        return result.devices[0].guidance

    def android_pair(self, old_serial: str | None = None) -> tuple[AndroidInfo, AndroidInfo] | None:
        """(old, new) when exactly two Android phones are plugged in. The old one is the
        phone the user picked (``old_serial``); otherwise the one on the older Android
        version (a good first guess), and the user can swap them."""
        phones = sorted(self.android_result.devices, key=lambda p: (p.sdk or 0, p.serial))
        if len(phones) != 2:
            return None
        if old_serial is not None and phones[1].serial == old_serial:
            phones.reverse()
        return phones[0], phones[1]

    def android_to_android_ready(self, old_serial: str | None = None) -> bool:
        pair = self.android_pair(old_serial)
        return (self.android_result.problem is None and pair is not None
                and all(p.status is AndroidStatus.READY for p in pair))

    def iphone_pair(self, old_udid: str | None = None) -> tuple[IPhoneInfo, IPhoneInfo] | None:
        """(old, new) when exactly two iPhones are plugged in. The old one is the iPhone the
        user picked (``old_udid``). Otherwise the guess is: an iPhone still on its setup
        screens is the new one; failing that, the one on the newer iOS is."""
        from phonebridge.services.restore_service import version_tuple

        def newness(p: IPhoneInfo) -> tuple:
            return (p.setup_done is False, version_tuple(p.ios_version) or (), p.udid)

        phones = sorted(self.iphone_result.devices, key=newness)
        if len(phones) != 2:
            return None
        if old_udid is not None and phones[1].udid == old_udid:
            phones.reverse()
        return phones[0], phones[1]

    def iphone_to_iphone_ready(self, old_udid: str | None = None) -> bool:
        """The old iPhone can be backed up. The new one only matters for a PC restore,
        which checks it again later; Quick Start doesn't need the PC at all."""
        if self.iphone_result.problem is not None or len(self.iphone_result.devices) > 2:
            return False
        pair = self.iphone_pair(old_udid)
        old = pair[0] if pair else self.iphone
        return old is not None and old.status is IPhoneStatus.READY and not old.is_fresh

    @property
    def readiness(self) -> Readiness:
        ok = (
            self.iphone_problem is None
            and self.android_problem is None
            and self.iphone is not None
            and self.iphone.status is IPhoneStatus.READY
            and self.android is not None
            and self.android.status is AndroidStatus.READY
        )
        return Readiness.READY if ok else Readiness.NEEDS_ATTENTION


class DeviceMonitor:
    """Runs one detection pass over both phones. Safe to call repeatedly (polling)."""

    def __init__(self, iphone_detector: Detector, android_detector: Detector):
        self.iphone_detector = iphone_detector
        self.android_detector = android_detector
        self._last: DeviceSnapshot | None = None

    def poll(self) -> DeviceSnapshot:
        snapshot = DeviceSnapshot(
            iphone_result=self._safe(self.iphone_detector, "iPhone"),
            android_result=self._safe(self.android_detector, "Android"),
        )
        if snapshot != self._last:
            log.info(
                "Devices changed: iPhone=%s, Android=%s, readiness=%s",
                snapshot.iphone and snapshot.iphone.status.value,
                snapshot.android and snapshot.android.status.value,
                snapshot.readiness.value,
            )
        self._last = snapshot
        return snapshot

    @staticmethod
    def _safe(detector: Detector, label: str) -> DetectionResult:
        try:
            return detector.detect()
        except Exception:  # noqa: BLE001 - one side failing must not crash the other
            log.exception("%s detection failed unexpectedly", label)
            return DetectionResult(
                problem=Guidance(
                    title=f"Couldn't check the {label} phone",
                    message="Something unexpected happened. Details are in the log file.",
                    steps=("Unplug the phone, plug it back in and click \"Check again\".",),
                )
            )
