"""Toolkit tab (Android only): turn off or remove preinstalled apps, opt-in, with a restore
list. All the safety rules live in :mod:`phonebridge.services.bloatware_service`."""

from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from phonebridge.domain import bloatware
from phonebridge.domain.guidance import Guidance, PhoneBridgeError
from phonebridge.services.bloatware_service import (
    BloatwareService,
    Candidate,
    ChangeResult,
    RestoreEntry,
)
from phonebridge.services.device_info_service import PhoneRef
from phonebridge.ui import theme
from phonebridge.ui.theme import Tone
from phonebridge.ui.widgets import Card, GuidanceBanner, label, styled
from phonebridge.ui.workers import Task

log = logging.getLogger(__name__)

READ_FAILED = Guidance("Couldn't read the phone's apps",
                       "Check the phone is plugged in and unlocked, then click Refresh.")
WHAT = {"disable": "Turned off", "uninstall": "Removed for this user"}


class BloatwarePanel(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, theme.SPACE_4, 0, 0)
        layout.setSpacing(theme.SPACE_4)

        self.intro = GuidanceBanner()
        self.intro.show_guidance(bloatware.OPT_IN, Tone.INFO)
        layout.addWidget(self.intro)
        self.opt_in = QCheckBox("I understand. Show me the preinstalled apps I can turn off.")
        layout.addWidget(self.opt_in)

        self.apps_card = Card("Preinstalled apps")
        self.apps_card.content.addWidget(label(bloatware.SPACE_NOTE, "caption", wrap=True))
        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search by app ID")
        self.search.setAccessibleName("Search preinstalled apps")
        top.addWidget(self.search, 1)
        self.apps_card.content.addLayout(top)
        self.table = QTreeWidget()
        self.table.setHeaderLabels(["App", "Now", "Note"])
        self.table.setRootIsDecorated(False)
        self.table.setColumnWidth(0, 320)
        self.table.setColumnWidth(1, 90)
        self.table.setMinimumHeight(200)
        self.table.setAccessibleName("Preinstalled apps; tick each app to change")
        self.apps_card.content.addWidget(self.table)
        row = QHBoxLayout()
        row.addWidget(label("For each ticked app:", "body"))
        self.action = QComboBox()
        self.action.setAccessibleName("What to do with the ticked apps")
        row.addWidget(self.action)
        self.change_button = QPushButton("Change ticked apps…")
        styled(self.change_button, "primary")
        self.change_button.setEnabled(False)
        row.addWidget(self.change_button)
        row.addStretch(1)
        self.apps_card.content.addLayout(row)
        self.action_note = label("", "caption", wrap=True)
        self.apps_card.content.addWidget(self.action_note)
        self.apps_card.setVisible(False)
        layout.addWidget(self.apps_card)

        self.restore_card = Card("Restore list")
        self.restore_card.content.addWidget(label(
            "Everything PhoneBridge changed on this phone. Bring any app back here, or with a "
            "factory reset.", "body", wrap=True))
        self.restore_table = QTreeWidget()
        self.restore_table.setHeaderLabels(["App", "What was done", "When"])
        self.restore_table.setRootIsDecorated(False)
        self.restore_table.setColumnWidth(0, 320)
        self.restore_table.setColumnWidth(1, 170)
        self.restore_table.setMinimumHeight(100)
        self.restore_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.restore_table.setAccessibleName("Apps PhoneBridge changed")
        self.restore_card.content.addWidget(self.restore_table)
        row = QHBoxLayout()
        self.restore_button = QPushButton("Restore selected")
        self.restore_all_button = QPushButton("Restore all")
        row.addWidget(self.restore_button)
        row.addWidget(self.restore_all_button)
        row.addStretch(1)
        self.restore_card.content.addLayout(row)
        layout.addWidget(self.restore_card)

        self.status = label("", "body-muted", wrap=True)
        layout.addWidget(self.status)
        self.result = GuidanceBanner()
        layout.addWidget(self.result)
        layout.addStretch(1)

        self.candidates: list[Candidate] = []
        self.search.textChanged.connect(lambda _t: self._fill())
        self.table.itemChanged.connect(lambda _i, _c: self._update_button())
        self.action.currentIndexChanged.connect(lambda _i: self._update_note())

    def set_actions(self, actions: list[bloatware.Action]) -> None:
        self.action.clear()
        for a in actions:
            self.action.addItem(a.label, a.key)
        self._update_note()

    def _update_note(self) -> None:
        action = bloatware.ACTIONS.get(self.action.currentData())
        self.action_note.setText(action.explanation if action else "")
        if self.action.count() == 1:
            self.action_note.setText(self.action_note.text() + " \"Remove for this user\" "
                                     "needs Android 8 or newer.")

    def show_candidates(self, candidates: list[Candidate]) -> None:
        self.candidates = candidates
        self._fill()

    def _fill(self) -> None:
        ticked = set(self.ticked())
        self.table.blockSignals(True)
        self.table.clear()
        text = self.search.text().strip().lower()
        for c in self.candidates:
            if text and text not in c.package.lower():
                continue
            item = QTreeWidgetItem([c.package, "Off" if c.turned_off else "On",
                                    f"Commonly turned off: {c.hint}" if c.hint else ""])
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(0, Qt.CheckState.Checked if c.package in ticked
                               else Qt.CheckState.Unchecked)
            item.setData(0, Qt.ItemDataRole.UserRole, c.package)
            self.table.addTopLevelItem(item)
        self.table.blockSignals(False)
        self._ticked_hidden = ticked - {self.table.topLevelItem(i).data(
            0, Qt.ItemDataRole.UserRole) for i in range(self.table.topLevelItemCount())}
        self._update_button()

    def ticked(self) -> list[str]:
        shown = [self.table.topLevelItem(i) for i in range(self.table.topLevelItemCount())]
        found = [i.data(0, Qt.ItemDataRole.UserRole) for i in shown
                 if i.checkState(0) == Qt.CheckState.Checked]
        return found + sorted(getattr(self, "_ticked_hidden", set()))

    def tick(self, package: str) -> None:
        for i in range(self.table.topLevelItemCount()):
            item = self.table.topLevelItem(i)
            if item.data(0, Qt.ItemDataRole.UserRole) == package:
                item.setCheckState(0, Qt.CheckState.Checked)

    def _update_button(self) -> None:
        count = len(self.ticked())
        self.change_button.setEnabled(count > 0)
        self.change_button.setText(f"Change {count} ticked app{'s' if count != 1 else ''}…"
                                   if count else "Change ticked apps…")

    def show_restore_list(self, entries: list[RestoreEntry]) -> None:
        self.restore_table.clear()
        for e in entries:
            item = QTreeWidgetItem([e.package, WHAT.get(e.action, e.action),
                                    e.date.replace("T", " ")[:16]])
            item.setData(0, Qt.ItemDataRole.UserRole, e)
            self.restore_table.addTopLevelItem(item)
        self.restore_card.setVisible(bool(entries))
        self.restore_all_button.setEnabled(bool(entries))

    def selected_entries(self) -> list[RestoreEntry]:
        return [i.data(0, Qt.ItemDataRole.UserRole) for i in self.restore_table.selectedItems()]


