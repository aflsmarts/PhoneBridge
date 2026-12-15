"""iPhone calendar (``Calendar.sqlitedb``) to a standard iCalendar (.ics) file.

Tables used: ``CalendarItem`` (events), ``Calendar`` (names), ``Location``, ``Recurrence``
and ``Alarm``. Dates are seconds since 2001-01-01 UTC. All-day events are stored at midnight
in a "floating" time zone and are written as whole days. Changed single occurrences of
repeating events are written as overrides of the series (``RECURRENCE-ID``).

Only events stored on the iPhone are in the backup; Google, Exchange and iCloud calendars
sync by themselves and come back when the account is added on Android.

Output is deterministic (no "now" timestamps), so a second run finds the same file.
"""

from __future__ import annotations

import logging
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from phonebridge.transfer.contacts import _fold

log = logging.getLogger(__name__)

CALENDAR_DB = ("HomeDomain", "Library/Calendar/Calendar.sqlitedb")
APPLE_EPOCH = datetime(2001, 1, 1, tzinfo=timezone.utc)
CALENDAR_DEST_DIR = "/sdcard/Download/PhoneBridge"
CALENDAR_FILE_NAME = "iPhone calendar.ics"

_FREQ = {1: "DAILY", 2: "WEEKLY", 3: "MONTHLY", 4: "YEARLY"}


@dataclass
class Event:
    uid: str
    summary: str
    start: datetime
    end: datetime | None
    all_day: bool
    calendar: str = ""
    location: str = ""
    description: str = ""
    url: str = ""
    rrule: str = ""
    alarms_minutes: list[int] = field(default_factory=list)  # Minutes before start.
    recurrence_id: datetime | None = None  # Set on a changed occurrence of a series.


def _when(value: object) -> datetime | None:
    try:
        return APPLE_EPOCH + timedelta(seconds=float(value))
    except (TypeError, ValueError, OverflowError):
        return None


