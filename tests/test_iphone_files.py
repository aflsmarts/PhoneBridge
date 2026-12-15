"""Version 2, item 2: adding files from the PC to iPhone apps (add-only), and copying back."""

import asyncio

import pytest

from phonebridge.services.iphone_files_service import (
    PART_PREFIX,
    FilesInterrupted,
    IPhoneFilesService,
    SharingApp,
)
from phonebridge.simulator.iphone_files import SimulatedIPhoneFiles

VLC = SharingApp("org.videolan.vlc-ios", "VLC")


@pytest.fixture
def rig(tmp_path):
    phone = SimulatedIPhoneFiles(tmp_path / "iphone")
    pc = tmp_path / "pc"
    pc.mkdir()
    return phone, IPhoneFilesService(phone), pc


def _file(folder, name, data):
    path = folder / name
    path.write_bytes(data)
    return path


def run(coro):
    return asyncio.run(coro)


def test_lists_sharing_apps_sorted(rig):
    _phone, service, _pc = rig
    assert [a.name for a in run(service.apps("U"))] == ["Documents", "VLC", "Word"]


def test_adds_files_and_never_replaces(rig):
    phone, service, pc = rig
    (phone.folder(VLC.bundle_id) / "film.mp4").write_bytes(b"theirs")
    film = _file(pc, "film.mp4", b"mine, a different film")
    song = _file(pc, "song.mp3", b"m" * 300_000)
    seen = []
    report = run(service.add("U", VLC, [film, song], seen.append))
    files = phone.files(VLC.bundle_id)
    assert files["film.mp4"] == b"theirs"  # Untouched.
    assert files["film (2).mp4"] == b"mine, a different film"
    assert files["song.mp3"] == song.read_bytes()
    assert [r.status for r in report.results] == ["added", "added"]
    assert "Renamed" in report.results[0].reason
    assert not any(n.startswith(PART_PREFIX) for n in files)
    assert seen[-1].percent == 100.0
    again = run(service.add("U", VLC, [song], lambda _p: None))
    assert again.results[0].status == "already there"
    assert sorted(phone.files(VLC.bundle_id)) == ["film (2).mp4", "film.mp4", "song.mp3"]


def test_cable_pull_resumes_from_the_part_file(rig):
    phone, service, pc = rig
    big = _file(pc, "lecture.mp4", bytes(range(256)) * 4000)  # 1 MB
    phone.disconnect_after_bytes = 300_000
    with pytest.raises(FilesInterrupted) as caught:
        run(service.add("U", VLC, [big], lambda _p: None))
    assert caught.value.report.results[0].status == "failed"
    leftovers = [n for n in phone.files(VLC.bundle_id) if n.startswith(PART_PREFIX)]
    assert len(leftovers) == 1 and "lecture.mp4" not in phone.files(VLC.bundle_id)
    phone.reconnect()
    report = run(service.add("U", VLC, [big], lambda _p: None))
    assert report.results[0].status == "added"
    assert phone.files(VLC.bundle_id) == {"lecture.mp4": big.read_bytes()}
    assert any("from 300000" in line for line in phone.log)  # Continued, not restarted.


def test_listing_hides_part_files(rig):
    phone, service, _pc = rig
    (phone.folder(VLC.bundle_id) / f"{PART_PREFIX}abc").write_bytes(b"x")
    (phone.folder(VLC.bundle_id) / "a.txt").write_bytes(b"x")
    (phone.folder(VLC.bundle_id) / "Folder").mkdir()
    assert [e.name for e in run(service.entries("U", VLC))] == ["Folder", "a.txt"]


def test_copy_to_pc_never_replaces_pc_files(rig):
    phone, service, pc = rig
    (phone.folder(VLC.bundle_id) / "notes.txt").write_bytes(b"from iphone")
    (pc / "notes.txt").write_bytes(b"already on pc")
    report = run(service.copy_to_pc("U", VLC, ["notes.txt"], pc, lambda _p: None))
    assert (pc / "notes.txt").read_bytes() == b"already on pc"
    assert (pc / "notes (2).txt").read_bytes() == b"from iphone"
    assert report.results[0].status == "copied"
    assert not [p for p in pc.iterdir() if p.name.endswith(".part")]


