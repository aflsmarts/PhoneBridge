"""View models for the choose, review, transfer and results screens."""

from phonebridge.backup.categories import SPEC_BY_CATEGORY, Category, CategoryStats
from phonebridge.domain.devices import AndroidInfo, AndroidStatus
from phonebridge.transfer.models import ItemResult, ItemStatus, Progress, TransferReport
from phonebridge.ui.transfer_presenter import (
    choice_rows,
    device_line,
    eta_text,
    heic_hint,
    progress_text,
    results_model,
    resume_note,
)


def stats(**counts):
    return {c: CategoryStats(SPEC_BY_CATEGORY[c], items=counts.get(c.value, 0))
            for c in (Category.PHOTOS, Category.CONTACTS, Category.MESSAGES)}


def test_choice_rows_tick_what_is_in_the_backup():
    rows = {r.category: r for r in choice_rows(stats(photos=120, messages=3))}
    assert rows[Category.PHOTOS].default_checked
    assert "120" in rows[Category.PHOTOS].summary
    assert not rows[Category.CONTACTS].available and not rows[Category.CONTACTS].default_checked
    assert rows[Category.MESSAGES].default_checked  # Found in the backup.
    assert rows[Category.MESSAGES].summary == "Found in the backup"


def test_heic_hint_by_android_version():
    old = AndroidInfo("s", AndroidStatus.READY, sdk=28)
    new = AndroidInfo("s", AndroidStatus.READY, sdk=34)
    assert "Recommended" in heic_hint(old)
    assert "optional" in heic_hint(new)
    assert "Recommended" in heic_hint(None)


def test_progress_and_eta():
    assert progress_text(Progress(3, 10, 2_000_000, 10_000_000, "x")) == "3 of 10 items · 2.0 MB of 10 MB"
    assert "Working out" in eta_text(0.01, 100)
    assert eta_text(0.5, 20) == "Less than a minute left"
    assert eta_text(0.5, 600) == "About 10 minutes left"
    assert eta_text(0.1, 3600) == "About 9 h 00 min left"


def _result(status, reason="", label="x"):
    return ItemResult("id", label, Category.PHOTOS, status, reason)


def test_results_headlines():
    ok = TransferReport([_result(ItemStatus.COPIED)])
    assert results_model(ok).headline == "All done"
    bad = TransferReport([_result(ItemStatus.COPIED), _result(ItemStatus.FAILED, "broken", "a.jpg")])
    model = results_model(bad)
    assert model.headline.startswith("Done, but 1 item ")
    assert model.failures == [("a.jpg", "broken")]
    assert results_model(TransferReport(cancelled=True)).headline == "Transfer stopped"
    assert results_model(TransferReport(interrupted=True)).headline == "Transfer paused"


def test_skip_reasons_are_grouped():
    report = TransferReport([_result(ItemStatus.SKIPPED, "Already on the phone")] * 3)
    assert results_model(report).skip_reasons == [("Already on the phone", 3)]


def test_resume_note_and_device_line():
    assert resume_note(0, 10) is None
    assert "3 of 10" in resume_note(3, 10)
    assert "nothing new" in resume_note(10, 10)
    assert device_line(None, "Pixel 6a", "14", "Android") == "Pixel 6a (Android 14)"
    assert device_line("Sam's iPhone", None, None, "iOS") == "Sam's iPhone"