def summary(results: list[ChangeResult], done: Guidance) -> tuple[Guidance, Tone]:
    failed = [r for r in results if not r.ok]
    if not failed:
        return done, Tone.SUCCESS
    lines = tuple(f"{r.package}: {r.reason}" for r in failed)
    changed = len(results) - len(failed)
    message = (f"{changed} changed, {len(failed)} not. " if changed else "") + \
        bloatware.SOME_FAILED.message
    return Guidance(bloatware.SOME_FAILED.title, message, lines), Tone.WARNING


class BloatwareFlow(QObject):
    def __init__(self, panel: BloatwarePanel, service: BloatwareService,
                 confirm: Callable[[str, str], bool]):
        super().__init__(panel)
        self.panel = panel
        self.service = service
        self.confirm = confirm
        self.phone: PhoneRef | None = None
        self.sdk = 0
        self._task: Task | None = None
        panel.opt_in.toggled.connect(self._opted)
        panel.change_button.clicked.connect(self.change)
        panel.restore_button.clicked.connect(lambda: self.restore(panel.selected_entries()))
        panel.restore_all_button.clicked.connect(self.restore_all)

    @property
    def busy(self) -> bool:
        return self._task is not None

    def show_phone(self, phone: PhoneRef | None) -> None:
        if phone is not None and phone.kind != "android":
            phone = None
        self.phone = phone
        self.panel.result.show_guidance(None)
        self.refresh()

    def _opted(self, on: bool) -> None:
        self.panel.apps_card.setVisible(on)
        self.refresh()

    def _show_restore_list(self) -> None:
        serial = self.phone.id if self.phone else None
        self.panel.show_restore_list(self.service.restore_list.pending(serial)
                                     if serial else [])

    def refresh(self) -> None:
        phone = self.phone
        self._show_restore_list()
        if phone is None or self._task is not None or not self.panel.opt_in.isChecked():
            return
        self.panel.status.setText("Reading the preinstalled apps…")

        def work(_p):
            return self.service.phone_sdk(phone.id), self.service.candidates(phone.id)

        self._run(work, lambda r: self._read(phone, r))

    def _read(self, phone: PhoneRef, result) -> None:
        if phone != self.phone:
            self.refresh()
            return
        self.sdk, candidates = result
        self.panel.set_actions(self.service.actions_for(self.sdk))
        self.panel.show_candidates(candidates)
        self.panel.status.setText(f"{len(candidates)} preinstalled apps can be changed. Apps "
                                  "the phone needs aren't listed.")

    def _run(self, work, done) -> None:
        task = Task(work, self)
        task.succeeded.connect(lambda r: (self._finished(), done(r)))
        task.failed.connect(lambda e: (self._finished(), self._failed(e)))
        task.finished.connect(task.deleteLater)
        self._task = task
        for b in (self.panel.change_button, self.panel.restore_button,
                  self.panel.restore_all_button):
            b.setEnabled(False)
        task.start()

    def _finished(self) -> None:
        self._task = None
        self.panel.restore_button.setEnabled(True)
        self.panel._update_button()
        self._show_restore_list()

    def _failed(self, exc: Exception) -> None:
        log.warning("Bloatware remover: %s", exc)
        self.panel.status.setText("")
        item = exc.guidance if isinstance(exc, PhoneBridgeError) else READ_FAILED
        self.panel.result.show_guidance(item, Tone.WARNING)

    def change(self) -> None:
        phone, packages = self.phone, self.panel.ticked()
        if phone is None or not packages or self._task is not None:
            return
        action = bloatware.ACTIONS[self.panel.action.currentData()]
        listed = "\n".join(f"  • {p}" for p in packages)
        if not self.confirm(
                f"{action.label}: {len(packages)} app(s)?",
                f"On {phone.label}, PhoneBridge will {action.label.lower()} only these apps, "
                f"one at a time:\n\n{listed}\n\n{action.explanation}\n\nEach one is saved in "
                "the restore list on this PC."):
            return
        choices = [(p, action.key) for p in packages]
        service, sdk = self.service, self.sdk
        self.panel.status.setText(f"Changing {len(packages)} app(s)…")
        self._run(lambda _p: service.change(phone.id, phone.label, sdk, choices,
                                            user_confirmed=True),
                  lambda results: self._done(results, bloatware.CHANGED))

    def _done(self, results: list[ChangeResult], done: Guidance) -> None:
        self.panel.status.setText("")
        self.panel.result.show_guidance(*summary(results, done))
        self.panel._ticked_hidden = set()
        self.refresh()

    def restore_all(self) -> None:
        self.restore(list(self.service.restore_list.pending(self.phone.id if self.phone
                                                            else None)))

    def restore(self, entries: list[RestoreEntry]) -> None:
        phone = self.phone
        if phone is None or not entries or self._task is not None:
            return
        listed = "\n".join(f"  • {e.package}" for e in entries)
        if not self.confirm(f"Bring back {len(entries)} app(s)?",
                            f"These apps come back on {phone.label} as they came from the "
                            f"factory:\n\n{listed}"):
            return
        ordered = list(reversed(entries))  # Undo the newest change first.
        self.panel.status.setText("Bringing the apps back…")
        self._run(lambda _p: self.service.restore(phone.id, ordered, user_confirmed=True),
                  lambda results: self._done(results, bloatware.RESTORED))

    def wait(self, ms: int = 10_000) -> None:
        if self._task is not None:
            self._task.wait(ms)
