"""Toolkit tab: the apps installed on the picked phone (read-only), with a CSV export."""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject
from PySide6.QtWidgets import (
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
        layout.addWidget(self.table, 1)
        self.status = label("", "body-muted", wrap=True)
        layout.addWidget(self.status)
        self.error = GuidanceBanner()
        layout.addWidget(self.error)
        self.apps: list[AppInfo] = []
        self.search.textChanged.connect(lambda _t: self._fill())

    def show_apps(self, apps: list[AppInfo], kind: str) -> None:
        self.apps = apps
        self.system.setVisible(kind == "android")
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
            self.table.addTopLevelItem(item)
        self.status.setText(f"{len(shown)} of {len(self.apps)} apps. This list is read-only.")


class AppsFlow(QObject):
    def __init__(self, panel: AppsPanel, service: AppListService,
                 choose_save_path: Callable[[str], Path | None]):
        super().__init__(panel)
        self.panel = panel
        self.service = service
        self.choose_save_path = choose_save_path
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

    def export(self) -> None:
        path = self.choose_save_path("Save the app list")
        if path is not None:
            save_csv(self.panel.visible_apps(), path)
            self.panel.status.setText(f"Saved {len(self.panel.visible_apps())} apps to {path}")

    def wait(self, ms: int = 10_000) -> None:
        if self._task is not None:
            self._task.wait(ms)
