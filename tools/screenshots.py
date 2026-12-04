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

from phonebridge.backup.categories import SPECS, CategoryStats  # noqa: E402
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
from phonebridge.ui import backup_presenter as bp  # noqa: E402
from phonebridge.ui import theme  # noqa: E402
from phonebridge.ui.main_window import (
    STEP_BACKUP,  # noqa: E402
    MainWindow,  # noqa: E402
)
from phonebridge.ui.screens.backup import BackupStage  # noqa: E402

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


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "screenshots")
