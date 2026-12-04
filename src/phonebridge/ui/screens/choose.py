"""Step 3: choose what to move, and how photos and videos are prepared for Android."""

from __future__ import annotations

from datetime import date

from PySide6.QtCore import QDate, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDateEdit,
    QGridLayout,
    QHBoxLayout,
    QWidget,
)

from phonebridge.backup.categories import Category
from phonebridge.domain import guidance
from phonebridge.transfer.photos import PhotoOptions
from phonebridge.transfer.plan import Selection
from phonebridge.ui import theme
from phonebridge.ui.screens.base import Screen
from phonebridge.ui.theme import Tone
from phonebridge.ui.transfer_presenter import ChoiceRow
from phonebridge.ui.widgets import Card, GuidanceBanner, clear_layout, divider, label, styled

# Indent for captions under a checkbox, so they line up with its text.
CHECK_INDENT = 28


def _check(text: str, checked: bool = False, row: bool = False) -> QCheckBox:
    box = QCheckBox(text.replace("&", "&&"))  # "&" would otherwise mark a shortcut key.
    box.setChecked(checked)
    box.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    if row:
        styled(box, "row-check")
    return box


def _caption(text: str) -> QWidget:
    caption = label(text, "caption", wrap=True)
    caption.setContentsMargins(CHECK_INDENT, 0, 0, 0)
    return caption


