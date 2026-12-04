"""Version 2: backups on the PC, APK backup and install, and screenshots."""

from pathlib import Path

import pytest

from phonebridge.backup.categories import Category
from phonebridge.devices.adb import Adb, UnsafeCommandError
from phonebridge.devices.app_list import AppInfo
from phonebridge.services.android_apps_service import (
    INSTALL_DONE,
    INSTALL_ERRORS,
    AndroidAppsService,
    install_problem,
)
from phonebridge.services.backups_service import (
    backup_android_media,
    export_category,
    find_iphone_backups,
    safe_relative,
)
from phonebridge.simulator.android import AndroidFaults, SimulatedAndroid
from phonebridge.simulator.iphone import cached_library, simulated_open, write_backup
from phonebridge.simulator.old_android import make_old_phone
from phonebridge.transfer.target import DeviceDisconnected


def test_safe_relative_paths():
    assert safe_relative("Media/DCIM/100APPLE/IMG_1.HEIC").as_posix() == "Media/DCIM/100APPLE/IMG_1.HEIC"
    assert safe_relative("../../evil:name?.txt").as_posix() == "evil_name_.txt"
    assert safe_relative("").as_posix() == "_"


def test_finds_and_exports_iphone_backup(tmp_path):
    root = tmp_path / "backups"
    write_backup(root / "UDID1", cached_library(), encrypted=False)
    (root / "not-a-backup").mkdir()
    found = find_iphone_backups([root, tmp_path / "missing"])
    assert [b.folder.name for b in found] == ["UDID1"]
    opened = simulated_open(found[0].folder, None)
    out = tmp_path / "out"
    report = export_category(opened, Category.PHOTOS, out, lambda _p: None)
    copied = report.by("copied")
    assert copied and not report.by("failed")
    assert all(r.local.is_file() and out in r.local.parents for r in copied)
    again = export_category(opened, Category.PHOTOS, out, lambda _p: None)
    assert len(again.by("already there")) == len(copied) and not again.by("copied")
    opened.close()


def test_android_media_backup_resumes_and_keeps_dates(tmp_path):
    phone = make_old_phone(tmp_path / "old", faults=AndroidFaults(disconnect_after_pulls=2))
    adb = Adb("adb", runner=phone)
    out = tmp_path / "pc"
    with pytest.raises(DeviceDisconnected):
        backup_android_media(adb, phone.serial, out, lambda _p: None)
    assert not list(out.rglob("*.part"))
    phone.reconnect()
    phone.faults.disconnect_after_pulls = None
    report = backup_android_media(adb, phone.serial, out, lambda _p: None)
    assert len(report.by("already there")) == 2 and not report.by("failed")
    photo = out / "DCIM" / "Camera" / "IMG_20230514_101112.jpg"
    original = phone.root / "DCIM" / "Camera" / "IMG_20230514_101112.jpg"
    assert photo.read_bytes() == original.read_bytes()
    assert int(photo.stat().st_mtime) == int(original.stat().st_mtime)
    assert not (out / "DCIM" / ".thumbnails").exists() and not (out / "Android").exists()
    assert phone.pushes == 0


def test_apk_backup_including_split_apks(tmp_path):
    phone = SimulatedAndroid(tmp_path / "p", serial="A1")
    service = AndroidAppsService(lambda: Adb("adb", runner=phone))
    apps = [AppInfo("com.whatsapp", "com.whatsapp", "241012"),
            AppInfo("com.spotify.music", "com.spotify.music", "9010")]
    out = tmp_path / "apks"
    report = service.backup_apks("A1", apps, out, lambda _p: None)
    assert [r.status for r in report.results] == ["copied", "copied"]
    assert sorted(p.name for p in (out / "com.spotify.music-9010").iterdir()) == [
        "base.apk", "split_config.arm64_v8a.apk"]
    again = service.backup_apks("A1", apps, out, lambda _p: None)
    assert [r.status for r in again.results] == ["already there", "already there"]


def test_install_never_replaces(tmp_path):
    phone = SimulatedAndroid(tmp_path / "p", serial="A1")
    service = AndroidAppsService(lambda: Adb("adb", runner=phone))
    new = tmp_path / "new.apk"
    new.write_bytes(b"PKcom.example.new\n...")
    existing = tmp_path / "wa.apk"
    existing.write_bytes(b"PKcom.whatsapp\n...")
    with pytest.raises(PermissionError):
        service.install("A1", [new], user_confirmed=False)
    assert service.install("A1", [new], user_confirmed=True) is INSTALL_DONE
    assert service.install("A1", [existing], user_confirmed=True) is \
        INSTALL_ERRORS["INSTALL_FAILED_ALREADY_EXISTS"]
    junk = tmp_path / "junk.apk"
    junk.write_bytes(b"not an apk")
    assert service.install("A1", [junk], user_confirmed=True) is INSTALL_ERRORS["INSTALL_PARSE_FAILED"]
    assert phone.installs == [["new.apk"], ["wa.apk"], ["junk.apk"]]
    with pytest.raises(UnsafeCommandError):
        Adb("adb", runner=phone).install("A1", [Path("-r"), new])


def test_install_messages():
    assert install_problem("Performing Streamed Install\nSuccess\n") is None
    assert install_problem("Failure [INSTALL_FAILED_USER_RESTRICTED: Install canceled by user]") \
        is INSTALL_ERRORS["INSTALL_FAILED_USER_RESTRICTED"]
    assert install_problem("adb: failed to install x: Failure [WEIRD]").title == "The app wasn't installed"


