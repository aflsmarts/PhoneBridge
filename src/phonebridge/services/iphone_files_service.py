"""Version 2, item 2: adding files from the PC to iPhone apps, and copying them back.

Files go into the Documents folder of apps that share files with a computer (the same apps
Apple Devices lists under Files, such as VLC or Documents). It's add-only by construction:

- A name that's already taken on the iPhone gets a new one (``song (2).mp3``). A file with
  the same name *and* size is treated as already there and skipped.
- Each file is written under a private ``.phonebridge-part-…`` name first, checked by size,
  then renamed to its real name only if that name is still free. Nothing that PhoneBridge
  didn't create is ever opened for writing, renamed or deleted.
- If the cable comes out, the unfinished part file is continued (appended to) next time
  rather than started again or deleted.

Photos can't be added to the iPhone's Photos library this way; for that, the app points to
Apple Devices sync or iCloud Photos. No Qt here.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from phonebridge.domain.guidance import Guidance
from phonebridge.transfer.engine import same_file_on_phone, unique_name

log = logging.getLogger(__name__)

DOCUMENTS = "/Documents"
PART_PREFIX = ".phonebridge-part-"
CHUNK = 1024 * 1024

PHOTOS_NOTE = Guidance(
    "Adding photos to the Photos app",
    "An iPhone only lets a PC add files to apps, not to the Photos library. To add photos "
    "there, use one of these:",
    ("Apple Devices (or iTunes): select the iPhone, open Photos, and sync a folder from "
     "this PC.",
     "iCloud Photos: upload at icloud.com/photos or with iCloud for Windows.",
     "Or add them to an app here (such as Documents) and save them to Photos from that app."),
)


@dataclass(frozen=True)
class SharingApp:
    bundle_id: str
    name: str


@dataclass(frozen=True)
class RemoteEntry:
    name: str
    size: int
    is_dir: bool = False


class AppFolder(Protocol):
    """One app's Documents folder on the iPhone, opened for a short session."""

    async def entries(self, folder: str) -> list[RemoteEntry]: ...

    async def size_of(self, path: str) -> int | None: ...

    async def append(self, path: str, local: Path, offset: int,
                     progress: Callable[[int], None]) -> None: ...

    async def rename_to_new(self, source: str, destination: str) -> None: ...

    async def read_to(self, path: str, local: Path, progress: Callable[[int], None]) -> None: ...


class IPhoneFilesBackend(Protocol):
    async def list_apps(self, udid: str) -> list[SharingApp]: ...

    def open(self, udid: str, bundle_id: str) -> AbstractAsyncContextManager[AppFolder]: ...


@dataclass
class FileResult:
    local: Path
    name: str  # Name on the iPhone (or on the PC, when copying back)
    status: str  # "added", "already there", "failed", "copied"
    reason: str = ""


@dataclass
class FilesReport:
    results: list[FileResult] = field(default_factory=list)

    def by(self, status: str) -> list[FileResult]:
        return [r for r in self.results if r.status == status]


@dataclass(frozen=True)
class Progress:
    done_bytes: int
    total_bytes: int
    current: str

    @property
    def percent(self) -> float:
        return 100.0 * self.done_bytes / self.total_bytes if self.total_bytes else 100.0


def part_name(local: Path, size: int) -> str:
    key = hashlib.sha1(f"{local.name}|{size}".encode()).hexdigest()[:12]
    return f"{PART_PREFIX}{key}"


class FilesInterrupted(Exception):
    def __init__(self, report: FilesReport, detail: str):
        super().__init__(detail)
        self.report = report


def _looks_disconnected(exc: BaseException) -> bool:
    from phonebridge.services.backup_service import _looks_like_disconnect

    return isinstance(exc, (ConnectionError, EOFError)) or _looks_like_disconnect(exc)


