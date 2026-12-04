import pytest

from phonebridge.backup.categories import Category, format_size, inventory
from phonebridge.backup.reader import open_backup
from tests.backup_factory import SAMPLE_FILES, FakeFile, make_backup


def test_inventory_counts(tmp_path):
    folder = make_backup(tmp_path / "b", SAMPLE_FILES)
    with open_backup(folder) as backup:
        stats = inventory(backup.manifest)

    photos = stats[Category.PHOTOS]
    assert photos.items == 2  # HEIC + MOV; .AAE sidecar and Photos.sqlite excluded
    assert photos.bytes == 400 + 3000

    assert stats[Category.CONTACTS].present
    assert stats[Category.MESSAGES].present
    assert stats[Category.MESSAGES].items == 2  # sms.db + one attachment
    assert stats[Category.WHATSAPP].present and stats[Category.WHATSAPP].items == 2
    assert stats[Category.VOICE_MEMOS].items == 1
    assert stats[Category.FILES].items == 1
    assert not stats[Category.CALENDAR].available
    assert not stats[Category.NOTES].available


def test_inventory_empty_backup(tmp_path):
    folder = make_backup(tmp_path / "b", [FakeFile("HomeDomain", "Library/Preferences/x.plist")])
    with open_backup(folder) as backup:
        stats = inventory(backup.manifest)
    assert not any(s.available for s in stats.values())


@pytest.mark.parametrize("value, text", [
    (0, "0 bytes"), (1, "1 byte"), (999, "999 bytes"), (1500, "1.5 KB"),
    (4_200_000_000, "4.2 GB"), (250_000_000, "250 MB"),
])
def test_format_size(value, text):
    assert format_size(value) == text
