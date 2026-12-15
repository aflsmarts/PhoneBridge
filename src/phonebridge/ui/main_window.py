"""The main window: a step sidebar plus a stack of wizard screens."""

from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QHBoxLayout, QMainWindow, QStackedWidget, QWidget

from phonebridge import __version__
from phonebridge.services.device_monitor import DeviceSnapshot
from phonebridge.ui.screens.backup import BackupScreen
from phonebridge.ui.screens.choose import ChooseScreen
from phonebridge.ui.screens.connect import ConnectScreen
from phonebridge.ui.screens.done import DoneScreen
from phonebridge.ui.screens.iphone_move import IPhoneMoveScreen
from phonebridge.ui.screens.review import ReviewScreen
from phonebridge.ui.screens.toolkit import ToolkitScreen
from phonebridge.ui.screens.transfer import TransferScreen
from phonebridge.ui.widgets import MODE_MOVE, MODE_TOOLKIT, StepSidebar  # noqa: F401

log = logging.getLogger(__name__)

STEPS = ["Connect phones", "Back up iPhone", "What to move", "Review", "Transfer", "Done"]
STEP_CONNECT, STEP_BACKUP, STEP_CHOOSE, STEP_REVIEW, STEP_TRANSFER, STEP_DONE = range(6)
PAGE_IPHONE_MOVE = 6  # iPhone to iPhone's third step, shown as step 3 in the sidebar.
PAGE_TOOLKIT = 7


class MainWindow(QMainWindow):
    def __init__(self, log_path: str | None = None):
        super().__init__()
        self.setWindowTitle("PhoneBridge")
        self.setMinimumSize(1040, 680)
        self._log_path = log_path
        self._on_close: Callable[[], None] | None = None
        self._can_close: Callable[[], bool] | None = None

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
        self.choose_screen = ChooseScreen()
        self.review_screen = ReviewScreen()
        self.transfer_screen = TransferScreen()
        self.done_screen = DoneScreen()
        self.iphone_move_screen = IPhoneMoveScreen()
        self.toolkit_screen = ToolkitScreen()
        for screen in (self.connect_screen, self.backup_screen, self.choose_screen,
                       self.review_screen, self.transfer_screen, self.done_screen,
                       self.iphone_move_screen, self.toolkit_screen):
            self.stack.addWidget(screen)
        layout.addWidget(self.sidebar)
        layout.addWidget(self.stack, 1)
        self.setCentralWidget(root)
        root.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        root.setFocus()

        self.backup_screen.back_clicked.connect(lambda: self.go_to(STEP_CONNECT))
        self._move_page = STEP_CONNECT
        self.sidebar.mode_changed.connect(self.set_mode)

    def go_to(self, step: int) -> None:
        self._move_page = step
        self.sidebar.set_current(STEP_CHOOSE if step == PAGE_IPHONE_MOVE else step)
        if self.sidebar.mode == MODE_MOVE:  # In the toolkit, the move waits in the background.
            self.stack.setCurrentIndex(step)

    def set_mode(self, mode: str) -> None:
        """Switch between moving phones and the toolkit; moving picks up where it was."""
        self.sidebar.set_mode(mode)
        self.stack.setCurrentIndex(PAGE_TOOLKIT if mode == MODE_TOOLKIT else self._move_page)

    def on_close(self, callback: Callable[[], None]) -> None:
        self._on_close = callback

    def show_snapshot(self, snapshot: DeviceSnapshot) -> None:
        from phonebridge.services.device_info_service import phones_in

        self.connect_screen.render(snapshot)
        self.toolkit_screen.set_phones(phones_in(snapshot))

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 - Qt naming
        if self._can_close is not None and not self._can_close():
            event.ignore()
            return
        if self._on_close:
            self._on_close()
        super().closeEvent(event)

    def can_close(self, check: Callable[[], bool]) -> None:
        """``check`` returns False to keep the window open (e.g. mid-transfer)."""
        self._can_close = check
