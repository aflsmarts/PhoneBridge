"""Toolkit tabs for troubleshooting (Version 2, item 6).

- **Connection doctor**: works with no phone ready. Lists every connection check with a fix
  button where PhoneBridge can help, plus "start an iPhone stuck in recovery mode".
- **Troubleshoot**: for the picked phone. Health check, logs and crash reports, and (Android)
  restarting into recovery or the bootloader, plus safe-mode steps.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from phonebridge.backup.categories import format_size
from phonebridge.domain.guidance import Guidance, PhoneBridgeError
from phonebridge.services.connection_doctor import ConnectionDoctor, Finding, Status, diagnose
from phonebridge.services.device_info_service import PhoneRef
from phonebridge.services.health_check import HealthCheckService, HealthReport
from phonebridge.services.logs_service import PRIVACY, LogsResult, LogsService
from phonebridge.services.recovery_helpers import (
    ANDROID_MODES,
    IPHONE_RECOVERY,
    SAFE_MODE,
    RecoveryHelpers,
)
from phonebridge.ui import theme
from phonebridge.ui.theme import Tone
from phonebridge.ui.widgets import Card, GuidanceBanner, StatusPill, clear_layout, label, styled
from phonebridge.ui.workers import Task

log = logging.getLogger(__name__)

TONES = {Status.OK: (Tone.SUCCESS, "OK"), Status.PROBLEM: (Tone.WARNING, "Needs attention"),
         Status.INFO: (Tone.INFO, "Info")}
DISCONNECTED = Guidance("The phone stopped answering",
                        "Check it's still plugged in and unlocked, then try again.")


def _error(exc: Exception) -> Guidance:
    return exc.guidance if isinstance(exc, PhoneBridgeError) else DISCONNECTED


class _Runner(QObject):
    """One background job at a time for a panel."""

    def __init__(self, parent: QObject, buttons: Callable[[], list[QPushButton]]):
        super().__init__(parent)
        self.task: Task | None = None
        self.buttons = buttons

    @property
    def busy(self) -> bool:
        return self.task is not None

    def run(self, work, done, failed) -> bool:
        if self.task is not None:
            return False
        task = Task(lambda _p: work(), self)
        task.succeeded.connect(lambda r: (self._end(), done(r)))
        task.failed.connect(lambda e: (self._end(), failed(e)))
        task.finished.connect(task.deleteLater)
        self.task = task
        for b in self.buttons():
            b.setEnabled(False)
        task.start()
        return True

    def _end(self) -> None:
        self.task = None
        for b in self.buttons():
            b.setEnabled(True)

    def wait(self, ms: int = 10_000) -> None:
        if self.task is not None:
            self.task.wait(ms)


# --- Connection doctor ----------------------------------------------------------------------


class DoctorPanel(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, theme.SPACE_4, 0, 0)
        layout.setSpacing(theme.SPACE_4)
        self.card = Card("Connection checks")
        self.card.content.addWidget(label(
            "What PhoneBridge can see right now, and a fix where it can help. PhoneBridge "
            "can't install Apple's or a phone maker's USB driver for you on Windows; it opens "
            "the right download page instead.", "body", wrap=True))
        self.rows = QVBoxLayout()
        self.rows.setSpacing(theme.SPACE_3)
        self.card.content.addLayout(self.rows)
        self.check_button = QPushButton("Check again")
        self.card.content.addWidget(self.check_button, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.card)

        self.recovery_card = Card("iPhone stuck in recovery mode?")
        self.recovery_card.content.addWidget(label(IPHONE_RECOVERY.message, "body", wrap=True))
        self.recovery_button = QPushButton("Start the iPhone normally")
        self.recovery_card.content.addWidget(self.recovery_button,
                                             alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.recovery_card)
        self.fastboot_card = Card("Android stuck on the bootloader screen?")
        self.fastboot_card.content.addWidget(label(
            "If the phone shows its bootloader (fastboot) screen, PhoneBridge can restart it "
            "normally. That is all it does there: nothing is flashed, unlocked or erased. On "
            "Windows the phone may need its maker's USB driver in this mode.", "body",
            wrap=True))
        self.fastboot_button = QPushButton("Restart the Android phone normally")
        self.fastboot_card.content.addWidget(self.fastboot_button,
                                             alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.fastboot_card)
        self.result = GuidanceBanner()
        layout.addWidget(self.result)
        layout.addStretch(1)
        self.fix_buttons: list[tuple[QPushButton, Finding]] = []

    def show_findings(self, findings: list[Finding]) -> None:
        clear_layout(self.rows)
        self.fix_buttons = []
        for finding in findings:
            row = QHBoxLayout()
            row.setSpacing(theme.SPACE_3)
            tone, text = TONES[finding.status]
            pill = StatusPill(text, tone)
            row.addWidget(pill, alignment=Qt.AlignmentFlag.AlignTop)
            texts = QVBoxLayout()
            texts.setSpacing(2)
            texts.addWidget(label(finding.title, "body-strong", wrap=True))
            if finding.detail:
                texts.addWidget(label(finding.detail, "body-muted", wrap=True))
            if finding.status is Status.PROBLEM and finding.guidance and finding.guidance.steps:
                for n, step in enumerate(finding.guidance.steps, 1):
                    texts.addWidget(label(f"{n}.  {step}", "caption", wrap=True))
            row.addLayout(texts, 1)
            if finding.fix is not None:
                button = QPushButton(finding.fix.value)
                if finding.status is Status.PROBLEM:
                    styled(button, "primary")
                row.addWidget(button, alignment=Qt.AlignmentFlag.AlignTop)
                self.fix_buttons.append((button, finding))
            holder = QWidget()
            holder.setLayout(row)
            self.rows.addWidget(holder)


class DoctorFlow(QObject):
    def __init__(self, panel: DoctorPanel, doctor: ConnectionDoctor,
                 recovery: RecoveryHelpers, adb_available: Callable[[], bool],
                 check_again: Callable[[], None], confirm: Callable[[str, str], bool],
                 fastboot_restart: Callable[..., Guidance] | None = None):
        super().__init__(panel)
        self.panel = panel
        self.doctor = doctor
        self.fastboot_restart = fastboot_restart
        panel.fastboot_card.setVisible(fastboot_restart is not None)
        self.recovery = recovery
        self.adb_available = adb_available
        self.check_again = check_again
        self.confirm = confirm
        self.findings: list[Finding] = []
        self.runner = _Runner(self, lambda: [panel.recovery_button, panel.check_button,
                                             panel.fastboot_button]
                              + [b for b, _f in panel.fix_buttons])
        panel.check_button.clicked.connect(self._check)
        panel.recovery_button.clicked.connect(self.leave_recovery)
        panel.fastboot_button.clicked.connect(self.leave_fastboot)

    @property
    def busy(self) -> bool:
        return self.runner.busy

    def show_snapshot(self, snapshot) -> None:
        findings = diagnose(snapshot, self.adb_available())
        if findings == self.findings or self.runner.busy:
            return
        self.findings = findings
        self.panel.show_findings(findings)
        for button, finding in self.panel.fix_buttons:
            button.clicked.connect(lambda _c=False, f=finding: self.fix(f))

    def _check(self) -> None:
        self.panel.result.show_guidance(None)
        self.check_again()

    def fix(self, finding: Finding) -> None:
        self.panel.result.show_guidance(None)
        self.runner.run(lambda: self.doctor.apply(finding), self._fixed,
                        lambda e: self.panel.result.show_guidance(_error(e)))

    def _fixed(self, result: Guidance | None) -> None:
        if result is not None:
            self.panel.result.show_guidance(result, Tone.INFO)
        self.check_again()

    def leave_recovery(self) -> None:
        if not self.confirm("Start the iPhone normally?",
                            "PhoneBridge asks an iPhone in recovery mode to restart normally. "
                            "Nothing is restored or erased. This may not work on every PC."):
            return
        self.runner.run(lambda: self.recovery.iphone_leave_recovery(user_confirmed=True),
                        lambda g: self.panel.result.show_guidance(g, Tone.INFO),
                        lambda e: self.panel.result.show_guidance(_error(e)))

    def leave_fastboot(self) -> None:
        restart = self.fastboot_restart
        if restart is None or not self.confirm(
                "Restart the Android phone normally?",
                "PhoneBridge sends the bootloader one command: restart. Nothing is flashed, "
                "unlocked or erased."):
            return
        self.runner.run(lambda: restart(user_confirmed=True),
                        lambda g: self.panel.result.show_guidance(g, Tone.INFO),
                        lambda e: self.panel.result.show_guidance(_error(e)))

    def wait(self, ms: int = 10_000) -> None:
        self.runner.wait(ms)


# --- Troubleshoot (health, logs, recovery) --------------------------------------------------


class TroubleshootPanel(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, theme.SPACE_4, 0, 0)
        layout.setSpacing(theme.SPACE_4)

        self.health_card = Card("Health check")
        self.health_card.content.addWidget(label(
            "Looks for a full storage, a worn or hot battery, and apps that crash or use a lot "
            "of battery. It only reads: nothing is deleted or stopped.", "body", wrap=True))
        self.health_button = QPushButton("Run the health check")
        styled(self.health_button, "primary")
        self.health_card.content.addWidget(self.health_button,
                                           alignment=Qt.AlignmentFlag.AlignLeft)
        self.health_rows = QVBoxLayout()
        self.health_rows.setSpacing(theme.SPACE_2)
        self.health_card.content.addLayout(self.health_rows)
        layout.addWidget(self.health_card)

        self.logs_card = Card("Logs and crash reports")
        self.logs_card.content.addWidget(label(
            "Saves the phone's logs and crash reports to a folder on this PC, for a repair "
            "shop or an app's support team. They're copied, never cleared from the phone.",
            "body", wrap=True))
        self.privacy = GuidanceBanner()
        self.privacy.show_guidance(PRIVACY, Tone.WARNING)
        self.logs_card.content.addWidget(self.privacy)
        row = QHBoxLayout()
        self.logs_button = QPushButton("Save logs to the PC")
        row.addWidget(self.logs_button)
        self.seconds_label = label("iPhone system log for", "body")
        row.addWidget(self.seconds_label)
        self.seconds = QSpinBox()
        self.seconds.setRange(5, 300)
        self.seconds.setValue(20)
        self.seconds.setSuffix(" s")
        self.seconds.setAccessibleName("Seconds of iPhone system log to record")
        row.addWidget(self.seconds)
        self.open_logs_button = QPushButton("Open the folder")
        styled(self.open_logs_button, "link")
        self.open_logs_button.setVisible(False)
        row.addWidget(self.open_logs_button)
        row.addStretch(1)
        self.logs_card.content.addLayout(row)
        self.logs_status = label("", "body-muted", wrap=True)
        self.logs_card.content.addWidget(self.logs_status)
        layout.addWidget(self.logs_card)

        self.report_card = Card("Diagnostics report (PDF)")
        self.report_card.content.addWidget(label(
            "One PDF with the phone's details, battery, storage and the issues found, for a "
            "repair shop or a buyer.", "body", wrap=True))
        row = QHBoxLayout()
        self.report_button = QPushButton("Save a report…")
        row.addWidget(self.report_button)
        self.include_ids = QCheckBox("Include the serial number and IMEI")
        self.include_ids.setToolTip("They identify this phone. Leave this off unless the "
                                    "person you're sending it to needs them.")
        row.addWidget(self.include_ids)
        row.addStretch(1)
        self.report_card.content.addLayout(row)
        self.report_status = label("", "body-muted", wrap=True)
        self.report_card.content.addWidget(self.report_status)
        layout.addWidget(self.report_card)

        self.recovery_card = Card("Restart into a recovery mode (Android)")
        self.recovery_card.content.addWidget(label(
            "For when the phone misbehaves. These only restart the phone; PhoneBridge never "
            "wipes, flashes or resets it.", "body", wrap=True))
        row = QHBoxLayout()
        self.recovery_buttons: dict[str, QPushButton] = {}
        for mode, text in (("recovery", "Restart into recovery"),
                           ("bootloader", "Restart into the bootloader")):
            button = QPushButton(text)
            self.recovery_buttons[mode] = button
            row.addWidget(button)
        row.addStretch(1)
        self.recovery_card.content.addLayout(row)
        self.safe_mode = GuidanceBanner()
        self.safe_mode.show_guidance(SAFE_MODE, Tone.INFO)
        self.recovery_card.content.addWidget(self.safe_mode)
        layout.addWidget(self.recovery_card)

        self.result = GuidanceBanner()
        layout.addWidget(self.result)
        layout.addStretch(1)

    def for_kind(self, kind: str) -> None:
        android = kind == "android"
        self.recovery_card.setVisible(android)
        self.seconds_label.setVisible(not android)
        self.seconds.setVisible(not android)

    def show_health(self, report: HealthReport | None) -> None:
        clear_layout(self.health_rows)
        if report is None:
            return
        if not report.issues:
            self.health_rows.addWidget(label("No problems found.", "body-strong"))
        for issue in report.issues:
            row = QHBoxLayout()
            pill = StatusPill("Check" if issue.warning else "Info",
                              Tone.WARNING if issue.warning else Tone.INFO)
            row.addWidget(pill, alignment=Qt.AlignmentFlag.AlignTop)
            texts = QVBoxLayout()
            texts.setSpacing(2)
            texts.addWidget(label(issue.title, "body-strong", wrap=True))
            texts.addWidget(label(issue.detail, "body-muted", wrap=True))
            row.addLayout(texts, 1)
            holder = QWidget()
            holder.setLayout(row)
            self.health_rows.addWidget(holder)
        details = []
        if report.big_folders:
            details.append("Biggest folders: " + ", ".join(
                f"{f.name} {format_size(f.bytes)}" for f in report.big_folders[:5]))
        if report.battery_use:
            details.append("Battery use since the last full charge: " + ", ".join(
                f"{a.package} {a.mah:g} mAh" for a in report.battery_use[:5]))
        if report.crashes:
            details.append("Recent crashes and freezes: " + ", ".join(
                f"{c.package} ({c.count})" for c in report.crashes[:5]))
        for text in details + report.notes:
            self.health_rows.addWidget(label(text, "caption", wrap=True))


class TroubleshootFlow(QObject):
    def __init__(self, panel: TroubleshootPanel, health: HealthCheckService, logs: LogsService,
                 recovery: RecoveryHelpers, confirm: Callable[[str, str], bool],
                 open_path: Callable[[Path], None] = lambda _p: None,
                 choose_pdf: Callable[[str], Path | None] = lambda _n: None):
        super().__init__(panel)
        self.panel = panel
        self.health = health
        self.logs = logs
        self.recovery = recovery
        self.confirm = confirm
        self.open_path = open_path
        self.phone: PhoneRef | None = None
        self.last_logs: LogsResult | None = None
        self.choose_pdf = choose_pdf
        self.runner = _Runner(self, lambda: [panel.health_button, panel.logs_button,
                                             panel.report_button,
                                             *panel.recovery_buttons.values()])
        panel.report_button.clicked.connect(self.save_report)
        panel.health_button.clicked.connect(self.run_health)
        panel.logs_button.clicked.connect(self.save_logs)
        panel.open_logs_button.clicked.connect(
            lambda: self.last_logs and self.open_path(self.last_logs.folder))
        for mode, button in panel.recovery_buttons.items():
            button.clicked.connect(lambda _c=False, m=mode: self.restart_into(m))

    @property
    def busy(self) -> bool:
        return self.runner.busy

    def show_phone(self, phone: PhoneRef | None) -> None:
        self.phone = phone
        self.panel.show_health(None)
        self.panel.result.show_guidance(None)
        self.panel.logs_status.setText("")
        self.panel.report_status.setText("")
        self.panel.include_ids.setChecked(False)
        self.panel.open_logs_button.setVisible(False)
        if phone is not None:
            self.panel.for_kind(phone.kind)

    def refresh(self) -> None:
        pass  # Nothing runs until the user asks.

    def _failed(self, exc: Exception) -> None:
        log.warning("Troubleshoot: %s", exc)
        self.panel.logs_status.setText("")
        self.panel.result.show_guidance(_error(exc), Tone.WARNING)

    def run_health(self) -> None:
        phone = self.phone
        if phone is None:
            return
        self.panel.result.show_guidance(None)
        clear_layout(self.panel.health_rows)
        self.panel.health_rows.addWidget(label("Checking…", "body-muted"))
        self.runner.run(lambda: self.health.check(phone), self._health_done,
                        lambda e: (self.panel.show_health(None), self._failed(e)))

    def _health_done(self, report: HealthReport) -> None:
        self.panel.show_health(report)

    def save_logs(self) -> None:
        phone = self.phone
        if phone is None:
            return
        seconds = self.panel.seconds.value()
        self.panel.result.show_guidance(None)
        self.panel.logs_status.setText(
            f"Recording the system log for {seconds} seconds…" if phone.kind == "iphone"
            else "Saving the logs…")
        self.runner.run(lambda: self.logs.save(phone, seconds), self._logs_done, self._failed)

    def _logs_done(self, result: LogsResult) -> None:
        self.last_logs = result
        parts = [f"Saved to {result.folder}."]
        if result.crash_reports:
            parts.append(f"{result.crash_reports} crash report(s) copied (still on the phone).")
        if result.syslog_lines:
            parts.append(f"{result.syslog_lines} lines of system log.")
        parts.append("Check them before you share them.")
        self.panel.logs_status.setText(" ".join(parts))
        self.panel.open_logs_button.setVisible(True)

    def save_report(self) -> None:
        phone = self.phone
        if phone is None or self.runner.busy:
            return
        safe = "".join(c for c in phone.label if c.isalnum() or c in " -_").strip() or "Phone"
        path = self.choose_pdf(f"{safe} diagnostics.pdf")
        if path is None:
            return
        include_ids = self.panel.include_ids.isChecked()
        self.panel.result.show_guidance(None)
        self.panel.report_status.setText("Checking the phone for the report…")
        self.runner.run(lambda: self.health.check(phone),
                        lambda report: self._write_report(report, path, include_ids),
                        self._report_failed)

    def _report_failed(self, exc: Exception) -> None:
        self.panel.report_status.setText("")
        self._failed(exc)

    def _write_report(self, report: HealthReport, path: Path, include_ids: bool) -> None:
        from phonebridge.services.diagnostics_report import build_report_html
        from phonebridge.ui.toolkit.pdf import write_pdf

        self.panel.show_health(report)
        try:
            write_pdf(build_report_html(report, include_ids), path)
        except OSError as exc:
            self.panel.report_status.setText("")
            self.panel.result.show_guidance(Guidance("Couldn't save the report", str(exc)))
            return
        self.panel.report_status.setText(
            f"Saved {path.name}" + (" (with serial number and IMEI)." if include_ids else
                                     " (serial number and IMEI left out)."))
        self.last_report = path

    def restart_into(self, mode: str) -> None:
        phone = self.phone
        if phone is None or phone.kind != "android":
            return
        item = ANDROID_MODES[mode]
        if not self.confirm(item.title, item.as_text()):
            return
        self.runner.run(
            lambda: self.recovery.android_restart(phone.id, mode, user_confirmed=True),
            lambda g: self.panel.result.show_guidance(
                Guidance(g.title, g.message, item.steps), Tone.INFO),
            self._failed)

    def wait(self, ms: int = 10_000) -> None:
        self.runner.wait(ms)
