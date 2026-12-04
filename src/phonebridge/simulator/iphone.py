"""A simulated iPhone: detection, backups (with faults) and a realistic sample library."""

from __future__ import annotations

import hashlib
import io
import logging
import plistlib
import shutil
import sqlite3
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from phonebridge.backup.reader import BackupPasswordRequired, PlainBackup, read_backup_info
from phonebridge.domain import guidance
from phonebridge.domain.devices import DetectionResult, IPhoneInfo, IPhoneStatus
from phonebridge.domain.guidance import PhoneBridgeError
from phonebridge.services.backup_service import DeviceBackupFacts

log = logging.getLogger(__name__)

SIM_UDID = "00008110-SIMULATED0001"
SIM_PASSWORD = "correct horse battery staple"


class ConnectionTerminatedError(ConnectionError):
    """Same name as pymobiledevice3's disconnect error."""


# --- Sample library ---------------------------------------------------------------------


@dataclass
class SampleFile:
    domain: str
    path: str
    data: bytes
    mtime: datetime


def _ts(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


def _image(color: tuple[int, int, int], size=(320, 240), fmt="HEIF", taken: str = "",
           orientation: int = 1, gps: bool = False) -> bytes:
    import pillow_heif
    from PIL import Image

    pillow_heif.register_heif_opener()
    image = Image.new("RGB", size, color)
    # A diagonal stripe so orientation mistakes are visible in a viewer.
    for i in range(min(size)):
        image.putpixel((i, i), (255, 255, 255))
    exif = Image.Exif()
    exif[0x010F] = "Apple"
    exif[0x0110] = "iPhone 13"
    exif[0x0112] = orientation
    if taken:
        exif[0x0132] = taken.replace("-", ":").replace("T", " ")
        exif.get_ifd(0x8769)[0x9003] = taken.replace("-", ":").replace("T", " ")
    if gps:
        exif.get_ifd(0x8825).update({1: "N", 2: (51.0, 30.0, 0.0), 3: "W", 4: (0.0, 7.0, 0.0)})
    out = io.BytesIO()
    image.save(out, fmt, exif=exif.tobytes(), quality=90)
    return out.getvalue()


def _video(codec: str) -> bytes:
    """A 1-second test video, real if ffmpeg can make it, otherwise placeholder bytes."""
    from phonebridge.transfer.media import ffmpeg_path

    exe = ffmpeg_path()
    if exe:
        encoder = "libx265" if codec == "hevc" else "libx264"
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "v.mov"
            result = subprocess.run(
                [exe, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                 "testsrc=duration=1:size=160x120:rate=15", "-c:v", encoder,
                 "-pix_fmt", "yuv420p", str(out)],
                capture_output=True, timeout=120,
            )
            if result.returncode == 0 and out.exists():
                return out.read_bytes()
    return f"simulated {codec} video".encode() * 200


def _address_book() -> tuple[bytes, bytes]:
    import tempfile

    from PIL import Image

    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "ab.sqlitedb"
        db = sqlite3.connect(db_path)
        db.executescript("""
            CREATE TABLE ABPerson (ROWID INTEGER PRIMARY KEY, First TEXT, Last TEXT,
                Middle TEXT, Prefix TEXT, Suffix TEXT, Nickname TEXT, Organization TEXT,
                Department TEXT, JobTitle TEXT, Note TEXT, Birthday TEXT);
            CREATE TABLE ABMultiValue (UID INTEGER PRIMARY KEY, record_id INTEGER,
                property INTEGER, identifier INTEGER, label INTEGER, value TEXT);
            CREATE TABLE ABMultiValueLabel (ROWID INTEGER PRIMARY KEY, value TEXT);
            CREATE TABLE ABMultiValueEntry (parent_id INTEGER, key INTEGER, value TEXT);
            CREATE TABLE ABMultiValueEntryKey (ROWID INTEGER PRIMARY KEY, value TEXT);
            INSERT INTO ABMultiValueLabel VALUES (1,'_$!<Mobile>!$_'),(2,'_$!<Home>!$_'),
                (3,'_$!<Work>!$_'),(4,'iPhone'),(5,'Gym locker');
            INSERT INTO ABMultiValueEntryKey VALUES (1,'Street'),(2,'City'),(3,'State'),
                (4,'ZIP'),(5,'Country');
        """)
        people = [
            ("Amara", "Okafor", "", "", "", "", "", "", "", "Met at the conference; vegan", "-31622400"),
            ("José", "Núñez", "Luis", "Dr.", "", "Pepe", "Clínica Sol", "Cardiology", "Surgeon", "", None),
            ("李", "雷", "", "", "", "", "", "", "", "", None),
            ("Priya", "Raman", "", "", "", "", "Acme; Sons, Ltd", "", "CFO", "Line one\nLine two", "300000000"),
            ("", "", "", "", "", "", "Corner Pizza", "", "", "", None),
            (None, None, None, None, None, None, None, None, None, None, None),  # empty record
        ]
        people += [(f"Contact{i:02d}", "Example", "", "", "", "", "", "", "", "", None)
                   for i in range(1, 21)]
        uid = 0
        for rowid, person in enumerate(people, start=1):
            db.execute("INSERT INTO ABPerson VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (rowid, *person))
            if not any(person):
                continue
            uid += 1
            db.execute("INSERT INTO ABMultiValue VALUES (?,?,3,0,1,?)",
                       (uid, rowid, f"+44 7700 900{rowid:03d}"))
            if rowid in (1, 2, 4):
                uid += 1
                db.execute("INSERT INTO ABMultiValue VALUES (?,?,4,0,3,?)",
                           (uid, rowid, f"person{rowid}@example.com"))
                uid += 1
                db.execute("INSERT INTO ABMultiValue VALUES (?,?,5,0,2,NULL)", (uid, rowid))
                for key, value in ((1, f"{rowid} High St; Flat 2"), (2, "Manchester"),
                                   (3, "Greater Manchester"), (4, "M1 1AA"), (5, "United Kingdom")):
                    db.execute("INSERT INTO ABMultiValueEntry VALUES (?,?,?)", (uid, key, value))
            if rowid == 2:
                uid += 1
                db.execute("INSERT INTO ABMultiValue VALUES (?,?,3,0,5,'+34 600 000 000')",
                           (uid, rowid))
        db.commit()
        db.close()
        book = db_path.read_bytes()

        images_path = Path(tmp) / "img.sqlitedb"
        images = sqlite3.connect(images_path)
        images.execute("CREATE TABLE ABFullSizeImage (record_id INTEGER, data BLOB)")
        jpeg = io.BytesIO()
        Image.new("RGB", (64, 64), (40, 120, 200)).save(jpeg, "JPEG")
        images.execute("INSERT INTO ABFullSizeImage VALUES (1, ?)", (jpeg.getvalue(),))
        images.commit()
        images.close()
        return book, images_path.read_bytes()


def sample_library() -> list[SampleFile]:
    cam = "CameraRollDomain"
    dcim = "Media/DCIM/100APPLE"
    files = [
        SampleFile(cam, f"{dcim}/IMG_0001.HEIC", _image((200, 60, 60), taken="2021-05-02T10:11:12", gps=True), _ts("2021-05-02T10:11:12")),
        SampleFile(cam, f"{dcim}/IMG_0002.HEIC", _image((60, 160, 60), (240, 320), taken="2022-08-19T18:00:00", orientation=6), _ts("2022-08-19T18:00:00")),
        SampleFile(cam, f"{dcim}/IMG_0003.HEIC", _image((60, 60, 200), taken="2023-01-01T00:00:01"), _ts("2023-01-01T00:00:01")),
        SampleFile(cam, f"{dcim}/IMG_0004.JPG", _image((220, 200, 40), fmt="JPEG", taken="2023-03-03T12:00:00"), _ts("2023-03-03T12:00:00")),
        SampleFile(cam, f"{dcim}/IMG_0005.PNG", _image((90, 90, 90), (200, 400), fmt="PNG"), _ts("2023-04-04T09:00:00")),
        # Live Photo: still + motion clip with the same name.
        SampleFile(cam, f"{dcim}/IMG_0006.HEIC", _image((10, 200, 200), taken="2024-02-14T19:30:00"), _ts("2024-02-14T19:30:00")),
        SampleFile(cam, f"{dcim}/IMG_0006.MOV", _video("hevc"), _ts("2024-02-14T19:30:00")),
        # Edited photo: original, Apple edit instructions, and the rendered edit.
        SampleFile(cam, f"{dcim}/IMG_0007.HEIC", _image((120, 40, 160), taken="2024-06-01T08:00:00"), _ts("2024-06-01T08:00:00")),
        SampleFile(cam, f"{dcim}/IMG_0007.AAE", b"<?xml version='1.0'?><plist/>", _ts("2024-06-01T08:05:00")),
        SampleFile(cam, "Media/PhotoData/Mutations/DCIM/100APPLE/IMG_0007/Adjustments/FullSizeRender.jpg",
                   _image((250, 250, 250), fmt="JPEG", taken="2024-06-01T08:00:00"), _ts("2024-06-01T08:05:00")),
        # Videos.
        SampleFile(cam, f"{dcim}/IMG_0008.MOV", _video("hevc"), _ts("2024-07-20T15:45:00")),
        SampleFile(cam, f"{dcim}/IMG_0009.MP4", _video("h264"), _ts("2024-08-08T08:08:08")),
        # Same file name in the next folder (iPhones restart numbering after 9999).
        SampleFile(cam, "Media/DCIM/101APPLE/IMG_0001.HEIC", _image((30, 30, 30), taken="2025-01-10T10:00:00"), _ts("2025-01-10T10:00:00")),
        # Not photos: must be ignored.
        SampleFile(cam, "Media/PhotoData/Photos.sqlite", b"SQLite format 3\x00" + b"\x00" * 100, _ts("2025-01-10T10:00:00")),
    ]
    book, images = _address_book()
    files += [
        SampleFile("HomeDomain", "Library/AddressBook/AddressBook.sqlitedb", book, _ts("2025-01-10T10:00:00")),
        SampleFile("HomeDomain", "Library/AddressBook/AddressBookImages.sqlitedb", images, _ts("2025-01-10T10:00:00")),
        SampleFile("MediaDomain", "Media/Recordings/20240101 101010.m4a", b"m4a" * 300, _ts("2024-01-01T10:10:10")),
    ]
    from phonebridge.simulator.apple_apps import apple_app_files
    from phonebridge.simulator.whatsapp import whatsapp_files

    files += [SampleFile(*f) for f in apple_app_files()]
    files += whatsapp_files(SampleFile, _ts("2025-01-10T10:00:00"))
    return files


def _mbfile(size: int, mtime: datetime) -> bytes:
    stamp = int(mtime.timestamp())
    root = {"Size": size, "LastModified": stamp, "Birth": stamp, "ProtectionClass": 3,
            "Mode": 0o100644, "$class": plistlib.UID(2)}
    archive = {"$version": 100000, "$archiver": "NSKeyedArchiver",
               "$top": {"root": plistlib.UID(1)},
               "$objects": ["$null", root, {"$classname": "MBFile", "$classes": ["MBFile"]}]}
    return plistlib.dumps(archive, fmt=plistlib.FMT_BINARY)


def write_backup(folder: Path, files: list[SampleFile], encrypted: bool,
                 device_name: str = "Sam's iPhone", udid: str = "", ios_version: str = "18.1",
                 product_type: str = "iPhone14,5") -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "Manifest.db").unlink(missing_ok=True)
    db = sqlite3.connect(folder / "Manifest.db")
    db.execute("CREATE TABLE Files (fileID TEXT PRIMARY KEY, domain TEXT, relativePath TEXT, "
               "flags INTEGER, file BLOB)")
    for f in files:
        fid = hashlib.sha1(f"{f.domain}-{f.path}".encode()).hexdigest()
        db.execute("INSERT INTO Files VALUES (?,?,?,1,?)",
                   (fid, f.domain, f.path, _mbfile(len(f.data), f.mtime)))
        target = folder / fid[:2] / fid
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(f.data)
    db.commit()
    db.close()
    with (folder / "Manifest.plist").open("wb") as handle:
        plistlib.dump({"IsEncrypted": encrypted, "Version": "10.0"}, handle)
    with (folder / "Info.plist").open("wb") as handle:
        plistlib.dump({"Device Name": device_name, "Product Type": product_type,
                       "Product Version": ios_version, "Unique Identifier": udid or SIM_UDID,
                       "Last Backup Date": datetime.now()}, handle)


_LIBRARY_CACHE: list[SampleFile] | None = None


def cached_library() -> list[SampleFile]:
    global _LIBRARY_CACHE
    if _LIBRARY_CACHE is None:
        _LIBRARY_CACHE = sample_library()
    return _LIBRARY_CACHE


def simulated_png(width: int, height: int, rgb: tuple[int, int, int]) -> bytes:
    from phonebridge.domain.png import solid_png

    return solid_png(width, height, rgb)


# --- Backup backend ---------------------------------------------------------------------


@dataclass
class IPhoneFaults:
    disconnect_at_percent: float | None = None
    restore_disconnect_at_percent: float | None = None
    setup_state_unreadable: bool = False


@dataclass
class SimulatedIPhone:
    """One iPhone. ``setup_done=False`` makes it a new iPhone still on its setup screens."""

    encrypted: bool = False
    used_bytes: int = 3 * 10**9
    faults: IPhoneFaults = field(default_factory=IPhoneFaults)
    backups_run: list[dict] = field(default_factory=list)
    status: IPhoneStatus = IPhoneStatus.READY
    connected: bool = True
    driver_installed: bool = True
    udid: str = SIM_UDID
    name: str = "Sam's iPhone"
    model: str = "iPhone 13"
    product_type: str = "iPhone14,5"
    ios_version: str = "18.1"
    setup_done: bool | None = True
    restored_from: list[dict] = field(default_factory=list)  # What was restored onto it.
    writes: int = 0  # Anything that changed this phone (only a restore does).

    # IPhoneBackupBackend
    async def facts(self, udid: str) -> DeviceBackupFacts:
        return DeviceBackupFacts(will_encrypt=self.encrypted, used_bytes=self.used_bytes)

    async def backup(self, udid: str, directory: Path, full: bool, progress) -> None:
        self.backups_run.append({"full": full})
        folder = directory / udid
        folder.mkdir(parents=True, exist_ok=True)
        for pct in range(0, 101, 10):
            limit = self.faults.disconnect_at_percent
            if limit is not None and pct >= limit:
                (folder / "Status.plist").write_bytes(b"partial")
                self.faults.disconnect_at_percent = None  # The user plugs it back in.
                raise ConnectionTerminatedError("Simulated cable pull")
            progress(float(pct))
        write_backup(folder, cached_library(), self.encrypted, self.name, self.udid,
                     self.ios_version, self.product_type)

    # IPhoneRestoreBackend
    async def state(self, udid: str):
        from phonebridge.services.restore_service import NewIPhoneState

        if not self.connected:
            raise ConnectionTerminatedError("Simulated: iPhone not connected")
        return NewIPhoneState(self._setup_state(), self.ios_version)

    async def restore(self, udid: str, backup_folder: Path, source_udid: str,
                      password: str | None, progress) -> None:
        if not self.connected:
            raise ConnectionTerminatedError("Simulated: iPhone not connected")
        info = read_backup_info(backup_folder)
        if info.encrypted and password != SIM_PASSWORD:
            raise RuntimeError("Simulated: the backup password is incorrect")
        for pct in range(0, 101, 10):
            limit = self.faults.restore_disconnect_at_percent
            if limit is not None and pct >= limit:
                self.faults.restore_disconnect_at_percent = None
                raise ConnectionTerminatedError("Simulated cable pull during restore")
            progress(float(pct))
        self.writes += 1
        self.restored_from.append({"source": source_udid, "name": info.device_name,
                                   "folder": str(backup_folder)})
        self.name = info.device_name or self.name
        self.setup_done = True  # It restarts and finishes setup with the old phone's data.

    # Device info (read-only)
    battery_level: int = 64
    battery_cycles: int = 538
    battery_health_percent: int = 86

    async def raw(self, udid: str):
        from phonebridge.devices.iphone_info import IPhoneRaw

        if not self.connected:
            raise ConnectionTerminatedError("Simulated: iPhone not connected")
        design = 3227
        return IPhoneRaw(
            values={"DeviceName": self.name, "ProductType": self.product_type,
                    "MarketingName": self.model, "ProductVersion": self.ios_version,
                    "BuildVersion": "22B83", "SerialNumber": "F2LSIMULATED",
                    "ModelNumber": "MLPF3", "RegionInfo": "B/A",
                    "InternationalMobileEquipmentIdentity": "356789104512345",
                    "SIMStatus": self.sim_status,
                    "CarrierBundleInfoArray": [{"CFBundleIdentifier": "com.apple.EE_uk"}]},
            disk={"TotalDiskCapacity": 128 * 10**9,
                  "TotalDataAvailable": 128 * 10**9 - self.used_bytes - 12 * 10**9},
            battery={"BatteryCurrentCapacity": self.battery_level, "BatteryIsCharging": True,
                     "ExternalConnected": True},
            power={"CycleCount": self.battery_cycles, "DesignCapacity": design,
                   "NominalChargeCapacity": design * self.battery_health_percent // 100,
                   "Temperature": 2950, "Voltage": 3880, "IsCharging": True})

    async def browse(self, udid: str) -> list[dict]:
        if not self.connected:
            raise ConnectionTerminatedError("Simulated: iPhone not connected")
        return [
            {"CFBundleIdentifier": "net.whatsapp.WhatsApp", "CFBundleDisplayName": "WhatsApp",
             "CFBundleShortVersionString": "24.20.79", "StaticDiskUsage": 210_000_000,
             "DynamicDiskUsage": 1_400_000_000},
            {"CFBundleIdentifier": "org.videolan.vlc-ios", "CFBundleDisplayName": "VLC",
             "CFBundleShortVersionString": "3.6.4", "StaticDiskUsage": 90_000_000},
            {"CFBundleIdentifier": "com.burbn.instagram", "CFBundleName": "Instagram",
             "CFBundleShortVersionString": "350.0"},
        ]

    # Troubleshooting (crash reports are only copied, never cleared)
    in_recovery: bool = False
    trust_on_ask: bool = True  # Asking again makes it trust (the user taps Trust).
    crash_files: dict[str, bytes] = field(default_factory=lambda: {
        "Spotify-2026-11-28-101500.ips": b'{"app_name":"Spotify","bug_type":"309"}\n{}',
        "Spotify-2026-11-29-090000.ips": b'{"app_name":"Spotify","bug_type":"309"}\n{}',
        "panic-full-2026-11-30-071200.000.ips": (
            b'{"bug_type":"210","os_version":"iPhone OS 18.1 (22B83)"}\n'
            b'{"panicString":"panic(cpu 1 caller 0xfffffff0): userspace watchdog timeout: no '
            b'successful checkins from thermalmonitord\\nMissing sensor(s): mic1 "}'),
        "Retired/JetsamEvent-2026-11-27-220000.ips": b'{"bug_type":"298"}\n{}',
    })

    async def pair(self, udid: str) -> None:
        if not self.connected:
            raise ConnectionTerminatedError("Simulated: iPhone not connected")
        if not self.trust_on_ask:
            raise RuntimeError("Simulated: the user didn't answer")
        self.status = IPhoneStatus.READY

    async def crash_reports(self, udid: str, out: Path) -> int:
        if not self.connected:
            raise ConnectionTerminatedError("Simulated: iPhone not connected")
        for name, data in self.crash_files.items():
            target = out / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        return len(self.crash_files)

    async def syslog(self, udid: str, seconds: float, out: Path) -> int:
        if not self.connected:
            raise ConnectionTerminatedError("Simulated: iPhone not connected")
        lines = [f"Nov 30 10:00:{n:02d} iPhone SpringBoard[58] <Notice>: simulated line {n}"
                 for n in range(int(max(1, min(seconds, 60))) * 3)]
        out.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return len(lines)

    async def syslog_stream(self, udid: str):
        import asyncio

        n = 0
        while self.connected:
            n += 1
            process = ("SpringBoard[58]", "backboardd[71]", "locationd[90]")[n % 3]
            yield f"Nov 30 10:{n // 60 % 60:02d}:{n % 60:02d} iPhone {process} <Notice>: line {n}"
            await asyncio.sleep(0.02)
        raise ConnectionTerminatedError("Simulated: iPhone unplugged")

    managed_by: str | None = None  # An organisation, for a supervised / MDM iPhone.
    sim_status: str = "kCTSIMSupportSIMStatusReady"

    async def management(self, udid: str) -> tuple[dict, list[str]]:
        if not self.connected:
            raise ConnectionTerminatedError("Simulated: iPhone not connected")
        if self.managed_by:
            return ({"IsSupervised": True, "OrganizationName": self.managed_by,
                     "ConfigurationWasApplied": True}, [f"{self.managed_by} MDM"])
        return {"IsSupervised": False}, []

    screenshots_available: bool = True  # False: no developer image / Developer Mode.

    async def screenshot(self, udid: str) -> bytes:
        if not self.connected:
            raise ConnectionTerminatedError("Simulated: iPhone not connected")
        if not self.screenshots_available:
            raise RuntimeError("Simulated: com.apple.mobile.screenshotr isn't available")
        return simulated_png(117, 253, (30, 90, 200))

    def exit_recovery(self) -> bool:
        if not self.in_recovery:
            return False
        self.in_recovery = False
        return True

    def _setup_state(self) -> bool | None:
        return None if self.faults.setup_state_unreadable else self.setup_done

    # Detector
    def info(self) -> IPhoneInfo:
        ready = self.status is IPhoneStatus.READY
        return IPhoneInfo(
            self.udid, self.status, name=self.name if ready and self.setup_done else None,
            model=self.model, product_type=self.product_type, ios_version=self.ios_version,
            setup_done=self._setup_state() if ready else None)

    def detect(self) -> DetectionResult:
        if not self.driver_installed:
            return DetectionResult(problem=guidance.APPLE_DRIVER_MISSING)
        if not self.connected:
            return DetectionResult()
        return DetectionResult((self.info(),))


class IPhoneHub:
    """Several simulated iPhones on one PC: a detector plus backup and restore backends
    that send each call to the iPhone with that UDID."""

    def __init__(self, *phones: SimulatedIPhone):
        self.phones = {p.udid: p for p in phones}
        self.driver_installed = True

    def _phone(self, udid: str) -> SimulatedIPhone:
        phone = self.phones.get(udid)
        if phone is None or not phone.connected:
            raise ConnectionTerminatedError(f"Simulated: no iPhone {udid}")
        return phone

    def detect(self) -> DetectionResult:
        if not self.driver_installed:
            return DetectionResult(problem=guidance.APPLE_DRIVER_MISSING)
        return DetectionResult(tuple(p.info() for p in self.phones.values() if p.connected))

    async def facts(self, udid: str) -> DeviceBackupFacts:
        return await self._phone(udid).facts(udid)

    async def backup(self, udid: str, directory: Path, full: bool, progress) -> None:
        await self._phone(udid).backup(udid, directory, full, progress)

    async def state(self, udid: str):
        return await self._phone(udid).state(udid)

    async def restore(self, udid: str, backup_folder: Path, source_udid: str,
                      password: str | None, progress) -> None:
        await self._phone(udid).restore(udid, backup_folder, source_udid, password, progress)

    async def raw(self, udid: str):
        return await self._phone(udid).raw(udid)

    async def browse(self, udid: str) -> list[dict]:
        return await self._phone(udid).browse(udid)

    async def pair(self, udid: str) -> None:
        await self._phone(udid).pair(udid)

    async def crash_reports(self, udid: str, out: Path) -> int:
        return await self._phone(udid).crash_reports(udid, out)

    async def syslog(self, udid: str, seconds: float, out: Path) -> int:
        return await self._phone(udid).syslog(udid, seconds, out)

    def exit_recovery(self) -> bool:
        return any(p.exit_recovery() for p in self.phones.values())

    async def screenshot(self, udid: str) -> bytes:
        return await self._phone(udid).screenshot(udid)

    def syslog_stream(self, udid: str):
        return self._phone(udid).syslog_stream(udid)

    async def management(self, udid: str):
        return await self._phone(udid).management(udid)


NEW_IPHONE_UDID = "00008120-SIMULATEDNEW1"


def make_new_iphone(**kwargs) -> SimulatedIPhone:
    """A brand-new iPhone 16 waiting on its setup screens."""
    values = {"udid": NEW_IPHONE_UDID, "name": "iPhone", "model": "iPhone 16",
              "product_type": "iPhone17,3", "ios_version": "18.2", "setup_done": False,
              "used_bytes": 10**9}
    values.update(kwargs)
    return SimulatedIPhone(**values)


def simulated_open(folder: Path, password: str | None):
    """Stands in for opening an encrypted backup: checks the simulated password."""
    from phonebridge.backup.categories import inventory
    from phonebridge.backup.session import OpenedBackup

    info = read_backup_info(folder)
    if info.encrypted:
        if not password:
            raise BackupPasswordRequired()
        if password != SIM_PASSWORD:
            raise PhoneBridgeError(guidance.WRONG_BACKUP_PASSWORD)
    backup = PlainBackup(info)
    return OpenedBackup(backup, inventory(backup.manifest))


def copy_backup(source: Path, destination: Path) -> None:
    shutil.copytree(source, destination, dirs_exist_ok=True)
