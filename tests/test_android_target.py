"""The ADB destination, against the simulated Android phone (same commands, same guard)."""

import pytest

from phonebridge.devices.adb import Adb
from phonebridge.devices.android_target import AndroidTarget
from phonebridge.simulator.android import AndroidFaults, SimulatedAndroid
from phonebridge.transfer.target import DeviceDisconnected, StorageFull


@pytest.fixture
def phone(tmp_path):
    android = SimulatedAndroid(tmp_path / "sd", sdk=34)
    return android, AndroidTarget(Adb("adb", runner=android), android.serial, android.sdk)


def test_push_list_size_and_hash(phone, tmp_path):
    android, target = phone
    local = tmp_path / "a b.jpg"
    local.write_bytes(b"hello")
    target.make_dirs("/sdcard/DCIM/From iPhone")
    target.push(local, "/sdcard/DCIM/From iPhone/a b.jpg")
    assert target.list_files("/sdcard/DCIM/From iPhone") == {"a b.jpg": 5}
    assert target.size_of("/sdcard/DCIM/From iPhone/a b.jpg") == 5
    import hashlib
    assert target.sha256("/sdcard/DCIM/From iPhone/a b.jpg") == hashlib.sha256(b"hello").hexdigest()
    assert target.list_files("/sdcard/Nope") == {}


def test_no_sha256sum_returns_none(tmp_path):
    android = SimulatedAndroid(tmp_path / "sd", faults=AndroidFaults(has_sha256sum=False))
    target = AndroidTarget(Adb("adb", runner=android), android.serial, 34)
    local = tmp_path / "x"
    local.write_bytes(b"x")
    target.push(local, "/sdcard/x")
    assert target.sha256("/sdcard/x") is None


def test_disconnect_and_full_are_recognised(tmp_path):
    local = tmp_path / "x"
    local.write_bytes(b"x" * 100)
    android = SimulatedAndroid(tmp_path / "a", faults=AndroidFaults(disconnect_after_pushes=0))
    with pytest.raises(DeviceDisconnected):
        AndroidTarget(Adb("adb", runner=android), android.serial).push(local, "/sdcard/x")
    full = SimulatedAndroid(tmp_path / "b", faults=AndroidFaults(capacity_bytes=10))
    with pytest.raises(StorageFull):
        AndroidTarget(Adb("adb", runner=full), full.serial).push(local, "/sdcard/x")


def test_media_refresh_and_contacts_import(phone, tmp_path):
    android, target = phone
    local = tmp_path / "c.vcf"
    local.write_bytes(b"BEGIN:VCARD\r\nEND:VCARD\r\n")
    target.push(local, "/sdcard/Download/PhoneBridge/iPhone contacts.vcf")
    target.refresh_media(["/sdcard/Download/PhoneBridge/iPhone contacts.vcf"])
    assert android.media_scans == 1
    assert target.open_contacts_import("/sdcard/Download/PhoneBridge/iPhone contacts.vcf")
    assert android.opened_intents


def test_only_safe_commands_are_sent(phone, tmp_path):
    android, target = phone
    local = tmp_path / "x"
    local.write_bytes(b"x")
    target.make_dirs("/sdcard/A")
    target.push(local, "/sdcard/A/x")
    target.list_files("/sdcard/A")
    target.sha256("/sdcard/A/x")
    for command in android.shell_log:
        assert not command.startswith(("rm", "mv", "dd", "pm ")), command
