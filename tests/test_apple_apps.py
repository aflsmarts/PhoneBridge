"""Messages, calendar, notes, voice memos and Files app documents, read from realistic
simulated iPhone databases."""

import logging
from datetime import datetime, timezone

import pytest

from phonebridge.backup.categories import Category
from phonebridge.simulator import apple_apps
from phonebridge.simulator.iphone import sample_library, simulated_open, write_backup
from phonebridge.transfer.calendar import Event, read_events, to_ics
from phonebridge.transfer.documents import (
    build_files_items,
    build_note_items,
    build_voice_memo_items,
    note_text,
    read_notes,
)
from phonebridge.transfer.messages import NameBook, read_message_chats, text_from_attributed_body
from phonebridge.transfer.whatsapp import Kind


@pytest.fixture(scope="module")
def backup(tmp_path_factory):
    folder = tmp_path_factory.mktemp("backup")
    write_backup(folder / "b", sample_library(), encrypted=False)
    opened = simulated_open(folder / "b", None)
    yield opened.backup
    opened.close()


def _db(tmp_path, data: bytes, name="db.sqlite"):
    path = tmp_path / name
    path.write_bytes(data)
    return path


# --- Messages ---------------------------------------------------------------------------


def test_attributed_body_round_trip_including_long_text():
    assert text_from_attributed_body(apple_apps.attributed_body("hi ☕")) == "hi ☕"
    long = "x" * 300
    assert text_from_attributed_body(apple_apps.attributed_body(long)) == long
    assert text_from_attributed_body(b"") == ""
    assert text_from_attributed_body(b"garbage without the class name") == ""


def test_namebook_matches_on_last_digits_and_email():
    class C:
        def __init__(self, name, phones=(), emails=()):
            self.display_name, self.phones, self.emails = name, phones, emails

    book = NameBook([C("Amara", [("mobile", "+44 7700 900001")]),
                     C("Priya", emails=[("work", "Person4@Example.com")])])
    assert book.name_for("07700900001") == "Amara"
    assert book.name_for("person4@example.com") == "Priya"
    assert book.name_for("+15555550123") == "+15555550123"


def test_read_message_chats(tmp_path):
    sms, attachments = apple_apps._sms_db()
    found = {path: type("E", (), {"size": len(data)})() for path, data in attachments.items()}

    class C:
        def __init__(self, name, phones=(), emails=()):
            self.display_name, self.phones, self.emails = name, phones, emails

    names = NameBook([C("Amara Okafor", [("m", "+44 7700 900001")]),
                      C("Priya Raman", emails=[("w", "person4@example.com")])])
    chats = {c.name: c for c in read_message_chats(_db(tmp_path, sms), found.get, names)}
    assert set(chats) == {"Amara Okafor", apple_apps.GROUP_NAME, apple_apps.UNKNOWN_NUMBER}

    amara = chats["Amara Okafor"]
    texts = [m.text for m in amara.messages]
    assert f"Great, {apple_apps.MESSAGES_SECRET}" in texts  # iOS 16+ attributedBody only.
    assert "Amara Okafor loved a message" not in texts and "You loved a message" in texts
    assert [m.kind for m in amara.messages if m.media] == [Kind.IMAGE, Kind.AUDIO]
    audio = next(m for m in amara.messages if m.kind is Kind.AUDIO)
    assert audio.text == "Listen to this" and audio.media.entry is not None
    assert not any("￼" in t for t in texts)

    group = chats[apple_apps.GROUP_NAME]
    assert group.is_group
    assert group.messages[0].kind is Kind.EVENT and apple_apps.GROUP_NAME in group.messages[0].text
    senders = {m.sender for m in group.messages if not m.from_me}
    assert senders == {"Amara Okafor", "Priya Raman"}
    missing = [m.media for m in group.messages if m.media and m.media.entry is None]
    assert len(missing) == 1 and missing[0].title == "IMG_9999.heic"

    unknown = chats[apple_apps.UNKNOWN_NUMBER]
    assert apple_apps.MESSAGES_HTML in [m.text for m in unknown.messages]


def test_message_dates_in_seconds_and_nanoseconds():
    from phonebridge.transfer.messages import _when

    assert _when(0) is None
    seconds = _when(700_000_000)
    assert _when(700_000_000 * 10**9) == seconds
    assert seconds.year == 2023


def test_message_contents_never_logged(backup, tmp_path, caplog):
    from phonebridge.transfer.messages import load_message_chats

    caplog.set_level(logging.DEBUG)
    chats = load_message_chats(backup, tmp_path, [])
    assert chats
    assert apple_apps.MESSAGES_SECRET not in caplog.text
    assert not (tmp_path / "sms.db").exists()  # The extracted copy is deleted.


# --- Calendar ---------------------------------------------------------------------------


