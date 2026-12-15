"""iPhone contacts (AddressBook.sqlitedb) to a standard vCard 3.0 file Android can import.

Tables used (present since iOS 6, still current):

* ``ABPerson``: names, company, job title, note, birthday, nickname.
* ``ABMultiValue``: phones (property 3), emails (4), addresses (5), URLs (22), with labels
  from ``ABMultiValueLabel``. Address parts live in ``ABMultiValueEntry`` with keys from
  ``ABMultiValueEntryKey``.
* ``AddressBookImages.sqlitedb``: contact photos (optional).

Columns are looked up at runtime, so older or newer schemas with missing columns still
work; whatever can't be read is left out rather than failing the export.
"""

from __future__ import annotations

import base64
import logging
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger(__name__)

ADDRESS_BOOK = ("HomeDomain", "Library/AddressBook/AddressBook.sqlitedb")
ADDRESS_BOOK_IMAGES = ("HomeDomain", "Library/AddressBook/AddressBookImages.sqlitedb")

PROP_PHONE, PROP_EMAIL, PROP_ADDRESS, PROP_URL = 3, 4, 5, 22
APPLE_EPOCH = datetime(2001, 1, 1, tzinfo=timezone.utc)

_LABEL_TYPES = {
    "mobile": "CELL", "iphone": "CELL", "home": "HOME", "work": "WORK", "main": "MAIN",
    "homefax": "HOME,FAX", "workfax": "WORK,FAX", "otherfax": "FAX", "pager": "PAGER",
    "other": "OTHER", "school": "OTHER",
}


@dataclass
class Address:
    label: str | None
    street: str = ""
    city: str = ""
    region: str = ""
    postcode: str = ""
    country: str = ""


@dataclass
class Contact:
    first: str = ""
    last: str = ""
    middle: str = ""
    prefix: str = ""
    suffix: str = ""
    nickname: str = ""
    organization: str = ""
    department: str = ""
    job_title: str = ""
    note: str = ""
    birthday: str | None = None  # YYYY-MM-DD
    phones: list[tuple[str | None, str]] = field(default_factory=list)
    emails: list[tuple[str | None, str]] = field(default_factory=list)
    urls: list[tuple[str | None, str]] = field(default_factory=list)
    addresses: list[Address] = field(default_factory=list)
    photo_jpeg: bytes | None = None

    @property
    def display_name(self) -> str:
        name = " ".join(p for p in (self.prefix, self.first, self.middle, self.last, self.suffix) if p)
        return name or self.organization or (self.emails[0][1] if self.emails else "") or (
            self.phones[0][1] if self.phones else "")

    @property
    def is_empty(self) -> bool:
        return not (self.display_name or self.note)


def clean_label(raw: str | None) -> str | None:
    """``_$!<Mobile>!$_`` -> ``Mobile``; custom labels are kept as typed."""
    if not raw:
        return None
    if raw.startswith("_$!<") and raw.endswith(">!$_"):
        return raw[4:-4]
    return raw


def _apple_date(value: object) -> str | None:
    try:
        seconds = float(value)  # stored as text or real
    except (TypeError, ValueError):
        return None
    try:
        return (APPLE_EPOCH + timedelta(seconds=seconds)).date().isoformat()
    except OverflowError:
        return None


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _text(value: object) -> str:
    return "" if value is None else str(value).strip()


