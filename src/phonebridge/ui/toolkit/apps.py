"""Toolkit tab: the apps installed on the picked phone (read-only), with a CSV export."""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from phonebridge.backup.categories import format_size
from phonebridge.devices.app_list import AppInfo
from phonebridge.domain.guidance import Guidance, PhoneBridgeError
from phonebridge.services.android_apps_service import AndroidAppsService
from phonebridge.services.app_list_service import AppListService, matches, save_csv
from phonebridge.services.device_info_service import PhoneRef
from phonebridge.ui import theme
from phonebridge.ui.theme import Tone
from phonebridge.ui.widgets import GuidanceBanner, label
from phonebridge.ui.workers import Task

log = logging.getLogger(__name__)

READ_FAILED = Guidance("Couldn't list the apps", "Unlock the phone and click Refresh.")


class AppsPanel(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, theme.SPACE_4, 0, 0)
        layout.setSpacing(theme.SPACE_3)
        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search by name or ID")
        self.search.setAccessibleName("Search apps")
        self.system = QCheckBox("Include system apps")
        self.export_button = QPushButton("Save list as CSV…")
        top.addWidget(self.search, 1)
        top.addWidget(self.system)
        top.addWidget(self.export_button)
        layout.addLayout(top)
        self.table = QTreeWidget()
        self.table.setHeaderLabels(["Name", "ID", "Version", "Size"])
        self.table.setRootIsDecorated(False)
        self.table.setSortingEnabled(True)
        self.table.setColumnWidth(0, 220)
        self.table.setColumnWidth(1, 300)
        self.table.setAccessibleName("Installed apps")
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        layout.addWidget(self.table, 1)
        actions = QHBoxLayout()
        self.backup_button = QPushButton("Back up selected apps (APK)\u2026")
        self.install_button = QPushButton("Install an app from an APK\u2026")
        actions.addWidget(self.backup_button)
        actions.addWidget(self.install_button)
        actions.addStretch(1)
        layout.addLayout(actions)
        self.apk_note = label("APK backups hold the app only, not its data. Installing never "
                              "replaces an app that's already on the phone.", "caption", wrap=True)
        layout.addWidget(self.apk_note)
        self.status = label("", "body-muted", wrap=True)
        layout.addWidget(self.status)
        self.error = GuidanceBanner()
        layout.addWidget(self.error)
        self.apps: list[AppInfo] = []
        self.search.textChanged.connect(lambda _t: self._fill())

    def show_apps(self, apps: list[AppInfo], kind: str) -> None:
        self.apps = apps
        android = kind == "android"
        for w in (self.system, self.backup_button, self.install_button, self.apk_note):
            w.setVisible(android)
        self.error.show_guidance(None)
        self._fill()

    def visible_apps(self) -> list[AppInfo]:
        return [a for a in self.apps if matches(a, self.search.text())]

    def _fill(self) -> None:
        self.table.clear()
        shown = self.visible_apps()
        for a in shown:
            item = QTreeWidgetItem([a.name + (" (system)" if a.system else ""), a.id,
                                    a.version or "", format_size(a.size_bytes)
                                    if a.size_bytes else ""])
            item.setData(0, Qt.ItemDataRole.UserRole, a)
            self.table.addTopLevelItem(item)
        self.status.setText(f"{len(shown)} of {len(self.apps)} apps. This list is read-only.")

    def selected_apps(self) -> list[AppInfo]:
        return [i.data(0, Qt.ItemDataRole.UserRole) for i in self.table.selectedItems()]


