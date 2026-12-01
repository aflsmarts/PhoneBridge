"""Realistic databases for the simulated iPhone's own apps: Messages, Calendar, Notes,
Voice Memos and the Files app.

Each builder returns ``(domain, path, bytes, mtime)`` tuples. They cover the cases real
backups contain and the app has to get right: iOS 16+ messages whose text is only in
``attributedBody``, reactions, group renames, attachments missing from the backup, text
that looks like HTML; repeating events with a moved occurrence, all-day events, alarms,
reminders (not events); locked and deleted notes, duplicate titles, attachments inside
notes; titled and untitled voice memos; hidden files and the Files app's trash.
"""

from __future__ import annotations

import gzip
import io
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path

APPLE_EPOCH = datetime(2001, 1, 1, tzinfo=timezone.utc)

# Messages.
MESSAGES_SECRET = "the door code is 7731"  # Only in attributedBody; must never reach a log.
MESSAGES_HTML = '<img src=x onerror="alert(1)"> fish & chips'
UNKNOWN_NUMBER = "+15555550123"
GROUP_NAME = "Weekend plans"
ATTACH_DIR = "Library/SMS/Attachments"

# Calendar.
WEEKLY_EVENT = "Yoga class"
MOVED_EVENT_DAY = "20240117"  # The one yoga class that was moved by an hour.
ALL_DAY_EVENT = "Lisbon trip"

# Notes.
LOCKED_NOTE = "Bank details"
DELETED_NOTE = "Old draft"
NOTES_FOLDER = "Home"

# Voice memos.
VOICE_GROUP = "AppDomainGroup-group.com.apple.VoiceMemos.shared"
TITLED_MEMO = "Band practice"

# Files app.
FILES_DOMAIN = "AppDomainGroup-group.com.apple.FileProvider.LocalStorage"
FILES_ROOT = "File Provider Storage"


def _apple(text: str) -> float:
    when = datetime.fromisoformat(text).replace(tzinfo=timezone.utc)
    return (when - APPLE_EPOCH).total_seconds()


def _utc(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


def _db_bytes(script, fill) -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "db.sqlite"
        db = sqlite3.connect(path)
        db.executescript(script)
        fill(db)
        db.commit()
        db.close()
        return path.read_bytes()


def _jpeg(color: tuple[int, int, int]) -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (480, 360), color).save(out, "JPEG", quality=85)
    return out.getvalue()


# --- Messages ---------------------------------------------------------------------------


def attributed_body(text: str) -> bytes:
    """An archived NSAttributedString ("typedstream") as iOS 16+ writes it."""
    data = text.encode("utf-8")
    if len(data) < 0x80:
        length = bytes([len(data)])
    elif len(data) < 0x10000:
        length = b"\x81" + len(data).to_bytes(2, "little")
    else:
        length = b"\x82" + len(data).to_bytes(4, "little")
    return (b"\x04\x0bstreamtyped\x81\xe8\x03\x84\x01@\x84\x84\x84\x12NSAttributedString\x00"
            b"\x84\x84\x08NSObject\x00\x85\x92\x84\x84\x84\x08NSString\x01\x94\x84\x01+"
            + length + data + b"\x86\x84\x02iI\x01\x05\x92\x84\x84\x84\x0cNSDictionary\x00")


