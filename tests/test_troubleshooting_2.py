"""Version 2, item 6 (part 2): screen mirroring, PDF report, duplicate photos, contacts."""

from __future__ import annotations

import os
from datetime import datetime

import pytest

from phonebridge.devices.adb import Adb
from phonebridge.domain.guidance import PhoneBridgeError
from phonebridge.services.contacts_cleanup import clean_contacts, parse_vcf
from phonebridge.services.device_info_service import PhoneRef
from phonebridge.services.diagnostics_report import build_report_html
from phonebridge.services.duplicates import (
    REVIEW_FOLDER,
    find_duplicates,
    move_to_review,
    put_back,
)
from phonebridge.services.health_check import HealthCheckService
from phonebridge.services.mirror_service import (
    IPHONE_VIEW_LIMIT,
    SCRCPY_MISSING,
    MirrorService,
    find_scrcpy,
    scrcpy_executable_name,
)
from phonebridge.simulator.android import SimulatedAndroid
from phonebridge.simulator.iphone import SIM_UDID, SimulatedIPhone

ANDROID = PhoneRef("android", "A1", "Pixel 6a")
IPHONE = PhoneRef("iphone", SIM_UDID, "Sam's iPhone")


def android_adb(tmp_path):
    android = SimulatedAndroid(tmp_path / "a", serial="A1")
    return android, Adb("adb", runner=android)


# --- Mirroring -------------------------------------------------------------------------------


def test_scrcpy_found_in_tools_or_versioned_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "nothing"))
    assert find_scrcpy(tmp_path) is None
    versioned = tmp_path / "scrcpy" / "scrcpy-win64-v3.1" / scrcpy_executable_name()
    versioned.parent.mkdir(parents=True)
    versioned.write_bytes(b"")
    assert find_scrcpy(tmp_path) == versioned


def test_android_mirror(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "nothing"))
    _android, adb = android_adb(tmp_path)
    launched = []
    service = MirrorService(lambda: adb, tmp_path / "tools",
                            launcher=lambda args, env: launched.append((args, env["ADB"])) or
                            type("P", (), {"poll": lambda self: None})())
    with pytest.raises(PhoneBridgeError) as missing:
        service.android_mirror("A1", "Pixel")
    assert missing.value.guidance is SCRCPY_MISSING
    exe = tmp_path / "tools" / "scrcpy" / scrcpy_executable_name()
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    first = service.android_mirror("A1", "Pixel")
    assert service.android_mirror("A1", "Pixel") is first  # Already running: not twice.
    assert len(launched) == 1
    args, adb_path = launched[0]
    assert args[1:3] == ["--serial", "A1"] and adb_path == "adb"


def test_iphone_view(tmp_path):
    iphone = SimulatedIPhone()
    service = MirrorService(lambda: None, tmp_path, iphone)
    assert service.iphone_frame(SIM_UDID).startswith(b"\x89PNG")
    iphone.screenshots_available = False
    with pytest.raises(PhoneBridgeError) as limit:
        service.iphone_frame(SIM_UDID)
    assert limit.value.guidance is IPHONE_VIEW_LIMIT
    assert iphone.writes == 0


# --- Report ----------------------------------------------------------------------------------


def test_report_leaves_out_ids_unless_ticked(tmp_path):
    iphone = SimulatedIPhone()
    report = HealthCheckService(lambda: None, iphone, iphone).check(IPHONE)
    html = build_report_html(report, include_ids=False, when=datetime(2026, 12, 1, 9, 0))
    assert "F2LSIMULATED" not in html and "356789104512345" not in html
    assert "left out" in html and "iPhone 13" in html and "86%" in html
    with_ids = build_report_html(report, include_ids=True)
    assert "F2LSIMULATED" in with_ids and "356789104512345" in with_ids


def test_report_android_and_pdf(qtbot, tmp_path):
    from phonebridge.ui.toolkit.pdf import write_pdf

    _android, adb = android_adb(tmp_path)
    report = HealthCheckService(lambda: adb, None, None).check(ANDROID)
    html = build_report_html(report, include_ids=True)
    assert "IMEI" in html and "Not available on this phone" in html
    assert "com.spotify.music" in html and "<script" not in html
    pdf = write_pdf(html, tmp_path / "out" / "report.pdf")
    assert pdf.read_bytes().startswith(b"%PDF")


