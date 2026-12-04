"""A realistic WhatsApp ChatStorage.sqlite and its media, for the simulated iPhone.

Covers what real chat histories contain: one-to-one and group chats, photos, a voice note,
a video, a document, a location, a contact card, a deleted message, a group event, a
status update (must not appear), an attachment missing from the backup, text that looks
like HTML (must be shown as text, never run), emoji and right-to-left text, and one long
chat that needs several pages.
"""

from __future__ import annotations

import io
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from phonebridge.backup.categories import WHATSAPP_GROUP

APPLE_EPOCH = datetime(2001, 1, 1, tzinfo=timezone.utc)
LONG_CHAT_MESSAGES = 3200  # More than two pages.
SECRET_TEXT = "my bank PIN is 4921"  # Must never reach a log file.
HTML_TEXT = '<script>alert("x")</script> & <b>not bold</b>'

AMARA = "447700900001@s.whatsapp.net"
JOSE = "34600000000@s.whatsapp.net"
LONG = "447700900099@s.whatsapp.net"
GROUP = "120363000000000001@g.us"


def _ts(text: str) -> float:
    when = datetime.fromisoformat(text).replace(tzinfo=timezone.utc)
    return (when - APPLE_EPOCH).total_seconds()


def _jpeg(color: tuple[int, int, int]) -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (640, 480), color).save(out, "JPEG", quality=85)
    return out.getvalue()


