"""Reading texts and iMessages from an iPhone backup (``sms.db``), read-only.

Android can't take iMessages into its Messages app, and only the default SMS app may write
there, so PhoneBridge makes a readable archive instead (same format as the WhatsApp one).

Tables used: ``chat``, ``chat_message_join``, ``message``, ``handle``, ``attachment``,
``message_attachment_join``. Since iOS 16 many messages keep their text only in
``attributedBody`` (an archived NSAttributedString); :func:`text_from_attributed_body`
pulls the plain text out of it. Reactions ("Loved", "Liked"…) are shown as short notes.
Names come from the iPhone's address book when it's in the backup.
"""

from __future__ import annotations

import logging
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath

from phonebridge.transfer.whatsapp import Chat, Kind, Media, Message

log = logging.getLogger(__name__)

SMS_DB = ("HomeDomain", "Library/SMS/sms.db")
ATTACHMENT_DOMAIN = "MediaDomain"
APPLE_EPOCH = datetime(2001, 1, 1, tzinfo=timezone.utc)
GROUP_STYLE = 43

_REACTIONS = {2000: "Loved", 2001: "Liked", 2002: "Disliked", 2003: "Laughed at",
              2004: "Emphasized", 2005: "Questioned"}
_IMAGE = ("image/",)
_VIDEO = ("video/",)
_AUDIO = ("audio/",)


