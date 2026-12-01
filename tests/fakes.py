"""Test doubles for ADB and pymobiledevice3."""

from __future__ import annotations

from collections.abc import Sequence

from phonebridge.devices.adb import Adb, RunResult
from phonebridge.devices.iphone import IPhoneBackend, IPhoneErrors, UsbDevice


class FakeAdbRunner:
    """Answers adb commands from a dict keyed by the args after ``adb [-s serial]``."""

    def __init__(self, responses: dict[tuple[str, ...], RunResult]):
        self.responses = responses
        self.calls: list[list[str]] = []

    def __call__(self, args: Sequence[str], timeout: float) -> RunResult:
        args = list(args)
        self.calls.append(args)
        rest = args[1:]
        if rest[:1] == ["-s"]:
            rest = rest[2:]
        return self.responses.get(tuple(rest), RunResult(1, "", f"unexpected: {rest}"))


def fake_adb(responses: dict[tuple[str, ...], RunResult]) -> tuple[Adb, FakeAdbRunner]:
    runner = FakeAdbRunner(responses)
    return Adb("adb", runner=runner), runner


def ok(stdout: str) -> RunResult:
    return RunResult(0, stdout, "")


# --- iPhone ------------------------------------------------------------------------------


class UsbmuxDown(Exception):
    pass


class Pending(Exception):
    pass


class Denied(Exception):
    pass


class Passcode(Exception):
    pass


FAKE_ERRORS = IPhoneErrors(
    usbmux_unavailable=(UsbmuxDown,),
    pairing_pending=Pending,
    pairing_denied=Denied,
    passcode_required=Passcode,
)


class FakeLockdown:
    def __init__(self, values: dict, paired: bool, pair_error: type[Exception] | None = None,
                 display_name: str | None = "iPhone 13"):
        self.all_values = values
        self.paired = paired
        self._pair_error = pair_error
        self._display_name = display_name
        self.closed = False
        self.pair_calls: list[float | None] = []

    @property
    def display_name(self):
        return self._display_name

    async def pair(self, timeout=None):
        self.pair_calls.append(timeout)
        if self._pair_error:
            raise self._pair_error()
        self.paired = True

    async def close(self):
        self.closed = True


def fake_backend(devices: list[UsbDevice], lockdowns: dict, list_error: Exception | None = None):
    async def list_devices():
        if list_error:
            raise list_error
        return devices

    async def open_lockdown(serial):
        value = lockdowns[serial]
        if isinstance(value, Exception):
            raise value
        return value

    return IPhoneBackend(list_devices=list_devices, open_lockdown=open_lockdown, errors=FAKE_ERRORS)