def whatsapp_files(sample_file, mtime) -> list:
    """SampleFile objects for the WhatsApp app group (database plus media)."""
    media = {
        f"Message/Media/{AMARA}/a/1/photo-beach.jpg": _jpeg((30, 140, 220)),
        f"Message/Media/{AMARA}/a/2/voice-0001.opus": b"OggS" + b"\x00" * 3000,
        f"Message/Media/{AMARA}/a/3/menu.pdf": b"%PDF-1.4\n" + b"0" * 2000,
        f"Message/Media/{GROUP}/b/1/IMG-group.jpg": _jpeg((220, 120, 40)),
        f"Message/Media/{GROUP}/b/2/clip.mp4": b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 4000,
        # Same file name in the same chat: both must be kept.
        f"Message/Media/{GROUP}/b/3/IMG-group.jpg": _jpeg((90, 200, 90)),
    }
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "ChatStorage.sqlite"
        db = sqlite3.connect(path)
        db.executescript("""
            CREATE TABLE ZWACHATSESSION (Z_PK INTEGER PRIMARY KEY, ZCONTACTJID TEXT,
                ZPARTNERNAME TEXT, ZSESSIONTYPE INTEGER, ZLASTMESSAGEDATE REAL);
            CREATE TABLE ZWAMESSAGE (Z_PK INTEGER PRIMARY KEY, ZCHATSESSION INTEGER,
                ZISFROMME INTEGER, ZFROMJID TEXT, ZTEXT TEXT, ZMESSAGEDATE REAL,
                ZMESSAGETYPE INTEGER, ZMEDIAITEM INTEGER, ZGROUPMEMBER INTEGER, ZPUSHNAME TEXT);
            CREATE TABLE ZWAMEDIAITEM (Z_PK INTEGER PRIMARY KEY, ZMESSAGE INTEGER,
                ZMEDIALOCALPATH TEXT, ZTITLE TEXT, ZFILESIZE INTEGER, ZLATITUDE REAL,
                ZLONGITUDE REAL, ZVCARDNAME TEXT);
            CREATE TABLE ZWAGROUPMEMBER (Z_PK INTEGER PRIMARY KEY, ZCHATSESSION INTEGER,
                ZMEMBERJID TEXT, ZCONTACTNAME TEXT, ZFIRSTNAME TEXT);
            CREATE TABLE ZWAPROFILEPUSHNAME (Z_PK INTEGER PRIMARY KEY, ZJID TEXT, ZPUSHNAME TEXT);
        """)
        db.executemany("INSERT INTO ZWACHATSESSION VALUES (?,?,?,?,NULL)", [
            (1, AMARA, "Amara Okafor", 0),
            (2, GROUP, "Family 🏡", 1),
            (3, "status@broadcast", "", 3),
            (4, JOSE, "", 0),  # No saved name: falls back to the push name.
            (5, LONG, "Long chat", 0),
        ])
        db.execute("INSERT INTO ZWAPROFILEPUSHNAME VALUES (1, ?, 'Pepe')", (JOSE,))
        db.executemany("INSERT INTO ZWAGROUPMEMBER VALUES (?,?,?,?,?)", [
            (1, 2, AMARA, "Amara Okafor", "Amara"),
            (2, 2, "447700900003@s.whatsapp.net", None, None),  # Unknown: shown as a number.
        ])
        media_rows = []
        messages = []
        pk = 0

        def msg(chat, from_me, text, when, mtype=0, media_path=None, title=None, member=None,
                lat=None, lon=None, vcard=None, from_jid=None):
            nonlocal pk
            pk += 1
            media_pk = None
            if media_path is not None or lat is not None or vcard is not None:
                media_pk = 1000 + pk
                size = len(media.get(f"Message/{media_path}", b"")) if media_path else None
                media_rows.append((media_pk, pk, media_path, title, size, lat, lon, vcard))
            messages.append((pk, chat, int(from_me), from_jid, text, _ts(when), mtype, media_pk,
                             member, None))

        msg(1, False, "Hi! Are we still on for Saturday? 😊", "2024-03-01T09:00:00", from_jid=AMARA)
        msg(1, True, "Yes! See you at 10", "2024-03-01T09:05:00")
        msg(1, False, "Here's the beach", "2024-03-01T09:06:00", 1,
            f"Media/{AMARA}/a/1/photo-beach.jpg", from_jid=AMARA)
        msg(1, False, None, "2024-03-01T09:07:00", 3, f"Media/{AMARA}/a/2/voice-0001.opus",
            from_jid=AMARA)
        msg(1, True, None, "2024-03-02T18:00:00", 8, f"Media/{AMARA}/a/3/menu.pdf",
            title="Saturday menu.pdf")
        msg(1, False, None, "2024-03-02T18:01:00", 5, lat=51.507351, lon=-0.127758, from_jid=AMARA)
        msg(1, False, None, "2024-03-02T18:02:00", 14, from_jid=AMARA)
        msg(1, True, HTML_TEXT, "2024-03-02T18:03:00")
        msg(1, True, SECRET_TEXT, "2024-03-02T18:04:00")
        msg(1, False, "Photo from last year", "2024-03-02T18:05:00", 1,
            f"Media/{AMARA}/a/9/not-in-backup.jpg", from_jid=AMARA)
        msg(1, False, None, "2024-03-02T18:06:00", 4, vcard="José Núñez", from_jid=AMARA)
        msg(1, False, None, "2024-03-02T18:07:00", 59, from_jid=AMARA)  # A call: hidden.

        msg(2, False, "Amara added +44 7700 900003", "2024-04-01T10:00:00", 6)
        msg(2, False, "مرحبا بالجميع", "2024-04-01T10:01:00", member=2,
            from_jid="447700900003@s.whatsapp.net")
        msg(2, False, "Lunch!", "2024-04-01T12:00:00", 1, f"Media/{GROUP}/b/1/IMG-group.jpg",
            member=1, from_jid=AMARA)
        msg(2, True, None, "2024-04-01T12:01:00", 2, f"Media/{GROUP}/b/2/clip.mp4")
        msg(2, False, None, "2024-04-01T12:02:00", 1, f"Media/{GROUP}/b/3/IMG-group.jpg",
            member=1, from_jid=AMARA)

        msg(3, False, "My status update", "2024-04-02T10:00:00", from_jid=AMARA)

        msg(4, False, "¡Hola! Soy Pepe", "2024-05-01T08:00:00", from_jid=JOSE)

        for i in range(LONG_CHAT_MESSAGES):
            day = 1 + (i // 200)
            msg(5, i % 3 == 0, f"Message number {i + 1}",
                f"2023-{1 + day // 28:02d}-{1 + day % 28:02d}T{8 + (i % 600) // 60:02d}:{i % 60:02d}:00",
                from_jid=LONG)

        db.executemany("INSERT INTO ZWAMEDIAITEM VALUES (?,?,?,?,?,?,?,?)", media_rows)
        db.executemany("INSERT INTO ZWAMESSAGE VALUES (?,?,?,?,?,?,?,?,?,?)", messages)
        db.commit()
        db.close()
        database = path.read_bytes()

    files = [sample_file(WHATSAPP_GROUP, "ChatStorage.sqlite", database, mtime)]
    files += [sample_file(WHATSAPP_GROUP, rel, data, mtime) for rel, data in media.items()]
    return files