# --- Duplicates ------------------------------------------------------------------------------


def _photos(root):
    (root / "DCIM" / "Camera").mkdir(parents=True)
    (root / "WhatsApp").mkdir()
    (root / "DCIM" / "Camera" / "IMG_1.jpg").write_bytes(b"photo-one" * 100)
    (root / "WhatsApp" / "IMG-WA0001.jpg").write_bytes(b"photo-one" * 100)
    (root / "IMG_1 copy.jpg").write_bytes(b"photo-one" * 100)
    (root / "DCIM" / "Camera" / "IMG_2.jpg").write_bytes(b"photo-two" * 100)  # same size
    (root / "notes.txt").write_bytes(b"photo-one" * 100)  # not media


def test_duplicates_moved_not_deleted(tmp_path):
    _photos(tmp_path)
    scan = find_duplicates(tmp_path)
    assert len(scan.groups) == 1 and scan.extra_count == 2
    group = scan.groups[0]
    assert group.keep == tmp_path / "DCIM" / "Camera" / "IMG_1.jpg"  # Not the "copy".
    files_before = sorted(p.read_bytes() for p in tmp_path.rglob("*") if p.is_file())
    with pytest.raises(PermissionError):
        move_to_review(scan, user_confirmed=False)
    review = move_to_review(scan, user_confirmed=True)
    assert review == tmp_path / REVIEW_FOLDER
    files_after = sorted(p.read_bytes() for p in tmp_path.rglob("*")
                         if p.is_file() and p.suffix != ".csv")
    assert files_after == files_before  # Every file still exists somewhere.
    assert (tmp_path / "DCIM" / "Camera" / "IMG_2.jpg").is_file()
    assert not find_duplicates(tmp_path).groups  # The review folder isn't scanned.
    assert put_back(tmp_path) == 2
    assert len(find_duplicates(tmp_path).groups) == 1


def test_duplicate_move_never_overwrites(tmp_path):
    _photos(tmp_path)
    scan = find_duplicates(tmp_path)
    clash = tmp_path / REVIEW_FOLDER / scan.groups[0].extras[0].relative_to(tmp_path)
    clash.parent.mkdir(parents=True)
    clash.write_bytes(b"something else")
    move_to_review(scan, user_confirmed=True)
    assert clash.read_bytes() == b"something else"


# --- Contacts --------------------------------------------------------------------------------

VCF = (
    "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Ana Silva\r\nN:Silva;Ana;;;\r\n"
    "TEL;TYPE=CELL:+44 7700 900123\r\nX-CUSTOM:keep me\r\nEND:VCARD\r\n"
    "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Ana S.\r\nN:S.;Ana;;;\r\nTEL:07700900123\r\n"
    "EMAIL:ana@example.com\r\nNOTE:met at work, with a very long note that needs folding "
    "across lines\r\n because it is long\r\nEND:VCARD\r\n"
    "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Ana Work\r\nEMAIL:ANA@example.com\r\nEND:VCARD\r\n"
    "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Bob Jones\r\nTEL:+1 555 0100 222\r\nEND:VCARD\r\n"
)


def test_contacts_merged_into_new_file(tmp_path):
    source = tmp_path / "contacts.vcf"
    source.write_text(VCF, encoding="utf-8", newline="")
    before = source.read_bytes()
    result = clean_contacts(source)
    assert source.read_bytes() == before  # The original is untouched.
    assert (result.before, result.after) == (4, 2)
    assert result.output.name == "contacts (cleaned).vcf"
    cards = parse_vcf(result.output.read_text(encoding="utf-8"))
    ana = cards[0]
    assert ana.full_name == "Ana Silva"
    assert len(ana.values("TEL")) == 1  # Same number, written two ways.
    assert ana.values("EMAIL") == ["ana@example.com"]  # Case-insensitive duplicate dropped.
    assert ana.values("X-CUSTOM") == ["keep me"]
    assert "because it is long" in ana.values("NOTE")[0]
    assert len(ana.values("FN")) == 1 and cards[1].full_name == "Bob Jones"
    assert clean_contacts(source).output.name == "contacts (cleaned 2).vcf"


