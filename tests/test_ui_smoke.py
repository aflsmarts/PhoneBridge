"""Renders the real window offscreen to catch wiring and styling errors."""

import pytest

from phonebridge.domain import guidance
from phonebridge.domain.devices import (
    AndroidInfo,
    AndroidStatus,
    DetectionResult,
    IPhoneInfo,
    IPhoneStatus,
)
from phonebridge.services.device_monitor import DeviceSnapshot
from phonebridge.ui import theme
from phonebridge.ui.main_window import MainWindow

READY = DeviceSnapshot(
    DetectionResult((IPhoneInfo("U", IPhoneStatus.READY, name="iPhone", ios_version="18"),)),
    DetectionResult((AndroidInfo("S", AndroidStatus.READY, model="Pixel 8", sdk=34),)),
)
NEEDS_WORK = DeviceSnapshot(
    DetectionResult((IPhoneInfo("U", IPhoneStatus.WAITING_FOR_TRUST),)),
    DetectionResult(problem=guidance.ADB_MISSING),
)


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_window_renders_states(qtbot, qapp, mode):
    theme.apply(qapp, force=mode)
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()

    window.show_snapshot(NEEDS_WORK)
    screen = window.connect_screen
    assert not screen.continue_button.isEnabled()
    assert screen.android_card.banner.action.isVisible()
    assert screen.iphone_card.pill.text() == "Waiting for Trust"

    window.show_snapshot(READY)
    assert screen.continue_button.isEnabled()
    assert not screen.android_card.banner.isVisible()
    assert screen.footer_text.text() == "Both phones are ready."
    assert window.grab().width() > 0


def test_download_button_emits_signal(qtbot, qapp):
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    window.show_snapshot(NEEDS_WORK)
    with qtbot.waitSignal(window.connect_screen.download_adb, timeout=1000):
        window.connect_screen.android_card.banner.action.click()
