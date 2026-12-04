"""Version 2, item 7 (part 2): security audit, network and SIM, bug report, screen recording,
fastboot restart and ADB over Wi-Fi."""

from __future__ import annotations

import pytest

from phonebridge.devices.adb import Adb, RunResult, UnsafeCommandError, exec_out_allowed
from phonebridge.devices.fastboot import Fastboot, fastboot_executable_name, find_fastboot
from phonebridge.domain.guidance import PhoneBridgeError
from phonebridge.services.android_advanced import (
    NO_FASTBOOT,
    RECORDING_UNSUPPORTED,
    AndroidAdvanced,
    phone_ip,
)
from phonebridge.services.device_info_service import PhoneRef
from phonebridge.services.network_info import (
    IPHONE_LIMIT,
    NetworkInfo,
    carrier_from_bundle,
    parse_ping,
    parse_telephony,
    parse_wifi,
    signal_quality,
)
from phonebridge.services.security_audit import (
    SecurityAudit,
    iphone_origin,
    parse_appops_packages,
    parse_components,
    parse_device_admins,
)
from phonebridge.simulator.android import SimulatedAndroid
from phonebridge.simulator.iphone import SIM_UDID, SimulatedIPhone

ANDROID = PhoneRef("android", "A1", "Pixel 6a")
IPHONE = PhoneRef("iphone", SIM_UDID, "Sam's iPhone")


def android(tmp_path, **kwargs):
    phone = SimulatedAndroid(tmp_path / "a", serial="A1", **kwargs)
    return phone, Adb("adb", runner=phone)


# --- Guard -----------------------------------------------------------------------------------


@pytest.mark.parametrize(("command", "ok"), [
    ("screencap -p", True),
    ("screenrecord --output-format=h264 --time-limit 30 -", True),
    ("screenrecord --output-format=h264 --time-limit 180 -", True),
    ("screenrecord --output-format=h264 --time-limit 181 -", False),
    ("screenrecord --output-format=h264 --time-limit 0 -", False),
    ("screenrecord /sdcard/x.mp4", False),  # Would leave a file on the phone.
    ("screenrecord --output-format=h264 --time-limit 30 - ; rm -rf /sdcard", False),
    ("cat /sdcard/x", False),
])
def test_exec_out_allow_list(command, ok):
    assert exec_out_allowed(command) is ok


def test_network_addresses_and_codes_checked():
    adb = Adb("adb", runner=lambda a, t: RunResult(0, "", ""))
    for bad in ("evil.com:5555", "1.2.3.4", "1.2.3.4:5555; rm x", "--help"):
        with pytest.raises(UnsafeCommandError):
            adb.connect(bad)
        with pytest.raises(UnsafeCommandError):
            adb.disconnect(bad)
    for code in ("12345", "abcdef", "1234567"):
        with pytest.raises(UnsafeCommandError):
            adb.pair("192.168.1.42:37000", code)
    with pytest.raises(UnsafeCommandError):
        adb.tcpip("A1", 80)


def test_fastboot_only_lists_and_restarts(tmp_path):
    calls = []

    def runner(args, timeout):
        calls.append(list(args[1:]))
        return RunResult(0, "ABC123\tfastboot\n", "")

    fastboot = Fastboot("fastboot", runner=runner)
    assert fastboot.devices() == ["ABC123"]
    with pytest.raises(PermissionError):
        fastboot.reboot("ABC123", user_confirmed=False)
    fastboot.reboot("ABC123", user_confirmed=True)
    assert calls == [["devices"], ["-s", "ABC123", "reboot"]]
    for args in (["flash", "boot", "x.img"], ["oem", "unlock"], ["erase", "userdata"],
                 ["flashing", "unlock"], ["-w"], ["reboot", "bootloader"]):
        with pytest.raises(UnsafeCommandError):
            fastboot._call(args)
    assert len(calls) == 2
    (tmp_path / "adb").write_text("")
    (tmp_path / fastboot_executable_name()).write_text("")
    assert find_fastboot(tmp_path / "adb") == tmp_path / fastboot_executable_name()


