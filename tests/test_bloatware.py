"""Version 2, item 5: the opt-in Android bloatware remover."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from phonebridge.devices.adb import (
    Adb,
    UnsafeCommandError,
    check_shell_command_is_safe,
    is_allowed_package_change,
    package_change_command,
)
from phonebridge.domain import bloatware
from phonebridge.services.bloatware_service import BloatwareService, RestoreList
from phonebridge.services.device_info_service import PhoneRef
from phonebridge.simulator.android import SimulatedAndroid

SRC = Path(__file__).resolve().parents[1] / "src" / "phonebridge"


def make(tmp_path, sdk=34):
    android = SimulatedAndroid(tmp_path / "a", serial="A1", sdk=sdk)
    restore = RestoreList.load(tmp_path / "pc" / "restore.json")
    return android, BloatwareService(lambda: Adb("adb", runner=android), restore)


def test_guard_allows_only_the_exact_forms():
    assert package_change_command("disable", "com.x.y") == "pm disable-user --user 0 com.x.y"
    assert is_allowed_package_change("pm uninstall --user 0 com.facebook.appmanager")
    assert is_allowed_package_change("pm install-existing --user 0 com.x.y")
    for bad in ("pm uninstall com.x.y", "pm uninstall --user 0 com.x.y; rm -rf /sdcard",
                "pm uninstall -k --user 0 com.x.y", "pm clear com.x.y",
                "pm uninstall --user 10 com.x.y", "pm disable com.x.y",
                "pm uninstall --user 0 'com.x.y'", "pm uninstall --user 0 com"):
        assert not is_allowed_package_change(bad), bad
    with pytest.raises(UnsafeCommandError):
        package_change_command("clear", "com.x.y")
    with pytest.raises(UnsafeCommandError):
        package_change_command("uninstall", "com.x.y;reboot")
    # The ordinary shell guard still refuses them.
    for cmd in ("pm uninstall --user 0 com.x.y", "pm disable-user --user 0 com.x.y"):
        with pytest.raises(UnsafeCommandError):
            check_shell_command_is_safe(cmd)
    with pytest.raises(UnsafeCommandError):
        Adb("adb", runner=lambda a, t: None).shell("S", "pm uninstall --user 0 com.x.y")


def test_needs_confirmation():
    adb = Adb("adb", runner=lambda a, t: None)
    with pytest.raises(PermissionError):
        adb.change_package_for_user("S", "disable", "com.x.y", user_confirmed=False)


def test_only_the_bloatware_service_changes_packages():
    callers = sorted(p.relative_to(SRC).as_posix() for p in SRC.rglob("*.py")
                     if "change_package_for_user(" in p.read_text(encoding="utf-8"))
    assert callers == ["devices/adb.py", "services/bloatware_service.py"]


@pytest.mark.parametrize("package", [
    "android", "com.android.systemui", "com.android.settings", "com.google.android.gms",
    "com.android.vending", "com.android.providers.contacts", "com.google.android.dialer",
    "com.google.android.inputmethod.latin", "com.sec.android.app.launcher",
    "com.google.android.apps.nexuslauncher", "com.qualcomm.qti.telephonyservice",
    "com.android.phone", "com.google.android.webview", "com.samsung.android.honeyboard",
])
def test_core_packages_are_never_offered(package):
    assert bloatware.is_core(package)


def test_commonly_removed_are_offered():
    assert not any(bloatware.is_core(p) for p in bloatware.COMMONLY_REMOVED)


def test_candidates_are_system_and_not_core(tmp_path):
    _android, service = make(tmp_path)
    found = [c.package for c in service.candidates("A1")]
    assert found[:3] == ["com.facebook.appmanager", "com.facebook.services",
                         "com.netflix.partner.activation"]  # Hints first.
    assert "com.android.chrome" in found and "com.google.android.youtube" in found
    assert not {"com.android.systemui", "com.android.settings", "com.whatsapp",
                "com.google.android.inputmethod.latin"} & set(found)


def test_turn_off_records_and_restores(tmp_path):
    android, service = make(tmp_path)
    results = service.change("A1", "Pixel 6a", 34, [("com.facebook.appmanager", "disable"),
                             ("com.netflix.partner.activation", "uninstall")],
                             user_confirmed=True)
    assert all(r.ok for r in results)
    assert android.package_states == {"com.facebook.appmanager": "disabled-user",
                                      "com.netflix.partner.activation": "uninstalled"}
    again = RestoreList.load(tmp_path / "pc" / "restore.json")  # Saved to disk straight away.
    assert [(e.package, e.action, e.serial, e.model) for e in again.entries] == [
        ("com.facebook.appmanager", "disable", "A1", "Pixel 6a"),
        ("com.netflix.partner.activation", "uninstall", "A1", "Pixel 6a")]
    assert next(c for c in service.candidates("A1")
                if c.package == "com.facebook.appmanager").turned_off
    restored = service.restore("A1", list(reversed(service.restore_list.pending("A1"))),
                               user_confirmed=True)
    assert all(r.ok for r in restored)
    assert set(android.package_states.values()) == {"enabled"}
    assert not RestoreList.load(tmp_path / "pc" / "restore.json").pending()
    assert android.package_changes == [
        "pm disable-user --user 0 com.facebook.appmanager",
        "pm uninstall --user 0 com.netflix.partner.activation",
        "pm install-existing --user 0 com.netflix.partner.activation",
        "pm enable --user 0 com.facebook.appmanager"]


def test_refuses_core_user_apps_and_protected(tmp_path):
    android, service = make(tmp_path)
    results = service.change("A1", "Pixel", 34, [
        ("com.android.systemui", "disable"),  # core
        ("com.whatsapp", "uninstall"),  # the user's own app: would be gone for good
        ("com.facebook.services", "disable"),  # the phone protects it
        ("com.android.chrome", "clear"),  # not an action we have
    ], user_confirmed=True)
    assert [r.ok for r in results] == [False] * 4
    assert results[0].reason == "The phone needs this app"
    assert results[1].reason == "Not a preinstalled app"
    assert "protected" in results[2].reason
    assert results[3].reason == "Not available on this phone"
    assert android.package_changes == ["pm disable-user --user 0 com.facebook.services"]
    assert not service.restore_list.entries and not android.package_states


def test_old_android_can_only_turn_off(tmp_path):
    android, service = make(tmp_path, sdk=24)
    assert [a.key for a in service.actions_for(24)] == ["disable"]
    results = service.change("A1", "Old", 24, [("com.android.chrome", "uninstall")],
                             user_confirmed=True)
    assert not results[0].ok and not android.package_changes


def test_restore_only_on_the_same_phone(tmp_path):
    android, service = make(tmp_path)
    service.change("A1", "Pixel", 34, [("com.android.chrome", "disable")], user_confirmed=True)
    results = service.restore("OTHER", service.restore_list.pending(), user_confirmed=True)
    assert not results[0].ok and android.package_states["com.android.chrome"] == "disabled-user"


def test_unreadable_restore_list_is_kept(tmp_path):
    path = tmp_path / "restore.json"
    path.write_text("{not json", encoding="utf-8")
    assert RestoreList.load(path).entries == []
    assert any(p.name.startswith("restore.unreadable") for p in tmp_path.iterdir())


def test_shell_log_has_no_other_package_changes(tmp_path):
    android, service = make(tmp_path)
    service.change("A1", "Pixel", 34, [("com.android.chrome", "uninstall")], user_confirmed=True)
    changes = [c for c in android.shell_log if re.search(r"\b(uninstall|disable|enable)\b", c)]
    assert changes == ["pm uninstall --user 0 com.android.chrome"]


def test_tab(qtbot, tmp_path):
    from phonebridge.ui.toolkit.bloatware import BloatwareFlow, BloatwarePanel

    android, service = make(tmp_path)
    asked = []
    panel = BloatwarePanel()
    qtbot.addWidget(panel)
    flow = BloatwareFlow(panel, service, lambda t, m: asked.append((t, m)) or True)
    flow.show_phone(PhoneRef("android", "A1", "Pixel 6a"))
    assert not panel.apps_card.isVisibleTo(panel)  # Opt-in first.
    panel.opt_in.setChecked(True)
    qtbot.waitUntil(lambda: panel.table.topLevelItemCount() > 0, timeout=10_000)
    assert not panel.change_button.isEnabled()  # Nothing ticked, nothing changes.
    assert panel.action.count() == 2
    panel.tick("com.facebook.appmanager")
    panel.search.setText("netflix")
    panel.tick("com.netflix.partner.activation")
    panel.search.setText("")
    assert panel.ticked() == ["com.facebook.appmanager", "com.netflix.partner.activation"]
    panel.change_button.click()
    assert "com.facebook.appmanager" in asked[-1][1]
    qtbot.waitUntil(lambda: panel.restore_table.topLevelItemCount() == 2, timeout=10_000)
    flow.wait()
    assert android.package_states["com.facebook.appmanager"] == "disabled-user"
    qtbot.waitUntil(lambda: flow._task is None, timeout=10_000)
    panel.restore_all_button.click()
    qtbot.waitUntil(lambda: panel.restore_table.topLevelItemCount() == 0, timeout=10_000)
    assert set(android.package_states.values()) == {"enabled"}
    flow.show_phone(PhoneRef("iphone", "U", "iPhone"))
    assert flow.phone is None
    flow.wait()
