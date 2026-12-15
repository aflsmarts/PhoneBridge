"""A small, safe wrapper around the ``adb`` command-line tool.

All ADB calls go through :class:`Adb` so that:

* the process runner can be swapped for a fake in tests, and
* destructive shell commands are refused outright (PhoneBridge must never delete
  anything on the phone).
"""

from __future__ import annotations

import logging
import re
import shlex
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RunResult:
    returncode: int
    stdout: str
    stderr: str


Runner = Callable[[Sequence[str], float], RunResult]


def subprocess_runner(args: Sequence[str], timeout: float) -> RunResult:
    """Run a command without flashing a console window on Windows."""
    kwargs = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
    proc = subprocess.run(
        list(args),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        **kwargs,
    )
    return RunResult(proc.returncode, proc.stdout, proc.stderr)


def subprocess_binary_runner(args: Sequence[str], timeout: float) -> tuple[int, bytes, str]:
    """Like :func:`subprocess_runner`, but keeps stdout as bytes (for ``exec-out``)."""
    kwargs = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
    proc = subprocess.run(list(args), capture_output=True, timeout=timeout, **kwargs)
    return proc.returncode, proc.stdout, proc.stderr.decode("utf-8", "replace")


class AdbError(Exception):
    pass


class UnsafeCommandError(AdbError):
    """Raised when code tries to run a shell command that could delete or change data."""


# Shell commands that can remove or alter data on the phone. PhoneBridge only ever reads,
# creates folders, and adds new files.
_FORBIDDEN_COMMANDS = {
    "rm", "rmdir", "mv", "dd", "mkfs", "format", "wipe", "truncate", "shred", "reboot",
    "chmod", "chown", "setprop", "su",
}
_FORBIDDEN_PM = {"uninstall", "clear", "disable", "disable-user", "hide", "reset-permissions"}
_OPERATOR_CHARS = ";&|()<>`"
EXEC_OUT_ALLOWED = frozenset({"screencap -p"})
# Screen recording streamed to the PC (nothing saved on the phone), up to 3 minutes.
_SCREENRECORD = re.compile(r"^screenrecord --output-format=h264 --time-limit (\d{1,3}) -$")


def exec_out_allowed(command: str) -> bool:
    if command in EXEC_OUT_ALLOWED:
        return True
    match = _SCREENRECORD.match(command)
    return bool(match) and 1 <= int(match.group(1)) <= 180

# The one narrow exception to "no uninstall/disable" (Version 2, item 5: the opt-in Android
# bloatware remover). Only these exact forms, for one package at a time, for user 0 only.
# Both keep the app in the system image, so each has an undo below. Nothing else may call
# :meth:`Adb.change_package_for_user`; a test checks that only the bloatware service does.
PACKAGE_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+$")
PACKAGE_CHANGES = {
    "disable": "pm disable-user --user 0 {package}",
    "uninstall": "pm uninstall --user 0 {package}",
    "enable": "pm enable --user 0 {package}",  # undoes "disable"
    "install-existing": "pm install-existing --user 0 {package}",  # undoes "uninstall"
}


def package_change_command(action: str, package: str) -> str:
    if action not in PACKAGE_CHANGES:
        raise UnsafeCommandError(f"Unknown package change {action!r}")
    if not PACKAGE_NAME.match(package):
        raise UnsafeCommandError(f"Not a package name: {package!r}")
    return PACKAGE_CHANGES[action].format(package=package)


# The one setting PhoneBridge may change (Version 2, item 7: the touch test), on and off
# again, only through :meth:`Adb.set_pointer_location` after the user confirms.
POINTER_LOCATION = "settings put system pointer_location {value}"


def is_allowed_setting_change(command: str) -> bool:
    return command in (POINTER_LOCATION.format(value=0), POINTER_LOCATION.format(value=1))


def is_allowed_package_change(command: str) -> bool:
    """True only for one of :data:`PACKAGE_CHANGES`, exactly, with a valid package name."""
    words = command.split(" ")
    if len(words) < 2:
        return False
    package = words[-1]
    try:
        return any(package_change_command(a, package) == command for a in PACKAGE_CHANGES)
    except UnsafeCommandError:
        return False


