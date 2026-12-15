"""Detecting iPhones and their "Trust this computer" state through pymobiledevice3.

pymobiledevice3 talks to Apple's usbmux service. On Windows that service is provided by
Apple's driver (the "Apple Devices" app or iTunes); if it isn't reachable we report the
driver as missing or stopped rather than "no iPhone".
"""

from __future__ import annotations

import asyncio
import logging
import socket
import subprocess
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

from phonebridge.domain import guidance
from phonebridge.domain.devices import DetectionResult, IPhoneInfo, IPhoneStatus

log = logging.getLogger(__name__)
_last_logged: set[str] = set()


def _log_once(message: str) -> None:
    """Detection runs every few seconds; log each distinct state once, not every poll."""
    if message not in _last_logged:
        _last_logged.add(message)
        log.info("%s", message)

USBMUX_TCP_ADDRESS = ("127.0.0.1", 27015)  # Apple Mobile Device Service on Windows
APPLE_SERVICE_NAME = "Apple Mobile Device Service"


# --- Apple driver -----------------------------------------------------------------------


def usbmux_reachable(timeout: float = 1.0) -> bool:
    """True if Apple's usbmux service accepts connections."""
    if sys.platform != "win32":
        # macOS and Linux use a Unix socket; let pymobiledevice3 decide.
        return True
    try:
        with socket.create_connection(USBMUX_TCP_ADDRESS, timeout=timeout):
            return True
    except OSError:
        return False


def apple_service_installed() -> bool:
    """True if the Apple Mobile Device service is registered on Windows."""
    if sys.platform != "win32":
        return True
    try:
        result = subprocess.run(
            ["sc", "query", APPLE_SERVICE_NAME],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW,  # type: ignore[attr-defined]
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


# --- pymobiledevice3 seam ---------------------------------------------------------------


class Lockdown(Protocol):
    """The parts of pymobiledevice3's lockdown client we use."""

    paired: bool
    all_values: dict[str, Any]

    @property
    def display_name(self) -> str | None: ...

    async def pair(self, timeout: float | None = None) -> None: ...

    async def close(self) -> None: ...


@dataclass(frozen=True)
class UsbDevice:
    serial: str
    is_usb: bool


@dataclass(frozen=True)
class IPhoneErrors:
    usbmux_unavailable: tuple[type[BaseException], ...]
    pairing_pending: type[BaseException]
    pairing_denied: type[BaseException]
    passcode_required: type[BaseException]


@dataclass
class IPhoneBackend:
    """Async functions for listing devices and opening lockdown sessions.

    Tests replace these with fakes; :func:`default_backend` wires up pymobiledevice3.
    """

    list_devices: Callable[[], Awaitable[list[UsbDevice]]]
    open_lockdown: Callable[[str], Awaitable[Lockdown]]
    errors: IPhoneErrors


def default_backend() -> IPhoneBackend:
    from pymobiledevice3 import exceptions as exc
    from pymobiledevice3 import usbmux
    from pymobiledevice3.lockdown import create_using_usbmux

    async def list_devices() -> list[UsbDevice]:
        return [UsbDevice(d.serial, d.is_usb) for d in await usbmux.list_devices()]

    async def open_lockdown(serial: str) -> Lockdown:
        # autopair=False: we pair explicitly below so we can report the Trust state.
        return await create_using_usbmux(serial=serial, autopair=False, connection_type="USB")

    return IPhoneBackend(
        list_devices=list_devices,
        open_lockdown=open_lockdown,
        errors=IPhoneErrors(
            usbmux_unavailable=(exc.ConnectionFailedToUsbmuxdError, ConnectionRefusedError),
            pairing_pending=exc.PairingDialogResponsePendingError,
            pairing_denied=exc.UserDeniedPairingError,
            passcode_required=exc.PasswordRequiredError,
        ),
    )


# --- Detector ---------------------------------------------------------------------------


class IPhoneDetector:
    def __init__(
        self,
        backend_factory: Callable[[], IPhoneBackend] = default_backend,
        driver_check: Callable[[], bool] = usbmux_reachable,
        service_check: Callable[[], bool] = apple_service_installed,
    ):
        self._backend_factory = backend_factory
        self._backend: IPhoneBackend | None = None
        self._driver_check = driver_check
        self._service_check = service_check

    def detect(self) -> DetectionResult:
        if not self._driver_check():
            problem = (
                guidance.APPLE_DRIVER_NOT_RUNNING
                if self._service_check()
                else guidance.APPLE_DRIVER_MISSING
            )
            log.warning("Apple usbmux service unreachable: %s", problem.title)
            return DetectionResult(problem=problem)
        if self._backend is None:
            self._backend = self._backend_factory()
        return asyncio.run(self._detect(self._backend))

    async def _detect(self, backend: IPhoneBackend) -> DetectionResult:
        try:
            devices = await backend.list_devices()
        except backend.errors.usbmux_unavailable as exc:
            log.warning("usbmux unavailable: %s", exc)
            return DetectionResult(problem=guidance.APPLE_DRIVER_NOT_RUNNING)
        phones = []
        for device in devices:
            if device.is_usb:
                phones.append(await self._describe(backend, device.serial))
        return DetectionResult(devices=tuple(phones))

    async def _describe(self, backend: IPhoneBackend, serial: str) -> IPhoneInfo:
        errs = backend.errors
        try:
            lockdown = await backend.open_lockdown(serial)
        except errs.passcode_required:
            return IPhoneInfo(serial, IPhoneStatus.LOCKED)
        except Exception as exc:  # noqa: BLE001 - reported to the user as a generic error
            log.exception("Could not open a session with iPhone %s", serial)
            return IPhoneInfo(serial, IPhoneStatus.ERROR, detail=str(exc))

        try:
            status = IPhoneStatus.READY
            if not lockdown.paired:
                # Shows "Trust This Computer?" on the iPhone; timeout=0 returns at once.
                try:
                    await lockdown.pair(timeout=0)
                except errs.pairing_pending:
                    status = IPhoneStatus.WAITING_FOR_TRUST
                except errs.pairing_denied:
                    status = IPhoneStatus.TRUST_DENIED
                except errs.passcode_required:
                    status = IPhoneStatus.LOCKED
            values = lockdown.all_values or {}
            setup_done = None
            if status is IPhoneStatus.READY and hasattr(lockdown, "get_value"):
                from phonebridge.devices.iphone_restore import read_setup_done

                setup_done = await read_setup_done(lockdown)
            info = IPhoneInfo(
                udid=values.get("UniqueDeviceID") or serial,
                status=status,
                # DeviceName is only readable once the iPhone trusts us.
                name=values.get("DeviceName"),
                model=lockdown.display_name,
                product_type=values.get("ProductType"),
                ios_version=values.get("ProductVersion"),
                setup_done=setup_done,
            )
            _log_once(f"iPhone: {info.display_model}, iOS {info.ios_version}, status {status.value}")
            return info
        finally:
            await lockdown.close()
