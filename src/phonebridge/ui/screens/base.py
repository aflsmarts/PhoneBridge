"""The layout every wizard screen shares: heading, scrollable body, footer with actions."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from phonebridge.ui import theme
from phonebridge.ui.widgets import label, styled

H_MARGIN = theme.SPACE_8 + 8


class Screen(QWidget):
    def __init__(self, title: str, subtitle: str, parent: QWidget | None = None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setObjectName("ScreenScroll")
        body = QWidget()
        body.setObjectName("ScreenBody")
        self.body = QVBoxLayout(body)
        self.body.setContentsMargins(H_MARGIN, theme.SPACE_8, H_MARGIN, theme.SPACE_6)
        self.body.setSpacing(theme.SPACE_2)
        self.title_label = label(title, "h1")
        self.subtitle_label = label(subtitle, "body-muted", wrap=True)
        self.body.addWidget(self.title_label)
        self.body.addWidget(self.subtitle_label)
        self.body.addSpacing(theme.SPACE_6)
        scroll.setWidget(body)
        root.addWidget(scroll, 1)

        footer = QFrame()
        footer.setObjectName("Footer")
        self.footer_bar = QHBoxLayout(footer)
        self.footer_bar.setContentsMargins(H_MARGIN, theme.SPACE_4, H_MARGIN, theme.SPACE_4)
        self.footer_bar.setSpacing(theme.SPACE_2)
        self.footer_text = label("", "body-muted", wrap=True)
        self.footer_bar.addWidget(self.footer_text, 1)
        root.addWidget(footer)

    def add_footer_button(self, text: str, primary: bool = False, link: bool = False) -> QPushButton:
        button = QPushButton(text)
        if primary:
            styled(button, "primary")
        elif link:
            styled(button, "link")
        # Keyboard focus only, so a mouse click doesn't leave a focus ring behind.
        button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.footer_bar.addWidget(button)
        return button

    def finish_body(self) -> None:
        """Call after adding content so it sits at the top of the page."""
        self.body.addStretch(1)