def test_fastboot_restart_service():
    advanced = AndroidAdvanced(lambda: None, fastboot_factory=lambda _a: None)
    assert advanced.fastboot_restart(user_confirmed=True) is NO_FASTBOOT
    fastboot = Fastboot("fastboot", runner=lambda a, t: RunResult(0, "X1\tfastboot\n", ""))
    advanced = AndroidAdvanced(lambda: None, fastboot_factory=lambda _a: fastboot)
    assert advanced.fastboot_phones() == ["X1"]
    assert advanced.fastboot_restart(user_confirmed=True).title == "The phone is restarting"
    with pytest.raises(PermissionError):
        advanced.fastboot_restart(user_confirmed=False)


# --- Security audit --------------------------------------------------------------------------


def test_iphone_origin_new_and_refurbished():
    report = iphone_origin({"ModelNumber": "MLPF3", "RegionInfo": "B/A"}, {}, [])
    titles = [i.title for i in report.items]
    assert titles[0] == "Model MLPF3B/A: New retail device" and not report.items[0].flagged
    assert "Sold for: United Kingdom / Ireland" in titles
    assert "Not supervised or managed" in titles
    assert not any(i.flagged for i in report.items)
    assert "Carrier Lock" in " ".join(report.guidance.steps)

    report = iphone_origin({"ModelNumber": "FLPF3", "RegionInfo": "QQ/A"},
                           {"IsSupervised": True, "OrganizationName": "Acme"}, ["Acme MDM"])
    flagged = {i.title for i in report.items if i.flagged}
    assert flagged == {"Model FLPF3QQ/A: Refurbished by Apple (or a carrier)",
                       "Managed by an organisation: Acme", "1 configuration profile(s) installed"}
    assert "Sold for: region QQ/A" in [i.title for i in report.items]


def test_iphone_audit_from_phone():
    iphone = SimulatedIPhone(managed_by="Contoso School")
    report = SecurityAudit(lambda: None, iphone).iphone_report(SIM_UDID)
    assert any(i.flagged and "Contoso School" in i.title for i in report.items)

    class Unreadable(SimulatedIPhone):
        async def management(self, udid):
            raise RuntimeError("no service")

    report = SecurityAudit(lambda: None, Unreadable()).iphone_report(SIM_UDID)
    assert "Management state not readable" in [i.title for i in report.items]


def test_android_parsers():
    assert parse_components("null") == []
    assert parse_components("com.a.b/.S:com.c.d/com.c.d.X$1") == ["com.a.b", "com.c.d"]
    text = "Enabled Device Admins (User 0, provisioningState: 0):\n  admin=ComponentInfo{com.x.mdm/com.x.mdm.Admin}\n"
    assert parse_device_admins(text) == ["com.x.mdm"]
    assert parse_appops_packages("com.a.b\n  com.c.d\nNo operations.\n") == ["com.a.b", "com.c.d"]


def test_android_audit_only_reads(tmp_path):
    phone, adb = android(tmp_path)
    before = (dict(phone.settings), dict(phone.package_states))
    report = SecurityAudit(lambda: adb).android_report("A1")
    items = {i.title.split(":")[0]: i for i in report.items}
    assert items["Accessibility services"].flagged
    assert "com.system.update.service" in items["Accessibility services"].detail
    assert "Accessibility" in items["Accessibility services"].steps[0]
    assert not items["Device admin apps"].flagged  # Only Google Play services.
    assert (dict(phone.settings), dict(phone.package_states)) == before
    assert report.guidance.title == "These are only flags"


def test_audit_needs_adb():
    with pytest.raises(PhoneBridgeError):
        SecurityAudit(lambda: None).android_report("A1")


# --- Network ---------------------------------------------------------------------------------


def test_network_parsers():
    text = ("mSignalStrength=SignalStrength:{mLte=CellSignalStrengthLte: rssi=-65 rsrp=-2147483647"
            " rsrp=-96 rsrq=-11} mOperatorAlphaLong=Vodafone UK, mDataNetworkType=NETWORK_TYPE_LTE")
    assert parse_telephony(text) == (-96, "Vodafone UK", "LTE")
    assert parse_telephony("mOperatorAlphaLong=null") == (None, None, None)
    wifi = ('mWifiInfo SSID: "Home", BSSID: aa, RSSI: -58, Link speed: 433Mbps, '
            "Frequency: 5180MHz")
    assert parse_wifi(wifi) == ("Home", -58, "5 GHz", 433)
    assert parse_wifi("mWifiInfo SSID: <unknown ssid>, RSSI: -127, Frequency: 2412MHz") == (
        None, None, "2.4 GHz", None)
    assert parse_wifi("nothing") == (None, None, None, None)
    assert carrier_from_bundle("com.apple.Verizon_US") == "Verizon"
    assert carrier_from_bundle("com.apple.T_Mobile_US") == "T Mobile"
    assert carrier_from_bundle("") is None
    assert parse_ping("rtt min/avg/max/mdev = 10.1/21.5/30.2/4.0 ms") == 21.5
    assert [signal_quality(x) for x in (-80, -95, -105, -120, None)] == [
        "Excellent", "Good", "Fair", "Poor", None]


