"""Plain-data view models for the choose, review, transfer and results screens."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from phonebridge.backup.categories import Category, CategoryStats, format_size
from phonebridge.domain.devices import AndroidInfo
from phonebridge.transfer.models import Progress, TransferReport
from phonebridge.transfer.photos import NATIVE_HEIC_MIN_SDK, PhotoOptions
from phonebridge.transfer.plan import SUPPORTED, TransferPlan


@dataclass(frozen=True)
class ChoiceRow:
    category: Category
    title: str
    summary: str
    note: str | None
    available: bool  # Present in the backup.
    supported: bool  # Can be moved in this version.
    default_checked: bool


def choice_rows(stats: dict[Category, CategoryStats]) -> list[ChoiceRow]:
    rows = []
    for item in stats.values():
        spec = item.spec
        supported = spec.category in SUPPORTED
        if not item.available:
            summary = "Not in this backup"
        elif spec.database:
            summary = "Found in the backup"
        else:
            summary = f"{item.items:,} {spec.unit} · {format_size(item.bytes)}"
        if item.available and not supported:
            summary += " · coming in a later version"
        rows.append(ChoiceRow(spec.category, spec.title, summary, spec.limitations,
                              item.available, supported, item.available and supported))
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


def review_rows(plan: TransferPlan, options: PhotoOptions) -> list[ReviewRow]:
    rows = []
    if plan.contacts:
        rows.append(ReviewRow(
            "Contacts",
            f"{len(plan.contacts):,} contacts, saved to Download/PhoneBridge on the Android "
            "phone. You'll confirm the import on the phone.",
        ))
    if plan.whatsapp is not None:
        wa = plan.whatsapp
        detail = (f"{wa.chats:,} chats, {wa.messages:,} messages and {wa.media_files:,} "
                  f"attachments, about {format_size(plan.bytes_for(Category.WHATSAPP))}, as a "
                  f"readable archive in {wa.folder.replace('/sdcard/', '', 1)}.")
        if wa.media_missing:
            detail += (f" {wa.media_missing:,} attachments aren't in the iPhone backup; "
                       "the chats say where they were.")
        rows.append(ReviewRow("WhatsApp", detail))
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
        detail = (f"{len(photos):,} files, about {format_size(plan.bytes_for(Category.PHOTOS))}, "
                  "to DCIM/FromiPhone")
        if extras:
            detail += " (" + ", ".join(extras) + ")"
        rows.append(ReviewRow("Photos & videos", detail + "."))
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
