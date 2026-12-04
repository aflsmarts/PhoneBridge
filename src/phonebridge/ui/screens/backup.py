"""Step 2: make (or resume) a local iPhone backup, unlock it, and show what's inside."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QProgressBar,
    QPushButton,
    QWidget,
)

from phonebridge.backup.reader import (
    BackupInfo,
    BackupPasswordRequired,
    NotABackupError,
    read_backup_info,
)
from phonebridge.backup.session import OpenedBackup, open_and_inventory
from phonebridge.domain import guidance
from phonebridge.domain.devices import IPhoneInfo
from phonebridge.domain.guidance import Guidance, PhoneBridgeError
from phonebridge.services.backup_service import (
    BackupInterrupted,
    BackupPlan,
    BackupService,
    BackupState,
)
from phonebridge.ui import theme
from phonebridge.ui.backup_presenter import (
    InventoryRow,
    backup_summary,
    inventory_rows,
    plan_details,
    plan_warning,
    start_label,
)
from phonebridge.ui.screens.base import Screen
from phonebridge.ui.theme import Tone
from phonebridge.ui.widgets import Card, GuidanceBanner, clear_layout, divider, label, styled
from phonebridge.ui.workers import Task

log = logging.getLogger(__name__)


class BackupStage(Enum):
    PREPARING = "preparing"
    READY = "ready"
    RUNNING = "running"
    OPENING = "opening"
    DONE = "done"
    FAILED = "failed"


# --- View -------------------------------------------------------------------------------


class BackupScreen(Screen):
    back_clicked = Signal()
    start_clicked = Signal()
    cancel_clicked = Signal()
    continue_clicked = Signal()
    change_folder_clicked = Signal()
    use_existing_clicked = Signal()
    use_previous_clicked = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(
            "Back up your iPhone",
            "PhoneBridge first makes a private backup of your iPhone on this PC, then reads "
            "your photos, contacts and more from it. Your iPhone isn't changed.",
            parent,
        )
        # Details
        self.details_card = Card("Backup details")
        self._details = QGridLayout()
        self._details.setHorizontalSpacing(theme.SPACE_4)
        self._details.setVerticalSpacing(theme.SPACE_2)
        self._details.setColumnStretch(1, 1)
        self.details_card.content.addLayout(self._details)
        links = QHBoxLayout()
        links.setSpacing(theme.SPACE_6)
        self.use_previous = QPushButton("Use the earlier backup as it is")
        styled(self.use_previous, "link")
        self.use_previous.clicked.connect(self.use_previous_clicked)
        self.use_previous.setVisible(False)
        links.addWidget(self.use_previous)
        self.change_folder = QPushButton("Change folder…")
        styled(self.change_folder, "link")
        self.change_folder.clicked.connect(self.change_folder_clicked)
        self.use_existing = QPushButton("Use a backup I already have…")
        styled(self.use_existing, "link")
        self.use_existing.clicked.connect(self.use_existing_clicked)
        links.addWidget(self.change_folder)
        links.addWidget(self.use_existing)
        links.addStretch(1)
        self.details_card.content.addLayout(links)
        self.body.addWidget(self.details_card)
        self.body.addSpacing(theme.SPACE_3)

        self.banner = GuidanceBanner()
        self.body.addWidget(self.banner)

        # Progress
        self.progress_card = Card("Backing up")
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setAccessibleName("Backup progress")
        self.progress_label = label("", "body-muted")
        self.progress_card.content.addWidget(self.progress)
        self.progress_card.content.addWidget(self.progress_label)
        self.progress_card.content.addWidget(label(
            "Keep your iPhone unlocked and plugged in. It may ask for its passcode to allow "
            "the backup. If the cable comes out, PhoneBridge carries on from where it stopped.",
            "caption", wrap=True,
        ))
        self.progress_card.setVisible(False)
        self.body.addWidget(self.progress_card)

        # Results
        self.results_card = Card("What's in your backup")
        self.results_summary = label("", "body-muted", wrap=True)
        self.results_card.content.addWidget(self.results_summary)
        self.results_card.content.addWidget(divider())
        self._results = QGridLayout()
        self._results.setHorizontalSpacing(theme.SPACE_6)
        self._results.setVerticalSpacing(theme.SPACE_1)
        self._results.setColumnStretch(1, 1)
        self.results_card.content.addLayout(self._results)
        self.results_card.setVisible(False)
        self.body.addWidget(self.results_card)
        self.finish_body()

        self.back_button = self.add_footer_button("Back")
        self.back_button.clicked.connect(self.back_clicked)
        self.cancel_button = self.add_footer_button("Cancel backup")
        self.cancel_button.clicked.connect(self.cancel_clicked)
        self.start_button = self.add_footer_button("Start backup", primary=True)
        self.start_button.clicked.connect(self.start_clicked)
        self.continue_button = self.add_footer_button("Continue", primary=True)
        self.continue_button.clicked.connect(self.continue_clicked)
        self.set_stage(BackupStage.PREPARING)

    # Rendering --------------------------------------------------------------------------

    def set_for_new_iphone(self, new_iphone: bool) -> None:
        """iPhone to iPhone: the backup is the safety copy that gets restored or kept."""
        self.title_label.setText("Back up the old iPhone" if new_iphone else "Back up your iPhone")
        self.subtitle_label.setText(
            "PhoneBridge first makes a full backup of the old iPhone on this PC. It's a safety "
            "copy while you move, and it can be restored onto the new iPhone. The old iPhone "
            "isn't changed." if new_iphone else
            "PhoneBridge first makes a private backup of your iPhone on this PC, then reads "
            "your photos, contacts and more from it. Your iPhone isn't changed.")

    def set_stage(self, stage: BackupStage) -> None:
        self.stage = stage
        busy = stage in (BackupStage.PREPARING, BackupStage.RUNNING, BackupStage.OPENING)
        self.back_button.setEnabled(not busy)
        self.cancel_button.setVisible(stage is BackupStage.RUNNING)
        self.start_button.setVisible(stage in (BackupStage.READY, BackupStage.FAILED))
        self.continue_button.setVisible(stage is BackupStage.DONE)
        self.change_folder.setEnabled(stage in (BackupStage.READY, BackupStage.FAILED))
        self.use_existing.setEnabled(stage in (BackupStage.READY, BackupStage.FAILED))
        self.use_previous.setEnabled(stage in (BackupStage.READY, BackupStage.FAILED))
        self.progress_card.setVisible(stage is BackupStage.RUNNING)
        self.footer_text.setText({
            BackupStage.PREPARING: "Checking your iPhone…",
            BackupStage.READY: "Ready when you are.",
            BackupStage.RUNNING: "Backing up. This can take a while for a full iPhone.",
            BackupStage.OPENING: "Reading the backup…",
            BackupStage.DONE: "Backup ready.",
            BackupStage.FAILED: "The backup needs attention.",
        }[stage])

    def show_details(self, rows: list[tuple[str, str]]) -> None:
        clear_layout(self._details)
        for row, (key, value) in enumerate(rows):
            self._details.addWidget(label(key, "key"), row, 0, Qt.AlignmentFlag.AlignTop)
            self._details.addWidget(label(value, "value", wrap=True), row, 1)

    def show_guidance(self, item: Guidance | None, tone: Tone = Tone.WARNING) -> None:
        self.banner.show_guidance(item, tone)

    def set_progress(self, percent: float) -> None:
        value = max(0.0, min(100.0, percent))
        self.progress.setValue(int(value * 10))
        self.progress_label.setText(f"{value:.0f}% done")

    def show_results(self, summary: str, rows: list[InventoryRow]) -> None:
        self.results_summary.setText(summary)
        clear_layout(self._results)
        for i, row in enumerate(rows):
            title = label(row.title, "row-title" if row.available else "row-unavailable")
            self._results.addWidget(title, i * 2, 0, Qt.AlignmentFlag.AlignTop)
            self._results.addWidget(label(row.summary, "value" if row.available else "caption"),
                                    i * 2, 1)
            if row.note:
                note = label(row.note, "caption", wrap=True)
                note.setContentsMargins(0, 0, 0, theme.SPACE_2)
                self._results.addWidget(note, i * 2 + 1, 0, 1, 2)
        self.results_card.setVisible(True)

    def hide_results(self) -> None:
        self.results_card.setVisible(False)


# --- Flow -------------------------------------------------------------------------------


@dataclass
class BackupFlowHooks:
    """Things the flow needs from the outside world; replaced by fakes in tests."""

    ask_password: Callable[[str | None], str | None]
    choose_folder: Callable[[str], Path | None]
    confirm: Callable[[str, str], bool]
    set_device_polling: Callable[[bool], None]
    open_backup: Callable[[Path, str | None], OpenedBackup] = open_and_inventory


class BackupFlow(QObject):
    """Drives the backup screen. Owns the background tasks and the opened backup."""

    finished = Signal(object)  # OpenedBackup

    def __init__(self, screen: BackupScreen, service: BackupService, hooks: BackupFlowHooks):
        super().__init__(screen)
        self.screen = screen
        self.service = service
        self.hooks = hooks
        self.iphone: IPhoneInfo | None = None
        self.plan: BackupPlan | None = None
        self.root: Path | None = None
        self.opened: OpenedBackup | None = None
        self._task: Task | None = None
        self._pending_info: BackupInfo | None = None  # Waiting for a password.
        screen.start_clicked.connect(self.start_backup)
        screen.cancel_clicked.connect(self.cancel_backup)
        screen.change_folder_clicked.connect(self.change_folder)
        screen.use_existing_clicked.connect(self.use_existing)
        screen.use_previous_clicked.connect(self.use_previous)
        screen.continue_clicked.connect(lambda: self.finished.emit(self.opened))

    # Helpers ----------------------------------------------------------------------------

    def _run(self, work, on_success, on_failure, on_progress=None, on_cancel=None) -> Task:
        task = Task(work, self)
        task.succeeded.connect(on_success)
        task.failed.connect(on_failure)
        if on_progress:
            task.progress.connect(on_progress)
        if on_cancel:
            task.cancelled.connect(on_cancel)
        task.finished.connect(lambda: self._forget(task))
        self._task = task
        task.start()
        return task

    def _forget(self, task: Task) -> None:
        if self._task is task:
            self._task = None
        task.deleteLater()

    def wait(self, ms: int = 30_000) -> None:
        if self._task is not None:
            self._task.wait(ms)

    # Steps ------------------------------------------------------------------------------

    def begin(self, iphone: IPhoneInfo) -> None:
        """Called when the user arrives on this screen with a trusted iPhone."""
        self.iphone = iphone
        self.screen.hide_results()
        self.screen.show_guidance(None)
        self._prepare()

    def _prepare(self) -> None:
        assert self.iphone is not None
        self.screen.set_stage(BackupStage.PREPARING)
        udid, root = self.iphone.udid, self.root
        self._run(lambda _p: self.service.plan(udid, root), self._on_plan, self._on_error)

    def _on_plan(self, plan: BackupPlan) -> None:
        self.plan = plan
        self.screen.show_details(plan_details(plan, self.iphone.name if self.iphone else None))
        self.screen.start_button.setText(start_label(plan))
        self.screen.use_previous.setVisible(plan.previous is BackupState.COMPLETE)
        self.screen.show_guidance(plan_warning(plan))
        self.screen.set_stage(BackupStage.READY)

    def start_backup(self) -> None:
        if self._pending_info is not None:  # The button reads "Enter backup password".
            info, self._pending_info = self._pending_info, None
            self.open(info)
            return
        plan = self.plan
        if plan is None:
            return
        if not plan.enough_space and not self.hooks.confirm(
            "Start anyway?",
            "Your PC may not have enough free space. If it runs out, the backup stops and "
            "you can free up space and resume.",
        ):
            return
        self.screen.show_guidance(None)
        self.screen.set_progress(0)
        self.screen.set_stage(BackupStage.RUNNING)
        self.hooks.set_device_polling(False)
        self._run(
            lambda progress: self.service.run(plan, progress),
            self._on_backup_done,
            self._on_backup_failed,
            on_progress=self.screen.set_progress,
            on_cancel=self._on_backup_cancelled,
        )

    def cancel_backup(self) -> None:
        if self._task is not None and self.screen.stage is BackupStage.RUNNING:
            log.info("User cancelled the backup")
            self.screen.footer_text.setText("Stopping safely…")
            self.screen.cancel_button.setEnabled(False)
            self._task.cancel()

    def _on_backup_cancelled(self) -> None:
        self.hooks.set_device_polling(True)
        self.screen.cancel_button.setEnabled(True)
        self._prepare()  # Re-plan: the next start resumes.

    def _on_backup_failed(self, exc: Exception) -> None:
        self.hooks.set_device_polling(True)
        if isinstance(exc, BackupInterrupted) and self.plan is not None:
            self.plan = replace(self.plan, resume=True, previous=BackupState.IN_PROGRESS)
            self.screen.start_button.setText("Resume backup")
        self._on_error(exc)

    def _on_error(self, exc: Exception) -> None:
        if isinstance(exc, PhoneBridgeError):
            item = exc.guidance
        else:
            log.error("Unexpected error: %s", exc, exc_info=exc)
            item = guidance.BACKUP_FAILED
        self.screen.show_guidance(item, Tone.DANGER)
        self.screen.set_stage(BackupStage.FAILED)

    def _on_backup_done(self, info: BackupInfo) -> None:
        self.hooks.set_device_polling(True)
        self.open(info)

    def open(self, info: BackupInfo, error: str | None = None) -> None:
        password = None
        if info.encrypted:
            password = self.hooks.ask_password(error)
            if password is None:
                self.screen.show_guidance(guidance.BACKUP_PASSWORD_NEEDED, Tone.INFO)
                self.screen.set_stage(BackupStage.FAILED)
                self.screen.start_button.setText("Enter backup password")
                self._pending_info = info
                return
        self.screen.set_stage(BackupStage.OPENING)
        folder = info.folder

        def on_failure(exc: Exception) -> None:
            if isinstance(exc, PhoneBridgeError) and exc.guidance is guidance.WRONG_BACKUP_PASSWORD:
                log.info("Wrong backup password entered")
                self.open(info, error=exc.guidance.title)
            elif isinstance(exc, BackupPasswordRequired):
                self.open(info, error=None)
            else:
                self._on_error(exc)

        # The password is bound into this one task only; nothing else keeps a reference.
        opener = self.hooks.open_backup
        self._run(lambda _p, pw=password: opener(folder, pw), self._on_opened, on_failure)

    def _on_opened(self, opened: OpenedBackup) -> None:
        if self.opened is not None:
            self.opened.backup.close()
        self.opened = opened
        self.screen.show_guidance(None)
        self.screen.show_results(backup_summary(opened.backup.info), inventory_rows(opened.stats))
        self.screen.set_stage(BackupStage.DONE)

    def change_folder(self) -> None:
        folder = self.hooks.choose_folder("Choose where to save the backup")
        if folder is not None:
            self.root = folder
            self._prepare()

    def use_previous(self) -> None:
        if self.iphone is None:
            return
        info = self.service.existing_backup(self.iphone.udid, self.root)
        if info is not None:
            self.open(info)

    def use_existing(self) -> None:
        folder = self.hooks.choose_folder("Choose an existing iPhone backup folder")
        if folder is None:
            return
        try:
            info = read_backup_info(folder)
        except NotABackupError:
            self.screen.show_guidance(guidance.NOT_A_BACKUP, Tone.WARNING)
            return
        self.open(info)

    def release_backup(self) -> None:
        """Close the opened backup (before its folder is deleted)."""
        if self.opened is not None:
            self.opened.backup.close()
            self.opened = None
        self.screen.hide_results()

    def close(self) -> None:
        if self._task is not None and self._task.isRunning():
            self._task.cancel()
            self._task.wait(10_000)
        if self.opened is not None:
            self.opened.backup.close()
            self.opened = None