def test_read_events_skips_reminders_and_hidden(tmp_path):
    events = read_events(_db(tmp_path, apple_apps._calendar_db()))
    names = [e.summary for e in events]
    assert "Buy milk" not in names and "Hidden placeholder" not in names
    assert names.count(apple_apps.WEEKLY_EVENT) == 2
    moved = next(e for e in events if e.recurrence_id is not None)
    series = next(e for e in events if e.rrule)
    assert moved.uid == series.uid  # The moved class overrides the series.
    assert series.rrule == "FREQ=WEEKLY;COUNT=10" and series.alarms_minutes == [15]
    assert series.location == "Studio 4, 12 Park Lane, Manchester"


def test_ics_output(tmp_path):
    events = read_events(_db(tmp_path, apple_apps._calendar_db()))
    stamp = datetime(2025, 1, 10, tzinfo=timezone.utc)
    ics = to_ics(events, stamp)
    assert ics == to_ics(events, stamp)  # Deterministic: reruns find the same file.
    assert ics.startswith("BEGIN:VCALENDAR\r\n") and ics.endswith("END:VCALENDAR\r\n")
    assert "\n" not in ics.replace("\r\n", "")
    assert f"RECURRENCE-ID:{apple_apps.MOVED_EVENT_DAY}T180000Z" in ics
    # Lisbon: 20-22 May inclusive -> exclusive end on the 23rd.
    assert "DTSTART;VALUE=DATE:20240520\r\nDTEND;VALUE=DATE:20240523" in ics
    # A one-day all-day event ends the next day.
    assert "DTSTART;VALUE=DATE:20240709\r\nDTEND;VALUE=DATE:20240710" in ics
    assert "Bring the referral letter\\; ask about the crown" in ics
    assert all(len(line.encode()) <= 75 for line in ics.split("\r\n"))


def test_ics_folds_long_lines_and_escapes():
    when = datetime(2024, 1, 1, 9, tzinfo=timezone.utc)
    ics = to_ics([Event("u1", "Café, " + "é" * 100, when, None, False)], when)
    assert "SUMMARY:Café\\, " in ics
    assert all(len(line.encode()) <= 75 for line in ics.split("\r\n"))


# --- Notes ------------------------------------------------------------------------------


def test_note_text_from_protobuf():
    assert note_text(apple_apps.note_blob("Hello\n￼ world")) == "Hello\n[attachment] world"
    with pytest.raises(ValueError):
        note_text(apple_apps.gzip.compress(b"\x08\x01"))


def test_read_notes_and_build_items(tmp_path):
    notes = read_notes(_db(tmp_path, apple_apps._notes_db()))
    titles = sorted(n.title for n in notes)
    assert apple_apps.DELETED_NOTE not in titles
    assert apple_apps.LOCKED_NOTE in titles
    items, locked = build_note_items(notes)
    assert locked == 1
    names = sorted(f"{i.dest_dir}/{i.dest_name}" for i in items)
    assert names == [
        "/sdcard/Documents/iPhone Notes/Home/Ideas.txt",
        "/sdcard/Documents/iPhone Notes/Home/Paint colours hall stairs.txt",
        "/sdcard/Documents/iPhone Notes/Notes/Shopping list (2).txt",
        "/sdcard/Documents/iPhone Notes/Notes/Shopping list.txt",
    ]
    paint = next(i for i in items if "Paint" in i.dest_name)
    out = paint.prepare(tmp_path)
    data = out.read_bytes()
    assert data.endswith(b"\r\n") and b"[attachment]" in data
    assert datetime.fromtimestamp(out.stat().st_mtime, timezone.utc) == datetime(
        2024, 4, 20, 16, 45, tzinfo=timezone.utc)


def test_unreadable_notes_database_is_empty(tmp_path):
    assert read_notes(_db(tmp_path, b"")) == []


# --- Voice memos and Files --------------------------------------------------------------


def test_voice_memo_items_use_titles(backup, tmp_path):
    items = build_voice_memo_items(backup, tmp_path)
    names = sorted(i.dest_name for i in items)
    assert names == ["20240101 101010.m4a", "20240505 120000-EF56.m4a",
                     "Band practice (2024-03-01).m4a", "Lecture week 1 intro (2024-04-02).m4a"]
    assert {i.category for i in items} == {Category.VOICE_MEMOS}
    assert not (tmp_path / "CloudRecordings.db").exists()


def test_files_items_skip_hidden(backup):
    items = build_files_items(backup)
    paths = sorted(f"{i.dest_dir}/{i.dest_name}" for i in items)
    assert paths == ["/sdcard/Documents/From iPhone/Tax/2024 return.pdf",
                     "/sdcard/Documents/From iPhone/Tax/receipts/train.pdf",
                     "/sdcard/Documents/From iPhone/packing list.txt"]


def test_copied_document_keeps_its_date(backup, tmp_path):
    item = next(i for i in build_files_items(backup) if i.dest_name == "train.pdf")
    out = item.prepare(tmp_path)
    assert datetime.fromtimestamp(out.stat().st_mtime, timezone.utc).date().isoformat() == "2024-02-11"
