"""The transfer engine's safety rules: never overwrite, verify, resume, stop safely."""

import hashlib
import threading
from pathlib import Path

import pytest

from phonebridge.backup.categories import Category
from phonebridge.transfer.engine import (
    NotEnoughSpace,
    TransferEngine,
    TransferInterrupted,
    _same_file_on_phone,
    unique_name,
)
from phonebridge.transfer.journal import Journal, JournalEntry
from phonebridge.transfer.models import ItemStatus, TransferItem
from phonebridge.transfer.target import DeviceDisconnected, StorageFull

DIR = "/sdcard/DCIM/FromiPhone"


class MemoryTarget:
    """An in-memory phone. Never deletes; records every write."""

    def __init__(self, free=10**12, has_sha=True):
        self.files: dict[str, bytes] = {}
        self.free = free
        self.has_sha = has_sha
        self.pushes: list[str] = []
        self.fail_push_at: int | None = None
        self.fail_with: type[Exception] = DeviceDisconnected
        self.corrupt_next = 0
        self.refreshed: list[str] = []

    def free_bytes(self):
        return self.free

    def make_dirs(self, remote_dir):
        pass

    def list_files(self, remote_dir):
        prefix = remote_dir.rstrip("/") + "/"
        return {p[len(prefix):]: len(d) for p, d in self.files.items()
                if p.startswith(prefix) and "/" not in p[len(prefix):]}

    def size_of(self, path):
        return len(self.files[path]) if path in self.files else None

    def sha256(self, path):
        if not self.has_sha or path not in self.files:
            return None
        return hashlib.sha256(self.files[path]).hexdigest()

    def push(self, local: Path, remote: str):
        if self.fail_push_at is not None and len(self.pushes) >= self.fail_push_at:
            self.files[remote] = local.read_bytes()[:3]  # A partial file is left behind.
            raise self.fail_with("cable pulled")
        self.pushes.append(remote)
        data = local.read_bytes()
        if self.corrupt_next:
            self.corrupt_next -= 1
            data = data[:-1] + bytes([data[-1] ^ 0xFF])  # Same size, different content.
        self.files[remote] = data

    def refresh_media(self, paths):
        self.refreshed.extend(paths)


def item(source: Path, name: str, data: bytes, item_id: str | None = None) -> TransferItem:
    source.mkdir(parents=True, exist_ok=True)
    original = source / f"src-{name}"
    original.write_bytes(data)

    def prepare(staging: Path) -> Path:
        out = staging / f"{item_id or name}.bin"
        out.write_bytes(original.read_bytes())
        return out

    return TransferItem(item_id or f"id:{name}", Category.PHOTOS, name, DIR, name, len(data), prepare)


@pytest.fixture
def setup(tmp_path):
    target = MemoryTarget()
    journal = Journal(tmp_path / "journal.jsonl")
    engine = TransferEngine(target, journal, tmp_path / "staging")
    return target, journal, engine, tmp_path / "src"


def test_copies_and_verifies(setup):
    target, journal, engine, src = setup
    items = [item(src, "a.jpg", b"aaaa"), item(src, "b.jpg", b"bbbbbb")]
    report = engine.run(items)
    assert [r.status for r in report.results] == [ItemStatus.COPIED] * 2
    assert target.files == {f"{DIR}/a.jpg": b"aaaa", f"{DIR}/b.jpg": b"bbbbbb"}
    assert journal.get("id:a.jpg").state == "done"
    assert sorted(target.refreshed) == [f"{DIR}/a.jpg", f"{DIR}/b.jpg"]


def test_never_overwrites_a_different_file(setup):
    target, _journal, engine, src = setup
    target.files[f"{DIR}/a.jpg"] = b"the user's own photo"
    report = engine.run([item(src, "a.jpg", b"new")])
    assert target.files[f"{DIR}/a.jpg"] == b"the user's own photo"
    assert target.files[f"{DIR}/a (2).jpg"] == b"new"
    assert report.copied[0].dest_path == f"{DIR}/a (2).jpg"


def test_same_name_and_size_is_skipped(setup):
    target, journal, engine, src = setup
    target.files[f"{DIR}/a.jpg"] = b"aaaa"
    report = engine.run([item(src, "a.jpg", b"aaaa")])
    assert report.skipped[0].reason == "Already on the phone"
    assert target.pushes == []
    assert journal.get("id:a.jpg").state == "skipped"


def test_numbered_copy_from_an_earlier_run_counts_as_already_there(setup):
    target, _journal, engine, src = setup
    target.files[f"{DIR}/a.jpg"] = b"other!"
    target.files[f"{DIR}/a (2).jpg"] = b"mine"
    report = engine.run([item(src, "a.jpg", b"mine")])
    assert report.skipped and target.pushes == []


