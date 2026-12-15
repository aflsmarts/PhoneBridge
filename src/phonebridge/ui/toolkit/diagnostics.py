"""Toolkit tab: diagnostics (Version 2, item 7, first half).

Cards: panic analyser (iPhone), live system log (iPhone), charging telemetry, hardware
check, and battery/storage history. Everything here reads; the only changes are the
add-only colour pictures and the confirmed, temporary "Pointer location" switch.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from phonebridge.backup.categories import format_size
from phonebridge.domain.guidance import Guidance, PhoneBridgeError
from phonebridge.services.charging import PC_PORT_NOTE, ChargingSample, ChargingService
from phonebridge.services.device_info_service import DeviceInfoService, PhoneRef
from phonebridge.services.hardware_checks import (
    ANDROID_MANUAL_CHECKS,
    IPHONE_CHECKS,
    HardwareChecks,
    ManualCheck,
    SensorReading,
    checklist_text,
)
from phonebridge.services.health_history import HealthHistory, Snapshot
from phonebridge.services.logs_service import PRIVACY
from phonebridge.services.panic_analyser import PanicAnalyser, PanicSummary, analyse_folder
from phonebridge.ui import theme
from phonebridge.ui.chart import LineChart
from phonebridge.ui.theme import Tone
from phonebridge.ui.widgets import Card, GuidanceBanner, StatusPill, clear_layout, label, styled
from phonebridge.ui.workers import Task

log = logging.getLogger(__name__)

NA = "Not available on this phone"
MAX_LOG_LINES = 5000
CHARGING_SAMPLES = 30
DISCONNECTED = Guidance("The phone stopped answering",
                        "Check it's still plugged in and unlocked, then try again.")


def _error(exc: Exception) -> Guidance:
    return exc.guidance if isinstance(exc, PhoneBridgeError) else DISCONNECTED


class DiagnosticsPanel(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, theme.SPACE_4, 0, 0)
        layout.setSpacing(theme.SPACE_4)

        # Panic analyser
        self.panic_card = Card("iPhone restarts: panic analyser")
        self.panic_card.content.addWidget(label(
            "If the iPhone restarts by itself, its panic reports often name a part that "
            "didn't answer. PhoneBridge copies the reports (they stay on the phone) and "
            "matches known patterns. A match is a strong hint, not proof.", "body", wrap=True))
        row = QHBoxLayout()
        self.panic_button = QPushButton("Copy and analyse panics")
        styled(self.panic_button, "primary")
        self.panic_folder_button = QPushButton("Analyse a folder on the PC…")
        styled(self.panic_folder_button, "link")
        row.addWidget(self.panic_button)
        row.addWidget(self.panic_folder_button)
        row.addStretch(1)
        self.panic_card.content.addLayout(row)
        self.panic_rows = QVBoxLayout()
        self.panic_rows.setSpacing(theme.SPACE_2)
        self.panic_card.content.addLayout(self.panic_rows)
        layout.addWidget(self.panic_card)

        # Live syslog
        self.syslog_card = Card("Live system log (iPhone)")
        self.syslog_privacy = GuidanceBanner()
        self.syslog_privacy.show_guidance(PRIVACY, Tone.WARNING)
        self.syslog_card.content.addWidget(self.syslog_privacy)
        row = QHBoxLayout()
        self.syslog_button = QPushButton("Start")
        self.syslog_button.setCheckable(True)
        self.syslog_filter = QLineEdit()
        self.syslog_filter.setPlaceholderText("Show only lines containing…")
        self.syslog_filter.setAccessibleName("Filter the log")
        self.syslog_save = QPushButton("Save…")
        row.addWidget(self.syslog_button)
        row.addWidget(self.syslog_filter, 1)
        row.addWidget(self.syslog_save)
        self.syslog_card.content.addLayout(row)
        self.syslog_view = QPlainTextEdit()
        self.syslog_view.setReadOnly(True)
        self.syslog_view.setMaximumBlockCount(MAX_LOG_LINES)
        self.syslog_view.setMinimumHeight(180)
        self.syslog_view.setAccessibleName("System log")
        self.syslog_card.content.addWidget(self.syslog_view)
        layout.addWidget(self.syslog_card)

        # Charging
        self.charging_card = Card("Charging, cable and port")
        self.charging_card.content.addWidget(label(PC_PORT_NOTE, "body", wrap=True))
        row = QHBoxLayout()
        self.charging_button = QPushButton("Measure for a minute")
        self.charging_button.setCheckable(True)
        row.addWidget(self.charging_button)
        row.addStretch(1)
        self.charging_card.content.addLayout(row)
        grid = QGridLayout()
        grid.setHorizontalSpacing(theme.SPACE_5)
        self.charging_values: dict[str, QWidget] = {}
        for i, (key, text) in enumerate((("state", "Charging"), ("current", "Current"),
                                         ("voltage", "Battery voltage"), ("watts", "Power"),
                                         ("adapter", "Charger the phone sees"),
                                         ("max", "Charger offers"))):
            grid.addWidget(label(text, "body-muted"), i // 2, (i % 2) * 2)
            value = label("–", "body-strong")
            grid.addWidget(value, i // 2, (i % 2) * 2 + 1)
            self.charging_values[key] = value
        self.charging_card.content.addLayout(grid)
        self.charging_card.content.addWidget(label(
            "Fast charging only shows as the charger wattage the phone reports. USB link "
            "speed can't be read reliably on Windows, so it isn't shown.", "caption",
            wrap=True))
        layout.addWidget(self.charging_card)

        # Hardware check
        self.hw_card = Card("Hardware check")
        self.hw_intro = label("", "body", wrap=True)
        self.hw_card.content.addWidget(self.hw_intro)
        self.android_tools = QWidget()
        tools = QVBoxLayout(self.android_tools)
        tools.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.sensors_button = QPushButton("Read sensors")
        self.vibrate_button = QPushButton("Vibrate")
        self.colours_button = QPushButton("Add colour test pictures")
        self.touch_button = QPushButton("Touch test: show touches")
        self.touch_button.setCheckable(True)
        for b in (self.sensors_button, self.vibrate_button, self.colours_button,
                  self.touch_button):
            row.addWidget(b)
        row.addStretch(1)
        tools.addLayout(row)
        self.sensors = QTreeWidget()
        self.sensors.setHeaderLabels(["Sensor", "Type", "Maker", "Latest reading"])
        self.sensors.setRootIsDecorated(False)
        self.sensors.setColumnWidth(0, 220)
        self.sensors.setMinimumHeight(110)
        self.sensors.setVisible(False)
        self.sensors.setAccessibleName("Sensors")
        tools.addWidget(self.sensors)
        self.hw_card.content.addWidget(self.android_tools)
        self.hw_card.content.addWidget(label("Check these by hand and tick the result:",
                                             "body-strong"))
        self.checklist = QGridLayout()
        self.checklist.setHorizontalSpacing(theme.SPACE_4)
        self.hw_card.content.addLayout(self.checklist)
        self.checks_save = QPushButton("Save the results…")
        self.hw_card.content.addWidget(self.checks_save, alignment=Qt.AlignmentFlag.AlignLeft)
        self.check_boxes: dict[str, QComboBox] = {}
        layout.addWidget(self.hw_card)

        # History
        self.history_card = Card("Battery and storage over time")
        self.history_card.content.addWidget(label(
            "A snapshot is saved on this PC each time you look at this phone in the toolkit "
            "(at most every 10 minutes). Nothing is uploaded.", "body", wrap=True))
        self.health_chart = LineChart("Battery health (%)", lambda v: f"{v:.0f}%")
        self.level_chart = LineChart("Battery charge (%)", lambda v: f"{v:.0f}%")
        self.free_chart = LineChart("Free storage", lambda v: format_size(int(v)))
        for chart in (self.health_chart, self.level_chart, self.free_chart):
            self.history_card.content.addWidget(chart)
        row = QHBoxLayout()
        self.table_button = QPushButton("Show as a table")
        self.table_button.setCheckable(True)
        styled(self.table_button, "link")
        row.addWidget(self.table_button)
        row.addStretch(1)
        self.history_card.content.addLayout(row)
        self.history_table = QTreeWidget()
        self.history_table.setHeaderLabels(["When", "Charge", "Health", "Cycles", "Free"])
        self.history_table.setRootIsDecorated(False)
        self.history_table.setVisible(False)
        self.history_table.setAccessibleName("Battery and storage history")
        self.history_card.content.addWidget(self.history_table)
        self.table_button.toggled.connect(self.history_table.setVisible)
        layout.addWidget(self.history_card)

        self.result = GuidanceBanner()
        layout.addWidget(self.result)
        layout.addStretch(1)

    def for_kind(self, kind: str) -> None:
        iphone = kind == "iphone"
        self.panic_card.setVisible(iphone)
        self.syslog_card.setVisible(iphone)
        self.android_tools.setVisible(not iphone)
        self.hw_intro.setText(
            "An iPhone can't show test screens or share sensor readings over USB, so this "
            "is a guided checklist." if iphone else
            "Read the phone's sensors, test the vibration motor, add full-screen colour "
            "pictures to the gallery (in a \"PhoneBridge colour test\" album) to look for "
            "dead pixels, and show touches on screen to test the touch screen.")
        self.set_checklist(IPHONE_CHECKS if iphone else ANDROID_MANUAL_CHECKS)

    def set_checklist(self, checks: tuple[ManualCheck, ...]) -> None:
        clear_layout(self.checklist)
        self.check_boxes = {}
        for row, check in enumerate(checks):
            texts = QVBoxLayout()
            texts.setSpacing(0)
            texts.addWidget(label(check.title, "body-strong"))
            texts.addWidget(label(check.how, "caption", wrap=True))
            holder = QWidget()
            holder.setLayout(texts)
            self.checklist.addWidget(holder, row, 0)
            box = QComboBox()
            box.addItems(["Not checked", "Works", "Problem"])
            box.setAccessibleName(f"{check.title} result")
            self.checklist.addWidget(box, row, 1, alignment=Qt.AlignmentFlag.AlignTop)
            self.check_boxes[check.key] = box
        self.checklist.setColumnStretch(0, 1)

    def results(self) -> dict[str, bool | None]:
        return {k: {1: True, 2: False}.get(b.currentIndex()) for k, b in self.check_boxes.items()}

    def show_panics(self, summary: PanicSummary | None) -> None:
        clear_layout(self.panic_rows)
        if summary is None:
            return
        if not summary.findings:
            self.panic_rows.addWidget(label("No panic reports found. That's good news: the "
                                            "iPhone hasn't restarted because of a fault "
                                            "recently.", "body-strong", wrap=True))
            return
        parts = summary.by_part()
        if parts:
            top, count = parts[0]
            self.panic_rows.addWidget(label(
                f"Most often: {top} ({count} of {len(summary.findings)} panics).",
                "body-strong", wrap=True))
        for finding in summary.findings[:12]:
            row = QHBoxLayout()
            tone = Tone.WARNING if finding.likely else Tone.INFO
            row.addWidget(StatusPill("Likely" if finding.likely else
                                     "Possible" if finding.part else "Unknown", tone),
                          alignment=Qt.AlignmentFlag.AlignTop)
            texts = QVBoxLayout()
            texts.setSpacing(2)
            when = finding.when.strftime("%d %b %Y %H:%M") if finding.when else finding.file
            texts.addWidget(label(f"{finding.part or 'No known pattern'} · {when}",
                                  "body-strong", wrap=True))
            texts.addWidget(label(f"Evidence: {finding.evidence}", "caption", wrap=True))
            texts.addWidget(label(finding.advice, "body-muted", wrap=True))
            row.addLayout(texts, 1)
            holder = QWidget()
            holder.setLayout(row)
            self.panic_rows.addWidget(holder)

    def show_sample(self, s: ChargingSample) -> None:
        v = self.charging_values
        v["state"].setText(NA if s.charging is None else "Yes" if s.charging else "No")
        v["current"].setText(NA if s.current_ma is None else f"{s.current_ma} mA")
        v["voltage"].setText(NA if s.voltage_mv is None else f"{s.voltage_mv / 1000:.2f} V")
        v["watts"].setText(NA if s.watts is None else f"{s.watts:.1f} W")
        adapter = " ".join(p for p in (s.adapter_name, f"{s.adapter_watts:g} W"
                                       if s.adapter_watts else None) if p)
        v["adapter"].setText(adapter or NA)
        offer = " at ".join(p for p in (f"{s.max_current_ma} mA" if s.max_current_ma else None,
                                        f"{s.max_voltage_mv / 1000:.1f} V"
                                        if s.max_voltage_mv else None) if p)
        v["max"].setText(offer or NA)

    def show_sensors(self, sensors: list[SensorReading]) -> None:
        self.sensors.clear()
        for s in sensors:
            self.sensors.addTopLevelItem(QTreeWidgetItem([s.name, s.kind.replace("_", " "),
                                                          s.vendor, s.latest or "–"]))
        self.sensors.setVisible(True)

    def show_history(self, snaps: list[Snapshot]) -> None:
        def series(attr: str):
            return [(s.time, float(getattr(s, attr))) for s in snaps
                    if getattr(s, attr) is not None]

        self.health_chart.set_points(series("health_percent"))
        self.level_chart.set_points(series("battery_percent"))
        self.free_chart.set_points(series("free_bytes"))
        self.history_table.clear()
        for s in reversed(snaps):
            self.history_table.addTopLevelItem(QTreeWidgetItem([
                s.time.strftime("%d %b %Y %H:%M"),
                f"{s.battery_percent}%" if s.battery_percent is not None else "–",
                f"{s.health_percent}%" if s.health_percent is not None else "–",
                str(s.cycle_count) if s.cycle_count is not None else "–",
                format_size(s.free_bytes) if s.free_bytes is not None else "–"]))


class DiagnosticsFlow(QObject):
    def __init__(self, panel: DiagnosticsPanel, panics: PanicAnalyser, iphone_diagnostics,
                 charging: ChargingService, hardware: HardwareChecks, info: DeviceInfoService,
                 history: HealthHistory, confirm: Callable[[str, str], bool],
                 choose_folder: Callable[[str], Path | None] = lambda _t: None,
                 choose_save: Callable[[str], Path | None] = lambda _n: None):
        super().__init__(panel)
        self.panel = panel
        self.panics = panics
        self.iphone = iphone_diagnostics
        self.charging = charging
        self.hardware = hardware
        self.info = info
        self.history = history
        self.confirm = confirm
        self.choose_folder = choose_folder
        self.choose_save = choose_save
        self.phone: PhoneRef | None = None
        self.sdk = 0
        self._task: Task | None = None
        self._syslog: Task | None = None
        self._syslog_lines: list[str] = []
        self._samples = 0
        self._sample_timer = QTimer(self)
        self._sample_timer.setSingleShot(True)
        self._sample_timer.timeout.connect(self._sample)
        p = panel
        p.panic_button.clicked.connect(self.analyse_phone)
        p.panic_folder_button.clicked.connect(self.analyse_folder)
        p.syslog_button.toggled.connect(self._syslog_toggled)
        p.syslog_filter.textChanged.connect(lambda _t: self._refilter())
        p.syslog_save.clicked.connect(self.save_syslog)
        p.charging_button.toggled.connect(self._charging_toggled)
        p.sensors_button.clicked.connect(self.read_sensors)
        p.vibrate_button.clicked.connect(self.vibrate)
        p.colours_button.clicked.connect(self.colours)
        p.touch_button.toggled.connect(self._touch_toggled)
        p.checks_save.clicked.connect(self.save_checks)

    # Plumbing ------------------------------------------------------------------------------

    @property
    def busy(self) -> bool:
        return self._task is not None

    def _buttons(self) -> list[QPushButton]:
        p = self.panel
        return [p.panic_button, p.panic_folder_button, p.sensors_button, p.vibrate_button,
                p.colours_button]

    def _run(self, work, done) -> bool:
        if self._task is not None:
            return False
        task = Task(lambda _p: work(), self)
        task.succeeded.connect(lambda r: (self._end(), done(r)))
        task.failed.connect(lambda e: (self._end(), self._failed(e)))
        task.finished.connect(task.deleteLater)
        self._task = task
        for b in self._buttons():
            b.setEnabled(False)
        task.start()
        return True

    def _end(self) -> None:
        self._task = None
        for b in self._buttons():
            b.setEnabled(True)

    def _failed(self, exc: Exception) -> None:
        log.warning("Diagnostics: %s", exc)
        self.panel.result.show_guidance(_error(exc), Tone.WARNING)

    def show_phone(self, phone: PhoneRef | None) -> None:
        self.stop_live()
        self.phone = phone
        self.panel.result.show_guidance(None)
        self.panel.show_panics(None)
        self.panel.sensors.setVisible(False)
        if phone is None:
            return
        self.panel.for_kind(phone.kind)
        self.refresh()

    def refresh(self) -> None:
        """Reads the phone's info once to save a history snapshot (rate-limited)."""
        phone = self.phone
        if phone is None:
            return
        self.panel.show_history(self.history.load(phone.kind, phone.id))

        def work():
            info = self.info.read(phone)
            self.history.record(info)
            sdk = 0
            if phone.kind == "android":
                try:
                    adb = self.hardware._adb()
                    sdk = int(adb.getprops(phone.id).get("ro.build.version.sdk", "0") or 0)
                except Exception:  # noqa: BLE001 - only used to pick the vibrate command
                    sdk = 0
            return sdk, self.history.load(phone.kind, phone.id)

        self._run(work, lambda r: self._history_read(phone, r))

    def _history_read(self, phone: PhoneRef, result) -> None:
        if phone != self.phone:
            return
        self.sdk, snaps = result
        self.panel.show_history(snaps)

    def stop_live(self) -> None:
        self.panel.syslog_button.setChecked(False)
        self.panel.charging_button.setChecked(False)
        if self.panel.touch_button.isChecked():
            self.panel.touch_button.setChecked(False)  # Turns Pointer location off again.

    # Panics --------------------------------------------------------------------------------

    def analyse_phone(self) -> None:
        phone = self.phone
        if phone is None or phone.kind != "iphone":
            return
        self.panel.result.show_guidance(None)
        self._run(lambda: self.panics.from_phone(phone.id), self.panel.show_panics)

    def analyse_folder(self) -> None:
        folder = self.choose_folder("Choose a folder of iPhone crash reports")
        if folder is not None:
            self._run(lambda: analyse_folder(folder), self.panel.show_panics)

    # Live syslog ---------------------------------------------------------------------------

    def _syslog_toggled(self, on: bool) -> None:
        self.panel.syslog_button.setText("Stop" if on else "Start")
        if not on:
            if self._syslog is not None:
                self._syslog.cancel()
            return
        phone = self.phone
        if phone is None or phone.kind != "iphone" or self._syslog is not None:
            self.panel.syslog_button.setChecked(False)
            return
        stream_of = self.iphone.syslog_stream

        async def follow(progress):
            batch: list[str] = []
            loop = asyncio.get_running_loop()
            last = loop.time()
            async for line in stream_of(phone.id):
                batch.append(line)
                if loop.time() - last > 0.2:
                    progress(batch)
                    batch, last = [], loop.time()

        task = Task(follow, self)
        task.progress.connect(self._lines)
        task.failed.connect(self._syslog_failed)
        task.finished.connect(self._syslog_finished)
        self._syslog = task
        task.start()

    def _lines(self, lines) -> None:
        if not isinstance(lines, list):
            return
        self._syslog_lines.extend(lines)
        del self._syslog_lines[:-MAX_LOG_LINES]
        needle = self.panel.syslog_filter.text().lower()
        shown = [x for x in lines if needle in x.lower()] if needle else lines
        if shown:
            self.panel.syslog_view.appendPlainText("\n".join(shown))

    def _refilter(self) -> None:
        needle = self.panel.syslog_filter.text().lower()
        lines = [x for x in self._syslog_lines if needle in x.lower()]
        self.panel.syslog_view.setPlainText("\n".join(lines))

    def _syslog_failed(self, exc: Exception) -> None:
        self.panel.syslog_button.setChecked(False)
        self._failed(exc)

    def _syslog_finished(self) -> None:
        if self._syslog is not None:
            self._syslog.deleteLater()
        self._syslog = None
        self.panel.syslog_button.setChecked(False)

    def save_syslog(self) -> None:
        if not self._syslog_lines:
            return
        path = self.choose_save("iPhone system log.txt")
        if path is not None:
            path.write_text("\n".join(self._syslog_lines) + "\n", encoding="utf-8")
            self.panel.result.show_guidance(Guidance(
                "Log saved", f"{path}. Check it before you share it."), Tone.SUCCESS)

    # Charging ------------------------------------------------------------------------------

    def _charging_toggled(self, on: bool) -> None:
        self.panel.charging_button.setText("Stop" if on else "Measure for a minute")
        self._samples = 0
        if on:
            self._sample()
        else:
            self._sample_timer.stop()

    def _sample(self) -> None:
        phone = self.phone
        if phone is None or not self.panel.charging_button.isChecked():
            return
        if self._task is not None:
            self._sample_timer.start(500)
            return
        self._run(lambda: self.charging.sample(phone), self._sampled)

    def _sampled(self, sample: ChargingSample) -> None:
        self.panel.show_sample(sample)
        self._samples += 1
        if self._samples >= CHARGING_SAMPLES or not self.panel.isVisible():
            self.panel.charging_button.setChecked(False)
        elif self.panel.charging_button.isChecked():
            self._sample_timer.start(2000)

    # Hardware ------------------------------------------------------------------------------

    def read_sensors(self) -> None:
        phone = self.phone
        if phone is not None and phone.kind == "android":
            self._run(lambda: self.hardware.sensors(phone.id), self.panel.show_sensors)

    def vibrate(self) -> None:
        phone, sdk = self.phone, self.sdk
        if phone is None or phone.kind != "android":
            return
        self._run(lambda: self.hardware.vibrate(phone.id, sdk), lambda ok: (
            self.panel.result.show_guidance(
                Guidance("Did the phone vibrate?", "If not, the vibration motor may be "
                         "faulty, or vibration is turned off in Sound settings.") if ok else
                Guidance("This phone can't be asked to vibrate from a PC",
                         "Test it by turning on vibration for the keyboard or ringtone."),
                Tone.INFO)))

    def colours(self) -> None:
        phone = self.phone
        if phone is None or phone.kind != "android":
            return
        self._run(lambda: self.hardware.save_colour_screens(phone.id),
                  lambda paths: self.panel.result.show_guidance(Guidance(
                      "Colour pictures added",
                      f"Open the \"PhoneBridge colour test\" album in the gallery and swipe "
                      f"through the {len(paths)} pictures full screen. Look for dots that "
                      "stay one colour, lines or patches. You can delete the album "
                      "afterwards from the gallery."), Tone.INFO))

    def _touch_toggled(self, on: bool) -> None:
        phone = self.phone
        button = self.panel.touch_button
        if phone is None or phone.kind != "android":
            return
        if on and not self.confirm(
                "Show touches on the phone?",
                "PhoneBridge turns on \"Pointer location\" in Developer options, which draws "
                "a line wherever you touch. Draw across the whole screen: a gap in the line "
                "means a dead spot. Click the button again to turn it off."):
            button.blockSignals(True)
            button.setChecked(False)
            button.blockSignals(False)
            return
        button.setText("Touch test: stop" if on else "Touch test: show touches")
        try:
            self.hardware.touch_test(phone.id, on, user_confirmed=on)
        except Exception as exc:  # noqa: BLE001
            self._failed(exc)

    def save_checks(self) -> None:
        phone = self.phone
        if phone is None:
            return
        path = self.choose_save(f"{phone.label} hardware check.txt")
        if path is None:
            return
        checks = IPHONE_CHECKS if phone.kind == "iphone" else ANDROID_MANUAL_CHECKS
        sensors = []
        for i in range(self.panel.sensors.topLevelItemCount()):
            item = self.panel.sensors.topLevelItem(i)
            sensors.append(SensorReading(item.text(0), item.text(2), item.text(1),
                                         None if item.text(3) == "–" else item.text(3)))
        path.write_text(checklist_text(phone.label, checks, self.panel.results(), sensors),
                        encoding="utf-8")
        self.panel.result.show_guidance(Guidance("Results saved", str(path)), Tone.SUCCESS)

    def wait(self, ms: int = 10_000) -> None:
        self.stop_live()
        self._sample_timer.stop()
        for task in (self._task, self._syslog):
            if task is not None:
                task.wait(ms)
