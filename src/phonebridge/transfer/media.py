"""Making iPhone photos and videos play nicely on Android.

* HEIC to JPEG with pillow-heif, keeping EXIF (date taken, GPS, camera), the colour
  profile and the right orientation.
* Optional HEVC to H.264 video conversion with a bundled ffmpeg (imageio-ffmpeg), keeping
  the recording date. Slow, so only offered as an option.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
from pathlib import Path

log = logging.getLogger(__name__)

JPEG_QUALITY = 92
_ORIENTATION_TAG = 0x0112


class ConversionError(Exception):
    pass


def _copy_times(source: Path, destination: Path) -> None:
    stat = source.stat()
    os.utime(destination, (stat.st_atime, stat.st_mtime))


def heic_to_jpeg(source: Path, destination: Path) -> Path:
    """Convert a HEIC/HEIF image to JPEG next to ``destination``. Keeps metadata."""
    try:
        import pillow_heif
        from PIL import Image, ImageOps
    except ImportError as exc:  # pragma: no cover - dependency is required at install
        raise ConversionError("HEIC support isn't installed") from exc

    pillow_heif.register_heif_opener()
    try:
        with Image.open(source) as image:
            exif = image.getexif()
            icc = image.info.get("icc_profile")
            # Bake the rotation into the pixels so every viewer shows it upright.
            upright = ImageOps.exif_transpose(image)
            if _ORIENTATION_TAG in exif:
                exif[_ORIENTATION_TAG] = 1
            rgb = upright.convert("RGB")
            kwargs = {"quality": JPEG_QUALITY, "exif": exif.tobytes(), "optimize": True}
            if icc:
                kwargs["icc_profile"] = icc
            partial = destination.with_name(destination.name + ".partial")
            rgb.save(partial, "JPEG", **kwargs)
    except (OSError, ValueError) as exc:
        raise ConversionError(f"Couldn't convert {source.name}: {exc}") from exc
    os.replace(partial, destination)
    _copy_times(source, destination)
    return destination


# --- Video ------------------------------------------------------------------------------


def ffmpeg_path() -> str | None:
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001 - optional feature
        return None


def _run_ffmpeg(args: list[str], timeout: float) -> subprocess.CompletedProcess:
    kwargs = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
    return subprocess.run(args, capture_output=True, text=True, errors="replace",
                          timeout=timeout, **kwargs)


_VIDEO_CODEC = re.compile(r"Stream #\S+.*?: Video: (\w+)")


def video_codec(path: Path, ffmpeg: str | None = None) -> str | None:
    """The first video stream's codec name (e.g. "hevc", "h264"), or None."""
    exe = ffmpeg or ffmpeg_path()
    if exe is None:
        return None
    result = _run_ffmpeg([exe, "-hide_banner", "-i", str(path)], timeout=60)
    match = _VIDEO_CODEC.search(result.stderr)
    return match.group(1).lower() if match else None


def video_to_h264(source: Path, destination: Path, ffmpeg: str | None = None) -> Path:
    """Re-encode a video as H.264/AAC MP4, which every Android phone can play."""
    exe = ffmpeg or ffmpeg_path()
    if exe is None:
        raise ConversionError("The video converter isn't available")
    partial = destination.with_name(destination.name + ".partial.mp4")
    args = [
        exe, "-hide_banner", "-loglevel", "error", "-y", "-i", str(source),
        "-map_metadata", "0", "-c:v", "libx264", "-preset", "medium", "-crf", "20",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart",
        str(partial),
    ]
    result = _run_ffmpeg(args, timeout=4 * 3600)
    if result.returncode != 0 or not partial.exists():
        partial.unlink(missing_ok=True)
        raise ConversionError(f"Couldn't convert {source.name}: {result.stderr.strip()[-200:]}")
    os.replace(partial, destination)
    _copy_times(source, destination)
    return destination
