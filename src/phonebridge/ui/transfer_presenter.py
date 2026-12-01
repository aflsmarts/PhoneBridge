"""Plain-data view models for the choose, review, transfer and results screens."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from phonebridge.backup.categories import Category, CategoryStats, category_title, format_size
from phonebridge.domain.devices import AndroidInfo
from phonebridge.transfer.calendar import CALENDAR_DEST_DIR
from phonebridge.transfer.contacts import CONTACTS_DEST_DIR
from phonebridge.transfer.documents import FILES_DEST, NOTES_DEST, VOICE_DEST
from phonebridge.transfer.models import ItemStatus, Progress, TransferReport
from phonebridge.transfer.photos import DEST_DIR as PHOTOS_DEST
from phonebridge.transfer.photos import NATIVE_HEIC_MIN_SDK, PhotoOptions
from phonebridge.transfer.plan import TransferPlan


@dataclass(frozen=True)
class ChoiceRow:
    category: Category
    title: str
    summary: str
    note: str | None
    available: bool  # Present in the backup.
    default_checked: bool


def choice_rows(stats: dict[Category, CategoryStats],
                source_kind: str = "iphone-backup") -> list[ChoiceRow]:
    rows = []
    for item in stats.values():
        spec = item.spec
        if not item.available:
            summary = "Not in this backup" if source_kind == "iphone-backup" else "None on this phone"
        elif spec.database:
            summary = "Found in the backup"
        elif not item.bytes:
            summary = f"{item.items:,} {spec.unit}"
        else:
            summary = f"{item.items:,} {spec.unit} · {format_size(item.bytes)}"
        rows.append(ChoiceRow(spec.category, spec.title, summary, spec.limitations,
                              item.available, item.available))
    return rows


def heic_hint(android: AndroidInfo | None) -> str:
    sdk = android.sdk if android else None
    if sdk is None:
        return "Recommended unless you know your phone opens HEIC photos."
    if sdk >= NATIVE_HEIC_MIN_SDK:
        return "Your Android phone can open HEIC photos, so this is optional."
    return "Recommended: your Android version can't reliably open HEIC photos."


@dataclass(frozen=True)
class ReviewRow:
    title: str
    detail: str


def shown(folder: str) -> str:
    """``/sdcard/Documents/iPhone Notes`` -> ``Documents > iPhone Notes`` (as Files shows it)."""
    return folder.replace("/sdcard/", "", 1).replace("/", " > ")


def _plural(count: int, one: str, many: str | None = None) -> str:
    return f"{count:,} {one if count == 1 else (many or one + 's')}"


def _archive_detail(summary, size: int, what: str) -> str:
    detail = (f"{_plural(summary.chats, what)}, {_plural(summary.messages, 'message')} and "
              f"{_plural(summary.media_files, 'attachment')}, about {format_size(size)}, as a "
              f"readable archive in {shown(summary.folder)}.")
    if summary.media_missing:
        detail += (f" {_plural(summary.media_missing, 'attachment')} "
                   f"{'isn' if summary.media_missing == 1 else 'aren'}'t in the iPhone backup; "
                   "the chats say where they were.")
    return detail


def _same_folder_rows(plan: TransferPlan) -> list[ReviewRow]:
    """Android to Android: files keep the old phone's folders."""
    rows = []
    if plan.contacts:
        rows.append(ReviewRow(plan.titles.get(Category.CONTACTS, "Contacts"), (
            f"{_plural(len(plan.contacts), 'contact')}, saved to {shown(CONTACTS_DEST_DIR)} on "
            "the new phone. You'll confirm the import on the phone. Contacts in your Google "
            "account come back by themselves when you sign in.")))
    for category in (Category.FILES, Category.VOICE_MEMOS, Category.MUSIC, Category.PHOTOS):
        count = plan.count(category)
        if count:
            rows.append(ReviewRow(plan.titles.get(category, category_title(category)), (
                f"{_plural(count, 'file')}, about {format_size(plan.bytes_for(category))}, into "
                "the same folders as on the old phone.")))
    return rows


