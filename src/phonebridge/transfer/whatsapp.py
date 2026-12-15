"""Reading WhatsApp chats from an iPhone backup (read-only).

WhatsApp keeps its chats in ``ChatStorage.sqlite`` in the
``AppDomainGroup-group.net.whatsapp.WhatsApp.shared`` domain. Tables used (Core Data, so
every column starts with ``Z``):

* ``ZWACHATSESSION``: one row per chat (``ZPARTNERNAME``, ``ZCONTACTJID``, ``ZSESSIONTYPE``).
* ``ZWAMESSAGE``: messages (``ZCHATSESSION``, ``ZISFROMME``, ``ZTEXT``, ``ZMESSAGEDATE``,
  ``ZMESSAGETYPE``, ``ZMEDIAITEM``, ``ZGROUPMEMBER``).
* ``ZWAMEDIAITEM``: attachments (``ZMEDIALOCALPATH`` under ``Message/``, ``ZTITLE``,
  ``ZFILESIZE``, ``ZLATITUDE``/``ZLONGITUDE``, ``ZVCARDNAME``).
* ``ZWAGROUPMEMBER`` and ``ZWAPROFILEPUSHNAME``: names of people in group chats.

Columns are looked up at runtime: whatever a given WhatsApp version doesn't have is left
out rather than failing. This module only ever reads; nothing is written back anywhere,
and message contents are never logged.
"""

from __future__ import annotations

import logging
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path, PurePosixPath

from phonebridge.backup.categories import WHATSAPP_GROUP
from phonebridge.backup.manifest import BackupEntry

log = logging.getLogger(__name__)

CHAT_STORAGE = (WHATSAPP_GROUP, "ChatStorage.sqlite")
APPLE_EPOCH = datetime(2001, 1, 1, tzinfo=timezone.utc)

SESSION_GROUP = 1
HIDDEN_JIDS = ("status@broadcast",)  # Status updates aren't a chat.


class Kind(Enum):
    TEXT = "text"
    IMAGE = "image"
    VIDEO = "video"
    AUDIO = "audio"
    CONTACT = "contact"
    LOCATION = "location"
    EVENT = "event"  # "Sam added Alex", group name changed…
    LINK = "link"
    DOCUMENT = "document"
    GIF = "gif"
    DELETED = "deleted"
    STICKER = "sticker"
    OTHER = "other"


_TYPES = {0: Kind.TEXT, 1: Kind.IMAGE, 2: Kind.VIDEO, 3: Kind.AUDIO, 4: Kind.CONTACT,
          5: Kind.LOCATION, 6: Kind.EVENT, 7: Kind.LINK, 8: Kind.DOCUMENT, 11: Kind.GIF,
          14: Kind.DELETED, 15: Kind.STICKER}


@dataclass
class Media:
    entry: BackupEntry | None  # None: WhatsApp listed it but it isn't in the backup.
    name: str  # File name, e.g. "3F2A….jpg"
    size: int = 0
    title: str = ""  # Documents: the original file name.
    mime: str = ""


@dataclass
class Message:
    when: datetime | None
    from_me: bool
    sender: str  # Display name; "" for messages you sent.
    kind: Kind
    text: str = ""
    media: Media | None = None
    latitude: float | None = None
    longitude: float | None = None


@dataclass
class Chat:
    chat_id: int
    name: str
    jid: str
    is_group: bool
    messages: list[Message] = field(default_factory=list)

    @property
    def last(self) -> datetime | None:
        dates = [m.when for m in self.messages if m.when]
        return max(dates) if dates else None

    @property
    def first(self) -> datetime | None:
        dates = [m.when for m in self.messages if m.when]
        return min(dates) if dates else None

    @property
    def media(self) -> list[Media]:
        return [m.media for m in self.messages if m.media is not None]


def _when(value: object) -> datetime | None:
    try:
        return APPLE_EPOCH + timedelta(seconds=float(value))
    except (TypeError, ValueError, OverflowError):
        return None


def _text(value: object) -> str:
    return "" if value is None else str(value)


def _phone_from_jid(jid: str) -> str:
    """``447700900123@s.whatsapp.net`` -> ``+447700900123`` (a readable fallback name)."""
    user = jid.split("@", 1)[0]
    return f"+{user}" if user.isdigit() else user


class _Columns:
    def __init__(self, conn: sqlite3.Connection):
        self.tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        self._conn = conn
        self._cache: dict[str, set[str]] = {}

    def of(self, table: str) -> set[str]:
        if table not in self._cache:
            self._cache[table] = ({r[1] for r in self._conn.execute(f"PRAGMA table_info({table})")}
                                  if table in self.tables else set())
        return self._cache[table]

    def select(self, table: str, wanted: list[str]) -> str:
        """A select list with NULL for columns this WhatsApp version doesn't have."""
        have = self.of(table)
        return ", ".join(c if c in have else f"NULL AS {c}" for c in wanted)


