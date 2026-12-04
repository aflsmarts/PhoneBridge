"""Version 2, item 7: the iPhone panic analyser.

Reads ``panic-full-*.ips`` (and older ``panic-base`` / plain-text) files from crash reports
already copied to the PC. It never touches the phone: reports are copied (never cleared) by
the logs tool or by :meth:`PanicAnalyser.from_phone`, which copies into a temporary folder.

*Limit:* matching a panic to a part is a well-known pattern match, not proof. Each finding
says "likely" or "possible" with the line it is based on, never "this part is broken".
No Qt here.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import tempfile
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Rule:
    pattern: re.Pattern[str]
    part: str
    likely: bool  # True: "likely", False: "possible"
    advice: str


def _rule(pattern: str, part: str, likely: bool, advice: str) -> Rule:
    return Rule(re.compile(pattern, re.IGNORECASE), part, likely, advice)


# Most specific first; a panic gets the first rule that matches.
RULES: tuple[Rule, ...] = (
    _rule(r"missing sensor\(s\):.*\bmic1\b", "charging-port flex (bottom microphone)", True,
          "The charging-port flex carries the bottom microphone; a damaged or unplugged one "
          "makes the iPhone restart every few minutes."),
    _rule(r"missing sensor\(s\):.*\bmic2\b", "top microphone / power-button flex", True,
          "On many models the second microphone is on the power-button or flash flex."),
    _rule(r"missing sensor\(s\):.*\bPrs0\b", "barometer (often on the charging-port flex)",
          True, "On iPhone X and later the pressure sensor sits on the charging-port flex."),
    _rule(r"missing sensor\(s\):.*\bTG0[BV]\b", "battery or battery connector", True,
          "The battery's temperature sensor didn't answer: often a non-genuine or loose "
          "battery."),
    _rule(r"missing sensor\(s\):", "a sensor flex cable", False,
          "A sensor the system checks didn't answer. Note which sensor is named."),
    _rule(r"thermalmonitord", "a sensor the system can't read (often the charging-port flex "
          "or battery)", False,
          "The thermal monitor couldn't read its sensors in time."),
    _rule(r"\bANS2?\b|nand|nvme|\bs3e\b", "storage (NAND)", False,
          "The storage chip or its controller reported a fault; back up as soon as you can."),
    _rule(r"baseband|\bbbpd\b|\bBBPS\b|\bmav\d*\b", "baseband (mobile modem)", False,
          "The modem crashed or didn't start. Also seen with a damaged SIM tray or antenna."),
    _rule(r"\bAOP\b|always.on processor", "always-on processor / a sensor on its bus", False,
          "Usually a faulty flex cable (Face ID, proximity or a sensor) upsetting the AOP."),
    _rule(r"\bi2c\b|\bI2C\d", "a part on an I2C bus (camera, Face ID or a sensor)", False,
          "Unplug recently replaced parts one at a time to find it."),
    _rule(r"\bSMC\b|\bPMU\b|power ?management", "power management", False,
          "The power controller reported a fault; often the battery or logic board."),
    _rule(r"\bGPU\b|\bAGX\b", "graphics processor / logic board", False,
          "Graphics faults point to the logic board or overheating."),
    _rule(r"watchdog", "software or the logic board", False,
          "A watchdog timeout without a named sensor is often software. Update iOS first."),
)


@dataclass(frozen=True)
class PanicFinding:
    file: str
    when: datetime | None
    os_version: str | None
    part: str | None  # None: no rule matched.
    likely: bool
    evidence: str  # The line the finding is based on.
    advice: str

    @property
    def wording(self) -> str:
        if self.part is None:
            return "No known pattern"
        return f"{'Likely' if self.likely else 'Possible'}: {self.part}"


@dataclass
class PanicSummary:
    findings: list[PanicFinding]
    files_read: int

    def by_part(self) -> list[tuple[str, int]]:
        counts = Counter(f.part for f in self.findings if f.part)
        return counts.most_common()


def _panic_text(raw: str) -> tuple[str, str | None, datetime | None]:
    """The panic string, OS version and time from an .ips file (JSON or plain text)."""
    os_version, when = None, None
    lines = raw.split("\n", 1)
    try:
        header = json.loads(lines[0])
        os_version = header.get("os_version")
        stamp = header.get("timestamp")
        if stamp:
            try:
                when = datetime.strptime(stamp[:19], "%Y-%m-%d %H:%M:%S")
            except ValueError:
                pass
        if len(lines) > 1:
            try:
                body = json.loads(lines[1])
                text = body.get("panicString") or body.get("panic_string") or ""
                if text:
                    return text, os_version, when
            except ValueError:
                pass
            return lines[1], os_version, when
    except ValueError:
        pass
    return raw, os_version, when


def _when_from_name(name: str) -> datetime | None:
    match = re.search(r"(\d{4}-\d{2}-\d{2})-(\d{6})", name)
    if not match:
        return None
    try:
        return datetime.strptime(match.group(1) + match.group(2), "%Y-%m-%d%H%M%S")
    except ValueError:
        return None


def analyse_text(name: str, raw: str) -> PanicFinding:
    text, os_version, when = _panic_text(raw)
    when = when or _when_from_name(name)
    first_line = text.strip().splitlines()[0][:300] if text.strip() else ""
    for rule in RULES:
        match = rule.pattern.search(text)
        if match:
            # The evidence is the line holding the match.
            start = text.rfind("\n", 0, match.start()) + 1
            end = text.find("\n", match.end())
            line = text[start:end if end >= 0 else None].strip()
            return PanicFinding(name, when, os_version, rule.part, rule.likely, line[:300],
                                rule.advice)
    return PanicFinding(name, when, os_version, None, False, first_line,
                        "No pattern PhoneBridge knows. A repair shop can read the file.")


def is_panic_file(path: Path) -> bool:
    name = path.name.lower()
    return name.startswith(("panic-full", "panic-base")) and path.suffix.lower() in {
        ".ips", ".panic", ".txt", ""}


def analyse_folder(folder: Path) -> PanicSummary:
    findings = []
    files = sorted(p for p in folder.rglob("*") if p.is_file() and is_panic_file(p))
    for path in files:
        try:
            raw = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            log.info("Couldn't read %s: %s", path.name, exc)
            continue
        findings.append(analyse_text(path.name, raw))
    findings.sort(key=lambda f: f.when or datetime.min, reverse=True)
    log.info("Panic analyser: %d panic file(s), %d matched a pattern", len(findings),
             sum(1 for f in findings if f.part))
    return PanicSummary(findings, len(files))


class PanicAnalyser:
    def __init__(self, iphone_diagnostics):
        self.iphone = iphone_diagnostics

    def from_phone(self, udid: str) -> PanicSummary:
        """Copies the crash reports (copy only) to a temporary folder and analyses them."""
        with tempfile.TemporaryDirectory(prefix="phonebridge-panics-") as tmp:
            asyncio.run(self.iphone.crash_reports(udid, Path(tmp)))
            return analyse_folder(Path(tmp))
