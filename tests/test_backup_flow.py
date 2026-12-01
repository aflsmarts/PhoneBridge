"""End-to-end tests of the backup screen with a fake iPhone backend (no device needed)."""

import pytest

from phonebridge.backup.categories import Category
from phonebridge.domain import guidance
from phonebridge.domain.devices import IPhoneInfo, IPhoneStatus
from phonebridge.services.backup_service import BackupService
from phonebridge.ui.screens.backup import BackupFlow, BackupFlowHooks, BackupScreen, BackupStage
from tests.backup_factory import SAMPLE_FILES, make_backup
from tests.test_backup_service import UDID, FakeBackend

IPHONE = IPhoneInfo(UDID, IPhoneStatus.READY, name="Dana's iPhone", ios_version="18.1")


class Hooks:
    def __init__(self, passwords=(), folder=None, confirm=True):
        self.passwords = list(passwords)
        self.password_errors = []
        self.folder = folder
        self.confirm_answer = confirm
        self.polling = []

    def build(self):
        return BackupFlowHooks(
            ask_password=self.ask_password,
            choose_folder=lambda _title: self.folder,
            confirm=lambda _t, _m: self.confirm_answer,
            set_device_polling=self.polling.append,
        )

    def ask_password(self, error):
        self.password_errors.append(error)
        return self.passwords.pop(0) if self.passwords else None


@pytest.fixture
def make_flow(qtbot, tmp_path):
    flows = []

    def factory(backend=None, hooks=None, free=10**12):
        screen = BackupScreen()
        qtbot.addWidget(screen)
        service = BackupService(backend or FakeBackend(), tmp_path / "work",
                                disk_free=lambda _p: free)
        hooks = hooks or Hooks()
        flow = BackupFlow(screen, service, hooks.build())
        flows.append(flow)
        return flow, screen, hooks

    yield factory
    for flow in flows:
        flow.close()


def wait_stage(qtbot, screen, stage, timeout=5000):
    qtbot.waitUntil(lambda: screen.stage is stage, timeout=timeout)


def test_happy_path(qtbot, make_flow):
    flow, screen, hooks = make_flow()
    flow.begin(IPHONE)
    wait_stage(qtbot, screen, BackupStage.READY)
    assert screen.start_button.text() == "Start backup"

    screen.start_button.click()
    wait_stage(qtbot, screen, BackupStage.DONE)
    assert hooks.polling == [False, True]  # paused during the backup, then resumed
    assert flow.opened.stats[Category.PHOTOS].items == 2
    assert screen.results_card.isVisibleTo(screen)
    assert "Dana's iPhone" in screen.results_summary.text()

    with qtbot.waitSignal(flow.finished):
        screen.continue_button.click()


def test_interrupted_backup_offers_resume(qtbot, make_flow):
    backend = FakeBackend(fail_with=ConnectionResetError("cable"))
    flow, screen, hooks = make_flow(backend)
    flow.begin(IPHONE)
    wait_stage(qtbot, screen, BackupStage.READY)
    screen.start_button.click()
    wait_stage(qtbot, screen, BackupStage.FAILED)
    assert screen.banner.title.text() == guidance.BACKUP_INTERRUPTED.title
    assert screen.start_button.text() == "Resume backup"
    assert hooks.polling == [False, True]

    backend.fail_with = None
    screen.start_button.click()
    wait_stage(qtbot, screen, BackupStage.DONE)
    assert backend.calls[-1]["full"] is False


def test_low_space_asks_before_starting(qtbot, make_flow):
    hooks = Hooks(confirm=False)
    flow, screen, _ = make_flow(hooks=hooks, free=1)
    flow.begin(IPHONE)
    wait_stage(qtbot, screen, BackupStage.READY)
    assert screen.banner.title.text() == guidance.NOT_ENOUGH_PC_SPACE.title
    screen.start_button.click()
    assert screen.stage is BackupStage.READY  # user said no
    assert hooks.polling == []


def test_existing_encrypted_backup_wrong_then_right_password(qtbot, make_flow, tmp_path,
                                                              monkeypatch):
    existing = make_backup(tmp_path / "old-backup", SAMPLE_FILES, encrypted=True)
    hooks = Hooks(passwords=["nope", "correct horse"], folder=existing)
    flow, screen, _ = make_flow(hooks=hooks)

    import sys
    import types

    from tests.test_backup_reader import FakeIncorrect

    class FakeEncryptedBackup:
        def __init__(self, *, backup_directory, passphrase):
            if passphrase != "correct horse":
                raise FakeIncorrect()
            self.folder = backup_directory

        def save_manifest_file(self, output_filename):
            import shutil
            shutil.copy(f"{self.folder}/Manifest.db", output_filename)

        def _cleanup(self):
            pass

    package = types.ModuleType("iphone_backup_decrypt")
    package.EncryptedBackup = FakeEncryptedBackup
    exceptions = types.ModuleType("iphone_backup_decrypt.exceptions")
    exceptions.IncorrectPassphraseError = FakeIncorrect
    monkeypatch.setitem(sys.modules, "iphone_backup_decrypt", package)
    monkeypatch.setitem(sys.modules, "iphone_backup_decrypt.exceptions", exceptions)

    flow.begin(IPHONE)
    wait_stage(qtbot, screen, BackupStage.READY)
    screen.use_existing.click()
    wait_stage(qtbot, screen, BackupStage.DONE)
    assert hooks.password_errors == [None, guidance.WRONG_BACKUP_PASSWORD.title]
    assert flow.opened.stats[Category.WHATSAPP].present


def test_password_dialog_cancelled_then_retried(qtbot, make_flow, tmp_path):
    existing = make_backup(tmp_path / "enc", SAMPLE_FILES, encrypted=True)
    hooks = Hooks(passwords=[], folder=existing)
    flow, screen, _ = make_flow(hooks=hooks)
    flow.begin(IPHONE)
    wait_stage(qtbot, screen, BackupStage.READY)
    screen.use_existing.click()
    assert screen.stage is BackupStage.FAILED
    assert screen.start_button.text() == "Enter backup password"
    assert screen.banner.title.text() == guidance.BACKUP_PASSWORD_NEEDED.title


def test_choosing_a_folder_that_is_not_a_backup(qtbot, make_flow, tmp_path):
    hooks = Hooks(folder=tmp_path)
    flow, screen, _ = make_flow(hooks=hooks)
    flow.begin(IPHONE)
    wait_stage(qtbot, screen, BackupStage.READY)
    screen.use_existing.click()
    assert screen.banner.title.text() == guidance.NOT_A_BACKUP.title
    assert screen.stage is BackupStage.READY


def test_previous_backup_can_be_used_as_is(qtbot, make_flow):
    flow, screen, hooks = make_flow()
    flow.begin(IPHONE)
    wait_stage(qtbot, screen, BackupStage.READY)
    screen.start_button.click()
    wait_stage(qtbot, screen, BackupStage.DONE)

    flow.begin(IPHONE)  # user goes back and returns
    wait_stage(qtbot, screen, BackupStage.READY)
    assert screen.start_button.text() == "Update backup"
    assert screen.use_previous.isVisibleTo(screen)
    screen.use_previous.click()
    wait_stage(qtbot, screen, BackupStage.DONE)