def test_verification_failure_retries_once_then_reports(setup):
    target, _journal, engine, src = setup
    target.corrupt_next = 1
    report = engine.run([item(src, "a.jpg", b"aaaa")])
    assert report.copied and len(target.pushes) == 2  # Second attempt matched.
    target.corrupt_next = 2
    report = engine.run([item(src, "b.jpg", b"bbbb")])
    assert report.failed and "didn't match" in report.failed[0].reason


def test_without_sha_size_is_still_checked(tmp_path):
    target = MemoryTarget(has_sha=False)
    engine = TransferEngine(target, Journal(tmp_path / "j"), tmp_path / "st")
    target.corrupt_next = 1
    report = engine.run([item(tmp_path / "src", "a.jpg", b"aaaa")])
    assert report.copied  # Same size; the phone can't hash, so size is what we can check.


def test_disconnect_interrupts_and_resume_finishes_our_partial_file(setup, tmp_path):
    target, journal, engine, src = setup
    items = [item(src, f"{n}.jpg", bytes([n]) * 10) for n in range(5)]
    target.fail_push_at = 2
    with pytest.raises(TransferInterrupted) as err:
        engine.run(items)
    assert err.value.report.interrupted
    assert len(err.value.report.copied) == 2
    assert target.files[f"{DIR}/2.jpg"] == bytes([2]) * 3  # Our partial file.
    assert journal.get("id:2.jpg").state == "pushing"

    target.fail_push_at = None
    resumed = TransferEngine(target, Journal(journal.path), tmp_path / "staging").run(items)
    assert len(resumed.copied) == 5 and not resumed.failed
    assert target.files[f"{DIR}/2.jpg"] == bytes([2]) * 10  # Finished, not "2 (2).jpg".
    assert f"{DIR}/2 (2).jpg" not in target.files
    assert target.pushes.count(f"{DIR}/0.jpg") == 1  # Not copied again.


def test_storage_full_interrupts(setup):
    target, _journal, engine, src = setup
    target.fail_push_at = 0
    target.fail_with = StorageFull
    with pytest.raises(TransferInterrupted, match="storage full"):
        engine.run([item(src, "a.jpg", b"aaaa")])


def test_cancel_stops_between_files(setup):
    _target, _journal, engine, src = setup
    cancel = threading.Event()
    items = [item(src, f"{n}.jpg", b"x" * 5) for n in range(3)]
    seen = []

    def progress(p):
        seen.append(p)
        if p.done_items == 1:
            cancel.set()

    report = engine.run(items, progress, cancel)
    # Stops after the file in hand (never mid-file), so the third is never started.
    assert report.cancelled and len(report.copied) == 2


def test_one_unreadable_file_does_not_stop_the_rest(setup):
    _target, _journal, engine, src = setup

    def broken(_staging):
        raise OSError("bad block")

    bad = TransferItem("id:bad", Category.PHOTOS, "bad.jpg", DIR, "bad.jpg", 1, broken)
    report = engine.run([bad, item(src, "ok.jpg", b"ok")])
    assert report.failed[0].label == "bad.jpg" and "Couldn't read" in report.failed[0].reason
    assert report.copied[0].label == "ok.jpg"


def test_space_check_counts_only_remaining_items(setup):
    target, journal, engine, src = setup
    items = [item(src, "a.jpg", b"a" * 100), item(src, "b.jpg", b"b" * 100)]
    target.free = 10
    with pytest.raises(NotEnoughSpace):
        engine.check_space(items)
    journal.record(JournalEntry("id:a.jpg", "done", f"{DIR}/a.jpg", 100))
    assert [i.item_id for i in engine.remaining(items)] == ["id:b.jpg"]


def test_staging_is_cleaned_up(setup):
    _target, _journal, engine, src = setup
    engine.run([item(src, "a.jpg", b"aaaa")])
    assert not engine.staging_dir.exists()


def test_unique_name():
    assert unique_name("a.jpg", set()) == "a.jpg"
    assert unique_name("a.jpg", {"a.jpg", "a (2).jpg"}) == "a (3).jpg"
    assert unique_name("README", {"README"}) == "README (2)"


def test_same_file_on_phone_only_matches_numbered_variants():
    assert _same_file_on_phone("a.jpg", 4, {"a (12).jpg": 4}) == "a (12).jpg"
    assert _same_file_on_phone("a.jpg", 4, {"a (x).jpg": 4}) is None
    assert _same_file_on_phone("a.jpg", 4, {"ab (2).jpg": 4}) is None
    assert _same_file_on_phone("a.jpg", 4, {"a (2).jpg": 5}) is None


def test_journal_ignores_a_torn_last_line(tmp_path):
    path = tmp_path / "j.jsonl"
    journal = Journal(path)
    journal.record(JournalEntry("x", "done", "/r", 3))
    with path.open("a") as handle:
        handle.write('{"id": "y", "sta')  # Power cut mid-write.
    reloaded = Journal(path)
    assert reloaded.get("x").state == "done" and reloaded.get("y") is None
