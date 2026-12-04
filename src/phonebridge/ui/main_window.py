"""The main window: a step sidebar plus a stack of wizard screens."""

from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QHBoxLayout, QMainWindow, QMessageBox, QStackedWidget, QWidget

from phonebridge import __version__
from phonebridge.services.device_monitor import DeviceSnapshot
from phonebridge.ui.screens.backup import BackupScreen
from phonebridge.ui.screens.connect import ConnectScreen
from phonebridge.ui.widgets import StepSidebar

log = logging.getLogger(__name__)

STEPS = ["Connect phones", "Back up iPhone", "Choose what to move", "Review", "Transfer", "Done"]
STEP_CONNECT, STEP_BACKUP = 0, 1


class MainWindow(QMainWindow):
    def __init__(self, log_path: str | None = None):
        super().__init__()
        self.setWindowTitle("PhoneBridge")
        self.setMinimumSize(1040, 680)
        self._log_path = log_path
        self._on_close: Callable[[], None] | None = None

        root = QWidget()
        root.setObjectName("Root")
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.sidebar = StepSidebar(STEPS)
        self.sidebar.footer.setText(
            f"Nothing is ever deleted from either phone.\nVersion {__version__}"
        )
        self.stack = QStackedWidget()
        self.connect_screen = ConnectScreen()
        self.backup_screen = BackupScreen()
        self.stack.addWidget(self.connect_screen)
        self.stack.addWidget(self.backup_screen)
        layout.addWidget(self.sidebar)
        layout.addWidget(self.stack, 1)
        self.setCentralWidget(root)
        root.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        root.setFocus()

        self.backup_screen.back_clicked.connect(lambda: self.go_to(STEP_CONNECT))

    def go_to(self, step: int) -> None:
        self.stack.setCurrentIndex(step)
        self.sidebar.set_current(step)

    def on_close(self, callback: Callable[[], None]) -> None:
        self._on_close = callback

    def show_snapshot(self, snapshot: DeviceSnapshot) -> None:
        self.connect_screen.render(snapshot)

    def show_coming_next(self) -> None:
        QMessageBox.information(
            self,
            "Coming next",
            "Your backup is ready. Choosing what to move to the Android phone arrives in the "
            "next version of PhoneBridge.",
        )

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 - Qt naming
        if self._on_close:
            self._on_close()
        super().closeEvent(event)
