"""Choosing and preparing photos and videos from a (simulated, but real-format) backup."""

from datetime import date

import pytest

from phonebridge.backup.reader import PlainBackup, read_backup_info
from phonebridge.simulator.iphone import cached_library, write_backup
from phonebridge.transfer.photos import PhotoOptions, build_photo_items, collect_assets


@pytest.fixture(scope="module")
def backup(tmp_path_factory):
    folder = tmp_path_factory.mktemp("backup")
    write_backup(folder, cached_library(), encrypted=False)
    opened = PlainBackup(read_backup_info(folder))
    yield opened
    opened.close()


def names(items):
    return [i.dest_name for i in items]


def test_assets_group_live_photos_and_edits(backup):
    assets = {(a.folder, a.stem): a for a in collect_assets(backup)}
    assert assets[("100APPLE", "IMG_0006")].is_live_photo
    assert assets[("100APPLE", "IMG_0007")].edited is not None
    assert assets[("100APPLE", "IMG_0008")].is_video
    assert ("100APPLE", "IMG_0007.AAE") not in assets


def test_defaults_for_old_android_convert_heic(backup):
    items = build_photo_items(backup, PhotoOptions.defaults_for(28))
    assert "IMG_0001.jpg" in names(items) and "IMG_0001 (2).jpg" in names(items)
    assert not any(n.lower().endswith(".heic") for n in names(items))
    assert not any(n.lower().endswith(".aae") for n in names(items))
    assert "IMG_0006_live.MOV" not in names(items)


def test_modern_android_keeps_heic_and_original_case(backup):
    items = build_photo_items(backup, PhotoOptions.defaults_for(34))
    assert "IMG_0003.HEIC" in names(items)


def test_unknown_android_version_converts_to_be_safe():
    assert PhotoOptions.defaults_for(None).heic_to_jpg


def test_photos_only_or_videos_only(backup):
    photos = build_photo_items(backup, PhotoOptions(include_videos=False))
    assert not any(n.upper().endswith((".MOV", ".MP4")) for n in names(photos))
    videos = build_photo_items(backup, PhotoOptions(include_photos=False))
    assert sorted(names(videos)) == ["IMG_0008.MOV", "IMG_0009.MP4"]


def test_date_range(backup):
    items = build_photo_items(backup, PhotoOptions(date_from=date(2024, 1, 1),
                                                   date_to=date(2024, 12, 31)))
    assert all(n.startswith(("IMG_0006", "IMG_0007", "IMG_0008", "IMG_0009")) for n in names(items))


def test_edited_original_and_live_extras(backup):
    items = build_photo_items(backup, PhotoOptions(keep_originals_too=True, include_live_motion=True,
                                                   heic_to_jpg=False))
    assert "IMG_0007.jpg" in names(items)  # The edit (FullSizeRender.jpg).
    assert "IMG_0007_original.HEIC" in names(items)
    assert "IMG_0006_live.MOV" in names(items)


def test_unedited_when_preferred(backup):
    items = build_photo_items(backup, PhotoOptions(prefer_edited=False, heic_to_jpg=False))
    assert "IMG_0007.HEIC" in names(items) and "IMG_0007.jpg" not in names(items)


def test_item_ids_are_stable_between_runs(backup):
    first = [i.item_id for i in build_photo_items(backup, PhotoOptions())]
    second = [i.item_id for i in build_photo_items(backup, PhotoOptions())]
    assert first == second and len(set(first)) == len(first)


def test_prepare_converts_heic_to_jpeg(backup, tmp_path):
    from PIL import Image

    item = next(i for i in build_photo_items(backup, PhotoOptions(heic_to_jpg=True))
                if i.dest_name == "IMG_0002.jpg")
    out = item.prepare(tmp_path)
    with Image.open(out) as image:
        assert image.format == "JPEG"
        assert image.size == (320, 240)  # Rotation baked in.
        assert image.getexif().get(0x0112, 1) == 1
    assert not list(tmp_path.glob("*.HEIC")) and not list(tmp_path.glob("*.heic"))
