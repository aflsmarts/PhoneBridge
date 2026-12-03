"""Background work for the UI. Nothing slow ever runs on the GUI thread."""

from __future__ import annotations

import logging

from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot

from phonebridge.devices.adb_setup import AdbDownloadError, download_platform_tools
from phonebridge.services.device_monitor import DeviceMonitor

log = logging.getLogger(__name__)

POLL_INTERVAL_MS = 2500


class _PollWorker(QObject):
    snapshot = Signal(object)  # DeviceSnapshot

    def __init__(self, monitor: DeviceMonitor):
        super().__init__()
        self._monitor = monitor
        self._timer: QTimer | None = None
        self._busy = False

    @Slot()
    def start(self) -> None:
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_INTERVAL_MS)
        self._timer.timeout.connect(self.poll)
        self._timer.start()
        self.poll()

    @Slot()
    def stop(self) -> None:
        if self._timer:
            self._timer.stop()

    @Slot()
    def poll(self) -> None:
        if self._busy:
            return
        self._busy = True
        try:
            self.snapshot.emit(self._monitor.poll())
        finally:
            self._busy = False


class DevicePoller(QObject):
    """Polls both phones on a background thread and emits a snapshot each time."""

    snapshot = Signal(object)
    _poll_now = Signal()
    _stop = Signal()

    def __init__(self, monitor: DeviceMonitor, parent: QObject | None = None):
        super().__init__(parent)
        self._thread = QThread()
        self._thread.setObjectName("DevicePoller")
        self._worker = _PollWorker(monitor)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.start)
        self._worker.snapshot.connect(self.snapshot)
        self._poll_now.connect(self._worker.poll)
        self._stop.connect(self._worker.stop)

    def start(self) -> None:
        self._thread.start()

    def poll_now(self) -> None:
        self._poll_now.emit()

    def shutdown(self) -> None:
        self._stop.emit()
        self._thread.quit()
        self._thread.wait(10_000)


class AdbDownloader(QThread):
    """Downloads platform-tools. Emits progress (done, total) and finished(ok, message)."""

    progress = Signal(int, int)
    finished_ok = Signal(str)
    failed = Signal(str)

    def run(self) -> None:  # runs on the worker thread
        try:
            path = download_platform_tools(lambda done, total: self.progress.emit(done, total or 0))
        except AdbDownloadError as exc:
            log.warning("ADB download failed: %s", exc)
            self.failed.emit(str(exc))
        except Exception:  # noqa: BLE001
            log.exception("ADB download failed unexpectedly")
            self.failed.emit("Something went wrong while downloading. Details are in the log file.")
        else:
            self.finished_ok.emit(str(path))
