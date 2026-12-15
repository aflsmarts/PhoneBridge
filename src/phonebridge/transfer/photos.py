"""Choosing which photos and videos to copy, and how each one is prepared.

How the iPhone stores them in a backup:

* Originals: ``CameraRollDomain/Media/DCIM/1xxAPPLE/IMG_0001.HEIC`` (or .JPG, .PNG, .MOV…)
* Live Photos: a still plus a short ``.MOV`` with the same name in the same folder.
* Edits: ``Media/PhotoData/Mutations/DCIM/1xxAPPLE/IMG_0001/Adjustments/FullSizeRender.jpg``
  (``.heic`` or ``.mov`` too). The edited version is what the user sees in Photos.
* ``.AAE`` files are edit instructions that only Apple's Photos app understands; skipped.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path, PurePosixPath

from phonebridge.backup.categories import PHOTO_EXTENSIONS, VIDEO_EXTENSIONS, Category
from phonebridge.backup.manifest import BackupEntry
from phonebridge.backup.reader import Backup
from phonebridge.transfer import media
from phonebridge.transfer.models import TransferItem

DEST_DIR = "/sdcard/DCIM/FromiPhone"
CAMERA_DOMAIN = "CameraRollDomain"
DCIM_PREFIX = "Media/DCIM/"
MUTATIONS_PREFIX = "Media/PhotoData/Mutations/DCIM/"
HEIC_EXTENSIONS = {".heic", ".heif"}
NATIVE_HEIC_MIN_SDK = 29  # Android 10 reliably opens HEIC in its gallery.

# Converted files are a bit bigger than HEIC; this keeps the space check honest.
JPEG_SIZE_FACTOR = 1.6
VIDEO_SIZE_FACTOR = 1.5


@dataclass(frozen=True)
class PhotoOptions:
    include_photos: bool = True
    include_videos: bool = True
    date_from: date | None = None
    date_to: date | None = None
    heic_to_jpg: bool = True
    prefer_edited: bool = True  # Copy the edited version the user sees on the iPhone.
    keep_originals_too: bool = False  # Also copy the unedited original when edited.
    include_live_motion: bool = False  # The short clip that makes a Live Photo move.
    convert_videos: bool = False  # Re-encode HEVC videos as H.264 for older phones.

    @classmethod
    def defaults_for(cls, android_sdk: int | None) -> PhotoOptions:
        """HEIC conversion is on by default only where Android can't show HEIC itself."""
        native_heic = android_sdk is not None and android_sdk >= NATIVE_HEIC_MIN_SDK
        return cls(heic_to_jpg=not native_heic)


@dataclass
class Asset:
    """One thing the user sees as a single item in the iPhone's Photos app."""

    folder: str  # e.g. "100APPLE"
    stem: str  # e.g. "IMG_0001"
    still: BackupEntry | None = None
    video: BackupEntry | None = None
    edited: BackupEntry | None = None

    @property
    def is_live_photo(self) -> bool:
        return self.still is not None and self.video is not None

    @property
    def is_video(self) -> bool:
        return self.still is None and self.video is not None

    @property
    def taken(self) -> datetime | None:
        entry = self.still or self.video
        if entry is None:
            return None
        return entry.metadata.created or entry.metadata.modified


def _ext(name: str) -> str:
    return PurePosixPath(name).suffix.lower()


def collect_assets(backup: Backup) -> list[Asset]:
    assets: dict[tuple[str, str], Asset] = {}
    for entry in backup.manifest.files(CAMERA_DOMAIN, path_prefix=DCIM_PREFIX):
        parts = PurePosixPath(entry.relative_path).parts  # Media, DCIM, 100APPLE, IMG.HEIC
        if len(parts) != 4:
            continue
        folder, name = parts[2], parts[3]
        ext = _ext(name)
        key = (folder, PurePosixPath(name).stem)
        asset = assets.setdefault(key, Asset(folder, key[1]))
        if ext in PHOTO_EXTENSIONS:
            asset.still = entry
        elif ext in VIDEO_EXTENSIONS:
            asset.video = entry

    for entry in backup.manifest.files(CAMERA_DOMAIN, path_prefix=MUTATIONS_PREFIX):
        parts = PurePosixPath(entry.relative_path).parts
        # Media, PhotoData, Mutations, DCIM, 100APPLE, IMG_0001, Adjustments, FullSizeRender.jpg
        if len(parts) != 8 or not parts[7].lower().startswith("fullsizerender"):
            continue
        asset = assets.get((parts[4], parts[5]))
        if asset is not None:
            asset.edited = entry

    return [a for a in assets.values() if a.still or a.video]