class ChooseScreen(Screen):
    back_clicked = Signal()
    continue_clicked = Signal()
    selection_changed = Signal()
    whatsapp_guide_clicked = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(
            "Choose what to move",
            "Untick anything you don't need, for example photos you've already saved "
            "somewhere else. Nothing on either phone is deleted or replaced.",
            parent,
        )
        self.checks: dict[Category, QCheckBox] = {}

        self.whatsapp_banner = GuidanceBanner()
        self.whatsapp_banner.action_clicked.connect(self.whatsapp_guide_clicked)
        self.body.addWidget(self.whatsapp_banner)
        self.body.addSpacing(theme.SPACE_3)

        self.categories_card = Card("What to move")
        self._rows = QGridLayout()
        self._rows.setHorizontalSpacing(theme.SPACE_6)
        self._rows.setVerticalSpacing(theme.SPACE_2)
        self._rows.setColumnStretch(1, 1)
        self.categories_card.content.addLayout(self._rows)
        self.body.addWidget(self.categories_card)
        self.body.addSpacing(theme.SPACE_3)

        self.photos_card = Card("Photos & videos")
        content = self.photos_card.content
        kinds = QHBoxLayout()
        kinds.setSpacing(theme.SPACE_6)
        self.include_photos = _check("Photos", True)
        self.include_videos = _check("Videos", True)
        kinds.addWidget(self.include_photos)
        kinds.addWidget(self.include_videos)
        kinds.addStretch(1)
        content.addLayout(kinds)

        dates = QHBoxLayout()
        dates.setSpacing(theme.SPACE_2)
        self.limit_dates = _check("Only those taken from")
        self.date_from = self._date_edit()
        self.date_to = self._date_edit()
        dates.addWidget(self.limit_dates)
        dates.addWidget(self.date_from)
        dates.addWidget(label("to", "body-muted"))
        dates.addWidget(self.date_to)
        dates.addStretch(1)
        content.addLayout(dates)
        content.addWidget(divider())

        content.addWidget(label("MAKING THEM WORK ON ANDROID", "overline"))
        self.heic_to_jpg = _check("Convert HEIC photos to JPG")
        self.heic_hint = _caption("")
        content.addWidget(self.heic_to_jpg)
        content.addWidget(self.heic_hint)
        self.convert_videos = _check("Convert videos for older phones")
        content.addWidget(self.convert_videos)
        content.addWidget(_caption(
            "iPhone videos are usually HEVC, which some older or budget Android phones can't "
            "play. Converting takes a while and makes files bigger, so leave this off unless "
            "you need it."))
        content.addWidget(divider())

        content.addWidget(label("EDITED PHOTOS AND LIVE PHOTOS", "overline"))
        self.prefer_edited = _check("Copy edited photos as they look on the iPhone", True)
        self.keep_originals = _check("Also copy the unedited originals")
        self.keep_originals.setContentsMargins(CHECK_INDENT, 0, 0, 0)
        self.live_motion = _check("Include the short video clip from Live Photos")
        content.addWidget(self.prefer_edited)
        content.addWidget(self.keep_originals)
        content.addWidget(self.live_motion)
        content.addWidget(_caption(
            "Android doesn't play iPhone Live Photos. The still photo is always copied; the "
            "clip can be copied next to it as a separate video."))
        self.body.addWidget(self.photos_card)
        self.finish_body()

        self.back_button = self.add_footer_button("Back")
        self.back_button.clicked.connect(self.back_clicked)
        self.continue_button = self.add_footer_button("Review", primary=True)
        self.continue_button.clicked.connect(self.continue_clicked)

        for box in (self.include_photos, self.include_videos, self.limit_dates,
                    self.prefer_edited, self.heic_to_jpg, self.convert_videos,
                    self.keep_originals, self.live_motion):
            box.toggled.connect(self._update)
        self.date_from.dateChanged.connect(self._update)
        self.date_to.dateChanged.connect(self._update)
        self._update()

    @staticmethod
    def _date_edit() -> QDateEdit:
        edit = QDateEdit()
        edit.setCalendarPopup(True)
        edit.setDisplayFormat("d MMM yyyy")
        edit.setDate(QDate.currentDate())
        edit.setMaximumDate(QDate.currentDate())
        return edit

    # Rendering --------------------------------------------------------------------------

    def render(self, rows: list[ChoiceRow], heic_hint: str, defaults: PhotoOptions,
               photo_options: bool = True) -> None:
        """``photo_options``: the HEIC, edits and Live Photo choices (iPhone sources only)."""
        self._photo_options = photo_options
        clear_layout(self._rows)
        self.checks.clear()
        for i, row in enumerate(rows):
            box = _check(row.title, row.default_checked, row=True)
            box.setEnabled(row.available)
            box.setAccessibleDescription(" ".join(filter(None, (row.summary, row.note))))
            box.toggled.connect(self._update)
            self.checks[row.category] = box
            summary = label(row.summary, "value" if box.isEnabled() else "caption")
            self._rows.addWidget(box, i * 2, 0)
            self._rows.addWidget(summary, i * 2, 1, Qt.AlignmentFlag.AlignVCenter)
            if row.note:
                self._rows.addWidget(_caption(row.note), i * 2 + 1, 0, 1, 2)
        self.heic_hint.setText(heic_hint)
        whatsapp = next((r for r in rows if r.category is Category.WHATSAPP), None)
        if whatsapp is not None and whatsapp.available:
            self.whatsapp_banner.show_guidance(guidance.WHATSAPP_MOVE_FIRST, Tone.INFO,
                                               "How to move WhatsApp chats")
        else:
            self.whatsapp_banner.show_guidance(None)
        self.set_photo_options(defaults)

    def set_photo_options(self, options: PhotoOptions) -> None:
        self.include_photos.setChecked(options.include_photos)
        self.include_videos.setChecked(options.include_videos)
        self.heic_to_jpg.setChecked(options.heic_to_jpg)
        self.prefer_edited.setChecked(options.prefer_edited)
        self.keep_originals.setChecked(options.keep_originals_too)
        self.live_motion.setChecked(options.include_live_motion)
        self.convert_videos.setChecked(options.convert_videos)
        self.limit_dates.setChecked(options.date_from is not None or options.date_to is not None)
        if options.date_from:
            self.date_from.setDate(QDate(options.date_from))
        else:
            self.date_from.setDate(QDate.currentDate().addYears(-1))
        if options.date_to:
            self.date_to.setDate(QDate(options.date_to))
        self._update()

    def _update(self, *_args) -> None:
        photos_on = self._is_checked(Category.PHOTOS)
        self.photos_card.setVisible(photos_on and getattr(self, "_photo_options", True))
        self.date_from.setEnabled(self.limit_dates.isChecked())
        self.date_to.setEnabled(self.limit_dates.isChecked())
        self.keep_originals.setEnabled(self.prefer_edited.isChecked())
        self.live_motion.setEnabled(self.include_photos.isChecked() and self.include_videos.isChecked())
        self.convert_videos.setEnabled(self.include_videos.isChecked())

        problem = self.problem()
        self.continue_button.setEnabled(problem is None)
        self.footer_text.setText(problem or "")
        self.selection_changed.emit()

    def _is_checked(self, category: Category) -> bool:
        box = self.checks.get(category)
        return box is not None and box.isEnabled() and box.isChecked()

    def problem(self) -> str | None:
        """Why the user can't continue yet, in plain words (or None)."""
        chosen = [c for c in self.checks if self._is_checked(c)]
        if not chosen:
            return "Choose at least one thing to move."
        if Category.PHOTOS in chosen and self.photos_card.isVisibleTo(self) and not (
                self.include_photos.isChecked()
                                              or self.include_videos.isChecked()):
            return "Choose photos, videos or both, or untick Photos & videos."
        if self.limit_dates.isChecked() and self.date_from.date() > self.date_to.date():
            return "The start date is after the end date."
        return None

    # Reading the choice -----------------------------------------------------------------

    def selection(self) -> Selection:
        categories = frozenset(c for c in self.checks if self._is_checked(c))
        limit = self.limit_dates.isChecked()
        options = PhotoOptions(
            include_photos=self.include_photos.isChecked(),
            include_videos=self.include_videos.isChecked(),
            date_from=_to_date(self.date_from.date()) if limit else None,
            date_to=_to_date(self.date_to.date()) if limit else None,
            heic_to_jpg=self.heic_to_jpg.isChecked(),
            prefer_edited=self.prefer_edited.isChecked(),
            keep_originals_too=self.prefer_edited.isChecked() and self.keep_originals.isChecked(),
            include_live_motion=self.live_motion.isEnabled() and self.live_motion.isChecked(),
            convert_videos=self.convert_videos.isEnabled() and self.convert_videos.isChecked(),
        )
        return Selection(categories, options)


def _to_date(value: QDate) -> date:
    return date(value.year(), value.month(), value.day())

