"""Version 2, item 6: the connection doctor.

Looks at what detection found (drivers, Trust, USB debugging) and lists each check with a
plain answer and, where PhoneBridge can do something about it, a fix button:

- **Restart Android tools**: restarts ADB on the PC. A phone that hadn't been allowed then
  asks again, and an "offline" phone usually comes back.
- **Ask the iPhone to trust this PC again**: shows "Trust This Computer?" again.
- **Open the download page**: for Apple's driver or the phone maker's USB driver.

*Windows:* PhoneBridge can't install Apple's or a phone maker's USB driver silently, so the
user installs those from the link. No Qt here.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from phonebridge.devices.adb import Adb, AdbError
from phonebridge.domain import guidance
from phonebridge.domain.devices import AndroidStatus, IPhoneStatus
from phonebridge.domain.guidance import Guidance

log = logging.getLogger(__name__)

OEM_DRIVERS_URL = "https://developer.android.com/studio/run/oem-usb"


class Status(Enum):
    OK = "ok"
    PROBLEM = "problem"
    INFO = "info"


class Fix(Enum):
    RESTART_ADB = "Restart Android tools"
    ASK_TRUST = "Ask the iPhone again"
    OPEN_LINK = "Open the download page"


@dataclass(frozen=True)
class Finding:
    status: Status
    title: str
    detail: str = ""
    guidance: Guidance | None = None
    fix: Fix | None = None
    target: str | None = None  # The iPhone's UDID for ASK_TRUST, the URL for OPEN_LINK.


ANDROID_DRIVER = Guidance(
    "Windows may need the phone maker's USB driver",
    "If an Android phone with USB debugging on still isn't found, Windows may be missing its "
    "USB driver. PhoneBridge can't install drivers for you.",
    ("Open the download page and pick your phone's maker (Samsung, Xiaomi, and so on).",
     "Install the driver, then unplug and plug the phone back in."),
    link=OEM_DRIVERS_URL, link_text="Phone makers' USB drivers")

ASKED_TRUST = Guidance("Check the iPhone", "Unlock it and tap Trust, then enter its passcode.")
TRUST_FAILED = Guidance(
    "The iPhone didn't show the question",
    "Unplug it and plug it back in while it's unlocked. If you tapped \"Don't Trust\" "
    "before, follow the steps above to reset that choice.")
ADB_RESTARTED = Guidance("Android tools restarted",
                         "If the phone asks to allow USB debugging, tap Allow.")
ADB_RESTART_FAILED = Guidance("Couldn't restart the Android tools",
                              "Restart the PC, then try again.")


def diagnose(snapshot, adb_available: bool) -> list[Finding]:
    """Every check, problems first."""
    findings: list[Finding] = []
    iphones = snapshot.iphone_result
    if iphones.problem in (guidance.APPLE_DRIVER_MISSING, guidance.APPLE_DRIVER_NOT_RUNNING):
        item = iphones.problem
        findings.append(Finding(Status.PROBLEM, item.title, item.message, item,
                                Fix.OPEN_LINK if item.link else None, item.link))
    elif iphones.problem is not None:
        findings.append(Finding(Status.PROBLEM, iphones.problem.title, iphones.problem.message,
                                iphones.problem))
    else:
        findings.append(Finding(Status.OK, "Apple's iPhone driver is working"))
        for phone in iphones.devices:
            name = phone.name or phone.display_model
            if phone.status is IPhoneStatus.READY:
                findings.append(Finding(Status.OK, f"{name} trusts this PC"))
            elif phone.status in (IPhoneStatus.WAITING_FOR_TRUST, IPhoneStatus.TRUST_DENIED):
                item = phone.guidance
                findings.append(Finding(Status.PROBLEM, f"{name}: {item.title}", item.message,
                                        item, Fix.ASK_TRUST, phone.udid))
            elif phone.guidance is not None:
                findings.append(Finding(Status.PROBLEM, f"{name}: {phone.guidance.title}",
                                        phone.guidance.message, phone.guidance))
            else:
                findings.append(Finding(Status.PROBLEM, f"{name} isn't answering",
                                        "Unplug it and plug it back in.",
                                        guidance.IPHONE_NOT_FOUND))
        if not iphones.devices:
            findings.append(Finding(Status.INFO, "No iPhone plugged in",
                                    "If one is plugged in, check the cable and unlock it.",
                                    guidance.IPHONE_NOT_FOUND))

    androids = snapshot.android_result
    if not adb_available:
        findings.append(Finding(Status.PROBLEM, guidance.ADB_MISSING.title,
                                guidance.ADB_MISSING.message, guidance.ADB_MISSING))
    elif androids.problem is not None:
        findings.append(Finding(Status.PROBLEM, androids.problem.title, androids.problem.message,
                                androids.problem, Fix.RESTART_ADB))
    else:
        findings.append(Finding(Status.OK, "Android tools are working"))
        for phone in androids.devices:
            name = phone.display_model
            if phone.status is AndroidStatus.READY:
                findings.append(Finding(Status.OK, f"{name}: USB debugging allowed"))
            elif phone.status in (AndroidStatus.UNAUTHORIZED, AndroidStatus.OFFLINE):
                item = phone.guidance
                findings.append(Finding(Status.PROBLEM, f"{name}: {item.title}", item.message,
                                        item, Fix.RESTART_ADB))
            elif phone.guidance is not None:
                findings.append(Finding(Status.PROBLEM, f"{name}: {phone.guidance.title}",
                                        phone.guidance.message, phone.guidance))
        if not androids.devices:
            findings.append(Finding(Status.INFO, "No Android phone found",
                                    "Usually USB debugging is off, or Windows needs the phone "
                                    "maker's USB driver.", guidance.ANDROID_NOT_FOUND))
            findings.append(Finding(Status.INFO, ANDROID_DRIVER.title, ANDROID_DRIVER.message,
                                    ANDROID_DRIVER, Fix.OPEN_LINK, OEM_DRIVERS_URL))
    order = {Status.PROBLEM: 0, Status.INFO: 1, Status.OK: 2}
    return sorted(findings, key=lambda f: order[f.status])


class ConnectionDoctor:
    def __init__(self, adb_provider: Callable[[], Adb | None], iphone_backend,
                 open_url: Callable[[str], None]):
        self.adb_provider = adb_provider
        self.iphone_backend = iphone_backend
        self.open_url = open_url

    def apply(self, finding: Finding) -> Guidance | None:
        """Runs a finding's fix. Returns what to tell the user (None: nothing to say)."""
        if finding.fix is Fix.OPEN_LINK and finding.target:
            self.open_url(finding.target)
            return None
        if finding.fix is Fix.RESTART_ADB:
            adb = self.adb_provider()
            if adb is None:
                return guidance.ADB_MISSING
            try:
                adb.restart_server()
            except AdbError as exc:
                log.warning("ADB restart failed: %s", exc)
                return ADB_RESTART_FAILED
            log.info("Connection doctor: restarted ADB")
            return ADB_RESTARTED
        if finding.fix is Fix.ASK_TRUST and finding.target:
            try:
                asyncio.run(self.iphone_backend.pair(finding.target))
            except Exception as exc:  # noqa: BLE001 - shown as a friendly message
                log.info("Trust prompt: %s", exc)
                return TRUST_FAILED
            log.info("Connection doctor: the iPhone was asked to trust this PC")
            return ASKED_TRUST
        return None
