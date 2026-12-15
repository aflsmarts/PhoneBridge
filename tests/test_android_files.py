"""Version 2: the Android file manager (browse, add-only push, copy to PC)."""

import pytest

from phonebridge.devices.adb import Adb
from phonebridge.devices.android_files import parse_listing
from phonebridge.services.android_files_service import AndroidFilesService
from phonebridge.services.transfer_service import TransferInterrupted
from phonebridge.simulator.android import SimulatedAndroid


@pytest.fixture
def rig(tmp_path):
    phone = SimulatedAndroid(tmp_path / "phone", serial="A1")
    (phone.root / "Download").mkdir(parents=True)
    (phone.root / "Download" / "ticket.pdf").write_bytes(b"%PDF theirs")
    (phone.root / "Download" / ".hidden").write_bytes(b"x")
    (phone.root / "Download" / "Trips").mkdir()
    pc = tmp_path / "pc"
    pc.mkdir()
    service = AndroidFilesService(lambda: Adb("adb", runner=phone), tmp_path / "work")
    return phone, service, pc


def test_listing_parser():
    out = "4096|1700000000|41f9|/sdcard/DCIM\n12|1700000001|81b0|/sdcard/a|b.txt\nbad\n"
    entries = parse_listing(out)
    assert [(e.name, e.is_dir, e.size) for e in entries] == [("DCIM", True, 4096), ("a|b.txt", False, 12)]


def test_browse_folders_first_hidden_left_out(rig):
    _phone, service, _pc = rig
    assert [(e.name, e.is_dir) for e in service.list("A1", "/sdcard/Download")] == [
        ("Trips", True), ("ticket.pdf", False)]
    assert ".hidden" in [e.name for e in service.list("A1", "/sdcard/Download", show_hidden=True)]
    with pytest.raises(PermissionError):
        service.list("A1", "/data/data")


def test_add_never_replaces_and_resumes(rig, tmp_path):
    phone, service, pc = rig
    (pc / "ticket.pdf").write_bytes(b"%PDF mine, different")
    (pc / "film.mp4").write_bytes(b"f" * 50_000)
    files = [pc / "ticket.pdf", pc / "film.mp4"]
    phone.faults.disconnect_after_pushes = 1
    with pytest.raises(TransferInterrupted):
        service.add("A1", "/sdcard/Download", files, lambda _p: None)
    phone.reconnect()
    report = service.add("A1", "/sdcard/Download", files, lambda _p: None)
    on_phone = phone.files()
    assert on_phone["/sdcard/Download/ticket.pdf"] == b"%PDF theirs"
    assert on_phone["/sdcard/Download/ticket (2).pdf"] == b"%PDF mine, different"
    assert on_phone["/sdcard/Download/film.mp4"] == b"f" * 50_000
    assert not any("film (2)" in p for p in on_phone)
    assert {r.status for r in report.results} <= {"added", "already there"}
    again = service.add("A1", "/sdcard/Download", files, lambda _p: None)
    assert all(r.status == "already there" for r in again.results)


def test_copy_to_pc_keeps_date_and_never_replaces(rig):
    phone, service, pc = rig
    (pc / "ticket.pdf").write_bytes(b"pc copy")
    entry = next(e for e in service.list("A1", "/sdcard/Download") if e.name == "ticket.pdf")
    report = service.copy_to_pc("A1", [entry], pc, lambda _p: None)
    assert (pc / "ticket.pdf").read_bytes() == b"pc copy"
    assert (pc / "ticket (2).pdf").read_bytes() == b"%PDF theirs"
    assert int((pc / "ticket (2).pdf").stat().st_mtime) == int(entry.mtime)
    assert report.results[0].status == "copied"
    assert phone.pushes == 0


def test_no_adb(tmp_path):
    from phonebridge.domain.guidance import PhoneBridgeError

    with pytest.raises(PhoneBridgeError):
        AndroidFilesService(lambda: None, tmp_path).list("A", "/sdcard")




def test_android_files_tab(qtbot, rig):
    from phonebridge.services.device_info_service import PhoneRef
    from phonebridge.ui.toolkit.android_files import AndroidFilesFlow, AndroidFilesPanel

    phone, service, pc = rig
    (pc / "song.mp3").write_bytes(b"s" * 1000)
    panel = AndroidFilesPanel()
    qtbot.addWidget(panel)
    flow = AndroidFilesFlow(panel, service, choose_files=lambda: [pc / "song.mp3"],
                            choose_folder=lambda _t: pc / "out")
    flow.show_phone(PhoneRef("android", "A1", "Pixel"))
    qtbot.waitUntil(lambda: not flow.busy and panel.files.topLevelItemCount() == 1, timeout=10_000)
    assert panel.path_label.text() == "Phone storage" and not panel.up_button.isEnabled()
    flow._open(panel.files.topLevelItem(0))  # Download/
    qtbot.waitUntil(lambda: not flow.busy and panel.files.topLevelItemCount() == 2, timeout=10_000)
    panel.add_button.click()
    qtbot.waitUntil(lambda: not flow.busy and panel.files.topLevelItemCount() == 3, timeout=10_000)
    assert panel.result.title.text() == "1 file added"
    assert phone.files()["/sdcard/Download/song.mp3"] == b"s" * 1000
    panel.files.topLevelItem(1).setSelected(True)  # song.mp3 (Trips/ is first)
    panel.copy_button.click()
    qtbot.waitUntil(lambda: not flow.busy and (pc / "out").exists()
                    and any((pc / "out").iterdir()), timeout=10_000)
    flow.up()
    qtbot.waitUntil(lambda: not flow.busy and flow.folder == "/sdcard", timeout=10_000)
    flow.wait()
