"""Toolkit tab: browse the Android phone's storage, copy files to the PC, add files (add-only)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QHBoxLayout,
    QProgressBar,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from phonebridge.backup.categories import format_size
from phonebridge.devices.android_files import SDCARD, PhoneEntry
from phonebridge.domain.guidance import Guidance, PhoneBridgeError
from phonebridge.services.android_files_service import AndroidFilesService
from phonebridge.services.device_info_service import PhoneRef
from phonebridge.services.iphone_files_service import FilesReport, Progress
from phonebridge.services.transfer_service import TransferInterrupted
from phonebridge.transfer.target import DeviceDisconnected
from phonebridge.ui import theme
from phonebridge.ui.theme import Tone
from phonebridge.ui.toolkit.iphone_files import report_guidance
from phonebridge.ui.widgets import GuidanceBanner, label, styled
from phonebridge.ui.workers import Task

log = logging.getLogger(__name__)

DISCONNECTED = Guidance(
    "The phone was disconnected",
    "Files already copied are safe. Plug it back in and do the same again: nothing is copied "
    "twice.",
)
READ_FAILED = Guidance("Couldn't read this folder",
                       "Check the phone is unlocked and click Refresh. Details are in the log "
                       "file.")


class AndroidFilesPanel(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, theme.SPACE_4, 0, 0)
        layout.setSpacing(theme.SPACE_3)
        layout.addWidget(label(
            "Browse the phone's storage, copy files to this PC, or add files from it. Nothing "
            "on the phone is replaced or deleted; a taken name gets a new one.",
            "body-muted", wrap=True))
        nav = QHBoxLayout()
        self.up_button = QPushButton("↑ Up")
        self.path_label = label("", "h2")
        self.show_hidden = QCheckBox("Show hidden files")
        nav.addWidget(self.up_button)
        nav.addWidget(self.path_label, 1)
        nav.addWidget(self.show_hidden)
        layout.addLayout(nav)
        self.files = QTreeWidget()
        self.files.setHeaderLabels(["Name", "Size", "Modified"])
        self.files.setRootIsDecorated(False)
        self.files.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.files.setAccessibleName("Files on the phone")
        self.files.setColumnWidth(0, 380)
        layout.addWidget(self.files, 1)
        buttons = QHBoxLayout()
        self.add_button = QPushButton("Add files from PC…")
        styled(self.add_button, "primary")
        self.copy_button = QPushButton("Copy selected to PC…")
        buttons.addWidget(self.add_button)
        buttons.addWidget(self.copy_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        self.progress.setAccessibleName("Progress")
        layout.addWidget(self.progress)
        self.status = label("", "body-muted", wrap=True)
        layout.addWidget(self.status)
        self.result = GuidanceBanner()
        layout.addWidget(self.result)

    def show_entries(self, folder: str, entries: list[PhoneEntry]) -> None:
        from datetime import datetime

        self.path_label.setText(folder.replace(SDCARD, "Phone storage", 1))
        self.up_button.setEnabled(folder.rstrip("/") != SDCARD)
        self.files.clear()
        for e in entries:
            when = datetime.fromtimestamp(e.mtime).strftime("%d %b %Y %H:%M") if e.mtime else ""
            item = QTreeWidgetItem([e.name + ("/" if e.is_dir else ""),
                                    "" if e.is_dir else format_size(e.size), when])
            item.setData(0, Qt.ItemDataRole.UserRole, e)
            self.files.addTopLevelItem(item)
        self.status.setText(f"{len(entries)} item{'s' if len(entries) != 1 else ''}")

    def selected(self) -> list[PhoneEntry]:
        return [i.data(0, Qt.ItemDataRole.UserRole) for i in self.files.selectedItems()]

    def set_busy(self, busy: bool, text: str = "") -> None:
        self.progress.setVisible(busy)
        if busy:
            self.progress.setValue(0)
        for w in (self.add_button, self.copy_button, self.up_button, self.files):
            w.setEnabled(not busy)
        if text:
            self.status.setText(text)

    def set_progress(self, progress: Progress) -> None:
        self.progress.setValue(int(progress.percent))
        if progress.current:
            self.status.setText(f"{progress.current}: {format_size(progress.done_bytes)} of "
                                f"{format_size(progress.total_bytes)}")


class AndroidFilesFlow(QObject):
    def __init__(self, panel: AndroidFilesPanel, service: AndroidFilesService,
                 choose_files: Callable[[], list[Path]],
                 choose_folder: Callable[[str], Path | None]):
        super().__init__(panel)
        self.panel = panel
        self.service = service
        self.choose_files = choose_files
        self.choose_folder = choose_folder
        self.serial: str | None = None
        self.folder = SDCARD
        self._task: Task | None = None
        panel.files.itemDoubleClicked.connect(self._open)
        panel.up_button.clicked.connect(self.up)
        panel.show_hidden.toggled.connect(lambda _on: self.refresh())
        panel.add_button.clicked.connect(self.add)
        panel.copy_button.clicked.connect(self.copy_to_pc)

    @property
    def busy(self) -> bool:
        return self._task is not None

    def _run(self, work, done, progress=None) -> None:
        task = Task(work, self)
        task.succeeded.connect(lambda r: (self._clear(), done(r)))
        task.failed.connect(lambda e: (self._clear(), self._failed(e)))
        if progress:
            task.progress.connect(progress)
        task.finished.connect(task.deleteLater)
        self._task = task
        task.start()

    def _clear(self) -> None:
        self._task = None
        self.panel.set_busy(False)

    def show_phone(self, phone: PhoneRef | None) -> None:
        new = phone.id if phone and phone.kind == "android" else None
        if new != self.serial:
            self.folder = SDCARD
        self.serial = new
        self.refresh()

    def refresh(self) -> None:
        if self.serial is None or self.busy:
            return
        serial, folder, service = self.serial, self.folder, self.service
        hidden = self.panel.show_hidden.isChecked()
        self.panel.set_busy(True, "Reading the folder…")
        self._run(lambda _p: service.list(serial, folder, hidden),
                  lambda entries: self.panel.show_entries(folder, entries))

    def _open(self, item: QTreeWidgetItem) -> None:
        entry: PhoneEntry = item.data(0, Qt.ItemDataRole.UserRole)
        if entry.is_dir and not self.busy:
            self.folder = entry.path
            self.refresh()

    def up(self) -> None:
        if self.folder.rstrip("/") != SDCARD and not self.busy:
            self.folder = self.folder.rstrip("/").rsplit("/", 1)[0] or SDCARD
            self.refresh()

    def add(self) -> None:
        if self.serial is None or self.busy:
            return
        files = self.choose_files()
        if not files:
            return
        serial, folder, service = self.serial, self.folder, self.service
        self.panel.result.show_guidance(None)
        self.panel.set_busy(True, "Adding files…")
        self._run(lambda progress: service.add(serial, folder, files, progress),
                  lambda report: self._reported(report, "add"), self.panel.set_progress)

    def copy_to_pc(self) -> None:
        entries = [e for e in self.panel.selected() if not e.is_dir]
        if self.serial is None or self.busy or not entries:
            if not entries:
                self.panel.status.setText("Select the files to copy first (folders can't be "
                                          "copied yet).")
            return
        destination = self.choose_folder("Choose where to copy the files on this PC")
        if destination is None:
            return
        serial, service = self.serial, self.service
        self.panel.set_busy(True, "Copying to this PC…")
        self._run(lambda progress: service.copy_to_pc(serial, entries, destination, progress),
                  lambda report: self._reported(report, "copy"), self.panel.set_progress)

    def _reported(self, report: FilesReport, verb: str) -> None:
        item, tone = report_guidance(report, verb)
        self.panel.result.show_guidance(item, tone)
        self.refresh()

    def _failed(self, exc: Exception) -> None:
        if isinstance(exc, (TransferInterrupted, DeviceDisconnected)):
            self.panel.result.show_guidance(DISCONNECTED, Tone.WARNING)
        elif isinstance(exc, PhoneBridgeError):
            self.panel.result.show_guidance(exc.guidance, Tone.WARNING)
        else:
            log.warning("Android files: %s", exc)
            self.panel.result.show_guidance(READ_FAILED, Tone.WARNING)

    def wait(self, ms: int = 10_000) -> None:
        if self._task is not None:
            self._task.wait(ms)
