"""Version 2, item 5: the opt-in Android bloatware remover.

Safety, in order:

- Only *preinstalled* (system) apps are offered, because ``pm uninstall --user 0`` on an
  app the user installed removes it for good. The phone's own system-app list is read again
  right before each change, so an app that isn't a system app is refused.
- Core packages (:func:`phonebridge.domain.bloatware.is_core`) are never offered and are
  refused here too, even if asked for.
- Each app is changed on its own, after the user ticked it and confirmed.
- Only the two ADB forms in :data:`phonebridge.devices.adb.PACKAGE_CHANGES` are used. Both
  keep the app in the system image, so each has an undo.
- Every change is written to a restore list on the PC (package, action, date, phone serial
  and model) straight after it succeeds, so the list is right even if the app is closed.
No Qt here.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from phonebridge.devices.adb import Adb, AdbError
from phonebridge.devices.app_list import parse_pm_packages
from phonebridge.domain import bloatware
from phonebridge.domain.guidance import PhoneBridgeError
from phonebridge.transfer.target import DeviceDisconnected

log = logging.getLogger(__name__)

RESTORE_FILE = "bloatware-restore-list.json"


@dataclass(frozen=True)
class Candidate:
    package: str
    turned_off: bool
    hint: str | None  # Set for apps people commonly turn off.


@dataclass
class RestoreEntry:
    package: str
    action: str  # "disable" or "uninstall"
    date: str
    serial: str
    model: str
    restored: str | None = None  # Date it was brought back.


@dataclass
class RestoreList:
    """The PC-side record of every change. JSON, written atomically after each change."""

    path: Path
    entries: list[RestoreEntry] = field(default_factory=list)

    @classmethod
    def load(cls, path: Path) -> RestoreList:
        entries: list[RestoreEntry] = []
        if path.is_file():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                entries = [RestoreEntry(**e) for e in raw.get("entries", [])]
            except (OSError, ValueError, TypeError) as exc:
                # Never lose the old list: keep it aside and start a new one.
                log.warning("Restore list unreadable (%s); keeping a copy", exc)
                path.replace(path.with_suffix(f".unreadable-{datetime.now():%Y%m%d%H%M%S}.json"))
        return cls(path, entries)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps({"entries": [asdict(e) for e in self.entries]}, indent=2),
                        encoding="utf-8")
        os.replace(temp, self.path)

    def pending(self, serial: str | None = None) -> list[RestoreEntry]:
        return [e for e in self.entries if e.restored is None
                and (serial is None or e.serial == serial)]


@dataclass(frozen=True)
class ChangeResult:
    package: str
    ok: bool
    reason: str = ""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _short_error(text: str) -> str:
    text = text.strip()
    for line in text.splitlines():
        if "Exception: " in line:  # "java.lang.IllegalArgumentException: Cannot disable…"
            return line.split("Exception: ", 1)[-1].strip()
        if line.startswith("Failure"):
            return line
    return text.splitlines()[-1] if text else "The phone refused"


class BloatwareService:
    def __init__(self, adb_provider: Callable[[], Adb | None], restore_list: RestoreList):
        self.adb_provider = adb_provider
        self.restore_list = restore_list

    def _adb(self) -> Adb:
        adb = self.adb_provider()
        if adb is None:
            from phonebridge.domain import guidance

            raise PhoneBridgeError(guidance.ADB_MISSING)
        return adb

    def _packages(self, serial: str, flags: str) -> set[str]:
        try:
            result = self._adb().shell(serial, f"pm list packages {flags}", timeout=60)
        except AdbError as exc:
            raise DeviceDisconnected(str(exc)) from exc
        if result.returncode != 0:
            raise DeviceDisconnected(result.stderr.strip() or "pm list packages failed")
        return {a.id for a in parse_pm_packages(result.stdout, True)}

    def candidates(self, serial: str) -> list[Candidate]:
        """Preinstalled apps that may be offered, commonly-removed ones first."""
        system = self._packages(serial, "-s")
        disabled = self._packages(serial, "-s -d")
        found = [Candidate(p, p in disabled, bloatware.COMMONLY_REMOVED.get(p))
                 for p in system if not bloatware.is_core(p)]
        return sorted(found, key=lambda c: (c.hint is None, c.package))

    def phone_sdk(self, serial: str) -> int:
        try:
            props = self._adb().getprops(serial)
        except AdbError as exc:
            raise DeviceDisconnected(str(exc)) from exc
        try:
            return int(props.get("ro.build.version.sdk", "0"))
        except ValueError:
            return 0

    @staticmethod
    def actions_for(sdk: int) -> list[bloatware.Action]:
        if sdk >= bloatware.MIN_SDK_FOR_REMOVE:
            return [bloatware.TURN_OFF, bloatware.REMOVE_FOR_USER]
        return [bloatware.TURN_OFF]

    def change(self, serial: str, model: str, sdk: int, choices: list[tuple[str, str]], *,
               user_confirmed: bool,
               progress: Callable[[int, int, str], None] = lambda *_a: None,
               ) -> list[ChangeResult]:
        """Apply each (package, action) the user ticked, one at a time."""
        if not user_confirmed:
            raise PermissionError("Changing apps needs the user's confirmation")
        allowed = {a.key for a in self.actions_for(sdk)}
        system = self._packages(serial, "-s")
        disabled = self._packages(serial, "-s -d")
        adb = self._adb()
        results = []
        for index, (package, action) in enumerate(choices):
            progress(index, len(choices), package)
            if action not in allowed:
                results.append(ChangeResult(package, False, "Not available on this phone"))
                continue
            if bloatware.is_core(package):
                results.append(ChangeResult(package, False, "The phone needs this app"))
                continue
            if package not in system:
                results.append(ChangeResult(package, False, "Not a preinstalled app"))
                continue
            if action == "disable" and package in disabled:
                results.append(ChangeResult(package, False, "Already turned off"))
                continue
            try:
                result = adb.change_package_for_user(serial, action, package,
                                                     user_confirmed=True)
            except AdbError as exc:
                raise DeviceDisconnected(str(exc)) from exc
            if not self._applied(serial, action, package):
                reason = _short_error(result.stdout + "\n" + result.stderr)
                log.info("Phone refused to %s %s: %s", action, package, reason)
                results.append(ChangeResult(package, False, reason))
                continue
            self.restore_list.entries.append(
                RestoreEntry(package, action, _now(), serial, model))
            self.restore_list.save()
            results.append(ChangeResult(package, True))
        progress(len(choices), len(choices), "")
        return results

    def _applied(self, serial: str, action: str, package: str) -> bool:
        """Checks the phone's own state rather than trusting pm's message."""
        if action == "disable":
            return package in self._packages(serial, "-s -d")
        if action == "uninstall":
            return package not in self._packages(serial, "-s")
        if action == "enable":
            return package in self._packages(serial, "-s -e")
        return package in self._packages(serial, "-s")  # install-existing

    def restore(self, serial: str, entries: list[RestoreEntry], *,
                user_confirmed: bool) -> list[ChangeResult]:
        """Bring apps back: ``pm enable`` for turned-off apps, ``install-existing`` for
        removed ones. Only entries made on this phone."""
        if not user_confirmed:
            raise PermissionError("Restoring apps needs the user's confirmation")
        adb = self._adb()
        results = []
        for entry in entries:
            if entry.serial != serial:
                results.append(ChangeResult(entry.package, False, bloatware.WRONG_PHONE.title))
                continue
            undo = bloatware.ACTIONS[entry.action].undo
            try:
                result = adb.change_package_for_user(serial, undo, entry.package,
                                                     user_confirmed=True)
            except AdbError as exc:
                raise DeviceDisconnected(str(exc)) from exc
            if not self._applied(serial, undo, entry.package):
                results.append(ChangeResult(entry.package, False,
                                            _short_error(result.stdout + "\n" + result.stderr)))
                continue
            entry.restored = _now()
            self.restore_list.save()
            results.append(ChangeResult(entry.package, True))
        return results
