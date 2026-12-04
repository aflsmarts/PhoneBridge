"""The choose → review → transfer → results screens, driven like a user would, against
simulated phones (real backup files, real ADB commands checked by the safety guard)."""

import asyncio

import pytest

from phonebridge.backup.categories import Category
from phonebridge.domain import guidance
from phonebridge.services.backup_service import BackupService
from phonebridge.services.transfer_service import TransferService
from phonebridge.simulator.demo import DemoEnvironment, DemoOptions
from phonebridge.simulator.iphone import SIM_UDID
from phonebridge.transfer.photos import DEST_DIR
from phonebridge.ui.screens.choose import ChooseScreen
from phonebridge.ui.screens.done import DoneScreen
from phonebridge.ui.screens.review import ReviewScreen, ReviewStage
from phonebridge.ui.screens.transfer import TransferScreen, TransferStage
from phonebridge.ui.transfer_flow import (
    STEP_CHOOSE,
    STEP_DONE,
    STEP_REVIEW,
    TransferFlow,
    TransferHooks,
)

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")


class Harness:
    def __init__(self, qtbot, tmp_path, options: DemoOptions, confirm=True):
        self.demo = DemoEnvironment(options, root=tmp_path / "demo")
        self.screens = ChooseScreen(), ReviewScreen(), TransferScreen(), DoneScreen()
        for screen in self.screens:
            qtbot.addWidget(screen)
        self.choose, self.review, self.transfer, self.done = self.screens
        self.steps: list[int] = []
        self.polling: list[bool] = []
        self.opened_paths = []
        self.deleted = []
        self.confirm_answer = confirm
        self.flow = TransferFlow(
            *self.screens, TransferService(self.demo.work_dir),
            TransferHooks(
                make_target=self.demo.make_target,
                confirm=lambda _t, _m: self.confirm_answer,
                set_device_polling=self.polling.append,
                open_path=self.opened_paths.append,
                delete_backup=self._delete,
                reports_dir=tmp_path / "reports",
            ),
        )
        self.flow.navigate.connect(self.steps.append)
        self.guides = []
        self.flow.hooks.show_whatsapp_guide = self.guides.append

        backups = BackupService(self.demo.iphone, self.demo.work_dir, disk_free=lambda _p: 10**12)
        plan = asyncio.run(backups.plan(SIM_UDID))
        info = asyncio.run(backups.run(plan, lambda _p: None))
        self.opened = self.demo.open_backup(info.folder, None)
        self.android = self.demo.monitor().poll().android

    def _delete(self, opened):
        opened.close()
        self.deleted.append(opened.backup.info.folder)

    def close(self):
        self.flow.close()
        if self.opened is not None:
            self.opened.close()


@pytest.fixture
def harness(qtbot, tmp_path):
    made = []

    def factory(**kwargs):
        confirm = kwargs.pop("confirm", True)
        h = Harness(qtbot, tmp_path, DemoOptions(**kwargs), confirm=confirm)
        made.append(h)
        return h

    yield factory
    for h in made:
        h.close()


def only(h, *categories):
    for category, box in h.choose.checks.items():
        box.setChecked(category in categories)


def to_review(qtbot, h):
    h.flow.begin(h.opened, h.android)
    assert h.steps[-1] == STEP_CHOOSE
    h.choose.continue_button.click()
    qtbot.waitUntil(lambda: h.review.stage is not ReviewStage.PLANNING, timeout=20_000)
    assert h.steps[-1] == STEP_REVIEW


def run_transfer(qtbot, h):
    h.review.start_button.click()
    qtbot.waitUntil(lambda: h.steps[-1] == STEP_DONE or
                    h.transfer.stage is TransferStage.INTERRUPTED, timeout=60_000)


def test_choose_screen_lists_categories_and_defaults(qtbot, harness):
    h = harness(android_sdk=28)
    h.flow.begin(h.opened, h.android)
    assert h.choose.checks[Category.PHOTOS].isChecked()
    assert h.choose.checks[Category.CONTACTS].isChecked()
    assert all(box.isEnabled() for box in h.choose.checks.values())  # Every category moves.
    assert h.choose.heic_to_jpg.isChecked()  # Android 9 can't show HEIC.
    assert "can't reliably" in h.choose.heic_hint.text()
    assert h.choose.photos_card.isVisibleTo(h.choose)


def test_modern_android_keeps_heic_by_default(qtbot, harness):
    h = harness(android_sdk=34)
    h.flow.begin(h.opened, h.android)
    assert not h.choose.heic_to_jpg.isChecked()


def test_unticking_everything_blocks_continue(qtbot, harness):
    h = harness()
    h.flow.begin(h.opened, h.android)
    for box in h.choose.checks.values():
        box.setChecked(False)
    assert not h.choose.continue_button.isEnabled()
    assert "at least one" in h.choose.footer_text.text()
    assert not h.choose.photos_card.isVisibleTo(h.choose)


def test_photos_and_videos_both_off_blocks_continue(qtbot, harness):
    h = harness()
    h.flow.begin(h.opened, h.android)
    h.choose.include_photos.setChecked(False)
    h.choose.include_videos.setChecked(False)
    assert not h.choose.continue_button.isEnabled()


