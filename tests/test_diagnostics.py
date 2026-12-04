"""Version 2, item 7 (part 1): panics, live syslog, charging, hardware checks, history."""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest

from phonebridge.devices.adb import Adb, UnsafeCommandError, check_shell_command_is_safe
from phonebridge.domain.device_info import BatteryInfo, DeviceInfo, StorageInfo
from phonebridge.services.charging import (
    ChargingService,
    android_current_ma,
    android_voltage_mv,
    iphone_sample,
)
from phonebridge.services.device_info_service import DeviceInfoService, PhoneRef
from phonebridge.services.hardware_checks import (
    COLOUR_FOLDER,
    IPHONE_CHECKS,
    HardwareChecks,
    checklist_text,
    parse_sensorservice,
)
from phonebridge.services.health_history import HealthHistory
from phonebridge.services.panic_analyser import PanicAnalyser, analyse_folder, analyse_text
from phonebridge.simulator.android import SimulatedAndroid
from phonebridge.simulator.iphone import SIM_UDID, SimulatedIPhone

ANDROID = PhoneRef("android", "A1", "Pixel 6a")
IPHONE = PhoneRef("iphone", SIM_UDID, "Sam's iPhone")


def android(tmp_path):
    phone = SimulatedAndroid(tmp_path / "a", serial="A1")
    return phone, Adb("adb", runner=phone)


def ips(panic: str, stamp: str = "2026-11-30 07:12:00.00 +0000") -> str:
    return (json.dumps({"bug_type": "210", "os_version": "iPhone OS 18.1 (22B83)",
                        "timestamp": stamp}) + "\n" + json.dumps({"panicString": panic}))


# --- Panic analyser --------------------------------------------------------------------------


@pytest.mark.parametrize(("panic", "part", "likely"), [
    ("userspace watchdog timeout: thermalmonitord\nMissing sensor(s): mic1 ",
     "charging-port flex (bottom microphone)", True),
    ("Missing sensor(s): Prs0", "barometer (often on the charging-port flex)", True),
    ("Missing sensor(s): TG0B", "battery or battery connector", True),
    ("no successful checkins from thermalmonitord", "a sensor the system can't read (often "
     "the charging-port flex or battery)", False),
    ("ANS2 Recoverable Panic - assert failed", "storage (NAND)", False),
    ("AOP PANIC - Unhandled exception", "always-on processor / a sensor on its bus", False),
    ("panic(cpu 0): bbpd baseband watchdog", "baseband (mobile modem)", False),
])
def test_panic_rules(panic, part, likely):
    finding = analyse_text("panic-full-2026-11-30-071200.ips", ips(panic))
    assert (finding.part, finding.likely) == (part, likely)
    assert finding.evidence and finding.evidence in panic
    assert finding.wording.startswith("Likely" if likely else "Possible")
    assert finding.when == datetime(2026, 11, 30, 7, 12)


def test_unknown_and_plain_text_panics(tmp_path):
    finding = analyse_text("panic-full-2020-01-02-030405.ips", "panic(cpu 0): something new")
    assert finding.part is None and finding.wording == "No known pattern"
    assert finding.when == datetime(2020, 1, 2, 3, 4, 5)
    (tmp_path / "Retired").mkdir()
    (tmp_path / "Retired" / "panic-full-2026-11-01-000000.ips").write_text(
        ips("Missing sensor(s): mic1", "2026-11-01 00:00:00"), encoding="utf-8")
    (tmp_path / "panic-full-2026-11-02-000000.ips").write_text(
        ips("Missing sensor(s): mic1", "2026-11-02 00:00:00"), encoding="utf-8")
    (tmp_path / "Spotify-2026.ips").write_text("{}", encoding="utf-8")  # Not a panic.
    summary = analyse_folder(tmp_path)
    assert summary.files_read == 2 and summary.findings[0].when.day == 2  # Newest first.
    assert summary.by_part() == [("charging-port flex (bottom microphone)", 2)]


def test_panics_from_phone_copy_only():
    iphone = SimulatedIPhone()
    summary = PanicAnalyser(iphone).from_phone(SIM_UDID)
    assert [f.part for f in summary.findings] == ["charging-port flex (bottom microphone)"]
    assert len(iphone.crash_files) == 4


# --- Charging --------------------------------------------------------------------------------


