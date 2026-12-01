import asyncio
import json
from pathlib import Path

import pytest

from phonebridge.domain import guidance
from phonebridge.domain.guidance import PhoneBridgeError
from phonebridge.services.backup_service import (
    BackupInterrupted,
    BackupService,
    BackupState,
    DeviceBackupFacts,
)
from tests.backup_factory import SAMPLE_FILES, make_backup

UDID = "00008110-000A"
GB = 1_000_000_000


class FakeBackend:
    def __init__(self, used=10 * GB, encrypt=False, fail_with=None):
        self.used = used
        self.encrypt = encrypt
        self.fail_with = fail_with
        self.calls = []

    async def facts(self, udid):
        return DeviceBackupFacts(will_encrypt=self.encrypt, used_bytes=self.used)

    async def backup(self, udid, directory: Path, full, progress):
        self.calls.append({"udid": udid, "directory": directory, "full": full})
        progress(10.0)
        if self.fail_with:
            # Leave a partial backup behind, like a real interrupted one.
            (directory / udid).mkdir(parents=True, exist_ok=True)
            (directory / udid / "Info.plist").write_bytes(b"partial")
            raise self.fail_with
        make_backup(directory / udid, SAMPLE_FILES)
        progress(100.0)


def run(coro):
    return asyncio.run(coro)


def service(tmp_path, backend, free=100 * GB):
    return BackupService(backend, tmp_path / "work", disk_free=lambda _p: free)


def test_fresh_plan(tmp_path):
    svc = service(tmp_path, FakeBackend(used=10 * GB, encrypt=True))
    plan = run(svc.plan(UDID))
    assert plan.folder == tmp_path / "work" / "backups" / UDID
    assert plan.will_encrypt
    assert not plan.resume and plan.previous is BackupState.NONE
    assert plan.estimated_bytes == 11 * GB
    assert plan.enough_space


def test_low_space_is_reported(tmp_path):
    plan = run(service(tmp_path, FakeBackend(used=10 * GB), free=5 * GB).plan(UDID))
    assert not plan.enough_space


def test_unknown_usage_never_blocks(tmp_path):
    plan = run(service(tmp_path, FakeBackend(used=None), free=1).plan(UDID))
    assert plan.estimated_bytes is None and plan.enough_space


def test_successful_backup(tmp_path):
    backend = FakeBackend()
    svc = service(tmp_path, backend)
    progress = []
    info = run(svc.run(run(svc.plan(UDID)), progress.append))
    assert info.device_name == "Dana's iPhone"
    assert progress == [10.0, 100.0]
    assert backend.calls[0]["full"] is True
    assert svc.sessions.backup_state(UDID) is BackupState.COMPLETE
    assert svc.existing_backup(UDID) is not None

    # A second run updates incrementally.
    plan = run(svc.plan(UDID))
    assert plan.resume and plan.previous is BackupState.COMPLETE


def test_disconnect_then_resume(tmp_path):
    backend = FakeBackend(fail_with=ConnectionResetError("cable pulled"))
    svc = service(tmp_path, backend)
    with pytest.raises(BackupInterrupted) as err:
        run(svc.run(run(svc.plan(UDID)), lambda _p: None))
    assert err.value.guidance is guidance.BACKUP_INTERRUPTED
    assert svc.sessions.backup_state(UDID) is BackupState.IN_PROGRESS
    assert svc.existing_backup(UDID) is None

    backend.fail_with = None
    plan = run(svc.plan(UDID))
    assert plan.resume and plan.previous is BackupState.IN_PROGRESS
    run(svc.run(plan, lambda _p: None))
    assert backend.calls[-1]["full"] is False  # incremental: carries on, doesn't restart


def test_library_disconnect_errors_are_recognised(tmp_path):
    class ConnectionTerminatedError(Exception):
        pass

    svc = service(tmp_path, FakeBackend(fail_with=ConnectionTerminatedError()))
    with pytest.raises(BackupInterrupted):
        run(svc.run(run(svc.plan(UDID)), lambda _p: None))


def test_other_failure(tmp_path):
    svc = service(tmp_path, FakeBackend(fail_with=RuntimeError("device said no")))
    with pytest.raises(PhoneBridgeError) as err:
        run(svc.run(run(svc.plan(UDID)), lambda _p: None))
    assert err.value.guidance is guidance.BACKUP_FAILED


def test_estimate_subtracts_existing_partial_backup(tmp_path):
    svc = service(tmp_path, FakeBackend(used=1000))
    folder = svc.default_root() / UDID
    folder.mkdir(parents=True)
    (folder / "chunk").write_bytes(b"x" * 600)
    svc.sessions.set_backup_state(UDID, BackupState.IN_PROGRESS)
    assert run(svc.plan(UDID)).estimated_bytes == 1100 - 600


def test_delete_needs_confirmation_and_a_real_backup(tmp_path):
    svc = service(tmp_path, FakeBackend())
    run(svc.run(run(svc.plan(UDID)), lambda _p: None))
    folder = svc.default_root() / UDID
    with pytest.raises(PermissionError):
        svc.delete_backup(UDID, folder, user_confirmed=False)
    assert folder.exists()

    not_a_backup = tmp_path / "documents"
    not_a_backup.mkdir()
    (not_a_backup / "keep.txt").write_text("important")
    with pytest.raises(ValueError):
        svc.delete_backup(UDID, not_a_backup, user_confirmed=True)
    assert (not_a_backup / "keep.txt").exists()

    svc.delete_backup(UDID, folder, user_confirmed=True)
    assert not folder.exists()
    assert svc.sessions.backup_state(UDID) is BackupState.NONE


def test_session_file_is_plain_progress_only(tmp_path):
    svc = service(tmp_path, FakeBackend())
    run(svc.run(run(svc.plan(UDID)), lambda _p: None))
    data = json.loads((tmp_path / "work" / "sessions" / f"{UDID}.json").read_text())
    assert set(data) == {"backup"}
    assert data["backup"]["state"] == "complete"
    assert not any("pass" in key.lower() for key in data["backup"])
