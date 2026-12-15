"""Toolkit tab: iPhone backups on this PC (browse without restoring), and backing up an
Android phone's photos and files to the PC."""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QProgressBar,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from phonebridge.backup.categories import Category, format_size
from phonebridge.backup.reader import BackupInfo, BackupPasswordRequired
from phonebridge.backup.session import OpenedBackup
from phonebridge.devices.adb import Adb
from phonebridge.domain import guidance
from phonebridge.domain.guidance import Guidance, PhoneBridgeError
from phonebridge.services.backups_service import (
    backup_android_media,
    export_category,
    find_iphone_backups,
)
from phonebridge.services.device_info_service import PhoneRef
from phonebridge.services.iphone_files_service import FilesReport, Progress
from phonebridge.transfer.target import DeviceDisconnected
from phonebridge.ui import theme
from phonebridge.ui.theme import Tone
from phonebridge.ui.toolkit.iphone_files import report_guidance
from phonebridge.ui.widgets import Card, GuidanceBanner, label, styled
from phonebridge.ui.workers import Task

log = logging.getLogger(__name__)

ANDROID_DISCONNECTED = Guidance(
    "The phone was disconnected",
    "Everything copied so far is on the PC. Plug the phone back in and click the button "
    "again: only what's missing is copied.")
NO_BACKUPS = Guidance(
    "No iPhone backups found",
    "Back up an iPhone with \"Move to a new phone\", or with Apple Devices or iTunes. Backups "
    "in another place can be added with \"Look in another folder\".")


class BackupsPanel(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, theme.SPACE_4, 0, 0)
        layout.setSpacing(theme.SPACE_4)

        self.android_card = Card("Back up this Android phone to the PC")
        self.android_card.content.addWidget(label(
            "Copies photos, videos, music, recordings, downloads and documents to a folder on "
            "this PC, in the same folders and with their dates. Running it again only copies "
            "what's new. Apps and their data aren't included (Android keeps them private).",
            "body", wrap=True))
        row = QHBoxLayout()
        self.android_button = QPushButton("Back up photos and files…")
        styled(self.android_button, "primary")
        row.addWidget(self.android_button)
        row.addStretch(1)
        self.android_card.content.addLayout(row)
        layout.addWidget(self.android_card)

        self.iphone_card = Card("iPhone backups on this PC")
        self.iphone_card.content.addWidget(label(
            "Look inside a backup and copy files out of it, without restoring it to a phone.",
            "body", wrap=True))
        self.backups = QTreeWidget()
        self.backups.setHeaderLabels(["iPhone", "iOS", "Backed up", "Encrypted", "Folder"])
        self.backups.setRootIsDecorated(False)
        self.backups.setAccessibleName("iPhone backups")
        self.backups.setColumnWidth(0, 200)
        self.backups.setMinimumHeight(120)
        self.iphone_card.content.addWidget(self.backups)
        row = QHBoxLayout()
        self.open_button = QPushButton("Open backup")
        self.look_button = QPushButton("Look in another folder…")
        styled(self.look_button, "link")
        row.addWidget(self.open_button)
        row.addWidget(self.look_button)
        row.addStretch(1)
        self.iphone_card.content.addLayout(row)
        self.categories = QTreeWidget()
        self.categories.setHeaderLabels(["What's inside", "Files", "Size"])
        self.categories.setRootIsDecorated(False)
        self.categories.setAccessibleName("What's inside the backup")
        self.categories.setColumnWidth(0, 260)
        self.categories.setVisible(False)
        self.iphone_card.content.addWidget(self.categories)
        self.export_button = QPushButton("Copy selected to PC…")
        self.export_button.setVisible(False)
        self.iphone_card.content.addWidget(self.export_button,
                                           alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.iphone_card)

        self.progress = QProgressBar()
        self.progress.setVisible(False)
        self.progress.setAccessibleName("Progress")
        layout.addWidget(self.progress)
        self.status = label("", "body-muted", wrap=True)
        layout.addWidget(self.status)
        self.result = GuidanceBanner()
        layout.addWidget(self.result)
        layout.addStretch(1)

    def show_backups(self, backups: list[BackupInfo]) -> None:
        self.backups.clear()
        for b in backups:
            when = b.last_backup.strftime("%d %b %Y %H:%M") if b.last_backup else ""
            item = QTreeWidgetItem([b.device_name or "iPhone", b.ios_version or "", when,
                                    "Yes" if b.encrypted else "No", str(b.folder)])
            item.setData(0, Qt.ItemDataRole.UserRole, b)
            self.backups.addTopLevelItem(item)
        if backups:
            self.backups.setCurrentItem(self.backups.topLevelItem(0))
        self.open_button.setEnabled(bool(backups))
        self.result.show_guidance(None if backups else NO_BACKUPS, Tone.INFO)

    def selected_backup(self) -> BackupInfo | None:
        item = self.backups.currentItem()
        return item.data(0, Qt.ItemDataRole.UserRole) if item else None

    def show_inside(self, opened: OpenedBackup | None) -> None:
        self.categories.clear()
        self.categories.setVisible(opened is not None)
        self.export_button.setVisible(opened is not None)
        if opened is None:
            return
        for category, stats in opened.stats.items():
            if stats.items == 0:
                continue
            item = QTreeWidgetItem([stats.spec.title, f"{stats.items:,}", format_size(stats.bytes)])
            item.setData(0, Qt.ItemDataRole.UserRole, category)
            self.categories.addTopLevelItem(item)
        name = opened.backup.info.device_name or "the iPhone"
        self.status.setText(f"Backup of {name} is open. Pick what to copy out.")

    def selected_category(self) -> Category | None:
        item = self.categories.currentItem()
        return item.data(0, Qt.ItemDataRole.UserRole) if item else None

    def set_busy(self, busy: bool, text: str = "") -> None:
        self.progress.setVisible(busy)
        if busy:
            self.progress.setValue(0)
            self.result.show_guidance(None)
        for w in (self.android_button, self.open_button, self.look_button, self.export_button):
            w.setEnabled(not busy)
        if text:
            self.status.setText(text)

    def set_progress(self, progress: Progress) -> None:
        self.progress.setValue(int(progress.percent))
        if progress.current:
            self.status.setText(f"{progress.current} ({format_size(progress.done_bytes)} of "
                                f"{format_size(progress.total_bytes)})")