def test_iphone_charging_values():
    sample = iphone_sample({"InstantAmperage": 1450, "Voltage": 4105, "IsCharging": True,
                            "AdapterDetails": {"Watts": 20, "Description": "pd charger"}})
    assert (sample.current_ma, sample.voltage_mv, sample.adapter_watts) == (1450, 4105, 20.0)
    assert sample.watts == pytest.approx(5.95, 0.01)
    unsigned = iphone_sample({"InstantAmperage": 2**32 - 300, "Voltage": 99999})
    assert unsigned.current_ma == -300 and unsigned.voltage_mv is None


def test_android_units_never_guessed():
    assert android_current_ma("-512000") == -512
    assert android_current_ma("850") is None  # mA or µA? Not shown rather than wrong.
    assert android_current_ma("999999999") is None
    assert android_current_ma(None) is None
    assert android_voltage_mv("4012000") == 4012 and android_voltage_mv("4012") == 4012
    assert android_voltage_mv("12") is None


def test_charging_service(tmp_path):
    phone, adb = android(tmp_path)
    service = ChargingService(lambda: adb, SimulatedIPhone())
    sample = service.sample(ANDROID)
    assert sample.charging and sample.current_ma == 512 and sample.voltage_mv == 4012
    assert (sample.max_current_ma, sample.max_voltage_mv) == (500, 5000)
    phone.current_now = None
    assert service.sample(ANDROID).current_ma is None
    iphone_sample_ = service.sample(IPHONE)
    assert iphone_sample_.voltage_mv == 3880


# --- Hardware checks -------------------------------------------------------------------------


def test_settings_guard_and_pointer_location(tmp_path):
    for bad in ("settings put global adb_enabled 0", "settings delete system x",
                "settings reset secure"):
        with pytest.raises(UnsafeCommandError):
            check_shell_command_is_safe(bad)
    check_shell_command_is_safe("settings get system pointer_location")
    phone, adb = android(tmp_path)
    with pytest.raises(PermissionError):
        adb.set_pointer_location("A1", True, user_confirmed=False)
    adb.set_pointer_location("A1", True, user_confirmed=True)
    assert phone.settings == {"pointer_location": "1"}
    adb.set_pointer_location("A1", False, user_confirmed=False)  # Off never needs asking.
    assert phone.settings == {"pointer_location": "0"}


def test_sensors_vibration_and_colours(tmp_path):
    phone, adb = android(tmp_path)
    checks = HardwareChecks(lambda: adb)
    sensors = checks.sensors("A1")
    assert [(s.name, s.kind) for s in sensors] == [
        ("LSM6DSO Accelerometer", "accelerometer"), ("TMD3702 Proximity", "proximity"),
        ("TMD3702 Light", "light")]
    assert sensors[0].latest == "0.11, 9.80, 0.30" and sensors[1].latest is None
    assert checks.vibrate("A1", 34) and phone.vibrations == 1
    assert not checks.vibrate("A1", 23)
    paths = checks.save_colour_screens("A1")
    assert len(paths) == 6 and all(p.startswith(COLOUR_FOLDER) for p in paths)
    first = phone.local(paths[0])
    first.write_bytes(b"the user's own file")
    checks.save_colour_screens("A1")  # Add-only: never replaces.
    assert first.read_bytes() == b"the user's own file"


def test_old_sensorservice_format():
    text = ("Sensor List:\n0x00000001) BMI160 accelerometer | Bosch | version=1 |"
            "android.sensor.accelerometer | 0x1\n")
    assert parse_sensorservice(text)[0].kind == "accelerometer"


def test_checklist_text():
    text = checklist_text("Sam's iPhone", IPHONE_CHECKS, {"screen": True, "face_id": False})
    assert "[PASS] Screen and touch" in text and "[FAIL] Face ID" in text
    assert "[not checked] Loudspeaker" in text


# --- History ---------------------------------------------------------------------------------


def info(level=70, health=90, free=10**9):
    return DeviceInfo("android", "SERIAL-1", battery=BatteryInfo(level, health_percent=health),
                      storage=StorageInfo(64 * 10**9, free))


