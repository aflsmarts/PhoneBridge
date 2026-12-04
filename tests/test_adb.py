import pytest

from phonebridge.devices.adb import (
    UnsafeCommandError,
    check_shell_command_is_safe,
    parse_devices_output,
    parse_df_free_bytes,
    parse_getprop_output,
)
from tests.fakes import fake_adb, ok

DEVICES_OUTPUT = """\
* daemon not running; starting now at tcp:5037
* daemon started successfully
List of devices attached
R58M12ABCDE            device usb:1-1 product:beyond1lteeea model:SM_G973F device:beyond1 transport_id:1
0123456789ABCDEF       unauthorized usb:1-2 transport_id:2
emulator-5554          offline transport_id:3
ZY22ABC                no permissions (missing udev rules? user is in the plugdev group); see [http://developer.android.com/tools/device.html] usb:1-3 transport_id:4

"""


def test_parse_devices_states_and_attributes():
    entries = parse_devices_output(DEVICES_OUTPUT)
    assert [(e.serial, e.state) for e in entries] == [
        ("R58M12ABCDE", "device"),
        ("0123456789ABCDEF", "unauthorized"),
        ("emulator-5554", "offline"),
        ("ZY22ABC", "no permissions"),
    ]
    assert entries[0].attributes["model"] == "SM_G973F"
    assert entries[0].attributes["usb"] == "1-1"


def test_parse_devices_empty():
    assert parse_devices_output("List of devices attached\n\n") == []


def test_parse_getprop():
    props = parse_getprop_output(
        "[ro.build.version.release]: [14]\n"
        "[ro.build.version.sdk]: [34]\n"
        "[ro.product.model]: [Pixel 8]\n"
        "[empty.value]: []\n"
        "garbage line\n"
    )
    assert props == {
        "ro.build.version.release": "14",
        "ro.build.version.sdk": "34",
        "ro.product.model": "Pixel 8",
        "empty.value": "",
    }


@pytest.mark.parametrize(
    "output, expected",
    [
        # toybox (Android 7+)
        (
            "Filesystem      1K-blocks     Used Available Use% Mounted on\n"
            "/dev/fuse       115249236 40123456  75125780  35% /storage/emulated\n",
            75125780 * 1024,
        ),
        # older toolbox format
        (
            "Filesystem               Size     Used     Free   Blksize\n"
            "/sdcard                 25.0G    10.0G    15.0G   4096\n",
            None,  # human-readable sizes are not trusted; caller treats as unknown
        ),
        ("", None),
    ],
)
def test_parse_df(output, expected):
    assert parse_df_free_bytes(output) == expected


@pytest.mark.parametrize(
    "command",
    [
        "rm -rf /sdcard/DCIM",
        "ls /sdcard; rm /sdcard/x",
        "ls && /system/bin/rm x",
        "cat a | dd of=/dev/block/x",
        "echo hi > /sdcard/file.txt",
        "pm uninstall com.whatsapp",
        "pm clear com.whatsapp",
        "cmd package uninstall com.whatsapp",
        "content delete --uri content://contacts",
        "mv /sdcard/a /sdcard/b",
        "ls $(rm x)",
    ],
)
def test_unsafe_commands_are_refused(command):
    with pytest.raises(UnsafeCommandError):
        check_shell_command_is_safe(command)


@pytest.mark.parametrize(
    "command",
    ["getprop", "df -k /sdcard", "ls -la /sdcard/DCIM", "mkdir -p /sdcard/DCIM/FromiPhone",
     "pm list packages", "stat -c %s /sdcard/a.jpg"],
)
def test_safe_commands_are_allowed(command):
    check_shell_command_is_safe(command)


def test_adb_shell_never_reaches_runner_for_unsafe_command():
    adb, runner = fake_adb({})
    with pytest.raises(UnsafeCommandError):
        adb.shell("SERIAL", "rm -rf /sdcard")
    assert runner.calls == []


def test_adb_passes_serial_and_args():
    adb, runner = fake_adb({("shell", "getprop"): ok("[a]: [b]\n")})
    assert adb.getprops("SER1") == {"a": "b"}
    assert runner.calls == [["adb", "-s", "SER1", "shell", "getprop"]]


@pytest.mark.parametrize(
    "command",
    [
        "find /sdcard/DCIM -maxdepth 1 -type f -exec stat -c '%s|%n' {} +",
        "stat -c %s '/sdcard/DCIM/FromiPhone/a > b.jpg'",
        "content query --uri content://media/external/file --projection _id",
    ],
)
def test_quoted_operators_are_fine(command):
    check_shell_command_is_safe(command)


@pytest.mark.parametrize(
    "command",
    [
        "find /sdcard -name x -delete",
        "find /sdcard -exec rm {} +",
        "content insert --uri content://x",
        "ls `rm x`",
        "cat a 2>/dev/null",
    ],
)
def test_more_unsafe_commands(command):
    with pytest.raises(UnsafeCommandError):
        check_shell_command_is_safe(command)
