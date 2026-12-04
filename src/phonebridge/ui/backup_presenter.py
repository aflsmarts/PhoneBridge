"""Plain-data view models for the backup screen (unit-tested without Qt)."""

from __future__ import annotations

from dataclasses import dataclass

from phonebridge.backup.categories import Category, CategoryStats, format_size
from phonebridge.backup.reader import BackupInfo
from phonebridge.domain import guidance
from phonebridge.domain.guidance import Guidance
from phonebridge.services.backup_service import BackupPlan, BackupState


def plan_details(plan: BackupPlan, phone_name: str | None) -> list[tuple[str, str]]:
    rows = [("iPhone", phone_name or "iPhone"), ("Save to", str(plan.root))]
    if plan.estimated_bytes is not None:
        rows.append(("Space needed", f"Up to {format_size(plan.estimated_bytes)}"))
    rows.append(("Free on this PC", format_size(plan.free_bytes)))
    rows.append((
        "Encryption",
        "On. You'll need your backup password afterwards." if plan.will_encrypt else "Off",
    ))
    if plan.previous is BackupState.IN_PROGRESS:
        rows.append(("Progress", "An earlier backup was interrupted. It will carry on from there."))
    elif plan.previous is BackupState.COMPLETE:
        rows.append(("Earlier backup", "Found. Updating it only copies what has changed."))
    return rows


def plan_warning(plan: BackupPlan) -> Guidance | None:
    return None if plan.enough_space else guidance.NOT_ENOUGH_PC_SPACE


def start_label(plan: BackupPlan) -> str:
    return {
        BackupState.IN_PROGRESS: "Resume backup",
        BackupState.COMPLETE: "Update backup",
    }.get(plan.previous, "Start backup")


def backup_summary(info: BackupInfo) -> str:
    name = info.device_name or "your iPhone"
    when = info.last_backup.strftime("%d %b %Y, %H:%M") if info.last_backup else None
    text = f"Backup of {name}"
    if info.ios_version:
        text += f" (iOS {info.ios_version})"
    if when:
        text += f", made {when}"
    return text + "."


@dataclass(frozen=True)
class InventoryRow:
    category: Category
    title: str
    summary: str
    available: bool
    note: str | None


def _count(n: int, unit: str) -> str:
    return f"{n:,} {unit}"


def inventory_rows(stats: dict[Category, CategoryStats]) -> list[InventoryRow]:
    rows = []
    for item in stats.values():
        spec = item.spec
        if not item.available:
            summary = "Not in this backup"
        elif spec.database:
            summary = f"Found ({format_size(item.bytes)})"
        else:
            summary = f"{_count(item.items, spec.unit)} · {format_size(item.bytes)}"
        rows.append(InventoryRow(spec.category, spec.title, summary, item.available,
                                 spec.limitations))
    return rows