def test_history(tmp_path):
    history = HealthHistory(tmp_path / "h")
    t = datetime(2026, 11, 1, 9, 0)
    assert history.record(info(), t) is not None
    assert history.record(info(), t + timedelta(minutes=5)) is None  # Rate-limited.
    history.record(info(60, 89), t + timedelta(days=7))
    snaps = history.load("android", "SERIAL-1")
    assert [s.health_percent for s in snaps] == [90, 89]
    files = list((tmp_path / "h").iterdir())
    assert len(files) == 1 and "SERIAL" not in files[0].name  # No serial in the file name.
    with files[0].open("a", encoding="utf-8") as handle:
        handle.write("not json\n")
    assert len(history.load("android", "SERIAL-1")) == 2


# --- UI --------------------------------------------------------------------------------------


def make_flow(qtbot, tmp_path, asked=None):
    from phonebridge.ui.toolkit.diagnostics import DiagnosticsFlow, DiagnosticsPanel

    phone, adb = android(tmp_path)
    iphone = SimulatedIPhone()
    panel = DiagnosticsPanel()
    qtbot.addWidget(panel)
    panel.show()
    saved = tmp_path / "out.txt"
    flow = DiagnosticsFlow(panel, PanicAnalyser(iphone), iphone,
                           ChargingService(lambda: adb, iphone), HardwareChecks(lambda: adb),
                           DeviceInfoService(iphone, lambda: adb), HealthHistory(tmp_path / "h"),
                           lambda t, m: (asked.append(t) if asked is not None else None) or True,
                           choose_save=lambda _n: saved)
    return flow, panel, phone, iphone, saved


def test_diagnostics_tab_iphone(qtbot, tmp_path):
    flow, panel, _phone, _iphone, saved = make_flow(qtbot, tmp_path)
    flow.show_phone(IPHONE)
    qtbot.waitUntil(lambda: not flow.busy, timeout=10_000)
    assert panel.panic_card.isVisibleTo(panel) and not panel.android_tools.isVisibleTo(panel)
    assert len(flow.history.load("iphone", SIM_UDID)) == 1
    panel.panic_button.click()
    qtbot.waitUntil(lambda: panel.panic_rows.count() >= 2, timeout=10_000)
    panel.syslog_button.setChecked(True)
    qtbot.waitUntil(lambda: len(flow._syslog_lines) >= 20, timeout=10_000)
    panel.syslog_filter.setText("locationd")
    assert all("locationd" in x for x in panel.syslog_view.toPlainText().splitlines())
    panel.syslog_button.setChecked(False)
    qtbot.waitUntil(lambda: flow._syslog is None, timeout=10_000)
    panel.syslog_save.click()
    assert saved.read_text(encoding="utf-8").count("\n") >= 20
    flow.wait()


def test_diagnostics_tab_android(qtbot, tmp_path):
    asked = []
    flow, panel, phone, _iphone, saved = make_flow(qtbot, tmp_path, asked)
    flow.show_phone(ANDROID)
    qtbot.waitUntil(lambda: not flow.busy and flow.sdk == 34, timeout=10_000)
    panel.charging_button.setChecked(True)
    qtbot.waitUntil(lambda: panel.charging_values["current"].text() == "512 mA",
                    timeout=10_000)
    panel.charging_button.setChecked(False)
    qtbot.waitUntil(lambda: not flow.busy, timeout=10_000)
    panel.sensors_button.click()
    qtbot.waitUntil(lambda: panel.sensors.topLevelItemCount() == 3, timeout=10_000)
    panel.touch_button.setChecked(True)
    assert asked == ["Show touches on the phone?"] and phone.settings["pointer_location"] == "1"
    flow.show_phone(None)  # Leaving the phone turns it off again.
    assert phone.settings["pointer_location"] == "0"
    flow.show_phone(ANDROID)
    qtbot.waitUntil(lambda: not flow.busy, timeout=10_000)
    panel.check_boxes["speaker"].setCurrentIndex(1)
    panel.checks_save.click()
    assert "[PASS] Loudspeaker" in saved.read_text(encoding="utf-8")
    flow.wait()


def test_chart_renders(qtbot):
    from phonebridge.ui.chart import LineChart

    chart = LineChart("Battery health (%)", lambda v: f"{v:.0f}%")
    qtbot.addWidget(chart)
    chart.resize(500, 160)
    chart.set_points([(datetime(2026, 11, d), 90 - d / 10) for d in (1, 8, 15)])
    chart.grab()
    assert len(chart._plotted) == 3 and "15 Nov: 88%" in chart.accessibleDescription()
    chart.set_points([])
    chart.grab()
