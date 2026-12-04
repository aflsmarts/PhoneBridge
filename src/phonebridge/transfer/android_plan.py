"""Android to Android: what's on the old phone, and the plan to copy it to the new one.

Files keep their place: ``DCIM/Camera/IMG_1.jpg`` on the old phone becomes
``DCIM/Camera/IMG_1.jpg`` on the new one, with its date, so the gallery, music player and
Files app show everything where the user expects it. As everywhere in PhoneBridge, nothing
on the new phone is replaced: a different file with the same name gets a new name.

Contacts: only those saved on the phone or SIM are copied. Contacts in a Google (or other
syncing) account come back by themselves when the user signs in, and copying them would
make duplicates.
"""

from __future__ import annotations

import hashlib
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from phonebridge.backup.categories import Category, CategorySpec, CategoryStats
from phonebridge.devices.android_source import (
    SDCARD,
    AndroidSource,
    RawContactRow,
    RemoteFile,
    is_hidden,
    is_local_account,
)
from phonebridge.domain.devices import AndroidInfo
from phonebridge.transfer.contacts import Address, Contact, build_contacts_item
from phonebridge.transfer.models import TransferItem
from phonebridge.transfer.plan import Selection, TransferPlan

log = logging.getLogger(__name__)

CONTACTS_FILE = "Old phone contacts.vcf"

ANDROID_SPECS: tuple[CategorySpec, ...] = (
    CategorySpec(Category.PHOTOS, "Photos & videos",
                 "Camera, screenshots and saved pictures, in the same folders.",
                 "photos and videos", (),
                 limitations="Photos that are only in Google Photos are already safe there "
                             "and appear once you sign in."),
    CategorySpec(Category.CONTACTS, "Contacts saved on the phone",
                 "Contacts that aren't in your Google account.", "contacts", (),
                 limitations="Contacts in your Google account sync by themselves when you "
                             "sign in, so they're not copied (that would make duplicates)."),
    CategorySpec(Category.FILES, "Downloads & documents",
                 "Everything in Download and Documents.", "files", ()),
    CategorySpec(Category.MUSIC, "Music & ringtones",
                 "Music files, ringtones, alarm and notification sounds.", "files", (),
                 limitations="Songs from streaming apps are downloaded again in the app."),
    CategorySpec(Category.VOICE_MEMOS, "Recordings",
                 "Voice recorder and call recordings.", "recordings", ()),
)
ANDROID_SPEC_BY_CATEGORY = {spec.category: spec for spec in ANDROID_SPECS}
UNREADABLE_CONTACTS = CategorySpec(
    Category.CONTACTS, "Contacts saved on the phone", "", "contacts", (),
    limitations="This phone doesn't let a PC read its contacts. Contacts in your Google "
                "account come back when you sign in. For others, open Contacts on the old "
                "phone, choose Export to a .vcf file, and tick Downloads & documents.")

FOLDERS: dict[Category, tuple[str, ...]] = {
    Category.PHOTOS: ("DCIM", "Pictures", "Movies"),
    Category.FILES: ("Download", "Documents"),
    Category.MUSIC: ("Music", "Ringtones", "Notifications", "Alarms", "Podcasts", "Audiobooks"),
    Category.VOICE_MEMOS: ("Recordings", "Sounds", "Call"),
}


@dataclass
class AndroidScan:
    files: dict[Category, list[RemoteFile]]
    contacts: list[Contact] | None  # None: this phone doesn't let ADB read contacts.
    synced_contacts: int = 0  # Left out because they're in a syncing account.


# --- Contacts ----------------------------------------------------------------------------

_PHONE_TYPES = {"1": "home", "2": "mobile", "3": "work", "4": "work fax", "5": "home fax",
                "6": "pager", "7": "other", "12": "main"}
_EMAIL_TYPES = {"1": "home", "2": "work", "3": "other", "4": "mobile"}
_MIME = "vnd.android.cursor.item/"


def _label(types: dict[str, str], kind: str, custom: str) -> str | None:
    return custom or types.get(kind)


