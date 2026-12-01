from phonebridge.devices.adb import RunResult
from phonebridge.devices.android import AndroidDetector
from phonebridge.domain import guidance
from phonebridge.domain.devices import AndroidStatus
from tests.fakes import fake_adb, ok

PIXEL_PROPS = (
    "[ro.product.manufacturer]: [Google]\n"
    "[ro.product.model]: [Pixel 8]\n"
    "[ro.build.version.release]: [14]\n"
    "[ro.build.version.sdk]: [34]\n"
)


def detector_for(responses):
    adb, runner = fake_adb(responses)
    return AndroidDetector(lambda: adb), runner


def test_no_adb_reports_tools_missing():
    result = AndroidDetector(lambda: None).detect()
    assert result.problem is guidance.ADB_MISSING
    assert result.devices == ()


def test_ready_phone_with_properties():
    det, _ = detector_for({
        ("devices", "-l"): ok("List of devices attached\nABC device usb:1 model:Pixel_8\n"),
        ("shell", "getprop"): ok(PIXEL_PROPS),
    })
    phone = det.detect().first
    assert phone.status is AndroidStatus.READY
    assert phone.display_model == "Google Pixel 8"
    assert phone.android_version == "14"
    assert phone.sdk == 34
    assert phone.supports_whatsapp and phone.supports_whatsapp_migration
    assert phone.guidance is None


def test_samsung_model_name_not_duplicated():
    det, _ = detector_for({
        ("devices", "-l"): ok("List of devices attached\nR58 device\n"),
        ("shell", "getprop"): ok(
            "[ro.product.manufacturer]: [samsung]\n[ro.product.model]: [SM-S911B]\n"
            "[ro.build.version.release]: [11]\n[ro.build.version.sdk]: [30]\n"
        ),
    })
    phone = det.detect().first
    assert phone.display_model == "Samsung SM-S911B"
    assert phone.supports_whatsapp is True
    assert phone.supports_whatsapp_migration is False


def test_unauthorized_phone_asks_user_to_allow():
    det, runner = detector_for({
        ("devices", "-l"): ok("List of devices attached\nABC unauthorized usb:1\n"),
    })
    phone = det.detect().first
    assert phone.status is AndroidStatus.UNAUTHORIZED
    assert phone.guidance is guidance.ANDROID_UNAUTHORIZED
    # We must not try to read properties from a phone that hasn't allowed us.
    assert all("getprop" not in call for call in runner.calls)


def test_too_old_android():
    det, _ = detector_for({
        ("devices", "-l"): ok("List of devices attached\nOLD device\n"),
        ("shell", "getprop"): ok("[ro.build.version.sdk]: [19]\n[ro.build.version.release]: [4.4]\n"),
    })
    phone = det.detect().first
    assert phone.status is AndroidStatus.TOO_OLD
    assert phone.guidance is guidance.ANDROID_TOO_OLD


def test_emulators_and_wifi_devices_are_ignored():
    det, _ = detector_for({
        ("devices", "-l"): ok(
            "List of devices attached\nemulator-5554 device\n192.168.1.5:5555 device\n"
        ),
    })
    assert det.detect().devices == ()


def test_offline_and_getprop_failure():
    det, _ = detector_for({
        ("devices", "-l"): ok("List of devices attached\nA offline\nB device\n"),
        ("shell", "getprop"): RunResult(1, "", "error: closed"),
    })
    a, b = det.detect().devices
    assert a.status is AndroidStatus.OFFLINE
    assert b.status is AndroidStatus.ERROR


def test_adb_failure_reported_as_tools_problem():
    det, _ = detector_for({("devices", "-l"): RunResult(1, "", "cannot start server")})
    assert det.detect().problem is guidance.ADB_MISSING
