"""Composition root: builds the object graph and starts the GUI.

This is the only place that knows about every layer. Everything else receives its
dependencies through constructors, which keeps the pieces testable in isolation.
"""

from __future__ import annotations

import logging
import sys

from phonebridge import APP_NAME, __version__
from phonebridge.devices.adb import Adb
from phonebridge.devices.adb_setup import find_adb
from phonebridge.devices.android import AndroidDetector
from phonebridge.devices.iphone import IPhoneDetector
from phonebridge.devices.iphone_backup import PyMobileDeviceBackupBackend
from phonebridge.logging_setup import setup_logging
from phonebridge.paths import default_work_dir
from phonebridge.services.backup_service import BackupService
from phonebridge.services.device_monitor import DeviceMonitor, Readiness

log = logging.getLogger(__name__)


class AdbProvider:
    """Returns an :class:`Adb` once platform-tools are available, caching it."""

    def __init__(self):
        self._adb: Adb | None = None

    def __call__(self) -> Adb | None:
        if self._adb is None:
            path = find_adb()
            if path:
                log.info("Using ADB at %s", path)
                self._adb = Adb(path)
        return self._adb


def build_monitor() -> DeviceMonitor:
    return DeviceMonitor(IPhoneDetector(), AndroidDetector(AdbProvider()))


def main(argv: list[str] | None = None) -> int:
    from pathlib import Path

    from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

    from phonebridge.ui import theme
    from phonebridge.ui.dialogs import ask_password
    from phonebridge.ui.main_window import STEP_BACKUP, MainWindow
    from phonebridge.ui.screens.backup import BackupFlow, BackupFlowHooks
    from phonebridge.ui.workers import AdbDownloader, DevicePoller

    log_path = setup_logging()
    log.info("%s %s starting on %s", APP_NAME, __version__, sys.platform)

    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    theme.apply(app)

    window = MainWindow(log_path=str(log_path))
    poller = DevicePoller(build_monitor())
    poller.snapshot.connect(window.show_snapshot)
    window.connect_screen.check_again.connect(poller.poll_now)

    def choose_folder(title: str) -> Path | None:
        chosen = QFileDialog.getExistingDirectory(window, title)
        return Path(chosen) if chosen else None

    def confirm(title: str, text: str) -> bool:
        answer = QMessageBox.question(window, title, text)
        return answer == QMessageBox.StandardButton.Yes

    backup_flow = BackupFlow(
        window.backup_screen,
        BackupService(PyMobileDeviceBackupBackend(), default_work_dir()),
        BackupFlowHooks(
            ask_password=lambda error: ask_password(window, error),
            choose_folder=choose_folder,
            confirm=confirm,
            set_device_polling=lambda on: poller.resume() if on else poller.pause(),
        ),
    )
    backup_flow.finished.connect(lambda _opened: window.show_coming_next())

    def go_to_backup() -> None:
        snapshot = window.connect_screen.snapshot
        if snapshot is None or snapshot.readiness is not Readiness.READY or snapshot.iphone is None:
            return
        window.go_to(STEP_BACKUP)
        backup_flow.begin(snapshot.iphone)

    window.connect_screen.continue_clicked.connect(go_to_backup)

    def shutdown() -> None:
        poller.shutdown()
        backup_flow.close()

    window.on_close(shutdown)

    downloader: AdbDownloader | None = None

    def download_adb() -> None:
        nonlocal downloader
        if downloader is not None and downloader.isRunning():
            return
        answer = QMessageBox.question(
            window,
            "Download Android tools?",
            "PhoneBridge needs Google's free Android platform-tools (about 7 MB) to talk to "
            "your Android phone. They'll be downloaded directly from Google "
            "(dl.google.com) and kept in PhoneBridge's own folder.\n\nDownload them now?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            log.info("User declined the ADB download")
            return
        screen = window.connect_screen
        downloader = AdbDownloader()
        downloader.progress.connect(screen.set_download_progress)
        downloader.finished_ok.connect(lambda _path: (screen.hide_download_progress(), poller.poll_now()))
        downloader.failed.connect(
            lambda message: (
                screen.hide_download_progress(),
                QMessageBox.warning(window, "Download didn't finish", message),
            )
        )
        screen.set_download_progress(0, 0)
        downloader.start()

    window.connect_screen.download_adb.connect(download_adb)
    window.show()
    poller.start()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