def test_full_journey_copies_and_reports(qtbot, harness):
    h = harness(android_sdk=28)
    to_review(qtbot, h)
    assert h.review.stage is ReviewStage.READY
    assert "Contacts" in h.review._rows.itemAtPosition(0, 0).widget().text()
    assert "free" in h.review.space_label.text()
    run_transfer(qtbot, h)
    assert h.steps[-1] == STEP_DONE
    assert h.polling == [False, True]  # Device polling paused during the copy.
    assert h.done.title_label.text() == "All done"
    plan = h.flow.prepared.plan
    planned = len(plan.items)
    assert plan.count(Category.PHOTOS) == 10  # Live Photo clip off by default.
    assert plan.count(Category.CONTACTS) == 1
    assert plan.whatsapp is not None and plan.count(Category.WHATSAPP) > 0
    assert h.done.copied_tile.number.text() == str(planned)
    assert h.done.contacts_banner.isVisibleTo(h.done)
    assert h.flow.report_path is not None and h.flow.report_path.exists()
    h.done.report_button.click()
    assert h.opened_paths == [h.flow.report_path]
    phone = h.demo.android.files()
    assert f"{DEST_DIR}/IMG_0002.jpg" in phone
    assert "/sdcard/Download/PhoneBridge/iPhone contacts.vcf" in phone


def test_unticked_photos_are_not_copied(qtbot, harness):
    h = harness()
    h.flow.begin(h.opened, h.android)
    h.choose.checks[Category.PHOTOS].setChecked(False)
    h.choose.continue_button.click()
    qtbot.waitUntil(lambda: h.review.stage is ReviewStage.READY, timeout=20_000)
    run_transfer(qtbot, h)
    assert not any(p.startswith(DEST_DIR) for p in h.demo.android.files())


def test_cable_pull_then_resume(qtbot, harness):
    h = harness(cable_pull_after=4)
    to_review(qtbot, h)
    run_transfer(qtbot, h)
    assert h.transfer.stage is TransferStage.INTERRUPTED
    assert h.transfer.banner.title.text() == guidance.TRANSFER_INTERRUPTED.title
    assert h.transfer.resume_button.isVisibleTo(h.transfer)
    h.demo.plug_android_back_in()
    h.transfer.resume_button.click()
    qtbot.waitUntil(lambda: h.steps[-1] == STEP_DONE, timeout=60_000)
    assert h.done.failed_tile.number.text() == "0"
    assert h.done.copied_tile.number.text() == str(len(h.flow.prepared.plan.items))
    names = [p for p in h.demo.android.files() if p.startswith(DEST_DIR)]
    assert not any("(3)" in n for n in names)  # Nothing copied twice.


def test_low_storage_blocks_start(qtbot, harness):
    h = harness(low_storage=True)
    to_review(qtbot, h)
    assert h.review.stage is ReviewStage.BLOCKED
    assert not h.review.start_button.isEnabled()
    assert h.review.banner.title.text() == guidance.LOW_ANDROID_STORAGE.title


def test_second_run_says_already_copied(qtbot, harness):
    h = harness()
    to_review(qtbot, h)
    run_transfer(qtbot, h)
    h.done.more_button.click()
    assert h.steps[-1] == STEP_CHOOSE
    h.choose.continue_button.click()
    qtbot.waitUntil(lambda: h.review.stage is ReviewStage.READY, timeout=20_000)
    assert "already copied" in h.review.resume_label.text()


def test_stop_ends_safely(qtbot, harness):
    h = harness(android_sdk=28)
    to_review(qtbot, h)
    h.review.start_button.click()
    h.flow.stop()
    qtbot.waitUntil(lambda: h.steps[-1] == STEP_DONE, timeout=60_000)
    assert h.done.title_label.text() in ("Transfer stopped", "All done")


def test_delete_backup_needs_confirmation(qtbot, harness):
    h = harness(confirm=False)
    to_review(qtbot, h)
    run_transfer(qtbot, h)
    assert h.done.backup_card.isVisibleTo(h.done)
    h.done.delete_backup.click()
    assert h.deleted == []  # The user said no.
    h.confirm_answer = True
    h.done.delete_backup.click()
    assert h.deleted == [h.opened.backup.info.folder]
    assert not h.done.backup_card.isVisibleTo(h.done)
    h.opened = None  # Closed by the delete.


def test_whatsapp_banner_and_guide(qtbot, harness):
    h = harness()
    h.flow.begin(h.opened, h.android)
    assert h.choose.checks[Category.WHATSAPP].isChecked()
    assert h.choose.whatsapp_banner.isVisibleTo(h.choose)
    h.choose.whatsapp_banner.action.click()
    assert h.guides == [h.android]


