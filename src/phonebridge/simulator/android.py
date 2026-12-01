"""A simulated Android phone that answers PhoneBridge's ADB commands.

Storage lives in a real folder (``root``) standing in for ``/sdcard``. Faults can be
injected: cable pulled after N pushes (leaving a partial file), storage full, corrupted
copies, no ``sha256sum``, USB debugging not yet allowed.
"""

from __future__ import annotations

import hashlib
import os
import shlex
import shutil
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from phonebridge.devices.adb import (
    RunResult,
    check_shell_command_is_safe,
    is_allowed_package_change,
    is_allowed_setting_change,
)

SDCARD = "/sdcard"


@dataclass
class AndroidFaults:
    disconnect_after_pushes: int | None = None  # Pull the cable during push number N+1.
    partial_bytes_on_disconnect: int = 1000
    corrupt_pushes: int = 0  # The next N pushes write a truncated file.
    capacity_bytes: int = 64 * 10**9
    has_sha256sum: bool = True
    unauthorized: bool = False
    disconnect_after_pulls: int | None = None  # Unplug the (old) phone during pull N+1.
    contacts_readable: bool = True  # Some phones won't let ADB read contacts.
    allow_after_adb_restart: bool = True  # Restarting ADB makes the phone ask again (and
    # the user taps Allow).
    has_dropbox: bool = True  # Some phones don't share crash history over ADB.


