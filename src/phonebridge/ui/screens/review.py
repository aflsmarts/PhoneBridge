"""Step 4: a summary of exactly what will happen, before anything touches the Android phone."""

from __future__ import annotations

from enum import Enum

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QGridLayout, QWidget

from phonebridge.domain.guidance import Guidance
from phonebridge.ui import theme
from phonebridge.ui.screens.base import Screen
from phonebridge.ui.theme import Tone
from phonebridge.ui.transfer_presenter import ReviewRow
from phonebridge.ui.widgets import Card, GuidanceBanner, clear_layout, divider, label


class ReviewStage(Enum):
    PLANNING = "planning"
    READY = "ready"
    BLOCKED = "blocked"


class ReviewScreen(Screen):
    back_clicked = Signal()
    start_clicked = Signal()
    check_again_clicked = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(
            "Review and start",
            "Here's what PhoneBridge will copy. Files that are already on the Android phone "
            "are skipped, and nothing there is replaced or deleted.",
            parent,
        )
        self.route_card = Card()
        route = QGridLayout()
        route.setHorizontalSpacing(theme.SPACE_4)
        route.setVerticalSpacing(theme.SPACE_2)
        route.setColumnStretch(1, 1)
        self.from_value = label("", "value", wrap=True)
        self.to_value = label("", "value", wrap=True)
        route.addWidget(label("From", "key"), 0, 0)
        route.addWidget(self.from_value, 0, 1)
        route.addWidget(label("To", "key"), 1, 0)
        route.addWidget(self.to_value, 1, 1)
        self.route_card.content.addLayout(route)
        self.body.addWidget(self.route_card)
        self.body.addSpacing(theme.SPACE_3)

        self.plan_card = Card("What will be copied")
        self._rows = QGridLayout()
        self._rows.setHorizontalSpacing(theme.SPACE_6)
        self._rows.setVerticalSpacing(theme.SPACE_3)
        self._rows.setColumnStretch(1, 1)
        self.plan_card.content.addLayout(self._rows)
        self.plan_card.content.addWidget(divider())
        self.space_label = label("", "body-muted", wrap=True)
        self.resume_label = label("", "body-muted", wrap=True)
        self.plan_card.content.addWidget(self.space_label)
        self.plan_card.content.addWidget(self.resume_label)
        self.body.addWidget(self.plan_card)
        self.body.addSpacing(theme.SPACE_3)

        self.banner = GuidanceBanner()
        self.banner.action_clicked.connect(self.check_again_clicked)
        self.body.addWidget(self.banner)
        self.body.addSpacing(theme.SPACE_3)

        self.body.addWidget(label(
            "Keep both phones plugged in and the Android phone unlocked while copying. If a "
            "cable comes out, plug it back in and PhoneBridge carries on where it stopped.",
            "caption", wrap=True))
        self.finish_body()

        self.back_button = self.add_footer_button("Back")
        self.back_button.clicked.connect(self.back_clicked)
        self.start_button = self.add_footer_button("Start copying", primary=True)
        self.start_button.clicked.connect(self.start_clicked)
        self.set_stage(ReviewStage.PLANNING)

    def set_stage(self, stage: ReviewStage) -> None:
        self.stage = stage
        self.start_button.setEnabled(stage is ReviewStage.READY)
        self.back_button.setEnabled(stage is not ReviewStage.PLANNING)
        self.plan_card.setVisible(stage is not ReviewStage.PLANNING)
        self.footer_text.setText({
            ReviewStage.PLANNING: "Getting everything ready…",
            ReviewStage.READY: "Ready to copy.",
            ReviewStage.BLOCKED: "Free up space on the Android phone to continue.",
        }[stage])

    def render(self, source: str, destination: str, rows: list[ReviewRow], space: str,
               resume_note: str | None) -> None:
        self.from_value.setText(source)
        self.to_value.setText(destination)
        clear_layout(self._rows)
        for i, row in enumerate(rows):
            self._rows.addWidget(label(row.title, "row-title"), i, 0, Qt.AlignmentFlag.AlignTop)
            self._rows.addWidget(label(row.detail, "value", wrap=True), i, 1)
        if not rows:
            self._rows.addWidget(label("Nothing to copy with these choices.", "body-muted"), 0, 0)
        self.space_label.setText(space)
        self.resume_label.setText(resume_note or "")
        self.resume_label.setVisible(bool(resume_note))

    def show_guidance(self, item: Guidance | None, tone: Tone = Tone.WARNING,
                      action: str | None = None) -> None:
        self.banner.show_guidance(item, tone, action)
