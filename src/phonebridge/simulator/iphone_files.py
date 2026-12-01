"""Simulated iPhone app folders (file sharing), with a cable-pull fault.

It enforces the same rules as a real iPhone *and* PhoneBridge's own: writing to or renaming
a file that already exists raises, so a test fails loudly if anything tries to replace one.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

from phonebridge.services.iphone_files_service import PART_PREFIX, RemoteEntry, SharingApp
from phonebridge.simulator.iphone import ConnectionTerminatedError

DEFAULT_APPS = (SharingApp("org.videolan.vlc-ios", "VLC"),
                SharingApp("com.readdle.ReaddleDocsIPad", "Documents"),
                SharingApp("com.microsoft.Office.Word", "Word"))


@dataclass
class SimulatedIPhoneFiles:
    root: Path
    sharing_apps: tuple[SharingApp, ...] = DEFAULT_APPS
    disconnect_after_bytes: int | None = None  # Pull the cable once this much was written.
    connected: bool = True
    log: list[str] = field(default_factory=list)  # Every operation, for assertions.
    _written: int = 0

    def folder(self, bundle_id: str) -> Path:
        path = self.root / bundle_id / "Documents"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def files(self, bundle_id: str) -> dict[str, bytes]:
        return {p.name: p.read_bytes() for p in self.folder(bundle_id).iterdir() if p.is_file()}

    async def list_apps(self, udid: str) -> list[SharingApp]:
        self._check()
        return list(self.sharing_apps)

    def _check(self) -> None:
        if not self.connected:
            raise ConnectionTerminatedError("Simulated: iPhone not connected")

    def reconnect(self) -> None:
        self.connected = True
        self.disconnect_after_bytes = None

    @asynccontextmanager
    async def open(self, udid: str, bundle_id: str) -> AsyncIterator[_Folder]:
        self._check()
        yield _Folder(self, self.folder(bundle_id))


class _Folder:
    def __init__(self, phone: SimulatedIPhoneFiles, root: Path):
        self.phone = phone
        self.root = root

    def _path(self, remote: str) -> Path:
        assert remote.startswith("/Documents"), remote
        return self.root / remote[len("/Documents"):].lstrip("/")

    async def entries(self, folder: str) -> list[RemoteEntry]:
        self.phone._check()
        self.phone.log.append(f"list {folder}")
        return [RemoteEntry(p.name, p.stat().st_size if p.is_file() else 0, p.is_dir())
                for p in self._path(folder).iterdir()]

    async def size_of(self, path: str) -> int | None:
        self.phone._check()
        p = self._path(path)
        return p.stat().st_size if p.is_file() else None

    async def append(self, path: str, local: Path, offset: int,
                     progress: Callable[[int], None]) -> None:
        self.phone._check()
        target = self._path(path)
        if not target.name.startswith(PART_PREFIX):
            raise PermissionError(f"Simulated iPhone: refusing to write {path}")
        self.phone.log.append(f"append {path} from {offset}")
        with local.open("rb") as source, target.open("ab") as out:
            source.seek(offset)
            written = offset
            while chunk := source.read(64 * 1024):
                limit = self.phone.disconnect_after_bytes
                if limit is not None and self.phone._written + len(chunk) > limit:
                    keep = max(0, limit - self.phone._written)
                    out.write(chunk[:keep])
                    self.phone._written += keep
                    self.phone.connected = False
                    raise ConnectionTerminatedError("Simulated cable pull")
                out.write(chunk)
                self.phone._written += len(chunk)
                written += len(chunk)
                progress(written)

    async def rename_to_new(self, source: str, destination: str) -> None:
        self.phone._check()
        src, dst = self._path(source), self._path(destination)
        if dst.exists():
            raise FileExistsError(f"Simulated iPhone: {destination} exists; refusing to replace")
        if not src.name.startswith(PART_PREFIX):
            raise PermissionError(f"Simulated iPhone: refusing to rename {source}")
        self.phone.log.append(f"rename {source} -> {destination}")
        src.rename(dst)

    async def read_to(self, path: str, local: Path, progress: Callable[[int], None]) -> None:
        self.phone._check()
        self.phone.log.append(f"read {path}")
        data = self._path(path).read_bytes()
        local.write_bytes(data)
        progress(len(data))
