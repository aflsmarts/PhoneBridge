"""Android to Android: reading the old phone and copying to the new one (simulated)."""

import pytest

from phonebridge.backup.categories import Category
from phonebridge.devices.adb import Adb
from phonebridge.devices.android_source import (
    AndroidSource,
    is_hidden,
    is_local_account,
    parse_content_rows,
)
from phonebridge.devices.android_target import AndroidTarget
from phonebridge.domain.devices import AndroidInfo, AndroidStatus
from phonebridge.services.transfer_service import TransferInterrupted, TransferService
from phonebridge.simulator.android import AndroidFaults, SimulatedAndroid, UsbHub
from phonebridge.simulator.old_android import (
    GOOGLE_CONTACT,
    LOCAL_CONTACT,
    OLD_SERIAL,
    SIM_CONTACT,
    make_old_phone,
)
from phonebridge.transfer.android_plan import AndroidSession, scan
from phonebridge.transfer.plan import Selection
from phonebridge.ui.transfer_presenter import choice_rows

ALL = frozenset({Category.PHOTOS, Category.CONTACTS, Category.FILES, Category.MUSIC,
                 Category.VOICE_MEMOS})


class Rig:
    def __init__(self, tmp_path, old_faults=None, new_faults=None):
        self.old = make_old_phone(tmp_path / "old", faults=old_faults or AndroidFaults())
        self.new = SimulatedAndroid(tmp_path / "new", serial="SIMNEWPHONE01", model="Pixel 9",
                                    faults=new_faults or AndroidFaults())
        self.adb = Adb("adb", runner=UsbHub(self.old, self.new))
        self.source = AndroidSource(self.adb, OLD_SERIAL)
        info = AndroidInfo(OLD_SERIAL, AndroidStatus.READY, "Samsung", "Galaxy S10", "12", 31)
        self.session = AndroidSession(self.source, info, scan(self.source))
        self.service = TransferService(tmp_path / "work")
        self.target = AndroidTarget(self.adb, self.new.serial, 34)

    def run(self, categories=ALL):
        plan = self.service.plan(self.session, Selection(categories))
        journal = self.service.journal_for(self.session.source_id, self.new.serial)
        return plan, self.service.run(plan, self.target, journal)


def test_content_rows_split_only_before_known_columns():
    out = ("Row: 0 raw_contact_id=1, account_type=NULL, mimetype=x, data1=1 Navy Way, "
           "Arlington, VA, data2=2\nNo result\n")
    assert parse_content_rows(out) == [{"raw_contact_id": "1", "account_type": "", "mimetype": "x",
                                        "data1": "1 Navy Way, Arlington, VA", "data2": "2"}]


def test_hidden_and_account_rules():
    assert is_hidden("Pictures/.trashed-1-x.jpg") and is_hidden("DCIM/.thumbnails/1.jpg")
    assert not is_hidden("DCIM/Camera/IMG_1.jpg")
    assert is_local_account("vnd.sec.contact.phone") and is_local_account("")
    assert not is_local_account("com.google") and not is_local_account("com.whatsapp")


def test_scan_finds_the_users_files_only(tmp_path):
    rig = Rig(tmp_path)
    files = {c: [f.relative for f in fs] for c, fs in rig.session.result.files.items()}
    assert files[Category.PHOTOS] == [
        "DCIM/Camera/IMG_20230514_101112.jpg", "DCIM/Camera/IMG_20240102_090000.jpg",
        "DCIM/Camera/VID_20240301_120000.mp4",
        "Pictures/Screenshots/Screenshot_20240405-181500.png",
        "Pictures/WhatsApp/IMG-20240101-WA0001.jpg"]
    assert files[Category.FILES] == ["Documents/CV 2024.docx", "Download/boarding pass.pdf"]
    assert files[Category.MUSIC] == ["Music/Some Artist/First Album/01 Opening.mp3",
                                     "Ringtones/Chime.ogg"]
    assert files[Category.VOICE_MEMOS] == ["Recordings/Voice Recorder/Voice 001.m4a"]
    names = sorted(c.display_name for c in rig.session.result.contacts)
    assert names == [LOCAL_CONTACT, SIM_CONTACT]  # Google and WhatsApp ones sync by themselves.
    assert rig.session.result.synced_contacts == 2
    grace = next(c for c in rig.session.result.contacts if c.display_name == LOCAL_CONTACT)
    assert grace.addresses[0].street == "1 Navy Way, Suite 2" and grace.birthday == "1906-12-09"


