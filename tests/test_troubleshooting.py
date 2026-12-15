"""Version 2, item 6 (part 1): connection doctor, health check, logs, recovery helpers."""

from __future__ import annotations

import pytest

from phonebridge.devices.adb import Adb, UnsafeCommandError, check_shell_command_is_safe
from phonebridge.devices.android import AndroidDetector
from phonebridge.devices.android_health import parse_batterystats, parse_dropbox, parse_du
from phonebridge.domain import guidance
from phonebridge.domain.devices import DetectionResult, IPhoneStatus
from phonebridge.services.connection_doctor import ConnectionDoctor, Fix, Status, diagnose
from phonebridge.services.device_info_service import PhoneRef
from phonebridge.services.device_monitor import DeviceMonitor
from phonebridge.services.health_check import HealthCheckService
from phonebridge.services.logs_service import LogsService
from phonebridge.services.recovery_helpers import (
    ANDROID_RESTARTED,
    IPHONE_LEFT_RECOVERY,
    NO_IPHONE_IN_RECOVERY,
    RecoveryHelpers,
)
from phonebridge.simulator.android import AndroidFaults, SimulatedAndroid
from phonebridge.simulator.iphone import SIM_UDID, SimulatedIPhone

ANDROID = PhoneRef("android", "A1", "Pixel 6a")
IPHONE = PhoneRef("iphone", SIM_UDID, "Sam's iPhone")


def rig(tmp_path, **faults):
    android = SimulatedAndroid(tmp_path / "a", serial="A1", faults=AndroidFaults(**faults))
    adb = Adb("adb", runner=android)
    iphone = SimulatedIPhone()
    return android, adb, iphone


def snapshot(iphone, adb):
    return DeviceMonitor(iphone, AndroidDetector(lambda: adb)).poll()


# --- Guard -----------------------------------------------------------------------------------


def test_logcat_can_only_be_read():
    check_shell_command_is_safe("logcat -d -v threadtime")
    for bad in ("logcat -c", "logcat --clear", "logcat -d; logcat -c"):
        with pytest.raises(UnsafeCommandError):
            check_shell_command_is_safe(bad)


def test_reboot_only_into_recovery_or_bootloader(tmp_path):
    android, adb, _ = rig(tmp_path)
    with pytest.raises(UnsafeCommandError):
        adb.reboot_into("A1", "fastboot-erase", user_confirmed=True)
    with pytest.raises(PermissionError):
        adb.reboot_into("A1", "recovery", user_confirmed=False)
    with pytest.raises(UnsafeCommandError):
        adb.shell("A1", "reboot recovery")  # Never through the shell.
    adb.reboot_into("A1", "bootloader", user_confirmed=True)
    assert android.reboots == ["bootloader"]


# --- Connection doctor -----------------------------------------------------------------------


def test_all_good(tmp_path):
    _android, adb, iphone = rig(tmp_path)
    findings = diagnose(snapshot(iphone, adb), adb_available=True)
    assert all(f.status is Status.OK for f in findings)
    assert [f.title for f in findings] == [
        "Apple's iPhone driver is working", "Sam's iPhone trusts this PC",
        "Android tools are working", "Google Pixel 6a: USB debugging allowed"]


def test_problems_first_with_fixes(tmp_path):
    android, adb, iphone = rig(tmp_path, unauthorized=True)
    iphone.status = IPhoneStatus.WAITING_FOR_TRUST
    findings = diagnose(snapshot(iphone, adb), adb_available=True)
    problems = [f for f in findings if f.status is Status.PROBLEM]
    assert [f.fix for f in problems] == [Fix.ASK_TRUST, Fix.RESTART_ADB]
    assert findings[:2] == problems
    doctor = ConnectionDoctor(lambda: adb, iphone, lambda _u: None)
    assert doctor.apply(problems[0]).title == "Check the iPhone"
    assert iphone.status is IPhoneStatus.READY
    assert doctor.apply(problems[1]).title == "Android tools restarted"
    assert android.adb_restarts == 1
    assert all(f.status is Status.OK for f in diagnose(snapshot(iphone, adb), True))


def test_trust_not_answered(tmp_path):
    _android, adb, iphone = rig(tmp_path)
    iphone.status = IPhoneStatus.TRUST_DENIED
    iphone.trust_on_ask = False
    finding = next(f for f in diagnose(snapshot(iphone, adb), True) if f.fix is Fix.ASK_TRUST)
    assert "Reset Location & Privacy" in finding.guidance.as_text()
    assert ConnectionDoctor(lambda: adb, iphone, lambda _u: None).apply(
        finding).title == "The iPhone didn't show the question"