def _when(value: object) -> datetime | None:
    """iOS 11+ stores nanoseconds since 2001; older versions stored seconds."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number == 0:
        return None
    if number > 1e11:
        number /= 1e9
    try:
        return APPLE_EPOCH + timedelta(seconds=number)
    except OverflowError:
        return None


def text_from_attributed_body(blob: bytes | None) -> str:
    """The plain text inside an archived NSAttributedString ("typedstream").

    The string follows the class name ``NSString``: a few marker bytes, then ``+``, a length
    (one byte, or ``0x81`` plus two bytes little-endian, or ``0x82`` plus four), then UTF-8.
    """
    if not blob:
        return ""
    start = blob.find(b"NSString")
    if start < 0:
        return ""
    plus = blob.find(b"+", start + 8, start + 20)
    if plus < 0:
        return ""
    i = plus + 1
    if i >= len(blob):
        return ""
    length = blob[i]
    i += 1
    if length == 0x81:
        length = int.from_bytes(blob[i:i + 2], "little")
        i += 2
    elif length == 0x82:
        length = int.from_bytes(blob[i:i + 4], "little")
        i += 4
    return blob[i:i + length].decode("utf-8", errors="replace")


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value)


class NameBook:
    """Phone number or email -> contact name, matching numbers on their last 9 digits."""

    def __init__(self, contacts=()):
        self._phones: dict[str, str] = {}
        self._emails: dict[str, str] = {}
        for contact in contacts:
            name = contact.display_name
            for _label, number in contact.phones:
                digits = _digits(number)
                if len(digits) >= 6:
                    self._phones.setdefault(digits[-9:], name)
            for _label, email in contact.emails:
                self._emails.setdefault(email.strip().lower(), name)

    def name_for(self, handle: str) -> str:
        if "@" in handle:
            return self._emails.get(handle.strip().lower(), handle)
        digits = _digits(handle)
        if len(digits) >= 6 and digits[-9:] in self._phones:
            return self._phones[digits[-9:]]
        return handle


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def _pick(cols: set[str], wanted: list[str]) -> str:
    return ", ".join(c if c in cols else f"NULL AS {c}" for c in wanted)


def read_message_chats(db_path: Path, find_attachment, names: NameBook | None = None) -> list[Chat]:
    names = names or NameBook()
    uri = f"{db_path.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        needed = {"chat", "chat_message_join", "message"}
        if not needed <= tables:
            log.warning("Messages database is missing tables: %s", sorted(needed - tables))
            return []

        handles = {}
        if "handle" in tables:
            handles = {rowid: str(ident or "") for rowid, ident in
                       conn.execute("SELECT ROWID, id FROM handle")}

        members: dict[int, list[str]] = {}
        if "chat_handle_join" in tables:
            for chat_id, handle_id in conn.execute("SELECT chat_id, handle_id FROM chat_handle_join"):
                if handle_id in handles:
                    members.setdefault(chat_id, []).append(names.name_for(handles[handle_id]))

        chat_cols = _columns(conn, "chat")
        chats: dict[int, Chat] = {}
        for rowid, ident, display, style in conn.execute(
            f"SELECT {_pick(chat_cols, ['ROWID', 'chat_identifier', 'display_name', 'style'])} FROM chat"
        ):
            ident = str(ident or "")
            people = members.get(rowid, [])
            is_group = style == GROUP_STYLE or len(people) > 1
            name = (str(display).strip() if display else "") or (
                ", ".join(sorted(people)) if is_group and people else names.name_for(ident)) or "Chat"
            chats[rowid] = Chat(rowid, name, ident, is_group)

        attachments: dict[int, list[Media]] = {}
        if {"attachment", "message_attachment_join"} <= tables:
            att_cols = _columns(conn, "attachment")
            sel = _pick(att_cols, ["filename", "mime_type", "transfer_name", "total_bytes"])
            for message_id, filename, mime, transfer, size in conn.execute(
                f"SELECT j.message_id, {sel} FROM message_attachment_join j "
                "JOIN attachment a ON a.ROWID = j.attachment_id"
            ):
                attachments.setdefault(message_id, []).append(
                    _attachment(filename, mime, transfer, size, find_attachment))

        msg_cols = _columns(conn, "message")
        sel = _pick(msg_cols, ["ROWID", "text", "attributedBody", "handle_id", "date",
                               "is_from_me", "associated_message_type", "item_type",
                               "group_title", "service"])
        rows = conn.execute(
            f"SELECT j.chat_id, {sel} FROM chat_message_join j "
            "JOIN message m ON m.ROWID = j.message_id ORDER BY m.date, m.ROWID"
        )
        for chat_id, rowid, text, body, handle_id, date, from_me, assoc, item_type, title, _svc in rows:
            chat = chats.get(chat_id)
            if chat is None:
                continue
            when = _when(date)
            content = str(text) if text else text_from_attributed_body(body)
            content = content.replace("￼", "").strip()
            sender = "" if from_me else names.name_for(handles.get(handle_id, chat.jid))
            if assoc and int(assoc) in _REACTIONS:
                chat.messages.append(Message(when, bool(from_me), sender, Kind.EVENT,
                                             f"{sender or 'You'} {_REACTIONS[int(assoc)].lower()} a message"))
                continue
            if assoc and int(assoc) >= 3000:
                continue  # A reaction being taken back.
            if item_type and int(item_type) != 0:
                event = f"Group renamed to “{title}”" if title else ""
                if event:
                    chat.messages.append(Message(when, bool(from_me), sender, Kind.EVENT, event))
                continue
            files = attachments.get(rowid, [])
            if not files and not content:
                continue
            if not files:
                chat.messages.append(Message(when, bool(from_me), sender, Kind.TEXT, content))
                continue
            for index, media in enumerate(files):
                caption = content if index == len(files) - 1 else ""
                chat.messages.append(Message(when, bool(from_me), sender, _kind(media), caption,
                                             media))

    result = [c for c in chats.values() if c.messages]
    result.sort(key=lambda c: c.last or APPLE_EPOCH, reverse=True)
    log.info("Read %d message threads, %d messages", len(result),
             sum(len(c.messages) for c in result))
    return result


def _attachment(filename, mime, transfer, size, find_attachment) -> Media:
    path = str(filename or "")
    for prefix in ("~/", "/var/mobile/"):
        if path.startswith(prefix):
            path = path[len(prefix):]
    entry = find_attachment(path) if path else None
    name = str(transfer or "") or PurePosixPath(path).name or "attachment"
    return Media(entry, PurePosixPath(path).name or name, entry.size if entry else int(size or 0),
                 title=name, mime=str(mime or ""))


def _kind(media: Media) -> Kind:
    mime = media.mime
    suffix = PurePosixPath(media.name).suffix.lower()
    if mime.startswith(_IMAGE) or suffix in {".jpg", ".jpeg", ".png", ".heic", ".gif", ".webp"}:
        return Kind.IMAGE
    if mime.startswith(_VIDEO) or suffix in {".mov", ".mp4"}:
        return Kind.VIDEO
    if mime.startswith(_AUDIO) or suffix in {".caf", ".m4a", ".amr", ".mp3"}:
        return Kind.AUDIO
    return Kind.DOCUMENT


def load_message_chats(backup, work_dir: Path, contacts=()) -> list[Chat]:
    entry = backup.manifest.find(*SMS_DB)
    if entry is None:
        return []
    work_dir.mkdir(parents=True, exist_ok=True)
    db = work_dir / "sms.db"
    db.unlink(missing_ok=True)
    backup.extract(entry, db)
    try:
        files = {e.relative_path: e for e in
                 backup.manifest.files(ATTACHMENT_DOMAIN, path_prefix="Library/SMS/Attachments/")}
        return read_message_chats(db, files.get, NameBook(contacts))
    finally:
        db.unlink(missing_ok=True)  # Holds message contents.
