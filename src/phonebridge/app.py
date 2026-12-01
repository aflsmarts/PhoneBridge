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
from phonebridge.logging_setup import setup_logging
from phonebridge.services.device_monitor import DeviceMonitor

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
    from PySide6.QtWidgets import QApplication, QMessageBox

    from phonebridge.ui import theme
    from phonebridge.ui.main_window import MainWindow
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
    window.on_close(poller.shutdown)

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
