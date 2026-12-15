"""Version 2, item 7: Android bug report, screen recording, fastboot restart and ADB over
Wi-Fi.

- **Bug report:** ``adb bugreport`` saved as a zip on the PC. It holds personal data, so the
  UI warns first. Android itself also keeps a copy in its own bug report folder, as it does
  for any bug report; PhoneBridge doesn't delete it (that would need ``rm``).
- **Screen recording:** ``screenrecord --output-format=h264 -`` streamed through exec-out to
  the PC and remuxed to MP4 with the bundled ffmpeg, so nothing is saved on the phone.
  *Limit:* phones that can't stream it (older Android, some makers) are told to record
  with scrcpy instead.
- **Fastboot:** only ``fastboot reboot``.
- **ADB over Wi-Fi:** off by default and confirmed. It leaves a debugging port open on the
  network until the phone restarts, so there's a one-click "back to USB only".
No Qt here.
"""

from __future__ import annotations

import logging
import re
import subprocess
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from phonebridge.devices.adb import Adb, AdbError
from phonebridge.devices.fastboot import Fastboot, find_fastboot
from phonebridge.domain import guidance
from phonebridge.domain.guidance import Guidance, PhoneBridgeError
from phonebridge.transfer.target import DeviceDisconnected

log = logging.getLogger(__name__)

BUGREPORT_WARNING = Guidance(
    "A bug report holds a lot of personal information",
    "It includes app names, accounts, Wi-Fi networks, locations and recent activity. It's "
    "saved only on this PC. Share it only with someone you trust, such as the phone maker's "
    "support. The phone also keeps its own copy, as it does for every bug report.")
RECORDING_UNSUPPORTED = Guidance(
    "This phone can't stream a screen recording",
    "Use the phone's own screen recorder (in quick settings), or install scrcpy and record "
    "with it.")
WIFI_WARNING = Guidance(
    "Turn on ADB over Wi-Fi?",
    "Anyone on the same Wi-Fi who knows how could then try to connect to the phone's "
    "debugging port (the phone still has to have allowed this PC). It stays open until the "
    "phone restarts or you click \"Back to USB only\". Only use it on a network you trust.")
NO_FASTBOOT = Guidance(
    "No phone found on the bootloader screen",
    "Check the cable. On Windows the phone may need its maker's USB driver in bootloader "
    "mode. PhoneBridge can only restart it; it never flashes or unlocks anything.")
_IP = re.compile(r"inet (\d{1,3}(?:\.\d{1,3}){3})/")


def phone_ip(text: str) -> str | None:
    for ip in _IP.findall(text):
        if not ip.startswith("127."):
            return ip
    return None