def test_android_network_report(tmp_path):
    _phone, adb = android(tmp_path)
    report = NetworkInfo(lambda: adb).android_report("A1")
    assert (report.sim, report.carrier, report.signal_dbm, report.signal_quality) == (
        "Ready", "EE", -96, "Good")
    assert (report.wifi_ssid, report.wifi_rssi, report.wifi_band, report.wifi_link_mbps) == (
        "Home", -58, "5 GHz", 433)
    assert report.ping_ms is not None and report.dns_ok is True
    quick = NetworkInfo(lambda: adb).android_report("A1", run_checks=False)
    assert quick.ping_ms is None and quick.dns_ok is None


def test_iphone_network_says_what_it_cant_read():
    report = NetworkInfo(lambda: None, SimulatedIPhone()).iphone_report(SIM_UDID)
    assert report.sim == "Ready" and report.carrier == "EE"
    assert report.signal_dbm is None and report.wifi_rssi is None
    assert report.notes == [IPHONE_LIMIT]
    report = NetworkInfo(lambda: None, SimulatedIPhone(
        sim_status="kCTSIMSupportSIMStatusNotInserted")).iphone_report(SIM_UDID)
    assert report.sim == "No SIM"


# --- Bug report, recording, Wi-Fi ------------------------------------------------------------


def test_bugreport_saved_on_pc(tmp_path):
    phone, adb = android(tmp_path)
    path = AndroidAdvanced(lambda: adb).bugreport("A1", tmp_path / "out")
    assert path.suffix == ".zip" and path.read_bytes().startswith(b"PK")
    assert phone.bugreports == 1


def test_screen_recording(tmp_path):
    phone, adb = android(tmp_path)
    path = AndroidAdvanced(lambda: adb).record_screen("A1", 999, tmp_path / "rec")
    assert path.suffix == ".h264" and path.stat().st_size > 64  # No ffmpeg: raw stream.
    assert phone.recordings == 1
    old, old_adb = android(tmp_path / "old", sdk=24)
    with pytest.raises(PhoneBridgeError) as err:
        AndroidAdvanced(lambda: old_adb).record_screen("A1", 10, tmp_path / "rec2")
    assert err.value.guidance is RECORDING_UNSUPPORTED
    assert not (tmp_path / "rec2").exists()


def test_screen_recording_remuxed_with_ffmpeg(tmp_path):
    from phonebridge.transfer.media import ffmpeg_path

    ffmpeg = ffmpeg_path()
    if not ffmpeg:
        pytest.skip("ffmpeg not available")
    _phone, adb = android(tmp_path)
    path = AndroidAdvanced(lambda: adb, ffmpeg=lambda: ffmpeg).record_screen(
        "A1", 5, tmp_path / "rec")
    # The simulated stream is only a header, so ffmpeg may refuse it; then the raw file stays.
    assert path.is_file() and path.suffix in {".mp4", ".h264"}
    assert len(list((tmp_path / "rec").iterdir())) == 1


def test_phone_ip():
    assert phone_ip("inet 127.0.0.1/8 scope host\n    inet 192.168.1.42/24 brd") == \
        "192.168.1.42"
    assert phone_ip("") is None


def test_wifi_on_off_and_pair(tmp_path):
    phone, adb = android(tmp_path)
    advanced = AndroidAdvanced(lambda: adb)
    with pytest.raises(PermissionError):
        advanced.wifi_on("A1", user_confirmed=False)
    assert phone.tcpip_port is None
    address = advanced.wifi_on("A1", user_confirmed=True)
    assert address == "192.168.1.42:5555" and phone.wifi_connected == address
    assert advanced.wifi_off(address).title == "Back to USB only"
    assert phone.tcpip_port is None and phone.wifi_connected is None
    with pytest.raises(PermissionError):
        advanced.pair("192.168.1.42:37000", "123456", None, user_confirmed=False)
    with pytest.raises(PhoneBridgeError):
        advanced.pair("192.168.1.42:37000", "000000", None, user_confirmed=True)
    phone.tcpip_port = 41234
    assert advanced.pair("192.168.1.42:37000", "123456", "192.168.1.42:41234",
                         user_confirmed=True) == "192.168.1.42:41234"
    assert phone.wifi_connected == "192.168.1.42:41234"