def _split_commands(command: str) -> list[list[str]]:
    """Split a shell line into simple commands, respecting quotes.

    Quoted text (e.g. ``stat -c '%s|%n'``) stays one word; unquoted operators
    (``;``, ``&&``, ``|``, ``$(``, backticks, redirection) separate commands.
    """
    lexer = shlex.shlex(command, posix=True, punctuation_chars=_OPERATOR_CHARS)
    lexer.whitespace_split = True
    commands: list[list[str]] = [[]]
    try:
        tokens = list(lexer)
    except ValueError as exc:
        raise UnsafeCommandError(f"Could not parse shell command {command!r}") from exc
    for token in tokens:
        if token and all(ch in _OPERATOR_CHARS for ch in token):
            if "<" in token or ">" in token:
                raise UnsafeCommandError(f"Redirection is not allowed: {command!r}")
            commands.append([])
        else:
            if token.endswith("$") and token != "$":
                token = token[:-1]  # "$(" splits as "...$" + "("
            if token == "$":
                continue
            commands[-1].append(token)
    return [c for c in commands if c]


def check_shell_command_is_safe(command: str) -> None:
    """Raise :class:`UnsafeCommandError` if ``command`` could delete or modify phone data.

    This is a safety net against programming mistakes, not a sandbox. It checks every
    command in a chained, piped or substituted shell line and rejects redirection,
    which could overwrite a file.
    """
    for words in _split_commands(command):
        program = words[0].rsplit("/", 1)[-1]
        if program in _FORBIDDEN_COMMANDS:
            raise UnsafeCommandError(f"Refusing to run {program!r} on the phone")
        if program in {"pm", "cmd"} and any(w in _FORBIDDEN_PM for w in words[1:3]):
            raise UnsafeCommandError(f"Refusing to run package command: {command!r}")
        if program == "content" and len(words) > 1 and words[1] in {"delete", "update", "insert"}:
            raise UnsafeCommandError(f"Refusing to change content providers: {command!r}")
        if program == "settings" and len(words) > 1 and words[1] in {"put", "delete", "reset"}:
            raise UnsafeCommandError(f"Refusing to change phone settings: {command!r}")
        if program == "logcat" and any(w in {"-c", "--clear", "-C"} for w in words[1:]):
            raise UnsafeCommandError(f"Refusing to clear the phone's logs: {command!r}")
        if program == "find" and any(w in {"-delete", "-exec", "-execdir", "-ok"} for w in words):
            if "-delete" in words or not _find_exec_is_stat(words):
                raise UnsafeCommandError(f"Refusing find with actions: {command!r}")


def _find_exec_is_stat(words: list[str]) -> bool:
    """``find ... -exec stat ...`` is the one read-only action we use."""
    for i, word in enumerate(words):
        if word in {"-exec", "-execdir", "-ok"}:
            if i + 1 >= len(words) or words[i + 1] not in {"stat", "ls"}:
                return False
    return True


@dataclass(frozen=True)
class AdbDeviceEntry:
    serial: str
    state: str  # "device", "unauthorized", "offline", "no permissions", ...
    attributes: dict[str, str]


def parse_devices_output(output: str) -> list[AdbDeviceEntry]:
    """Parse the output of ``adb devices -l``."""
    entries: list[AdbDeviceEntry] = []
    for raw in output.splitlines():
        line = raw.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        # "no permissions" contains a space and is followed by a hint in parentheses.
        match = re.match(r"^(\S+)\s+(no permissions(?: \([^)]*\))?|\S+)(.*)$", line)
        if not match:
            continue
        serial, state, rest = match.groups()
        attributes = {}
        for token in rest.split():
            key, sep, value = token.partition(":")
            if sep:
                attributes[key] = value
        entries.append(AdbDeviceEntry(serial, state.split(" (")[0], attributes))
    return entries


_PROP_LINE = re.compile(r"^\[(?P<key>[^\]]+)\]:\s*\[(?P<value>.*)\]$")


