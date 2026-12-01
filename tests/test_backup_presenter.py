from pathlib import Path

from phonebridge.backup.categories import SPEC_BY_CATEGORY, Category, CategoryStats
from phonebridge.domain import guidance
from phonebridge.services.backup_service import BackupPlan, BackupState
from phonebridge.ui.backup_presenter import (
    inventory_rows,
    plan_details,
    plan_warning,
    start_label,
)


def plan(**kw):
    base = dict(udid="U", root=Path("C:/work"), will_encrypt=False, resume=False,
                previous=BackupState.NONE, estimated_bytes=2_000_000_000,
                free_bytes=50_000_000_000)
    base.update(kw)
    return BackupPlan(**base)


def test_plan_details_and_labels():
    rows = dict(plan_details(plan(will_encrypt=True), "Dana's iPhone"))
    assert rows["iPhone"] == "Dana's iPhone"
    assert rows["Space needed"] == "Up to 2.0 GB"
    assert rows["Free on this PC"] == "50 GB"
    assert rows["Encryption"].startswith("On")
    assert start_label(plan()) == "Start backup"
    assert start_label(plan(resume=True, previous=BackupState.IN_PROGRESS)) == "Resume backup"
    assert start_label(plan(resume=True, previous=BackupState.COMPLETE)) == "Update backup"
    assert "interrupted" in dict(plan_details(plan(previous=BackupState.IN_PROGRESS), None))["Progress"]


def test_space_warning():
    assert plan_warning(plan()) is None
    assert plan_warning(plan(free_bytes=1)) is guidance.NOT_ENOUGH_PC_SPACE


def test_inventory_rows():
    stats = {
        Category.PHOTOS: CategoryStats(SPEC_BY_CATEGORY[Category.PHOTOS], items=1234, bytes=4_200_000_000),
        Category.CONTACTS: CategoryStats(SPEC_BY_CATEGORY[Category.CONTACTS], items=1, bytes=2_000_000, present=True),
        Category.NOTES: CategoryStats(SPEC_BY_CATEGORY[Category.NOTES]),
    }
    rows = {r.category: r for r in inventory_rows(stats)}
    assert rows[Category.PHOTOS].summary == "1,234 photos and videos \u00b7 4.2 GB"
    assert rows[Category.CONTACTS].summary == "Found (2.0 MB)"
    assert rows[Category.NOTES].summary == "Not in this backup"
    assert rows[Category.NOTES].available is False
    assert "iCloud" in rows[Category.PHOTOS].note
