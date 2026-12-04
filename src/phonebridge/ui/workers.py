"""Background work for the UI. Nothing slow ever runs on the GUI thread."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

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
    def resume(self) -> None:
        if self._timer and not self._timer.isActive():
            self._timer.start()
            self.poll()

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
    _resume = Signal()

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
        self._resume.connect(self._worker.resume)

    def start(self) -> None:
        self._thread.start()

    def poll_now(self) -> None:
        self._poll_now.emit()

    def pause(self) -> None:
        """Stop polling, e.g. while a backup has the iPhone's attention."""
        self._stop.emit()

    def resume(self) -> None:
        self._resume.emit()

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


class Task(QThread):
    """Runs one function or coroutine off the GUI thread.

    ``work`` receives a ``progress(float)`` callback. If it returns an awaitable, the task
    runs it in its own event loop and can be cancelled with :meth:`cancel`.
    Signals: ``progress(float)``, ``succeeded(object)``, ``failed(object)`` (the exception),
    ``cancelled()``.
    """

    progress = Signal(object)  # A float percentage, or a richer progress object.
    succeeded = Signal(object)
    failed = Signal(object)
    cancelled = Signal()

    def __init__(self, work: Callable[[Callable[[float], None]], Any | Awaitable[Any]],
                 parent: QObject | None = None):
        super().__init__(parent)
        self._work = work
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task | None = None
        self._cancel_requested = False

    def cancel(self) -> None:
        self._cancel_requested = True
        loop, task = self._loop, self._task
        if loop is not None and task is not None:
            loop.call_soon_threadsafe(task.cancel)

    def run(self) -> None:  # worker thread
        try:
            result = self._work(self.progress.emit)
            if asyncio.iscoroutine(result):
                result = self._run_coroutine(result)
        except asyncio.CancelledError:
            log.info("Task cancelled")
            self.cancelled.emit()
        except BaseException as exc:  # noqa: BLE001 - reported to the UI
            if not isinstance(exc, Exception):
                raise
            self.failed.emit(exc)
        else:
            self.succeeded.emit(result)

    def _run_coroutine(self, coroutine) -> Any:
        loop = asyncio.new_event_loop()
        self._loop = loop
        try:
            self._task = loop.create_task(coroutine)
            if self._cancel_requested:
                self._task.cancel()
            return loop.run_until_complete(self._task)
        finally:
            self._loop = None
            loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()
