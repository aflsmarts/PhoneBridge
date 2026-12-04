"""Toolkit tab: see the phone's screen on the PC.

Android opens scrcpy's own window (mirror and control). iPhone is view-only inside this tab,
refreshed a few times a second while the tab is open and "Show" is on.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from phonebridge.domain.guidance import Guidance, PhoneBridgeError
from phonebridge.services.device_info_service import PhoneRef
from phonebridge.services.mirror_service import (
    ANDROID_NEEDS_DEBUGGING,
    IPHONE_VIEW_LIMIT,
    SCRCPY_FAILED,
    MirrorService,
)
from phonebridge.ui import theme
from phonebridge.ui.theme import Tone
from phonebridge.ui.widgets import Card, GuidanceBanner, label, styled
from phonebridge.ui.workers import Task

log = logging.getLogger(__name__)

FRAME_GAP_MS = 250


class ScreenPanel(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, theme.SPACE_4, 0, 0)
        layout.setSpacing(theme.SPACE_4)

        self.android_card = Card("Mirror and control the screen")
        self.android_card.content.addWidget(label(
            "Opens the phone's screen in a window on the PC. Use it with the mouse and "
            "keyboard, for example when the phone's touch screen is broken. It uses scrcpy, a "
            "free program PhoneBridge starts for you.", "body", wrap=True))
        row = QHBoxLayout()
        self.mirror_button = QPushButton("Mirror the screen")
        styled(self.mirror_button, "primary")
        self.tools_button = QPushButton("Open the tools folder")
        styled(self.tools_button, "link")
        row.addWidget(self.mirror_button)
        row.addWidget(self.tools_button)
        row.addStretch(1)
        self.android_card.content.addLayout(row)
        self.debugging_note = GuidanceBanner()
        self.debugging_note.show_guidance(ANDROID_NEEDS_DEBUGGING, Tone.INFO)
        self.android_card.content.addWidget(self.debugging_note)
        layout.addWidget(self.android_card)

        self.iphone_card = Card("See the iPhone's screen")
        self.iphone_card.content.addWidget(label(
            "View only, a few pictures a second. An iPhone can't be controlled from a PC.",
            "body", wrap=True))
        self.limit = GuidanceBanner()
        self.limit.show_guidance(IPHONE_VIEW_LIMIT, Tone.INFO)
        self.iphone_card.content.addWidget(self.limit)
        self.view_button = QPushButton("Show the screen")
        self.view_button.setCheckable(True)
        self.iphone_card.content.addWidget(self.view_button,
                                           alignment=Qt.AlignmentFlag.AlignLeft)
        self.frame = QLabel()
        self.frame.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.frame.setMinimumHeight(360)
        self.frame.setAccessibleName("iPhone screen")
        self.frame.setVisible(False)
        self.iphone_card.content.addWidget(self.frame)
        layout.addWidget(self.iphone_card)

        self.result = GuidanceBanner()
        layout.addWidget(self.result)
        layout.addStretch(1)

    def for_kind(self, kind: str) -> None:
        self.android_card.setVisible(kind == "android")
        self.iphone_card.setVisible(kind == "iphone")

    def show_frame(self, data: bytes) -> None:
        pixmap = QPixmap()
        if pixmap.loadFromData(data):
            self.frame.setPixmap(pixmap.scaledToHeight(
                max(self.frame.height(), 360), Qt.TransformationMode.SmoothTransformation))
            self.frame.setVisible(True)


class ScreenFlow(QObject):
    def __init__(self, panel: ScreenPanel, service: MirrorService,
                 open_path: Callable[[Path], None] = lambda _p: None):
        super().__init__(panel)
        self.panel = panel
        self.service = service
        self.open_path = open_path
        self.phone: PhoneRef | None = None
        self._task: Task | None = None
        self.frames = 0
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._next_frame)
        panel.mirror_button.clicked.connect(self.mirror)
        panel.tools_button.clicked.connect(self._open_tools)
        panel.view_button.toggled.connect(self._viewing)

    @property
    def busy(self) -> bool:
        return False  # Nothing to lose if the app closes while mirroring.

    def show_phone(self, phone: PhoneRef | None) -> None:
        self.panel.view_button.setChecked(False)
        self.phone = phone
        self.panel.result.show_guidance(None)
        if phone is not None:
            self.panel.for_kind(phone.kind)

    def refresh(self) -> None:
        pass

    def _open_tools(self) -> None:
        folder = self.service.tools / "scrcpy"
        folder.mkdir(parents=True, exist_ok=True)
        self.open_path(folder)

    def mirror(self) -> None:
        phone = self.phone
        if phone is None or phone.kind != "android":
            return
        self.panel.result.show_guidance(None)
        try:
            process = self.service.android_mirror(phone.id, phone.label)
        except PhoneBridgeError as exc:
            self.panel.result.show_guidance(exc.guidance, Tone.WARNING)
            return
        except OSError as exc:
            log.warning("scrcpy didn't start: %s", exc)
            self.panel.result.show_guidance(SCRCPY_FAILED, Tone.WARNING)
            return
        QTimer.singleShot(1500, lambda: self._check_started(process))
        self.panel.result.show_guidance(Guidance(
            "Mirror window opened", "Close that window to stop mirroring."), Tone.SUCCESS)

    def _check_started(self, process) -> None:
        poll = getattr(process, "poll", None)
        if poll is not None and poll() not in (None, 0):
            self.panel.result.show_guidance(SCRCPY_FAILED, Tone.WARNING)

    def _viewing(self, on: bool) -> None:
        self.panel.view_button.setText("Stop showing" if on else "Show the screen")
        if on:
            self._next_frame()
        else:
            self._timer.stop()

    def _next_frame(self) -> None:
        phone = self.phone
        if (phone is None or phone.kind != "iphone" or self._task is not None
                or not self.panel.view_button.isChecked()):
            return
        task = Task(lambda _p: self.service.iphone_frame(phone.id), self)
        task.succeeded.connect(self._frame)
        task.failed.connect(self._frame_failed)
        task.finished.connect(task.deleteLater)
        self._task = task
        task.start()

    def _frame(self, data: bytes) -> None:
        self._task = None
        self.frames += 1
        self.panel.show_frame(data)
        if self.panel.view_button.isChecked() and self.panel.isVisible():
            self._timer.start(FRAME_GAP_MS)
        else:
            self.panel.view_button.setChecked(False)

    def _frame_failed(self, exc: Exception) -> None:
        self._task = None
        self.panel.view_button.setChecked(False)
        item = exc.guidance if isinstance(exc, PhoneBridgeError) else IPHONE_VIEW_LIMIT
        self.panel.result.show_guidance(item, Tone.WARNING)

    def wait(self, ms: int = 10_000) -> None:
        self._timer.stop()
        if self._task is not None:
            self._task.wait(ms)