@dataclass
class SimulatedAndroid:
    root: Path
    serial: str = "SIMANDROID01"
    manufacturer: str = "Google"
    model: str = "Pixel 6a"
    release: str = "14"
    sdk: int = 34
    faults: AndroidFaults = field(default_factory=AndroidFaults)
    connected: bool = True
    shell_log: list[str] = field(default_factory=list)
    pushes: int = 0
    opened_intents: list[str] = field(default_factory=list)
    media_scans: int = 0
    pulls: int = 0
    contacts: list[dict[str, str]] = field(default_factory=list)  # contacts provider rows
    packages: list[tuple[str, int, bool]] = field(default_factory=lambda: [
        ("com.whatsapp", 241012, False), ("org.videolan.vlc", 3050400, False),
        ("com.spotify.music", 9010, False), ("com.google.android.youtube", 1543, True),
        ("com.android.chrome", 6100, True), ("com.android.settings", 34, True),
        ("com.facebook.appmanager", 120, True), ("com.facebook.services", 120, True),
        ("com.netflix.partner.activation", 5, True), ("com.android.systemui", 34, True),
        ("com.google.android.inputmethod.latin", 1400, True)])
    # Per-package state for user 0: "enabled" (default), "disabled-user" or "uninstalled".
    package_states: dict[str, str] = field(default_factory=dict)
    # Packages this phone protects, so pm refuses to change them (as real phones do).
    protected_packages: set[str] = field(default_factory=lambda: {"com.facebook.services"})
    package_changes: list[str] = field(default_factory=list)
    # Troubleshooting (read-only): crash entries as (tag, package), reboots asked for.
    crash_entries: list[tuple[str, str]] = field(default_factory=lambda: [
        ("data_app_crash", "com.spotify.music")] * 4 + [("data_app_anr", "com.whatsapp")])
    reboots: list[str] = field(default_factory=list)
    settings: dict[str, str] = field(default_factory=dict)
    recordings: int = 0
    bugreports: int = 0
    tcpip_port: int | None = None
    wifi_connected: str | None = None
    # Security audit: apps holding sensitive powers.
    device_admins: list[str] = field(default_factory=lambda: ["com.google.android.gms"])
    accessibility: list[str] = field(default_factory=lambda: ["com.system.update.service"])
    vibrations: int = 0
    current_now: str | None = "-512000"  # µA; None: the phone hides it.
    adb_restarts: int = 0
    installs: list[list[str]] = field(default_factory=list)
    screenshots: int = 0
    battery_level: int = 76
    battery_charging: bool = True
    battery_cycles: int | None = 412  # None: the phone doesn't report it.

    def __post_init__(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)

    # Helpers ------------------------------------------------------------------------------

    def local(self, remote: str) -> Path:
        storage = remote.replace("/storage/emulated/0", SDCARD, 1)
        if not storage.startswith(SDCARD):
            raise PermissionError(remote)
        rel = storage[len(SDCARD):].lstrip("/")
        return self.root / rel if rel else self.root

    def used_bytes(self) -> int:
        return sum(p.stat().st_size for p in self.root.rglob("*") if p.is_file())

    def files(self) -> dict[str, bytes]:
        """Every file on the phone: remote path -> contents (for assertions)."""
        return {
            f"{SDCARD}/{p.relative_to(self.root).as_posix()}": p.read_bytes()
            for p in self.root.rglob("*") if p.is_file()
        }

    def reconnect(self) -> None:
        self.connected = True
        self.faults.disconnect_after_pushes = None

    # The ADB runner interface ---------------------------------------------------------------

    def __call__(self, args: Sequence[str], timeout: float) -> RunResult:
        args = list(args)[1:]
        if args[:1] == ["-s"]:
            if not self.connected:
                return RunResult(1, "", f"error: device '{args[1]}' not found")
            args = args[2:]
        if args == ["start-server"]:
            return RunResult(0, "", "")
        if args == ["kill-server"]:
            self.adb_restarts += 1
            if self.faults.allow_after_adb_restart:
                self.faults.unauthorized = False
            return RunResult(0, "", "")
        if args[:1] == ["bugreport"]:
            if not self.connected:
                return RunResult(1, "", "error: no devices/emulators found")
            Path(args[1]).write_bytes(b"PK\x03\x04 simulated bugreport")
            self.bugreports += 1
            return RunResult(0, f"Bug report copied to {args[1]}\n", "")
        if args[:1] == ["tcpip"]:
            self.tcpip_port = int(args[1])
            return RunResult(0, f"restarting in TCP mode port: {args[1]}\n", "")
        if args[:1] == ["usb"]:
            self.tcpip_port = None
            return RunResult(0, "restarting in USB mode\n", "")
        if args[:1] == ["connect"]:
            if self.tcpip_port is None:
                return RunResult(1, f"failed to connect to {args[1]}\n", "")
            self.wifi_connected = args[1]
            return RunResult(0, f"connected to {args[1]}\n", "")
        if args[:1] == ["disconnect"]:
            self.wifi_connected = None
            return RunResult(0, f"disconnected {args[1]}\n", "")
        if args[:1] == ["pair"]:
            ok = args[2] == "123456"
            return RunResult(0 if ok else 1, f"Successfully paired to {args[1]}\n" if ok
                             else "Failed: Wrong password or connection was dropped.\n", "")
        if args[:1] == ["reboot"]:
            if not self.connected:
                return RunResult(1, "", "error: no devices/emulators found")
            assert args[1:] in (["recovery"], ["bootloader"]), args
            self.reboots.append(args[1])
            return RunResult(0, "", "")
        if args == ["devices", "-l"]:
            if not self.connected:
                return RunResult(0, "List of devices attached\n\n", "")
            state = "unauthorized" if self.faults.unauthorized else "device"
            model = self.model.replace(" ", "_")
            return RunResult(0, f"List of devices attached\n{self.serial} {state} usb:1-1 "
                                f"model:{model} transport_id:1\n", "")
        if not self.connected:
            return RunResult(1, "", "error: no devices/emulators found")
        if args[:1] == ["push"]:
            return self._push(Path(args[1]), args[2])
        if args[:1] == ["pull"]:
            words = [a for a in args[1:] if a != "-a"]
            return self._pull(words[0], Path(words[1]))
        if args[:1] in (["install"], ["install-multiple"]):
            return self._install([Path(a) for a in args[1:]])
        if args[:1] == ["shell"]:
            command = args[1]
            if is_allowed_setting_change(command):  # The touch test's exception.
                self.shell_log.append(command)
                self.settings["pointer_location"] = command[-1]
                return RunResult(0, "", "")
            if is_allowed_package_change(command):  # The bloatware remover's exception.
                self.shell_log.append(command)
                return self._package_change(command.split(" "))
            check_shell_command_is_safe(command)  # The simulator enforces the same rule.
            self.shell_log.append(command)
            return self._shell(shlex.split(command))
        return RunResult(1, "", f"unsupported: {args}")

    def _package_change(self, words: list[str]) -> RunResult:
        package = words[-1]
        self.package_changes.append(" ".join(words))
        known = any(p == package for p, _v, _s in self.packages)
        verb = words[1]
        if not known:
            return RunResult(1, "", f"Unknown package: {package}")
        if package in self.protected_packages and verb in {"disable-user", "uninstall"}:
            return RunResult(255, "", f"Exception occurred while executing '{verb}':\n"
                             "java.lang.IllegalArgumentException: Cannot disable a protected "
                             "package: " + package)
        state = self.package_states.get(package, "enabled")
        if verb == "disable-user":
            self.package_states[package] = "disabled-user"
            return RunResult(0, f"Package {package} new state: disabled-user\n", "")
        if verb == "enable":
            if state == "uninstalled":
                return RunResult(255, "", f"Unknown package: {package}")
            self.package_states[package] = "enabled"
            return RunResult(0, f"Package {package} new state: enabled\n", "")
        if verb == "uninstall":
            self.package_states[package] = "uninstalled"
            return RunResult(0, "Success\n", "")
        if verb == "install-existing":
            self.package_states[package] = "enabled"
            return RunResult(0, f"Package {package} installed for user: 0\n", "")
        return RunResult(1, "", "unsupported")

    def _install(self, apks: list[Path]) -> RunResult:
        assert not any(str(a).startswith("-") for a in apks), "install options aren't allowed"
        self.installs.append([a.name for a in apks])
        data = apks[0].read_bytes()
        if not data.startswith(b"PK"):
            return RunResult(1, "Performing Streamed Install\n",
                             "adb: failed to install: Failure [INSTALL_PARSE_FAILED_NOT_APK]")
        package = data[2:].split(b"\n", 1)[0].decode() or "com.example.app"
        if any(p == package for p, _v, _s in self.packages):
            return RunResult(1, "Performing Streamed Install\n",
                             "adb: failed to install: Failure [INSTALL_FAILED_ALREADY_EXISTS: "
                             f"Attempt to re-install {package} without first uninstalling.]")
        self.packages.append((package, 1, False))
        return RunResult(0, "Performing Streamed Install\nSuccess\n", "")

    def binary(self, args: Sequence[str], timeout: float) -> tuple[int, bytes, str]:
        """``adb -s SERIAL exec-out …`` with raw bytes."""
        args = list(args)[1:]
        if args[:1] == ["-s"]:
            args = args[2:]
        if not self.connected:
            return 1, b"", "error: no devices/emulators found"
        if args == ["exec-out", "screencap", "-p"]:
            from io import BytesIO

            from PIL import Image

            out = BytesIO()
            Image.new("RGB", (108, 240), (40, 90, 200)).save(out, "PNG")
            self.screenshots += 1
            return 0, out.getvalue(), ""
        if args[:2] == ["exec-out", "screenrecord"]:
            if self.sdk < 26:
                return 0, b"Unknown option: --output-format\nUsage: screenrecord [options]", ""
            self.recordings += 1
            # An H.264 stream starts with an Annex B start code and SPS.
            return 0, b"\x00\x00\x00\x01\x67\x42\x00\x1f" + b"\x00" * 4096, ""
        return 1, b"", f"unsupported: {args}"

    def _push(self, local: Path, remote: str) -> RunResult:
        target = self.local(remote)
        data = local.read_bytes()
        self.pushes += 1
        limit = self.faults.disconnect_after_pushes
        if limit is not None and self.pushes > limit:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data[: self.faults.partial_bytes_on_disconnect])
            self.connected = False
            return RunResult(1, "", "adb: error: failed to copy: connection reset")
        if self.used_bytes() + len(data) > self.faults.capacity_bytes:
            return RunResult(1, "", f"adb: error: failed to copy '{local}' to '{remote}': "
                                    "remote No space left on device")
        target.parent.mkdir(parents=True, exist_ok=True)
        if self.faults.corrupt_pushes > 0:
            self.faults.corrupt_pushes -= 1
            data = data[: max(0, len(data) - 7)]
        target.write_bytes(data)
        stat = local.stat()
        os.utime(target, (stat.st_atime, stat.st_mtime))  # adb push keeps the mtime
        return RunResult(0, f"{local}: 1 file pushed, 0 skipped.\n", "")

    def _pull(self, remote: str, local: Path) -> RunResult:
        if remote.startswith(("/data/app/", "/system/app/")) and remote.endswith(".apk"):
            package = remote.split("/")[3].rsplit("-", 1)[0]
            local.write_bytes(b"PK" + package.encode() + b"\n" + b"apk" * 500)
            self.pulls += 1
            return RunResult(0, f"{remote}: 1 file pulled, 0 skipped.\n", "")
        source = self.local(remote)
        if not source.is_file():
            return RunResult(1, "", f"adb: error: failed to stat remote object '{remote}': "
                                    "No such file or directory")
        self.pulls += 1
        limit = self.faults.disconnect_after_pulls
        if limit is not None and self.pulls > limit:
            local.write_bytes(source.read_bytes()[:100])
            self.connected = False
            return RunResult(1, "", "adb: error: failed to copy: connection reset")
        shutil.copyfile(source, local)
        stat = source.stat()
        os.utime(local, (stat.st_atime, stat.st_mtime))  # pull -a keeps the date
        return RunResult(0, f"{remote}: 1 file pulled, 0 skipped.\n", "")

    def _find(self, words: list[str]) -> RunResult:
        folder = self.local(words[1])
        if not folder.is_dir():
            return RunResult(1, "", f"find: {words[1]}: No such file or directory")
        fmt = words[words.index("-c") + 1] if "-c" in words else "%n"
        shallow = "-maxdepth" in words
        kind = words[words.index("-type") + 1] if "-type" in words else None
        found = folder.iterdir() if shallow else folder.rglob("*")
        lines = []
        for p in sorted(found):
            if (kind == "f" and not p.is_file()) or (kind == "d" and not p.is_dir()):
                continue
            if kind is None and not shallow and not p.is_file():
                continue
            remote = f"{words[1].rstrip('/')}/{p.relative_to(folder).as_posix()}"
            st = p.stat()
            mode = "41f9" if p.is_dir() else "81b0"
            size = 4096 if p.is_dir() else st.st_size
            lines.append(fmt.replace("%s", str(size)).replace("%Y", str(int(st.st_mtime)))
                         .replace("%f", mode).replace("%n", remote))
        return RunResult(0, "\n".join(lines) + ("\n" if lines else ""), "")

    def _content_query(self, words: list[str]) -> RunResult:
        if not self.faults.contacts_readable:
            return RunResult(0, "Error while accessing provider:com.android.contacts\n"
                                "java.lang.SecurityException: Permission Denial\n", "")
        keys = words[words.index("--projection") + 1].split(":")
        out = []
        for n, row in enumerate(self.contacts):
            values = ", ".join(f"{k}={row.get(k) if row.get(k) is not None else 'NULL'}" for k in keys)
            out.append(f"Row: {n} {values}")
        return RunResult(0, "\n".join(out) + "\n" if out else "No result found.\n", "")

    def _shell(self, words: list[str]) -> RunResult:
        program = words[0]
        if program == "getprop":
            props = {
                "ro.product.manufacturer": self.manufacturer, "ro.product.model": self.model,
                "ro.build.version.release": self.release, "ro.build.version.sdk": str(self.sdk),
                "gsm.sim.state": "READY", "gsm.operator.alpha": "EE",
            }
            return RunResult(0, "".join(f"[{k}]: [{v}]\n" for k, v in props.items()), "")
        if program == "df":
            free = max(0, self.faults.capacity_bytes - self.used_bytes())
            total = self.faults.capacity_bytes // 1024
            return RunResult(0, "Filesystem 1K-blocks Used Available Use% Mounted on\n"
                                f"/dev/fuse {total} {self.used_bytes() // 1024} {free // 1024} "
                                "10% /storage/emulated\n", "")
        if program == "dumpsys" and words[1:2] == ["battery"]:
            status = "2" if self.battery_charging else "3"
            lines = ["Current Battery Service state:", "  AC powered: false",
                     f"  USB powered: {'true' if self.battery_charging else 'false'}",
                     "  Wireless powered: false", "  Max charging current: 500000",
                     "  Max charging voltage: 5000000", f"  status: {status}", "  health: 2",
                     "  present: true", f"  level: {self.battery_level}", "  scale: 100",
                     "  voltage: 4012", "  temperature: 291", "  technology: Li-ion"]
            if self.battery_cycles is not None and self.sdk >= 34:
                lines.append(f"  Charge cycle count: {self.battery_cycles}")
            return RunResult(0, "\n".join(lines) + "\n", "")
        if program == "du":
            lines = []
            for child in sorted(self.root.iterdir()):
                size = sum(p.stat().st_size for p in child.rglob("*") if p.is_file()) \
                    if child.is_dir() else child.stat().st_size
                lines.append(f"{(size + 1023) // 1024}\t{SDCARD}/{child.name}")
            lines.append(f"{40 * 1024 * 1024}\t{SDCARD}/Movies")  # A big folder.
            return RunResult(1, "\n".join(lines) + "\n",
                             f"du: {SDCARD}/Android/data: Permission denied\n")
        if program == "dumpsys" and words[1:2] == ["dropbox"]:
            if not self.faults.has_dropbox:
                return RunResult(0, "", "")
            tag = words[-1]
            out = []
            for n, (entry_tag, package) in enumerate(self.crash_entries):
                if entry_tag == tag:
                    out += ["========================================",
                            f"2026-11-{20 + n} 10:0{n}:00 {tag} (text, 1200 bytes)",
                            f"Process: {package}", "Flags: 0x38c83e44",
                            "java.lang.IllegalStateException: simulated", ""]
            return RunResult(0, "Drop box contents: %d entries\n" % len(out) + "\n".join(out),
                             "")
        if program == "dumpsys" and words[1:2] == ["batterystats"]:
            return RunResult(0, "Statistics since last charge:\n  Estimated power use (mAh):\n"
                                "    Capacity: 4410, Computed drain: 1210, actual drain: 1200\n"
                                "    Screen: 420\n    Uid 1000: 80.5\n"
                                "    Uid u0a171: 312 ( cpu=200 wake=12 )\n"
                                "    Uid u0a95: 41.2 ( cpu=30 )\n    Uid u0a12: 0\n", "")
        if program == "pm" and words[1:4] == ["list", "packages", "-U"]:
            uids = {"com.spotify.music": 10171, "com.whatsapp": 10095,
                    "com.android.chrome": 10012}
            return RunResult(0, "".join(f"package:{p} uid:{uids.get(p, 10500 + i)}\n"
                                        for i, (p, _v, _s) in enumerate(self.packages)), "")
        if program == "dumpsys" and words[1:2] == ["sensorservice"]:
            return RunResult(0, "Sensor Device:\nTotal 3 h/w sensors, 3 running\n"
                                "Sensor List:\n"
                                "0x0000000b) LSM6DSO Accelerometer | STMicro | ver: 1 | type: "
                                "android.sensor.accelerometer(1) | perm: n/a | flags: 0x0\n"
                                "0x0000000c) TMD3702 Proximity | AMS | ver: 1 | type: "
                                "android.sensor.proximity(8) | perm: n/a | flags: 0x3\n"
                                "0x0000000d) TMD3702 Light | AMS | ver: 1 | type: "
                                "android.sensor.light(5) | perm: n/a | flags: 0x2\n"
                                "Recent Sensor events:\n"
                                "LSM6DSO Accelerometer: last 2 events\n"
                                "\t 1 (ts=1.2, wall=10:00:00.100) 0.12, 9.79, 0.31, \n"
                                "\t 2 (ts=1.3, wall=10:00:00.200) 0.11, 9.80, 0.30, \n"
                                "TMD3702 Light: last 1 events\n"
                                "\t 1 (ts=1.4, wall=10:00:00.300) 212.00, \n", "")
        if program == "cmd" and words[1:2] in (["vibrator"], ["vibrator_manager"]):
            self.vibrations += 1
            return RunResult(0, "", "")
        if program == "cat" and words[-1].endswith(("/current_now", "/voltage_now")):
            if words[-1].endswith("current_now"):
                if self.current_now is None:
                    return RunResult(1, "", "Permission denied")
                return RunResult(0, self.current_now + "\n", "")
            return RunResult(0, "4012000\n", "")
        if program == "ip" and words[-1] == "wlan0":
            return RunResult(0, "30: wlan0: <BROADCAST,UP> mtu 1500\n"
                                "    inet 192.168.1.42/24 brd 192.168.1.255 scope global wlan0\n",
                             "")
        if program == "dumpsys" and words[1:2] == ["device_policy"]:
            return RunResult(0, "Current Device Policy Manager state:\n" + "".join(
                f"    Admin: ComponentInfo{{{p}/{p}.AdminReceiver}}\n"
                for p in self.device_admins), "")
        if program == "settings" and words[1:3] == ["get", "secure"]:
            if words[3] == "enabled_accessibility_services":
                return RunResult(0, ":".join(f"{p}/.Service" for p in self.accessibility)
                                 or "null", "")
            return RunResult(0, "com.google.android.gms/.NotificationListener\n", "")
        if program == "cmd" and words[1:3] == ["appops", "query-op"]:
            if words[-2] == "SYSTEM_ALERT_WINDOW":
                return RunResult(0, "com.facebook.orca\ncom.system.update.service\n", "")
            return RunResult(0, "com.android.chrome\n", "")
        if program == "dumpsys" and words[1:2] == ["telephony.registry"]:
            return RunResult(0, "  mServiceState=0 0 home EE EE 23430 mOperatorAlphaLong=EE, "
                                "mDataNetworkType=LTE\n  mSignalStrength=SignalStrength:{"
                                "mLte=CellSignalStrengthLte: rssi=-67 rsrp=-96 rsrq=-10 "
                                "rssnr=12 level=3}\n", "")
        if program == "dumpsys" and words[1:2] == ["wifi"]:
            return RunResult(0, "Wi-Fi is enabled\nmWifiInfo SSID: \"Home\", BSSID: "
                                "aa:bb:cc:dd:ee:ff, RSSI: -58, Link speed: 433Mbps, Tx Link "
                                "speed: 433Mbps, Frequency: 5180MHz, Net ID: 3\n", "")
        if program == "ping":
            if words[-1] == "dns.google":
                return RunResult(0, "PING dns.google (8.8.8.8) 56(84) bytes of data.\n", "")
            return RunResult(0, "3 packets transmitted, 3 received, 0% packet loss\n"
                                "rtt min/avg/max/mdev = 11.2/14.7/19.0/3.2 ms\n", "")
        if program == "logcat":
            assert "-d" in words, "logcat must only be dumped"
            return RunResult(0, "--------- beginning of main\n"
                                "11-30 10:00:00.000  1000  1000 I ActivityManager: Start proc\n"
                                "11-30 10:00:01.000 10171 10171 E AndroidRuntime: FATAL "
                                "EXCEPTION: main\n", "")
        if program == "cat" and words[-1].startswith("/sys/class/power_supply/battery/"):
            name = words[-1].rsplit("/", 1)[-1]
            values = {"charge_full_design": "4410000", "charge_full": "3880000"}
            if self.battery_cycles is not None:
                values["cycle_count"] = str(self.battery_cycles)
            if name in values:
                return RunResult(0, values[name] + "\n", "")
            return RunResult(1, "", f"cat: {words[-1]}: Permission denied")
        if program == "pm" and words[1] == "path":
            package = words[2]
            for name, _v, is_system in self.packages:
                if name == package:
                    folder = "/system/app" if is_system else "/data/app"
                    paths = [f"{folder}/{name}-1/base.apk"]
                    if name == "com.spotify.music":  # An app delivered as split APKs.
                        paths.append(f"{folder}/{name}-1/split_config.arm64_v8a.apk")
                    return RunResult(0, "".join(f"package:{p}\n" for p in paths), "")
            return RunResult(1, "", "")
        if program == "pm" and words[1:3] == ["list", "packages"]:
            system = "-s" in words
            show = "--show-versioncode" in words and self.sdk >= 28
            if "--show-versioncode" in words and not show:
                return RunResult(0, "Unknown option: --show-versioncode\n", "")
            lines = []
            for package, version, is_system in self.packages:
                if is_system != system:
                    continue
                state = self.package_states.get(package, "enabled")
                if state == "uninstalled" and "-u" not in words:
                    continue
                if "-d" in words and state != "disabled-user":
                    continue
                if "-e" in words and state == "disabled-user":
                    continue
                folder = "/system/app" if is_system else "/data/app"
                line = f"package:{folder}/{package}-1/base.apk={package}"
                lines.append(line + (f" versionCode:{version}" if show else ""))
            return RunResult(0, "\n".join(lines) + "\n", "")
        if program == "mkdir":
            self.local(words[-1]).mkdir(parents=True, exist_ok=True)
            return RunResult(0, "", "")
        if program == "find":
            return self._find(words)
        if program == "stat":
            path = self.local(words[-1])
            if not path.is_file():
                return RunResult(1, "", f"stat: '{words[-1]}': No such file or directory")
            return RunResult(0, f"{path.stat().st_size}\n", "")
        if program == "sha256sum":
            if not self.faults.has_sha256sum:
                return RunResult(127, "", "/system/bin/sh: sha256sum: not found")
            path = self.local(words[-1])
            if not path.is_file():
                return RunResult(1, "", "No such file")
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            return RunResult(0, f"{digest}  {words[-1]}\n", "")
        if program == "content" and words[1] == "call":
            self.media_scans += 1
            return RunResult(0, "Result: Bundle[{}]\n", "")
        if program == "content" and words[1] == "query":
            if "content://com.android.contacts/data" in words:
                return self._content_query(words)
            return RunResult(0, "Row: 0 _id=4242\n", "")
        if program == "am":
            if words[1] == "broadcast":
                self.media_scans += 1
            else:
                self.opened_intents.append(words[-1])
            return RunResult(0, "Starting: Intent { }\n", "")
        return RunResult(127, "", f"{program}: not found")


