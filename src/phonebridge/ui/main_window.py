"""The main window: a step sidebar plus the current screen.

Phase 1 implements the first screen, "Connect your phones". Later phases add screens to
the stack; the sidebar already lists the whole journey so users know what's coming.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from phonebridge import __version__
from phonebridge.services.device_monitor import DeviceSnapshot
from phonebridge.ui import theme
from phonebridge.ui.presenters import CardModel, screen_model
from phonebridge.ui.widgets import DeviceCard, StepSidebar, label, styled

log = logging.getLogger(__name__)

STEPS = ["Connect phones", "Back up iPhone", "Choose what to move", "Review", "Transfer", "Done"]


class ConnectScreen(QWidget):
    """Step 1: shows both phones and what to do to get each one ready."""

    check_again = Signal()
    continue_clicked = Signal()
    download_adb = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        body = QWidget()
        content = QVBoxLayout(body)
        content.setContentsMargins(theme.SPACE_8 + 8, theme.SPACE_8, theme.SPACE_8 + 8, theme.SPACE_6)
        content.setSpacing(theme.SPACE_2)
        content.addWidget(label("Connect your phones", "h1"))
        content.addWidget(label(
            "Plug both phones into this PC with USB cables. PhoneBridge only reads from "
            "your iPhone and only adds files to your Android phone. Nothing is deleted.",
            "body-muted", wrap=True,
        ))
        content.addSpacing(theme.SPACE_6)

        cards = QHBoxLayout()
        cards.setSpacing(theme.SPACE_4)
        self.iphone_card = DeviceCard("iphone", "Moving from")
        self.android_card = DeviceCard("android", "Moving to")
        self.android_card.action_clicked.connect(self.download_adb)
        arrow = QLabel("→")
        arrow.setAccessibleName("to")
        styled(arrow, "h1")
        arrow.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cards.addWidget(self.iphone_card, 1)
        cards.addWidget(arrow)
        cards.addWidget(self.android_card, 1)
        content.addLayout(cards)
        content.addStretch(1)

        self.download_progress = QProgressBar()
        self.download_progress.setVisible(False)
        self.download_progress.setAccessibleName("Download progress")
        content.addWidget(self.download_progress)
        root.addWidget(body, 1)

        footer = QFrame()
        footer.setObjectName("Footer")
        bar = QHBoxLayout(footer)
        bar.setContentsMargins(theme.SPACE_8 + 8, theme.SPACE_4, theme.SPACE_8 + 8, theme.SPACE_4)
        self.footer_text = label("Looking for phones…", "body-muted")
        self.check_button = QPushButton("Check again")
        self.check_button.clicked.connect(self.check_again)
        self.continue_button = QPushButton("Continue")
        styled(self.continue_button, "primary")
        self.continue_button.setEnabled(False)
        self.continue_button.clicked.connect(self.continue_clicked)
        for button in (self.check_button, self.continue_button):
            # Keyboard focus only, so a mouse click doesn't leave a focus ring behind.
            button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        bar.addWidget(self.footer_text, 1)
        bar.addWidget(self.check_button)
        bar.addWidget(self.continue_button)
        root.addWidget(footer)

    def render(self, snapshot: DeviceSnapshot) -> None:
        model = screen_model(snapshot)
        self._render_card(self.iphone_card, model.iphone)
        self._render_card(self.android_card, model.android)
        self.continue_button.setEnabled(model.can_continue)
        self.footer_text.setText(model.footer)

    @staticmethod
    def _render_card(card: DeviceCard, model: CardModel) -> None:
        card.set_state(
            model.title, model.status, model.tone, model.details,
            model.guidance, model.guidance_tone, model.action,
        )

    def set_download_progress(self, done: int, total: int) -> None:
        self.download_progress.setVisible(True)
        self.download_progress.setMaximum(total or 0)  # 0 = busy indicator
        self.download_progress.setValue(done)

    def hide_download_progress(self) -> None:
        self.download_progress.setVisible(False)


class MainWindow(QMainWindow):
    def __init__(self, log_path: str | None = None):
        super().__init__()
        self.setWindowTitle("PhoneBridge")
        self.setMinimumSize(1040, 660)
        self._log_path = log_path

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
        self.stack.addWidget(self.connect_screen)
        layout.addWidget(self.sidebar)
        layout.addWidget(self.stack, 1)
        self.setCentralWidget(root)
        root.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        root.setFocus()

        self.connect_screen.continue_clicked.connect(self._on_continue)
        self._on_close = None

    def on_close(self, callback) -> None:
        self._on_close = callback

    def show_snapshot(self, snapshot: DeviceSnapshot) -> None:
        self.connect_screen.render(snapshot)

    def _on_continue(self) -> None:
        QMessageBox.information(
            self,
            "Coming next",
            "Both phones are ready. Backing up the iPhone is the next step and arrives in the "
            "next version of PhoneBridge.",
        )

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 - Qt naming
        if self._on_close:
            self._on_close()
        super().closeEvent(event)
