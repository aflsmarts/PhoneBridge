"""Version 2, item 7: hardware and sensor test checklist.

- Android: the live sensor list and latest readings (``dumpsys sensorservice``), a short
  vibration (``cmd vibrator``), full-screen colour test pictures saved to PhoneBridge's own
  folder (add-only: an existing picture is never replaced), and the touch test, which turns
  on "Pointer location" only after the user confirms and turns it off again afterwards.
- iPhone: nothing can be shown on its screen or read from its sensors over USB, so it is a
  guided manual checklist with pass/fail ticks.
- Speaker, microphone and camera checks are guided manual steps on both phones.
No Qt here.
"""

from __future__ import annotations

import logging
import re
import shlex
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from phonebridge.devices.adb import Adb, AdbError
from phonebridge.domain import guidance
from phonebridge.domain.guidance import PhoneBridgeError
from phonebridge.domain.png import solid_png
from phonebridge.transfer.target import DeviceDisconnected

log = logging.getLogger(__name__)

COLOUR_FOLDER = "/sdcard/Pictures/PhoneBridge colour test"
COLOURS = (("1 White", (255, 255, 255)), ("2 Black", (0, 0, 0)), ("3 Red", (255, 0, 0)),
           ("4 Green", (0, 255, 0)), ("5 Blue", (0, 0, 255)), ("6 Grey", (128, 128, 128)))


@dataclass(frozen=True)
class SensorReading:
    name: str
    vendor: str
    kind: str  # e.g. "accelerometer"
    latest: str | None  # The most recent values, if the phone shows them.


@dataclass(frozen=True)
class ManualCheck:
    key: str
    title: str
    how: str


SHARED_CHECKS = (
    ManualCheck("speaker", "Loudspeaker", "Play a song or a ringtone at full volume. It should "
                "be clear, with no crackling."),
    ManualCheck("earpiece", "Earpiece", "Call someone (or voicemail) and hold the phone to "
                "your ear."),
    ManualCheck("mic", "Microphones", "Record a voice memo, then a video with sound, and play "
                "both back."),
    ManualCheck("rear_camera", "Rear cameras", "Take a photo with each lens (wide, ultra "
                "wide, zoom) and check it's sharp, with no spots."),
    ManualCheck("front_camera", "Front camera", "Take a selfie and record a short selfie "
                "video."),
    ManualCheck("flash", "Flash / torch", "Turn on the torch from the quick settings."),
    ManualCheck("buttons", "Buttons", "Press volume up, volume down and the side button."),
    ManualCheck("charging", "Charging port", "Plug in a charger; the phone should show it's "
                "charging straight away, without wiggling the cable."),
    ManualCheck("wifi_bt", "Wi-Fi and Bluetooth", "Join a Wi-Fi network and pair Bluetooth "
                "headphones."),
)
IPHONE_CHECKS = (
    ManualCheck("screen", "Screen and touch", "Open Notes and draw slowly across the whole "
                "screen; the line should never break. Check for dead pixels on a white page."),
    ManualCheck("face_id", "Face ID / Touch ID", "Settings > Face ID & Passcode: set up an "
                "alternate appearance (you can delete it after)."),
    ManualCheck("true_tone", "True Tone", "Settings > Display & Brightness: True Tone should "
                "be there. It disappears after some screen replacements."),
    ManualCheck("proximity", "Proximity sensor", "During a call, cover the top of the screen; "
                "it should turn off."),
    ManualCheck("motion", "Compass and motion", "Open the Compass app and turn around; "
                "rotate the phone in Photos."),
    ManualCheck("vibration", "Vibration", "Flip the ring/silent switch or Action button."),
    ManualCheck("sim", "SIM and calls", "Make a call and send a text."),
) + SHARED_CHECKS
ANDROID_MANUAL_CHECKS = SHARED_CHECKS + (
    ManualCheck("fingerprint", "Fingerprint / face unlock", "Settings > Security: add a "
                "fingerprint (you can delete it after)."),
    ManualCheck("sim", "SIM and calls", "Make a call and send a text."),
)

_SENSOR_LINE = re.compile(r"^0x[0-9a-fA-F]+\)\s*(?P<name>[^|]+)\|\s*(?P<vendor>[^|]*)\|(?P<rest>.*)$")
_TYPE = re.compile(r"android\.sensor\.([a-z_]+)")
_EVENTS_HEADER = re.compile(r"^(?P<name>.+?): last \d+ events")
_EVENT_VALUES = re.compile(r"\)\s*(?P<values>-?[\d.]+(?:,\s*-?[\d.]+)*)")