def _in_range(asset: Asset, options: PhotoOptions) -> bool:
    if options.date_from is None and options.date_to is None:
        return True
    taken = asset.taken
    if taken is None:
        return True  # Unknown date: include rather than silently drop.
    day = taken.astimezone(timezone.utc).date()
    if options.date_from and day < options.date_from:
        return False
    return not (options.date_to and day > options.date_to)


def _extract_to(backup: Backup, entry: BackupEntry, staging: Path, name: str) -> Path:
    destination = staging / name
    if destination.exists():
        destination.unlink()  # Leftover from an interrupted run (our staging folder).
    return backup.extract(entry, destination)


def _make_item(backup: Backup, options: PhotoOptions, entry: BackupEntry, dest_stem: str,
               item_id: str, ffmpeg: str | None) -> TransferItem:
    ext = _ext(entry.name)
    is_video = ext in VIDEO_EXTENSIONS
    convert_heic = options.heic_to_jpg and ext in HEIC_EXTENSIONS
    convert_video = options.convert_videos and is_video and ffmpeg is not None
    dest_ext = ".jpg" if convert_heic else PurePosixPath(entry.name).suffix  # keep case
    note = None
    estimate = entry.size
    if convert_heic:
        note, estimate = "Converted from HEIC to JPG", int(entry.size * JPEG_SIZE_FACTOR)
    staged_name = f"{item_id.replace(':', '_')}{ext}"

    def prepare(staging: Path) -> Path:
        original = _extract_to(backup, entry, staging, staged_name)
        if convert_heic:
            jpg = media.heic_to_jpeg(original, original.with_suffix(".jpg"))
            original.unlink(missing_ok=True)
            return jpg
        if convert_video and media.video_codec(original, ffmpeg) == "hevc":
            mp4 = media.video_to_h264(original, original.with_suffix(".mp4"), ffmpeg)
            original.unlink(missing_ok=True)
            return mp4
        return original

    if convert_video:
        # Only HEVC videos are converted; whether a video is HEVC is known after
        # extraction, so keep the name and extension decided at preparation time simple:
        # converted videos are always delivered as .mp4.
        dest_ext = ".mp4"
        estimate = int(entry.size * VIDEO_SIZE_FACTOR)
        note = "Converted for older phones if needed"
    return TransferItem(
        item_id=item_id,
        category=Category.PHOTOS,
        label=entry.name,
        dest_dir=DEST_DIR,
        dest_name=f"{dest_stem}{dest_ext}",
        estimated_bytes=estimate,
        prepare=prepare,
        note=note,
    )


def build_photo_items(backup: Backup, options: PhotoOptions) -> list[TransferItem]:
    """Every photo/video file to copy, in the order the iPhone shows them."""
    ffmpeg = media.ffmpeg_path() if options.convert_videos else None
    items: list[TransferItem] = []
    taken_names: set[str] = set()

    def dest_stem(stem: str, ext_hint: str) -> str:
        # The same IMG_xxxx number can repeat across 100APPLE, 101APPLE…; keep names unique.
        candidate, n = stem, 2
        while f"{candidate}{ext_hint}".lower() in taken_names:
            candidate, n = f"{stem} ({n})", n + 1
        return candidate

    assets = sorted(collect_assets(backup), key=lambda a: (a.taken or datetime.min.replace(
        tzinfo=timezone.utc), a.folder, a.stem))
    for asset in assets:
        if not _in_range(asset, options):
            continue
        wanted = (options.include_videos if asset.is_video else options.include_photos)
        if not wanted:
            continue

        base = asset.video if asset.is_video else asset.still
        main = asset.edited if (options.prefer_edited and asset.edited is not None) else base
        main_stem = dest_stem(asset.stem, ".")
        new = [_make_item(backup, options, main, main_stem,
                          f"photo:{base.file_id}:main", ffmpeg)]
        if options.prefer_edited and asset.edited is not None and options.keep_originals_too:
            new.append(_make_item(backup, options, base, f"{main_stem}_original",
                                  f"photo:{base.file_id}:original", ffmpeg))
        if asset.is_live_photo and options.include_live_motion and options.include_videos:
            new.append(_make_item(backup, options, asset.video, f"{main_stem}_live",
                                  f"photo:{asset.video.file_id}:live", ffmpeg))
        for item in new:
            taken_names.add(f"{PurePosixPath(item.dest_name).stem}.".lower())
            items.append(item)
    return items
