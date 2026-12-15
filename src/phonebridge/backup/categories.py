"""What's in a backup, grouped the way a user thinks about it.

Each :class:`CategorySpec` says where a kind of data lives in an iPhone backup (domain and
path). :func:`inventory` counts items and bytes per category, which feeds the "Choose what
to move" screen.

Locations are based on current iOS backups (iOS 15-18). Where Apple has moved data between
versions, every known location is listed.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import Enum

from phonebridge.backup.manifest import BackupEntry, Manifest

PHOTO_EXTENSIONS = {".heic", ".heif", ".jpg", ".jpeg", ".png", ".gif", ".dng", ".tif", ".tiff",
                    ".webp"}
VIDEO_EXTENSIONS = {".mov", ".mp4", ".m4v", ".hevc", ".avi"}
AUDIO_EXTENSIONS = {".m4a", ".caf", ".aac", ".mp3", ".wav", ".qta"}


class Category(Enum):
    PHOTOS = "photos"
    CONTACTS = "contacts"
    CALENDAR = "calendar"
    MESSAGES = "messages"
    WHATSAPP = "whatsapp"
    VOICE_MEMOS = "voice_memos"
    NOTES = "notes"
    FILES = "files"
    MUSIC = "music"  # Android to Android only: an iPhone backup has no music files.


@dataclass(frozen=True)
class Location:
    """A place in the backup: exact domain (or domain prefix) plus an optional path prefix."""

    domain: str
    path_prefix: str | None = None
    domain_is_prefix: bool = False
    extensions: frozenset[str] | None = None  # Only count these file types.

    def matches(self, entry: BackupEntry) -> bool:
        if self.domain_is_prefix:
            if not entry.domain.startswith(self.domain):
                return False
        elif entry.domain != self.domain:
            return False
        if self.path_prefix and not entry.relative_path.startswith(self.path_prefix):
            return False
        if self.extensions is not None:
            dot = entry.name.rfind(".")
            if dot < 0 or entry.name[dot:].lower() not in self.extensions:
                return False
        return True

    def query(self, manifest: Manifest) -> Iterable[BackupEntry]:
        if self.domain_is_prefix:
            rows = manifest.files(domain_prefix=self.domain, path_prefix=self.path_prefix)
        else:
            rows = manifest.files(self.domain, path_prefix=self.path_prefix)
        return (entry for entry in rows if self.matches(entry))


@dataclass(frozen=True)
class CategorySpec:
    category: Category
    title: str
    description: str
    unit: str  # What one counted item is called, e.g. "photos and videos".
    locations: tuple[Location, ...]
    # For database-backed categories the count comes from the database (phase 3+); the
    # inventory here counts files and reports whether the source database exists.
    database: tuple[str, str] | None = None  # (domain, relative path)
    limitations: str | None = None


WHATSAPP_GROUP = "AppDomainGroup-group.net.whatsapp.WhatsApp.shared"
_MEDIA = frozenset(PHOTO_EXTENSIONS | VIDEO_EXTENSIONS)

SPECS: tuple[CategorySpec, ...] = (
    CategorySpec(
        Category.PHOTOS,
        "Photos & videos",
        "Your camera roll, with original dates.",
        "photos and videos",
        (Location("CameraRollDomain", "Media/DCIM/", extensions=_MEDIA),),
        limitations=(
            "Photos that are only in iCloud (\"Optimize iPhone Storage\") aren't in a local "
            "backup. Download them to the iPhone first, or use iCloud Photos on the web."
        ),
    ),
    CategorySpec(
        Category.CONTACTS,
        "Contacts",
        "Names, numbers, emails and addresses.",
        "address book",
        (Location("HomeDomain", "Library/AddressBook/AddressBook.sqlitedb"),),
        database=("HomeDomain", "Library/AddressBook/AddressBook.sqlitedb"),
        limitations="Contacts stored only in iCloud, Google or Exchange are synced, not backed up.",
    ),
    CategorySpec(
        Category.CALENDAR,
        "Calendar",
        "Events saved on the iPhone, as a calendar file.",
        "calendar database",
        (Location("HomeDomain", "Library/Calendar/Calendar.sqlitedb"),),
        database=("HomeDomain", "Library/Calendar/Calendar.sqlitedb"),
        limitations="Google and Exchange calendars sync on their own and aren't included.",
    ),
    CategorySpec(
        Category.MESSAGES,
        "Messages",
        "Texts and iMessages, as a readable archive.",
        "message files",
        (
            Location("HomeDomain", "Library/SMS/sms.db"),
            Location("MediaDomain", "Library/SMS/Attachments/"),
        ),
        database=("HomeDomain", "Library/SMS/sms.db"),
        limitations=(
            "Android can't import iMessages into its Messages app, so these become a "
            "readable archive. Messages kept only in iCloud aren't in a local backup."
        ),
    ),
    CategorySpec(
        Category.WHATSAPP,
        "WhatsApp archive",
        "A readable copy of your chats and media.",
        "WhatsApp files",
        (
            Location(WHATSAPP_GROUP, "ChatStorage.sqlite"),
            Location(WHATSAPP_GROUP, "Message/Media/"),
        ),
        database=(WHATSAPP_GROUP, "ChatStorage.sqlite"),
        limitations=(
            "This is a readable archive. To keep using your chats in WhatsApp itself, use "
            "WhatsApp's official move, which PhoneBridge guides you through."
        ),
    ),
    CategorySpec(
        Category.VOICE_MEMOS,
        "Voice memos",
        "Your recordings, as audio files.",
        "recordings",
        (
            Location("MediaDomain", "Media/Recordings/", extensions=frozenset(AUDIO_EXTENSIONS)),
            Location("AppDomainGroup-group.com.apple.VoiceMemos.shared", "Recordings/",
                     extensions=frozenset(AUDIO_EXTENSIONS)),
        ),
    ),
    CategorySpec(
        Category.NOTES,
        "Notes",
        "Notes saved on the iPhone, as text files.",
        "notes database",
        (Location("AppDomainGroup-group.com.apple.notes", "NoteStore.sqlite"),),
        database=("AppDomainGroup-group.com.apple.notes", "NoteStore.sqlite"),
        limitations=(
            "Notes stored in iCloud aren't in a local backup. Locked notes can't be read."
        ),
    ),
    CategorySpec(
        Category.FILES,
        "Files app documents",
        "Documents saved \"On My iPhone\".",
        "documents",
        (Location("AppDomainGroup-group.com.apple.FileProvider.LocalStorage",
                  "File Provider Storage/"),),
        limitations="Files in iCloud Drive aren't in a local backup.",
    ),
)

SPEC_BY_CATEGORY = {spec.category: spec for spec in SPECS}
_OTHER_TITLES = {Category.MUSIC: "Music & ringtones"}  # Not in iPhone backups.


def category_title(category: Category) -> str:
    spec = SPEC_BY_CATEGORY.get(category)
    return spec.title if spec else _OTHER_TITLES.get(category, category.value.title())


@dataclass
class CategoryStats:
    spec: CategorySpec
    items: int = 0
    bytes: int = 0
    present: bool = False  # For database categories: the database exists in this backup.
    entries: list[BackupEntry] = field(default_factory=list, repr=False)

    @property
    def available(self) -> bool:
        return self.present or self.items > 0


def entries_for(manifest: Manifest, spec: CategorySpec) -> list[BackupEntry]:
    seen: set[str] = set()
    result = []
    for location in spec.locations:
        for entry in location.query(manifest):
            if entry.file_id not in seen:
                seen.add(entry.file_id)
                result.append(entry)
    return result


def inventory(manifest: Manifest, keep_entries: bool = False) -> dict[Category, CategoryStats]:
    """Count files and bytes for every category."""
    stats: dict[Category, CategoryStats] = {}
    for spec in SPECS:
        entries = entries_for(manifest, spec)
        item = CategoryStats(spec, items=len(entries), bytes=sum(e.size for e in entries))
        if spec.database:
            item.present = manifest.find(*spec.database) is not None
        if keep_entries:
            item.entries = entries
        stats[spec.category] = item
    return stats


def format_size(num_bytes: int) -> str:
    """Human-friendly size, e.g. ``4.2 GB`` (decimal units, as phones and Windows show)."""
    value = float(num_bytes)
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if value < 1000 or unit == "TB":
            if unit == "bytes":
                return f"{int(value)} bytes" if value != 1 else "1 byte"
            return f"{value:.1f} {unit}" if value < 10 else f"{value:.0f} {unit}"
        value /= 1000
    return f"{value:.0f} TB"  # pragma: no cover
