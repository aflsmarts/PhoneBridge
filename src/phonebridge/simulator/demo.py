"""Demo mode: the real app, wired to a simulated iPhone and Android phone.

``python -m phonebridge --simulate`` runs every screen end to end with no phones plugged in.
Useful for trying the app, for screenshots, and for checking the UI against faults
(``--sim-encrypted``, ``--sim-android 28``, ``--sim-cable-pull 3``, ``--sim-low-storage``),
and the other routes (``--sim-old-android``, ``--sim-new-iphone``).
Nothing outside a temporary folder is touched.
"""

from __future__ import annotations

import argparse
import logging
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from phonebridge.devices.adb import Adb
from phonebridge.devices.android import AndroidDetector
from phonebridge.devices.android_target import AndroidTarget
from phonebridge.domain.devices import AndroidInfo
from phonebridge.services.device_monitor import DeviceMonitor
from phonebridge.simulator.android import AndroidFaults, SimulatedAndroid
from phonebridge.simulator.iphone import (
    SIM_PASSWORD,
    IPhoneHub,
    SimulatedIPhone,
    make_new_iphone,
    simulated_open,
)

log = logging.getLogger(__name__)

RELEASES = {21: "5.0", 23: "6.0", 26: "8.0", 28: "9", 29: "10", 30: "11", 31: "12", 33: "13",
            34: "14", 35: "15"}


@dataclass(frozen=True)
class DemoOptions:
    encrypted: bool = False
    android_sdk: int = 34
    cable_pull_after: int | None = None  # Pull the Android cable after N files.
    low_storage: bool = False
    old_android: bool = False  # Also plug in an old Android phone (Android to Android).
    new_iphone: bool = False  # Also plug in a new iPhone on its setup screens (iPhone to iPhone).


def add_arguments(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("demo mode (no phones needed)")
    group.add_argument("--simulate", action="store_true", help="Use simulated phones")
    group.add_argument("--sim-encrypted", action="store_true",
                       help=f"Encrypted iPhone backup (password: {SIM_PASSWORD!r})")
    group.add_argument("--sim-android", type=int, default=34, metavar="SDK",
                       help="Android API level of the simulated phone (default 34)")
    group.add_argument("--sim-cable-pull", type=int, metavar="N",
                       help="Unplug the Android phone after N files (Resume plugs it back in)")
    group.add_argument("--sim-low-storage", action="store_true",
                       help="Android phone with almost no free space")
    group.add_argument("--sim-old-android", action="store_true",
                       help="Also plug in an old Android phone, to try Android to Android")
    group.add_argument("--sim-new-iphone", action="store_true",
                       help="Also plug in a new iPhone on its setup screens, to try iPhone to "
                            "iPhone")


def options_from(args: argparse.Namespace) -> DemoOptions:
    return DemoOptions(args.sim_encrypted, args.sim_android, args.sim_cable_pull,
                       args.sim_low_storage, args.sim_old_android, args.sim_new_iphone)


class DemoEnvironment:
    """Two simulated phones and a private work folder."""

    def __init__(self, options: DemoOptions, root: Path | None = None):
        self.options = options
        self.root = root or Path(tempfile.mkdtemp(prefix="phonebridge-demo-"))
        self.work_dir = self.root / "work"
        self.old_iphone = SimulatedIPhone(encrypted=options.encrypted)
        from phonebridge.simulator.iphone_files import SimulatedIPhoneFiles

        self.iphone_files = SimulatedIPhoneFiles(self.root / "iphone-apps")
        (self.iphone_files.folder("org.videolan.vlc-ios") / "Holiday clip.mp4").write_bytes(
            b"\x00\x00\x00\x18ftypmp42" + b"v" * 250_000)
        self.new_iphone = None
        # Detector plus backup and restore backend for every simulated iPhone.
        self.iphone: SimulatedIPhone | IPhoneHub = self.old_iphone
        if options.new_iphone:
            self.new_iphone = make_new_iphone()
            self.iphone = IPhoneHub(self.old_iphone, self.new_iphone)
        faults = AndroidFaults(disconnect_after_pushes=options.cable_pull_after,
                               capacity_bytes=20_000 if options.low_storage else 64 * 10**9)
        self.android = SimulatedAndroid(
            self.root / "android-sdcard", sdk=options.android_sdk,
            release=RELEASES.get(options.android_sdk, str(options.android_sdk)), faults=faults)
        self.old_android = None
        runner = self.android
        if options.old_android:
            from phonebridge.simulator.android import UsbHub
            from phonebridge.simulator.old_android import make_old_phone

            self.old_android = make_old_phone(self.root / "old-android-sdcard")
            runner = UsbHub(self.old_android, self.android)
        self.adb = Adb("adb", runner=runner)
        log.info("Demo mode: simulated phones in %s", self.root)

    def monitor(self) -> DeviceMonitor:
        return DeviceMonitor(self.iphone, AndroidDetector(lambda: self.adb))

    def open_backup(self, folder: Path, password: str | None):
        return simulated_open(folder, password)

    def make_target(self, android: AndroidInfo) -> AndroidTarget:
        return AndroidTarget(self.adb, android.serial, android.sdk)

    def plug_android_back_in(self) -> None:
        if not self.android.connected:
            log.info("Demo: plugging the Android phone back in")
        self.android.reconnect()
        if self.old_android is not None:
            self.old_android.reconnect()

    def cleanup(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)
