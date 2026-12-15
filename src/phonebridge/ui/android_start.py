"""Android to Android, step 2: read what's on the old phone (off the GUI thread)."""

from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtCore import QObject, Signal

from phonebridge.devices.adb import Adb
from phonebridge.devices.android_source import AndroidSource
from phonebridge.domain import guidance
from phonebridge.domain.devices import AndroidInfo
from phonebridge.transfer.android_plan import AndroidSession, scan
from phonebridge.transfer.target import DeviceDisconnected
from phonebridge.ui.workers import Task

log = logging.getLogger(__name__)


class AndroidStart(QObject):
    """Scans the old phone, then hands an :class:`AndroidSession` to the transfer flow."""

    ready = Signal(object, object)  # (AndroidSession, new phone AndroidInfo)
    failed = Signal(object)  # Guidance

    def __init__(self, adb_provider: Callable[[], Adb | None], parent: QObject | None = None):
        super().__init__(parent)
        self._adb_provider = adb_provider
        self._task: Task | None = None

    @property
    def busy(self) -> bool:
        return self._task is not None and self._task.isRunning()

    def start(self, old: AndroidInfo, new: AndroidInfo) -> None:
        if self.busy:
            return
        adb = self._adb_provider()
        if adb is None:
            self.failed.emit(guidance.ADB_MISSING)
            return
        log.info("Reading the old phone (%s)", old.display_model)

        def work(_progress):
            source = AndroidSource(adb, old.serial)
            return AndroidSession(source, old, scan(source))

        task = Task(work, self)
        task.succeeded.connect(lambda session: self.ready.emit(session, new))
        task.failed.connect(self._on_failed)
        task.finished.connect(task.deleteLater)
        self._task = task
        task.start()

    def _on_failed(self, exc: Exception) -> None:
        if isinstance(exc, DeviceDisconnected):
            self.failed.emit(guidance.ANDROID_NOT_FOUND)
        else:
            log.error("Couldn't read the old phone: %s", exc, exc_info=exc)
            self.failed.emit(guidance.TRANSFER_FAILED)

    def wait(self) -> None:
        if self._task is not None:
            self._task.wait()
