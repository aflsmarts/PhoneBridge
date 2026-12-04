"""Version 2, item 6: screen mirroring.

- **Android, mirror and control** with scrcpy (Apache-2.0, a separate program PhoneBridge
  starts; not bundled). It needs USB debugging to be on already, so a phone with a broken
  screen that never had it turned on can't be mirrored, and the app says so. scrcpy copies
  its small helper to the phone's temporary folder while it runs and removes it when it
  stops; nothing else is written.
- **iPhone, view only** from repeated screenshots (a few frames a second; no control is
  possible over USB). *Limit:* the iPhone's screenshot service needs Apple's developer disk
  image, and on iOS 17+ Developer Mode and a tunnel that needs admin rights on Windows, so
  this may not work on every PC. PhoneBridge never mounts anything on the iPhone itself.
No Qt here.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from phonebridge.devices.adb import Adb
from phonebridge.domain import guidance
from phonebridge.domain.guidance import Guidance, PhoneBridgeError

log = logging.getLogger(__name__)

SCRCPY_URL = "https://github.com/Genymobile/scrcpy/releases"

SCRCPY_MISSING = Guidance(
    "Screen mirroring needs scrcpy",
    "scrcpy is a free, open-source program that shows an Android phone's screen on the PC "
    "and lets you use it with the mouse and keyboard. PhoneBridge starts it for you.",
    ("Open the download page and get the Windows zip (scrcpy-win64).",
     "Unzip it into PhoneBridge's tools folder, in a folder called \"scrcpy\" (the button "
     "below opens it), or anywhere on your PATH.",
     "Click \"Mirror the screen\" again."),
    link=SCRCPY_URL, link_text="Download scrcpy")
ANDROID_NEEDS_DEBUGGING = Guidance(
    "USB debugging must already be on",
    "Mirroring works only if USB debugging was turned on before. If the screen is broken "
    "and it was never turned on, it can't be turned on from the PC. A repair shop can "
    "connect a screen, or try a USB-C to HDMI adapter if the phone supports video out.")
SCRCPY_FAILED = Guidance(
    "The mirror window closed",
    "scrcpy stopped straight away. Unlock the phone, check it's still allowed for USB "
    "debugging, and try again. Details are in the log file.")
IPHONE_VIEW_LIMIT = Guidance(
    "Showing an iPhone screen may not work on every PC",
    "This is view only, a few pictures a second. It uses the iPhone's screenshot service, "
    "which needs Apple's developer image on the iPhone, and on iOS 17 or newer Developer "
    "Mode plus a connection that needs admin rights on Windows. PhoneBridge doesn't set any "
    "of that up for you.")


def scrcpy_executable_name() -> str:
    return "scrcpy.exe" if sys.platform == "win32" else "scrcpy"


def find_scrcpy(tools: Path) -> Path | None:
    ours = tools / "scrcpy" / scrcpy_executable_name()
    if ours.is_file():
        return ours
    for found in (tools / "scrcpy").glob(f"*/{scrcpy_executable_name()}"):
        return found  # The zip unpacks into a versioned folder.
    on_path = shutil.which("scrcpy")
    return Path(on_path) if on_path else None


class Launcher(Protocol):
    def __call__(self, args: list[str], env: dict[str, str]) -> object: ...


def popen_launcher(args: list[str], env: dict[str, str]) -> subprocess.Popen:
    kwargs = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
    return subprocess.Popen(args, env=env, stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, **kwargs)


class MirrorService:
    def __init__(self, adb_provider: Callable[[], Adb | None], tools: Path,
                 iphone_screen=None, launcher: Launcher = popen_launcher):
        self.adb_provider = adb_provider
        self.tools = tools
        self.iphone_screen = iphone_screen
        self.launcher = launcher
        self.running: dict[str, object] = {}

    def android_mirror(self, serial: str, label: str) -> object:
        """Starts scrcpy for one phone (or returns the one already running)."""
        adb = self.adb_provider()
        if adb is None:
            raise PhoneBridgeError(guidance.ADB_MISSING)
        current = self.running.get(serial)
        if current is not None and getattr(current, "poll", lambda: None)() is None:
            return current
        scrcpy = find_scrcpy(self.tools)
        if scrcpy is None:
            raise PhoneBridgeError(SCRCPY_MISSING)
        env = dict(os.environ)
        env["ADB"] = adb.adb_path  # scrcpy uses the same ADB as PhoneBridge.
        args = [str(scrcpy), "--serial", serial, "--window-title", f"{label} (PhoneBridge)",
                "--stay-awake"]
        log.info("Starting scrcpy for %s", serial)
        process = self.launcher(args, env)
        self.running[serial] = process
        return process

    def stop_all(self) -> None:
        for process in self.running.values():
            terminate = getattr(process, "terminate", None)
            if terminate is not None:
                try:
                    terminate()
                except OSError:
                    pass
        self.running.clear()

    def iphone_frame(self, udid: str) -> bytes:
        """One PNG of the iPhone's screen. Raises with :data:`IPHONE_VIEW_LIMIT` if the
        iPhone's screenshot service isn't available."""
        if self.iphone_screen is None:
            raise PhoneBridgeError(IPHONE_VIEW_LIMIT)
        try:
            data = asyncio.run(self.iphone_screen.screenshot(udid))
        except PhoneBridgeError:
            raise
        except Exception as exc:  # noqa: BLE001 - shown as the limitation
            log.info("iPhone screenshot failed: %s", exc)
            raise PhoneBridgeError(IPHONE_VIEW_LIMIT, str(exc)) from exc
        if not data.startswith(b"\x89PNG") and not data.startswith(b"\xff\xd8"):
            raise PhoneBridgeError(IPHONE_VIEW_LIMIT, "Not a picture")
        return data


class PyMobileDeviceScreenBackend:
    async def screenshot(self, udid: str) -> bytes:
        from pymobiledevice3.lockdown import create_using_usbmux
        from pymobiledevice3.services.screenshot import ScreenshotService

        lockdown = await create_using_usbmux(serial=udid, autopair=False, connection_type="USB")
        try:
            service = ScreenshotService(lockdown)
            try:
                return await service.take_screenshot()
            finally:
                close = getattr(service, "close", None)
                if close is not None:
                    result = close()
                    if asyncio.iscoroutine(result):
                        await result
        finally:
            await lockdown.close()