def test_driver_missing_and_no_phones(tmp_path):
    _android, adb, iphone = rig(tmp_path)
    iphone.driver_installed = False
    opened = []
    snap = DeviceMonitor(iphone, AndroidDetector(lambda: None)).poll()
    findings = diagnose(snap, adb_available=False)
    first = findings[0]
    assert first.title == guidance.APPLE_DRIVER_MISSING.title and first.fix is Fix.OPEN_LINK
    assert any(f.title == guidance.ADB_MISSING.title for f in findings)
    ConnectionDoctor(lambda: None, iphone, opened.append).apply(first)
    assert opened == [guidance.APPLE_DRIVER_MISSING.link]
    empty = type(snap)(DetectionResult(), DetectionResult())
    titles = [f.title for f in diagnose(empty, True)]
    assert "No Android phone found" in titles and "No iPhone plugged in" in titles
    assert any("USB driver" in t for t in titles)


# --- Health check ----------------------------------------------------------------------------


def test_parsers():
    folders = parse_du("12\t/sdcard/DCIM\n4\t/sdcard/.thumbnails\nbad\n900\t/sdcard/Movies\n")
    assert [f.name for f in folders] == ["Movies", "DCIM"] and folders[0].bytes == 900 * 1024
    crashes = parse_dropbox("Process: a.b\nx\nProcess: a.b\nProcess: c.d\n")
    assert [(c.package, c.count) for c in crashes] == [("a.b", 2), ("c.d", 1)]
    stats = ("Estimated power use (mAh):\n    Uid u0a171: 312 ( cpu=1 )\n    Uid 1000: 80\n"
             "    UID u0a5: 2.5 fg: 1\n")
    power = parse_batterystats(stats, "package:x.y uid:10171\npackage:z uid:10005\n")
    assert [(p.package, p.mah) for p in power] == [("x.y", 312.0), ("z", 2.5)]
    assert parse_batterystats("nothing here", "") == []


def test_android_health(tmp_path):
    android, adb, iphone = rig(tmp_path, capacity_bytes=100_000)
    (android.root / "DCIM").mkdir()
    (android.root / "DCIM" / "big.jpg").write_bytes(b"x" * 95_000)
    report = HealthCheckService(lambda: adb, iphone, iphone).check(ANDROID)
    titles = [i.title for i in report.issues]
    assert "Storage is almost full" in titles
    assert "com.spotify.music keeps crashing" in titles
    assert "com.spotify.music uses the most battery" in titles
    assert report.big_folders[0].name == "Movies"
    assert list(android.files()) == ["/sdcard/DCIM/big.jpg"]  # Nothing written to it.


def test_android_without_crash_history(tmp_path):
    _android, adb, iphone = rig(tmp_path, has_dropbox=False)
    report = HealthCheckService(lambda: adb, iphone, iphone).check(ANDROID)
    assert report.crashes is None
    assert any("crash history" in n for n in report.notes)


def test_iphone_health(tmp_path):
    _android, adb, iphone = rig(tmp_path)
    iphone.battery_health_percent = 74
    report = HealthCheckService(lambda: adb, iphone, iphone).check(IPHONE)
    titles = [i.title for i in report.issues]
    assert "The battery is worn" in titles
    assert report.crash_report_count == 4
    assert any("per-app battery" in n for n in report.notes)
    assert len(iphone.crash_files) == 4  # Still on the phone.


# --- Logs ------------------------------------------------------------------------------------


def test_android_logs(tmp_path):
    android, adb, iphone = rig(tmp_path)
    result = LogsService(lambda: adb, iphone, tmp_path / "logs").save(ANDROID)
    assert sorted(p.name for p in result.files) == ["crashes.txt", "freezes (ANR).txt",
                                                    "logcat.txt"]
    assert "FATAL EXCEPTION" in (result.folder / "logcat.txt").read_text(encoding="utf-8")
    assert not any("-c" in c.split() for c in android.shell_log if c.startswith("logcat"))
    again = LogsService(lambda: adb, iphone, tmp_path / "logs").save(ANDROID)
    assert again.folder != result.folder  # Never overwrites an earlier copy.


def test_iphone_logs_copy_only(tmp_path):
    _android, adb, iphone = rig(tmp_path)
    result = LogsService(lambda: adb, iphone, tmp_path / "logs").save(IPHONE, 5)
    assert result.crash_reports == 4 and result.syslog_lines == 15
    assert (result.folder / "Crash reports" / "Retired" / "JetsamEvent-2026-11-27-220000.ips"
            ).is_file()
    assert len(iphone.crash_files) == 4