def read_chats(db_path: Path, find_media) -> list[Chat]:
    """Every chat with its messages, oldest message first. ``find_media(relative_path)``
    returns the backup entry for a WhatsApp file, or None."""
    uri = f"{db_path.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        cols = _Columns(conn)
        if "ZWACHATSESSION" not in cols.tables or "ZWAMESSAGE" not in cols.tables:
            log.warning("WhatsApp database has no chat tables")
            return []

        push_names: dict[str, str] = {}
        if "ZWAPROFILEPUSHNAME" in cols.tables:
            for jid, name in conn.execute("SELECT ZJID, ZPUSHNAME FROM ZWAPROFILEPUSHNAME"):
                if jid and name:
                    push_names[jid] = str(name)

        members: dict[int, str] = {}
        if "ZWAGROUPMEMBER" in cols.tables:
            sel = cols.select("ZWAGROUPMEMBER", ["Z_PK", "ZMEMBERJID", "ZCONTACTNAME", "ZFIRSTNAME"])
            for pk, jid, contact, first in conn.execute(f"SELECT {sel} FROM ZWAGROUPMEMBER"):
                jid = _text(jid)
                members[pk] = (_text(contact) or _text(first) or push_names.get(jid)
                               or _phone_from_jid(jid))

        media_rows: dict[int, tuple] = {}
        if "ZWAMEDIAITEM" in cols.tables:
            sel = cols.select("ZWAMEDIAITEM", ["Z_PK", "ZMEDIALOCALPATH", "ZTITLE", "ZFILESIZE",
                                               "ZLATITUDE", "ZLONGITUDE", "ZVCARDNAME"])
            for row in conn.execute(f"SELECT {sel} FROM ZWAMEDIAITEM"):
                media_rows[row[0]] = row[1:]

        chats: dict[int, Chat] = {}
        sel = cols.select("ZWACHATSESSION", ["Z_PK", "ZPARTNERNAME", "ZCONTACTJID", "ZSESSIONTYPE"])
        for pk, partner, jid, session_type in conn.execute(f"SELECT {sel} FROM ZWACHATSESSION"):
            jid = _text(jid)
            if jid in HIDDEN_JIDS:
                continue
            name = _text(partner).strip() or push_names.get(jid) or _phone_from_jid(jid) or "Chat"
            chats[pk] = Chat(pk, name, jid, session_type == SESSION_GROUP or jid.endswith("@g.us"))

        sel = cols.select("ZWAMESSAGE", ["ZCHATSESSION", "ZISFROMME", "ZFROMJID", "ZTEXT",
                                         "ZMESSAGEDATE", "ZMESSAGETYPE", "ZMEDIAITEM",
                                         "ZGROUPMEMBER", "ZPUSHNAME"])
        rows = conn.execute(f"SELECT {sel} FROM ZWAMESSAGE ORDER BY ZMESSAGEDATE, Z_PK")
        for session, from_me, from_jid, text, date, mtype, media_pk, member, push in rows:
            chat = chats.get(session)
            if chat is None:
                continue
            kind = _TYPES.get(mtype, Kind.OTHER)
            message = Message(_when(date), bool(from_me), "", kind, _text(text))
            if not message.from_me:
                if chat.is_group:
                    message.sender = (members.get(member) or _text(push)
                                      or push_names.get(_text(from_jid))
                                      or _phone_from_jid(_text(from_jid)))
                else:
                    message.sender = chat.name
            if media_pk in media_rows:
                path, title, size, lat, lon, vcard = media_rows[media_pk]
                if kind is Kind.LOCATION and lat is not None and lon is not None:
                    message.latitude, message.longitude = float(lat), float(lon)
                if kind is Kind.CONTACT and vcard and not message.text:
                    message.text = _text(vcard)
                if path:
                    message.media = _media(_text(path), _text(title), size, find_media)
            if kind is Kind.OTHER and not message.text and message.media is None:
                continue  # Calls, security-code changes and other internal records.
            chat.messages.append(message)

    result = [c for c in chats.values() if c.messages]
    result.sort(key=lambda c: c.last or APPLE_EPOCH, reverse=True)
    log.info("Read %d WhatsApp chats, %d messages", len(result),
             sum(len(c.messages) for c in result))
    return result


def _media(local_path: str, title: str, size: object, find_media) -> Media:
    path = local_path.lstrip("/")
    entry = None
    for candidate in (path, f"Message/{path}"):
        entry = find_media(candidate)
        if entry is not None:
            break
    name = PurePosixPath(path).name or "attachment"
    known_size = entry.size if entry is not None else int(size or 0)
    return Media(entry, name, known_size, title)


def load_chats(backup, work_dir: Path) -> list[Chat]:
    """Extract ChatStorage.sqlite to ``work_dir``, read it, and delete the copy again."""
    entry = backup.manifest.find(*CHAT_STORAGE)
    if entry is None:
        return []
    work_dir.mkdir(parents=True, exist_ok=True)
    db = work_dir / "ChatStorage.sqlite"
    db.unlink(missing_ok=True)
    backup.extract(entry, db)
    try:
        # One pass over the index instead of a lookup per attachment (backups can list
        # hundreds of thousands of files).
        files = {e.relative_path: e for e in backup.manifest.files(WHATSAPP_GROUP, path_prefix="Message/")}
        return read_chats(db, files.get)
    finally:
        db.unlink(missing_ok=True)  # Holds message contents: don't leave it lying around.