class AndroidAdvanced:
    def __init__(self, adb_provider: Callable[[], Adb | None],
                 ffmpeg: Callable[[], str | None] = lambda: None,
                 fastboot_factory: Callable[[Adb | None], Fastboot | None] | None = None):
        self.adb_provider = adb_provider
        self.ffmpeg = ffmpeg
        self.fastboot_factory = fastboot_factory or self._default_fastboot

    @staticmethod
    def _default_fastboot(adb: Adb | None) -> Fastboot | None:
        path = find_fastboot(adb.adb_path if adb else None)
        return Fastboot(path) if path else None

    def _adb(self) -> Adb:
        adb = self.adb_provider()
        if adb is None:
            raise PhoneBridgeError(guidance.ADB_MISSING)
        return adb

    def bugreport(self, serial: str, folder: Path) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"bugreport {datetime.now():%Y-%m-%d %H.%M.%S}.zip"
        try:
            result = self._adb().bugreport(serial, target)
        except AdbError as exc:
            raise DeviceDisconnected(str(exc)) from exc
        if result.returncode != 0 or not target.is_file():
            # Old Android (before 7) prints a text report instead of writing a zip.
            if result.stdout.strip() and not target.exists():
                text = target.with_suffix(".txt")
                text.write_text(result.stdout, encoding="utf-8")
                return text
            raise DeviceDisconnected(result.stderr.strip() or "adb bugreport failed")
        log.info("Bug report saved (%d bytes)", target.stat().st_size)
        return target

    def record_screen(self, serial: str, seconds: int, folder: Path) -> Path:
        seconds = max(1, min(int(seconds), 180))
        try:
            data = self._adb().exec_out(
                serial, f"screenrecord --output-format=h264 --time-limit {seconds} -",
                timeout=seconds + 30)
        except AdbError as exc:
            if "unknown option" in str(exc).lower() or "unrecognized" in str(exc).lower():
                raise PhoneBridgeError(RECORDING_UNSUPPORTED) from exc
            raise DeviceDisconnected(str(exc)) from exc
        if len(data) < 64 or b"Unknown option" in data[:200] or b"usage" in data[:200].lower():
            raise PhoneBridgeError(RECORDING_UNSUPPORTED)
        folder.mkdir(parents=True, exist_ok=True)
        stamp = f"Screen recording {datetime.now():%Y-%m-%d %H.%M.%S}"
        raw = folder / f"{stamp}.h264"
        raw.write_bytes(data)
        ffmpeg = self.ffmpeg()
        if not ffmpeg:
            return raw  # Plays in VLC; MP4 needs ffmpeg.
        mp4 = folder / f"{stamp}.mp4"
        result = subprocess.run([ffmpeg, "-loglevel", "error", "-y", "-framerate", "30",
                                 "-i", str(raw), "-c", "copy", str(mp4)],
                                capture_output=True, timeout=120)
        if result.returncode == 0 and mp4.is_file() and mp4.stat().st_size > 0:
            raw.unlink()  # PhoneBridge's own temporary file on the PC.
            return mp4
        mp4.unlink(missing_ok=True)  # A half-written file PhoneBridge just made on the PC.
        log.info("Remux failed, keeping the raw recording: %s", result.stderr[-300:])
        return raw

    def fastboot_phones(self) -> list[str]:
        fastboot = self.fastboot_factory(self.adb_provider())
        return fastboot.devices() if fastboot else []

    def fastboot_restart(self, *, user_confirmed: bool) -> Guidance:
        fastboot = self.fastboot_factory(self.adb_provider())
        phones = fastboot.devices() if fastboot else []
        if not phones:
            return NO_FASTBOOT
        for serial in phones:
            fastboot.reboot(serial, user_confirmed=user_confirmed)
        return Guidance("The phone is restarting",
                        f"Restarted {len(phones)} phone(s) from the bootloader screen.")

    # ADB over Wi-Fi ----------------------------------------------------------------------

    def wifi_on(self, serial: str, *, user_confirmed: bool) -> str:
        """Returns the ``ip:port`` the PC is now connected to."""
        if not user_confirmed:
            raise PermissionError("ADB over Wi-Fi needs the user's confirmation")
        adb = self._adb()
        try:
            ip = phone_ip(adb.shell(serial, "ip -f inet addr show wlan0").stdout)
            if ip is None:
                raise PhoneBridgeError(Guidance("The phone isn't on Wi-Fi",
                                                "Connect it to Wi-Fi first, then try again."))
            adb.tcpip(serial, 5555)
            address = f"{ip}:5555"
            result = adb.connect(address)
        except AdbError as exc:
            raise DeviceDisconnected(str(exc)) from exc
        if "connected" not in result.stdout.lower():
            raise PhoneBridgeError(Guidance("Couldn't connect over Wi-Fi",
                                            "Check the PC and phone are on the same network. "
                                            "The phone is still usable over USB."))
        log.info("ADB over Wi-Fi turned on for %s", serial)
        return address

    def pair(self, address: str, code: str, connect_address: str | None, *,
             user_confirmed: bool) -> str:
        """Android 11+ Wireless debugging: pair with the code, then connect."""
        if not user_confirmed:
            raise PermissionError("Pairing needs the user's confirmation")
        adb = self._adb()
        result = adb.pair(address, code)
        if "success" not in result.stdout.lower():
            raise PhoneBridgeError(Guidance("Pairing didn't work",
                                            "Check the address and the 6-digit code on the "
                                            "phone's Wireless debugging screen."))
        if connect_address:
            adb.connect(connect_address)
        return connect_address or address

    def wifi_off(self, address: str) -> Guidance:
        adb = self._adb()
        try:
            adb.usb_only(address)
        except AdbError as exc:
            log.info("adb usb: %s", exc)
        try:
            adb.disconnect(address)
        except AdbError as exc:
            log.info("adb disconnect: %s", exc)
        log.info("ADB over Wi-Fi turned off for %s", address)
        return Guidance("Back to USB only", "The phone's network debugging port is closed. "
                                            "Plug it in with a cable to keep using it.")
