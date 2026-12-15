import sqlite3
import sys
import types
from pathlib import Path

import pytest

from phonebridge.backup.reader import (
    BackupPasswordRequired,
    EncryptedBackupReader,
    NotABackupError,
    PlainBackup,
    open_backup,
    read_backup_info,
)
from phonebridge.domain import guidance
from phonebridge.domain.guidance import PhoneBridgeError
from tests.backup_factory import MTIME, SAMPLE_FILES, FakeFile, make_backup


def test_info(tmp_path):
    folder = make_backup(tmp_path / "b", SAMPLE_FILES)
    info = read_backup_info(folder)
    assert info.device_name == "Dana's iPhone"
    assert info.ios_version == "18.1"
    assert info.product_type == "iPhone14,5"
    assert info.encrypted is False
    assert info.last_backup is not None


def test_not_a_backup(tmp_path):
    with pytest.raises(NotABackupError):
        read_backup_info(tmp_path)


def test_plain_extract_preserves_content_and_date(tmp_path):
    folder = make_backup(tmp_path / "b", SAMPLE_FILES)
    with open_backup(folder) as backup:
        assert isinstance(backup, PlainBackup)
        entry = backup.manifest.find("CameraRollDomain", "Media/DCIM/100APPLE/IMG_0001.HEIC")
        out = backup.extract(entry, tmp_path / "out" / "IMG_0001.HEIC")
        assert out.read_bytes() == b"heic" * 100
        assert int(out.stat().st_mtime) == MTIME
        assert not list((tmp_path / "out").glob("*.partial"))

        # Never overwrite an existing file.
        with pytest.raises(FileExistsError):
            backup.extract(entry, out)


def test_plain_extract_missing_payload(tmp_path):
    folder = make_backup(tmp_path / "b", [FakeFile("HomeDomain", "a.txt", b"x")])
    with open_backup(folder) as backup:
        entry = backup.manifest.find("HomeDomain", "a.txt")
        (folder / entry.stored_path).unlink()
        with pytest.raises(FileNotFoundError):
            backup.extract(entry, tmp_path / "a.txt")


def test_encrypted_needs_password(tmp_path):
    folder = make_backup(tmp_path / "b", SAMPLE_FILES, encrypted=True)
    assert read_backup_info(folder).encrypted
    with pytest.raises(BackupPasswordRequired):
        open_backup(folder)


class FakeIncorrect(ValueError):
    pass


@pytest.fixture
def fake_decrypt_lib(monkeypatch):
    """A stand-in for iphone_backup_decrypt that 'decrypts' a plain test backup."""
    created = []

    class FakeEncryptedBackup:
        def __init__(self, *, backup_directory, passphrase):
            if passphrase != "correct horse":
                raise FakeIncorrect("Failed to decrypt keys: incorrect passphrase?")
            self.folder = Path(backup_directory)
            self.cleaned = False
            created.append(self)

        def save_manifest_file(self, output_filename):
            Path(output_filename).write_bytes((self.folder / "Manifest.db").read_bytes())
            # Like the real library: a default (thread-bound) sqlite connection.
            self._temp_decrypted_manifest_db_path = output_filename
            self._temp_manifest_db_conn = sqlite3.connect(output_filename)

        def extract_file(self, *, relative_path, domain_like, output_filename):
            from tests.backup_factory import file_id
            self._temp_manifest_db_conn.execute("SELECT 1")  # Fails if thread-bound.
            fid = file_id(domain_like, relative_path)
            Path(output_filename).write_bytes((self.folder / fid[:2] / fid).read_bytes())

        def _cleanup(self):
            conn = getattr(self, "_temp_manifest_db_conn", None)
            if conn is not None:
                conn.close()  # Like the real library.
            self.cleaned = True

    package = types.ModuleType("iphone_backup_decrypt")
    package.EncryptedBackup = FakeEncryptedBackup
    exceptions = types.ModuleType("iphone_backup_decrypt.exceptions")
    exceptions.IncorrectPassphraseError = FakeIncorrect
    package.exceptions = exceptions
    monkeypatch.setitem(sys.modules, "iphone_backup_decrypt", package)
    monkeypatch.setitem(sys.modules, "iphone_backup_decrypt.exceptions", exceptions)
    return created


def test_encrypted_wrong_password(tmp_path, fake_decrypt_lib):
    folder = make_backup(tmp_path / "b", SAMPLE_FILES, encrypted=True)
    with pytest.raises(PhoneBridgeError) as err:
        open_backup(folder, password="wrong")
    assert err.value.guidance is guidance.WRONG_BACKUP_PASSWORD


def test_encrypted_open_extract_and_cleanup(tmp_path, fake_decrypt_lib):
    folder = make_backup(tmp_path / "b", SAMPLE_FILES, encrypted=True)
    backup = open_backup(folder, password="correct horse")
    assert isinstance(backup, EncryptedBackupReader)
    index_dir = backup._index_dir
    assert (index_dir / "Manifest.db").exists()
    entry = backup.manifest.find("HomeDomain", "Library/SMS/sms.db")
    out = backup.extract(entry, tmp_path / "sms.db")
    assert out.read_bytes() == b"sms"
    assert int(out.stat().st_mtime) == MTIME
    backup.close()
    assert not index_dir.exists()  # decrypted index removed
    assert fake_decrypt_lib[0].cleaned


def test_password_is_never_logged(tmp_path, fake_decrypt_lib, caplog):
    folder = make_backup(tmp_path / "b", SAMPLE_FILES, encrypted=True)
    caplog.set_level("DEBUG")
    with open_backup(folder, password="correct horse"):
        pass
    with pytest.raises(PhoneBridgeError):
        open_backup(folder, password="wrong-secret-123")
    assert "correct horse" not in caplog.text
    assert "wrong-secret-123" not in caplog.text


def test_reader_does_not_keep_the_password(tmp_path, fake_decrypt_lib):
    folder = make_backup(tmp_path / "b", SAMPLE_FILES, encrypted=True)
    with open_backup(folder, password="correct horse") as backup:
        assert "correct horse" not in repr(vars(backup))


def test_encrypted_backup_can_be_read_from_another_thread(tmp_path, fake_decrypt_lib):
    """The UI opens a backup on one worker thread and transfers from another."""
    import threading

    folder = make_backup(tmp_path / "b", SAMPLE_FILES, encrypted=True)
    backup = open_backup(folder, password="correct horse")
    entry = backup.manifest.find("HomeDomain", "Library/SMS/sms.db")
    errors = []

    def work():
        try:
            backup.extract(entry, tmp_path / "sms.db")
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    thread = threading.Thread(target=work)
    thread.start()
    thread.join()
    backup.close()
    assert errors == []
    assert (tmp_path / "sms.db").read_bytes() == b"sms"
