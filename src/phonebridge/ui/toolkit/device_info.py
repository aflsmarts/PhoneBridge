"""Toolkit tab: device info and battery health for the picked phone (read-only)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QHBoxLayout,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from phonebridge.domain.device_info import DeviceInfo
from phonebridge.domain.guidance import Guidance, PhoneBridgeError
from phonebridge.services.device_info_service import DeviceInfoService, PhoneRef
from phonebridge.ui import theme
from phonebridge.ui.device_info_presenter import battery_tone, sections, storage_fraction
from phonebridge.ui.theme import Tone
from phonebridge.ui.widgets import Card, GuidanceBanner, StatusPill, clear_layout, label
from phonebridge.ui.workers import Task

log = logging.getLogger(__name__)

READ_FAILED = Guidance("Couldn't read this phone",
                       "It may have been unplugged or locked. Details are in the log file.",
                       ("Unlock the phone, check the cable and click Refresh.",))


class DeviceInfoPanel(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, theme.SPACE_4, 0, 0)
        layout.setSpacing(theme.SPACE_3)
        top = QHBoxLayout()
        self.title = label("", "h2")
        self.battery_pill = StatusPill()
        top.addWidget(self.title)
        top.addWidget(self.battery_pill)
        top.addStretch(1)
        self.screenshot_button = QPushButton("Take a screenshot")
        self.screenshot_button.setToolTip("Saves a picture of the phone's screen on this PC. "
                                          "Nothing is saved on the phone.")
        self.screenshot_button.setVisible(False)
        top.addWidget(self.screenshot_button)
        self.show_serial = QCheckBox("Show serial number")
        top.addWidget(self.show_serial)
        layout.addLayout(top)
        self.status = label("", "body-muted", wrap=True)
        layout.addWidget(self.status)
        self.error = GuidanceBanner()
        layout.addWidget(self.error)
        self._grid = QGridLayout()
        self._grid.setHorizontalSpacing(theme.SPACE_4)
        self._grid.setVerticalSpacing(theme.SPACE_4)
        layout.addLayout(self._grid)
        self.notes = GuidanceBanner()
        layout.addWidget(self.notes)
        layout.addStretch(1)
        self.info: DeviceInfo | None = None
        self.show_serial.toggled.connect(lambda _on: self.info and self.render(self.info))

    def loading(self, phone: PhoneRef | None) -> None:
        self.error.show_guidance(None)
        self.status.setText("Reading the phone…" if phone else "")

    def failed(self, item: Guidance) -> None:
        self.status.setText("")
        self.error.show_guidance(item, Tone.WARNING)

    def render(self, info: DeviceInfo) -> None:
        self.info = info
        self.screenshot_button.setVisible(info.kind == "android")
        self.status.setText("")
        self.error.show_guidance(None)
        self.title.setText(info.title)
        level = info.battery.level_percent
        self.battery_pill.set_status(f"Battery {level}%" if level is not None else "Battery",
                                     battery_tone(info.battery))
        clear_layout(self._grid)
        for index, section in enumerate(sections(info, self.show_serial.isChecked())):
            card = Card(section.title)
            rows = QGridLayout()
            rows.setHorizontalSpacing(theme.SPACE_4)
            rows.setVerticalSpacing(theme.SPACE_2)
            rows.setColumnStretch(1, 1)
            for r, (name, value) in enumerate(section.rows):
                rows.addWidget(label(name, "body-muted"), r, 0, Qt.AlignmentFlag.AlignTop)
                value_label = label(value, wrap=True)
                value_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                rows.addWidget(value_label, r, 1)
            card.content.addLayout(rows)
            if section.title == "Storage" and (fraction := storage_fraction(info)) is not None:
                bar = QProgressBar()
                bar.setAccessibleName("Storage used")
                bar.setTextVisible(False)
                bar.setFixedHeight(8)
                bar.setValue(round(fraction * 100))
                card.content.addWidget(bar)
            card.content.addStretch(1)
            self._grid.addWidget(card, index // 2, index % 2)
        self.notes.show_guidance(Guidance("What USB can't tell", "", info.notes), Tone.INFO)


class DeviceInfoFlow(QObject):
    """Reads the picked phone off the GUI thread and shows it."""

    def __init__(self, panel: DeviceInfoPanel, service: DeviceInfoService,
                 screenshot: Callable[[str, str], Path] | None = None,
                 open_path: Callable[[Path], None] = lambda _p: None):
        super().__init__(panel)
        self.panel = panel
        self.service = service
        self.screenshot = screenshot
        self.open_path = open_path
        panel.screenshot_button.clicked.connect(self.take_screenshot)
        self.phone: PhoneRef | None = None
        self._task: Task | None = None

    def show_phone(self, phone: PhoneRef | None) -> None:
        self.phone = phone
        self.refresh()

    def refresh(self) -> None:
        phone = self.phone
        self.panel.loading(phone)
        if phone is None or self._task is not None:
            return
        service = self.service
        task = Task(lambda _p: service.read(phone), self)
        task.succeeded.connect(lambda info: self._done(phone, info, None))
        task.failed.connect(lambda exc: self._done(phone, None, exc))
        task.finished.connect(task.deleteLater)
        self._task = task
        task.start()

    def _done(self, phone: PhoneRef, info: DeviceInfo | None, exc: Exception | None) -> None:
        self._task = None
        if phone != self.phone:  # The user picked another phone meanwhile.
            self.refresh()
            return
        if info is not None:
            self.panel.render(info)
        elif isinstance(exc, PhoneBridgeError):
            self.panel.failed(exc.guidance)
        else:
            log.warning("Device info failed: %s", exc)
            self.panel.failed(READ_FAILED)

    def take_screenshot(self) -> None:
        phone, shoot = self.phone, self.screenshot
        if phone is None or phone.kind != "android" or shoot is None or self._task is not None:
            return
        self.panel.status.setText("Taking a screenshot\u2026")
        task = Task(lambda _p: shoot(phone.id, phone.label), self)
        task.succeeded.connect(self._shot)
        task.failed.connect(lambda exc: (setattr(self, "_task", None), self.panel.failed(Guidance(
            "Couldn't take a screenshot", "Unlock the phone and try again."))))
        task.finished.connect(task.deleteLater)
        self._task = task
        task.start()

    def _shot(self, path: Path) -> None:
        self._task = None
        self.last_screenshot = path
        self.panel.status.setText(f"Screenshot saved: {path}")
        self.open_path(path)

    def wait(self, ms: int = 10_000) -> None:
        if self._task is not None:
            self._task.wait(ms)