def _cols(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def _pick(cols: set[str], wanted: list[str]) -> str:
    return ", ".join(c if c in cols else f"NULL AS {c}" for c in wanted)


def read_events(db_path: Path) -> list[Event]:
    uri = f"{db_path.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "CalendarItem" not in tables:
            return []
        calendars = {}
        if "Calendar" in tables:
            calendars = {rowid: str(title or "") for rowid, title in
                         conn.execute("SELECT ROWID, title FROM Calendar")}
        locations = {}
        if "Location" in tables:
            cols = _cols(conn, "Location")
            for rowid, title, address in conn.execute(
                f"SELECT {_pick(cols, ['ROWID', 'title', 'address'])} FROM Location"
            ):
                parts = [str(p).strip() for p in (title, address) if p and str(p).strip()]
                locations[rowid] = ", ".join(dict.fromkeys(parts))
        rules: dict[int, str] = {}
        if "Recurrence" in tables:
            cols = _cols(conn, "Recurrence")
            sel = _pick(cols, ["owner_id", "frequency", "interval", "count", "end_date"])
            for owner, freq, interval, count, end in conn.execute(f"SELECT {sel} FROM Recurrence"):
                if freq not in _FREQ:
                    continue
                rule = f"FREQ={_FREQ[freq]}"
                if interval and int(interval) > 1:
                    rule += f";INTERVAL={int(interval)}"
                if count and int(count) > 0:
                    rule += f";COUNT={int(count)}"
                elif (until := _when(end)) is not None:
                    rule += f";UNTIL={until:%Y%m%dT%H%M%SZ}"
                rules[owner] = rule
        alarms: dict[int, list[int]] = {}
        if "Alarm" in tables:
            cols = _cols(conn, "Alarm")
            sel = _pick(cols, ["calendaritem_owner_id", "trigger_interval"])
            for owner, trigger in conn.execute(f"SELECT {sel} FROM Alarm"):
                if owner is not None and trigger is not None:
                    alarms.setdefault(owner, []).append(max(0, int(-float(trigger) // 60)))

        cols = _cols(conn, "CalendarItem")
        sel = _pick(cols, ["ROWID", "UUID", "unique_identifier", "summary", "start_date",
                           "end_date", "all_day", "calendar_id", "location_id", "description",
                           "url", "orig_item_id", "orig_date", "hidden", "entity_type"])
        uid_by_row: dict[int, str] = {}
        rows = list(conn.execute(f"SELECT {sel} FROM CalendarItem ORDER BY start_date, ROWID"))
        for row in rows:
            rowid, uuid, unique = row[0], row[1], row[2]
            uid_by_row[rowid] = str(unique or uuid or f"phonebridge-{rowid}")
        events = []
        for (rowid, _uuid, _unique, summary, start, end, all_day, calendar_id, location_id,
             description, url, orig_item, orig_date, hidden, entity_type) in rows:
            if hidden or (entity_type not in (None, 2) and entity_type != 2):
                continue  # Reminders and hidden items aren't calendar events.
            start_at = _when(start)
            if start_at is None:
                continue
            uid = uid_by_row.get(orig_item, uid_by_row[rowid]) if orig_item else uid_by_row[rowid]
            events.append(Event(
                uid=uid, summary=str(summary or "").strip() or "(No title)", start=start_at,
                end=_when(end), all_day=bool(all_day), calendar=calendars.get(calendar_id, ""),
                location=locations.get(location_id, ""), description=str(description or ""),
                url=str(url or ""), rrule=rules.get(rowid, "") if not orig_item else "",
                alarms_minutes=sorted(alarms.get(rowid, [])),
                recurrence_id=_when(orig_date) if orig_item else None,
            ))
    log.info("Read %d calendar events", len(events))
    return events


def _escape(text: str) -> str:
    return (text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\\n").replace("\n", "\\n"))


def _date_line(name: str, when: datetime, all_day: bool) -> str:
    if all_day:
        # Stored as midnight in a floating zone; the UTC date is the intended day.
        return f"{name};VALUE=DATE:{when.astimezone(timezone.utc):%Y%m%d}"
    return f"{name}:{when.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}"


def to_ics(events: list[Event], stamp: datetime) -> str:
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//PhoneBridge//iPhone calendar//EN",
             "CALSCALE:GREGORIAN", "X-WR-CALNAME:iPhone calendar"]
    dtstamp = f"DTSTAMP:{stamp.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}"
    for event in events:
        lines += ["BEGIN:VEVENT", f"UID:{_escape(event.uid)}", dtstamp,
                  _date_line("DTSTART", event.start, event.all_day)]
        end = event.end
        if event.all_day:
            # iCalendar's all-day end date is exclusive.
            last = (end or event.start).astimezone(timezone.utc).date()
            first = event.start.astimezone(timezone.utc).date()
            exclusive = max(last, first) + (timedelta(days=1) if end is None or last <= first
                                            or end.astimezone(timezone.utc).time() != datetime.min.time()
                                            else timedelta())
            lines.append(f"DTEND;VALUE=DATE:{exclusive:%Y%m%d}")
        elif end is not None and end >= event.start:
            lines.append(_date_line("DTEND", end, False))
        if event.recurrence_id is not None:
            lines.append(_date_line("RECURRENCE-ID", event.recurrence_id, event.all_day))
        lines.append("SUMMARY:" + _escape(event.summary))
        if event.location:
            lines.append("LOCATION:" + _escape(event.location))
        if event.description:
            lines.append("DESCRIPTION:" + _escape(event.description))
        if event.url:
            lines.append("URL:" + event.url.replace("\n", ""))
        if event.calendar:
            lines.append("CATEGORIES:" + _escape(event.calendar))
        if event.rrule:
            lines.append("RRULE:" + event.rrule)
        for minutes in event.alarms_minutes:
            lines += ["BEGIN:VALARM", "ACTION:DISPLAY", "DESCRIPTION:Reminder",
                      f"TRIGGER:-PT{minutes}M", "END:VALARM"]
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"


def load_events(backup, work_dir: Path) -> list[Event]:
    entry = backup.manifest.find(*CALENDAR_DB)
    if entry is None:
        return []
    work_dir.mkdir(parents=True, exist_ok=True)
    db = work_dir / "Calendar.sqlitedb"
    db.unlink(missing_ok=True)
    backup.extract(entry, db)
    try:
        return read_events(db)
    finally:
        db.unlink(missing_ok=True)


def build_calendar_item(data: bytes, count: int):
    """The .ics from :func:`to_ics` as one item (None when there are no events)."""
    from phonebridge.backup.categories import Category
    from phonebridge.transfer.models import TransferItem

    if not data or count <= 0:
        return None

    def prepare(staging: Path) -> Path:
        path = staging / "calendar.ics"
        path.unlink(missing_ok=True)
        path.write_bytes(data)
        return path

    return TransferItem(
        item_id="calendar:ics", category=Category.CALENDAR, label=f"{count:,} calendar events",
        dest_dir=CALENDAR_DEST_DIR, dest_name=CALENDAR_FILE_NAME, estimated_bytes=len(data),
        prepare=prepare, note=f"{count:,} events saved as a calendar file",
    )
