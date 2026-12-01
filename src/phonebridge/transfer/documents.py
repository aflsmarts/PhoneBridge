"""Voice memos, notes and Files-app documents: plain files the Android phone can open.

* **Voice memos** go to ``Recordings/From iPhone`` as .m4a files, named with the title you
  gave them on the iPhone (from ``CloudRecordings.db`` when it's in the backup) and keeping
  the date they were recorded.
* **Notes** go to ``Documents/iPhone Notes/<folder>/`` as one text file per note, keeping
  the date last edited. Note bodies are gzip-compressed protobuf in ``NoteStore.sqlite``;
  only the text is read (drawings and attachments become ``[attachment]``). Locked notes
  can't be read without their password and are listed as skipped, not guessed.
* **Files app documents** saved "On My iPhone" go to ``Documents/From iPhone`` with their
  folders, names and dates.
"""

from __future__ import annotations

import gzip
import logging
import os
import sqlite3
import zlib
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath

from phonebridge.backup.categories import AUDIO_EXTENSIONS, Category
from phonebridge.transfer.models import TransferItem
from phonebridge.transfer.whatsapp_archive import safe_name

log = logging.getLogger(__name__)

APPLE_EPOCH = datetime(2001, 1, 1, tzinfo=timezone.utc)

VOICE_DEST = "/sdcard/Recordings/From iPhone"
NOTES_DEST = "/sdcard/Documents/iPhone Notes"
FILES_DEST = "/sdcard/Documents/From iPhone"

VOICE_GROUP = "AppDomainGroup-group.com.apple.VoiceMemos.shared"
VOICE_LOCATIONS = (("MediaDomain", "Media/Recordings/"), (VOICE_GROUP, "Recordings/"))
NOTES_DB = ("AppDomainGroup-group.com.apple.notes", "NoteStore.sqlite")
FILES_LOCATION = ("AppDomainGroup-group.com.apple.FileProvider.LocalStorage",
                  "File Provider Storage/")


def _when(value: object) -> datetime | None:
    try:
        return APPLE_EPOCH + timedelta(seconds=float(value))
    except (TypeError, ValueError, OverflowError):
        return None


def _copy_item(backup, entry, item_id: str, category: Category, label: str, dest_dir: str,
               dest_name: str) -> TransferItem:
    suffix = PurePosixPath(dest_name).suffix

    def prepare(staging: Path) -> Path:
        out = staging / f"{item_id.replace(':', '_')}{suffix}"
        out.unlink(missing_ok=True)
        return backup.extract(entry, out)  # Keeps the file's date.

    return TransferItem(item_id, category, label, dest_dir, dest_name, entry.size, prepare)


def _unique(name: str, taken: set[str]) -> str:
    stem, suffix = PurePosixPath(name).stem, PurePosixPath(name).suffix
    candidate, n = name, 2
    while candidate.lower() in taken:
        candidate, n = f"{stem} ({n}){suffix}", n + 1
    taken.add(candidate.lower())
    return candidate


# --- Voice memos ------------------------------------------------------------------------


