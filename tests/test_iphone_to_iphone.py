"""iPhone to iPhone: backing up the old iPhone and restoring onto a new one (simulated)."""

import asyncio
import hashlib
import logging

import pytest

from phonebridge.domain import guidance
from phonebridge.domain.devices import DetectionResult, IPhoneInfo, IPhoneStatus
from phonebridge.domain.guidance import PhoneBridgeError
from phonebridge.services.backup_service import BackupService
from phonebridge.services.device_monitor import DeviceMonitor, DeviceSnapshot
from phonebridge.services.restore_service import (
    RestoreInterrupted,
    RestoreService,
    WrongRestorePassword,
    restore_problems,
    version_tuple,
)
from phonebridge.simulator.iphone import (
    SIM_PASSWORD,
    SIM_UDID,
    IPhoneHub,
    SimulatedIPhone,
    make_new_iphone,
)


class Rig:
    def __init__(self, tmp_path, encrypted=False, **new_kwargs):
        self.old = SimulatedIPhone(encrypted=encrypted)
        self.new = make_new_iphone(**new_kwargs)
        self.hub = IPhoneHub(self.old, self.new)
        self.backups = BackupService(self.hub, tmp_path / "work", disk_free=lambda _p: 10**12)
        self.restores = RestoreService(self.hub)

    def backup(self):
        plan = asyncio.run(self.backups.plan(SIM_UDID))
        return asyncio.run(self.backups.run(plan, lambda _p: None))

    def snapshot(self) -> DeviceSnapshot:
        return DeviceMonitor(self.hub, _NoAndroid()).poll()

    def restore(self, info, password=None, confirmed=True):
        return asyncio.run(self.restores.run(info, self.new.info(), password, lambda _p: None,
                                             user_confirmed=confirmed))


class _NoAndroid:
    def detect(self):
        return DetectionResult()