class BackupsFlow(QObject):
    def __init__(self, panel: BackupsPanel, adb_provider: Callable[[], Adb | None],
                 roots: Callable[[], list[Path]], open_backup: Callable[[Path, str | None], OpenedBackup],
                 ask_password: Callable[[str | None], str | None],
                 choose_folder: Callable[[str], Path | None]):
        super().__init__(panel)
        self.panel = panel
        self.adb_provider = adb_provider
        self.roots = roots
        self.extra_roots: list[Path] = []
        self.open_backup = open_backup
        self.ask_password = ask_password
        self.choose_folder = choose_folder
        self.phone: PhoneRef | None = None
        self.opened: OpenedBackup | None = None
        self._task: Task | None = None
        panel.android_button.clicked.connect(self.backup_android)
        panel.open_button.clicked.connect(lambda: self.open_selected())
        panel.look_button.clicked.connect(self.look_elsewhere)
        panel.export_button.clicked.connect(self.export)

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
        self.phone = phone
        self.panel.android_card.setVisible(phone is not None and phone.kind == "android")
        self.refresh()

    def refresh(self) -> None:
        if self.busy:
            return
        self.panel.show_backups(find_iphone_backups(self.roots() + self.extra_roots))

    def look_elsewhere(self) -> None:
        folder = self.choose_folder("Choose a folder that has iPhone backups in it")
        if folder is not None:
            self.extra_roots += [folder, folder.parent]
            self.refresh()

    def open_selected(self, error: str | None = None) -> None:
        info = self.panel.selected_backup()
        if info is None or self.busy:
            return
        password = None
        if info.encrypted:
            password = self.ask_password(error)
            if password is None:
                return
        opener = self.open_backup
        self.panel.set_busy(True, "Opening the backup…")

        def failed(exc: Exception) -> None:
            if isinstance(exc, PhoneBridgeError) and exc.guidance is guidance.WRONG_BACKUP_PASSWORD:
                self.open_selected(exc.guidance.title)
            elif isinstance(exc, BackupPasswordRequired):
                self.open_selected(None)
            else:
                log.warning("Couldn't open backup: %s", exc)
                self.panel.result.show_guidance(
                    exc.guidance if isinstance(exc, PhoneBridgeError) else guidance.BACKUP_FAILED,
                    Tone.WARNING)

        # The password lives only in this one task.
        self._run(lambda _p, pw=password: opener(info.folder, pw), self._opened, failed)

    def _opened(self, opened: OpenedBackup) -> None:
        self.close_backup()
        self.opened = opened
        self.panel.show_inside(opened)

    def export(self) -> None:
        category, opened = self.panel.selected_category(), self.opened
        if category is None or opened is None or self.busy:
            if category is None:
                self.panel.status.setText("Pick what to copy out first.")
            return
        folder = self.choose_folder("Choose where to copy the files on this PC")
        if folder is None:
            return
        self.panel.set_busy(True, "Copying out of the backup…")
        self._run(lambda progress: export_category(opened, category, folder, progress),
                  lambda report: self._reported(report), self._failed, self.panel.set_progress)

    def backup_android(self) -> None:
        phone = self.phone
        adb = self.adb_provider()
        if phone is None or phone.kind != "android" or adb is None or self.busy:
            return
        folder = self.choose_folder("Choose where to back up the phone's photos and files")
        if folder is None:
            return
        destination = folder / f"{phone.label} backup"
        self.panel.set_busy(True, "Backing up the phone…")
        self._run(lambda progress: backup_android_media(adb, phone.id, destination, progress),
                  lambda report: self._reported(report, destination), self._failed,
                  self.panel.set_progress)

    def _reported(self, report: FilesReport, where: Path | None = None) -> None:
        item, tone = report_guidance(report, "copy")
        if where is not None:
            item = Guidance(item.title, f"Saved in {where}. Nothing on the phone changed.",
                            item.steps)
        self.panel.result.show_guidance(item, tone)

    def _failed(self, exc: Exception) -> None:
        if isinstance(exc, DeviceDisconnected):
            self.panel.result.show_guidance(ANDROID_DISCONNECTED, Tone.WARNING)
            return
        log.warning("Backups: %s", exc)
        self.panel.result.show_guidance(
            exc.guidance if isinstance(exc, PhoneBridgeError) else Guidance(
                "That didn't finish", "Details are in the log file."), Tone.WARNING)

    def close_backup(self) -> None:
        if self.opened is not None:
            self.opened.close()
            self.opened = None

    def wait(self, ms: int = 10_000) -> None:
        if self._task is not None:
            self._task.wait(ms)
