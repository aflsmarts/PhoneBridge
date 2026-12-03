"""Logging to a rotating file plus the console.

Rule: never log passwords or message contents. Use :func:`redact` for anything that might
hold a secret.
"""

from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path

from phonebridge.paths import logs_dir

LOG_FILE_NAME = "phonebridge.log"
_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"


def setup_logging(level: int = logging.INFO, log_dir: Path | None = None) -> Path:
    """Configure root logging and return the log file path."""
    directory = log_dir or logs_dir()
    directory.mkdir(parents=True, exist_ok=True)
    log_path = directory / LOG_FILE_NAME

    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    for handler in list(root.handlers):
        if getattr(handler, "_phonebridge", False):
            root.removeHandler(handler)
            handler.close()

    file_handler = logging.handlers.RotatingFileHandler(
        log_path, maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(logging.Formatter(_FORMAT))
    file_handler._phonebridge = True  # type: ignore[attr-defined]

    console = logging.StreamHandler()
    console.setLevel(level)
    console.setFormatter(logging.Formatter(_FORMAT))
    console._phonebridge = True  # type: ignore[attr-defined]

    root.addHandler(file_handler)
    root.addHandler(console)
    # pymobiledevice3 is very chatty at DEBUG.
    logging.getLogger("pymobiledevice3").setLevel(logging.WARNING)
    logging.getLogger(__name__).info("Logging to %s", log_path)
    return log_path


def redact(_value: object) -> str:
    """Placeholder to put in log lines instead of a secret."""
    return "<redacted>"
