from phonebridge.domain import guidance
from phonebridge.domain.devices import (
    AndroidInfo,
    AndroidStatus,
    DetectionResult,
    IPhoneInfo,
    IPhoneStatus,
)
from phonebridge.services.device_monitor import DeviceMonitor, DeviceSnapshot, Readiness

READY_IPHONE = IPhoneInfo("U1", IPhoneStatus.READY, name="iPhone", ios_version="18")
READY_ANDROID = AndroidInfo("S1", AndroidStatus.READY, model="Pixel", sdk=34)


class Static:
    def __init__(self, result):
        self.result = result

    def detect(self):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def snap(iphones=(), androids=(), iphone_problem=None, android_problem=None):
    return DeviceSnapshot(DetectionResult(tuple(iphones), iphone_problem),
                          DetectionResult(tuple(androids), android_problem))


def test_ready_when_both_ready():
    s = snap([READY_IPHONE], [READY_ANDROID])
    assert s.readiness is Readiness.READY
    assert s.iphone_problem is None and s.android_problem is None


def test_not_ready_when_missing():
    s = snap([], [READY_ANDROID])
    assert s.readiness is Readiness.NEEDS_ATTENTION
    assert s.iphone_problem is guidance.IPHONE_NOT_FOUND
    assert snap([READY_IPHONE], []).android_problem is guidance.ANDROID_NOT_FOUND


def test_not_ready_when_waiting_for_trust():
    waiting = IPhoneInfo("U1", IPhoneStatus.WAITING_FOR_TRUST)
    s = snap([waiting], [READY_ANDROID])
    assert s.readiness is Readiness.NEEDS_ATTENTION
    assert s.iphone_problem is guidance.IPHONE_WAITING_FOR_TRUST


def test_multiple_devices_need_attention():
    s = snap([READY_IPHONE, READY_IPHONE], [READY_ANDROID, READY_ANDROID])
    assert s.iphone_problem is guidance.MULTIPLE_IPHONES
    assert s.android_problem is guidance.MULTIPLE_ANDROIDS
    assert s.readiness is Readiness.NEEDS_ATTENTION


def test_driver_problem_takes_priority():
    s = snap(iphone_problem=guidance.APPLE_DRIVER_MISSING, androids=[READY_ANDROID])
    assert s.iphone_problem is guidance.APPLE_DRIVER_MISSING


def test_monitor_isolates_failing_detector():
    monitor = DeviceMonitor(Static(RuntimeError("usb exploded")),
                            Static(DetectionResult((READY_ANDROID,))))
    s = monitor.poll()
    assert s.iphone_problem is not None
    assert "iPhone" in s.iphone_problem.title
    assert s.android is READY_ANDROID


def test_monitor_ready():
    monitor = DeviceMonitor(Static(DetectionResult((READY_IPHONE,))),
                            Static(DetectionResult((READY_ANDROID,))))
    assert monitor.poll().readiness is Readiness.READY
