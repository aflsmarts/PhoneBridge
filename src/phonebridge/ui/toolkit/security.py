"""Toolkit tabs: "Security and network" (both phones) and "Android extras" (bug report, screen
recording, ADB over Wi-Fi). Version 2, item 7, second half."""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from phonebridge.domain.guidance import Guidance, PhoneBridgeError
from phonebridge.services.android_advanced import (
    BUGREPORT_WARNING,
    WIFI_WARNING,
    AndroidAdvanced,
)
from phonebridge.services.device_info_service import PhoneRef
from phonebridge.services.network_info import NetworkInfo, NetworkReport
from phonebridge.services.security_audit import AuditReport, SecurityAudit
from phonebridge.ui import theme
from phonebridge.ui.theme import Tone
from phonebridge.ui.widgets import Card, GuidanceBanner, StatusPill, clear_layout, label, styled
from phonebridge.ui.workers import Task

log = logging.getLogger(__name__)

NA = "Not available on this phone"
DISCONNECTED = Guidance("The phone stopped answering",
                        "Check it's still plugged in and unlocked, then try again.")


def _error(exc: Exception) -> Guidance:
    return exc.guidance if isinstance(exc, PhoneBridgeError) else DISCONNECTED


class _Jobs(QObject):
    def __init__(self, parent: QObject, buttons: Callable[[], list[QPushButton]],
                 failed: Callable[[Exception], None]):
        super().__init__(parent)
        self.task: Task | None = None
        self.buttons = buttons
        self.failed = failed

    def run(self, work, done) -> bool:
        if self.task is not None:
            return False
        task = Task(lambda _p: work(), self)
        task.succeeded.connect(lambda r: (self._end(), done(r)))
        task.failed.connect(lambda e: (self._end(), self.failed(e)))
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


# --- Security & network ----------------------------------------------------------------------


