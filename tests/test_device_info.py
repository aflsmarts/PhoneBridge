"""Version 2, item 1: the read-only Device info tab for both phones."""

import pytest

from phonebridge.devices.adb import Adb
from phonebridge.devices.android_info import battery_from, parse_df, parse_dumpsys_battery
from phonebridge.devices.iphone_info import IPhoneRaw, iphone_info_from
from phonebridge.devices.iphone_info import battery_from as iphone_battery
from phonebridge.domain.device_info import BatteryInfo, DeviceInfo, StorageInfo
from phonebridge.domain.devices import (
    AndroidInfo,
    AndroidStatus,
    DetectionResult,
    IPhoneInfo,
    IPhoneStatus,
)
from phonebridge.services.device_info_service import DeviceInfoService, PhoneRef, phones_in
from phonebridge.services.device_monitor import DeviceSnapshot
from phonebridge.simulator.android import SimulatedAndroid
from phonebridge.simulator.iphone import SimulatedIPhone
from phonebridge.ui.device_info_presenter import NOT_AVAILABLE, battery_tone, sections
from phonebridge.ui.theme import Tone

DUMPSYS = """Current Battery Service state:
  AC powered: false
  USB powered: true
  status: 2
  health: 2
  level: 38
  scale: 100
  voltage: 3907
  temperature: 305
  Charge cycle count: 211
"""


def test_android_battery_parsing():
    b = battery_from(parse_dumpsys_battery(DUMPSYS),
                     {"charge_full": "3600000", "charge_full_design": "4000000"})
    assert (b.level_percent, b.charging, b.plugged_in) == (38, True, True)
    assert b.cycle_count == 211 and b.temperature_c == 30.5 and b.voltage_mv == 3907
    assert b.health_percent == 90 and b.health_text == "Good"
    assert (b.full_capacity_mah, b.design_capacity_mah) == (3600, 4000)


def test_android_battery_odd_or_missing_values_are_not_guessed():
    b = battery_from(parse_dumpsys_battery("  level: 5\n  scale: 10\n  status: 3\n"),
                     {"charge_full": "12", "charge_full_design": "4000000"})
    assert b.level_percent == 50 and b.charging is False
    assert b.health_percent is None and b.cycle_count is None
    assert battery_from({}).level_percent is None and battery_from({}).plugged_in is None


def test_df():
    out = "Filesystem 1K-blocks Used Available Use% Mounted on\n/dev/dm-5 100 40 60 40% /data\n"
    assert parse_df(out) == StorageInfo(102400, 61440)
    assert parse_df("df: /data: Permission denied") == StorageInfo()


def test_iphone_battery_and_info():
    raw = IPhoneRaw(
        values={"DeviceName": "Sam's iPhone", "ProductType": "iPhone14,5",
                "MarketingName": "iPhone 13", "ProductVersion": "18.1", "ModelNumber": "MLPF3",
                "RegionInfo": "B/A", "SerialNumber": "F2LXXXX"},
        disk={"TotalDiskCapacity": 128 * 10**9, "TotalDataAvailable": 40 * 10**9},
        battery={"BatteryCurrentCapacity": 64, "BatteryIsCharging": False,
                 "ExternalConnected": False},
        power={"CycleCount": 538, "DesignCapacity": 3227, "NominalChargeCapacity": 2775,
               "Temperature": 2950})
    info = iphone_info_from("UDID", raw)
    assert info.model == "iPhone 13" and info.model_number == "MLPF3B/A"
    assert info.storage.used_bytes == 88 * 10**9
    b = info.battery
    assert (b.level_percent, b.charging, b.cycle_count, b.health_percent) == (64, False, 538, 86)
    assert b.temperature_c == 29.5
    assert iphone_battery({}, {"DesignCapacity": 3000, "AppleRawMaxCapacity": 5}).health_percent is None


def test_wording_and_serial_hidden_by_default():
    info = DeviceInfo("android", "S1", model="Pixel 9", os_name="Android", os_version="15",
                      serial_number="SECRET123",
                      storage=StorageInfo(100 * 10**9, 25 * 10**9),
                      battery=BatteryInfo(level_percent=80, charging=False, plugged_in=False,
                                          health_percent=76))
    rows = {title: dict(rows) for title, rows in ((s.title, s.rows) for s in sections(info))}
    assert "SECRET123" not in str(rows) and rows["About this phone"]["Serial number"].startswith("Hidden")
    assert "SECRET123" in str([s.rows for s in sections(info, show_serial=True)])
    assert rows["Battery"]["State"] == "On battery"
    assert rows["Battery"]["Health"].startswith("76% of its original capacity (estimate)")
    assert "replacement" in rows["Battery"]["Health"]
    assert rows["Battery"]["Charge cycles"] == NOT_AVAILABLE
    assert rows["Storage"]["Used"].endswith("(75%)")
    assert battery_tone(info.battery) is Tone.WARNING
    assert battery_tone(BatteryInfo()) is Tone.NEUTRAL


