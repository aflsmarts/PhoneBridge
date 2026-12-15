"""Version 2, item 7: security, origin and authenticity audit. Read-only.

- iPhone, reliable: the model number's first letter (M new retail, F Apple refurbished,
  N Apple replacement, P personalised/engraved), the region code, and whether it is
  supervised or enrolled in device management (cloud configuration, configuration profiles).
- iPhone, *limit:* Find My / Activation Lock and carrier lock can't be read reliably over
  USB, so the audit shows where to check them in Settings instead of guessing.
- Android: lists apps holding device admin, accessibility services, notification access,
  draw-over-other-apps or install-unknown-apps. It only flags them, with the steps to review
  each in Settings. It never disables or removes anything.
No Qt here.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from phonebridge.devices.adb import Adb, AdbError
from phonebridge.domain import guidance
from phonebridge.domain.guidance import Guidance, PhoneBridgeError
from phonebridge.transfer.target import DeviceDisconnected

log = logging.getLogger(__name__)

MODEL_PREFIX = {
    "M": "New retail device",
    "F": "Refurbished by Apple (or a carrier)",
    "N": "Replacement device from Apple",
    "P": "Personalised (engraved) device",
    "3": "Demo / display unit",
}
REGIONS = {
    "LL/A": "United States", "B/A": "United Kingdom / Ireland", "C/A": "Canada",
    "X/A": "Australia", "ZP/A": "Hong Kong / Macau", "CH/A": "China", "J/A": "Japan",
    "HN/A": "India", "ZD/A": "Europe", "DN/A": "Austria / Germany / Netherlands",
    "FN/A": "France / Luxembourg", "TY/A": "Italy", "QL/A": "Spain / Portugal / Italy",
    "KH/A": "South Korea", "ZA/A": "Singapore", "TH/A": "Thailand", "AE/A": "UAE / Gulf",
    "BR/A": "Brazil", "LZ/A": "Chile / Paraguay / Uruguay", "E/A": "Mexico",
    "RU/A": "Russia", "TU/A": "Turkey", "ZQ/A": "Jamaica", "PP/A": "Philippines",
}

ACTIVATION_LOCK_CHECK = Guidance(
    "Check Activation Lock and carrier lock on the iPhone",
    "These can't be read reliably over USB, so PhoneBridge doesn't guess.",
    ("Activation Lock: Settings > [your name] > Find My > Find My iPhone. If it's on, the "
     "seller must sign out of their Apple Account before you buy it.",
     "Carrier lock: Settings > General > About > Carrier Lock. \"No SIM restrictions\" "
     "means it's unlocked."))


@dataclass(frozen=True)
class AuditItem:
    flagged: bool
    title: str
    detail: str
    steps: tuple[str, ...] = ()


@dataclass
class AuditReport:
    items: list[AuditItem] = field(default_factory=list)
    guidance: Guidance | None = None


def iphone_origin(values: dict[str, Any], cloud: dict[str, Any] | None,
                  profiles: list[str] | None) -> AuditReport:
    report = AuditReport(guidance=ACTIVATION_LOCK_CHECK)
    model = str(values.get("ModelNumber") or "")
    region = str(values.get("RegionInfo") or "")
    if model:
        kind = MODEL_PREFIX.get(model[:1], "Unknown type")
        report.items.append(AuditItem(model[:1] in {"F", "N", "3"},
                                      f"Model {model}{region}: {kind}",
                                      "Read from the iPhone's own model number. Settings > "
                                      "General > About shows the same."))
    if region:
        report.items.append(AuditItem(False, f"Sold for: {REGIONS.get(region, 'region ' + region)}",
                                      "The region the iPhone was made for (its region code)."))
    if cloud is not None:
        supervised = bool(cloud.get("IsSupervised"))
        org = cloud.get("OrganizationName")
        mdm = bool(cloud.get("ConfigurationWasApplied") or cloud.get("IsMDMUnremovable")
                   or org)
        if supervised or mdm:
            report.items.append(AuditItem(
                True, "Managed by an organisation" + (f": {org}" if org else ""),
                "This iPhone is supervised or enrolled in device management, so a company "
                "or school can control it. If you're buying it, ask for it to be released.",
                ("Settings > General > VPN & Device Management shows who manages it.",)))
        else:
            report.items.append(AuditItem(False, "Not supervised or managed",
                                          "No organisation manages this iPhone."))
    if profiles:
        report.items.append(AuditItem(True, f"{len(profiles)} configuration profile(s) "
                                            "installed", ", ".join(profiles[:5]),
                                      ("Review them in Settings > General > VPN & Device "
                                       "Management. Remove any you don't recognise.",)))
    return report


# --- Android ---------------------------------------------------------------------------------

_COMPONENT = re.compile(r"([a-zA-Z][\w.]*)/[\w.$]+")
_ADMIN = re.compile(r"ComponentInfo\{([a-zA-Z][\w.]*)/")
_APPOPS_PACKAGE = re.compile(r"^\s*([a-zA-Z][\w]*(?:\.[\w]+)+)\s*$", re.MULTILINE)

SETTINGS_STEPS = {
    "admin": "Settings > Security > Device admin apps (on Samsung: Biometrics and security > "
             "Other security settings > Device admin apps).",
    "accessibility": "Settings > Accessibility > Installed apps (or Downloaded apps).",
    "notifications": "Settings > Apps > Special app access > Notification access.",
    "overlay": "Settings > Apps > Special app access > Display over other apps.",
    "unknown": "Settings > Apps > Special app access > Install unknown apps.",
}
# Common, expected holders that are shown but not flagged.
EXPECTED = {"com.google.android.gms", "com.android.systemui", "com.google.android.apps.nexuslauncher",
            "com.samsung.android.app.galaxyfinder", "com.google.android.marvin.talkback",
            "com.android.vending", "com.google.android.googlequicksearchbox",
            "com.samsung.android.forest"}


def parse_components(text: str) -> list[str]:
    """Packages from ``settings get secure enabled_accessibility_services`` style lists."""
    if not text or text.strip() in {"null", ""}:
        return []
    return sorted({m.group(1) for m in _COMPONENT.finditer(text)})


def parse_device_admins(text: str) -> list[str]:
    return sorted(set(_ADMIN.findall(text)))


def parse_appops_packages(text: str) -> list[str]:
    return sorted(set(_APPOPS_PACKAGE.findall(text)))


class SecurityAudit:
    def __init__(self, adb_provider: Callable[[], Adb | None], iphone_backend=None):
        self.adb_provider = adb_provider
        self.iphone = iphone_backend

    def iphone_report(self, udid: str) -> AuditReport:
        raw = asyncio.run(self.iphone.raw(udid))
        cloud, profiles = None, None
        try:
            cloud, profiles = asyncio.run(self.iphone.management(udid))
        except Exception as exc:  # noqa: BLE001 - shown as not readable
            log.info("Management state not readable: %s", exc)
        report = iphone_origin(raw.values, cloud, profiles)
        if cloud is None:
            report.items.append(AuditItem(False, "Management state not readable",
                                          "Check Settings > General > VPN & Device Management."))
        return report

    def android_report(self, serial: str) -> AuditReport:
        adb = self.adb_provider()
        if adb is None:
            raise PhoneBridgeError(guidance.ADB_MISSING)

        def read(command: str) -> str:
            try:
                result = adb.shell(serial, command, timeout=30)
            except AdbError as exc:
                raise DeviceDisconnected(str(exc)) from exc
            return result.stdout if result.returncode == 0 else ""

        groups = {
            "admin": ("Device admin apps", parse_device_admins(read("dumpsys device_policy"))),
            "accessibility": ("Accessibility services", parse_components(
                read("settings get secure enabled_accessibility_services"))),
            "notifications": ("Notification access", parse_components(
                read("settings get secure enabled_notification_listeners"))),
            "overlay": ("Display over other apps", parse_appops_packages(
                read("cmd appops query-op --user 0 SYSTEM_ALERT_WINDOW allow"))),
            "unknown": ("Install unknown apps", parse_appops_packages(
                read("cmd appops query-op --user 0 REQUEST_INSTALL_PACKAGES allow"))),
        }
        report = AuditReport()
        for key, (title, packages) in groups.items():
            unusual = [p for p in packages if p not in EXPECTED]
            if not packages:
                report.items.append(AuditItem(False, f"{title}: none", "Nothing to review."))
                continue
            report.items.append(AuditItem(
                bool(unusual), f"{title}: {len(packages)} app(s)", ", ".join(packages),
                (f"Review them in {SETTINGS_STEPS[key]} Turn off any you don't recognise.",)
                if unusual else ()))
        report.guidance = Guidance(
            "These are only flags", "Apps with these powers can be legitimate (password "
            "managers, launchers, accessibility tools). Stalkerware usually has a vague name "
            "and several of these powers at once. PhoneBridge doesn't change anything.")
        log.info("Android audit: %d flagged group(s)", sum(i.flagged for i in report.items))
        return report
