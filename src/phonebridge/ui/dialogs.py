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
