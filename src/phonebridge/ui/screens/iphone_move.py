"""iPhone to iPhone, step 3: Quick Start, or restoring the PC backup onto the new iPhone."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QProgressBar, QPushButton, QVBoxLayout, QWidget

from phonebridge.domain import guidance
from phonebridge.domain.guidance import Guidance
from phonebridge.ui import theme
from phonebridge.ui.iphone_move_presenter import RestoreModel
from phonebridge.ui.screens.base import Screen
from phonebridge.ui.theme import Tone
from phonebridge.ui.widgets import Card, GuidanceBanner, clear_layout, label, styled


class IPhoneMoveScreen(Screen):
    back_clicked = Signal()
    check_again_clicked = Signal()
    restore_clicked = Signal()
    delete_backup_clicked = Signal()
    finish_clicked = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(
            "Set up the new iPhone",
            "The old iPhone is backed up on this PC, so nothing can be lost. Now move "
            "everything to the new iPhone, one of two ways.",
            parent,
        )
        self.backup_label = label("", "body-muted", wrap=True)
        self.body.addWidget(self.backup_label)
        self.body.addSpacing(theme.SPACE_3)

        self.quick_start = GuidanceBanner()
        self.quick_start.show_guidance(guidance.IPHONE_QUICK_START, Tone.SUCCESS)
        self.body.addWidget(self.quick_start)
        self.body.addSpacing(theme.SPACE_3)

        self.restore_card = Card(guidance.IPHONE_RESTORE_HOW.title)
        self.restore_card.content.addWidget(
            label(guidance.IPHONE_RESTORE_HOW.message, "body", wrap=True))
        for number, step in enumerate(guidance.IPHONE_RESTORE_HOW.steps, start=1):
            self.restore_card.content.addWidget(label(f"{number}.  {step}", "body", wrap=True))
        self.checks_box = QWidget()
        self._check_rows = QVBoxLayout(self.checks_box)
        self._check_rows.setContentsMargins(0, theme.SPACE_2, 0, 0)
        self._check_rows.setSpacing(theme.SPACE_1)
        self.restore_card.content.addWidget(self.checks_box)
        self.problem = GuidanceBanner()
        self.restore_card.content.addWidget(self.problem)
        self.progress = QProgressBar()
        self.progress.setAccessibleName("Restore progress")
        self.progress.setVisible(False)
        self.restore_card.content.addWidget(self.progress)
        buttons = QHBoxLayout()
        self.restore_button = QPushButton("Restore to new iPhone")
        styled(self.restore_button, "primary")
        self.restore_button.clicked.connect(self.restore_clicked)
        self.check_button = QPushButton("Check again")
        self.check_button.clicked.connect(self.check_again_clicked)
        buttons.addWidget(self.restore_button)
        buttons.addWidget(self.check_button)
        buttons.addStretch(1)
        self.restore_card.content.addLayout(buttons)
        self.body.addWidget(self.restore_card)

        self.result = GuidanceBanner()
        self.body.addWidget(self.result)
        self.finish_body()

        self.footer_text.setText("Quick Start doesn't need this PC. You can close PhoneBridge "
                                 "once the new iPhone is set up.")
        self.back_button = self.add_footer_button("Back")
        self.back_button.clicked.connect(self.back_clicked)
        self.delete_button = self.add_footer_button("Delete backup from this PC…")
        self.delete_button.clicked.connect(self.delete_backup_clicked)
        self.finish_button = self.add_footer_button("Finish", primary=True)
        self.finish_button.clicked.connect(self.finish_clicked)
        self.busy = False

    def show_backup(self, text: str) -> None:
        self.backup_label.setText(text)

    def render(self, model: RestoreModel) -> None:
        clear_layout(self._check_rows)
        for row in model.rows:
            mark = "✓" if row.ok else "✕"
            item = label(f"{mark}  {row.text}", "body", wrap=True)
            item.setProperty("tone", (Tone.SUCCESS if row.ok else Tone.NEUTRAL).value)
            item.setAccessibleName(f"{'Done' if row.ok else 'Not yet'}: {row.text}")
            self._check_rows.addWidget(item)
        self.problem.show_guidance(None if self.busy else model.problem, Tone.INFO)
        self.restore_button.setEnabled(model.can_restore and not self.busy)

    def set_busy(self, busy: bool) -> None:
        self.busy = busy
        self.progress.setVisible(busy)
        if busy:
            self.progress.setValue(0)
            self.result.show_guidance(None)
        self.restore_button.setEnabled(not busy)
        self.check_button.setEnabled(not busy)
        for button in (self.back_button, self.delete_button, self.finish_button):
            button.setEnabled(not busy)
        self.footer_text.setText("Restoring. Keep the new iPhone plugged in and unlocked…"
                                 if busy else "")

    def set_progress(self, percent: float) -> None:
        self.progress.setValue(int(percent))

    def show_result(self, item: Guidance | None, tone: Tone) -> None:
        self.result.show_guidance(item, tone)

    def backup_deleted(self) -> None:
        self.delete_button.setVisible(False)
        self.backup_label.setText("The backup was deleted from this PC.")
