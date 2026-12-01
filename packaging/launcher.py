"""Entry point for the packaged app (PyInstaller freezes this file)."""

import multiprocessing

from phonebridge.app import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
