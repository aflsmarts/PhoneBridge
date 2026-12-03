"""Render the main window in several device states to PNG files (for reviews and docs).

Usage: python tools/screenshots.py OUTPUT_DIR
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

if sys.platform != "win32":  # Windows CI runners have a real desktop session.
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from phonebridge.domain import guidance  # noqa: E402
from phonebridge.domain.devices import (  # noqa: E402
    AndroidInfo,
    AndroidStatus,
    DetectionResult,
    IPhoneInfo,
    IPhoneStatus,
)
from phonebridge.services.device_monitor import DeviceSnapshot  # noqa: E402
from phonebridge.ui import theme  # noqa: E402
from phonebridge.ui.main_window import MainWindow  # noqa: E402

IPHONE = IPhoneInfo("U", IPhoneStatus.READY, name="Dana's iPhone", model="iPhone 13",
                    product_type="iPhone14,5", ios_version="18.1")
ANDROID = AndroidInfo("S", AndroidStatus.READY, manufacturer="Google", model="Pixel 8",
                      android_version="15", sdk=35)

STATES = {
    "1-nothing-connected": DeviceSnapshot(DetectionResult(), DetectionResult()),
    "2-setup-needed": DeviceSnapshot(
        DetectionResult(problem=guidance.APPLE_DRIVER_MISSING),
        DetectionResult(problem=guidance.ADB_MISSING),
    ),
    "3-trust-and-allow": DeviceSnapshot(
        DetectionResult((IPhoneInfo("U", IPhoneStatus.WAITING_FOR_TRUST, model="iPhone 13",
                                    ios_version="18.1"),)),
        DetectionResult((AndroidInfo("S", AndroidStatus.UNAUTHORIZED, model="Pixel 8"),)),
    ),
    "4-ready": DeviceSnapshot(DetectionResult((IPHONE,)), DetectionResult((ANDROID,))),
}


def main(out_dir: str) -> None:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    app = QApplication(sys.argv[:1])
    for mode in ("light", "dark"):
        theme.apply(app, force=mode)
        for name, snapshot in STATES.items():
            window = MainWindow()
            window.resize(1180, 760)
            window.show()
            window.show_snapshot(snapshot)
            app.processEvents()
            path = out / f"{name}-{mode}.png"
            window.grab().save(str(path))
            print(path)
            window.close()


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "screenshots")