class SecurityPanel(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, theme.SPACE_4, 0, 0)
        layout.setSpacing(theme.SPACE_4)
        self.audit_card = Card("Origin and security")
        self.audit_intro = label("", "body", wrap=True)
        self.audit_card.content.addWidget(self.audit_intro)
        self.audit_button = QPushButton("Run the check")
        styled(self.audit_button, "primary")
        self.audit_card.content.addWidget(self.audit_button,
                                          alignment=Qt.AlignmentFlag.AlignLeft)
        self.audit_rows = QVBoxLayout()
        self.audit_rows.setSpacing(theme.SPACE_2)
        self.audit_card.content.addLayout(self.audit_rows)
        self.audit_note = GuidanceBanner()
        self.audit_card.content.addWidget(self.audit_note)
        layout.addWidget(self.audit_card)

        self.net_card = Card("Network, mobile signal and SIM")
        self.net_button = QPushButton("Check the connection")
        self.net_card.content.addWidget(self.net_button, alignment=Qt.AlignmentFlag.AlignLeft)
        grid = QGridLayout()
        grid.setHorizontalSpacing(theme.SPACE_5)
        self.net_values: dict[str, QWidget] = {}
        for i, (key, text) in enumerate((("sim", "SIM"), ("carrier", "Carrier"),
                                         ("signal", "Mobile signal"), ("type", "Network"),
                                         ("wifi", "Wi-Fi"), ("wifi_signal", "Wi-Fi signal"),
                                         ("internet", "Internet"), ("dns", "Name lookups (DNS)"))):
            grid.addWidget(label(text, "body-muted"), i // 2, (i % 2) * 2)
            value = label("–", "body-strong")
            grid.addWidget(value, i // 2, (i % 2) * 2 + 1)
            self.net_values[key] = value
        self.net_card.content.addLayout(grid)
        self.net_note = label("", "caption", wrap=True)
        self.net_card.content.addWidget(self.net_note)
        layout.addWidget(self.net_card)
        self.result = GuidanceBanner()
        layout.addWidget(self.result)
        layout.addStretch(1)

    def for_kind(self, kind: str) -> None:
        self.audit_intro.setText(
            "Reads the iPhone's model number (new, refurbished, replacement or engraved), the "
            "region it was sold for, and whether an organisation manages it."
            if kind == "iphone" else
            "Lists apps with powers that spyware and adware use: device admin, accessibility, "
            "notification access, drawing over other apps, and installing apps. It only "
            "flags them; nothing is turned off or removed.")
        self.audit_note.show_guidance(None)
        clear_layout(self.audit_rows)
        for v in self.net_values.values():
            v.setText("–")
        self.net_note.setText("")

    def show_audit(self, report: AuditReport) -> None:
        clear_layout(self.audit_rows)
        for item in report.items:
            row = QHBoxLayout()
            pill = StatusPill("Review" if item.flagged else "OK",
                              Tone.WARNING if item.flagged else Tone.SUCCESS)
            pill.setFixedWidth(72)  # Same width for both, so the text lines up.
            row.addWidget(pill, alignment=Qt.AlignmentFlag.AlignTop)
            texts = QVBoxLayout()
            texts.setSpacing(2)
            texts.addWidget(label(item.title, "body-strong", wrap=True))
            if item.detail:
                texts.addWidget(label(item.detail, "body-muted", wrap=True))
            for step in item.steps:
                texts.addWidget(label(step, "caption", wrap=True))
            row.addLayout(texts, 1)
            holder = QWidget()
            holder.setLayout(row)
            self.audit_rows.addWidget(holder)
        self.audit_note.show_guidance(report.guidance, Tone.INFO)

    def show_network(self, r: NetworkReport) -> None:
        v = self.net_values
        v["sim"].setText(r.sim or NA)
        v["carrier"].setText(r.carrier or NA)
        v["signal"].setText(f"{r.signal_dbm} dBm ({r.signal_quality})" if r.signal_dbm
                            is not None else NA)
        v["type"].setText(r.network_type or NA)
        wifi = " · ".join(p for p in (r.wifi_ssid, r.wifi_band, f"{r.wifi_link_mbps} Mbps"
                                      if r.wifi_link_mbps else None) if p)
        v["wifi"].setText(wifi or NA)
        v["wifi_signal"].setText(f"{r.wifi_rssi} dBm" if r.wifi_rssi is not None else NA)
        v["internet"].setText(f"Working, {r.ping_ms:.0f} ms" if r.ping_ms is not None else
                              NA if r.dns_ok is None else "No reply")
        v["dns"].setText(NA if r.dns_ok is None else "Working" if r.dns_ok else "Not working")
        self.net_note.setText(" ".join(r.notes))


class SecurityFlow(QObject):
    def __init__(self, panel: SecurityPanel, audit: SecurityAudit, network: NetworkInfo):
        super().__init__(panel)
        self.panel = panel
        self.audit = audit
        self.network = network
        self.phone: PhoneRef | None = None
        self.jobs = _Jobs(self, lambda: [panel.audit_button, panel.net_button], self._failed)
        panel.audit_button.clicked.connect(self.run_audit)
        panel.net_button.clicked.connect(self.run_network)

    @property
    def busy(self) -> bool:
        return self.jobs.task is not None

    def show_phone(self, phone: PhoneRef | None) -> None:
        self.phone = phone
        self.panel.result.show_guidance(None)
        if phone is not None:
            self.panel.for_kind(phone.kind)

    def refresh(self) -> None:
        pass

    def _failed(self, exc: Exception) -> None:
        log.warning("Security & network: %s", exc)
        self.panel.result.show_guidance(_error(exc), Tone.WARNING)

    def run_audit(self) -> None:
        phone = self.phone
        if phone is None:
            return
        work = ((lambda: self.audit.iphone_report(phone.id)) if phone.kind == "iphone" else
                (lambda: self.audit.android_report(phone.id)))
        self.jobs.run(work, self.panel.show_audit)

    def run_network(self) -> None:
        phone = self.phone
        if phone is None:
            return
        work = ((lambda: self.network.iphone_report(phone.id)) if phone.kind == "iphone" else
                (lambda: self.network.android_report(phone.id)))
        self.jobs.run(work, self.panel.show_network)

    def wait(self, ms: int = 10_000) -> None:
        self.jobs.wait(ms)


# --- Android extras --------------------------------------------------------------------------


class AndroidExtrasPanel(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, theme.SPACE_4, 0, 0)
        layout.setSpacing(theme.SPACE_4)

        self.bug_card = Card("Bug report")
        self.bug_card.content.addWidget(label(
            "Android's full diagnostic report, saved as a zip on this PC, for the phone "
            "maker's or an app's support team.", "body", wrap=True))
        self.bug_warning = GuidanceBanner()
        self.bug_warning.show_guidance(BUGREPORT_WARNING, Tone.WARNING)
        self.bug_card.content.addWidget(self.bug_warning)
        self.bug_button = QPushButton("Save a bug report (takes a few minutes)")
        self.bug_card.content.addWidget(self.bug_button, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.bug_card)

        self.rec_card = Card("Record the screen")
        self.rec_card.content.addWidget(label(
            "Records the phone's screen straight to this PC as an MP4. Nothing is saved on "
            "the phone.", "body", wrap=True))
        row = QHBoxLayout()
        self.rec_seconds = QSpinBox()
        self.rec_seconds.setRange(5, 180)
        self.rec_seconds.setValue(30)
        self.rec_seconds.setSuffix(" s")
        self.rec_seconds.setAccessibleName("Recording length in seconds")
        self.rec_button = QPushButton("Record")
        row.addWidget(label("Length", "body-muted"))
        row.addWidget(self.rec_seconds)
        row.addWidget(self.rec_button)
        row.addStretch(1)
        self.rec_card.content.addLayout(row)
        layout.addWidget(self.rec_card)

        self.wifi_card = Card("ADB over Wi-Fi (optional)")
        self.wifi_card.content.addWidget(label(
            "Lets PhoneBridge reach the phone without the cable. Off unless you turn it on. "
            "It leaves a debugging port open on your network until the phone restarts or you "
            "click \"Back to USB only\".", "body", wrap=True))
        row = QHBoxLayout()
        self.wifi_button = QPushButton("Turn on ADB over Wi-Fi…")
        self.usb_button = QPushButton("Back to USB only")
        styled(self.usb_button, "primary")
        self.usb_button.setVisible(False)
        row.addWidget(self.wifi_button)
        row.addWidget(self.usb_button)
        row.addStretch(1)
        self.wifi_card.content.addLayout(row)
        self.wifi_card.content.addWidget(label(
            "Android 11 or newer without a cable: on the phone open Developer options > "
            "Wireless debugging > Pair device with pairing code, then enter both addresses "
            "and the code here.", "caption", wrap=True))
        row = QHBoxLayout()
        self.pair_address = QLineEdit()
        self.pair_address.setPlaceholderText("Pairing address, e.g. 192.168.1.42:37123")
        self.pair_code = QLineEdit()
        self.pair_code.setPlaceholderText("6-digit code")
        self.pair_code.setMaxLength(6)
        self.connect_address = QLineEdit()
        self.connect_address.setPlaceholderText("Connect address, e.g. 192.168.1.42:41234")
        self.pair_button = QPushButton("Pair…")
        for w in (self.pair_address, self.pair_code, self.connect_address, self.pair_button):
            row.addWidget(w)
        self.wifi_card.content.addLayout(row)
        self.wifi_status = label("", "body-muted", wrap=True)
        self.wifi_card.content.addWidget(self.wifi_status)
        layout.addWidget(self.wifi_card)

        self.status = label("", "body-muted", wrap=True)
        layout.addWidget(self.status)
        self.result = GuidanceBanner()
        layout.addWidget(self.result)
        layout.addStretch(1)


class AndroidExtrasFlow(QObject):
    def __init__(self, panel: AndroidExtrasPanel, advanced: AndroidAdvanced, folder: Path,
                 confirm: Callable[[str, str], bool],
                 open_path: Callable[[Path], None] = lambda _p: None):
        super().__init__(panel)
        self.panel = panel
        self.advanced = advanced
        self.folder = folder
        self.confirm = confirm
        self.open_path = open_path
        self.phone: PhoneRef | None = None
        self.wifi_address: str | None = None
        p = panel
        self.jobs = _Jobs(self, lambda: [p.bug_button, p.rec_button, p.wifi_button,
                                         p.pair_button], self._failed)
        p.bug_button.clicked.connect(self.bugreport)
        p.rec_button.clicked.connect(self.record)
        p.wifi_button.clicked.connect(self.wifi_on)
        p.usb_button.clicked.connect(self.wifi_off)
        p.pair_button.clicked.connect(self.pair)

    @property
    def busy(self) -> bool:
        return self.jobs.task is not None

    def show_phone(self, phone: PhoneRef | None) -> None:
        self.phone = phone if phone is not None and phone.kind == "android" else None
        self.panel.result.show_guidance(None)
        self.panel.status.setText("")

    def refresh(self) -> None:
        pass

    def _failed(self, exc: Exception) -> None:
        log.warning("Android extras: %s", exc)
        self.panel.status.setText("")
        self.panel.result.show_guidance(_error(exc), Tone.WARNING)

    def _saved(self, path: Path) -> None:
        self.panel.status.setText(f"Saved {path}")
        self.panel.result.show_guidance(None)
        self.open_path(path.parent)

    def bugreport(self) -> None:
        phone = self.phone
        if phone is None or not self.confirm(BUGREPORT_WARNING.title,
                                             BUGREPORT_WARNING.message + "\n\nSave it?"):
            return
        self.panel.status.setText("Making the bug report. This usually takes 1 to 3 minutes…")
        self.jobs.run(lambda: self.advanced.bugreport(phone.id, self.folder), self._saved)

    def record(self) -> None:
        phone = self.phone
        if phone is None:
            return
        seconds = self.panel.rec_seconds.value()
        self.panel.status.setText(f"Recording for {seconds} seconds. Use the phone now…")
        self.jobs.run(lambda: self.advanced.record_screen(phone.id, seconds, self.folder),
                      self._saved)

    def wifi_on(self) -> None:
        phone = self.phone
        if phone is None or not self.confirm(WIFI_WARNING.title, WIFI_WARNING.message):
            return
        self.jobs.run(lambda: self.advanced.wifi_on(phone.id, user_confirmed=True),
                      self._wifi_connected)

    def pair(self) -> None:
        p = self.panel
        address, code = p.pair_address.text().strip(), p.pair_code.text().strip()
        connect = p.connect_address.text().strip() or None
        if not address or not code or not self.confirm(WIFI_WARNING.title,
                                                       WIFI_WARNING.message):
            return
        self.jobs.run(lambda: self.advanced.pair(address, code, connect, user_confirmed=True),
                      self._wifi_connected)

    def _wifi_connected(self, address: str) -> None:
        self.wifi_address = address
        self.panel.usb_button.setVisible(True)
        self.panel.wifi_status.setText(f"Connected over Wi-Fi at {address}. The debugging port "
                                       "is open on your network until you click \"Back to USB "
                                       "only\" or the phone restarts.")

    def wifi_off(self) -> None:
        address = self.wifi_address
        if address is None:
            return
        self.jobs.run(lambda: self.advanced.wifi_off(address), self._wifi_closed)

    def _wifi_closed(self, result: Guidance) -> None:
        self.wifi_address = None
        self.panel.usb_button.setVisible(False)
        self.panel.wifi_status.setText("")
        self.panel.result.show_guidance(result, Tone.SUCCESS)

    def close(self) -> None:
        """On quit, close the network port again if PhoneBridge opened it."""
        if self.wifi_address is not None:
            try:
                self.advanced.wifi_off(self.wifi_address)
            except Exception as exc:  # noqa: BLE001
                log.info("Closing ADB over Wi-Fi on quit: %s", exc)
            self.wifi_address = None

    def wait(self, ms: int = 10_000) -> None:
        self.jobs.wait(ms)
