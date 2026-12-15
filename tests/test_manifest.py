import sqlite3
from datetime import datetime, timezone

import pytest

from phonebridge.backup.manifest import Manifest, ManifestError, parse_file_metadata
from tests.backup_factory import MTIME, FakeFile, make_backup, mbfile_blob


def test_parse_metadata():
    meta = parse_file_metadata(mbfile_blob(1234, MTIME))
    assert meta.size == 1234
    assert meta.modified == datetime.fromtimestamp(MTIME, tz=timezone.utc)
    assert meta.created is not None
    assert meta.protection_class == 3
    assert meta.encrypted is False
    assert parse_file_metadata(mbfile_blob(5, MTIME, encrypted=True)).encrypted is True


@pytest.mark.parametrize("blob", [None, b"", b"garbage", b"bplist00\x00"])
def test_parse_metadata_tolerates_bad_blobs(blob):
    assert parse_file_metadata(blob).size == 0


def test_queries(tmp_path):
    folder = make_backup(tmp_path / "b", [
        FakeFile("CameraRollDomain", "Media/DCIM/100APPLE/IMG_1.HEIC", b"12345"),
        FakeFile("CameraRollDomain", "Media/DCIM/100APPLE", flags=2),
        FakeFile("CameraRollDomain", "Media/PhotoData/x.db"),
        FakeFile("AppDomain-a_b", "Documents/one.txt"),
        FakeFile("AppDomain-aXb", "Documents/two.txt"),
        FakeFile("HomeDomain", "Library/50%/odd.txt"),
        FakeFile("HomeDomain", "Library/50X/other.txt"),
    ])
    with Manifest(folder / "Manifest.db") as manifest:
        photos = list(manifest.files("CameraRollDomain", path_prefix="Media/DCIM/"))
        assert [e.name for e in photos] == ["IMG_1.HEIC"]  # directories excluded
        assert photos[0].size == 5
        assert photos[0].stored_path.startswith(photos[0].file_id[:2] + "/")

        # "_" and "%" in prefixes are literal, not wildcards.
        assert [e.domain for e in manifest.files(domain_prefix="AppDomain-a_")] == ["AppDomain-a_b"]
        assert [e.name for e in manifest.files("HomeDomain", path_prefix="Library/50%")] == ["odd.txt"]

        assert manifest.find("CameraRollDomain", "Media/PhotoData/x.db") is not None
        assert manifest.find("CameraRollDomain", "nope") is None
        assert manifest.domains()["CameraRollDomain"] == 2


def test_manifest_is_read_only(tmp_path):
    folder = make_backup(tmp_path / "b", [FakeFile("HomeDomain", "a")])
    manifest = Manifest(folder / "Manifest.db")
    with pytest.raises(sqlite3.OperationalError):
        manifest._conn.execute("DELETE FROM Files")
    manifest.close()


def test_bad_manifest(tmp_path):
    with pytest.raises(ManifestError):
        Manifest(tmp_path / "missing.db")
    bad = tmp_path / "Manifest.db"
    bad.write_bytes(b"this is not sqlite at all" * 10)
    with pytest.raises(ManifestError):
        Manifest(bad)
