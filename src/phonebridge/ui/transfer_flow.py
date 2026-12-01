"""Drives steps 3 to 6: choose, review, transfer and results.

The flow owns the background tasks and the state between screens; the screens only
render what they're given and emit what the user clicked. Everything that touches the
outside world (the phone, dialogs, the file system) comes in through :class:`TransferHooks`,
so the whole flow runs in tests against simulated phones.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from phonebridge.backup.session import OpenedBackup
from phonebridge.devices.adb import AdbError
from phonebridge.domain import guidance
from phonebridge.domain.devices import AndroidInfo
from phonebridge.domain.guidance import PhoneBridgeError
from phonebridge.services.transfer_service import (
    LowStorage,
    TransferInterrupted,
    TransferOutcome,
    TransferService,
)
from phonebridge.transfer.calendar import CALENDAR_FILE_NAME
from phonebridge.transfer.engine import TransferEngine
from phonebridge.transfer.journal import Journal
from phonebridge.transfer.models import ItemStatus, Progress, TransferReport
from phonebridge.transfer.photos import PhotoOptions
from phonebridge.transfer.plan import Selection, TransferPlan
from phonebridge.transfer.report import write_html_report
from phonebridge.transfer.target import DeviceDisconnected, StorageFull
from phonebridge.transfer.whatsapp_archive import MESSAGES_STYLE, WHATSAPP_STYLE
from phonebridge.ui.screens.choose import ChooseScreen
from phonebridge.ui.screens.done import DoneScreen
from phonebridge.ui.screens.review import ReviewScreen, ReviewStage
from phonebridge.ui.screens.transfer import TransferScreen, TransferStage
from phonebridge.ui.theme import Tone
from phonebridge.ui.transfer_presenter import (
    backup_note,
    choice_rows,
    device_line,
    eta_text,
    heic_hint,
    progress_text,
    results_model,
    resume_note,
    review_rows,
    space_line,
    where_rows,
)
from phonebridge.ui.workers import Task

log = logging.getLogger(__name__)

STEP_CHOOSE, STEP_REVIEW, STEP_TRANSFER, STEP_DONE = 2, 3, 4, 5


@dataclass
class TransferHooks:
    """What the flow needs from outside; replaced by fakes or simulators in tests."""

    make_target: Callable[[AndroidInfo], object]  # -> TransferTarget for that phone
    confirm: Callable[[str, str], bool]
    set_device_polling: Callable[[bool], None]
    open_path: Callable[[Path], None]
    delete_backup: Callable[[OpenedBackup], None]  # Closes and deletes the PC copy.
    reports_dir: Path
    show_whatsapp_guide: Callable[[AndroidInfo | None], None] = lambda _android: None


@dataclass
class _Prepared:
    plan: TransferPlan
    target: object
    journal: Journal
    free: int | None
    done_before: int
    problem: PhoneBridgeError | None


class TransferFlow(QObject):
    navigate = Signal(int)
    back_to_backup = Signal()
    finished = Signal()

    def __init__(self, choose: ChooseScreen, review: ReviewScreen, transfer: TransferScreen,
                 done: DoneScreen, service: TransferService, hooks: TransferHooks):
        super().__init__(choose)
        self.choose, self.review, self.transfer, self.done = choose, review, transfer, done
        self.service = service
        self.hooks = hooks
        self.opened: OpenedBackup | None = None
        self.android: AndroidInfo | None = None
        self.selection: Selection | None = None
        self.prepared: _Prepared | None = None
        self.report: TransferReport | None = None
        self.outcome: TransferOutcome | None = None
        self.report_path: Path | None = None
        self._task: Task | None = None
        self._cancel = threading.Event()
        self._started_at = 0.0

        choose.back_clicked.connect(self.back_to_backup)
        choose.continue_clicked.connect(self.review_choice)
        choose.whatsapp_guide_clicked.connect(lambda: hooks.show_whatsapp_guide(self.android))
        done.whatsapp_guide_clicked.connect(lambda: hooks.show_whatsapp_guide(self.android))
        review.back_clicked.connect(lambda: self.navigate.emit(STEP_CHOOSE))
        review.check_again_clicked.connect(self.review_choice)
        review.start_clicked.connect(self.start)
        transfer.stop_clicked.connect(self.stop)
        transfer.resume_clicked.connect(self.resume)
        transfer.results_clicked.connect(self._show_partial_results)
        done.open_report_clicked.connect(self.open_report)
        done.open_contacts_clicked.connect(self.reopen_contacts_import)
        done.open_calendar_clicked.connect(self.open_calendar_import)
        done.delete_backup_clicked.connect(self.delete_backup)
        done.move_more_clicked.connect(lambda: self.navigate.emit(STEP_CHOOSE))
        done.finish_clicked.connect(self.finished)

    # Helpers ----------------------------------------------------------------------------

    def _run(self, work, on_success, on_failure, on_progress=None) -> Task:
        task = Task(work, self)
        task.succeeded.connect(on_success)
        task.failed.connect(on_failure)
        if on_progress:
            task.progress.connect(on_progress)
        task.finished.connect(lambda: self._forget(task))
        self._task = task
        task.start()
        return task

    def _forget(self, task: Task) -> None:
        if self._task is task:
            self._task = None
        task.deleteLater()

    def wait(self, ms: int = 60_000) -> None:
        if self._task is not None:
            self._task.wait(ms)

    @property
    def busy(self) -> bool:
        return self._task is not None and self._task.isRunning()

    # Step 3: choose ---------------------------------------------------------------------

    def begin(self, opened: OpenedBackup, android: AndroidInfo) -> None:
        self.opened, self.android = opened, android
        self.choose.render(choice_rows(opened.stats, opened.kind), heic_hint(android),
                           PhotoOptions.defaults_for(android.sdk),
                           photo_options=opened.kind == "iphone-backup")
        if opened.kind == "android":
            self.choose.whatsapp_banner.show_guidance(guidance.ANDROID_TO_ANDROID_OTHER_DATA,
                                                      Tone.INFO)
        self.navigate.emit(STEP_CHOOSE)

    def update_android(self, android: AndroidInfo | None) -> None:
        """The device poller saw the Android phone (again). Same phone: keep going."""
        if android is not None and self.android is not None and android.serial == self.android.serial:
            self.android = android

    # Step 4: review ---------------------------------------------------------------------

    def review_choice(self) -> None:
        if self.opened is None or self.android is None or self.busy:
            return
        self.selection = self.choose.selection()
        self.prepared = None
        self.review.show_guidance(None)
        self.review.set_stage(ReviewStage.PLANNING)
        self.navigate.emit(STEP_REVIEW)
        opened, android, selection = self.opened, self.android, self.selection
        self._run(lambda _p: self._prepare(opened, android, selection),
                  self._on_prepared, self._on_prepare_failed)

    def _prepare(self, opened: OpenedBackup, android: AndroidInfo,
                 selection: Selection) -> _Prepared:  # worker thread
        plan = self.service.plan(opened, selection)
        target = self.hooks.make_target(android)
        journal = self.service.journal_for(opened.source_id, android.serial)
        try:
            free = target.free_bytes()
        except AdbError as exc:
            raise DeviceDisconnected(str(exc)) from exc
        engine = TransferEngine(target, journal, self.service.work_dir / "staging")
        done_before = len(plan.items) - len(engine.remaining(plan.items))
        problem = None
        try:
            self.service.check_space(plan, target, journal)
        except LowStorage as exc:
            problem = exc
        return _Prepared(plan, target, journal, free, done_before, problem)

    def _on_prepared(self, prepared: _Prepared) -> None:
        self.prepared = prepared
        assert self.opened is not None and self.android is not None and self.selection
        self.review.render(
            device_line(*self.opened.describe()),
            device_line(None, self.android.display_model, self.android.android_version, "Android"),
            review_rows(prepared.plan, self.selection.photos),
            space_line(prepared.plan, prepared.free),
            resume_note(prepared.done_before, len(prepared.plan.items)),
        )
        if prepared.problem is not None:
            self.review.show_guidance(prepared.problem.guidance, Tone.WARNING, "Check again")
            self.review.set_stage(ReviewStage.BLOCKED)
        elif not prepared.plan.items:
            self.review.set_stage(ReviewStage.BLOCKED)
            self.review.footer_text.setText("Nothing to copy. Go back and change your choices.")
        else:
            self.review.set_stage(ReviewStage.READY)

    def _on_prepare_failed(self, exc: Exception) -> None:
        if isinstance(exc, DeviceDisconnected):
            item = guidance.ANDROID_NOT_FOUND
        elif isinstance(exc, PhoneBridgeError):
            item = exc.guidance
        else:
            log.error("Couldn't prepare the transfer: %s", exc, exc_info=exc)
            item = guidance.TRANSFER_FAILED
        self.review.show_guidance(item, Tone.DANGER, "Check again")
        self.review.set_stage(ReviewStage.BLOCKED)

    # Step 5: transfer -------------------------------------------------------------------

    def start(self) -> None:
        prepared = self.prepared
        if prepared is None or self.busy:
            return
        self._cancel = threading.Event()
        self._started_at = time.monotonic()
        self.transfer.set_stage(TransferStage.RUNNING)
        self.transfer.set_progress(0.0, "", "", eta_text(0, 0))
        self.navigate.emit(STEP_TRANSFER)
        self.hooks.set_device_polling(False)
        cancel = self._cancel
        log.info("Transfer started: %d items", len(prepared.plan.items))
        self._run(
            lambda progress: self.service.run(prepared.plan, prepared.target, prepared.journal,
                                              progress, cancel),
            self._on_transfer_done,
            self._on_transfer_failed,
            on_progress=self._on_progress,
        )

    def _on_progress(self, progress: Progress) -> None:
        if not isinstance(progress, Progress):
            return
        elapsed = time.monotonic() - self._started_at
        self.transfer.set_progress(progress.fraction, progress_text(progress), progress.current,
                                   eta_text(progress.fraction, elapsed))

    def stop(self) -> None:
        if self.busy:
            log.info("User asked to stop the transfer")
            self._cancel.set()
            self.transfer.set_stage(TransferStage.STOPPING)

    def resume(self) -> None:
        log.info("Resuming the transfer")
        self.start()

    def _on_transfer_failed(self, exc: Exception) -> None:
        self.hooks.set_device_polling(True)
        if isinstance(exc, TransferInterrupted):
            self.report = exc.report
            reason = str(exc)
            item = (guidance.TRANSFER_STORAGE_FULL if reason == "storage full"
                    else guidance.TRANSFER_INTERRUPTED)
        elif isinstance(exc, LowStorage):
            item = exc.guidance
        elif isinstance(exc, StorageFull):
            item = guidance.TRANSFER_STORAGE_FULL
        elif isinstance(exc, DeviceDisconnected | AdbError):
            item = guidance.TRANSFER_INTERRUPTED
        else:
            log.error("Transfer failed unexpectedly: %s", exc, exc_info=exc)
            item = guidance.TRANSFER_FAILED
        self.transfer.show_interrupted(item)
        self.transfer.results_button.setVisible(self.report is not None)

    def _on_transfer_done(self, outcome: TransferOutcome) -> None:
        self.hooks.set_device_polling(True)
        self.outcome = outcome
        self.report = outcome.report
        self._show_results(outcome.report, outcome.contacts_import_opened)

    def _show_partial_results(self) -> None:
        if self.report is not None:
            self._show_results(self.report, None)

    # Step 6: results --------------------------------------------------------------------

    def _show_results(self, report: TransferReport, contacts_opened: bool | None) -> None:
        self.report_path = self._save_report(report)
        self.done.render(results_model(report), contacts_opened, self.report_path is not None)
        plan = self.prepared.plan if self.prepared else None

        def reached(item_id: str) -> bool:
            return any(r.item_id == item_id and r.status is not ItemStatus.FAILED
                       for r in report.results)

        self.done.show_where(where_rows(plan, report))
        calendar_on_phone = reached("calendar:ics")
        self.done.show_calendar(
            guidance.calendar_import(self._save_calendar_copy(plan)) if calendar_on_phone else None)
        self.done.show_messages(
            guidance.messages_archive_ready(plan.messages.folder)
            if plan and plan.messages and reached(f"{MESSAGES_STYLE.prefix}:index") else None)
        self.done.show_whatsapp(
            guidance.whatsapp_archive_ready(plan.whatsapp.folder)
            if plan and plan.whatsapp and reached(f"{WHATSAPP_STYLE.prefix}:index") else None)
        folder = self.opened.pc_folder if self.opened else None
        self.done.show_backup(backup_note(str(folder)) if folder and folder.exists() else None)
        self.navigate.emit(STEP_DONE)

    def _save_report(self, report: TransferReport) -> Path | None:
        source = self.opened.device_name if self.opened else "iPhone"
        destination = self.android.display_model if self.android else "Android phone"
        try:
            path = write_html_report(report, self.hooks.reports_dir, source, destination)
        except OSError as exc:
            log.warning("Couldn't save the report: %s", exc)
            return None
        log.info("Report saved to %s", path)
        return path

    def _save_calendar_copy(self, plan: TransferPlan | None) -> str | None:
        """A copy of the .ics on the PC, for calendars that only import on the web."""
        if plan is None or not plan.calendar_file:
            return None
        path = self.hooks.reports_dir / CALENDAR_FILE_NAME
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(plan.calendar_file)  # Our own file on the PC, not on a phone.
        except OSError as exc:
            log.warning("Couldn't save the calendar copy: %s", exc)
            return None
        return str(path)

    def open_calendar_import(self) -> None:
        prepared, report = self.prepared, self.report
        if prepared is None or report is None or self.busy:
            return
        paths = [r.dest_path for r in report.results if r.item_id == "calendar:ics" and r.dest_path]
        opener = getattr(prepared.target, "open_calendar_import", None)
        if paths and opener is not None:
            self._run(lambda _p: opener(paths[0]), lambda _ok: None,
                      lambda exc: log.warning("Couldn't open the calendar file: %s", exc))

    def open_report(self) -> None:
        if self.report_path is not None:
            self.hooks.open_path(self.report_path)

    def reopen_contacts_import(self) -> None:
        prepared, report = self.prepared, self.report
        if prepared is None or report is None or self.busy:
            return
        paths = [r.dest_path for r in report.results if r.item_id == "contacts:vcf" and r.dest_path]
        opener = getattr(prepared.target, "open_contacts_import", None)
        if paths and opener is not None:
            self._run(lambda _p: opener(paths[0]), lambda _ok: None,
                      lambda exc: log.warning("Couldn't open the contacts import: %s", exc))

    def delete_backup(self) -> None:
        if self.opened is None or self.busy:
            return
        if not self.hooks.confirm(
            "Delete the iPhone backup from this PC?",
            "This removes PhoneBridge's backup copy from this PC to free up space. Nothing on "
            "either phone is touched.\n\nOnly do this once you've checked that everything you "
            "need is on the Android phone. This can't be undone.",
        ):
            log.info("User kept the backup")
            return
        opened, self.opened = self.opened, None
        try:
            self.hooks.delete_backup(opened)
        except OSError as exc:
            log.error("Couldn't delete the backup: %s", exc)
            self.opened = opened
            return
        self.done.show_backup(None)
        self.done.more_button.setEnabled(False)  # The backup is gone; nothing more to move.

    def close(self) -> None:
        self._cancel.set()
        if self._task is not None and self._task.isRunning():
            self._task.wait(30_000)
