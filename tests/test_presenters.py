from phonebridge.domain import guidance
from phonebridge.domain.devices import (
    AndroidInfo,
    AndroidStatus,
    DetectionResult,
    IPhoneInfo,
    IPhoneStatus,
)
from phonebridge.services.device_monitor import DeviceSnapshot
from phonebridge.ui.presenters import ACTION_DOWNLOAD_ADB, screen_model
from phonebridge.ui.theme import Tone

IPHONE = IPhoneInfo("U", IPhoneStatus.READY, name="Dana's iPhone", model="iPhone 13",
                    ios_version="18.1")
ANDROID = AndroidInfo("S", AndroidStatus.READY, manufacturer="Google", model="Pixel 8",
                      android_version="14", sdk=34)


def model(iphones=(), androids=(), ip=None, ap=None):
    return screen_model(DeviceSnapshot(DetectionResult(tuple(iphones), ip),
                                       DetectionResult(tuple(androids), ap)))


def test_both_ready():
    m = model([IPHONE], [ANDROID])
    assert m.can_continue
    assert m.footer == "Both phones are ready."
    assert m.iphone.title == "Dana's iPhone"
    assert m.iphone.tone is Tone.SUCCESS
    assert ("Trust", "Trusted") in m.iphone.details
    assert ("iOS", "18.1") in m.iphone.details
    assert m.android.title == "Google Pixel 8"
    assert ("Version", "Android 14") in m.android.details
    assert ("USB debugging", "On") in m.android.details
    assert ("WhatsApp move", "Available") in m.android.details


def test_adb_missing_offers_download():
    m = model([IPHONE], ap=guidance.ADB_MISSING)
    assert m.android.action == ACTION_DOWNLOAD_ADB
    assert not m.can_continue
    assert "Android" in m.footer


def test_driver_missing():
    m = model(ip=guidance.APPLE_DRIVER_MISSING, androids=[ANDROID])
    assert m.iphone.title == "iPhone driver needed"
    assert m.iphone.guidance is guidance.APPLE_DRIVER_MISSING


def test_waiting_for_trust_shows_instructions():
    waiting = IPhoneInfo("U", IPhoneStatus.WAITING_FOR_TRUST, model="iPhone 13")
    m = model([waiting], [ANDROID])
    assert m.iphone.status == "Waiting for Trust"
    assert m.iphone.tone is Tone.WARNING
    assert m.iphone.guidance is guidance.IPHONE_WAITING_FOR_TRUST
    assert m.iphone.title == "iPhone 13"


def test_old_android_flags_whatsapp_move():
    a = AndroidInfo("S", AndroidStatus.READY, manufacturer="Samsung", model="SM-A515F",
                    android_version="11", sdk=30)
    m = model([IPHONE], [a])
    assert ("WhatsApp move", "Needs Android 12+") in m.android.details
    assert m.can_continue  # Other categories still work.


def test_nothing_connected():
    m = model()
    assert m.footer == "Connect both phones to continue."
    assert m.iphone.tone is Tone.NEUTRAL
