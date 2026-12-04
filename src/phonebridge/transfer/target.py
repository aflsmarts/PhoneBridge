"""What the transfer engine needs from a destination phone."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol


class DeviceDisconnected(Exception):
    """The destination phone went away (cable pulled, phone rebooted, debugging revoked)."""


class StorageFull(Exception):
    """The destination phone ran out of space."""


class TransferTarget(Protocol):
    def free_bytes(self) -> int | None: ...

    def make_dirs(self, remote_dir: str) -> None: ...

    def list_files(self, remote_dir: str) -> dict[str, int]:
        """File name -> size for the files directly inside ``remote_dir`` (empty if missing)."""
        ...

    def size_of(self, remote_path: str) -> int | None: ...

    def sha256(self, remote_path: str) -> str | None:
        """Hex digest, or None if the phone can't compute one."""
        ...

    def push(self, local: Path, remote_path: str) -> None: ...

    def refresh_media(self, remote_paths: list[str]) -> None:
        """Ask the phone to show new photos/videos in its gallery."""
        ...