def read_contacts(db_path: Path, images_path: Path | None = None) -> list[Contact]:
    uri = f"{db_path.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        person_cols = _columns(conn, "ABPerson")
        wanted = {
            "first": "First", "last": "Last", "middle": "Middle", "prefix": "Prefix",
            "suffix": "Suffix", "nickname": "Nickname", "organization": "Organization",
            "department": "Department", "job_title": "JobTitle", "note": "Note",
            "birthday": "Birthday",
        }
        present = {attr: col for attr, col in wanted.items() if col in person_cols}
        select = ", ".join(["ROWID"] + list(present.values()))
        contacts: dict[int, Contact] = {}
        for row in conn.execute(f"SELECT {select} FROM ABPerson ORDER BY ROWID"):
            contact = Contact()
            for attr, value in zip(present, row[1:], strict=True):
                if attr == "birthday":
                    contact.birthday = _apple_date(value) if value not in (None, "") else None
                else:
                    setattr(contact, attr, _text(value))
            contacts[row[0]] = contact

        labels = {}
        if "ABMultiValueLabel" in _tables(conn):
            labels = dict(conn.execute("SELECT ROWID, value FROM ABMultiValueLabel"))
        entry_keys = {}
        if "ABMultiValueEntryKey" in _tables(conn):
            entry_keys = dict(conn.execute("SELECT ROWID, value FROM ABMultiValueEntryKey"))

        address_parts: dict[int, dict[str, str]] = {}
        if "ABMultiValueEntry" in _tables(conn):
            for parent, key, value in conn.execute(
                "SELECT parent_id, key, value FROM ABMultiValueEntry"
            ):
                address_parts.setdefault(parent, {})[entry_keys.get(key, "")] = _text(value)

        for uid, record, prop, label_id, value in conn.execute(
            "SELECT UID, record_id, property, label, value FROM ABMultiValue ORDER BY UID"
        ):
            contact = contacts.get(record)
            if contact is None:
                continue
            label = clean_label(labels.get(label_id))
            if prop == PROP_PHONE and value:
                contact.phones.append((label, _text(value)))
            elif prop == PROP_EMAIL and value:
                contact.emails.append((label, _text(value)))
            elif prop == PROP_URL and value:
                contact.urls.append((label, _text(value)))
            elif prop == PROP_ADDRESS:
                parts = address_parts.get(uid, {})
                contact.addresses.append(Address(
                    label=label, street=parts.get("Street", ""), city=parts.get("City", ""),
                    region=parts.get("State", ""), postcode=parts.get("ZIP", ""),
                    country=parts.get("Country", ""),
                ))

    if images_path is not None and images_path.exists():
        _attach_photos(contacts, images_path)
    result = [c for c in contacts.values() if not c.is_empty]
    log.info("Read %d contacts from the address book", len(result))
    return result


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _attach_photos(contacts: dict[int, Contact], images_path: Path) -> None:
    uri = f"{images_path.resolve().as_uri()}?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as conn:
            tables = _tables(conn)
            for table in ("ABFullSizeImage", "ABThumbnailImage"):
                if table not in tables:
                    continue
                for record, data in conn.execute(f"SELECT record_id, data FROM {table}"):
                    contact = contacts.get(record)
                    if contact and contact.photo_jpeg is None and data and data[:2] == b"\xff\xd8":
                        contact.photo_jpeg = bytes(data)
    except sqlite3.DatabaseError:
        log.info("Contact photos couldn't be read; exporting without photos")


# --- vCard ------------------------------------------------------------------------------


def _escape(value: str) -> str:
    return (value.replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "")
            .replace(",", "\\,").replace(";", "\\;"))


def _fold(line: str) -> str:
    """Fold lines longer than 75 octets, as RFC 6350/2425 require."""
    data = line.encode("utf-8")
    if len(data) <= 75:
        return line
    out, current = [], b""
    for char in line:
        encoded = char.encode("utf-8")
        limit = 75 if not out else 74
        if len(current) + len(encoded) > limit:
            out.append(current.decode("utf-8"))
            current = b""
        current += encoded
    out.append(current.decode("utf-8"))
    return "\r\n ".join(out)


def _type_param(label: str | None, default: str) -> str:
    if label is None:
        return f";TYPE={default}"
    known = _LABEL_TYPES.get(label.lower().replace(" ", ""))
    if known:
        return f";TYPE={known}"
    return f";TYPE={_escape(label)}"


