"""Turns the user's choices into a concrete list of files to copy."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from phonebridge.backup.categories import Category
from phonebridge.backup.reader import Backup
from phonebridge.transfer.calendar import build_calendar_item, load_events, to_ics
from phonebridge.transfer.contacts import Contact, build_contacts_item, load_contacts
from phonebridge.transfer.documents import (
    build_files_items,
    build_note_items,
    build_voice_memo_items,
    load_notes,
)
from phonebridge.transfer.messages import load_message_chats
from phonebridge.transfer.models import TransferItem
from phonebridge.transfer.photos import PhotoOptions, build_photo_items
from phonebridge.transfer.whatsapp import load_chats
from phonebridge.transfer.whatsapp_archive import (
    MESSAGES_STYLE,
    WHATSAPP_STYLE,
    ArchiveSummary,
    archive_dir,
    build_archive_items,
)

log = logging.getLogger(__name__)

@dataclass(frozen=True)
class Selection:
    categories: frozenset[Category]
    photos: PhotoOptions = field(default_factory=PhotoOptions)


@dataclass
class TransferPlan:
    items: list[TransferItem]
    contacts: list[Contact] = field(default_factory=list)
    whatsapp: ArchiveSummary | None = None
    messages: ArchiveSummary | None = None
    calendar_events: int = 0
    calendar_file: bytes = b""  # The .ics, so a copy can also be saved on the PC.
    # Where each category goes, when it isn't PhoneBridge's usual folder (Android to Android
    # keeps the old phone's folders).
    locations: dict[Category, str] = field(default_factory=dict)
    titles: dict[Category, str] = field(default_factory=dict)  # Category names for this source.
    notes: int = 0
    locked_notes: int = 0

    @property
    def total_bytes(self) -> int:
        return sum(i.estimated_bytes for i in self.items)

    def count(self, category: Category) -> int:
        return sum(1 for i in self.items if i.category is category)

    def bytes_for(self, category: Category) -> int:
        return sum(i.estimated_bytes for i in self.items if i.category is category)


def build_plan(backup: Backup, selection: Selection, work_dir: Path) -> TransferPlan:
    """Small, quick items first (contacts, calendar, notes), then the big ones."""
    chosen = selection.categories
    plan = TransferPlan([])
    info = backup.info
    source = info.device_name or "iPhone"
    stamp = info.last_backup or datetime(2001, 1, 1, tzinfo=timezone.utc)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)

    contacts: list[Contact] = []
    if Category.CONTACTS in chosen or Category.MESSAGES in chosen:
        contacts = load_contacts(backup, work_dir / "contacts")  # Also names message threads.
    if Category.CONTACTS in chosen:
        plan.contacts = contacts
        if (item := build_contacts_item(contacts)) is not None:
            plan.items.append(item)
    if Category.CALENDAR in chosen:
        events = load_events(backup, work_dir / "calendar")
        plan.calendar_events = len(events)
        plan.calendar_file = to_ics(events, stamp).encode("utf-8") if events else b""
        if (item := build_calendar_item(plan.calendar_file, len(events))) is not None:
            plan.items.append(item)
    if Category.NOTES in chosen:
        notes = load_notes(backup, work_dir / "notes")
        note_items, plan.locked_notes = build_note_items(notes)
        plan.notes = len(note_items)
        plan.items.extend(note_items)
    if Category.VOICE_MEMOS in chosen:
        plan.items.extend(build_voice_memo_items(backup, work_dir / "voice"))
    if Category.FILES in chosen:
        plan.items.extend(build_files_items(backup))
    if Category.MESSAGES in chosen:
        chats = load_message_chats(backup, work_dir / "messages", contacts)
        if chats:
            dest = archive_dir(info.device_name, info.last_backup, MESSAGES_STYLE.root)
            items, plan.messages = build_archive_items(backup, chats, work_dir, source, dest,
                                                       MESSAGES_STYLE)
            plan.items.extend(items)
    if Category.WHATSAPP in chosen:
        chats = load_chats(backup, work_dir / "whatsapp")
        if chats:
            dest = archive_dir(info.device_name, info.last_backup, WHATSAPP_STYLE.root)
            items, plan.whatsapp = build_archive_items(backup, chats, work_dir, source, dest,
                                                       WHATSAPP_STYLE)
            plan.items.extend(items)
    if Category.PHOTOS in chosen:
        plan.items.extend(build_photo_items(backup, selection.photos))
    log.info("Plan: %d items", len(plan.items))
    return plan
