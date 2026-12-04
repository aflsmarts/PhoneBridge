"""Small dialogs."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from phonebridge.domain import guidance
from phonebridge.ui import theme
from phonebridge.ui.widgets import label, styled


class PasswordDialog(QDialog):
    """Asks for the backup password. The text is handed to the caller and never stored."""

    def __init__(self, error: str | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Backup password")
        self.setModal(True)
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_6, theme.SPACE_6, theme.SPACE_6, theme.SPACE_5)
        layout.setSpacing(theme.SPACE_3)
        info = guidance.BACKUP_PASSWORD_NEEDED
        layout.addWidget(label(info.title, "h2"))
        layout.addWidget(label(info.message, "body-muted", wrap=True))

        self.field = QLineEdit()
        self.field.setEchoMode(QLineEdit.EchoMode.Password)
        self.field.setPlaceholderText("Backup password")
        self.field.setAccessibleName("Backup password")
        # Don't let the OS or Qt remember what was typed.
        self.field.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, False)
        layout.addWidget(self.field)

        self.show_box = QCheckBox("Show password")
        self.show_box.toggled.connect(
            lambda on: self.field.setEchoMode(
                QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password
            )
        )
        layout.addWidget(self.show_box)

        self.error = label(error or "", "row-title", wrap=True)
        self.error.setVisible(bool(error))
        self.error.setStyleSheet(f"color: {theme.current().tones[theme.Tone.DANGER][0]};")
        layout.addWidget(self.error)
        if error:
            hint = guidance.WRONG_BACKUP_PASSWORD
            layout.addWidget(label(hint.message, "caption", wrap=True))
            for number, step in enumerate(hint.steps, start=1):
                layout.addWidget(label(f"{number}. {step}", "caption", wrap=True))

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.ok = QPushButton("Unlock backup")
        styled(self.ok, "primary")
        self.ok.setDefault(True)
        self.ok.setEnabled(False)
        self.ok.clicked.connect(self.accept)
        self.field.textChanged.connect(lambda text: self.ok.setEnabled(bool(text)))
        buttons.addWidget(cancel)
        buttons.addWidget(self.ok)
        layout.addLayout(buttons)
        self.field.setFocus()

    def take_password(self) -> str:
        """Return the password and clear the field so it doesn't linger in the widget."""
        value = self.field.text()
        self.field.clear()
        return value


def ask_password(parent: QWidget | None, error: str | None = None) -> str | None:
    dialog = PasswordDialog(error, parent)
    if dialog.exec() == QDialog.DialogCode.Accepted:
        return dialog.take_password()
    return None


class WhatsAppGuideDialog(QDialog):
    """Explains WhatsApp's own "Move chats to Android" and whether it's possible here.

    PhoneBridge doesn't (and mustn't) move chats into WhatsApp itself; this only guides.
    """

    def __init__(self, guide, parent: QWidget | None = None):
        from phonebridge.domain.whatsapp_migration import HELP_LINK, CheckState
        from phonebridge.ui.theme import Tone
        from phonebridge.ui.widgets import GuidanceBanner, StatusPill, divider

        super().__init__(parent)
        self.setWindowTitle("Keep your chats in WhatsApp")
        self.setModal(True)
        # A fixed width lets wrapped text work out its height, so nothing is clipped.
        self.setFixedWidth(660)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_6, theme.SPACE_6, theme.SPACE_6, theme.SPACE_5)
        layout.setSpacing(theme.SPACE_3)
        layout.addWidget(label("Keep your chats in WhatsApp", "h2"))
        layout.addWidget(label(guide.headline, "body-muted", wrap=True))

        tones = {CheckState.OK: (Tone.SUCCESS, "Ready"), CheckState.PROBLEM: (Tone.DANGER, "No"),
                 CheckState.CONFIRM: (Tone.NEUTRAL, "Check")}
        self.pills = []
        for check in guide.checks:
            row = QHBoxLayout()
            row.setSpacing(theme.SPACE_3)
            tone, text = tones[check.state]
            pill = StatusPill(text, tone)
            pill.setFixedWidth(64)
            pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.pills.append(pill)
            texts = QVBoxLayout()
            texts.setSpacing(0)
            texts.addWidget(label(check.title, "row-title"))
            texts.addWidget(label(check.detail, "caption", wrap=True))
            row.addWidget(pill, 0, Qt.AlignmentFlag.AlignTop)
            row.addLayout(texts, 1)
            layout.addLayout(row)

        self.warning = GuidanceBanner()
        warning = guidance.Guidance("Do this before copying anything else", guide.warning, ())
        self.warning.show_guidance(warning, Tone.WARNING)
        layout.addWidget(self.warning)

        layout.addWidget(divider())
        layout.addWidget(label("HOW TO DO IT", "overline"))
        for number, step in enumerate(guide.steps, start=1):
            layout.addWidget(label(f"{number}.  {step}", "body-muted", wrap=True))
        layout.addWidget(label(guide.samsung_note, "caption", wrap=True))
        layout.addWidget(label(guide.afterwards, "caption", wrap=True))
        accent = theme.current().accent
        link = label(f'<a style="color:{accent}; text-decoration:none" href="{HELP_LINK}">'
                     'WhatsApp Help: "Move chats from iPhone to Android" ↗</a>', rich=True)
        link.setOpenExternalLinks(True)
        link.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        layout.addWidget(link)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        close = QPushButton("Close")
        styled(close, "primary")
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        layout.addLayout(buttons)
        self.setFixedHeight(layout.totalHeightForWidth(660))


def show_whatsapp_guide(parent: QWidget, android) -> None:
    from phonebridge.domain.whatsapp_migration import migration_guide

    WhatsAppGuideDialog(migration_guide(android), parent).exec()
