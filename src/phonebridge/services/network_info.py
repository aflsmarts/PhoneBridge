"""Version 2, item 7: network, cellular and SIM. Read-only.

- Android: mobile signal (RSRP/dBm) from ``dumpsys telephony.registry``, Wi-Fi band, RSSI
  and link speed from ``dumpsys wifi``, SIM state, and read-only checks (DNS and ping).
- iPhone, *limit:* only SIM presence and the carrier are readable over USB. Signal strength
  and Wi-Fi RSSI aren't, and the tab says so.
No Qt here.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from phonebridge.devices.adb import Adb, AdbError
from phonebridge.domain import guidance
from phonebridge.domain.guidance import PhoneBridgeError
from phonebridge.transfer.target import DeviceDisconnected

log = logging.getLogger(__name__)

IPHONE_LIMIT = ("An iPhone only shares whether a SIM is in and the carrier over USB. Signal "
                "strength and Wi-Fi details aren't readable; see Settings > Wi-Fi and the "
                "signal bars instead.")


@dataclass
class NetworkReport:
    sim: str | None = None
    carrier: str | None = None
    network_type: str | None = None
    signal_dbm: int | None = None  # RSRP for LTE/5G, else dBm
    signal_quality: str | None = None
    wifi_ssid: str | None = None
    wifi_rssi: int | None = None
    wifi_band: str | None = None
    wifi_link_mbps: int | None = None
    dns_ok: bool | None = None
    ping_ms: float | None = None
    notes: list[str] = field(default_factory=list)


def signal_quality(dbm: int | None) -> str | None:
    if dbm is None:
        return None
    return ("Excellent" if dbm >= -85 else "Good" if dbm >= -100 else "Fair" if dbm >= -110
            else "Poor")


_RSRP = re.compile(r"\brsrp=(-\d+)")
_DBM = re.compile(r"\b(?:ss)?rsrp=(-\d+)|\bdbm=(-\d+)", re.IGNORECASE)
_LTE_VALID = range(-140, -43)


def parse_telephony(text: str) -> tuple[int | None, str | None, str | None]:
    """(signal dBm, carrier, network type) from ``dumpsys telephony.registry``."""
    dbm = None
    for match in _DBM.finditer(text):
        value = int(match.group(1) or match.group(2))
        if value in _LTE_VALID:
            dbm = value
            break
    carrier = None
    match = re.search(r"mOperatorAlphaLong=([^,}\n]+)", text) or re.search(
        r"OperatorAlphaLong\s*=\s*([^,}\n]+)", text)
    if match and match.group(1).strip() not in {"null", ""}:
        carrier = match.group(1).strip()
    kind = None
    match = re.search(r"(?:mDataNetworkType|getRilDataRadioTechnology|accessNetworkTechnology)"
                      r"=([A-Za-z0-9_]+)", text)
    if match:
        kind = match.group(1).replace("NETWORK_TYPE_", "").replace("_", " ")
    return dbm, carrier, kind


def parse_wifi(text: str) -> tuple[str | None, int | None, str | None, int | None]:
    """(SSID, RSSI, band, link speed) from ``dumpsys wifi``'s current ``mWifiInfo`` line."""
    line = next((x for x in text.splitlines() if "mWifiInfo" in x and "SSID" in x), "")
    if not line:
        return None, None, None, None
    ssid = re.search(r'SSID: "?([^",]*)"?', line)
    rssi = re.search(r"RSSI: (-?\d+)", line)
    freq = re.search(r"Frequency: (\d+)", line)
    speed = re.search(r"Link speed: (\d+)", line)
    band = None
    if freq:
        mhz = int(freq.group(1))
        band = "2.4 GHz" if mhz < 3000 else "5 GHz" if mhz < 5925 else "6 GHz"
    name = ssid.group(1) if ssid else None
    if name in {"<unknown ssid>", ""}:
        name = None
    rssi_value = int(rssi.group(1)) if rssi else None
    if rssi_value is not None and rssi_value <= -127:
        rssi_value = None
    return name, rssi_value, band, int(speed.group(1)) if speed else None


def parse_ping(text: str) -> float | None:
    match = re.search(r"= [\d.]+/([\d.]+)/", text)
    return float(match.group(1)) if match else None


def carrier_from_bundle(bundle_id: str) -> str | None:
    """``com.apple.Verizon_US`` -> ``Verizon``: the carrier bundle's name without the
    country suffix."""
    name = re.sub(r"_[A-Za-z]{2}$", "", bundle_id.removeprefix("com.apple."))
    return name.replace("_", " ").strip() or None


class NetworkInfo:
    def __init__(self, adb_provider: Callable[[], Adb | None], iphone_backend=None):
        self.adb_provider = adb_provider
        self.iphone = iphone_backend

    def iphone_report(self, udid: str) -> NetworkReport:
        values = asyncio.run(self.iphone.raw(udid)).values
        report = NetworkReport(notes=[IPHONE_LIMIT])
        status = str(values.get("SIMStatus") or "")
        report.sim = ("Ready" if "Ready" in status else "No SIM" if "NotInserted" in status
                      else "Locked (PIN)" if "PIN" in status else status or None)
        bundles = values.get("CarrierBundleInfoArray") or []
        if isinstance(bundles, list) and bundles and isinstance(bundles[0], dict):
            report.carrier = carrier_from_bundle(str(bundles[0].get("CFBundleIdentifier", "")))
        return report

    def android_report(self, serial: str, run_checks: bool = True) -> NetworkReport:
        adb = self.adb_provider()
        if adb is None:
            raise PhoneBridgeError(guidance.ADB_MISSING)

        def read(command: str, timeout: float = 30) -> str:
            try:
                result = adb.shell(serial, command, timeout=timeout)
            except AdbError as exc:
                raise DeviceDisconnected(str(exc)) from exc
            return result.stdout

        report = NetworkReport()
        props = adb.getprops(serial)
        sim = (props.get("gsm.sim.state") or "").split(",")[0]
        report.sim = {"READY": "Ready", "LOADED": "Ready", "ABSENT": "No SIM",
                      "PIN_REQUIRED": "Locked (PIN)", "NOT_READY": "Not ready"}.get(
            sim, sim.title() or None)
        dbm, carrier, kind = parse_telephony(read("dumpsys telephony.registry"))
        report.signal_dbm, report.network_type = dbm, kind
        report.carrier = carrier or (props.get("gsm.operator.alpha") or "").split(",")[0] or None
        report.signal_quality = signal_quality(dbm)
        (report.wifi_ssid, report.wifi_rssi, report.wifi_band,
         report.wifi_link_mbps) = parse_wifi(read("dumpsys wifi", 60))
        if dbm is None:
            report.notes.append("This phone doesn't share its mobile signal over USB, or "
                                "there's no signal.")
        if run_checks:
            ping = read("ping -c 3 -W 2 8.8.8.8", 20)
            report.ping_ms = parse_ping(ping)
            dns = read("ping -c 1 -W 2 dns.google", 15)
            report.dns_ok = "unknown host" not in dns.lower() and bool(dns.strip())
        return report
