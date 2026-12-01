"""Turns the user's choices into a concrete list of files to copy."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from phonebridge.backup.categories import Category
from phonebridge.backup.reader import Backup
from phonebridge.transfer.contacts import Contact, build_contacts_item, load_contacts
from phonebridge.transfer.models import TransferItem
from phonebridge.transfer.photos import PhotoOptions, build_photo_items
from phonebridge.transfer.whatsapp import load_chats
from phonebridge.transfer.whatsapp_archive import ArchiveSummary, archive_dir, build_whatsapp_items

# Categories that can be moved in this version. Others appear in the list as coming soon.
SUPPORTED = (Category.PHOTOS, Category.CONTACTS, Category.WHATSAPP)


@dataclass(frozen=True)
class Selection:
    categories: frozenset[Category]
    photos: PhotoOptions = field(default_factory=PhotoOptions)


@dataclass
class TransferPlan:
    items: list[TransferItem]
    contacts: list[Contact] = field(default_factory=list)
    whatsapp: ArchiveSummary | None = None

    @property
    def total_bytes(self) -> int:
        return sum(i.estimated_bytes for i in self.items)

    def count(self, category: Category) -> int:
        return sum(1 for i in self.items if i.category is category)

    def bytes_for(self, category: Category) -> int:
        return sum(i.estimated_bytes for i in self.items if i.category is category)


def build_plan(backup: Backup, selection: Selection, work_dir: Path) -> TransferPlan:
    items: list[TransferItem] = []
    contacts: list[Contact] = []
    if Category.CONTACTS in selection.categories:
        contacts = load_contacts(backup, work_dir / "contacts")
        item = build_contacts_item(contacts)
        if item is not None:
            items.append(item)
    if Category.PHOTOS in selection.categories:
        items.extend(build_photo_items(backup, selection.photos))
    whatsapp = None
    if Category.WHATSAPP in selection.categories:
        chats = load_chats(backup, work_dir / "whatsapp")
        if chats:
            info = backup.info
            source = info.device_name or "iPhone"
            wa_items, whatsapp = build_whatsapp_items(
                backup, chats, work_dir, source, archive_dir(info.device_name, info.last_backup))
            items.extend(wa_items)
    return TransferPlan(items, contacts, whatsapp)