def review_rows(plan: TransferPlan, options: PhotoOptions) -> list[ReviewRow]:
    """One row per category, in the order they'll be copied."""
    if plan.locations:
        return _same_folder_rows(plan)
    rows = []
    if plan.contacts:
        rows.append(ReviewRow(
            "Contacts",
            f"{_plural(len(plan.contacts), 'contact')}, saved to {shown(CONTACTS_DEST_DIR)} on "
            "the Android phone. You'll confirm the import on the phone.",
        ))
    if plan.calendar_events:
        rows.append(ReviewRow(
            "Calendar",
            f"{_plural(plan.calendar_events, 'event')}, saved as a calendar file in "
            f"{shown(CALENDAR_DEST_DIR)}. You'll add them to your calendar on the phone.",
        ))
    if plan.notes or plan.locked_notes:
        detail = f"{_plural(plan.notes, 'note')} as text files in {shown(NOTES_DEST)}."
        if plan.locked_notes:
            detail += (f" {_plural(plan.locked_notes, 'locked note')} can't be read without "
                       "the password and will be left out.")
        rows.append(ReviewRow("Notes", detail))
    voice = plan.count(Category.VOICE_MEMOS)
    if voice:
        rows.append(ReviewRow("Voice memos", (
            f"{_plural(voice, 'recording')}, about {format_size(plan.bytes_for(Category.VOICE_MEMOS))}, "
            f"to {shown(VOICE_DEST)}.")))
    files = plan.count(Category.FILES)
    if files:
        rows.append(ReviewRow("Files app documents", (
            f"{_plural(files, 'document')}, about {format_size(plan.bytes_for(Category.FILES))}, "
            f"to {shown(FILES_DEST)}, keeping their folders.")))
    if plan.messages is not None:
        rows.append(ReviewRow("Messages", _archive_detail(
            plan.messages, plan.bytes_for(Category.MESSAGES), "conversation")))
    if plan.whatsapp is not None:
        rows.append(ReviewRow("WhatsApp", _archive_detail(
            plan.whatsapp, plan.bytes_for(Category.WHATSAPP), "chat")))
    photos = [i for i in plan.items if i.category is Category.PHOTOS]
    if photos:
        extras = []
        if options.heic_to_jpg:
            extras.append("HEIC converted to JPG")
        if options.prefer_edited:
            extras.append("edited versions" + (" plus originals" if options.keep_originals_too else ""))
        if options.include_live_motion:
            extras.append("Live Photo clips included")
        if options.convert_videos:
            extras.append("videos converted for older phones")
        if options.date_from or options.date_to:
            start = options.date_from.isoformat() if options.date_from else "the start"
            end = options.date_to.isoformat() if options.date_to else "today"
            extras.append(f"taken between {start} and {end}")
        detail = (f"{_plural(len(photos), 'file')}, about {format_size(plan.bytes_for(Category.PHOTOS))}, "
                  f"to {shown(PHOTOS_DEST)}")
        if extras:
            detail += " (" + ", ".join(extras) + ")"
        rows.append(ReviewRow("Photos & videos", detail + "."))
    return rows


_PLAIN_FOLDERS = {
    Category.PHOTOS: PHOTOS_DEST,
    Category.CONTACTS: CONTACTS_DEST_DIR,
    Category.CALENDAR: CALENDAR_DEST_DIR,
    Category.VOICE_MEMOS: VOICE_DEST,
    Category.NOTES: NOTES_DEST,
    Category.FILES: FILES_DEST,
}


