"""Step 5: copying to the Android phone, with progress, stop and resume."""

from __future__ import annotations

from enum import Enum

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QProgressBar, QWidget

from phonebridge.domain.guidance import Guidance
from phonebridge.ui import theme
from phonebridge.ui.screens.base import Screen
from phonebridge.ui.theme import Tone
from phonebridge.ui.widgets import Card, GuidanceBanner, label


class TransferStage(Enum):
    RUNNING = "running"
    STOPPING = "stopping"
    INTERRUPTED = "interrupted"


class TransferScreen(Screen):
    stop_clicked = Signal()
    resume_clicked = Signal()
    results_clicked = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(
            "Copying to your Android phone",
            "Every file is checked after it's copied. You can keep using your PC meanwhile.",
            parent,
        )
        self.progress_card = Card("Copying")
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setAccessibleName("Transfer progress")
        self.counts = label("", "value")
        self.current = label("", "body-muted")
        self.eta = label("", "caption")
        for widget in (self.progress, self.counts, self.current, self.eta):
            self.progress_card.content.addWidget(widget)
        self.body.addWidget(self.progress_card)
        self.body.addSpacing(theme.SPACE_3)

        self.banner = GuidanceBanner()
        self.body.addWidget(self.banner)
        self.body.addSpacing(theme.SPACE_3)
        self.body.addWidget(label(
            "Keep both phones plugged in and the Android phone unlocked. Stopping is safe: "
            "everything copied so far stays on the phone, and you can carry on later.",
            "caption", wrap=True))
        self.finish_body()

        self.results_button = self.add_footer_button("See what was copied")
        self.results_button.clicked.connect(self.results_clicked)
        self.stop_button = self.add_footer_button("Stop")
        self.stop_button.clicked.connect(self.stop_clicked)
        self.resume_button = self.add_footer_button("Resume", primary=True)
        self.resume_button.clicked.connect(self.resume_clicked)
        self.set_stage(TransferStage.RUNNING)

    def set_stage(self, stage: TransferStage) -> None:
        self.stage = stage
        self.stop_button.setVisible(stage is not TransferStage.INTERRUPTED)
        self.stop_button.setEnabled(stage is TransferStage.RUNNING)
        self.resume_button.setVisible(stage is TransferStage.INTERRUPTED)
        self.results_button.setVisible(stage is TransferStage.INTERRUPTED)
        if stage is not TransferStage.INTERRUPTED:
            self.banner.show_guidance(None)
        self.progress_card.heading.setText(
            "Paused" if stage is TransferStage.INTERRUPTED else "Copying")
        self.footer_text.setText({
            TransferStage.RUNNING: "Copying…",
            TransferStage.STOPPING: "Stopping after the current file…",
            TransferStage.INTERRUPTED: "Paused. Nothing copied so far is lost.",
        }[stage])

    def set_progress(self, fraction: float, counts: str, current: str, eta: str) -> None:
        self.progress.setValue(int(max(0.0, min(1.0, fraction)) * 1000))
        self.counts.setText(counts)
        self.current.setText(f"Now copying: {current}" if current else "Finishing up…")
        self.eta.setText(eta)

    def show_interrupted(self, item: Guidance) -> None:
        self.set_stage(TransferStage.INTERRUPTED)
        self.banner.show_guidance(item, Tone.WARNING)
        self.eta.setText("")
        self.current.setText("")