def _sms_db() -> tuple[bytes, dict[str, bytes]]:
    attachments = {
        f"{ATTACH_DIR}/0a/10/AAAA-1111/IMG_4021.jpeg": _jpeg((240, 170, 60)),
        f"{ATTACH_DIR}/0b/11/BBBB-2222/Audio Message.caf": b"caff" + b"\x00" * 2500,
        f"{ATTACH_DIR}/0c/12/CCCC-3333/IMG_4100.jpeg": _jpeg((70, 140, 90)),
    }
    script = """
        CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT, service TEXT);
        CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, chat_identifier TEXT, display_name TEXT,
            style INTEGER, service_name TEXT);
        CREATE TABLE chat_handle_join (chat_id INTEGER, handle_id INTEGER);
        CREATE TABLE message (ROWID INTEGER PRIMARY KEY, guid TEXT, text TEXT,
            attributedBody BLOB, handle_id INTEGER, date INTEGER, is_from_me INTEGER,
            associated_message_type INTEGER, item_type INTEGER, group_title TEXT,
            service TEXT, cache_has_attachments INTEGER);
        CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER, message_date INTEGER);
        CREATE TABLE attachment (ROWID INTEGER PRIMARY KEY, guid TEXT, filename TEXT,
            mime_type TEXT, transfer_name TEXT, total_bytes INTEGER);
        CREATE TABLE message_attachment_join (message_id INTEGER, attachment_id INTEGER);
    """

    def fill(db: sqlite3.Connection) -> None:
        db.executemany("INSERT INTO handle VALUES (?,?,?)", [
            (1, "+447700900001", "iMessage"),       # Amara (in contacts)
            (2, "person4@example.com", "iMessage"),  # Priya (in contacts, by email)
            (3, UNKNOWN_NUMBER, "SMS"),              # Not in contacts
        ])
        db.executemany("INSERT INTO chat VALUES (?,?,?,?,?)", [
            (1, "+447700900001", "", 45, "iMessage"),
            (2, "chat123456789", GROUP_NAME, 43, "iMessage"),
            (3, UNKNOWN_NUMBER, None, 45, "SMS"),
            (4, "+447700900077", None, 45, "SMS"),  # Empty thread: must not appear.
        ])
        db.executemany("INSERT INTO chat_handle_join VALUES (?,?)",
                       [(1, 1), (2, 1), (2, 2), (3, 3)])
        ns = 1_000_000_000
        messages = [
            # rowid, chat, text, body, handle, date, from_me, assoc, item_type, group_title
            (1, 1, "Are we still on for Saturday?", None, 1, "2024-03-01T09:00:00", 0, 0, 0, None),
            (2, 1, "Yes! 10am at the café ☕", None, 1, "2024-03-01T09:02:00", 1, 0, 0, None),
            (3, 1, None, attributed_body(f"Great, {MESSAGES_SECRET}"), 1, "2024-03-01T09:05:00", 0, 0, 0, None),
            (4, 1, None, None, 1, "2024-03-01T09:06:00", 1, 2000, 0, None),  # Loved
            (5, 1, "￼", None, 1, "2024-03-02T10:30:00", 0, 0, 0, None),  # Photo only
            (6, 1, "￼Listen to this", None, 1, "2024-03-02T10:31:00", 1, 0, 0, None),
            (7, 1, None, None, 1, "2024-03-02T10:32:00", 0, 3000, 0, None),  # Reaction removed
            (8, 2, None, None, 0, "2024-04-05T18:00:00", 1, 0, 2, GROUP_NAME),  # Renamed
            (9, 2, "Who's bringing the tent?", None, 2, "2024-04-05T18:01:00", 0, 0, 0, None),
            (10, 2, "Me ⛺", None, 1, "2024-04-05T18:03:00", 0, 0, 0, None),
            (11, 2, "￼", None, 2, "2024-04-05T18:04:00", 0, 0, 0, None),  # Missing file
            (12, 2, "￼The campsite", None, 0, "2024-04-06T08:00:00", 1, 0, 0, None),
            (13, 3, "Your parcel is waiting. Reply STOP to opt out", None, 3, "2024-05-10T12:00:00", 0, 0, 0, None),
            (14, 3, MESSAGES_HTML, None, 3, "2024-05-10T12:01:00", 0, 0, 0, None),
            (15, 3, "שלום, מה שלומך?", None, 3, "2024-05-10T12:02:00", 1, 0, 0, None),
        ]
        for rowid, chat, text, body, handle, when, me, assoc, item, title in messages:
            date = int(_apple(when)) * ns
            db.execute("INSERT INTO message VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                       (rowid, f"guid-{rowid}", text, body, handle, date, me, assoc, item, title,
                        "iMessage" if chat != 3 else "SMS", 0))
            db.execute("INSERT INTO chat_message_join VALUES (?,?,?)", (chat, rowid, date))
        files = [
            (1, 5, "0a/10/AAAA-1111/IMG_4021.jpeg", "image/jpeg", "IMG_4021.jpeg"),
            (2, 6, "0b/11/BBBB-2222/Audio Message.caf", "audio/x-caf", "Audio Message.caf"),
            (3, 11, "0d/13/DDDD-4444/IMG_9999.heic", "image/heic", "IMG_9999.heic"),  # Not backed up
            (4, 12, "0c/12/CCCC-3333/IMG_4100.jpeg", "image/jpeg", "IMG_4100.jpeg"),
        ]
        for rowid, message, rel, mime, name in files:
            db.execute("INSERT INTO attachment VALUES (?,?,?,?,?,?)",
                       (rowid, f"att-{rowid}", f"~/{ATTACH_DIR}/{rel}", mime, name, 123_456))
            db.execute("INSERT INTO message_attachment_join VALUES (?,?)", (message, rowid))

    return _db_bytes(script, fill), attachments


