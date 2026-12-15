"""Drives the iPhone to iPhone set-up screen (Quick Start guide, or restoring the PC backup)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal

from phonebridge.backup.reader import BackupInfo
from phonebridge.domain import guidance
from phonebridge.domain.devices import IPhoneInfo
from phonebridge.domain.guidance import PhoneBridgeError
from phonebridge.services.device_monitor import DeviceSnapshot
from phonebridge.services.restore_service import (
    RestoreInterrupted,
    RestoreService,
    WrongRestorePassword,
)
from phonebridge.ui.iphone_move_presenter import backup_line, confirm_text, restore_model
from phonebridge.ui.screens.iphone_move import IPhoneMoveScreen
from phonebridge.ui.theme import Tone
from phonebridge.ui.workers import Task

log = logging.getLogger(__name__)


@dataclass
class IPhoneMoveHooks:
    confirm: Callable[[str, str], bool]
    ask_password: Callable[[str | None], str | None]
    set_device_polling: Callable[[bool], None]
    delete_backup: Callable[[BackupInfo], None]


class IPhoneMoveFlow(QObject):
    back = Signal()
    finished = Signal()
    check_again = Signal()

    def __init__(self, screen: IPhoneMoveScreen, service: RestoreService, hooks: IPhoneMoveHooks):
        super().__init__(screen)
        self.screen = screen
        self.service = service
        self.hooks = hooks
        self.backup: BackupInfo | None = None
        self.old_udid: str | None = None
        self.new: IPhoneInfo | None = None
        self.restored = False
        self._task: Task | None = None
        screen.restore_clicked.connect(self.restore)
        screen.check_again_clicked.connect(self.check_again)
        screen.back_clicked.connect(self.back)
        screen.finish_clicked.connect(self.finished)
        screen.delete_backup_clicked.connect(self.delete_backup)

    @property
    def busy(self) -> bool:
        return self._task is not None

    def begin(self, backup: BackupInfo, old_udid: str, snapshot: DeviceSnapshot | None) -> None:
        self.backup, self.old_udid, self.restored = backup, old_udid, False
        self.screen.show_backup(backup_line(backup))
        self.screen.show_result(None, Tone.INFO)
        self.screen.delete_button.setVisible(True)
        self.update(snapshot)

    def update(self, snapshot: DeviceSnapshot | None) -> None:
        """Called on every device poll: the new iPhone is whichever iPhone isn't the old one."""
        if self.backup is None or self.busy:
            return
        others = [p for p in (snapshot.iphone_result.devices if snapshot else ())
                  if p.udid != self.old_udid]
        self.new = others[0] if len(others) == 1 else None
        self.screen.render(restore_model(self.backup, self.new))

    def restore(self) -> None:
        backup, new = self.backup, self.new
        if backup is None or new is None or self.busy:
            return
        if not restore_model(backup, new).can_restore:
            return
        title, text = confirm_text(backup, new)
        if not self.hooks.confirm(title, text):
            log.info("User didn't confirm the restore")
            return
        self._start(backup, new, None)

    def _start(self, backup: BackupInfo, new: IPhoneInfo, error: str | None) -> None:
        password = None
        if backup.encrypted:
            password = self.hooks.ask_password(error)
            if password is None:
                return
        self.screen.set_busy(True)
        self.hooks.set_device_polling(False)
        service = self.service
        task = Task(lambda progress, pw=password: service.run(
            backup, new, pw, progress, user_confirmed=True), self)
        task.progress.connect(self.screen.set_progress)
        task.succeeded.connect(lambda _r: self._done(None))
        task.failed.connect(lambda exc: self._done(exc, backup, new))
        task.finished.connect(task.deleteLater)
        self._task = task
        task.start()

    def _done(self, exc: Exception | None, backup: BackupInfo | None = None,
              new: IPhoneInfo | None = None) -> None:
        self._task = None
        self.hooks.set_device_polling(True)
        self.screen.set_busy(False)
        if exc is None:
            self.restored = True
            self.screen.show_result(guidance.RESTORE_DONE, Tone.SUCCESS)
            self.screen.restore_button.setText("Restore again")
            return
        if isinstance(exc, WrongRestorePassword) and backup is not None and new is not None:
            self._start(backup, new, exc.guidance.title)
            return
        item = exc.guidance if isinstance(exc, PhoneBridgeError) else guidance.RESTORE_FAILED
        if not isinstance(exc, PhoneBridgeError):
            log.error("Unexpected restore error: %s", exc, exc_info=exc)
        if isinstance(exc, RestoreInterrupted):
            self.screen.restore_button.setText("Restore again")
        self.screen.show_result(item, Tone.DANGER)

    def delete_backup(self) -> None:
        if self.backup is None or self.busy:
            return
        if not self.hooks.confirm(
                "Delete the backup from this PC?",
                "This deletes only the copy on this PC. Nothing on either iPhone changes. "
                "Keep it until the new iPhone is set up and you've checked your photos and "
                "messages are there."):
            return
        self.hooks.delete_backup(self.backup)
        self.screen.backup_deleted()

    def wait(self, ms: int = 30_000) -> None:
        if self._task is not None:
            self._task.wait(ms)

    def close(self) -> None:
        # A restore can't be safely stopped half-way from the PC; wait for it.
        self.wait(60_000)