def test_choice_rows_for_an_android_phone(tmp_path):
    rig = Rig(tmp_path)
    rows = {r.category: r for r in choice_rows(rig.session.stats, "android")}
    assert rows[Category.CONTACTS].summary == "2 contacts"
    assert rows[Category.PHOTOS].title == "Photos & videos" and rows[Category.PHOTOS].default_checked
    assert set(rows) == ALL


def test_copy_keeps_folders_names_and_dates(tmp_path):
    rig = Rig(tmp_path)
    plan, outcome = rig.run()
    report = outcome.report
    assert not report.failed and len(report.copied) == len(plan.items)
    new_files = rig.new.files()
    for rel in ("DCIM/Camera/IMG_20230514_101112.jpg", "Documents/CV 2024.docx",
                "Music/Some Artist/First Album/01 Opening.mp3",
                "Recordings/Voice Recorder/Voice 001.m4a"):
        assert new_files[f"/sdcard/{rel}"] == (rig.old.root / rel).read_bytes()
        assert int((rig.new.root / rel).stat().st_mtime) == int((rig.old.root / rel).stat().st_mtime)
    assert not any("/." in p or "Android/data" in p for p in new_files)
    vcf = new_files["/sdcard/Download/PhoneBridge/Old phone contacts.vcf"].decode()
    assert LOCAL_CONTACT in vcf and SIM_CONTACT in vcf and GOOGLE_CONTACT not in vcf


def test_old_phone_is_only_read(tmp_path):
    rig = Rig(tmp_path)
    before = rig.old.files()
    rig.run()
    assert rig.old.files() == before
    assert rig.old.pushes == 0
    assert not any(c.split()[0] in {"mkdir", "am", "content"} and "query" not in c
                   for c in rig.old.shell_log)


def test_second_run_copies_nothing(tmp_path):
    rig = Rig(tmp_path)
    rig.run()
    _, outcome = rig.run()
    assert all("earlier run" in r.reason or r.status.value == "skipped"
               for r in outcome.report.results)


def test_old_phone_unplugged_mid_copy_then_resume(tmp_path):
    rig = Rig(tmp_path, old_faults=AndroidFaults(disconnect_after_pulls=3))
    with pytest.raises(TransferInterrupted) as caught:
        rig.run()
    assert len(caught.value.report.copied) == 4  # Contacts file + 3 pulled files.
    rig.old.reconnect()
    rig.old.faults.disconnect_after_pulls = None
    plan, outcome = rig.run()
    assert not outcome.report.failed and len(outcome.report.copied) == len(plan.items)
    extra = set(rig.new.files()) - {i.dest_path for i in plan.items}
    assert not extra


def test_contacts_unreadable_is_explained(tmp_path):
    rig = Rig(tmp_path, old_faults=AndroidFaults(contacts_readable=False))
    assert rig.session.result.contacts is None
    row = next(r for r in choice_rows(rig.session.stats, "android") if r.category is Category.CONTACTS)
    assert not row.available and "Export" in row.note


# --- Connect screen and the whole journey -------------------------------------------------


def _snapshot(*phones):
    from phonebridge.domain.devices import DetectionResult
    from phonebridge.services.device_monitor import DeviceSnapshot

    return DeviceSnapshot(DetectionResult(), DetectionResult(devices=tuple(phones)))


OLD = AndroidInfo(OLD_SERIAL, AndroidStatus.READY, "Samsung", "Galaxy S10", "12", 31)
NEW = AndroidInfo("SIMNEWPHONE01", AndroidStatus.READY, "Google", "Pixel 9", "15", 35)