# --- Calendar ---------------------------------------------------------------------------


def _calendar_db() -> bytes:
    script = """
        CREATE TABLE Calendar (ROWID INTEGER PRIMARY KEY, title TEXT);
        CREATE TABLE Location (ROWID INTEGER PRIMARY KEY, title TEXT, address TEXT);
        CREATE TABLE CalendarItem (ROWID INTEGER PRIMARY KEY, summary TEXT, start_date REAL,
            end_date REAL, all_day INTEGER, calendar_id INTEGER, location_id INTEGER,
            description TEXT, url TEXT, UUID TEXT, unique_identifier TEXT,
            orig_item_id INTEGER, orig_date REAL, hidden INTEGER, entity_type INTEGER);
        CREATE TABLE Recurrence (ROWID INTEGER PRIMARY KEY, owner_id INTEGER,
            frequency INTEGER, interval INTEGER, count INTEGER, end_date REAL);
        CREATE TABLE Alarm (ROWID INTEGER PRIMARY KEY, calendaritem_owner_id INTEGER,
            trigger_interval REAL);
    """

    def fill(db: sqlite3.Connection) -> None:
        db.executemany("INSERT INTO Calendar VALUES (?,?)", [(1, "Home"), (2, "Work")])
        db.execute("INSERT INTO Location VALUES (1, 'Studio 4', '12 Park Lane, Manchester')")
        items = [
            # rowid, summary, start, end, all_day, cal, loc, desc, url, uuid, orig, orig_date, hidden, type
            (1, "Dentist", "2024-02-12T09:30:00", "2024-02-12T10:00:00", 0, 1, None,
             "Bring the referral letter; ask about the crown", None, "uuid-dentist", None, None, 0, 2),
            (2, WEEKLY_EVENT, "2024-01-03T18:00:00", "2024-01-03T19:00:00", 0, 1, 1, None,
             None, "uuid-yoga", None, None, 0, 2),
            (3, WEEKLY_EVENT, "2024-01-17T19:00:00", "2024-01-17T20:00:00", 0, 1, 1,
             "Moved an hour later this week", None, "uuid-yoga-moved", 2,
             "2024-01-17T18:00:00", 0, 2),
            (4, ALL_DAY_EVENT, "2024-05-20T00:00:00", "2024-05-22T23:59:59", 1, 1, None, None,
             None, "uuid-lisbon", None, None, 0, 2),
            (5, "Quarterly review", "2024-03-28T14:00:00", "2024-03-28T15:30:00", 0, 2, None,
             None, "https://example.com/meeting", "uuid-review", None, None, 0, 2),
            (6, "Buy milk", "2024-02-01T08:00:00", None, 0, 1, None, None, None,
             "uuid-reminder", None, None, 0, 3),  # A reminder, not an event.
            (7, "Hidden placeholder", "2024-02-01T08:00:00", None, 0, 1, None, None, None,
             "uuid-hidden", None, None, 1, 2),
            (8, "Mum's birthday", "2024-07-09T00:00:00", "2024-07-09T00:00:00", 1, 1, None,
             None, None, "uuid-bday", None, None, 0, 2),
        ]
        for (rowid, summary, start, end, all_day, cal, loc, desc, url, uuid, orig, orig_date,
             hidden, etype) in items:
            db.execute("INSERT INTO CalendarItem VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (rowid, summary, _apple(start), _apple(end) if end else None, all_day,
                        cal, loc, desc, url, uuid, uuid, orig,
                        _apple(orig_date) if orig_date else None, hidden, etype))
        db.executemany("INSERT INTO Recurrence VALUES (?,?,?,?,?,?)", [
            (1, 2, 2, 1, 10, None),                             # Weekly yoga, 10 times
            (2, 8, 4, 1, 0, None),                              # Yearly birthday
        ])
        db.executemany("INSERT INTO Alarm VALUES (?,?,?)", [
            (1, 1, -3600.0),  # 1 hour before
            (2, 2, -900.0),   # 15 minutes before
            (3, 8, -86400.0),
        ])

    return _db_bytes(script, fill)


