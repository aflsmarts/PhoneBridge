"""Toolkit tab: tidy up copies on the PC (never a phone). Duplicate photos are moved to a
review folder after confirming, never deleted; contacts cleanup writes a new .vcf and keeps
the original."""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from phonebridge.backup.categories import format_size
from phonebridge.domain.guidance import Guidance
from phonebridge.services.contacts_cleanup import CleanupResult, clean_contacts
from phonebridge.services.duplicates import (
    REVIEW_FOLDER,
    DuplicateScan,
    find_duplicates,
    move_to_review,
    put_back,
)
from phonebridge.ui import theme
from phonebridge.ui.theme import Tone
from phonebridge.ui.widgets import Card, GuidanceBanner, label, styled
from phonebridge.ui.workers import Task

log = logging.getLogger(__name__)


class PcCleanupPanel(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, theme.SPACE_4, 0, 0)
        layout.setSpacing(theme.SPACE_4)
        layout.addWidget(label("These work on copies on this PC, such as a backup PhoneBridge "
                               "made. Nothing on a phone is touched.", "body-muted", wrap=True))

        self.dupes_card = Card("Duplicate photos and videos")
        self.dupes_card.content.addWidget(label(
            "Finds files that are exactly the same (same size and same contents). One copy "
            f"stays where it is; the others are moved to a \"{REVIEW_FOLDER}\" folder for you "
            "to look through. Nothing is deleted.", "body", wrap=True))
        row = QHBoxLayout()
        self.scan_button = QPushButton("Choose a folder and look…")
        styled(self.scan_button, "primary")
        self.move_button = QPushButton("Move extra copies to review")
        self.move_button.setVisible(False)
        self.put_back_button = QPushButton("Put them back")
        styled(self.put_back_button, "link")
        self.put_back_button.setVisible(False)
        row.addWidget(self.scan_button)
        row.addWidget(self.move_button)
        row.addWidget(self.put_back_button)
        row.addStretch(1)
        self.dupes_card.content.addLayout(row)
        self.dupes_status = label("", "body-muted", wrap=True)
        self.dupes_card.content.addWidget(self.dupes_status)
        layout.addWidget(self.dupes_card)

        self.contacts_card = Card("Merge duplicate contacts")
        self.contacts_card.content.addWidget(label(
            "Opens a contacts file (.vcf) and merges cards with the same phone number, email "
            "or full name, keeping every number and detail. It saves a new \"(cleaned)\" file "
            "next to it and doesn't change the original.", "body", wrap=True))
        self.contacts_button = QPushButton("Choose a .vcf file…")
        self.contacts_card.content.addWidget(self.contacts_button,
                                             alignment=Qt.AlignmentFlag.AlignLeft)
        self.contacts_status = label("", "body-muted", wrap=True)
        self.contacts_card.content.addWidget(self.contacts_status)
        layout.addWidget(self.contacts_card)

        self.result = GuidanceBanner()
        layout.addWidget(self.result)
        layout.addStretch(1)


class PcCleanupFlow(QObject):
    def __init__(self, panel: PcCleanupPanel, choose_folder: Callable[[str], Path | None],
                 choose_vcf: Callable[[], Path | None], confirm: Callable[[str, str], bool]):
        super().__init__(panel)
        self.panel = panel
        self.choose_folder = choose_folder
        self.choose_vcf = choose_vcf
        self.confirm = confirm
        self.scan: DuplicateScan | None = None
        self.root: Path | None = None
        self._task: Task | None = None
        panel.scan_button.clicked.connect(self.look)
        panel.move_button.clicked.connect(self.move)
        panel.put_back_button.clicked.connect(self.put_back)
        panel.contacts_button.clicked.connect(self.clean)

    @property
    def busy(self) -> bool:
        return self._task is not None

    def show_phone(self, _phone) -> None:
        pass

    def refresh(self) -> None:
        pass

    def _run(self, work, done) -> None:
        task = Task(work, self)
        task.succeeded.connect(lambda r: (self._end(), done(r)))
        task.failed.connect(lambda e: (self._end(), self._failed(e)))
        task.finished.connect(task.deleteLater)
        self._task = task
        for b in (self.panel.scan_button, self.panel.move_button, self.panel.contacts_button,
                  self.panel.put_back_button):
            b.setEnabled(False)
        task.start()

    def _end(self) -> None:
        self._task = None
        for b in (self.panel.scan_button, self.panel.move_button, self.panel.contacts_button,
                  self.panel.put_back_button):
            b.setEnabled(True)

    def _failed(self, exc: Exception) -> None:
        log.warning("PC clean-up: %s", exc)
        self.panel.result.show_guidance(Guidance("That didn't finish", str(exc)), Tone.WARNING)

    def look(self) -> None:
        root = self.choose_folder("Choose the folder with the photos")
        if root is None or self._task is not None:
            return
        self.root = root
        self.panel.result.show_guidance(None)
        self.panel.move_button.setVisible(False)
        self.panel.dupes_status.setText("Looking for duplicates…")
        self._run(lambda p: find_duplicates(root, lambda d, t: p(100 * d / max(t, 1))),
                  self._looked)

    def _looked(self, scan: DuplicateScan) -> None:
        self.scan = scan
        self.panel.put_back_button.setVisible((scan.root / REVIEW_FOLDER).is_dir())
        if not scan.groups:
            self.panel.dupes_status.setText(f"No duplicates among {scan.scanned} files.")
            return
        top = ", ".join(f"{g.keep.name} ×{len(g.extras) + 1}" for g in scan.groups[:3])
        self.panel.dupes_status.setText(
            f"{scan.extra_count} extra copies in {len(scan.groups)} groups, using "
            f"{format_size(scan.wasted)}. For example: {top}.")
        self.panel.move_button.setText(f"Move {scan.extra_count} extra copies to review…")
        self.panel.move_button.setVisible(True)

    def move(self) -> None:
        scan = self.scan
        if scan is None or not scan.groups or self._task is not None:
            return
        if not self.confirm(
                "Move the extra copies?",
                f"{scan.extra_count} files will be moved into \"{REVIEW_FOLDER}\" inside "
                f"{scan.root}. One copy of each stays where it is. Nothing is deleted, and "
                "\"Put them back\" undoes it."):
            return
        self._run(lambda _p: move_to_review(scan, user_confirmed=True), self._moved)

    def _moved(self, review: Path) -> None:
        self.panel.move_button.setVisible(False)
        self.panel.put_back_button.setVisible(True)
        self.panel.dupes_status.setText(
            f"Moved to {review}. Look through them, then delete that folder yourself if "
            "you don't need them.")
        self.scan = None

    def put_back(self) -> None:
        root = self.root
        if root is None or self._task is not None:
            return
        self._run(lambda _p: put_back(root), lambda n: self.panel.dupes_status.setText(
            f"Put {n} file(s) back where they were."))

    def clean(self) -> None:
        source = self.choose_vcf()
        if source is None or self._task is not None:
            return
        self.panel.contacts_status.setText("Merging…")
        self._run(lambda _p: clean_contacts(source), self._cleaned)

    def _cleaned(self, result: CleanupResult) -> None:
        merged = len(result.merged_groups)
        examples = "; ".join(" + ".join(dict.fromkeys(g)) for g in result.merged_groups[:3])
        self.panel.contacts_status.setText(
            f"{result.before} contacts became {result.after} ({merged} merged"
            + (f", e.g. {examples}" if examples else "") + f"). Saved as {result.output.name}; "
            "the original is unchanged. Import the new file on the phone when you're ready.")

    def wait(self, ms: int = 10_000) -> None:
        if self._task is not None:
            self._task.wait(ms)
