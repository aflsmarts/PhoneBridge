"""Version 2, item 4: APK backup, installing an APK the user picks, and screenshots.

- APK backup pulls each app's APK files (``pm path``; several for apps delivered as split
  APKs) to a PC folder. Only the app itself is copied, not its data.
- Installing uses ``adb install`` (``install-multiple`` for split APKs) *without* ``-r`` or
  ``-d``, so an app that's already on the phone is never replaced or downgraded. The user
  confirms first.
- A screenshot is streamed with ``exec-out screencap -p`` straight to the PC, so nothing is
  saved on the phone.
No Qt here.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from phonebridge.devices.adb import Adb, AdbError
from phonebridge.devices.app_list import AppInfo
from phonebridge.domain.guidance import Guidance, PhoneBridgeError
from phonebridge.services.iphone_files_service import FileResult, FilesReport, Progress
from phonebridge.transfer.engine import unique_name
from phonebridge.transfer.target import DeviceDisconnected

log = logging.getLogger(__name__)

INSTALL_ERRORS: dict[str, Guidance] = {
    "INSTALL_FAILED_ALREADY_EXISTS": Guidance(
        "That app is already on the phone",
        "PhoneBridge only installs apps that aren't there yet, so the one on the phone was "
        "left exactly as it is. To update it, use the Play Store or the app's own updater."),
    "INSTALL_FAILED_VERSION_DOWNGRADE": Guidance(
        "The phone has a newer version",
        "PhoneBridge never replaces an app with an older version, so nothing changed."),
    "INSTALL_FAILED_UPDATE_INCOMPATIBLE": Guidance(
        "That app is already on the phone",
        "A version signed differently is installed. PhoneBridge doesn't replace it."),
    "INSTALL_FAILED_INSUFFICIENT_STORAGE": Guidance(
        "Not enough space on the phone",
        "Free up some space on the phone, then try again."),
    "INSTALL_FAILED_USER_RESTRICTED": Guidance(
        "The phone blocked the install",
        "Some phones (Xiaomi, Oppo, Vivo) need an extra switch for installs from a PC.",
        ("Open Settings > Additional settings > Developer options.",
         "Turn on \"Install via USB\" (it may ask you to sign in), then try again.")),
    "INSTALL_FAILED_NO_MATCHING_ABIS": Guidance(
        "This APK isn't made for this phone",
        "It was built for a different type of processor. Get the right version from the app's "
        "developer."),
    "INSTALL_FAILED_OLDER_SDK": Guidance(
        "This app needs a newer Android version", "This phone's Android is too old for it."),
    "INSTALL_PARSE_FAILED": Guidance(
        "That file isn't a working APK",
        "It may be damaged or only part of a split app. For split apps, choose all of the "
        "app's .apk files together."),
    "INSTALL_FAILED_VERIFICATION_FAILURE": Guidance(
        "Google Play Protect blocked the app",
        "The phone decided not to install it. PhoneBridge doesn't override that."),
}
INSTALL_FAILED = Guidance("The app wasn't installed", "The phone refused it. Details are in "
                                                      "the log file.")
INSTALL_DONE = Guidance("App installed", "You'll find it in the phone's app list.")


def install_problem(output: str) -> Guidance | None:
    """None if the install succeeded, otherwise what to tell the user."""
    if "Success" in output and "Failure" not in output and "failed" not in output.lower():
        return None
    for code, item in INSTALL_ERRORS.items():
        if code in output:
            return item
    if "canceled by user" in output.lower() or "user_restricted" in output.lower():
        return INSTALL_ERRORS["INSTALL_FAILED_USER_RESTRICTED"]
    return INSTALL_FAILED


class AndroidAppsService:
    def __init__(self, adb_provider: Callable[[], Adb | None]):
        self.adb_provider = adb_provider

    def _adb(self) -> Adb:
        adb = self.adb_provider()
        if adb is None:
            from phonebridge.domain import guidance

            raise PhoneBridgeError(guidance.ADB_MISSING)
        return adb

    def apk_paths(self, serial: str, package: str) -> list[str]:
        result = self._adb().shell(serial, f"pm path {package}")
        return [line[len("package:"):].strip() for line in result.stdout.splitlines()
                if line.startswith("package:")]

    def backup_apks(self, serial: str, apps: list[AppInfo], destination: Path,
                    progress: Callable[[Progress], None]) -> FilesReport:
        adb = self._adb()
        report = FilesReport()
        for index, app in enumerate(apps):
            progress(Progress(index, len(apps), app.id))
            folder_name = f"{app.id}-{app.version}" if app.version else app.id
            folder = destination / folder_name
            if folder.is_dir() and any(folder.glob("*.apk")):
                report.results.append(FileResult(folder, app.id, "already there"))
                continue
            paths = self.apk_paths(serial, app.id)
            if not paths:
                report.results.append(FileResult(folder, app.id, "failed",
                                                 "The phone didn't say where this app is"))
                continue
            temp = destination / f".{folder_name}.part"
            temp.mkdir(parents=True, exist_ok=True)
            try:
                for remote in paths:
                    local = temp / remote.rsplit("/", 1)[-1]
                    try:
                        result = adb.run("pull", remote, str(local), serial=serial, timeout=1800)
                    except AdbError as exc:
                        raise DeviceDisconnected(str(exc)) from exc
                    if result.returncode != 0 or not local.is_file() or local.stat().st_size == 0:
                        if "not found" in result.stderr or "no devices" in result.stderr:
                            raise DeviceDisconnected(result.stderr.strip())
                        raise OSError(result.stderr.strip() or "adb pull failed")
                temp.rename(folder)
                report.results.append(FileResult(folder, app.id, "copied"))
            except DeviceDisconnected:
                _remove_tree(temp)
                raise
            except OSError as exc:
                _remove_tree(temp)
                report.results.append(FileResult(folder, app.id, "failed", str(exc)))
        progress(Progress(len(apps), len(apps), ""))
        return report

    def install(self, serial: str, apks: list[Path], *, user_confirmed: bool) -> Guidance:
        if not user_confirmed:
            raise PermissionError("Installing an app needs the user's confirmation")
        apks = [a for a in apks if a.suffix.lower() == ".apk" and a.is_file()]
        if not apks:
            return INSTALL_ERRORS["INSTALL_PARSE_FAILED"]
        try:
            result = self._adb().install(serial, apks)
        except AdbError as exc:
            raise DeviceDisconnected(str(exc)) from exc
        problem = install_problem(result.stdout + "\n" + result.stderr)
        log.info("Install of %s: %s", ", ".join(a.name for a in apks),
                 "done" if problem is None else problem.title)
        return problem or INSTALL_DONE

    def screenshot(self, serial: str, folder: Path, label: str = "Screenshot") -> Path:
        try:
            data = self._adb().exec_out(serial, "screencap -p")
        except AdbError as exc:
            raise DeviceDisconnected(str(exc)) from exc
        if not data.startswith(b"\x89PNG"):
            # Very old adb/Android versions rewrite line endings in exec-out output.
            data = data.replace(b"\r\n", b"\n")
            if not data.startswith(b"\x89PNG"):
                raise OSError("The phone didn't send a picture")
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d %H.%M.%S")
        name = unique_name(f"{label} {stamp}.png", set(os.listdir(folder)))
        path = folder / name
        path.write_bytes(data)
        return path


def _remove_tree(folder: Path) -> None:
    """Remove PhoneBridge's own unfinished folder on the PC (never anything on a phone)."""
    import shutil

    shutil.rmtree(folder, ignore_errors=True)
