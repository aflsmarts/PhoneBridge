"""Step 1: shows both phones and what to do to get each one ready."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QProgressBar, QWidget

from phonebridge.services.device_monitor import DeviceSnapshot
from phonebridge.ui import theme
from phonebridge.ui.presenters import CardModel, screen_model
from phonebridge.ui.screens.base import Screen
from phonebridge.ui.widgets import DeviceCard, styled


class ConnectScreen(Screen):
    check_again = Signal()
    continue_clicked = Signal()
    download_adb = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(
            "Connect your phones",
            "Plug both phones into this PC with USB cables. PhoneBridge only reads from "
            "your iPhone and only adds files to your Android phone. Nothing is deleted.",
            parent,
        )
        self.snapshot: DeviceSnapshot | None = None
        cards = QHBoxLayout()
        cards.setSpacing(theme.SPACE_4)
        self.iphone_card = DeviceCard("iphone", "Moving from")
        self.android_card = DeviceCard("android", "Moving to")
        self.android_card.action_clicked.connect(self.download_adb)
        arrow = QLabel("\u2192")
        arrow.setAccessibleName("to")
        styled(arrow, "h1")
        arrow.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cards.addWidget(self.iphone_card, 1)
        cards.addWidget(arrow)
        cards.addWidget(self.android_card, 1)
        self.body.addLayout(cards)

        self.download_progress = QProgressBar()
        self.download_progress.setVisible(False)
        self.download_progress.setAccessibleName("Download progress")
        self.body.addWidget(self.download_progress)
        self.finish_body()

        self.footer_text.setText("Looking for phones\u2026")
        self.check_button = self.add_footer_button("Check again")
        self.check_button.clicked.connect(self.check_again)
        self.continue_button = self.add_footer_button("Continue", primary=True)
        self.continue_button.setEnabled(False)
        self.continue_button.clicked.connect(self.continue_clicked)

    def render(self, snapshot: DeviceSnapshot) -> None:
        self.snapshot = snapshot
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