class IPhoneFilesService:
    def __init__(self, backend: IPhoneFilesBackend):
        self.backend = backend

    async def apps(self, udid: str) -> list[SharingApp]:
        apps = await self.backend.list_apps(udid)
        return sorted(apps, key=lambda a: a.name.lower())

    async def entries(self, udid: str, app: SharingApp, folder: str = DOCUMENTS) -> list[RemoteEntry]:
        async with self.backend.open(udid, app.bundle_id) as box:
            found = await box.entries(folder)
        return sorted((e for e in found if not e.name.startswith(".")),
                      key=lambda e: (not e.is_dir, e.name.lower()))

    async def add(self, udid: str, app: SharingApp, files: list[Path],
                  progress: Callable[[Progress], None], folder: str = DOCUMENTS) -> FilesReport:
        """Add files to the app's folder. Never replaces or deletes anything."""
        report = FilesReport()
        files = [f for f in files if f.is_file()]
        total = sum(f.stat().st_size for f in files)
        done = 0
        async with self.backend.open(udid, app.bundle_id) as box:
            existing = {e.name: e.size for e in await box.entries(folder)}
            for local in files:
                size = local.stat().st_size
                base = done
                if (same := same_file_on_phone(local.name, size, existing)) is not None:
                    report.results.append(FileResult(local, same, "already there",
                                                     "A file with this name and size is there"))
                    done += size
                    continue
                part = f"{folder}/{part_name(local, size)}"
                try:
                    offset = await box.size_of(part) or 0
                    if offset > size:
                        # Not ours to reuse (or a different file): pick a fresh part name.
                        part = f"{part}-{len(existing)}"
                        offset = await box.size_of(part) or 0

                    def tick(written: int, base=base, name=local.name) -> None:
                        progress(Progress(base + written, total, name))

                    tick(offset)
                    if offset < size:
                        await box.append(part, local, offset, tick)
                    written = await box.size_of(part)
                    if written != size:
                        raise OSError(f"the iPhone has {written} bytes instead of {size}")
                    taken = set(existing) | set((await self._names(box, folder)))
                    name = unique_name(local.name, taken)
                    await box.rename_to_new(part, f"{folder}/{name}")
                    existing[name] = size
                    report.results.append(FileResult(local, name, "added",
                                                     "" if name == local.name else
                                                     "Renamed: that name was already taken"))
                    log.info("Added %s to %s (%d bytes)", name, app.bundle_id, size)
                except Exception as exc:  # noqa: BLE001 - reported per file
                    if _looks_disconnected(exc):
                        log.warning("iPhone disconnected while adding %s", local.name)
                        report.results.append(FileResult(local, local.name, "failed",
                                                         "The iPhone was disconnected"))
                        raise FilesInterrupted(report, str(exc)) from exc
                    log.warning("Couldn't add %s: %s", local.name, exc)
                    report.results.append(FileResult(local, local.name, "failed", str(exc)))
                done = base + size
                progress(Progress(done, total, local.name))
        return report

    @staticmethod
    async def _names(box: AppFolder, folder: str) -> list[str]:
        return [e.name for e in await box.entries(folder)]

    async def copy_to_pc(self, udid: str, app: SharingApp, names: list[str], destination: Path,
                         progress: Callable[[Progress], None],
                         folder: str = DOCUMENTS) -> FilesReport:
        """Copy files from the app to a PC folder, never replacing a file on the PC."""
        report = FilesReport()
        destination.mkdir(parents=True, exist_ok=True)
        async with self.backend.open(udid, app.bundle_id) as box:
            sizes = {e.name: e.size for e in await box.entries(folder) if not e.is_dir}
            total = sum(sizes.get(n, 0) for n in names)
            done = 0
            for name in names:
                if name not in sizes:
                    continue
                target_name = unique_name(name, set(os.listdir(destination)))
                target = destination / target_name
                temp = destination / f".{target_name}.part"
                try:
                    base = done
                    await box.read_to(f"{folder}/{name}", temp,
                                      lambda n, base=base, name=name: progress(
                                          Progress(base + n, total, name)))
                    if temp.stat().st_size != sizes[name]:
                        raise OSError(f"read {temp.stat().st_size} bytes instead of {sizes[name]}")
                    shutil.move(str(temp), str(target))
                    report.results.append(FileResult(target, name, "copied"))
                except Exception as exc:  # noqa: BLE001
                    temp.unlink(missing_ok=True)  # Our own temp file on the PC only.
                    if _looks_disconnected(exc):
                        report.results.append(FileResult(target, name, "failed",
                                                         "The iPhone was disconnected"))
                        raise FilesInterrupted(report, str(exc)) from exc
                    report.results.append(FileResult(target, name, "failed", str(exc)))
                done += sizes[name]
        return report