def parse_sensorservice(text: str) -> list[SensorReading]:
    sensors: dict[str, tuple[str, str]] = {}
    latest: dict[str, str] = {}
    current = None
    for raw in text.splitlines():
        line = raw.strip()
        match = _SENSOR_LINE.match(line)
        if match:
            kind = _TYPE.search(match.group("rest"))
            sensors[match.group("name").strip()] = (
                match.group("vendor").strip(), kind.group(1) if kind else "other")
            continue
        header = _EVENTS_HEADER.match(line)
        if header:
            current = header.group("name").strip()
            continue
        values = _EVENT_VALUES.search(line)
        if current and values:
            latest[current] = values.group("values").strip().rstrip(",")
    return [SensorReading(name, vendor, kind, latest.get(name))
            for name, (vendor, kind) in sensors.items()]


class HardwareChecks:
    def __init__(self, adb_provider: Callable[[], Adb | None]):
        self.adb_provider = adb_provider

    def _adb(self) -> Adb:
        adb = self.adb_provider()
        if adb is None:
            raise PhoneBridgeError(guidance.ADB_MISSING)
        return adb

    def sensors(self, serial: str) -> list[SensorReading]:
        try:
            result = self._adb().shell(serial, "dumpsys sensorservice", timeout=30)
        except AdbError as exc:
            raise DeviceDisconnected(str(exc)) from exc
        return parse_sensorservice(result.stdout)

    def vibrate(self, serial: str, sdk: int) -> bool:
        if sdk >= 31:
            command = "cmd vibrator_manager synced oneshot 500"
        elif sdk >= 26:
            command = "cmd vibrator vibrate 500 phonebridge"
        else:
            return False
        try:
            result = self._adb().shell(serial, command, timeout=15)
        except AdbError as exc:
            raise DeviceDisconnected(str(exc)) from exc
        return result.returncode == 0 and "error" not in result.stderr.lower()

    def save_colour_screens(self, serial: str) -> list[str]:
        """Adds the colour pictures to PhoneBridge's own folder; ones already there are
        left as they are. Returns the paths on the phone."""
        adb = self._adb()
        adb.shell(serial, f"mkdir -p {shlex.quote(COLOUR_FOLDER)}")
        paths = []
        with tempfile.TemporaryDirectory(prefix="phonebridge-colours-") as tmp:
            for name, rgb in COLOURS:
                remote = f"{COLOUR_FOLDER}/{name}.png"
                paths.append(remote)
                exists = adb.shell(serial, f"stat -c %s {shlex.quote(remote)}")
                if exists.returncode == 0 and exists.stdout.strip().isdigit():
                    continue  # Add-only: never replace a file on the phone.
                local = Path(tmp) / f"{name}.png"
                local.write_bytes(solid_png(1080, 2400, rgb))
                result = adb.run("push", str(local), remote, serial=serial, timeout=60)
                if result.returncode != 0:
                    raise DeviceDisconnected(result.stderr.strip() or "adb push failed")
        from phonebridge.devices.android_target import AndroidTarget

        AndroidTarget(adb, serial).refresh_media(paths)  # So they show in the gallery.
        return paths

    def touch_test(self, serial: str, on: bool, *, user_confirmed: bool = False) -> None:
        try:
            self._adb().set_pointer_location(serial, on, user_confirmed=user_confirmed)
        except AdbError as exc:
            raise DeviceDisconnected(str(exc)) from exc


def checklist_text(device: str, checks: tuple[ManualCheck, ...], results: dict[str, bool | None],
                   sensors: list[SensorReading] | None = None) -> str:
    lines = [f"Hardware check: {device}", datetime.now().strftime("%d %B %Y, %H:%M"), ""]
    for check in checks:
        state = results.get(check.key)
        mark = "PASS" if state is True else "FAIL" if state is False else "not checked"
        lines.append(f"[{mark}] {check.title}")
    if sensors:
        lines += ["", "Sensors the phone reports:"]
        lines += [f"- {s.name} ({s.kind}, {s.vendor})" + (f": {s.latest}" if s.latest else "")
                  for s in sensors]
    return "\n".join(lines) + "\n"