def test_pair_guesses_the_older_android_as_old_and_can_swap():
    snap = _snapshot(NEW, OLD)
    assert snap.android_pair() == (OLD, NEW)
    assert snap.android_pair(NEW.serial) == (NEW, OLD)
    assert snap.android_to_android_ready()
    assert _snapshot(OLD).android_pair() is None


def test_pair_model_wording():
    from phonebridge.ui.presenters import android_pair_model

    one = android_pair_model(_snapshot(OLD), None)
    assert not one.can_continue and one.android.title == "No new phone yet"
    both = android_pair_model(_snapshot(OLD, NEW), None)
    assert both.can_continue and both.iphone.title == "Samsung Galaxy S10"
    assert not any(k.startswith("WhatsApp") for k, _ in both.android.details)
    waiting = android_pair_model(_snapshot(OLD, AndroidInfo("X", AndroidStatus.UNAUTHORIZED)), None)
    assert not waiting.can_continue


def test_connect_screen_route_switch_and_swap(qtbot):
    from phonebridge.domain.routes import Route
    from phonebridge.ui.screens.connect import ConnectScreen

    screen = ConnectScreen()
    qtbot.addWidget(screen)
    routes = []
    screen.route_changed.connect(routes.append)
    screen.render(_snapshot(OLD, NEW))
    assert not screen.continue_button.isEnabled()  # iPhone route: no iPhone.
    screen.route_buttons[Route.ANDROID_TO_ANDROID].click()
    assert routes == [Route.ANDROID_TO_ANDROID]
    assert screen.continue_button.isEnabled()
    assert screen.old_android_card.isVisibleTo(screen) and not screen.iphone_card.isVisibleTo(screen)
    assert screen.android_pair() == (OLD, NEW)
    screen.swap_button.click()
    assert screen.android_pair() == (NEW, OLD)


def test_android_to_android_journey(qtbot, tmp_path):
    from phonebridge.ui.android_start import AndroidStart
    from phonebridge.ui.screens.choose import ChooseScreen
    from phonebridge.ui.screens.done import DoneScreen
    from phonebridge.ui.screens.review import ReviewScreen, ReviewStage
    from phonebridge.ui.screens.transfer import TransferScreen
    from phonebridge.ui.transfer_flow import STEP_DONE, TransferFlow, TransferHooks

    rig = Rig(tmp_path)
    screens = ChooseScreen(), ReviewScreen(), TransferScreen(), DoneScreen()
    for screen in screens:
        qtbot.addWidget(screen)
    choose, review, transfer, done = screens
    steps = []
    flow = TransferFlow(*screens, rig.service, TransferHooks(
        make_target=lambda info: AndroidTarget(rig.adb, info.serial, info.sdk),
        confirm=lambda _t, _m: True, set_device_polling=lambda _on: None,
        open_path=lambda _p: None, delete_backup=lambda _o: None,
        reports_dir=tmp_path / "reports"))
    flow.navigate.connect(steps.append)
    start = AndroidStart(lambda: rig.adb)
    start.ready.connect(flow.begin)
    new = AndroidInfo(rig.new.serial, AndroidStatus.READY, "Google", "Pixel 9", "15", 35)
    start.start(OLD, new)
    qtbot.waitUntil(lambda: bool(steps), timeout=20_000)
    assert not choose.photos_card.isVisibleTo(choose)  # HEIC and Live Photo options are iPhone-only.
    assert set(choose.checks) == ALL
    choose.continue_button.click()
    qtbot.waitUntil(lambda: review.stage is ReviewStage.READY, timeout=20_000)
    review.start_button.click()
    qtbot.waitUntil(lambda: steps[-1] == STEP_DONE, timeout=60_000)
    assert done.failed_tile.number.text() == "0"
    assert not done.backup_card.isVisibleTo(done)  # No PC backup to delete.
    assert "/sdcard/DCIM/Camera/IMG_20230514_101112.jpg" in rig.new.files()
    flow.close()