def test_iphone_logs_unplugged(tmp_path):
    from phonebridge.transfer.target import DeviceDisconnected

    _android, adb, iphone = rig(tmp_path)
    iphone.connected = False
    with pytest.raises(DeviceDisconnected):
        LogsService(lambda: adb, iphone, tmp_path / "logs").save(IPHONE, 5)


# --- Recovery helpers ------------------------------------------------------------------------


def test_recovery_helpers(tmp_path):
    android, adb, iphone = rig(tmp_path)
    helpers = RecoveryHelpers(lambda: adb, iphone)
    assert helpers.android_restart("A1", "recovery", user_confirmed=True) is ANDROID_RESTARTED
    assert android.reboots == ["recovery"]
    assert helpers.iphone_leave_recovery(user_confirmed=True) is NO_IPHONE_IN_RECOVERY
    iphone.in_recovery = True
    assert helpers.iphone_leave_recovery(user_confirmed=True) is IPHONE_LEFT_RECOVERY
    assert not iphone.in_recovery
    with pytest.raises(PermissionError):
        helpers.iphone_leave_recovery(user_confirmed=False)


# --- UI --------------------------------------------------------------------------------------


def test_doctor_tab(qtbot, tmp_path):
    from phonebridge.ui.toolkit.troubleshoot import DoctorFlow, DoctorPanel

    android, adb, iphone = rig(tmp_path, unauthorized=True)
    panel = DoctorPanel()
    qtbot.addWidget(panel)
    checks = []
    flow = DoctorFlow(panel, ConnectionDoctor(lambda: adb, iphone, lambda _u: None),
                      RecoveryHelpers(lambda: adb, iphone), lambda: True,
                      lambda: checks.append(1), lambda _t, _m: True)
    flow.show_snapshot(snapshot(iphone, adb))
    assert [f.fix for _b, f in panel.fix_buttons] == [Fix.RESTART_ADB]
    panel.fix_buttons[0][0].click()
    qtbot.waitUntil(lambda: not flow.busy, timeout=10_000)
    assert android.adb_restarts == 1 and checks
    assert panel.result.title.text() == "Android tools restarted"
    iphone.in_recovery = True
    panel.recovery_button.click()
    qtbot.waitUntil(lambda: not flow.busy, timeout=10_000)
    assert panel.result.title.text() == IPHONE_LEFT_RECOVERY.title
    flow.wait()


def test_troubleshoot_tab(qtbot, tmp_path):
    from phonebridge.ui.toolkit.troubleshoot import TroubleshootFlow, TroubleshootPanel

    android, adb, iphone = rig(tmp_path)
    panel = TroubleshootPanel()
    qtbot.addWidget(panel)
    asked = []
    flow = TroubleshootFlow(panel, HealthCheckService(lambda: adb, iphone, iphone),
                            LogsService(lambda: adb, iphone, tmp_path / "logs"),
                            RecoveryHelpers(lambda: adb, iphone),
                            lambda t, m: asked.append(t) or True)
    flow.show_phone(ANDROID)
    assert panel.recovery_card.isVisibleTo(panel)
    panel.health_button.click()
    qtbot.waitUntil(lambda: not flow.busy, timeout=10_000)
    assert panel.health_rows.count() > 1
    panel.logs_button.click()
    qtbot.waitUntil(lambda: not flow.busy, timeout=10_000)
    assert "Saved to" in panel.logs_status.text()
    panel.recovery_buttons["recovery"].click()
    qtbot.waitUntil(lambda: not flow.busy, timeout=10_000)
    assert asked == ["Restart into the recovery menu?"] and android.reboots == ["recovery"]
    flow.show_phone(IPHONE)
    assert not panel.recovery_card.isVisibleTo(panel)
    flow.wait()


def test_doctor_tab_shows_without_a_phone(qtbot):
    from PySide6.QtWidgets import QLabel

    from phonebridge.ui.screens.toolkit import ToolkitScreen

    screen = ToolkitScreen()
    qtbot.addWidget(screen)
    screen.add_tool(QLabel("x"), "Device info")
    screen.add_tool(QLabel("y"), "Connection doctor", kinds=("iphone", "android", "none"))
    screen.set_phones([])
    assert screen.tabs.isVisibleTo(screen)
    assert [screen.tabs.isTabVisible(i) for i in range(2)] == [False, True]
    screen.set_phones([ANDROID])
    assert [screen.tabs.isTabVisible(i) for i in range(2)] == [True, True]