def test_reads_both_simulated_phones(tmp_path):
    android = SimulatedAndroid(tmp_path / "a", serial="A1", sdk=34)
    service = DeviceInfoService(SimulatedIPhone(), lambda: Adb("adb", runner=android))
    a = service.read(PhoneRef("android", "A1", "Pixel"))
    assert a.manufacturer == "Google" and a.battery.cycle_count == 412
    assert a.battery.health_percent == 88 and a.storage.total_bytes
    assert not any(c.split()[0] in {"rm", "mv", "pm", "am", "settings"} for c in android.shell_log)
    i = service.read(PhoneRef("iphone", "U", "iPhone"))
    assert i.battery.cycle_count == 538 and i.battery.health_percent == 86
    assert any("Parts and Service History" in n for n in i.notes)


def test_old_android_without_cycle_count(tmp_path):
    android = SimulatedAndroid(tmp_path / "a", serial="A1", sdk=29, release="10",
                               battery_cycles=None)
    info = DeviceInfoService(None, lambda: Adb("adb", runner=android)).read(
        PhoneRef("android", "A1", "Old"))
    assert info.battery.cycle_count is None and info.battery.level_percent == 76


def test_no_adb_is_explained():
    from phonebridge.domain import guidance
    from phonebridge.domain.guidance import PhoneBridgeError

    with pytest.raises(PhoneBridgeError) as caught:
        DeviceInfoService(None, lambda: None).read(PhoneRef("android", "A", "A"))
    assert caught.value.guidance is guidance.ADB_MISSING


def test_only_ready_phones_are_offered():
    snap = DeviceSnapshot(
        DetectionResult(devices=(IPhoneInfo("U1", IPhoneStatus.READY, "Sam's iPhone"),
                                 IPhoneInfo("U2", IPhoneStatus.WAITING_FOR_TRUST))),
        DetectionResult(devices=(AndroidInfo("A1", AndroidStatus.READY, "Google", "Pixel 9"),
                                 AndroidInfo("A2", AndroidStatus.UNAUTHORIZED))))
    assert phones_in(snap) == [PhoneRef("iphone", "U1", "Sam's iPhone"),
                               PhoneRef("android", "A1", "Google Pixel 9")]


def test_toolkit_tab_reads_the_picked_phone(qtbot, tmp_path):
    from phonebridge.ui.screens.toolkit import ToolkitScreen
    from phonebridge.ui.toolkit.device_info import DeviceInfoFlow, DeviceInfoPanel

    android = SimulatedAndroid(tmp_path / "a", serial="A1")
    screen = ToolkitScreen()
    qtbot.addWidget(screen)
    panel = DeviceInfoPanel()
    screen.add_tool(panel, "Device info")
    flow = DeviceInfoFlow(panel, DeviceInfoService(SimulatedIPhone(),
                                                   lambda: Adb("adb", runner=android)))
    screen.phone_changed.connect(flow.show_phone)
    assert screen.empty.isVisibleTo(screen) and not screen.tabs.isVisibleTo(screen)
    screen.set_phones([PhoneRef("android", "A1", "Google Pixel 6a"),
                       PhoneRef("iphone", "U", "Sam's iPhone")])
    qtbot.waitUntil(lambda: panel.info is not None, timeout=10_000)
    assert panel.info.kind == "android" and panel.battery_pill.text() == "Battery 76%"
    screen.phone_combo.setCurrentIndex(1)
    qtbot.waitUntil(lambda: panel.info.kind == "iphone", timeout=10_000)
    assert panel.title.text() == "Sam's iPhone"
    flow.wait()


def test_sidebar_switches_to_the_toolkit_and_back(qtbot):
    from phonebridge.ui.main_window import PAGE_TOOLKIT, STEP_BACKUP, MainWindow
    from phonebridge.ui.widgets import MODE_MOVE, MODE_TOOLKIT

    window = MainWindow()
    qtbot.addWidget(window)
    window.go_to(STEP_BACKUP)
    window.sidebar.mode_buttons[MODE_TOOLKIT].click()
    assert window.stack.currentIndex() == PAGE_TOOLKIT
    window.go_to(STEP_BACKUP + 1)  # A flow moving on in the background doesn't pull you out.
    assert window.stack.currentIndex() == PAGE_TOOLKIT
    window.sidebar.mode_buttons[MODE_MOVE].click()
    assert window.stack.currentIndex() == STEP_BACKUP + 1