def _voice_titles(backup, work_dir: Path) -> dict[str, str]:
    """Recording file name -> the title shown in Voice Memos (if the database is there)."""
    entry = (backup.manifest.find(VOICE_GROUP, "Recordings/CloudRecordings.db")
             or backup.manifest.find("MediaDomain", "Media/Recordings/CloudRecordings.db"))
    if entry is None:
        return {}
    work_dir.mkdir(parents=True, exist_ok=True)
    db = work_dir / "CloudRecordings.db"
    db.unlink(missing_ok=True)
    try:
        backup.extract(entry, db)
        with closing(sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(ZCLOUDRECORDING)")}
            title_col = next((c for c in ("ZENCRYPTEDTITLE", "ZCUSTOMLABEL", "ZCUSTOMLABELFORSORTING")
                              if c in cols), None)
            if title_col is None or "ZPATH" not in cols:
                return {}
            return {PurePosixPath(str(path)).name: str(title).strip()
                    for path, title in conn.execute(f"SELECT ZPATH, {title_col} FROM ZCLOUDRECORDING")
                    if path and title and str(title).strip()}
    except (OSError, ValueError, sqlite3.DatabaseError) as exc:
        log.info("Voice memo titles unavailable: %s", type(exc).__name__)
        return {}
    finally:
        db.unlink(missing_ok=True)


def build_voice_memo_items(backup, work_dir: Path) -> list[TransferItem]:
    titles = _voice_titles(backup, work_dir)
    seen_ids: set[str] = set()
    taken: set[str] = set()
    items = []
    entries = []
    for domain, prefix in VOICE_LOCATIONS:
        for entry in backup.manifest.files(domain, path_prefix=prefix):
            if PurePosixPath(entry.name).suffix.lower() in AUDIO_EXTENSIONS:
                entries.append(entry)
    entries.sort(key=lambda e: (e.metadata.modified or APPLE_EPOCH, e.name))
    for entry in entries:
        if entry.file_id in seen_ids:
            continue
        seen_ids.add(entry.file_id)
        suffix = PurePosixPath(entry.name).suffix
        title = titles.get(entry.name)
        when = entry.metadata.created or entry.metadata.modified
        if title:
            stamp = f" ({when.astimezone():%Y-%m-%d})" if when else ""
            name = safe_name(title, 80) + stamp + suffix
        else:
            name = safe_name(entry.name, 120)
        items.append(_copy_item(backup, entry, f"voice:{entry.file_id}", Category.VOICE_MEMOS,
                                title or entry.name, VOICE_DEST, _unique(name, taken)))
    return items


# --- Notes ------------------------------------------------------------------------------


@dataclass
class Note:
    title: str
    folder: str
    text: str
    modified: datetime | None
    locked: bool = False


def _varint(data: bytes, i: int) -> tuple[int, int]:
    shift = result = 0
    while True:
        byte = data[i]
        i += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, i
        shift += 7


def _fields(data: bytes):
    """(field number, wire type, value) for each field of a protobuf message."""
    i = 0
    while i < len(data):
        key, i = _varint(data, i)
        number, wire = key >> 3, key & 7
        if wire == 0:
            value, i = _varint(data, i)
        elif wire == 1:
            value, i = data[i:i + 8], i + 8
        elif wire == 2:
            length, i = _varint(data, i)
            value, i = data[i:i + length], i + length
        elif wire == 5:
            value, i = data[i:i + 4], i + 4
        else:
            raise ValueError(f"unsupported wire type {wire}")
        yield number, wire, value


def _field(data: bytes, number: int) -> bytes | None:
    for num, wire, value in _fields(data):
        if num == number and wire == 2:
            return value
    return None


def note_text(blob: bytes) -> str:
    """Text of a note from ``ZICNOTEDATA.ZDATA`` (gzip, then document.note.note_text)."""
    try:
        raw = gzip.decompress(blob)
    except (OSError, EOFError):
        raw = zlib.decompress(blob)
    document = _field(raw, 2)
    note = _field(document, 3) if document else None
    text = _field(note, 2) if note else None
    if text is None:
        raise ValueError("no note text")
    return text.decode("utf-8", errors="replace").replace("￼", "[attachment]")


def read_notes(db_path: Path) -> list[Note]:
    uri = f"{db_path.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"ZICCLOUDSYNCINGOBJECT", "ZICNOTEDATA"} <= tables:
            return []
        cols = {r[1] for r in conn.execute("PRAGMA table_info(ZICCLOUDSYNCINGOBJECT)")}

        def col(*names: str) -> str:
            return next((f"o.{n}" for n in names if n in cols), "NULL")

        folders = {}
        if "ZTITLE2" in cols:
            folders = {pk: str(title) for pk, title in conn.execute(
                "SELECT Z_PK, ZTITLE2 FROM ZICCLOUDSYNCINGOBJECT WHERE ZTITLE2 IS NOT NULL")}
        query = (f"SELECT {col('ZTITLE1', 'ZTITLE')}, {col('ZFOLDER')}, "
                 f"{col('ZMODIFICATIONDATE1', 'ZMODIFICATIONDATE')}, "
                 f"{col('ZISPASSWORDPROTECTED')}, {col('ZMARKEDFORDELETION')}, d.ZDATA "
                 "FROM ZICNOTEDATA d JOIN ZICCLOUDSYNCINGOBJECT o ON o.Z_PK = d.ZNOTE")
        notes = []
        for title, folder, modified, locked, deleted, data in conn.execute(query):
            if deleted:
                continue  # In "Recently Deleted".
            note = Note(str(title or "").strip() or "Untitled note",
                        folders.get(folder, "Notes"), "", _when(modified), bool(locked))
            if not note.locked and data:
                try:
                    note.text = note_text(bytes(data))
                except (ValueError, IndexError, zlib.error) as exc:
                    log.info("A note couldn't be read: %s", type(exc).__name__)
                    continue
            notes.append(note)
    log.info("Read %d notes (%d locked)", len(notes), sum(n.locked for n in notes))
    return notes


def load_notes(backup, work_dir: Path) -> list[Note]:
    entry = backup.manifest.find(*NOTES_DB)
    if entry is None:
        return []
    work_dir.mkdir(parents=True, exist_ok=True)
    db = work_dir / "NoteStore.sqlite"
    db.unlink(missing_ok=True)
    backup.extract(entry, db)
    try:
        return read_notes(db)
    finally:
        db.unlink(missing_ok=True)


def build_note_items(notes: list[Note]) -> tuple[list[TransferItem], int]:
    """Text files for readable notes; returns the items and how many were locked."""
    items = []
    taken: dict[str, set[str]] = {}
    locked = 0
    for index, note in enumerate(sorted(notes, key=lambda n: (n.folder, n.title))):
        if note.locked:
            locked += 1
            continue
        folder = safe_name(note.folder, 60)
        name = _unique(safe_name(note.title, 80) + ".txt", taken.setdefault(folder, set()))
        body = note.text.replace("\r\n", "\n").replace("\n", "\r\n")
        if not body.endswith("\r\n"):
            body += "\r\n"
        data = body.encode("utf-8")
        stamp = note.modified.timestamp() if note.modified else None

        def prepare(staging: Path, data=data, stamp=stamp, index=index) -> Path:
            out = staging / f"note-{index}.txt"
            out.write_bytes(data)
            if stamp is not None:
                os.utime(out, (stamp, stamp))  # adb push keeps it: the note's edit date.
            return out

        items.append(TransferItem(
            f"note:{folder}/{name}", Category.NOTES, f"Note: {note.title}",
            f"{NOTES_DEST}/{folder}", name, len(data), prepare))
    return items, locked


# --- Files app ----------------------------------------------------------------------------


def build_files_items(backup) -> list[TransferItem]:
    domain, prefix = FILES_LOCATION
    items = []
    for entry in backup.manifest.files(domain, path_prefix=prefix):
        rel = PurePosixPath(entry.relative_path[len(prefix):])
        if any(part.startswith(".") for part in rel.parts):
            continue  # Hidden system files and the Files app's own trash.
        folders = [safe_name(p, 80) for p in rel.parts[:-1]]
        dest_dir = "/".join([FILES_DEST, *folders])
        items.append(_copy_item(backup, entry, f"files:{entry.file_id}", Category.FILES,
                                rel.as_posix(), dest_dir, safe_name(rel.name, 120)))
    return items