def to_vcard(contact: Contact) -> str:
    lines = ["BEGIN:VCARD", "VERSION:3.0"]
    lines.append("N:" + ";".join(_escape(x) for x in (
        contact.last, contact.first, contact.middle, contact.prefix, contact.suffix)))
    lines.append("FN:" + _escape(contact.display_name))
    if contact.nickname:
        lines.append("NICKNAME:" + _escape(contact.nickname))
    if contact.organization or contact.department:
        lines.append("ORG:" + _escape(contact.organization)
                     + (";" + _escape(contact.department) if contact.department else ""))
    if contact.job_title:
        lines.append("TITLE:" + _escape(contact.job_title))
    for label, number in contact.phones:
        lines.append(f"TEL{_type_param(label, 'VOICE')}:{_escape(number)}")
    for label, email in contact.emails:
        lines.append(f"EMAIL{_type_param(label, 'INTERNET')}:{_escape(email)}")
    for address in contact.addresses:
        parts = ["", "", address.street, address.city, address.region, address.postcode,
                 address.country]
        lines.append(f"ADR{_type_param(address.label, 'HOME')}:" + ";".join(_escape(p) for p in parts))
    for label, url in contact.urls:
        lines.append(f"URL{_type_param(label, 'OTHER')}:{_escape(url)}")
    if contact.birthday:
        lines.append("BDAY:" + contact.birthday)
    if contact.note:
        lines.append("NOTE:" + _escape(contact.note))
    if contact.photo_jpeg:
        lines.append("PHOTO;ENCODING=b;TYPE=JPEG:" + base64.b64encode(contact.photo_jpeg).decode())
    lines.append("END:VCARD")
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"


def write_vcf(contacts: list[Contact], destination: Path) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", encoding="utf-8", newline="") as handle:
        for contact in contacts:
            handle.write(to_vcard(contact))
    return destination


# --- Transfer item ----------------------------------------------------------------------

CONTACTS_DEST_DIR = "/sdcard/Download/PhoneBridge"
CONTACTS_FILE_NAME = "iPhone contacts.vcf"


def load_contacts(backup, work_dir: Path) -> list[Contact]:
    """Extract the address book from the backup and read it."""
    entry = backup.manifest.find(*ADDRESS_BOOK)
    if entry is None:
        return []
    work_dir.mkdir(parents=True, exist_ok=True)
    db = work_dir / "AddressBook.sqlitedb"
    images = work_dir / "AddressBookImages.sqlitedb"
    for path in (db, images):
        path.unlink(missing_ok=True)
    backup.extract(entry, db)
    images_entry = backup.manifest.find(*ADDRESS_BOOK_IMAGES)
    if images_entry is not None:
        try:
            backup.extract(images_entry, images)
        except (OSError, ValueError):
            log.info("Contact photos missing from the backup")
    try:
        return read_contacts(db, images if images.exists() else None)
    finally:
        db.unlink(missing_ok=True)
        images.unlink(missing_ok=True)


def build_contacts_item(contacts: list[Contact], file_name: str = CONTACTS_FILE_NAME):
    from phonebridge.backup.categories import Category
    from phonebridge.transfer.models import TransferItem

    if not contacts:
        return None
    vcards = "".join(to_vcard(c) for c in contacts)
    size = len(vcards.encode("utf-8"))

    def prepare(staging: Path) -> Path:
        path = staging / "contacts.vcf"
        path.unlink(missing_ok=True)
        path.write_bytes(vcards.encode("utf-8"))
        return path

    return TransferItem(
        item_id="contacts:vcf",
        category=Category.CONTACTS,
        label=f"{len(contacts):,} contacts",
        dest_dir=CONTACTS_DEST_DIR,
        dest_name=file_name,
        estimated_bytes=size,
        prepare=prepare,
        note=f"{len(contacts):,} contacts saved as a vCard file",
    )