# --- UI --------------------------------------------------------------------------------------


def test_screen_tab_iphone(qtbot, tmp_path):
    from phonebridge.ui.toolkit.screen import ScreenFlow, ScreenPanel

    iphone = SimulatedIPhone()
    panel = ScreenPanel()
    qtbot.addWidget(panel)
    panel.show()
    flow = ScreenFlow(panel, MirrorService(lambda: None, tmp_path, iphone))
    flow.show_phone(IPHONE)
    assert panel.iphone_card.isVisibleTo(panel) and not panel.android_card.isVisibleTo(panel)
    panel.view_button.setChecked(True)
    qtbot.waitUntil(lambda: flow.frames >= 2, timeout=10_000)
    assert panel.frame.pixmap() is not None and not panel.frame.pixmap().isNull()
    iphone.screenshots_available = False
    qtbot.waitUntil(lambda: not panel.view_button.isChecked(), timeout=10_000)
    assert panel.result.title.text() == IPHONE_VIEW_LIMIT.title
    flow.wait()


def test_screen_tab_android_without_scrcpy(qtbot, tmp_path, monkeypatch):
    from phonebridge.ui.toolkit.screen import ScreenFlow, ScreenPanel

    monkeypatch.setenv("PATH", str(tmp_path / "nothing"))
    _android, adb = android_adb(tmp_path)
    panel = ScreenPanel()
    qtbot.addWidget(panel)
    opened = []
    flow = ScreenFlow(panel, MirrorService(lambda: adb, tmp_path / "tools"), opened.append)
    flow.show_phone(ANDROID)
    panel.mirror_button.click()
    assert panel.result.title.text() == SCRCPY_MISSING.title
    panel.tools_button.click()
    assert opened == [tmp_path / "tools" / "scrcpy"]


def test_report_from_troubleshoot_tab(qtbot, tmp_path):
    from phonebridge.services.logs_service import LogsService
    from phonebridge.services.recovery_helpers import RecoveryHelpers
    from phonebridge.ui.toolkit.troubleshoot import TroubleshootFlow, TroubleshootPanel

    _android, adb = android_adb(tmp_path)
    panel = TroubleshootPanel()
    qtbot.addWidget(panel)
    target = tmp_path / "report.pdf"
    flow = TroubleshootFlow(panel, HealthCheckService(lambda: adb, None, None),
                            LogsService(lambda: adb, None, tmp_path / "logs"),
                            RecoveryHelpers(lambda: adb, None), lambda _t, _m: True,
                            choose_pdf=lambda _n: target)
    flow.show_phone(ANDROID)
    panel.report_button.click()
    qtbot.waitUntil(lambda: target.is_file(), timeout=10_000)
    assert "left out" in panel.report_status.text()
    flow.wait()


def test_pc_cleanup_tab(qtbot, tmp_path):
    from phonebridge.ui.toolkit.pc_cleanup import PcCleanupFlow, PcCleanupPanel

    photos = tmp_path / "photos"
    photos.mkdir()
    _photos(photos)
    vcf = tmp_path / "c.vcf"
    vcf.write_text(VCF, encoding="utf-8")
    panel = PcCleanupPanel()
    qtbot.addWidget(panel)
    flow = PcCleanupFlow(panel, lambda _t: photos, lambda: vcf, lambda _t, _m: True)
    panel.scan_button.click()
    qtbot.waitUntil(lambda: panel.move_button.isVisibleTo(panel), timeout=10_000)
    assert "2 extra copies" in panel.dupes_status.text()
    panel.move_button.click()
    qtbot.waitUntil(lambda: (photos / REVIEW_FOLDER).is_dir() and not flow.busy,
                    timeout=10_000)
    panel.contacts_button.click()
    qtbot.waitUntil(lambda: "became 2" in panel.contacts_status.text(), timeout=10_000)
    assert os.path.exists(tmp_path / "c (cleaned).vcf")
    flow.wait()
