"""Plain data for transfers: what to copy, and what happened to each item."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from phonebridge.backup.categories import Category

# Turns an item into a local file ready to push. Receives a private staging folder.
Prepare = Callable[[Path], Path]


@dataclass(frozen=True)
class TransferItem:
    """One file to put on the destination phone.

    ``item_id`` must be stable between runs: the resume journal is keyed on it.
    """

    item_id: str
    category: Category
    label: str  # Shown to the user, e.g. "IMG_0001.HEIC".
    dest_dir: str  # e.g. "/sdcard/DCIM/FromiPhone"
    dest_name: str  # e.g. "IMG_0001.jpg"
    estimated_bytes: int
    prepare: Prepare = field(compare=False, repr=False)
    note: str | None = None  # e.g. "Converted from HEIC"

    @property
    def dest_path(self) -> str:
        return f"{self.dest_dir.rstrip('/')}/{self.dest_name}"


class ItemStatus(Enum):
    COPIED = "copied"
    SKIPPED = "skipped"
    FAILED = "failed"


@dataclass(frozen=True)
class ItemResult:
    item_id: str
    label: str
    category: Category
    status: ItemStatus
    reason: str = ""
    dest_path: str | None = None
    bytes: int = 0


@dataclass
class TransferReport:
    results: list[ItemResult] = field(default_factory=list)
    interrupted: bool = False
    cancelled: bool = False

    def add(self, result: ItemResult) -> None:
        self.results.append(result)

    def by_status(self, status: ItemStatus) -> list[ItemResult]:
        return [r for r in self.results if r.status is status]

    @property
    def copied(self) -> list[ItemResult]:
        return self.by_status(ItemStatus.COPIED)

    @property
    def skipped(self) -> list[ItemResult]:
        return self.by_status(ItemStatus.SKIPPED)

    @property
    def failed(self) -> list[ItemResult]:
        return self.by_status(ItemStatus.FAILED)

    @property
    def bytes_copied(self) -> int:
        return sum(r.bytes for r in self.copied)

    @property
    def complete(self) -> bool:
        return not (self.interrupted or self.cancelled)


@dataclass(frozen=True)
class Progress:
    done_items: int
    total_items: int
    done_bytes: int
    total_bytes: int
    current: str  # Label of the item being worked on.

    @property
    def fraction(self) -> float:
        if self.total_bytes > 0:
            return min(1.0, self.done_bytes / self.total_bytes)
        return 0.0 if not self.total_items else self.done_items / self.total_items
