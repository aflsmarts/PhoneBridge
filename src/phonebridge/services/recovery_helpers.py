"""Version 2, item 6: non-destructive recovery helpers.

- Android: restart into the recovery menu or the bootloader (``adb reboot recovery`` /
  ``adb reboot bootloader``), after the user confirms. Safe mode has no reliable ADB command,
  so it's guided button steps.
- iPhone: leave a stuck recovery mode (auto-boot on, then restart). *Windows:* this needs
  Apple's recovery-mode driver, so it may not work on every PC.

No restore, erase, wipe, flashing or factory reset, ever. The recovery menu and bootloader
have options that erase the phone; the UI tells the user not to pick them and how to just
restart. No Qt here.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from phonebridge.devices.adb import Adb, AdbError
from phonebridge.domain import guidance
from phonebridge.domain.guidance import Guidance, PhoneBridgeError
from phonebridge.transfer.target import DeviceDisconnected

log = logging.getLogger(__name__)

ANDROID_MODES = {
    "recovery": Guidance(
        "Restart into the recovery menu?",
        "The phone restarts into its recovery menu. Nothing is erased by restarting.",
        ("Don't choose \"Wipe data\" or \"Factory reset\" there: those erase the phone.",
         "To leave, choose \"Reboot system now\" with the volume buttons and confirm with "
         "the power button.")),
    "bootloader": Guidance(
        "Restart into the bootloader?",
        "The phone restarts into its bootloader (fastboot) screen. Nothing is erased by "
        "restarting.",
        ("Don't choose \"Unlock\" or \"Factory reset\" there: those erase the phone.",
         "To leave, choose \"Start\" or \"Reboot\" with the volume buttons and confirm with "
         "the power button.")),
}

SAFE_MODE = Guidance(
    "Start an Android phone in safe mode",
    "Safe mode starts the phone with only its own apps, so you can tell whether an app you "
    "installed causes the problem. There's no reliable way to do it from a PC, so use the "
    "phone's buttons. Nothing is erased.",
    ("Press and hold the power button until the power menu appears.",
     "Touch and hold \"Power off\" (or \"Restart\") until \"Reboot to safe mode\" appears, "
     "then tap OK.",
     "On Samsung: turn the phone off, turn it on, and hold Volume Down when the Samsung "
     "logo appears until it has started.",
     "To leave safe mode, just restart the phone."))

IPHONE_RECOVERY = Guidance(
    "Leave a stuck recovery mode",
    "If an iPhone shows a cable and computer on screen and won't start, PhoneBridge can ask "
    "it to start normally. Nothing is restored or erased. This needs Apple's recovery-mode "
    "driver (installed with Apple Devices or iTunes), so it may not work on every PC.",
    ("Plug the iPhone in and click \"Start the iPhone normally\".",
     "If it goes straight back to recovery mode, the software is damaged. Then it needs an "
     "update or restore with Apple Devices, which may erase it, so back up first if you can."))

ANDROID_RESTARTED = Guidance("The phone is restarting",
                             "It disappears from PhoneBridge until it has started again.")
IPHONE_LEFT_RECOVERY = Guidance("The iPhone is restarting",
                                "Give it a minute. It should start normally.")
NO_IPHONE_IN_RECOVERY = Guidance(
    "No iPhone in recovery mode found",
    "Check the cable. On Windows, Apple's recovery-mode driver must be installed (it comes "
    "with Apple Devices or iTunes). This may not work on every PC.")


class RecoveryHelpers:
    def __init__(self, adb_provider: Callable[[], Adb | None], iphone_diagnostics):
        self.adb_provider = adb_provider
        self.iphone = iphone_diagnostics

    def android_restart(self, serial: str, mode: str, *, user_confirmed: bool) -> Guidance:
        adb = self.adb_provider()
        if adb is None:
            raise PhoneBridgeError(guidance.ADB_MISSING)
        try:
            result = adb.reboot_into(serial, mode, user_confirmed=user_confirmed)
        except AdbError as exc:
            raise DeviceDisconnected(str(exc)) from exc
        if result.returncode != 0:
            raise DeviceDisconnected(result.stderr.strip() or "adb reboot failed")
        return ANDROID_RESTARTED

    def iphone_leave_recovery(self, *, user_confirmed: bool) -> Guidance:
        if not user_confirmed:
            raise PermissionError("Restarting the iPhone needs the user's confirmation")
        try:
            found = self.iphone.exit_recovery()
        except Exception as exc:  # noqa: BLE001 - driver problems end up here on Windows
            log.warning("Leaving recovery mode failed: %s", exc)
            found = False
        return IPHONE_LEFT_RECOVERY if found else NO_IPHONE_IN_RECOVERY