def where_rows(plan: TransferPlan | None, report: TransferReport) -> list[ReviewRow]:
    """Where each category ended up on the Android phone (only what's actually there)."""
    there = {r.category for r in report.results if r.status is not ItemStatus.FAILED}
    archives = {Category.MESSAGES: plan.messages if plan else None,
                Category.WHATSAPP: plan.whatsapp if plan else None}
    rows = []
    for category in Category:
        if category not in there:
            continue
        if plan and category in plan.locations:
            where = plan.locations[category]
        elif category in archives:
            summary = archives[category]
            if summary is None:
                continue
            where = f"{shown(summary.folder)} (open index.html)"
        else:
            where = shown(_PLAIN_FOLDERS[category])
        if category is Category.NOTES and plan and plan.locked_notes:
            where += (f". {_plural(plan.locked_notes, 'locked note')} weren't copied: remove "
                      "the lock on the iPhone and run PhoneBridge again to bring them over")
            if plan.locked_notes == 1:
                where = where.replace("weren't", "wasn't")
        rows.append(ReviewRow(plan.titles.get(category) if plan and category in plan.titles
                              else category_title(category), where))
    return rows


def space_line(plan: TransferPlan, free: int | None) -> str:
    needed = format_size(plan.total_bytes)
    if free is None:
        return f"Needs about {needed} on the Android phone."
    return f"Needs about {needed}; the Android phone has {format_size(free)} free."


def progress_text(progress: Progress) -> str:
    return (f"{progress.done_items:,} of {progress.total_items:,} items · "
            f"{format_size(progress.done_bytes)} of {format_size(progress.total_bytes)}")


def eta_text(fraction: float, elapsed_seconds: float) -> str:
    if fraction <= 0.02 or elapsed_seconds < 5:
        return "Working out how long this will take…"
    remaining = elapsed_seconds * (1 - fraction) / fraction
    if remaining < 60:
        return "Less than a minute left"
    minutes = round(remaining / 60)
    if minutes < 60:
        return f"About {minutes} minute{'s' if minutes != 1 else ''} left"
    hours, mins = divmod(minutes, 60)
    return f"About {hours} h {mins:02d} min left"


@dataclass(frozen=True)
class ResultsModel:
    headline: str
    subline: str
    copied: int
    skipped: int
    failed: int
    failures: list[tuple[str, str]]  # (item, reason)
    skip_reasons: list[tuple[str, int]]  # (reason, count)


def results_model(report: TransferReport) -> ResultsModel:
    failures = [(r.label, r.reason) for r in report.failed]
    reasons = Counter(r.reason or "Skipped" for r in report.skipped)
    if report.interrupted:
        headline = "Transfer paused"
        subline = ("The Android phone was disconnected or ran out of space. Everything below is "
                   "on the phone; go back and resume to copy the rest.")
    elif report.cancelled:
        headline = "Transfer stopped"
        subline = "You stopped the transfer. Everything copied so far is on the Android phone."
    elif failures:
        headline = f"Done, but {len(failures):,} item{'s' if len(failures) != 1 else ''} couldn't be copied"
        subline = "Everything else is on the Android phone. The reasons are listed below."
    else:
        headline = "All done"
        subline = "Everything you chose is on the Android phone, and every file was checked."
    return ResultsModel(headline, subline, len(report.copied), len(report.skipped),
                        len(failures), failures, reasons.most_common())


def resume_note(done_before: int, total: int) -> str | None:
    """Shown on the review screen when an earlier transfer got part of the way."""
    if done_before <= 0:
        return None
    if done_before >= total:
        return "Everything here was already copied in an earlier run; nothing new to copy."
    return (f"{done_before:,} of {total:,} items were already copied in an earlier run. "
            "PhoneBridge carries on with the rest.")


def device_line(name: str | None, model: str | None, version: str | None, os_name: str) -> str:
    parts = [p for p in (name, model) if p]
    text = " · ".join(dict.fromkeys(parts)) or ("iPhone" if os_name == "iOS" else "Android phone")
    return f"{text} ({os_name} {version})" if version else text


def backup_note(folder: str) -> str:
    return (f"The backup PhoneBridge made is still on this PC, in {folder}. Keep it until "
            "you've checked everything on the Android phone. Deleting it frees up space and "
            "doesn't touch either phone.")
