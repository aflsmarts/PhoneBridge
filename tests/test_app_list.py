"""Version 2: read-only app lists for both phones."""

import csv

from phonebridge.devices.adb import Adb
from phonebridge.devices.app_list import AppInfo, iphone_apps_from, parse_pm_packages
from phonebridge.services.app_list_service import AppListService, matches, save_csv
from phonebridge.services.device_info_service import PhoneRef
from phonebridge.simulator.android import SimulatedAndroid
from phonebridge.simulator.iphone import SimulatedIPhone


def test_pm_parser_handles_equals_in_paths_and_versions():
    out = ("package:/data/app/~~ab==/com.whatsapp-x==/base.apk=com.whatsapp versionCode:241012\n"
           "package:/system/app/Settings/Settings.apk=com.android.settings\nnoise\n")
    apps = parse_pm_packages(out, system=False)
    assert apps[0] == AppInfo("com.whatsapp", "com.whatsapp", "241012", None, False,
                              "/data/app/~~ab==/com.whatsapp-x==/base.apk")
    assert apps[1].version is None and apps[1].apk_path.endswith("Settings.apk")


def test_iphone_browse():
    apps = iphone_apps_from([{"CFBundleIdentifier": "b.id", "CFBundleName": "Beta",
                              "StaticDiskUsage": 10, "DynamicDiskUsage": 5},
                             {"CFBundleIdentifier": "a.id", "CFBundleDisplayName": "alpha"},
                             {"CFBundleDisplayName": "no id"}])
    assert [(a.name, a.size_bytes) for a in apps] == [("alpha", None), ("Beta", 15)]


def test_lists_from_simulated_phones(tmp_path):
    android = SimulatedAndroid(tmp_path / "a", serial="A1")
    service = AppListService(SimulatedIPhone(), lambda: Adb("adb", runner=android))
    user = service.list(PhoneRef("android", "A1", "Pixel"))
    assert [a.id for a in user] == ["com.spotify.music", "com.whatsapp", "org.videolan.vlc"]
    assert user[1].version == "241012"
    everything = service.list(PhoneRef("android", "A1", "Pixel"), include_system=True)
    assert len(everything) == 11 and everything[-1].system
    assert [a.name for a in service.list(PhoneRef("iphone", "U", "iPhone"))] == [
        "Instagram", "VLC", "WhatsApp"]
    assert all(c.startswith("pm list packages") for c in android.shell_log)


def test_old_android_without_version_codes(tmp_path):
    android = SimulatedAndroid(tmp_path / "a", serial="A1", sdk=26, release="8.0")
    apps = AppListService(None, lambda: Adb("adb", runner=android)).list(
        PhoneRef("android", "A1", "Old"))
    assert len(apps) == 3 and all(a.version is None for a in apps)


def test_csv_and_search(tmp_path):
    apps = [AppInfo("com.whatsapp", "WhatsApp", "1"), AppInfo("org.vlc", "VLC", system=True)]
    assert matches(apps[0], "whats") and matches(apps[1], "ORG.") and not matches(apps[1], "x")
    path = tmp_path / "apps.csv"
    save_csv(apps, path)
    rows = list(csv.reader(path.open(encoding="utf-8")))
    assert rows[0][0] == "Name" and rows[2] == ["VLC", "org.vlc", "", "", "yes"]


def test_apps_tab(qtbot, tmp_path):
    from phonebridge.ui.toolkit.apps import AppsFlow, AppsPanel

    android = SimulatedAndroid(tmp_path / "a", serial="A1")
    panel = AppsPanel()
    qtbot.addWidget(panel)
    out = tmp_path / "list.csv"
    flow = AppsFlow(panel, AppListService(SimulatedIPhone(), lambda: Adb("adb", runner=android)),
                    lambda _t: out)
    flow.show_phone(PhoneRef("android", "A1", "Pixel"))
    qtbot.waitUntil(lambda: panel.table.topLevelItemCount() == 3, timeout=10_000)
    panel.system.setChecked(True)
    qtbot.waitUntil(lambda: panel.table.topLevelItemCount() == 11, timeout=10_000)
    panel.search.setText("chrome")
    assert panel.table.topLevelItemCount() == 1
    panel.export_button.click()
    assert "com.android.chrome" in out.read_text(encoding="utf-8")
    flow.show_phone(PhoneRef("iphone", "U", "iPhone"))
    qtbot.waitUntil(lambda: not panel.system.isVisibleTo(panel) and len(panel.apps) == 3,
                    timeout=10_000)
    flow.wait()