def contacts_from_rows(rows: list[RawContactRow]) -> tuple[list[Contact], int]:
    """Contacts saved on the phone or SIM, plus how many synced ones were left out."""
    grouped: dict[str, list[RawContactRow]] = defaultdict(list)
    for row in rows:
        grouped[row.raw_contact_id].append(row)
    contacts, synced = [], 0
    for raw_rows in grouped.values():
        if not is_local_account(raw_rows[0].account_type):
            synced += 1
            continue
        c = Contact()
        for row in raw_rows:
            d = row.data
            kind = row.mimetype.removeprefix(_MIME)
            if kind == "name":
                c.first, c.last = d.get("data2", ""), d.get("data3", "")
                c.prefix, c.middle, c.suffix = d.get("data4", ""), d.get("data5", ""), d.get("data6", "")
                if not (c.first or c.last) and d.get("data1"):
                    c.first = d["data1"]
            elif kind == "phone_v2" and d.get("data1"):
                c.phones.append((_label(_PHONE_TYPES, d.get("data2", ""), d.get("data3", "")),
                                 d["data1"]))
            elif kind == "email_v2" and d.get("data1"):
                c.emails.append((_label(_EMAIL_TYPES, d.get("data2", ""), d.get("data3", "")),
                                 d["data1"]))
            elif kind == "organization":
                c.organization, c.job_title = d.get("data1", ""), d.get("data4", "")
                c.department = d.get("data5", "")
            elif kind == "note":
                c.note = d.get("data1", "")
            elif kind == "nickname":
                c.nickname = d.get("data1", "")
            elif kind == "website" and d.get("data1"):
                c.urls.append((None, d["data1"]))
            elif kind == "contact_event" and d.get("data2") == "3" and d.get("data1"):
                c.birthday = d["data1"]
            elif kind == "postal-address_v2" and d.get("data1"):
                c.addresses.append(Address(
                    {"1": "home", "2": "work"}.get(d.get("data2", ""), None),
                    street=d.get("data4") or d["data1"], city=d.get("data7", ""),
                    region=d.get("data8", ""), postcode=d.get("data9", "")))
        if not c.is_empty:
            contacts.append(c)
    contacts.sort(key=lambda x: x.display_name.lower())
    return contacts, synced


# --- Scanning ----------------------------------------------------------------------------


def scan(source: AndroidSource) -> AndroidScan:
    files: dict[Category, list[RemoteFile]] = {}
    seen: set[str] = set()
    for category, folders in FOLDERS.items():
        found = source.list_files([f"{SDCARD}/{folder}" for folder in folders])
        kept = []
        for remote in sorted(found, key=lambda f: f.path):
            if is_hidden(remote.relative) or remote.path in seen:
                continue
            seen.add(remote.path)
            kept.append(remote)
        files[category] = kept
    rows = source.contact_rows()
    contacts, synced = (None, 0) if rows is None else contacts_from_rows(rows)
    log.info("Old phone: %s; %s contacts on the phone, %d in syncing accounts",
             ", ".join(f"{len(v)} {k.value}" for k, v in files.items()),
             "unreadable" if contacts is None else len(contacts), synced)
    return AndroidScan(files, contacts, synced)


def stats_for(result: AndroidScan) -> dict[Category, CategoryStats]:
    stats = {}
    for spec in ANDROID_SPECS:
        if spec.category is Category.CONTACTS:
            if result.contacts is None:
                spec = UNREADABLE_CONTACTS
            count = len(result.contacts or [])
            stats[spec.category] = CategoryStats(spec, count, 0, present=count > 0)
            continue
        found = result.files.get(spec.category, [])
        stats[spec.category] = CategoryStats(spec, len(found), sum(f.size for f in found))
    return stats


# --- Planning ----------------------------------------------------------------------------


def _file_item(source: AndroidSource, remote: RemoteFile, category: Category) -> TransferItem:
    rel = PurePosixPath(remote.relative)
    item_id = f"a2a:{rel.as_posix()}"

    def prepare(staging: Path) -> Path:
        out = staging / f"a2a-{hashlib.sha1(item_id.encode()).hexdigest()[:16]}{rel.suffix}"
        return source.pull(remote, out)

    return TransferItem(item_id, category, rel.as_posix(), f"{SDCARD}/{rel.parent.as_posix()}",
                        rel.name, remote.size, prepare)


@dataclass
class AndroidSession:
    """The old Android phone, scanned and ready to plan from (the transfer's source)."""

    source: AndroidSource
    info: AndroidInfo
    result: AndroidScan
    stats: dict[Category, CategoryStats] = field(init=False)

    kind = "android"
    pc_folder = None  # Nothing was copied to the PC first, so there's nothing to delete.

    def __post_init__(self) -> None:
        self.stats = stats_for(self.result)

    @property
    def source_id(self) -> str:
        return f"android-{self.info.serial}"

    @property
    def device_name(self) -> str:
        return self.info.display_model

    def describe(self) -> tuple[str | None, str | None, str | None, str]:
        return None, self.info.display_model, self.info.android_version, "Android"

    def plan(self, selection: Selection, work_dir: Path) -> TransferPlan:
        plan = TransferPlan([])
        chosen = selection.categories
        if Category.CONTACTS in chosen and self.result.contacts:
            plan.contacts = list(self.result.contacts)
            if (item := build_contacts_item(plan.contacts, CONTACTS_FILE)) is not None:
                plan.items.append(item)
        # Small things first, photos (usually the bulk) last.
        for category in (Category.FILES, Category.VOICE_MEMOS, Category.MUSIC, Category.PHOTOS):
            if category in chosen:
                plan.items += [_file_item(self.source, f, category)
                               for f in self.result.files.get(category, [])]
        plan.locations = {c: "The same folders as on the old phone" for c in FOLDERS}
        plan.titles = {spec.category: spec.title for spec in ANDROID_SPECS}
        log.info("Android plan: %d items", len(plan.items))
        return plan

    def close(self) -> None:
        pass