# --- Notes ------------------------------------------------------------------------------


def _varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _len_field(number: int, payload: bytes) -> bytes:
    return _varint(number << 3 | 2) + _varint(len(payload)) + payload


def note_blob(text: str) -> bytes:
    """gzip(NoteStoreProto{ 2: Document{ 2: version, 3: Note{ 2: text, 5: runs } } })."""
    note = _len_field(2, text.encode("utf-8")) + _len_field(5, b"\x08\x01\x10\x05")
    document = _varint(2 << 3 | 0) + _varint(1) + _len_field(3, note)
    return gzip.compress(_varint(1 << 3 | 0) + _varint(0) + _len_field(2, document), mtime=0)


def _notes_db() -> bytes:
    script = """
        CREATE TABLE ZICCLOUDSYNCINGOBJECT (Z_PK INTEGER PRIMARY KEY, ZTITLE1 TEXT,
            ZTITLE2 TEXT, ZFOLDER INTEGER, ZMODIFICATIONDATE1 REAL,
            ZISPASSWORDPROTECTED INTEGER, ZMARKEDFORDELETION INTEGER);
        CREATE TABLE ZICNOTEDATA (Z_PK INTEGER PRIMARY KEY, ZNOTE INTEGER, ZDATA BLOB);
    """

    def fill(db: sqlite3.Connection) -> None:
        db.executemany("INSERT INTO ZICCLOUDSYNCINGOBJECT (Z_PK, ZTITLE2) VALUES (?,?)",
                       [(1, "Notes"), (2, NOTES_FOLDER)])
        notes = [
            # pk, title, folder, modified, locked, deleted, text
            (10, "Shopping list", 1, "2024-06-01T12:00:00", 0, 0,
             "Shopping list\nEggs\nOat milk\nBread"),
            (11, "Shopping list", 1, "2024-06-08T12:00:00", 0, 0,
             "Shopping list\nTomatoes\nBasil"),
            (12, "Paint colours: hall/stairs", 2, "2024-04-20T16:45:00", 0, 0,
             "Paint colours: hall/stairs\nFarrow & Ball \"Skimming Stone\"\n￼\nTwo coats"),
            (13, LOCKED_NOTE, 1, "2024-01-01T00:00:00", 1, 0, None),
            (14, DELETED_NOTE, 1, "2023-12-01T00:00:00", 0, 1, "Thrown away"),
            (15, "Ideas", 2, "2024-07-01T07:00:00", 0, 0, "Ideas\n• Café on the corner 🙂\n• 日本語"),
        ]
        for pk, title, folder, modified, locked, deleted, text in notes:
            db.execute("INSERT INTO ZICCLOUDSYNCINGOBJECT (Z_PK, ZTITLE1, ZFOLDER, "
                       "ZMODIFICATIONDATE1, ZISPASSWORDPROTECTED, ZMARKEDFORDELETION) "
                       "VALUES (?,?,?,?,?,?)", (pk, title, folder, _apple(modified), locked, deleted))
            blob = note_blob(text) if text is not None else b"\x00encrypted\x00" * 8
            db.execute("INSERT INTO ZICNOTEDATA VALUES (?,?,?)", (pk + 100, pk, blob))

    return _db_bytes(script, fill)


