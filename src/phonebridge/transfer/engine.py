"""Copies prepared items to the destination phone, verifies each one, and can resume.

Rules this engine enforces:

* **Never overwrite.** If a file with the same name exists on the phone, it is skipped when
  it's the same size (already copied) or the new file gets a fresh name like
  ``IMG_0001 (2).jpg``. The one exception is a file the journal shows *we* started writing
  and never finished: that partial copy is ours and is written again.
* **Verify every file**: size always, SHA-256 too when the phone can compute it.
* **Resume**: every step is journaled; items already done are not copied again.
* **Stop safely**: cancelling or a disconnect stops between files and keeps the journal.
"""

from __future__ import annotations

import hashlib
import logging
import shutil
import threading
from collections.abc import Callable
from pathlib import Path

from phonebridge.transfer.journal import Journal, JournalEntry
from phonebridge.transfer.models import (
    ItemResult,
    ItemStatus,
    Progress,
    TransferItem,
    TransferReport,
)
from phonebridge.transfer.target import DeviceDisconnected, StorageFull, TransferTarget

log = logging.getLogger(__name__)

SPACE_MARGIN_BYTES = 200 * 1024 * 1024  # Leave the phone some breathing room.
HASH_LIMIT_BYTES = 2 * 1024**3  # Hash files up to 2 GB; larger ones are size-checked.


class TransferInterrupted(Exception):
    def __init__(self, report: TransferReport, reason: str):
        super().__init__(reason)
        self.report = report


class NotEnoughSpace(Exception):
    def __init__(self, needed: int, free: int):
        super().__init__(f"Need {needed} bytes, {free} free")
        self.needed = needed
        self.free = free


def unique_name(name: str, taken: set[str]) -> str:
    if name not in taken:
        return name
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    n = 2
    while True:
        candidate = f"{stem} ({n}).{ext}" if dot else f"{stem} ({n})"
        if candidate not in taken:
            return candidate
        n += 1


def _same_file_on_phone(name: str, size: int, existing: dict[str, int]) -> str | None:
    """A file already on the phone that is this one: same name (or our "name (n)" variant
    of it, from an earlier run that found a different file under the plain name) and the
    same size."""
    if existing.get(name) == size:
        return name
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    prefix, suffix = f"{stem} (", f").{ext}" if dot else ")"
    for other, other_size in existing.items():
        if other_size == size and other.startswith(prefix) and other.endswith(suffix):
            if other[len(prefix):-len(suffix)].isdigit():
                return other
    return None


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