def parse_getprop_output(output: str) -> dict[str, str]:
    """Parse ``adb shell getprop`` output into a dict."""
    props: dict[str, str] = {}
    for line in output.splitlines():
        match = _PROP_LINE.match(line.strip())
        if match:
            props[match["key"]] = match["value"]
    return props


def parse_df_free_bytes(output: str) -> int | None:
    """Return free bytes from ``df -k <path>`` output (last data line), or ``None``."""
    lines = [line for line in output.splitlines() if line.strip()]
    if len(lines) < 2:
        return None
    header = lines[0].replace("Mounted on", "Mounted").split()
    data = lines[-1].split()
    try:
        col = next(i for i, h in enumerate(header) if h.lower() in {"available", "avail", "free"})
    except StopIteration:
        col = 3
    # Long filesystem names make df wrap, leaving the data line without its first column.
    if len(data) == len(header) - 1:
        col -= 1
    try:
        return int(data[col]) * 1024
    except (IndexError, ValueError):
        return None


class Adb:
    """Runs ``adb`` commands. Every call is logged; nothing destructive is allowed."""

    def __init__(self, adb_path: Path | str, runner: Runner = subprocess_runner):
        self.adb_path = str(adb_path)
        self._run = runner

    def run(self, *args: str, serial: str | None = None, timeout: float = 30) -> RunResult:
        cmd = [self.adb_path]
        if serial:
            cmd += ["-s", serial]
        cmd += list(args)
        log.debug("adb %s", " ".join(args))
        try:
            result = self._run(cmd, timeout)
        except subprocess.TimeoutExpired as exc:
            raise AdbError(f"adb {' '.join(args)} timed out after {timeout}s") from exc
        except OSError as exc:
            raise AdbError(f"Could not run adb: {exc}") from exc
        if result.returncode != 0:
            log.debug("adb exit %s: %s", result.returncode, result.stderr.strip())
        return result

    def start_server(self) -> None:
        self.run("start-server", timeout=60)

    def devices(self) -> list[AdbDeviceEntry]:
        result = self.run("devices", "-l")
        if result.returncode != 0:
            raise AdbError(result.stderr.strip() or "adb devices failed")
        return parse_devices_output(result.stdout)

    def shell(self, serial: str, command: str, timeout: float = 30) -> RunResult:
        check_shell_command_is_safe(command)
        return self.run("shell", command, serial=serial, timeout=timeout)

    def exec_out(self, serial: str, command: str, timeout: float = 60) -> bytes:
        """Stream a read-only command's raw output straight to the PC (nothing is left on
        the phone). Only the commands in :data:`EXEC_OUT_ALLOWED` can run."""
        if not exec_out_allowed(command):
            raise UnsafeCommandError(f"Refusing exec-out {command!r}")
        binary = getattr(self._run, "binary", None) or subprocess_binary_runner
        cmd = [self.adb_path, "-s", serial, "exec-out", *command.split()]
        log.debug("adb exec-out %s", command)
        try:
            code, out, err = binary(cmd, timeout)
        except subprocess.TimeoutExpired as exc:
            raise AdbError(f"adb exec-out {command} timed out") from exc
        except OSError as exc:
            raise AdbError(f"Could not run adb: {exc}") from exc
        if code != 0:
            raise AdbError(err.strip() or f"exec-out {command} failed")
        return out

    def install(self, serial: str, apks: Sequence[Path], timeout: float = 600) -> RunResult:
        """Install a new app. Never with ``-r`` (replace) or ``-d`` (downgrade): an app
        that's already installed is left exactly as it is."""
        if not apks:
            raise ValueError("No APK given")
        names = [str(a) for a in apks]
        if any(n.startswith("-") for n in names):
            raise UnsafeCommandError("Install options aren't allowed")
        if len(names) == 1:
            return self.run("install", names[0], serial=serial, timeout=timeout)
        return self.run("install-multiple", *names, serial=serial, timeout=timeout)

    def change_package_for_user(self, serial: str, action: str, package: str, *,
                                user_confirmed: bool) -> RunResult:
        """The bloatware remover's only way to turn off, remove-for-user or bring back an app.

        See :data:`PACKAGE_CHANGES`. Every call is logged at INFO so the log shows exactly
        what changed on which phone.
        """
        if not user_confirmed:
            raise PermissionError("Changing an app needs the user's confirmation")
        command = package_change_command(action, package)
        log.info("Package change on %s: %s", serial, command)
        return self.run("shell", command, serial=serial, timeout=60)

    def set_pointer_location(self, serial: str, on: bool, *, user_confirmed: bool) -> RunResult:
        """Turns Android's "Pointer location" developer overlay on or off for the touch
        test. Turning it on needs confirmation; turning it off never does."""
        if on and not user_confirmed:
            raise PermissionError("Turning on Pointer location needs the user's confirmation")
        command = POINTER_LOCATION.format(value=1 if on else 0)
        log.info("Pointer location %s on %s", "on" if on else "off", serial)
        return self.run("shell", command, serial=serial, timeout=20)

    REBOOT_MODES = frozenset({"recovery", "bootloader"})

    def reboot_into(self, serial: str, mode: str, *, user_confirmed: bool) -> RunResult:
        """Restart the phone into its recovery menu or bootloader. Only a restart: nothing
        is erased, and PhoneBridge never sends a wipe, flash or unlock command."""
        if not user_confirmed:
            raise PermissionError("Restarting the phone needs the user's confirmation")
        if mode not in self.REBOOT_MODES:
            raise UnsafeCommandError(f"Refusing reboot mode {mode!r}")
        log.info("Restarting %s into %s", serial, mode)
        return self.run("reboot", mode, serial=serial, timeout=30)

    def restart_server(self) -> None:
        """Restart ADB on the PC (not the phone). Phones then ask to allow USB debugging
        again if they hadn't been allowed."""
        self.run("kill-server", timeout=30)
        self.start_server()

    def bugreport(self, serial: str, destination: Path, timeout: float = 900) -> RunResult:
        """``adb bugreport`` saved as a zip on the PC (read-only for the phone's data)."""
        return self.run("bugreport", str(destination), serial=serial, timeout=timeout)

    # ADB over Wi-Fi (opt-in; see services/android_advanced.py) -----------------------------

    _HOST_PORT = re.compile(r"^\d{1,3}(\.\d{1,3}){3}:\d{2,5}$")

    def tcpip(self, serial: str, port: int = 5555) -> RunResult:
        if not 1024 <= port <= 65535:
            raise UnsafeCommandError("Bad port")
        return self.run("tcpip", str(port), serial=serial, timeout=30)

    def connect(self, host_port: str) -> RunResult:
        if not self._HOST_PORT.match(host_port):
            raise UnsafeCommandError(f"Not an address: {host_port!r}")
        return self.run("connect", host_port, timeout=30)

    def pair(self, host_port: str, code: str) -> RunResult:
        if not self._HOST_PORT.match(host_port) or not re.fullmatch(r"\d{6}", code):
            raise UnsafeCommandError("Pairing needs an address and a 6-digit code")
        return self.run("pair", host_port, code, timeout=30)

    def usb_only(self, serial: str) -> RunResult:
        """Puts the phone's ADB back to USB only (closes the network port)."""
        return self.run("usb", serial=serial, timeout=30)

    def disconnect(self, host_port: str) -> RunResult:
        if not self._HOST_PORT.match(host_port):
            raise UnsafeCommandError(f"Not an address: {host_port!r}")
        return self.run("disconnect", host_port, timeout=30)

    def getprops(self, serial: str) -> dict[str, str]:
        result = self.shell(serial, "getprop")
        if result.returncode != 0:
            raise AdbError(result.stderr.strip() or "getprop failed")
        return parse_getprop_output(result.stdout)

    def free_bytes(self, serial: str, path: str = "/sdcard") -> int | None:
        result = self.shell(serial, f"df -k {shlex.quote(path)}")
        if result.returncode != 0:
            return None
        return parse_df_free_bytes(result.stdout)
