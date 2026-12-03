"""Finding ADB, or downloading Google's platform-tools on first run (with the user's OK).

We don't bundle ADB: Google's platform-tools licence doesn't clearly allow redistribution,
so the app asks the user and downloads it straight from Google.
"""

from __future__ import annotations

import logging
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from phonebridge.paths import tools_dir

log = logging.getLogger(__name__)

PLATFORM_TOOLS_URLS = {
    "win32": "https://dl.google.com/android/repository/platform-tools-latest-windows.zip",
    "darwin": "https://dl.google.com/android/repository/platform-tools-latest-darwin.zip",
    "linux": "https://dl.google.com/android/repository/platform-tools-latest-linux.zip",
}

# (bytes_done, bytes_total or None)
ProgressCallback = Callable[[int, int | None], None]


class AdbDownloadError(Exception):
    pass


def adb_executable_name() -> str:
    return "adb.exe" if sys.platform == "win32" else "adb"


def find_adb(search_dir: Path | None = None) -> Path | None:
    """Return the ADB to use: our downloaded copy first, then one on PATH."""
    base = search_dir or tools_dir()
    ours = base / "platform-tools" / adb_executable_name()
    if ours.is_file():
        return ours
    on_path = shutil.which("adb")
    return Path(on_path) if on_path else None


def _safe_extract(archive: zipfile.ZipFile, destination: Path) -> None:
    """Extract a zip, refusing entries that would escape ``destination``."""
    root = destination.resolve()
    for member in archive.infolist():
        name = PurePosixPath(member.filename)
        if name.is_absolute() or ".." in name.parts:
            raise AdbDownloadError(f"Unsafe path in download: {member.filename}")
        target = (root / Path(*name.parts)).resolve()
        if root not in target.parents and target != root:
            raise AdbDownloadError(f"Unsafe path in download: {member.filename}")
    archive.extractall(root)


def install_platform_tools_from_zip(zip_path: Path, install_dir: Path | None = None) -> Path:
    """Unpack a platform-tools zip into ``install_dir`` and return the adb path.

    Unpacks to a temporary folder first and swaps it in at the end, so a failed or
    interrupted install never leaves a half-written ADB behind.
    """
    base = install_dir or tools_dir()
    base.mkdir(parents=True, exist_ok=True)
    exe = adb_executable_name()
    try:
        with zipfile.ZipFile(zip_path) as archive:
            if f"platform-tools/{exe}" not in archive.namelist():
                raise AdbDownloadError("The download doesn't look like Android platform-tools.")
            staging = Path(tempfile.mkdtemp(prefix="pt-", dir=base))
            try:
                _safe_extract(archive, staging)
                final = base / "platform-tools"
                if final.exists():
                    shutil.rmtree(final)
                (staging / "platform-tools").rename(final)
            finally:
                shutil.rmtree(staging, ignore_errors=True)
    except zipfile.BadZipFile as exc:
        raise AdbDownloadError("The download was damaged. Please try again.") from exc

    adb = base / "platform-tools" / exe
    if sys.platform != "win32":
        adb.chmod(0o755)
    log.info("Installed platform-tools to %s", adb.parent)
    return adb


def download_platform_tools(
    progress: ProgressCallback | None = None,
    install_dir: Path | None = None,
    url: str | None = None,
) -> Path:
    """Download platform-tools from Google and install them. Returns the adb path."""
    source = url or PLATFORM_TOOLS_URLS.get(sys.platform, PLATFORM_TOOLS_URLS["linux"])
    log.info("Downloading platform-tools from %s", source)
    base = install_dir or tools_dir()
    base.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=".zip", dir=base, delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        try:
            with urllib.request.urlopen(source, timeout=60) as response, tmp_path.open("wb") as out:
                total = int(response.headers.get("Content-Length") or 0) or None
                done = 0
                while chunk := response.read(256 * 1024):
                    out.write(chunk)
                    done += len(chunk)
                    if progress:
                        progress(done, total)
        except OSError as exc:
            raise AdbDownloadError(
                "Couldn't download the Android tools. Check your internet connection and try again."
            ) from exc
        return install_platform_tools_from_zip(tmp_path, base)
    finally:
        tmp_path.unlink(missing_ok=True)