class TransferEngine:
    def __init__(self, target: TransferTarget, journal: Journal, staging_dir: Path,
                 verify_hash: bool = True):
        self.target = target
        self.journal = journal
        self.staging_dir = staging_dir
        self.verify_hash = verify_hash
        self._listing: dict[str, dict[str, int]] = {}

    # Planning -----------------------------------------------------------------------------

    def remaining(self, items: list[TransferItem]) -> list[TransferItem]:
        """Items not yet finished in an earlier run."""
        done = {"done", "skipped"}
        return [i for i in items if (e := self.journal.get(i.item_id)) is None or e.state not in done]

    def check_space(self, items: list[TransferItem]) -> None:
        needed = sum(i.estimated_bytes for i in self.remaining(items))
        free = self.target.free_bytes()
        if free is not None and needed + SPACE_MARGIN_BYTES > free:
            raise NotEnoughSpace(needed + SPACE_MARGIN_BYTES, free)

    # Running ------------------------------------------------------------------------------

    def run(
        self,
        items: list[TransferItem],
        progress: Callable[[Progress], None] = lambda _p: None,
        cancel: threading.Event | None = None,
    ) -> TransferReport:
        report = TransferReport()
        cancel = cancel or threading.Event()
        total_bytes = sum(i.estimated_bytes for i in items)
        done_bytes = 0
        pushed_media: list[str] = []
        self.staging_dir.mkdir(parents=True, exist_ok=True)

        for index, item in enumerate(items):
            if cancel.is_set():
                report.cancelled = True
                log.info("Transfer cancelled by the user after %d items", index)
                break
            progress(Progress(index, len(items), done_bytes, total_bytes, item.label))
            try:
                result = self._transfer_one(item)
            except DeviceDisconnected as exc:
                report.interrupted = True
                log.warning("Phone disconnected during %s: %s", item.label, exc)
                raise TransferInterrupted(report, str(exc)) from exc
            except StorageFull as exc:
                report.interrupted = True
                log.warning("Phone storage full during %s", item.label)
                raise TransferInterrupted(report, "storage full") from exc
            report.add(result)
            if result.status is ItemStatus.COPIED and result.dest_path:
                pushed_media.append(result.dest_path)
            done_bytes += item.estimated_bytes
        progress(Progress(len(report.results), len(items), done_bytes, total_bytes, ""))

        if pushed_media:
            self.target.refresh_media(pushed_media)
        shutil.rmtree(self.staging_dir, ignore_errors=True)
        log.info(
            "Transfer finished: %d copied, %d skipped, %d failed%s",
            len(report.copied), len(report.skipped), len(report.failed),
            " (cancelled)" if report.cancelled else "",
        )
        return report

    def _existing(self, remote_dir: str) -> dict[str, int]:
        if remote_dir not in self._listing:
            self.target.make_dirs(remote_dir)
            self._listing[remote_dir] = self.target.list_files(remote_dir)
        return self._listing[remote_dir]

    def _result(self, item: TransferItem, status: ItemStatus, reason: str = "",
                dest: str | None = None, size: int = 0) -> ItemResult:
        return ItemResult(item.item_id, item.label, item.category, status, reason, dest, size)

    def _transfer_one(self, item: TransferItem) -> ItemResult:
        previous = self.journal.get(item.item_id)
        if previous and previous.state in ("done", "skipped"):
            status = ItemStatus.COPIED if previous.state == "done" else ItemStatus.SKIPPED
            return self._result(item, status, previous.reason or "Copied in an earlier run",
                                previous.remote, previous.size or 0)

        try:
            local = item.prepare(self.staging_dir)
        except DeviceDisconnected:
            raise  # The *source* phone was unplugged: stop and let the user resume.
        except Exception as exc:  # noqa: BLE001 - one bad file mustn't stop the rest
            log.warning("Couldn't prepare %s: %s", item.label, exc)
            return self._result(item, ItemStatus.FAILED, f"Couldn't read the original ({exc})")

        try:
            return self._push_verified(item, local, previous)
        finally:
            if local.is_relative_to(self.staging_dir):
                local.unlink(missing_ok=True)

    def _push_verified(self, item: TransferItem, local: Path,
                       previous: JournalEntry | None) -> ItemResult:
        size = local.stat().st_size
        existing = self._existing(item.dest_dir)
        name = item.dest_name
        ours = previous.remote if previous and previous.state == "pushing" else None

        if ours and ours.rsplit("/", 1)[-1] in existing:
            name = ours.rsplit("/", 1)[-1]  # Our own unfinished copy: finish it.
        elif (same := _same_file_on_phone(name, size, existing)) is not None:
            remote_same = f"{item.dest_dir.rstrip('/')}/{same}"
            reason = "Already on the phone"
            self.journal.record(JournalEntry(item.item_id, "skipped", remote_same, size, reason))
            return self._result(item, ItemStatus.SKIPPED, reason, remote_same, size)
        else:
            name = unique_name(name, set(existing))

        remote = f"{item.dest_dir.rstrip('/')}/{name}"
        local_hash = sha256_file(local) if self.verify_hash and size <= HASH_LIMIT_BYTES else None
        self.journal.record(JournalEntry(item.item_id, "pushing", remote, size))

        for attempt in (1, 2):
            self.target.push(local, remote)
            existing[name] = size
            problem = self._verify(remote, size, local_hash)
            if problem is None:
                self.journal.record(JournalEntry(item.item_id, "done", remote, size))
                reason = item.note or ""
                return self._result(item, ItemStatus.COPIED, reason, remote, size)
            log.warning("Verification failed for %s (attempt %d): %s", remote, attempt, problem)
        return self._result(item, ItemStatus.FAILED, f"The copy didn't match the original ({problem})",
                            remote, 0)

    def _verify(self, remote: str, size: int, local_hash: str | None) -> str | None:
        remote_size = self.target.size_of(remote)
        if remote_size != size:
            return f"size {remote_size} instead of {size}"
        if local_hash is not None:
            remote_hash = self.target.sha256(remote)
            if remote_hash is not None and remote_hash != local_hash:
                return "checksum differs"
        return None
