"""Render the main window in several device states to PNG files (for reviews and docs).

Usage: python tools/screenshots.py OUTPUT_DIR
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

if sys.platform != "win32":  # Windows CI runners have a real desktop session.
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from phonebridge.backup.categories import (  # noqa: E402
    SPECS,
    Category,  # noqa: E402
    CategoryStats,
)
from phonebridge.backup.reader import BackupInfo  # noqa: E402
from phonebridge.domain import guidance  # noqa: E402
from phonebridge.domain.devices import (  # noqa: E402
    AndroidInfo,
    AndroidStatus,
    DetectionResult,
    IPhoneInfo,
    IPhoneStatus,
)
from phonebridge.services.backup_service import BackupPlan, BackupState  # noqa: E402
from phonebridge.services.device_monitor import DeviceSnapshot  # noqa: E402
from phonebridge.transfer.models import ItemResult, ItemStatus, Progress, TransferReport  # noqa: E402
from phonebridge.transfer.photos import PhotoOptions  # noqa: E402
from phonebridge.ui import backup_presenter as bp  # noqa: E402
from phonebridge.ui import theme  # noqa: E402
from phonebridge.ui import transfer_presenter as tp  # noqa: E402
from phonebridge.ui.main_window import (  # noqa: E402
    STEP_BACKUP,  # noqa: E402
    STEP_CHOOSE,
    STEP_DONE,
    STEP_REVIEW,
    STEP_TRANSFER,
    MainWindow,  # noqa: E402
)
from phonebridge.ui.screens.backup import BackupStage  # noqa: E402
from phonebridge.ui.screens.review import ReviewStage  # noqa: E402

IPHONE = IPhoneInfo("U", IPhoneStatus.READY, name="Dana's iPhone", model="iPhone 13",
                    product_type="iPhone14,5", ios_version="18.1")
ANDROID = AndroidInfo("S", AndroidStatus.READY, manufacturer="Google", model="Pixel 8",
                      android_version="15", sdk=35)

STATES = {
    "1-nothing-connected": DeviceSnapshot(DetectionResult(), DetectionResult()),
    "2-setup-needed": DeviceSnapshot(
        DetectionResult(problem=guidance.APPLE_DRIVER_MISSING),
        DetectionResult(problem=guidance.ADB_MISSING),
    ),
    "3-trust-and-allow": DeviceSnapshot(
        DetectionResult((IPhoneInfo("U", IPhoneStatus.WAITING_FOR_TRUST, model="iPhone 13",
                                    ios_version="18.1"),)),
        DetectionResult((AndroidInfo("S", AndroidStatus.UNAUTHORIZED, model="Pixel 8"),)),
    ),
    "4-ready": DeviceSnapshot(DetectionResult((IPHONE,)), DetectionResult((ANDROID,))),
}


PLAN = BackupPlan(
    udid="U", root=Path("C:/Users/Dana/AppData/Local/PhoneBridge/work/backups"),
    will_encrypt=True, resume=False, previous=BackupState.NONE,
    estimated_bytes=38_500_000_000, free_bytes=212_000_000_000,
)
SAMPLE_COUNTS = {
    "photos": (4_812, 31_400_000_000), "contacts": (1, 3_100_000), "calendar": (1, 2_400_000),
    "messages": (2_210, 1_900_000_000), "whatsapp": (3_904, 2_700_000_000),
    "voice_memos": (37, 410_000_000), "notes": (0, 0), "files": (12, 48_000_000),
}


def _stats():
    stats = {}
    for spec in SPECS:
        items, size = SAMPLE_COUNTS[spec.category.value]
        stats[spec.category] = CategoryStats(spec, items=items, bytes=size,
                                             present=bool(spec.database and items))
    return stats


def backup_states(window: MainWindow) -> dict:
    screen = window.backup_screen

    def ready():
        screen.show_details(bp.plan_details(PLAN, "Dana's iPhone"))
        screen.set_stage(BackupStage.READY)

    def running():
        ready()
        screen.set_stage(BackupStage.RUNNING)
        screen.set_progress(42)

    def done():
        ready()
        info = BackupInfo(folder=PLAN.folder, encrypted=True, device_name="Dana's iPhone",
                          ios_version="18.1", last_backup=None)
        screen.show_results(bp.backup_summary(info), bp.inventory_rows(_stats()))
        screen.set_stage(BackupStage.DONE)

    return {"5-backup-ready": ready, "6-backup-running": running, "7-backup-done": done}


def transfer_states(window: MainWindow) -> dict:
    def choose():
        window.go_to(STEP_CHOOSE)
        window.choose_screen.render(tp.choice_rows(_stats()), tp.heic_hint(ANDROID),
                                    PhotoOptions.defaults_for(ANDROID.sdk))

    def review():
        window.go_to(STEP_REVIEW)
        screen = window.review_screen
        screen.render(
            "Dana's iPhone (iOS 18.1)", "Pixel 8 (Android 15)",
            [tp.ReviewRow("Contacts", "1,204 contacts, saved to Download > PhoneBridge on the "
                          "Android phone. You'll confirm the import on the phone."),
             tp.ReviewRow("Calendar", "312 events, saved as a calendar file in Download > "
                          "PhoneBridge. You'll add them to your calendar on the phone."),
             tp.ReviewRow("Notes", "58 notes as text files in Documents > iPhone Notes. 2 locked "
                          "notes can't be read without the password and will be left out."),
             tp.ReviewRow("Voice memos", "23 recordings, about 412 MB, to Recordings > From iPhone."),
             tp.ReviewRow("Messages", "64 conversations, 18,342 messages and 1,107 attachments, "
                          "about 1.9 GB, as a readable archive in Messages-Archive > Dana's "
                          "iPhone 2026-12-01."),
             tp.ReviewRow("WhatsApp", "86 chats, 41,207 messages and 3,904 attachments, about "
                          "2.7 GB, as a readable archive in WhatsApp-Archive > Dana's iPhone "
                          "2026-12-01."),
             tp.ReviewRow("Photos & videos", "4,790 files, about 31.4 GB, to DCIM > FromiPhone "
                          "(edited versions).")],
            "Needs about 36.4 GB; the Android phone has 182 GB free.", None)
        screen.set_stage(ReviewStage.READY)

    def running():
        window.go_to(STEP_TRANSFER)
        progress = Progress(1_873, 4_791, 12_600_000_000, 31_400_000_000, "IMG_2231.HEIC")
        window.transfer_screen.set_progress(progress.fraction, tp.progress_text(progress),
                                            progress.current, tp.eta_text(progress.fraction, 610))

    def paused():
        running()
        window.transfer_screen.show_interrupted(guidance.TRANSFER_INTERRUPTED)

    def done():
        window.go_to(STEP_DONE)
        results = ([ItemResult(f"c{i}", "x", Category.PHOTOS, ItemStatus.COPIED) for i in range(4_741)]
                   + [ItemResult(f"s{i}", "x", Category.PHOTOS, ItemStatus.SKIPPED,
                                 "Already on the phone") for i in range(48)]
                   + [ItemResult("f1", "IMG_0412.MOV", Category.PHOTOS, ItemStatus.FAILED,
                                 "Couldn't read it from the backup (file is damaged)")])
        window.done_screen.render(tp.results_model(TransferReport(results)), True, True)
        window.done_screen.show_calendar(guidance.calendar_import(
            r"C:\Users\Dana\AppData\Local\PhoneBridge\reports\iPhone calendar.ics"))
        window.done_screen.show_messages(guidance.messages_archive_ready(
            "/sdcard/Messages-Archive/Dana's iPhone 2026-12-01"))
        window.done_screen.show_whatsapp(guidance.whatsapp_archive_ready(
            "/sdcard/WhatsApp-Archive/Dana's iPhone 2026-12-01"))
        window.done_screen.show_where([
            tp.ReviewRow("Photos & videos", "DCIM > FromiPhone"),
            tp.ReviewRow("Contacts", "Download > PhoneBridge"),
            tp.ReviewRow("Calendar", "Download > PhoneBridge"),
            tp.ReviewRow("Messages", "Messages-Archive > Dana's iPhone 2026-12-01 (open index.html)"),
            tp.ReviewRow("WhatsApp archive", "WhatsApp-Archive > Dana's iPhone 2026-12-01 (open index.html)"),
            tp.ReviewRow("Voice memos", "Recordings > From iPhone"),
            tp.ReviewRow("Notes", "Documents > iPhone Notes. 2 locked notes weren't copied: remove "
                         "the lock on the iPhone and run PhoneBridge again to bring them over"),
        ])
        window.done_screen.show_backup(tp.backup_note(
            r"C:\Users\Dana\AppData\Local\PhoneBridge\work\backups"))

    return {"8-choose": choose, "9-review": review, "10-copying": running,
            "11-cable-pulled": paused, "12-done": done}


def main(out_dir: str) -> None:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    app = QApplication(sys.argv[:1])
    for mode in ("light", "dark"):
        theme.apply(app, force=mode)
        for name, snapshot in STATES.items():
            window = MainWindow()
            window.resize(1180, 760)
            window.show()
            window.show_snapshot(snapshot)
            app.processEvents()
            path = out / f"{name}-{mode}.png"
            window.grab().save(str(path))
            print(path)
            window.close()
        for name in ("5-backup-ready", "6-backup-running", "7-backup-done"):
            window = MainWindow()
            window.resize(1180, 820)
            window.go_to(STEP_BACKUP)
            backup_states(window)[name]()
            window.show()
            app.processEvents()
            path = out / f"{name}-{mode}.png"
            window.grab().save(str(path))
            print(path)
            window.close()
        for name in ("8-choose", "9-review", "10-copying", "11-cable-pulled", "12-done"):
            window = MainWindow()
            window.resize(1180, 820)
            transfer_states(window)[name]()
            window.show()
            app.processEvents()
            path = out / f"{name}-{mode}.png"
            window.grab().save(str(path))
            print(path)
            window.close()

    for mode in ("light", "dark"):
        theme.apply(app, force=mode)
        from phonebridge.domain.whatsapp_migration import migration_guide
        from phonebridge.ui.dialogs import WhatsAppGuideDialog

        dialog = WhatsAppGuideDialog(migration_guide(ANDROID))
        dialog.show()
        app.processEvents()
        path = out / f"13-whatsapp-guide-{mode}.png"
        dialog.grab().save(str(path))
        print(path)
        dialog.close()


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "screenshots")