def _hash_folder(folder):
    digest = hashlib.sha256()
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        digest.update(path.relative_to(folder).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def test_versions():
    assert version_tuple("18.1") == (18, 1) and version_tuple("17.6.1") == (17, 6, 1)
    assert version_tuple(None) is None and version_tuple("18.1b") is None


def test_restore_rules(tmp_path):
    rig = Rig(tmp_path)
    info = rig.backup()
    assert restore_problems(info, rig.new.info()) == []
    assert restore_problems(info, None) == [guidance.NEW_IPHONE_NOT_FOUND]
    assert restore_problems(info, rig.old.info()) == [guidance.RESTORE_ONTO_OLD_IPHONE]
    rig.new.setup_done = True
    assert guidance.NEW_IPHONE_ALREADY_SET_UP in restore_problems(info, rig.new.info())
    rig.new.setup_done = False
    rig.new.faults.setup_state_unreadable = True
    assert guidance.NEW_IPHONE_SETUP_UNKNOWN in restore_problems(info, rig.new.info())
    rig.new.faults.setup_state_unreadable = False
    rig.new.ios_version = "17.5"
    assert guidance.NEW_IPHONE_TOO_OLD in restore_problems(info, rig.new.info())
    rig.new.ios_version = "18.2"
    rig.new.status = IPhoneStatus.WAITING_FOR_TRUST
    assert restore_problems(info, rig.new.info()) == [guidance.IPHONE_WAITING_FOR_TRUST]


def test_restore_puts_backup_on_new_iphone_and_changes_nothing_else(tmp_path, caplog):
    rig = Rig(tmp_path, encrypted=True)
    info = rig.backup()
    before = _hash_folder(info.folder)
    with caplog.at_level(logging.DEBUG):
        rig.restore(info, SIM_PASSWORD)
    assert rig.new.restored_from == [{"source": SIM_UDID, "name": "Sam's iPhone",
                                      "folder": str(info.folder)}]
    assert rig.old.writes == 0 and rig.new.writes == 1
    assert _hash_folder(info.folder) == before
    assert SIM_PASSWORD not in caplog.text


def test_restore_needs_confirmation_and_password(tmp_path):
    rig = Rig(tmp_path, encrypted=True)
    info = rig.backup()
    with pytest.raises(PermissionError):
        rig.restore(info, SIM_PASSWORD, confirmed=False)
    with pytest.raises(PhoneBridgeError) as caught:
        rig.restore(info, None)
    assert caught.value.guidance is guidance.BACKUP_PASSWORD_NEEDED
    with pytest.raises(WrongRestorePassword):
        rig.restore(info, "not it")
    assert rig.new.writes == 0


def test_live_state_wins_over_the_last_poll(tmp_path):
    """The user finished setup on the new iPhone after the screen last checked."""
    rig = Rig(tmp_path)
    info = rig.backup()
    seen = rig.new.info()
    assert seen.is_fresh
    rig.new.setup_done = True
    with pytest.raises(PhoneBridgeError) as caught:
        asyncio.run(rig.restores.run(info, seen, None, lambda _p: None, user_confirmed=True))
    assert caught.value.guidance is guidance.NEW_IPHONE_ALREADY_SET_UP
    assert rig.new.writes == 0


def test_never_restores_onto_the_old_iphone(tmp_path):
    rig = Rig(tmp_path)
    info = rig.backup()
    rig.old.setup_done = False  # Even if it somehow looked fresh.
    with pytest.raises(PhoneBridgeError) as caught:
        asyncio.run(rig.restores.run(info, rig.old.info(), None, lambda _p: None,
                                     user_confirmed=True))
    assert caught.value.guidance is guidance.RESTORE_ONTO_OLD_IPHONE
    assert rig.old.writes == 0


def test_unreadable_state_refuses(tmp_path):
    class Broken(IPhoneHub):
        async def state(self, udid):
            raise OSError("lockdown said no")

    rig = Rig(tmp_path)
    info = rig.backup()
    service = RestoreService(Broken(rig.old, rig.new))
    with pytest.raises(PhoneBridgeError) as caught:
        asyncio.run(service.run(info, rig.new.info(), None, lambda _p: None, user_confirmed=True))
    assert caught.value.guidance is guidance.NEW_IPHONE_SETUP_UNKNOWN
    assert rig.new.writes == 0


def test_cable_pulled_during_restore_then_again(tmp_path):
    rig = Rig(tmp_path)
    rig.new.faults.restore_disconnect_at_percent = 40
    info = rig.backup()
    with pytest.raises(RestoreInterrupted):
        rig.restore(info)
    assert rig.new.writes == 0 and rig.new.setup_done is False
    rig.restore(info)
    assert rig.new.writes == 1


def test_setup_state_reader():
    from phonebridge.devices.iphone_restore import read_setup_done

    class Lockdown:
        def __init__(self, value):
            self.value = value

        async def get_value(self, domain, key):
            assert (domain, key) == ("com.apple.purplebuddy", "SetupDone")
            if isinstance(self.value, Exception):
                raise self.value
            return self.value

    assert asyncio.run(read_setup_done(Lockdown(True))) is True
    assert asyncio.run(read_setup_done(Lockdown(False))) is False
    assert asyncio.run(read_setup_done(Lockdown(None))) is None
    assert asyncio.run(read_setup_done(Lockdown(RuntimeError("no")))) is None


# --- Pair guess and wording -----------------------------------------------------------------

OLD = IPhoneInfo("OLD", IPhoneStatus.READY, "Sam's iPhone", "iPhone 13", ios_version="18.1",
                 setup_done=True)
NEW = IPhoneInfo("NEW", IPhoneStatus.READY, None, "iPhone 16", ios_version="18.2",
                 setup_done=False)


def _snap(*phones):
    return DeviceSnapshot(DetectionResult(devices=tuple(phones)), DetectionResult())


def test_pair_guess():
    assert _snap(NEW, OLD).iphone_pair() == (OLD, NEW)
    assert _snap(NEW, OLD).iphone_pair("NEW") == (NEW, OLD)
    both_set_up = IPhoneInfo("X", IPhoneStatus.READY, ios_version="17.0", setup_done=True)
    assert _snap(OLD, both_set_up).iphone_pair() == (both_set_up, OLD)  # Older iOS is old.
    assert _snap(OLD).iphone_pair() is None
    assert _snap(OLD).iphone_to_iphone_ready()  # Back up now, plug the new one in later.
    assert not _snap(NEW).iphone_to_iphone_ready()  # A fresh iPhone has nothing to back up.
    assert _snap(OLD, NEW).iphone_to_iphone_ready()


def test_pair_wording():
    from phonebridge.ui.presenters import iphone_pair_model

    only_old = iphone_pair_model(_snap(OLD), None)
    assert only_old.can_continue and only_old.android.title == "No new iPhone yet"
    only_new = iphone_pair_model(_snap(NEW), None)
    assert not only_new.can_continue and only_new.iphone.title == "No old iPhone yet"
    both = iphone_pair_model(_snap(OLD, NEW), None)
    assert both.iphone.title == "Sam's iPhone"
    assert ("Set up", "Not yet (ready to receive)") in both.android.details
    set_up = IPhoneInfo("NEW", IPhoneStatus.READY, "Other", ios_version="18.2", setup_done=True)
    model = iphone_pair_model(_snap(OLD, set_up), None)
    assert model.android.guidance is guidance.NEW_IPHONE_ALREADY_SET_UP


def test_restore_rows(tmp_path):
    from phonebridge.ui.iphone_move_presenter import restore_model

    rig = Rig(tmp_path)
    info = rig.backup()
    model = restore_model(info, rig.new.info())
    assert model.can_restore and all(r.ok for r in model.rows) and model.problem is None
    rig.new.setup_done = True
    model = restore_model(info, rig.new.info())
    assert not model.can_restore and model.problem is guidance.NEW_IPHONE_ALREADY_SET_UP
    assert [r.ok for r in model.rows] == [True, True, False, True]
    model = restore_model(info, None)
    assert not model.can_restore and [r.ok for r in model.rows] == [True, False, False, False]


# --- Screens ---------------------------------------------------------------------------------


def test_connect_screen_iphone_route(qtbot):
    from phonebridge.domain.routes import Route
    from phonebridge.ui.screens.connect import ConnectScreen

    screen = ConnectScreen()
    qtbot.addWidget(screen)
    screen.render(_snap(OLD, NEW))
    assert not screen.continue_button.isEnabled()  # iPhone to Android: no Android phone.
    screen.route_buttons[Route.IPHONE_TO_IPHONE].click()
    assert screen.continue_button.isEnabled()
    assert screen.new_iphone_card.isVisibleTo(screen) and not screen.android_card.isVisibleTo(screen)
    assert screen.old_iphone() == OLD and screen.swap_button.text() == "Swap old and new iPhone"
    screen.swap_button.click()
    assert screen.iphone_pair() == (NEW, OLD)
    assert not screen.continue_button.isEnabled()  # The "old" one is now the fresh iPhone.


def test_move_screen_restores(qtbot, tmp_path):
    from phonebridge.ui.iphone_move import IPhoneMoveFlow, IPhoneMoveHooks
    from phonebridge.ui.screens.iphone_move import IPhoneMoveScreen

    rig = Rig(tmp_path, encrypted=True)
    info = rig.backup()
    screen = IPhoneMoveScreen()
    qtbot.addWidget(screen)
    asked, deleted = [], []
    flow = IPhoneMoveFlow(screen, rig.restores, IPhoneMoveHooks(
        confirm=lambda title, _t: asked.append(title) or True,
        ask_password=lambda _e: SIM_PASSWORD, set_device_polling=lambda _on: None,
        delete_backup=deleted.append))
    flow.begin(info, SIM_UDID, rig.snapshot())
    assert screen.restore_button.isEnabled()
    screen.restore_button.click()
    qtbot.waitUntil(lambda: not flow.busy, timeout=20_000)
    assert asked == ["Restore onto the new iPhone?"]
    assert rig.new.writes == 1
    assert screen.result.title.text() == guidance.RESTORE_DONE.title
    flow.update(rig.snapshot())  # The new iPhone is set up now: no second restore offered.
    assert not screen.restore_button.isEnabled()
    screen.delete_button.click()
    assert deleted == [info] and not screen.delete_button.isVisibleTo(screen)
