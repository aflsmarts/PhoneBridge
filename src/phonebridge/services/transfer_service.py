"""Moving the chosen data from an opened iPhone backup to the Android phone."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from phonebridge.backup.categories import Category
from phonebridge.backup.session import OpenedBackup
from phonebridge.domain import guidance
from phonebridge.domain.guidance import PhoneBridgeError
from phonebridge.transfer.engine import NotEnoughSpace, TransferEngine, TransferInterrupted
from phonebridge.transfer.journal import Journal
from phonebridge.transfer.models import ItemStatus, Progress, TransferReport
from phonebridge.transfer.plan import Selection, TransferPlan, build_plan
from phonebridge.transfer.target import TransferTarget

log = logging.getLogger(__name__)


class LowStorage(PhoneBridgeError):
    def __init__(self, needed: int, free: int):
        super().__init__(guidance.LOW_ANDROID_STORAGE, f"need {needed}, free {free}")
        self.needed = needed
        self.free = free


@dataclass
class TransferOutcome:
    report: TransferReport
    contacts_import_opened: bool | None = None  # None: no contacts were copied this time.


class TransferService:
    def __init__(self, work_dir: Path):
        self.work_dir = work_dir

    def journal_for(self, backup_id: str, phone_serial: str) -> Journal:
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in f"{backup_id}-{phone_serial}")
        return Journal(self.work_dir / "transfers" / f"{safe}.jsonl")

    def plan(self, opened: OpenedBackup, selection: Selection) -> TransferPlan:
        plan = build_plan(opened.backup, selection, self.work_dir / "staging")
        log.info("Planned %d items, about %d bytes", len(plan.items), plan.total_bytes)
        return plan

    def check_space(self, plan: TransferPlan, target: TransferTarget, journal: Journal) -> None:
        engine = TransferEngine(target, journal, self.work_dir / "staging")
        try:
            engine.check_space(plan.items)
        except NotEnoughSpace as exc:
            raise LowStorage(exc.needed, exc.free) from exc

    def run(
        self,
        plan: TransferPlan,
        target: TransferTarget,
        journal: Journal,
        progress: Callable[[Progress], None] = lambda _p: None,
        cancel: threading.Event | None = None,
    ) -> TransferOutcome:
        """Copy everything. Raises :class:`TransferInterrupted` if the phone goes away."""
        self.check_space(plan, target, journal)
        engine = TransferEngine(target, journal, self.work_dir / "staging")
        report = engine.run(plan.items, progress, cancel)
        outcome = TransferOutcome(report)
        contacts = [r for r in report.results
                    if r.category is Category.CONTACTS and r.status is not ItemStatus.FAILED]
        opener = getattr(target, "open_contacts_import", None)
        if contacts and contacts[0].dest_path and opener is not None:
            outcome.contacts_import_opened = opener(contacts[0].dest_path)
        return outcome


__all__ = ["LowStorage", "TransferInterrupted", "TransferOutcome", "TransferService"]
