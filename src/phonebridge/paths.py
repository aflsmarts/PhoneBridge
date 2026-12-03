"""Where PhoneBridge keeps its own files on the PC.

Everything lives under one per-user folder so that cleaning up is easy and nothing is
written next to the .exe (which may be in a read-only Program Files folder).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from phonebridge import APP_NAME

_OVERRIDE_ENV = "PHONEBRIDGE_HOME"


def app_data_dir() -> Path:
    """Per-user data folder, e.g. ``%LOCALAPPDATA%\\PhoneBridge`` on Windows.

    The ``PHONEBRIDGE_HOME`` environment variable overrides it (used by tests).
    """
    override = os.environ.get(_OVERRIDE_ENV)
    if override:
        base = Path(override)
    elif sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / APP_NAME
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / APP_NAME
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / APP_NAME
    base.mkdir(parents=True, exist_ok=True)
    return base


def logs_dir() -> Path:
    path = app_data_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def tools_dir() -> Path:
    """Where downloaded helper tools (ADB platform-tools) are kept."""
    path = app_data_dir() / "tools"
    path.mkdir(parents=True, exist_ok=True)
    return path


def default_work_dir() -> Path:
    """Default working folder for iPhone backups and exported files."""
    path = app_data_dir() / "work"
    path.mkdir(parents=True, exist_ok=True)
    return path
