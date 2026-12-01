"""Version 2, item 6: duplicate photo finder. Runs only on a folder on the PC (for example
a backup PhoneBridge made), never on a phone.

Only exact duplicates are found: same size and same SHA-256, so two different photos are
never treated as the same. One copy of each group stays where it is (the one with the
shortest path, then the oldest), and after the user confirms the others are *moved* to a
"Duplicates to review" folder next to them, keeping their sub-folders. Nothing is deleted;
the user can empty that folder themselves once they've looked, or click "Put back".
No Qt here.
"""

from __future__ import annotations

import csv
import hashlib
import logging
import os
import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

log = logging.getLogger(__name__)

REVIEW_FOLDER = "Duplicates to review"
MOVES_LOG = "moved by PhoneBridge.csv"
MEDIA = {".jpg", ".jpeg", ".heic", ".heif", ".png", ".gif", ".webp", ".bmp", ".tif",
         ".tiff", ".dng", ".raw", ".mov", ".mp4", ".m4v", ".3gp", ".avi", ".mkv"}


@dataclass
class DuplicateGroup:
    keep: Path
    extras: list[Path]
    size: int

    @property
    def wasted(self) -> int:
        return self.size * len(self.extras)


@dataclass
class DuplicateScan:
    root: Path
    groups: list[DuplicateGroup] = field(default_factory=list)
    scanned: int = 0

    @property
    def wasted(self) -> int:
        return sum(g.wasted for g in self.groups)

    @property
    def extra_count(self) -> int:
        return sum(len(g.extras) for g in self.groups)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def find_duplicates(root: Path, progress: Callable[[int, int], None] = lambda *_a: None,
                    media_only: bool = True) -> DuplicateScan:
    scan = DuplicateScan(root)
    by_size: dict[int, list[Path]] = defaultdict(list)
    for path in root.rglob("*"):
        if REVIEW_FOLDER in path.relative_to(root).parts or not path.is_file():
            continue
        if media_only and path.suffix.lower() not in MEDIA:
            continue
        scan.scanned += 1
        size = path.stat().st_size
        if size:
            by_size[size].append(path)
    candidates = {size: paths for size, paths in by_size.items() if len(paths) > 1}
    total, done = sum(len(p) for p in candidates.values()), 0
    for size, paths in candidates.items():
        by_hash: dict[str, list[Path]] = defaultdict(list)
        for path in paths:
            by_hash[_sha256(path)].append(path)
            done += 1
            progress(done, total)
        for same in by_hash.values():
            if len(same) < 2:
                continue
            same.sort(key=lambda p: _keep_order(p, root))
            scan.groups.append(DuplicateGroup(same[0], same[1:], size))
    scan.groups.sort(key=lambda g: -g.wasted)
    log.info("Duplicate finder: %d files, %d groups, %d extra copies", scan.scanned,
             len(scan.groups), scan.extra_count)
    return scan


_COPY_NAME = re.compile(r"( copy( \d+)?|\(\d+\)|-\d+|_\d+)$", re.IGNORECASE)


def _keep_order(path: Path, root: Path) -> tuple:
    """Which copy stays: not named like a copy, then in the camera folder, then the
    oldest, then the shortest path."""
    looks_copied = bool(_COPY_NAME.search(path.stem)) and not path.stem.upper().startswith(
        ("IMG_", "DSC", "PXL_", "VID_")) or " copy" in path.stem.lower()
    in_camera = "DCIM" in path.relative_to(root).parts
    return (looks_copied, not in_camera, path.stat().st_mtime, len(str(path)), str(path))


def move_to_review(scan: DuplicateScan, *, user_confirmed: bool) -> Path:
    """Moves the extra copies into the review folder (never deletes). Returns the folder."""
    if not user_confirmed:
        raise PermissionError("Moving files needs the user's confirmation")
    review = scan.root / REVIEW_FOLDER
    review.mkdir(exist_ok=True)
    log_path = review / MOVES_LOG
    new_log = not log_path.exists()
    with log_path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        if new_log:
            writer.writerow(["moved", "from", "to", "same as"])
        for group in scan.groups:
            for extra in group.extras:
                if not extra.is_file():
                    continue
                target = review / extra.relative_to(scan.root)
                target.parent.mkdir(parents=True, exist_ok=True)
                target = _free_name(target)  # Never replaces a file already there.
                os.replace(extra, target)
                writer.writerow([datetime.now().isoformat(timespec="seconds"),
                                 extra.relative_to(scan.root).as_posix(),
                                 target.relative_to(scan.root).as_posix(),
                                 group.keep.relative_to(scan.root).as_posix()])
    return review


def put_back(root: Path) -> int:
    """Moves every file listed in the review folder's log back where it was, if that place
    is still free. Returns how many came back."""
    log_path = root / REVIEW_FOLDER / MOVES_LOG
    if not log_path.is_file():
        return 0
    back = 0
    with log_path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    for row in rows:
        source, target = root / row["to"], root / row["from"]
        if source.is_file() and not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(source, target)
            back += 1
    return back


def _free_name(path: Path) -> Path:
    if not path.exists():
        return path
    n = 2
    while True:
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
        if not candidate.exists():
            return candidate
        n += 1