# --- Voice memos ------------------------------------------------------------------------


def _voice_db() -> bytes:
    script = "CREATE TABLE ZCLOUDRECORDING (Z_PK INTEGER PRIMARY KEY, ZPATH TEXT, ZCUSTOMLABEL TEXT);"

    def fill(db: sqlite3.Connection) -> None:
        db.executemany("INSERT INTO ZCLOUDRECORDING VALUES (?,?,?)", [
            (1, "/var/mobile/Media/Recordings/20240301 190000-AB12.m4a", TITLED_MEMO),
            (2, "20240402 083000-CD34.m4a", "Lecture: week 1 / intro?"),
            (3, "20240505 120000-EF56.m4a", ""),  # No title: keeps the file name.
        ])

    return _db_bytes(script, fill)


# --- All together -----------------------------------------------------------------------


def apple_app_files() -> list[tuple[str, str, bytes, datetime]]:
    sms, attachments = _sms_db()
    files = [("HomeDomain", "Library/SMS/sms.db", sms, _utc("2025-01-10T10:00:00"))]
    files += [("MediaDomain", path, data, _utc("2024-03-02T10:30:00"))
              for path, data in attachments.items()]
    files.append(("HomeDomain", "Library/Calendar/Calendar.sqlitedb", _calendar_db(),
                  _utc("2025-01-10T10:00:00")))
    files.append(("AppDomainGroup-group.com.apple.notes", "NoteStore.sqlite", _notes_db(),
                  _utc("2025-01-10T10:00:00")))
    files += [
        (VOICE_GROUP, "Recordings/CloudRecordings.db", _voice_db(), _utc("2025-01-10T10:00:00")),
        (VOICE_GROUP, "Recordings/20240301 190000-AB12.m4a", b"\x00\x00\x00\x20ftypM4A " + b"a" * 4000,
         _utc("2024-03-01T19:00:00")),
        (VOICE_GROUP, "Recordings/20240402 083000-CD34.m4a", b"\x00\x00\x00\x20ftypM4A " + b"b" * 6000,
         _utc("2024-04-02T08:30:00")),
        (VOICE_GROUP, "Recordings/20240505 120000-EF56.m4a", b"\x00\x00\x00\x20ftypM4A " + b"c" * 2000,
         _utc("2024-05-05T12:00:00")),
    ]
    files += [
        (FILES_DOMAIN, f"{FILES_ROOT}/Tax/2024 return.pdf", b"%PDF-1.7\n" + b"t" * 5000,
         _utc("2024-04-30T17:00:00")),
        (FILES_DOMAIN, f"{FILES_ROOT}/Tax/receipts/train.pdf", b"%PDF-1.7\n" + b"r" * 1500,
         _utc("2024-02-11T09:00:00")),
        (FILES_DOMAIN, f"{FILES_ROOT}/packing list.txt", "Passport\r\nCharger\r\n".encode(),
         _utc("2024-05-01T20:00:00")),
        (FILES_DOMAIN, f"{FILES_ROOT}/.DS_Store", b"\x00" * 64, _utc("2024-05-01T20:00:00")),
        (FILES_DOMAIN, f"{FILES_ROOT}/.Trash/old.pdf", b"%PDF-1.7\n" + b"o" * 900,
         _utc("2023-01-01T00:00:00")),
    ]
    return files
