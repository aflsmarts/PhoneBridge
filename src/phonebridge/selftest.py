"""``PhoneBridge.exe --self-test``: checks that a build has everything it needs.

It runs without phones: it imports every library the app relies on, checks the bundled
ffmpeg, draws the GUI offscreen, and runs the end-to-end simulations against simulated
phones. The installer build in CI runs it on the frozen app, so a missing DLL or data
file is caught before anyone downloads the installer. A windowed .exe has no console, so
the result also goes to a text file.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
import traceback
from collections.abc import Callable
from pathlib import Path


def _check_imports() -> str:
    import iphone_backup_decrypt  # noqa: F401
    import pillow_heif
    import PySide6
    from PIL import Image  # noqa: F401

    # The exact iPhone modules the app uses (a slimmed build must still have them).
    from pymobiledevice3 import exceptions, usbmux  # noqa: F401
    from pymobiledevice3.lockdown import create_using_usbmux  # noqa: F401
    from pymobiledevice3.services.mobilebackup2 import Mobilebackup2Service  # noqa: F401

    return f"PySide6 {PySide6.__version__}, pillow-heif {pillow_heif.__version__}"


def _check_heic() -> str:
    import io

    import pillow_heif
    from PIL import Image

    pillow_heif.register_heif_opener()
    out = io.BytesIO()
    Image.new("RGB", (8, 8), (200, 50, 50)).save(out, "HEIF")
    out.seek(0)
    Image.open(out).convert("RGB").save(io.BytesIO(), "JPEG")
    return "HEIC to JPG works"


def _check_ffmpeg() -> str:
    import imageio_ffmpeg

    exe = Path(imageio_ffmpeg.get_ffmpeg_exe())
    if not exe.is_file():
        raise FileNotFoundError(exe)
    return exe.name


def _check_gui() -> str:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from phonebridge.ui import theme
    from phonebridge.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    theme.apply(app)
    window = MainWindow(log_path="self-test")
    window.resize(1100, 760)
    window.show()
    app.processEvents()
    grabbed = window.grab()
    window.close()
    if grabbed.isNull():
        raise RuntimeError("the window couldn't be drawn")
    return f"window drawn at {grabbed.width()}x{grabbed.height()}"


def _check_simulations() -> str:
    from phonebridge.simulator.scenarios import run_all

    results = run_all()
    failed = [r for r in results if not r.passed]
    checks = sum(len(r.checks) for r in results)
    if failed:
        raise RuntimeError("failed: " + ", ".join(r.name for r in failed))
    return f"{len(results)} scenarios, {checks} checks passed"


CHECKS: list[tuple[str, Callable[[], str]]] = [
    ("Libraries", _check_imports),
    ("HEIC photos", _check_heic),
    ("Video tools", _check_ffmpeg),
    ("Window", _check_gui),
    ("Simulated transfers", _check_simulations),
]


def run(out_path: str | None = None) -> int:
    from phonebridge import APP_NAME, __version__

    build = "frozen" if getattr(sys, "frozen", False) else "source"
    lines = [f"{APP_NAME} {__version__} self-test ({build}, {sys.platform}, "
             f"Python {sys.version.split()[0]})"]
    ok = True
    for name, check in CHECKS:
        started = time.monotonic()
        try:
            detail = check()
            lines.append(f"PASS  {name}: {detail} ({time.monotonic() - started:.1f}s)")
        except Exception as exc:  # noqa: BLE001 - every failure is reported, none is fatal.
            ok = False
            lines.append(f"FAIL  {name}: {type(exc).__name__}: {exc}")
            lines.extend("      " + line for line in traceback.format_exc().splitlines())
    lines.append("RESULT: " + ("PASS" if ok else "FAIL"))
    text = "\n".join(lines) + "\n"
    target = Path(out_path) if out_path else Path(tempfile.gettempdir()) / "phonebridge-self-test.txt"
    target.write_text(text, encoding="utf-8")
    if sys.stdout is not None:
        try:
            sys.stdout.write(text)
            sys.stdout.flush()
        except (OSError, ValueError):
            pass
    return 0 if ok else 1