class AppsFlow(QObject):
    def __init__(self, panel: AppsPanel, service: AppListService,
                 choose_save_path: Callable[[str], Path | None],
                 android_apps: AndroidAppsService | None = None,
                 choose_folder: Callable[[str], Path | None] = lambda _t: None,
                 choose_apks: Callable[[], list[Path]] = list,
                 confirm: Callable[[str, str], bool] = lambda _t, _m: False):
        super().__init__(panel)
        self.panel = panel
        self.service = service
        self.choose_save_path = choose_save_path
        self.android_apps = android_apps
        self.choose_folder = choose_folder
        self.choose_apks = choose_apks
        self.confirm = confirm
        panel.backup_button.clicked.connect(self.backup_apks)
        panel.install_button.clicked.connect(self.install)
        self.phone: PhoneRef | None = None
        self._task: Task | None = None
        panel.system.toggled.connect(lambda _on: self.refresh())
        panel.export_button.clicked.connect(self.export)

    def show_phone(self, phone: PhoneRef | None) -> None:
        self.phone = phone
        self.refresh()

    def refresh(self) -> None:
        phone = self.phone
        if phone is None or self._task is not None:
            return
        include_system = self.panel.system.isChecked()
        self.panel.status.setText("Reading the app list…")
        task = Task(lambda _p: self.service.list(phone, include_system), self)
        task.succeeded.connect(lambda apps: self._done(phone, apps, None))
        task.failed.connect(lambda exc: self._done(phone, None, exc))
        task.finished.connect(task.deleteLater)
        self._task = task
        task.start()

    def _done(self, phone, apps, exc) -> None:
        self._task = None
        if phone != self.phone:
            self.refresh()
            return
        if apps is not None:
            self.panel.show_apps(apps, phone.kind)
            return
        item = exc.guidance if isinstance(exc, PhoneBridgeError) else READ_FAILED
        log.warning("App list failed: %s", exc)
        self.panel.error.show_guidance(item, Tone.WARNING)

    def _side_task(self, work, done) -> None:
        task = Task(work, self)
        task.succeeded.connect(lambda r: (self._side_done(), done(r)))
        task.failed.connect(lambda e: (self._side_done(), self._side_failed(e)))
        task.finished.connect(task.deleteLater)
        self._task = task
        self.panel.backup_button.setEnabled(False)
        self.panel.install_button.setEnabled(False)
        task.start()

    def _side_done(self) -> None:
        self._task = None
        self.panel.backup_button.setEnabled(True)
        self.panel.install_button.setEnabled(True)

    def _side_failed(self, exc: Exception) -> None:
        log.warning("APK action failed: %s", exc)
        item = exc.guidance if isinstance(exc, PhoneBridgeError) else Guidance(
            "That didn't finish", "Check the phone is still plugged in and unlocked.")
        self.panel.error.show_guidance(item, Tone.WARNING)

    def backup_apks(self) -> None:
        apps, phone = self.panel.selected_apps(), self.phone
        if not apps or phone is None or self.android_apps is None or self._task is not None:
            if not apps:
                self.panel.status.setText("Select the apps to back up first.")
            return
        folder = self.choose_folder("Choose where to save the APK files")
        if folder is None:
            return
        service = self.android_apps
        self.panel.status.setText(f"Backing up {len(apps)} app(s)\u2026")
        self._side_task(lambda _p: service.backup_apks(phone.id, apps, folder, lambda _x: None),
                        lambda report: self.panel.status.setText(
                            f"Saved {len(report.by('copied'))} app(s) to {folder}"
                            + (f"; {len(report.by('already there'))} were already there"
                               if report.by("already there") else "")
                            + (f"; {len(report.by('failed'))} couldn't be saved"
                               if report.by("failed") else "") + "."))

    def install(self) -> None:
        phone = self.phone
        if phone is None or self.android_apps is None or self._task is not None:
            return
        apks = self.choose_apks()
        if not apks:
            return
        names = ", ".join(a.name for a in apks)
        if not self.confirm("Install this app?",
                            f"Install {names} on {phone.label}? If the app is already on the "
                            "phone, it's left as it is (nothing is replaced). Only install "
                            "apps from sources you trust."):
            return
        service = self.android_apps
        self.panel.status.setText("Installing\u2026")
        self._side_task(lambda _p: service.install(phone.id, apks, user_confirmed=True),
                        self._installed)

    def _installed(self, result: Guidance) -> None:
        from phonebridge.services.android_apps_service import INSTALL_DONE

        self.panel.error.show_guidance(result, Tone.SUCCESS if result is INSTALL_DONE else
                                       Tone.WARNING)
        self.panel.status.setText("")
        if result is INSTALL_DONE:
            self.refresh()

    def export(self) -> None:
        path = self.choose_save_path("Save the app list")
        if path is not None:
            save_csv(self.panel.visible_apps(), path)
            self.panel.status.setText(f"Saved {len(self.panel.visible_apps())} apps to {path}")

    def wait(self, ms: int = 10_000) -> None:
        if self._task is not None:
            self._task.wait(ms)