def test_backend_refuses_to_touch_files_it_did_not_create(rig):
    phone, _service, pc = rig
    (phone.folder(VLC.bundle_id) / "theirs.txt").write_bytes(b"x")
    local = _file(pc, "x", b"y")

    async def attempt():
        async with phone.open("U", VLC.bundle_id) as box:
            with pytest.raises(PermissionError):
                await box.append("/Documents/theirs.txt", local, 0, lambda _n: None)
            with pytest.raises(PermissionError):
                await box.rename_to_new("/Documents/theirs.txt", "/Documents/new.txt")

    run(attempt())
    assert phone.files(VLC.bundle_id) == {"theirs.txt": b"x"}


def test_real_backend_also_guards_part_files():
    from pathlib import Path

    from phonebridge.devices.iphone_files import _AfcAppFolder

    class Afc:
        async def exists(self, _p):
            return True

    box = _AfcAppFolder(Afc())
    with pytest.raises(PermissionError):
        run(box.append("/Documents/theirs.txt", Path("x"), 0, lambda _n: None))
    with pytest.raises(PermissionError):
        run(box.rename_to_new("/Documents/theirs.txt", "/Documents/y"))
    with pytest.raises(FileExistsError):
        run(box.rename_to_new(f"/Documents/{PART_PREFIX}1", "/Documents/taken.txt"))


def test_files_tab(qtbot, rig):
    from phonebridge.services.device_info_service import PhoneRef
    from phonebridge.ui.toolkit.iphone_files import IPhoneFilesFlow, IPhoneFilesPanel

    phone, service, pc = rig
    (phone.folder("com.readdle.ReaddleDocsIPad") / "old.pdf").write_bytes(b"%PDF")
    song = _file(pc, "song.mp3", b"m" * 5000)
    panel = IPhoneFilesPanel()
    qtbot.addWidget(panel)
    out = pc / "copied"
    flow = IPhoneFilesFlow(panel, service, choose_files=lambda: [song],
                           choose_folder=lambda _t: out)
    flow.show_phone(PhoneRef("iphone", "U", "Sam's iPhone"))
    qtbot.waitUntil(lambda: panel.apps.count() == 3 and not flow.busy, timeout=10_000)
    assert panel.app.name == "Documents"
    qtbot.waitUntil(lambda: panel.files.topLevelItemCount() == 1 and not flow.busy, timeout=10_000)
    panel.add_button.click()
    qtbot.waitUntil(lambda: panel.files.topLevelItemCount() == 2 and not flow.busy, timeout=10_000)
    assert panel.result.title.text() == "1 file added"
    assert phone.files("com.readdle.ReaddleDocsIPad")["song.mp3"] == song.read_bytes()
    panel.files.topLevelItem(0).setSelected(True)
    panel.copy_button.click()
    qtbot.waitUntil(lambda: not flow.busy and (out / "old.pdf").exists(), timeout=10_000)
    assert panel.result.title.text() == "1 file copied"
    flow.show_phone(PhoneRef("android", "A", "Pixel"))
    assert flow.udid is None
    flow.wait()


def test_files_tab_only_for_iphones(qtbot):
    from phonebridge.services.device_info_service import PhoneRef
    from phonebridge.ui.screens.toolkit import ToolkitScreen

    screen = ToolkitScreen()
    qtbot.addWidget(screen)
    a, b = QWidgetPair()
    screen.add_tool(a, "Device info")
    screen.add_tool(b, "Files on iPhone", kinds=("iphone",))
    screen.set_phones([PhoneRef("android", "A", "Pixel"), PhoneRef("iphone", "U", "iPhone")])
    assert screen.tabs.isTabVisible(0) and not screen.tabs.isTabVisible(1)
    screen.phone_combo.setCurrentIndex(1)
    assert screen.tabs.isTabVisible(1)


def QWidgetPair():  # noqa: N802 - small helper
    from PySide6.QtWidgets import QWidget

    return QWidget(), QWidget()
