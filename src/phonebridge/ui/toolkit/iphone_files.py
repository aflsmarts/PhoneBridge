"""Toolkit tab: add files from the PC to iPhone apps, and copy them back (add-only)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from phonebridge.backup.categories import format_size
from phonebridge.domain.guidance import Guidance
from phonebridge.services.device_info_service import PhoneRef
from phonebridge.services.iphone_files_service import (
    PHOTOS_NOTE,
    FilesInterrupted,
    FilesReport,
    IPhoneFilesService,
    Progress,
    RemoteEntry,
    SharingApp,
)
from phonebridge.ui import theme
from phonebridge.ui.theme import Tone
from phonebridge.ui.widgets import GuidanceBanner, label, styled
from phonebridge.ui.workers import Task

log = logging.getLogger(__name__)

NO_APPS = Guidance(
    "No apps on this iPhone take files from a PC",
    "Only apps that share files with a computer can receive files, such as VLC, Documents "
    "by Readdle, or Microsoft Word. Install one from the App Store, then click Refresh.",
)
DISCONNECTED = Guidance(
    "The iPhone was disconnected",
    "Files already added are safe. Plug the iPhone back in and add the same files again: "
    "an unfinished file carries on where it stopped.",
)
READ_FAILED = Guidance("Couldn't open this app's files",
                       "Unlock the iPhone and click Refresh. Details are in the log file.")


def report_guidance(report: FilesReport, verb: str) -> tuple[Guidance, Tone]:
    done = report.by("added") + report.by("copied")
    there, failed = report.by("already there"), report.by("failed")
    lines = []
    renamed = [r for r in done if r.reason.startswith("Renamed")]
    if renamed:
        lines.append("Renamed because the name was taken: "
                     + ", ".join(r.name for r in renamed[:5]))
    if there:
        lines.append(f"Already there, skipped: {', '.join(r.name for r in there[:5])}")
    lines += [f"Couldn't {verb} {r.local.name}: {r.reason}" for r in failed[:5]]
    title = f"{len(done)} file{'s' if len(done) != 1 else ''} {'added' if verb == 'add' else 'copied'}"
    return Guidance(title, "Nothing was replaced or deleted.", tuple(lines)), (
        Tone.WARNING if failed else Tone.SUCCESS)


class IPhoneFilesPanel(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, theme.SPACE_4, 0, 0)
        layout.setSpacing(theme.SPACE_3)
        layout.addWidget(label(
            "Add files to apps on the iPhone, or copy them to this PC. Files are only ever "
            "added: nothing on the iPhone is replaced or deleted.", "body-muted", wrap=True))
        split = QHBoxLayout()
        split.setSpacing(theme.SPACE_4)
        self.apps = QListWidget()
        self.apps.setAccessibleName("Apps that take files")
        self.apps.setMaximumWidth(240)
        split.addWidget(self.apps)
        right = QVBoxLayout()
        self.files = QTreeWidget()
        self.files.setHeaderLabels(["Name", "Size"])
        self.files.setRootIsDecorated(False)
        self.files.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.files.setAccessibleName("Files in this app")
        self.files.setColumnWidth(0, 360)
        right.addWidget(self.files, 1)
        buttons = QHBoxLayout()
        self.add_button = QPushButton("Add files from PC…")
        styled(self.add_button, "primary")
        self.copy_button = QPushButton("Copy selected to PC…")
        buttons.addWidget(self.add_button)
        buttons.addWidget(self.copy_button)
        buttons.addStretch(1)
        right.addLayout(buttons)
        split.addLayout(right, 1)
        layout.addLayout(split, 1)
        self.progress = QProgressBar()
        self.progress.setAccessibleName("Progress")
        self.progress.setVisible(False)
        layout.addWidget(self.progress)
        self.status = label("", "body-muted", wrap=True)
        layout.addWidget(self.status)
        self.result = GuidanceBanner()
        layout.addWidget(self.result)
        self.photos = GuidanceBanner()
        self.photos.show_guidance(PHOTOS_NOTE, Tone.INFO)
        layout.addWidget(self.photos)
        self.set_busy(False)

    @property
    def app(self) -> SharingApp | None:
        item = self.apps.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def show_apps(self, apps: list[SharingApp]) -> None:
        self.apps.blockSignals(True)
        self.apps.clear()
        for app in apps:
            item = QListWidgetItem(app.name)
            item.setData(Qt.ItemDataRole.UserRole, app)
            self.apps.addItem(item)
        self.apps.blockSignals(False)
        self.result.show_guidance(None if apps else NO_APPS, Tone.INFO)
        if apps:
            self.apps.setCurrentRow(0)
        else:
            self.files.clear()
        self.set_busy(False)

    def show_entries(self, entries: list[RemoteEntry]) -> None:
        self.files.clear()
        for entry in entries:
            item = QTreeWidgetItem([entry.name + ("/" if entry.is_dir else ""),
                                    "" if entry.is_dir else format_size(entry.size)])
            item.setData(0, Qt.ItemDataRole.UserRole, entry)
            if entry.is_dir:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsSelectable)
            self.files.addTopLevelItem(item)
        self.status.setText(f"{len(entries)} item{'s' if len(entries) != 1 else ''} in "
                            f"{self.app.name if self.app else 'this app'}" if entries else
                            "This app's folder is empty.")

    def selected_names(self) -> list[str]:
        return [i.data(0, Qt.ItemDataRole.UserRole).name for i in self.files.selectedItems()]

    def set_busy(self, busy: bool, text: str = "") -> None:
        self.progress.setVisible(busy)
        if busy:
            self.progress.setValue(0)
        has_app = self.apps.currentItem() is not None
        self.add_button.setEnabled(not busy and has_app)
        self.copy_button.setEnabled(not busy and has_app)
        self.apps.setEnabled(not busy)
        if text:
            self.status.setText(text)

    def set_progress(self, progress: Progress) -> None:
        self.progress.setValue(int(progress.percent))
        self.status.setText(f"{progress.current}: {format_size(progress.done_bytes)} of "
                            f"{format_size(progress.total_bytes)}")


class IPhoneFilesFlow(QObject):
    def __init__(self, panel: IPhoneFilesPanel, service: IPhoneFilesService,
                 choose_files: Callable[[], list[Path]],
                 choose_folder: Callable[[str], Path | None]):
        super().__init__(panel)
        self.panel = panel
        self.service = service
        self.choose_files = choose_files
        self.choose_folder = choose_folder
        self.udid: str | None = None
        self._task: Task | None = None
        panel.apps.currentItemChanged.connect(lambda *_a: self.load_entries())
        panel.add_button.clicked.connect(self.add)
        panel.copy_button.clicked.connect(self.copy_to_pc)

    @property
    def busy(self) -> bool:
        return self._task is not None

    def _run(self, work, done, failed, progress=None) -> None:
        task = Task(work, self)
        task.succeeded.connect(lambda r: (self._clear(), done(r)))
        task.failed.connect(lambda e: (self._clear(), failed(e)))
        if progress:
            task.progress.connect(progress)
        task.finished.connect(task.deleteLater)
        self._task = task
        task.start()

    def _clear(self) -> None:
        self._task = None
        self.panel.set_busy(False)

    def show_phone(self, phone: PhoneRef | None) -> None:
        self.udid = phone.id if phone and phone.kind == "iphone" else None
        self.refresh()

    def refresh(self) -> None:
        if self.udid is None or self.busy:
            return
        udid, service = self.udid, self.service
        self.panel.set_busy(True, "Looking for apps that take files…")
        self._run(lambda _p: service.apps(udid), self.panel.show_apps, self._failed)

    def load_entries(self) -> None:
        app, udid, service = self.panel.app, self.udid, self.service
        if app is None or udid is None or self.busy:
            return
        self.panel.set_busy(True, f"Opening {app.name}…")
        self._run(lambda _p: service.entries(udid, app), self.panel.show_entries, self._failed)

    def add(self) -> None:
        app, udid = self.panel.app, self.udid
        if app is None or udid is None or self.busy:
            return
        files = self.choose_files()
        if not files:
            return
        service = self.service
        self.panel.result.show_guidance(None)
        self.panel.set_busy(True, "Adding files…")
        self._run(lambda progress: service.add(udid, app, files, progress),
                  lambda report: self._reported(report, "add"), self._failed,
                  self.panel.set_progress)

    def copy_to_pc(self) -> None:
        app, udid = self.panel.app, self.udid
        names = self.panel.selected_names()
        if app is None or udid is None or self.busy or not names:
            if not names:
                self.panel.status.setText("Select the files to copy first.")
            return
        folder = self.choose_folder("Choose where to copy the files on this PC")
        if folder is None:
            return
        service = self.service
        self.panel.set_busy(True, "Copying to this PC…")
        self._run(lambda progress: service.copy_to_pc(udid, app, names, folder, progress),
                  lambda report: self._reported(report, "copy"), self._failed,
                  self.panel.set_progress)

    def _reported(self, report: FilesReport, verb: str) -> None:
        item, tone = report_guidance(report, verb)
        self.panel.result.show_guidance(item, tone)
        self.load_entries()

    def _failed(self, exc: Exception) -> None:
        if isinstance(exc, FilesInterrupted):
            self.panel.result.show_guidance(DISCONNECTED, Tone.WARNING)
            return
        log.warning("iPhone files: %s", exc)
        self.panel.result.show_guidance(READ_FAILED, Tone.WARNING)

    def wait(self, ms: int = 10_000) -> None:
        if self._task is not None:
            self._task.wait(ms)
