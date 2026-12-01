"""A realistic *old* Android phone for Android-to-Android moves.

Covers: camera photos and videos, screenshots, files in hidden folders (thumbnails, the
gallery's trash, half-saved files) that must be left behind, downloads and documents,
music in artist folders, ringtones, voice and call recordings, app-private data that must
never be read, and contacts in several accounts (only those saved on the phone or SIM may
be copied; Google and WhatsApp ones sync by themselves). One contact's address contains
", " to exercise the ``content query`` parser.
"""

from __future__ import annotations

import io
import os
from datetime import datetime, timezone
from pathlib import Path

from phonebridge.simulator.android import SimulatedAndroid

OLD_SERIAL = "SIMOLDPHONE01"
LOCAL_CONTACT = "Grace Hopper"
SIM_CONTACT = "Mum"
GOOGLE_CONTACT = "Synced Google Friend"
SAMSUNG_LOCAL = "vnd.sec.contact.phone"


def _jpeg(color: tuple[int, int, int]) -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (400, 300), color).save(out, "JPEG", quality=85)
    return out.getvalue()


def _png(color: tuple[int, int, int]) -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (270, 600), color).save(out, "PNG")
    return out.getvalue()


def _ts(text: str) -> float:
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc).timestamp()


FILES: list[tuple[str, bytes, str]] = []  # Filled lazily (needs Pillow).


def old_phone_files() -> list[tuple[str, bytes, str]]:
    """(path under /sdcard, contents, modified time)."""
    if not FILES:
        FILES.extend([
            ("DCIM/Camera/IMG_20230514_101112.jpg", _jpeg((200, 80, 60)), "2023-05-14T10:11:12"),
            ("DCIM/Camera/IMG_20240102_090000.jpg", _jpeg((60, 160, 90)), "2024-01-02T09:00:00"),
            ("DCIM/Camera/VID_20240301_120000.mp4", b"\x00\x00\x00\x18ftypmp42" + b"v" * 9000,
             "2024-03-01T12:00:00"),
            ("DCIM/.thumbnails/1234.jpg", _jpeg((10, 10, 10)), "2024-03-01T12:00:00"),
            ("Pictures/Screenshots/Screenshot_20240405-181500.png", _png((240, 240, 240)),
             "2024-04-05T18:15:00"),
            ("Pictures/.trashed-1735689600-IMG_old.jpg", _jpeg((90, 90, 90)), "2024-01-01T00:00:00"),
            ("Pictures/WhatsApp/IMG-20240101-WA0001.jpg", _jpeg((30, 140, 220)), "2024-01-01T08:00:00"),
            ("Movies/.pending-1735689600-VID.mp4", b"\x00" * 500, "2024-01-01T00:00:00"),
            ("Download/boarding pass.pdf", b"%PDF-1.7\n" + b"b" * 3000, "2024-06-01T07:00:00"),
            ("Documents/CV 2024.docx", b"PK\x03\x04" + b"d" * 4000, "2024-02-10T21:00:00"),
            ("Music/Some Artist/First Album/01 Opening.mp3", b"ID3" + b"m" * 6000, "2022-09-09T09:09:09"),
            ("Ringtones/Chime.ogg", b"OggS" + b"r" * 800, "2021-01-01T00:00:00"),
            ("Recordings/Voice Recorder/Voice 001.m4a", b"\x00\x00\x00\x20ftypM4A " + b"v" * 3000,
             "2024-07-07T07:07:07"),
            ("Android/data/com.example.app/cache/secret.bin", b"private" * 50, "2024-01-01T00:00:00"),
        ])
    return FILES


def contact_rows() -> list[dict[str, str | None]]:
    def row(raw: str, account: str | None, mime: str, **data: str | None) -> dict[str, str | None]:
        return {"raw_contact_id": raw, "account_type": account,
                "mimetype": f"vnd.android.cursor.item/{mime}", **data}

    return [
        row("1", SAMSUNG_LOCAL, "name", data1=LOCAL_CONTACT, data2="Grace", data3="Hopper"),
        row("1", SAMSUNG_LOCAL, "phone_v2", data1="+44 7700 900500", data2="2"),
        row("1", SAMSUNG_LOCAL, "email_v2", data1="grace@example.com", data2="2"),
        row("1", SAMSUNG_LOCAL, "postal-address_v2", data1="1 Navy Way, Arlington, VA",
            data2="2", data4="1 Navy Way, Suite 2", data7="Arlington", data8="VA"),
        row("1", SAMSUNG_LOCAL, "contact_event", data1="1906-12-09", data2="3"),
        row("2", "com.android.contacts.sim", "name", data1=SIM_CONTACT, data2=SIM_CONTACT),
        row("2", "com.android.contacts.sim", "phone_v2", data1="07700 900600", data2="2"),
        row("3", "com.google", "name", data1=GOOGLE_CONTACT, data2="Synced", data3="Friend"),
        row("3", "com.google", "phone_v2", data1="+44 7700 900700", data2="2"),
        row("4", "com.whatsapp", "phone_v2", data1="+44 7700 900500", data2="2"),
    ]


def make_old_phone(root: Path, **kwargs) -> SimulatedAndroid:
    phone = SimulatedAndroid(root, serial=OLD_SERIAL, manufacturer="Samsung",
                             model="Galaxy S10", release="12", sdk=31, **kwargs)
    for rel, data, when in old_phone_files():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        stamp = _ts(when)
        os.utime(path, (stamp, stamp))
    phone.contacts = contact_rows()
    return phone