def wipe(root: Path) -> None:
    """Reset the simulated phone's storage (test helper, PC-side folder only)."""
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)


class UsbHub:
    """Several simulated phones on one PC: answers ``adb devices`` for all of them and sends
    each ``adb -s SERIAL …`` to the right phone."""

    def __init__(self, *phones: SimulatedAndroid):
        self.phones = {p.serial: p for p in phones}

    def binary(self, args: Sequence[str], timeout: float) -> tuple[int, bytes, str]:
        args = list(args)
        phone = self.phones.get(args[2]) if args[1:2] == ["-s"] else None
        if phone is None:
            return 1, b"", "error: device not found"
        return phone.binary(args, timeout)

    def __call__(self, args: Sequence[str], timeout: float) -> RunResult:
        args = list(args)
        if args[1:3] == ["devices", "-l"]:
            lines = []
            for phone in self.phones.values():
                out = phone(args, timeout).stdout.splitlines()
                lines += [line for line in out[1:] if line.strip()]
            return RunResult(0, "List of devices attached\n" + "".join(f"{x}\n" for x in lines) + "\n", "")
        if args[1:2] == ["-s"]:
            phone = self.phones.get(args[2]) or next(
                (p for p in self.phones.values() if p.wifi_connected == args[2]), None)
            if phone is None:
                return RunResult(1, "", f"error: device '{args[2]}' not found")
            return phone(args, timeout)
        if args[1:2] in (["connect"], ["pair"], ["disconnect"]):
            return next(iter(self.phones.values()))(args, timeout)
        if args[1:] in (["start-server"], ["kill-server"]):
            for phone in self.phones.values():
                phone(args, timeout)
            return RunResult(0, "", "")
        if len(self.phones) == 1:
            return next(iter(self.phones.values()))(args, timeout)
        return RunResult(1, "", "error: more than one device/emulator")