# --- UI --------------------------------------------------------------------------------------


def test_security_tab(qtbot, tmp_path):
    from phonebridge.ui.toolkit.security import NA, SecurityFlow, SecurityPanel

    _phone, adb = android(tmp_path)
    iphone = SimulatedIPhone()
    panel = SecurityPanel()
    qtbot.addWidget(panel)
    flow = SecurityFlow(panel, SecurityAudit(lambda: adb, iphone),
                        NetworkInfo(lambda: adb, iphone))
    flow.show_phone(ANDROID)
    panel.audit_button.click()
    qtbot.waitUntil(lambda: panel.audit_rows.count() == 5, timeout=10_000)
    panel.net_button.click()
    qtbot.waitUntil(lambda: panel.net_values["carrier"].text() == "EE", timeout=10_000)
    assert panel.net_values["signal"].text() == "-96 dBm (Good)"
    qtbot.waitUntil(lambda: not flow.busy, timeout=10_000)
    flow.show_phone(IPHONE)
    assert panel.audit_rows.count() == 0 and "model number" in panel.audit_intro.text()
    panel.net_button.click()
    qtbot.waitUntil(lambda: panel.net_values["sim"].text() == "Ready", timeout=10_000)
    assert panel.net_values["signal"].text() == NA and "iPhone" in panel.net_note.text()
    flow.wait()


def test_android_extras_tab(qtbot, tmp_path):
    from phonebridge.ui.toolkit.security import AndroidExtrasFlow, AndroidExtrasPanel

    phone, adb = android(tmp_path)
    asked, answer = [], [True]
    panel = AndroidExtrasPanel()
    qtbot.addWidget(panel)
    flow = AndroidExtrasFlow(panel, AndroidAdvanced(lambda: adb), tmp_path / "extras",
                             lambda t, m: asked.append(t) or answer[0])
    flow.show_phone(ANDROID)
    answer[0] = False
    panel.bug_button.click()
    assert phone.bugreports == 0 and len(asked) == 1  # Declined: nothing made.
    answer[0] = True
    panel.bug_button.click()
    qtbot.waitUntil(lambda: phone.bugreports == 1 and not flow.busy, timeout=10_000)
    assert "Saved" in panel.status.text()
    panel.rec_seconds.setValue(5)
    panel.rec_button.click()
    qtbot.waitUntil(lambda: phone.recordings == 1 and not flow.busy, timeout=10_000)
    panel.wifi_button.click()
    qtbot.waitUntil(lambda: flow.wifi_address == "192.168.1.42:5555", timeout=10_000)
    assert panel.usb_button.isVisibleTo(panel)
    flow.close()  # Quitting closes the port again.
    assert phone.tcpip_port is None and flow.wifi_address is None
    flow.show_phone(IPHONE)
    assert flow.phone is None
    flow.wait()


def test_doctor_fastboot_card(qtbot):
    from phonebridge.services.connection_doctor import ConnectionDoctor
    from phonebridge.services.recovery_helpers import RecoveryHelpers
    from phonebridge.ui.toolkit.troubleshoot import DoctorFlow, DoctorPanel

    restarted = []
    panel = DoctorPanel()
    qtbot.addWidget(panel)
    panel.show()
    flow = DoctorFlow(panel, ConnectionDoctor(lambda: None, None, lambda _u: None),
                      RecoveryHelpers(lambda: None, None), adb_available=lambda: False,
                      check_again=lambda: None, confirm=lambda t, m: True,
                      fastboot_restart=lambda **kw: restarted.append(kw) or NO_FASTBOOT)
    assert panel.fastboot_card.isVisibleTo(panel)
    panel.fastboot_button.click()
    qtbot.waitUntil(lambda: not flow.busy and bool(restarted), timeout=10_000)
    assert restarted == [{"user_confirmed": True}]
    assert panel.result.isVisibleTo(panel)
    flow.wait()