def test_screenshot_goes_straight_to_the_pc(tmp_path):
    phone = SimulatedAndroid(tmp_path / "p", serial="A1")
    service = AndroidAppsService(lambda: Adb("adb", runner=phone))
    first = service.screenshot("A1", tmp_path / "shots")
    second = service.screenshot("A1", tmp_path / "shots")
    assert first.read_bytes().startswith(b"\x89PNG") and first != second
    assert phone.files() == {}  # Nothing saved on the phone.
    assert not phone.shell_log
    with pytest.raises(UnsafeCommandError):
        Adb("adb", runner=phone).exec_out("A1", "rm -rf /sdcard")


def test_backups_tab(qtbot, tmp_path):
    from phonebridge.services.device_info_service import PhoneRef
    from phonebridge.simulator.iphone import SIM_PASSWORD
    from phonebridge.ui.toolkit.backups import BackupsFlow, BackupsPanel

    root = tmp_path / "backups"
    write_backup(root / "UDID1", cached_library(), encrypted=True)
    phone = make_old_phone(tmp_path / "old")
    panel = BackupsPanel()
    qtbot.addWidget(panel)
    asked = []
    out = tmp_path / "pc"
    flow = BackupsFlow(panel, lambda: Adb("adb", runner=phone), roots=lambda: [root],
                       open_backup=simulated_open,
                       ask_password=lambda e: asked.append(e) or (
                           SIM_PASSWORD if len(asked) > 1 else "wrong"),
                       choose_folder=lambda _t: out)
    flow.show_phone(PhoneRef("android", phone.serial, "Galaxy S10"))
    assert panel.backups.topLevelItemCount() == 1 and panel.android_card.isVisibleTo(panel)
    panel.open_button.click()
    qtbot.waitUntil(lambda: flow.opened is not None, timeout=10_000)
    from phonebridge.domain import guidance

    assert asked == [None, guidance.WRONG_BACKUP_PASSWORD.title]  # Asked again after a wrong one.
    assert panel.categories.topLevelItemCount() > 0
    panel.categories.setCurrentItem(panel.categories.topLevelItem(0))
    panel.export_button.click()
    qtbot.waitUntil(lambda: not flow.busy and panel.result.isVisibleTo(panel), timeout=10_000)
    assert "copied" in panel.result.title.text() and any(out.rglob("*"))
    panel.android_button.click()
    qtbot.waitUntil(lambda: not flow.busy and (out / "Galaxy S10 backup").exists(), timeout=10_000)
    assert (out / "Galaxy S10 backup" / "Documents" / "CV 2024.docx").is_file()
    flow.show_phone(PhoneRef("iphone", "U", "iPhone"))
    assert not panel.android_card.isVisibleTo(panel)
    flow.close_backup()


def test_apk_buttons_and_screenshot(qtbot, tmp_path):
    from phonebridge.devices.adb import Adb as _Adb
    from phonebridge.services.app_list_service import AppListService
    from phonebridge.services.device_info_service import DeviceInfoService, PhoneRef
    from phonebridge.ui.toolkit.apps import AppsFlow, AppsPanel
    from phonebridge.ui.toolkit.device_info import DeviceInfoFlow, DeviceInfoPanel

    phone = SimulatedAndroid(tmp_path / "p", serial="A1")
    provider = lambda: _Adb("adb", runner=phone)  # noqa: E731
    service = AndroidAppsService(provider)
    apk = tmp_path / "new.apk"
    apk.write_bytes(b"PKcom.example.new\n")
    panel = AppsPanel()
    qtbot.addWidget(panel)
    flow = AppsFlow(panel, AppListService(None, provider), lambda _t: None, android_apps=service,
                    choose_folder=lambda _t: tmp_path / "apks", choose_apks=lambda: [apk],
                    confirm=lambda _t, _m: True)
    ref = PhoneRef("android", "A1", "Pixel")
    flow.show_phone(ref)
    qtbot.waitUntil(lambda: panel.table.topLevelItemCount() == 3, timeout=10_000)
    panel.table.topLevelItem(0).setSelected(True)
    panel.backup_button.click()
    qtbot.waitUntil(lambda: flow._task is None and (tmp_path / "apks").exists(), timeout=10_000)
    panel.install_button.click()
    qtbot.waitUntil(lambda: panel.table.topLevelItemCount() == 4, timeout=10_000)
    assert panel.error.title.text() == "App installed"
    flow.wait()

    info_panel = DeviceInfoPanel()
    qtbot.addWidget(info_panel)
    info_flow = DeviceInfoFlow(info_panel, DeviceInfoService(None, provider),
                               screenshot=lambda s, label: service.screenshot(s, tmp_path / "shots",
                                                                             label))
    info_flow.show_phone(ref)
    qtbot.waitUntil(lambda: info_panel.info is not None, timeout=10_000)
    assert info_panel.screenshot_button.isVisibleTo(info_panel)
    info_panel.screenshot_button.click()
    qtbot.waitUntil(lambda: getattr(info_flow, "last_screenshot", None) is not None, timeout=10_000)
    assert info_flow.last_screenshot.read_bytes().startswith(b"\x89PNG")
