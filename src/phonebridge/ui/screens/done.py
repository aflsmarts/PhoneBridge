"""Step 6: what was copied, skipped or failed (with reasons), and tidying up the PC."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QPushButton, QWidget

from phonebridge.domain import guidance
from phonebridge.ui import theme
from phonebridge.ui.screens.base import Screen
from phonebridge.ui.theme import Tone
from phonebridge.ui.transfer_presenter import ResultsModel, ReviewRow
from phonebridge.ui.widgets import Card, GuidanceBanner, StatTile, clear_layout, label, styled

MAX_LISTED = 30  # The full list is always in the saved report.


class DoneScreen(Screen):
    open_report_clicked = Signal()
    open_contacts_clicked = Signal()
    delete_backup_clicked = Signal()
    move_more_clicked = Signal()
    finish_clicked = Signal()
    whatsapp_guide_clicked = Signal()
    open_calendar_clicked = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__("All done", "", parent)
        tiles = QHBoxLayout()
        tiles.setSpacing(theme.SPACE_3)
        self.copied_tile = StatTile("Copied and checked", Tone.SUCCESS)
        self.skipped_tile = StatTile("Already on the phone", Tone.NEUTRAL)
        self.failed_tile = StatTile("Couldn't be copied", Tone.NEUTRAL)
        for tile in (self.copied_tile, self.skipped_tile, self.failed_tile):
            tiles.addWidget(tile)
        self.body.addLayout(tiles)
        self.body.addSpacing(theme.SPACE_4)

        self.contacts_banner = GuidanceBanner()
        self.contacts_banner.action_clicked.connect(self.open_contacts_clicked)
        self.body.addWidget(self.contacts_banner)
        self.body.addSpacing(theme.SPACE_3)

        self.calendar_banner = GuidanceBanner()
        self.calendar_banner.action_clicked.connect(self.open_calendar_clicked)
        self.body.addWidget(self.calendar_banner)
        self.body.addSpacing(theme.SPACE_3)

        self.messages_banner = GuidanceBanner()
        self.body.addWidget(self.messages_banner)
        self.body.addSpacing(theme.SPACE_3)

        self.whatsapp_banner = GuidanceBanner()
        self.whatsapp_banner.action_clicked.connect(self.whatsapp_guide_clicked)
        self.body.addWidget(self.whatsapp_banner)
        self.body.addSpacing(theme.SPACE_3)

        self.where_card = Card("Where to find everything on the Android phone")
        self._where = QGridLayout()
        self._where.setHorizontalSpacing(theme.SPACE_6)
        self._where.setVerticalSpacing(theme.SPACE_2)
        self._where.setColumnStretch(1, 1)
        self.where_card.content.addLayout(self._where)
        self.body.addWidget(self.where_card)
        self.body.addSpacing(theme.SPACE_3)

        self.failures_card = Card("Couldn't be copied")
        self._failures = QGridLayout()
        self._failures.setHorizontalSpacing(theme.SPACE_6)
        self._failures.setVerticalSpacing(theme.SPACE_1)
        self._failures.setColumnStretch(1, 1)
        self.failures_card.content.addLayout(self._failures)
        self.body.addWidget(self.failures_card)
        self.body.addSpacing(theme.SPACE_3)

        self.skips_card = Card("Skipped")
        self._skips = QGridLayout()
        self._skips.setHorizontalSpacing(theme.SPACE_6)
        self._skips.setVerticalSpacing(theme.SPACE_1)
        self._skips.setColumnStretch(0, 1)
        self.skips_card.content.addLayout(self._skips)
        self.body.addWidget(self.skips_card)
        self.body.addSpacing(theme.SPACE_3)

        self.backup_card = Card("The iPhone backup on this PC")
        self.backup_text = label("", "body-muted", wrap=True)
        self.backup_card.content.addWidget(self.backup_text)
        self.delete_backup = QPushButton("Delete the backup from this PC…")
        styled(self.delete_backup, "link")
        self.delete_backup.clicked.connect(self.delete_backup_clicked)
        self.backup_card.content.addWidget(self.delete_backup, alignment=Qt.AlignmentFlag.AlignLeft)
        self.body.addWidget(self.backup_card)
        self.finish_body()

        self.report_button = self.add_footer_button("Open full report", link=True)
        self.report_button.clicked.connect(self.open_report_clicked)
        self.more_button = self.add_footer_button("Move something else")
        self.more_button.clicked.connect(self.move_more_clicked)
        self.finish_button = self.add_footer_button("Finish", primary=True)
        self.finish_button.clicked.connect(self.finish_clicked)

    def render(self, model: ResultsModel, contacts_opened: bool | None,
               report_saved: bool) -> None:
        self.title_label.setText(model.headline)
        self.subtitle_label.setText(model.subline)
        self.copied_tile.set_value(model.copied)
        self.skipped_tile.set_value(model.skipped)
        self.failed_tile.set_value(model.failed, Tone.DANGER if model.failed else Tone.NEUTRAL)

        if contacts_opened is None:
            self.contacts_banner.show_guidance(None)
        else:
            self.contacts_banner.show_guidance(
                guidance.CONTACTS_IMPORT if contacts_opened else guidance.CONTACTS_IMPORT_MANUAL,
                Tone.INFO, "Show the import on the phone again" if contacts_opened else None)

        clear_layout(self._failures)
        for i, (item, reason) in enumerate(model.failures[:MAX_LISTED]):
            self._failures.addWidget(label(item, "row-title"), i, 0, Qt.AlignmentFlag.AlignTop)
            self._failures.addWidget(label(reason, "body-muted", wrap=True), i, 1)
        hidden = len(model.failures) - MAX_LISTED
        if hidden > 0:
            self._failures.addWidget(
                label(f"…and {hidden:,} more. The full list is in the report.", "caption"),
                MAX_LISTED, 0, 1, 2)
        self.failures_card.setVisible(bool(model.failures))

        clear_layout(self._skips)
        for i, (reason, count) in enumerate(model.skip_reasons):
            self._skips.addWidget(label(reason, "body-muted", wrap=True), i, 0)
            self._skips.addWidget(label(f"{count:,}", "value"), i, 1, Qt.AlignmentFlag.AlignRight)
        self.skips_card.setVisible(bool(model.skip_reasons))
        self.report_button.setVisible(report_saved)

    def show_where(self, rows: list[ReviewRow]) -> None:
        clear_layout(self._where)
        for i, row in enumerate(rows):
            self._where.addWidget(label(row.title, "row-title"), i, 0, Qt.AlignmentFlag.AlignTop)
            self._where.addWidget(label(row.detail, "body-muted", wrap=True), i, 1)
        self.where_card.setVisible(bool(rows))

    def show_calendar(self, item) -> None:
        """How to add the events to the phone's calendar (or None to hide)."""
        self.calendar_banner.show_guidance(item, Tone.INFO, "Open on the phone" if item else None)

    def show_messages(self, item) -> None:
        self.messages_banner.show_guidance(item, Tone.INFO)

    def show_whatsapp(self, item) -> None:
        """The archive's location, plus a way to the official move (or None to hide)."""
        self.whatsapp_banner.show_guidance(item, Tone.INFO, "Keep chats in WhatsApp too" if item else None)

    def show_backup(self, text: str | None) -> None:
        """``None`` hides the card (no backup on this PC any more)."""
        self.backup_card.setVisible(text is not None)
        self.backup_text.setText(text or "")