def test_whatsapp_archive_journey(qtbot, harness):
    h = harness()
    h.flow.begin(h.opened, h.android)
    only(h, Category.WHATSAPP)
    h.choose.continue_button.click()
    qtbot.waitUntil(lambda: h.review.stage is ReviewStage.READY, timeout=20_000)
    row = h.review._rows.itemAtPosition(0, 1).widget().text()
    assert "4 chats" in row and "WhatsApp-Archive" in row and "isn't in the iPhone backup" in row
    run_transfer(qtbot, h)
    assert h.steps[-1] == STEP_DONE
    assert h.done.whatsapp_banner.isVisibleTo(h.done)
    assert "WhatsApp-Archive" in h.done.whatsapp_banner.message.text()
    assert not h.done.contacts_banner.isVisibleTo(h.done)


def test_whatsapp_guide_dialog_renders(qtbot):
    from phonebridge.domain.devices import AndroidInfo, AndroidStatus
    from phonebridge.domain.whatsapp_migration import migration_guide
    from phonebridge.ui.dialogs import WhatsAppGuideDialog

    dialog = WhatsAppGuideDialog(migration_guide(AndroidInfo("s", AndroidStatus.READY, sdk=28)))
    qtbot.addWidget(dialog)
    assert [p.text() for p in dialog.pills] == ["No", "Check", "Check", "Check"]
    assert dialog.warning.isVisibleTo(dialog)


def review_texts(h) -> dict[str, str]:
    grid = h.review._rows
    return {grid.itemAtPosition(r, 0).widget().text(): grid.itemAtPosition(r, 1).widget().text()
            for r in range(grid.rowCount()) if grid.itemAtPosition(r, 0)}


def test_phase5_categories_journey(qtbot, harness, tmp_path):
    h = harness()
    h.flow.begin(h.opened, h.android)
    only(h, Category.CALENDAR, Category.MESSAGES, Category.NOTES, Category.VOICE_MEMOS,
         Category.FILES)
    h.choose.continue_button.click()
    qtbot.waitUntil(lambda: h.review.stage is ReviewStage.READY, timeout=20_000)
    rows = review_texts(h)
    assert list(rows) == ["Calendar", "Notes", "Voice memos", "Files app documents", "Messages"]
    assert rows["Calendar"].startswith("6 events")
    assert "4 notes" in rows["Notes"] and "1 locked note can't be read" in rows["Notes"]
    assert rows["Voice memos"].startswith("4 recordings")
    assert rows["Files app documents"].startswith("3 documents")
    assert "3 conversations" in rows["Messages"] and "Messages-Archive" in rows["Messages"]

    run_transfer(qtbot, h)
    assert h.steps[-1] == STEP_DONE
    assert h.done.failed_tile.number.text() == "0"
    phone = h.demo.android.files()
    assert "/sdcard/Download/PhoneBridge/iPhone calendar.ics" in phone
    assert "/sdcard/Documents/iPhone Notes/Notes/Shopping list (2).txt" in phone
    assert "/sdcard/Recordings/From iPhone/Band practice (2024-03-01).m4a" in phone
    assert "/sdcard/Documents/From iPhone/Tax/receipts/train.pdf" in phone
    assert not any(".Trash" in p or ".DS_Store" in p for p in phone)

    # Calendar: a copy on the PC for Google Calendar on the web, and the phone's import.
    assert h.done.calendar_banner.isVisibleTo(h.done)
    pc_copy = tmp_path / "reports" / "iPhone calendar.ics"
    assert pc_copy.read_bytes() == phone["/sdcard/Download/PhoneBridge/iPhone calendar.ics"]
    from PySide6.QtWidgets import QLabel

    assert any(str(pc_copy) in lbl.text() for lbl in h.done.calendar_banner.findChildren(QLabel))
    h.done.calendar_banner.action_clicked.emit()
    qtbot.waitUntil(lambda: bool(h.demo.android.opened_intents),
                    timeout=5_000)

    assert h.done.messages_banner.isVisibleTo(h.done)
    assert "Messages-Archive" in h.done.messages_banner.message.text()
    assert not h.done.whatsapp_banner.isVisibleTo(h.done)
    where = h.done._where
    titles = [where.itemAtPosition(r, 0).widget().text() for r in range(where.rowCount())
              if where.itemAtPosition(r, 0)]
    assert titles == ["Calendar", "Messages", "Voice memos", "Notes", "Files app documents"]


def test_keyboard_enter_and_alt_left(qtbot, harness):
    from PySide6.QtCore import Qt

    h = harness()
    h.flow.begin(h.opened, h.android)
    with qtbot.waitActive(h.choose):
        h.choose.show()
        h.choose.activateWindow()
    h.choose.checks[Category.PHOTOS].setFocus()
    back = []
    h.flow.back_to_backup.connect(lambda: back.append(True))
    qtbot.keyClick(h.choose.checks[Category.PHOTOS], Qt.Key.Key_Left, Qt.KeyboardModifier.AltModifier)
    assert back == [True]
    qtbot.keyClick(h.choose.checks[Category.PHOTOS], Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: h.review.stage is not ReviewStage.PLANNING, timeout=20_000)
    assert h.steps[-1] == STEP_REVIEW


def test_names_from_the_backup_are_never_html(qtbot):
    from PySide6.QtCore import Qt

    from phonebridge.ui.widgets import label

    assert label("<b>Sam</b>").textFormat() == Qt.TextFormat.PlainText
