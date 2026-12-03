import pytest

from phonebridge.devices.iphone import IPhoneDetector, UsbDevice
from phonebridge.domain import guidance
from phonebridge.domain.devices import IPhoneStatus
from tests.fakes import Denied, FakeLockdown, Passcode, Pending, UsbmuxDown, fake_backend

TRUSTED_VALUES = {
    "UniqueDeviceID": "00008110-000A",
    "DeviceName": "Dana's iPhone",
    "ProductType": "iPhone14,5",
    "ProductVersion": "18.1",
}
UNTRUSTED_VALUES = {"UniqueDeviceID": "00008110-000A", "ProductType": "iPhone14,5",
                    "ProductVersion": "18.1"}


def detector(backend, driver=True, service=True):
    return IPhoneDetector(lambda: backend, driver_check=lambda: driver, service_check=lambda: service)


def test_driver_missing():
    result = detector(None, driver=False, service=False).detect()
    assert result.problem is guidance.APPLE_DRIVER_MISSING


def test_driver_installed_but_not_running():
    result = detector(None, driver=False, service=True).detect()
    assert result.problem is guidance.APPLE_DRIVER_NOT_RUNNING


def test_usbmux_error_while_listing():
    backend = fake_backend([], {}, list_error=UsbmuxDown())
    assert detector(backend).detect().problem is guidance.APPLE_DRIVER_NOT_RUNNING


def test_no_iphone():
    result = detector(fake_backend([], {})).detect()
    assert result.problem is None and result.devices == ()


def test_network_devices_ignored():
    result = detector(fake_backend([UsbDevice("X", is_usb=False)], {})).detect()
    assert result.devices == ()


def test_trusted_iphone():
    lockdown = FakeLockdown(TRUSTED_VALUES, paired=True)
    phone = detector(fake_backend([UsbDevice("S", True)], {"S": lockdown})).detect().first
    assert phone.status is IPhoneStatus.READY
    assert phone.trusted
    assert phone.name == "Dana's iPhone"
    assert phone.model == "iPhone 13"
    assert phone.ios_version == "18.1"
    assert lockdown.pair_calls == []  # already paired: no Trust prompt
    assert lockdown.closed


def test_untrusted_iphone_triggers_trust_prompt_without_waiting():
    lockdown = FakeLockdown(UNTRUSTED_VALUES, paired=False, pair_error=Pending)
    phone = detector(fake_backend([UsbDevice("S", True)], {"S": lockdown})).detect().first
    assert phone.status is IPhoneStatus.WAITING_FOR_TRUST
    assert phone.guidance is guidance.IPHONE_WAITING_FOR_TRUST
    assert lockdown.pair_calls == [0]
    assert phone.name is None
    assert lockdown.closed


def test_pairing_succeeds_after_trust():
    lockdown = FakeLockdown(TRUSTED_VALUES, paired=False)
    phone = detector(fake_backend([UsbDevice("S", True)], {"S": lockdown})).detect().first
    assert phone.status is IPhoneStatus.READY


@pytest.mark.parametrize(
    "error, status",
    [(Denied, IPhoneStatus.TRUST_DENIED), (Passcode, IPhoneStatus.LOCKED)],
)
def test_pairing_failures(error, status):
    lockdown = FakeLockdown(UNTRUSTED_VALUES, paired=False, pair_error=error)
    phone = detector(fake_backend([UsbDevice("S", True)], {"S": lockdown})).detect().first
    assert phone.status is status
    assert phone.guidance is not None


def test_locked_when_opening_session():
    backend = fake_backend([UsbDevice("S", True)], {"S": Passcode()})
    assert detector(backend).detect().first.status is IPhoneStatus.LOCKED


def test_unexpected_error_is_contained():
    backend = fake_backend([UsbDevice("S", True)], {"S": RuntimeError("boom")})
    phone = detector(backend).detect().first
    assert phone.status is IPhoneStatus.ERROR
    assert "boom" in phone.detail


def test_real_backend_wires_up_pymobiledevice3():
    """Guards against pymobiledevice3 renaming the things we rely on."""
    from phonebridge.devices.iphone import default_backend

    backend = default_backend()
    assert issubclass(backend.errors.pairing_pending, Exception)
    assert issubclass(backend.errors.pairing_denied, Exception)
    assert issubclass(backend.errors.passcode_required, Exception)
