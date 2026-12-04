"""End-to-end simulations of real-life situations, with a pass/fail report.

Each scenario runs the real PhoneBridge services (detection, backup, backup reading,
planning, transfer, verification, resume) against simulated phones, injects a fault,
and checks the outcome. Run them with ``python tools/simulate.py``.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import shutil
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from html import escape as html_escape
from pathlib import Path

from phonebridge.backup.categories import SPECS, Category
from phonebridge.backup.reader import BackupPasswordRequired
from phonebridge.backup.session import OpenedBackup
from phonebridge.devices.adb import Adb, RunResult
from phonebridge.devices.android import AndroidDetector
from phonebridge.devices.android_target import AndroidTarget
from phonebridge.domain import guidance
from phonebridge.domain.devices import AndroidStatus, IPhoneStatus
from phonebridge.domain.guidance import PhoneBridgeError
from phonebridge.services.backup_service import BackupInterrupted, BackupService
from phonebridge.services.device_monitor import DeviceMonitor, Readiness
from phonebridge.services.transfer_service import LowStorage, TransferInterrupted, TransferService
from phonebridge.simulator.android import AndroidFaults, SimulatedAndroid
from phonebridge.simulator.iphone import (
    SIM_PASSWORD,
    SIM_UDID,
    SimulatedIPhone,
    cached_library,
    simulated_open,
)
from phonebridge.transfer.photos import DEST_DIR, PhotoOptions
from phonebridge.transfer.plan import Selection

DESTRUCTIVE_WORDS = ("rm ", "rmdir", " mv ", "dd ", "pm uninstall", "pm clear", "content delete")


@dataclass
class Check:
    description: str
    passed: bool
    detail: str = ""


@dataclass
class ScenarioResult:
    name: str
    summary: str
    checks: list[Check] = field(default_factory=list)
    error: str | None = None
    seconds: float = 0.0

    @property
    def passed(self) -> bool:
        return self.error is None and all(c.passed for c in self.checks)

    def check(self, description: str, passed: bool, detail: str = "") -> bool:
        self.checks.append(Check(description, bool(passed), detail))
        return bool(passed)


class Sim:
    """A PC with a simulated iPhone and Android phone plugged in."""

    def __init__(self, root: Path, *, encrypted: bool = False, android_sdk: int = 34,
                 android_faults: AndroidFaults | None = None):
        self.root = root
        self.work = root / "work"
        self.iphone = SimulatedIPhone(encrypted=encrypted)
        release = {28: "9", 29: "10", 31: "12", 34: "14"}.get(android_sdk, "14")
        self.android = SimulatedAndroid(root / "android-sdcard", sdk=android_sdk, release=release,
                                        faults=android_faults or AndroidFaults())
        self.adb = Adb("adb", runner=self.android)
        self.backups = BackupService(self.iphone, self.work, disk_free=lambda _p: 500 * 10**9)
        self.transfers = TransferService(self.work)

    def monitor(self) -> DeviceMonitor:
        return DeviceMonitor(self.iphone, AndroidDetector(lambda: self.adb))

    def target(self) -> AndroidTarget:
        return AndroidTarget(self.adb, self.android.serial, self.android.sdk)

    def backup(self):
        plan = asyncio.run(self.backups.plan(SIM_UDID))
        return asyncio.run(self.backups.run(plan, lambda _p: None))

    def open(self, password: str | None = None) -> OpenedBackup:
        return simulated_open(self.work / "backups" / SIM_UDID, password)

    def journal(self):
        return self.transfers.journal_for(SIM_UDID, self.android.serial)

    def transfer(self, opened: OpenedBackup, selection: Selection):
        plan = self.transfers.plan(opened, selection)
        outcome = self.transfers.run(plan, self.target(), self.journal())
        return plan, outcome

    def phone_files(self, folder: str = DEST_DIR) -> dict[str, bytes]:
        return {k: v for k, v in self.android.files().items() if k.startswith(folder + "/")}


def default_selection(sdk: int = 34, **photo_overrides) -> Selection:
    base = PhotoOptions.defaults_for(sdk)
    options = PhotoOptions(**{**base.__dict__, **photo_overrides})
    return Selection(frozenset({Category.PHOTOS, Category.CONTACTS}), options)


def _no_destructive_commands(sim: Sim, result: ScenarioResult) -> None:
    bad = [c for c in sim.android.shell_log if any(w in f" {c} " for w in DESTRUCTIVE_WORDS)]
    result.check("No delete/move/uninstall command was ever sent to the phone", not bad,
                 "; ".join(bad))


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --- Scenarios --------------------------------------------------------------------------


def scenario_happy_path(root: Path) -> ScenarioResult:
    r = ScenarioResult("Happy path (Android 9)", "Detect, back up, read and move photos and "
                       "contacts to an older Android phone that needs HEIC converted.")
    sim = Sim(root, android_sdk=28)
    snapshot = sim.monitor().poll()
    r.check("Both phones detected and ready", snapshot.readiness is Readiness.READY)
    info = sim.backup()
    r.check("Backup created", info.device_name == "Sam's iPhone")
    opened = sim.open()
    stats = opened.stats
    r.check("Inventory counts 11 photos and videos", stats[Category.PHOTOS].items == 11,
            f"found {stats[Category.PHOTOS].items}")
    selection = default_selection(28)
    r.check("HEIC conversion is on by default for Android 9", selection.photos.heic_to_jpg)
    plan, outcome = sim.transfer(opened, selection)
    report = outcome.report
    r.check("Every planned item was copied", len(report.copied) == len(plan.items),
            f"{len(report.copied)}/{len(plan.items)} copied, failed: "
            f"{[(f.label, f.reason) for f in report.failed]}")
    files = sim.phone_files()
    names = sorted(p.rsplit("/", 1)[-1] for p in files)
    r.check("No HEIC files on the phone (all converted)", not any(n.lower().endswith(".heic") for n in names),
            ", ".join(names))
    r.check("Edited version copied instead of the original (IMG_0007)",
            files.get(f"{DEST_DIR}/IMG_0007.jpg", b"")[:2] == b"\xff\xd8")
    r.check("Same-numbered photo from the next folder kept as a separate file",
            f"{DEST_DIR}/IMG_0001 (2).jpg" in files, ", ".join(names))
    r.check(".AAE edit files and the Photos database were not copied",
            not any(n.lower().endswith((".aae", ".sqlite")) for n in names))
    r.check("Live Photo motion clip left out by default", "IMG_0006_live.MOV" not in names)

    from PIL import Image

    jpg = sim.android.local(f"{DEST_DIR}/IMG_0002.jpg")
    with Image.open(jpg) as image:
        exif = image.getexif()
        r.check("Converted photo keeps its date taken (EXIF)",
                str(exif.get(0x0132, "")).startswith("2022:08:19"), str(exif.get(0x0132)))
        r.check("Rotated photo comes out upright, with no rotation flag left to double-apply",
                image.size == (320, 240) and exif.get(0x0112, 1) == 1,
                f"{image.size}, orientation {exif.get(0x0112)}")
    with Image.open(sim.android.local(f"{DEST_DIR}/IMG_0001.jpg")) as image:
        r.check("GPS location kept", bool(image.getexif().get_ifd(0x8825)))
    mtime = time.gmtime(jpg.stat().st_mtime)
    r.check("File date on the phone matches when the photo was taken",
            (mtime.tm_year, mtime.tm_mon, mtime.tm_mday) == (2022, 8, 19), time.asctime(mtime))

    vcf = sim.android.files().get("/sdcard/Download/PhoneBridge/iPhone contacts.vcf", b"").decode()
    r.check("Contacts file has 25 contacts (empty record skipped)", vcf.count("BEGIN:VCARD") == 25,
            f"{vcf.count('BEGIN:VCARD')} cards")
    r.check("Accented and Chinese names survive", "Núñez" in vcf and "李" in vcf)
    r.check("Custom phone label kept", "TYPE=Gym locker" in vcf)
    r.check("Contact photo included", "PHOTO;ENCODING=b;TYPE=JPEG:" in vcf)
    r.check("Contacts import screen opened on the phone", outcome.contacts_import_opened is True)
    r.check("Gallery refreshed", sim.android.media_scans > 0)
    _no_destructive_commands(sim, r)
    opened.close()
    return r


def scenario_modern_android_keeps_heic(root: Path) -> ScenarioResult:
    r = ScenarioResult("Modern Android keeps HEIC", "Android 14 opens HEIC itself, so photos are "
                       "copied untouched by default (smaller, identical to the iPhone's).")
    sim = Sim(root, android_sdk=34)
    sim.backup()
    opened = sim.open()
    selection = default_selection(34)
    r.check("HEIC conversion off by default on Android 14", not selection.photos.heic_to_jpg)
    sim.transfer(opened, selection)
    files = sim.phone_files()
    original = next(f.data for f in cached_library() if f.path.endswith("100APPLE/IMG_0003.HEIC"))
    r.check("HEIC copied byte-for-byte", files.get(f"{DEST_DIR}/IMG_0003.HEIC") == original)
    opened.close()
    return r


def scenario_choose_categories(root: Path) -> ScenarioResult:
    r = ScenarioResult("Unticking categories", "Photos already in Google Photos: only contacts are "
                       "moved. Then photos only, without videos.")
    sim = Sim(root)
    sim.backup()
    opened = sim.open()
    plan, _ = sim.transfer(opened, Selection(frozenset({Category.CONTACTS})))
    r.check("Only the contacts file was planned", [i.category for i in plan.items] == [Category.CONTACTS])
    r.check("Nothing written to the camera folder", not sim.phone_files())
    plan, _ = sim.transfer(opened, default_selection(include_videos=False))
    names = [p.rsplit("/", 1)[-1] for p in sim.phone_files()]
    r.check("No videos copied when videos are unticked",
            not any(n.lower().endswith((".mov", ".mp4")) for n in names), ", ".join(names))
    opened.close()
    return r


def scenario_live_and_video_conversion(root: Path) -> ScenarioResult:
    r = ScenarioResult("Live Photos and video conversion", "Optional extras: keep the Live Photo "
                       "motion clip, and convert HEVC videos to H.264 for older phones.")
    sim = Sim(root, android_sdk=28)
    sim.backup()
    opened = sim.open()
    from phonebridge.transfer.media import ffmpeg_path, video_codec

    selection = default_selection(28, include_live_motion=True, convert_videos=True)
    _, outcome = sim.transfer(opened, selection)
    names = sorted(p.rsplit("/", 1)[-1] for p in sim.phone_files())
    r.check("Live Photo motion clip copied next to the still", "IMG_0006_live.mp4" in names,
            ", ".join(names))
    if ffmpeg_path():
        codec = video_codec(sim.android.local(f"{DEST_DIR}/IMG_0008.mp4"))
        r.check("HEVC video converted to H.264", codec == "h264", str(codec))
    r.check("Nothing failed", not outcome.report.failed,
            str([(f.label, f.reason) for f in outcome.report.failed]))
    opened.close()
    return r


def scenario_cable_pulled_during_backup(root: Path) -> ScenarioResult:
    r = ScenarioResult("Cable pulled during the backup", "The iPhone disconnects at 40%. The user "
                       "plugs it back in and resumes.")
    sim = Sim(root)
    sim.iphone.faults.disconnect_at_percent = 40
    plan = asyncio.run(sim.backups.plan(SIM_UDID))
    try:
        asyncio.run(sim.backups.run(plan, lambda _p: None))
        r.check("Disconnect reported", False, "no error raised")
    except BackupInterrupted as exc:
        r.check("Disconnect reported with resume guidance", exc.guidance is guidance.BACKUP_INTERRUPTED)
    plan = asyncio.run(sim.backups.plan(SIM_UDID))
    r.check("Next attempt resumes instead of starting over", plan.resume)
    info = asyncio.run(sim.backups.run(plan, lambda _p: None))
    r.check("Resumed backup completes", info is not None)
    r.check("Second run was incremental", sim.iphone.backups_run[-1]["full"] is False)
    return r


def scenario_cable_pulled_during_transfer(root: Path) -> ScenarioResult:
    r = ScenarioResult("Cable pulled during the transfer", "The Android phone disconnects in the "
                       "middle of copying the 5th file, leaving half a file behind.")
    sim = Sim(root, android_faults=AndroidFaults(disconnect_after_pushes=4))
    sim.backup()
    opened = sim.open()
    selection = default_selection()
    try:
        sim.transfer(opened, selection)
        r.check("Disconnect reported", False, "no error raised")
    except TransferInterrupted as exc:
        r.check("Disconnect reported, 4 files already safe", len(exc.report.copied) == 4,
                f"{len(exc.report.copied)} copied")
    partial_files = len(sim.phone_files())
    r.check("A partial file was left on the phone (as with a real pulled cable)", partial_files == 4,
            f"{partial_files} files")
    sim.android.reconnect()
    plan, outcome = sim.transfer(opened, selection)
    report = outcome.report
    earlier = [x for x in report.copied if "earlier run" in x.reason]
    r.check("Resume doesn't copy the first 4 files again", len(earlier) == 4, f"{len(earlier)}")
    r.check("Everything is on the phone after resuming", len(report.copied) == len(plan.items),
            f"{len(report.copied)}/{len(plan.items)}")
    files = sim.phone_files()
    r.check("The half-written file was completed, not duplicated",
            not any(" (2)." in p and "IMG_0001" not in p for p in files),
            ", ".join(sorted(p.rsplit('/', 1)[-1] for p in files)))
    sizes_ok = all(sim.target().size_of(x.dest_path) == x.bytes for x in report.copied if x.bytes)
    r.check("Every file on the phone has the right size", sizes_ok)
    _no_destructive_commands(sim, r)
    opened.close()
    return r


def scenario_run_twice_and_existing_files(root: Path) -> ScenarioResult:
    r = ScenarioResult("Running again and files already on the phone", "The user runs the transfer "
                       "twice, and the phone already has a different photo with the same name.")
    sim = Sim(root)
    sim.backup()
    opened = sim.open()
    users_own = b"the user's own photo, must never be touched"
    path = sim.android.local(f"{DEST_DIR}/IMG_0004.JPG")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(users_own)
    before = _sha(users_own)
    plan, first = sim.transfer(opened, default_selection())
    r.check("User's existing file untouched", _sha(path.read_bytes()) == before)
    files = sim.phone_files()
    r.check("Our copy saved under a new name instead", f"{DEST_DIR}/IMG_0004 (2).JPG" in files)

    shutil.rmtree(sim.work / "transfers")  # Forget the journal: rely on what's on the phone.
    _, second = sim.transfer(opened, default_selection())
    r.check("Second run copies nothing new", not second.report.copied,
            f"{len(second.report.copied)} copied")
    r.check("Second run reports items as already on the phone",
            len(second.report.skipped) == len(plan.items), f"{len(second.report.skipped)} skipped")
    r.check("No duplicates created", len(sim.phone_files()) == len(files))
    opened.close()
    return r


def scenario_low_storage(root: Path) -> ScenarioResult:
    r = ScenarioResult("Low storage on the Android phone", "The phone has 1 MB free before "
                       "starting; then another fills up during the copy.")
    sim = Sim(root, android_faults=AndroidFaults(capacity_bytes=1_000_000))
    sim.backup()
    opened = sim.open()
    try:
        sim.transfer(opened, default_selection())
        r.check("Low storage caught before copying", False, "no error")
    except LowStorage as exc:
        r.check("Low storage caught before copying anything", exc.guidance is guidance.LOW_ANDROID_STORAGE)
    r.check("Nothing was written", not sim.android.files())

    sim2 = Sim(root / "second", android_faults=AndroidFaults(capacity_bytes=20_000))
    sim2.backup()
    opened2 = sim2.open()
    from phonebridge.transfer import engine as engine_module

    margin = engine_module.SPACE_MARGIN_BYTES
    engine_module.SPACE_MARGIN_BYTES = -10**9  # Pretend the estimate was too optimistic.
    try:
        sim2.transfer(opened2, default_selection())
        r.check("Running out of space mid-way is reported", False, "no error")
    except TransferInterrupted as exc:
        r.check("Running out of space mid-way stops safely and reports it",
                str(exc) == "storage full", str(exc))
    finally:
        engine_module.SPACE_MARGIN_BYTES = margin
    opened.close()
    opened2.close()
    return r


def scenario_wrong_password(root: Path) -> ScenarioResult:
    r = ScenarioResult("Encrypted backup and a wrong password", "The user mistypes the backup "
                       "password, then gets it right.")
    sim = Sim(root, encrypted=True)
    sim.backup()
    try:
        sim.open()
        r.check("Password asked for", False)
    except BackupPasswordRequired:
        r.check("Password asked for", True)
    try:
        sim.open("letmein")
        r.check("Wrong password rejected", False)
    except PhoneBridgeError as exc:
        r.check("Wrong password rejected with a friendly message",
                exc.guidance is guidance.WRONG_BACKUP_PASSWORD)
    opened = sim.open(SIM_PASSWORD)
    r.check("Right password opens the backup", opened.stats[Category.PHOTOS].items == 11)
    session = (sim.work / "sessions" / f"{SIM_UDID}.json").read_text()
    r.check("Password not saved anywhere in the session file", SIM_PASSWORD not in session)
    opened.close()
    return r


def scenario_verification(root: Path) -> ScenarioResult:
    r = ScenarioResult("Copy verification", "A copy gets corrupted once (retried and fixed), one "
                       "always fails (reported), and a phone without sha256sum.")
    sim = Sim(root, android_faults=AndroidFaults(corrupt_pushes=1))
    sim.backup()
    opened = sim.open()
    _, outcome = sim.transfer(opened, Selection(frozenset({Category.CONTACTS})))
    r.check("Corrupted copy detected and redone", outcome.report.copied and not outcome.report.failed)
    opened.close()

    sim2 = Sim(root / "b", android_faults=AndroidFaults(corrupt_pushes=2))
    sim2.backup()
    opened2 = sim2.open()
    _, outcome2 = sim2.transfer(opened2, Selection(frozenset({Category.CONTACTS})))
    failed = outcome2.report.failed
    r.check("A copy that keeps failing is reported with a reason",
            len(failed) == 1 and "didn't match" in failed[0].reason,
            failed[0].reason if failed else "no failure")
    opened2.close()

    sim3 = Sim(root / "c", android_faults=AndroidFaults(has_sha256sum=False))
    sim3.backup()
    opened3 = sim3.open()
    _, outcome3 = sim3.transfer(opened3, default_selection())
    r.check("Phone without sha256sum: size checks still pass", not outcome3.report.failed)
    opened3.close()
    return r


def scenario_detection_problems(root: Path) -> ScenarioResult:
    r = ScenarioResult("Connection problems", "No Apple driver, iPhone not trusted, USB debugging "
                       "not allowed, Android not plugged in.")
    sim = Sim(root)
    sim.iphone.driver_installed = False
    snap = sim.monitor().poll()
    r.check("Missing Apple driver explained", snap.iphone_problem is guidance.APPLE_DRIVER_MISSING)
    sim.iphone.driver_installed = True
    sim.iphone.status = IPhoneStatus.WAITING_FOR_TRUST
    snap = sim.monitor().poll()
    r.check("Untrusted iPhone: asks the user to tap Trust",
            snap.iphone_problem is guidance.IPHONE_WAITING_FOR_TRUST)
    sim.android.faults.unauthorized = True
    snap = sim.monitor().poll()
    r.check("USB debugging not allowed yet: explained",
            snap.android is not None and snap.android.status is AndroidStatus.UNAUTHORIZED
            and snap.android_problem is guidance.ANDROID_UNAUTHORIZED)
    sim.android.connected = False
    snap = sim.monitor().poll()
    r.check("Android not found: USB debugging steps shown",
            snap.android_problem is guidance.ANDROID_NOT_FOUND)
    r.check("Can't continue until both are ready", snap.readiness is Readiness.NEEDS_ATTENTION)
    return r


# --- WhatsApp -----------------------------------------------------------------------------


class _LogCapture(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))


def _reading_leaves_database_unchanged(root: Path) -> bool:
    """Behavioural check (works in the packaged app too, where there's no source code)."""
    from phonebridge.simulator.iphone import SampleFile
    from phonebridge.simulator.whatsapp import whatsapp_files
    from phonebridge.transfer.whatsapp import read_chats

    db = next(f for f in whatsapp_files(SampleFile, time.time()) if f.path == "ChatStorage.sqlite")
    path = root / "ChatStorage.sqlite"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(db.data)
    before = _sha(path.read_bytes())
    chats = read_chats(path, lambda _p: None)
    leftovers = [p.name for p in path.parent.iterdir() if p.name.startswith("ChatStorage.sqlite-")]
    return bool(chats) and _sha(path.read_bytes()) == before and not leftovers


def _whatsapp_selection() -> Selection:
    return Selection(frozenset({Category.WHATSAPP}), PhotoOptions())


def _archive_links_resolve(sim: Sim, folder: str) -> list[str]:
    """Every relative link in every archive page points at a file that is on the phone."""
    import posixpath
    import re
    from urllib.parse import unquote

    files = sim.android.files()
    broken = []
    for path, data in files.items():
        if not (path.startswith(folder + "/") and path.endswith(".html")):
            continue
        for href in re.findall(r'(?:href|src)="([^"]+)"', data.decode("utf-8")):
            if href.startswith(("http", "data:")):
                continue
            target = posixpath.normpath(posixpath.join(posixpath.dirname(path), unquote(href)))
            if target not in files:
                broken.append(f"{path.rsplit('/', 1)[-1]} -> {href}")
    return broken


def scenario_whatsapp_archive(root: Path) -> ScenarioResult:
    from phonebridge.simulator.whatsapp import HTML_TEXT, LONG_CHAT_MESSAGES, SECRET_TEXT

    r = ScenarioResult("WhatsApp readable archive", "Chats, groups, photos, a voice note, a "
                       "document, a location, a deleted message and an attachment missing from "
                       "the backup become a readable archive on the Android phone.")
    capture = _LogCapture()
    logging.getLogger("phonebridge").addHandler(capture)
    previous_level = logging.getLogger("phonebridge").level
    logging.getLogger("phonebridge").setLevel(logging.DEBUG)
    try:
        sim = Sim(root)
        sim.backup()
        opened = sim.open()
        plan, outcome = sim.transfer(opened, _whatsapp_selection())
    finally:
        logging.getLogger("phonebridge").removeHandler(capture)
        logging.getLogger("phonebridge").setLevel(previous_level)
    report = outcome.report
    summary = plan.whatsapp
    r.check("Archive planned", summary is not None)
    if summary is None:
        return r
    folder = summary.folder
    r.check("4 chats (the status-updates list is left out)", summary.chats == 4, str(summary.chats))
    r.check("Every archive file copied and checked", len(report.copied) == len(plan.items)
            and not report.failed, f"{len(report.copied)}/{len(plan.items)}, failed: "
            f"{[(f.label, f.reason) for f in report.failed]}")
    files = sim.android.files()
    r.check("index.html is in /sdcard/WhatsApp-Archive", f"{folder}/index.html" in files
            and folder.startswith("/sdcard/WhatsApp-Archive/"), folder)
    r.check("Nothing written outside the archive folder",
            all(p.startswith(folder + "/") for p in files), ", ".join(sorted(files))[:300])
    pages = {p.rsplit("/", 1)[-1]: v.decode("utf-8") for p, v in files.items() if p.endswith(".html")}
    amara = pages.get("0001 Amara Okafor.html", "")
    r.check("Message that looks like HTML is shown as text, never run",
            "<script>" not in amara and html_escape(HTML_TEXT) in amara)
    r.check("Photo shown with an embedded thumbnail", "data:image/jpeg;base64," in amara)
    r.check("Voice note playable from the page", "<audio" in amara)
    r.check("Missing attachment explained", "not in the iPhone backup" in amara)
    r.check("Deleted message shown as deleted", "This message was deleted" in amara)
    group = pages.get("0002 Family 🏡.html", "")
    r.check("Group chat shows who said what, unknown members as numbers",
            "Amara Okafor" in group and "+447700900003" in group)
    r.check("Right-to-left text and emoji survive", "مرحبا" in group and "🏡" in folder + group)
    media = [p for p in files if "/media/" in p]
    r.check("Both photos named IMG-group.jpg kept (second renamed)",
            any(p.endswith("/IMG-group.jpg") for p in media)
            and any(p.endswith("/IMG-group (2).jpg") for p in media), ", ".join(media))
    long_pages = [n for n in pages if n.startswith("0005 Long chat")]
    expected = -(-LONG_CHAT_MESSAGES // 1500)
    r.check(f"Long chat split into {expected} pages", len(long_pages) == expected,
            ", ".join(long_pages))
    r.check("Plain-text copy of every chat", sum(p.endswith(".txt") for p in files) == 4)
    broken = _archive_links_resolve(sim, folder)
    r.check("Every link in the archive works", not broken, "; ".join(broken[:5]))
    leaked = [line for line in capture.lines if SECRET_TEXT in line or "Saturday?" in line]
    r.check("No message text in the log", not leaked, leaked[0] if leaked else "")
    r.check("The WhatsApp app's own folders were not touched",
            not any("com.whatsapp" in c for c in sim.android.shell_log))

    _, again = sim.transfer(opened, _whatsapp_selection())
    r.check("Running again copies nothing twice (identical files are skipped)",
            not again.report.copied or all("earlier run" in x.reason for x in again.report.copied))
    sim.transfers.journal_for(SIM_UDID, sim.android.serial).path.unlink()
    _, fresh = sim.transfer(opened, _whatsapp_selection())
    r.check("Even without the journal, the same archive is recognised as already there",
            len(fresh.report.skipped) == len(plan.items) and not fresh.report.copied,
            f"{len(fresh.report.skipped)} skipped, {len(fresh.report.copied)} copied")
    _no_destructive_commands(sim, r)
    opened.close()
    return r


def scenario_whatsapp_cable_pull(root: Path) -> ScenarioResult:
    r = ScenarioResult("WhatsApp archive with a cable pull", "The cable comes out while the "
                       "archive's media is being copied; the user resumes.")
    sim = Sim(root, android_faults=AndroidFaults(disconnect_after_pushes=3), encrypted=True)
    sim.backup()
    opened = sim.open(SIM_PASSWORD)
    try:
        sim.transfer(opened, _whatsapp_selection())
        r.check("Disconnect reported", False, "no error raised")
    except TransferInterrupted as exc:
        r.check("Disconnect reported, 3 files already safe", len(exc.report.copied) == 3,
                str(len(exc.report.copied)))
    sim.android.reconnect()
    plan, outcome = sim.transfer(opened, _whatsapp_selection())
    r.check("Everything is there after resuming (encrypted backup)",
            len(outcome.report.copied) == len(plan.items) and not outcome.report.failed)
    folder = plan.whatsapp.folder if plan.whatsapp else ""
    extra = set(sim.android.files()) - {item.dest_path for item in plan.items}
    r.check("No duplicate or leftover files from the interrupted copy", not extra,
            ", ".join(sorted(extra)))
    broken = _archive_links_resolve(sim, folder)
    r.check("Every link in the archive works", not broken, "; ".join(broken[:5]))
    _no_destructive_commands(sim, r)
    opened.close()
    return r


def scenario_whatsapp_guide(root: Path) -> ScenarioResult:
    from phonebridge.domain.devices import AndroidInfo
    from phonebridge.domain.whatsapp_migration import CheckState, migration_guide

    r = ScenarioResult("WhatsApp official move: guidance", "PhoneBridge checks whether "
                       "WhatsApp's own move can work and explains it; it never moves chats into "
                       "WhatsApp itself.")
    old = migration_guide(AndroidInfo("s", AndroidStatus.READY, android_version="9", sdk=28))
    new = migration_guide(AndroidInfo("s", AndroidStatus.READY, android_version="14", sdk=34))
    unknown = migration_guide(None)
    r.check("Android 9: says the official move isn't available, offers the archive",
            old.possible is False and "archive" in old.headline)
    r.check("Android 14: version check passes", new.checks[0].state is CheckState.OK)
    r.check("Factory reset and same number are left for the user to confirm",
            all(c.state is CheckState.CONFIRM for c in new.checks[1:3]))
    r.check("Warns that a reset erases the Android phone, so WhatsApp goes first",
            "erases" in new.warning and "first" in new.warning)
    r.check("No phone plugged in: asks to plug it in", unknown.checks[0].state is CheckState.CONFIRM)
    r.check("Reading WhatsApp's database leaves it byte-for-byte unchanged",
            _reading_leaves_database_unchanged(root))
    return r


def _everything(sdk: int = 34) -> Selection:
    return Selection(frozenset(Category), PhotoOptions.defaults_for(sdk))


ALLOWED_ROOTS = ("/sdcard/DCIM/FromiPhone/", "/sdcard/Download/PhoneBridge/",
                 "/sdcard/Messages-Archive/", "/sdcard/WhatsApp-Archive/",
                 "/sdcard/Recordings/From iPhone/", "/sdcard/Documents/iPhone Notes/",
                 "/sdcard/Documents/From iPhone/")


def scenario_everything(root: Path) -> ScenarioResult:
    from phonebridge.simulator import apple_apps
    from phonebridge.simulator.whatsapp import SECRET_TEXT

    r = ScenarioResult("Every category at once", "Photos, contacts, calendar, texts and "
                       "iMessages, WhatsApp, voice memos, notes and Files documents from an "
                       "encrypted backup, in one run.")
    capture = _LogCapture()
    logger = logging.getLogger("phonebridge")
    logger.addHandler(capture)
    previous_level = logger.level
    logger.setLevel(logging.DEBUG)
    try:
        sim = Sim(root, encrypted=True)
        sim.backup()
        opened = sim.open(SIM_PASSWORD)
        plan, outcome = sim.transfer(opened, _everything())
    finally:
        logger.removeHandler(capture)
        logger.setLevel(previous_level)
    report = outcome.report
    r.check("Every item copied and checked", len(report.copied) == len(plan.items)
            and not report.failed, f"{len(report.copied)}/{len(plan.items)}, failed: "
            f"{[(f.label, f.reason) for f in report.failed]}")
    copied = {x.category for x in report.copied}
    iphone_categories = {spec.category for spec in SPECS}
    r.check("All 8 categories reached the phone", copied == iphone_categories,
            ", ".join(sorted(c.value for c in iphone_categories - copied)))
    files = sim.android.files()
    stray = [p for p in files if not p.startswith(ALLOWED_ROOTS)]
    r.check("Nothing written outside PhoneBridge's own folders", not stray, ", ".join(stray))

    ics = files.get("/sdcard/Download/PhoneBridge/iPhone calendar.ics", b"").decode()
    r.check("Calendar: 6 events, repeating class with its moved week, reminders left out",
            ics.count("BEGIN:VEVENT") == 6 and "RRULE:FREQ=WEEKLY;COUNT=10" in ics
            and "RECURRENCE-ID" in ics and "Buy milk" not in ics)
    r.check("Calendar import offered on the phone, not forced",
            len(sim.android.opened_intents) == 1, f"{len(sim.android.opened_intents)} screens opened (contacts only expected)")

    notes = {p.rsplit("/", 1)[-1] for p in files if p.startswith("/sdcard/Documents/iPhone Notes/")}
    r.check("Notes: 4 readable notes, locked and deleted ones left out, same titles kept apart",
            notes == {"Ideas.txt", "Paint colours hall stairs.txt", "Shopping list.txt",
                      "Shopping list (2).txt"} and plan.locked_notes == 1, ", ".join(sorted(notes)))
    memos = {p.rsplit("/", 1)[-1] for p in files if p.startswith("/sdcard/Recordings/")}
    r.check("Voice memos named with their titles", f"{apple_apps.TITLED_MEMO} (2024-03-01).m4a"
            in memos and len(memos) == 4, ", ".join(sorted(memos)))
    docs = sorted(p for p in files if p.startswith("/sdcard/Documents/From iPhone/"))
    r.check("Files app: folders kept, hidden files and trash left out",
            "/sdcard/Documents/From iPhone/Tax/receipts/train.pdf" in docs and len(docs) == 3
            and not any("/." in p for p in docs), ", ".join(docs))

    messages = plan.messages
    r.check("Messages archive planned", messages is not None)
    if messages is not None:
        pages = {p.rsplit("/", 1)[-1]: v.decode("utf-8") for p, v in files.items()
                 if p.startswith(messages.folder) and p.endswith(".html")}
        amara = pages.get("0001 Amara Okafor.html", "")
        r.check("Messages: names come from the iPhone's contacts", bool(amara),
                ", ".join(sorted(pages)))
        r.check("Messages: iOS 16+ text (attributedBody) is shown",
                apple_apps.MESSAGES_SECRET in amara)
        unknown = next((v for k, v in pages.items() if apple_apps.UNKNOWN_NUMBER in k), "")
        r.check("Messages: text that looks like HTML is shown, never run",
                "<img src=x" not in unknown and html_escape(apple_apps.MESSAGES_HTML) in unknown)
        broken = _archive_links_resolve(sim, messages.folder)
        r.check("Messages: every link in the archive works", not broken, "; ".join(broken[:5]))
    leaked = [line for line in capture.lines
              if SECRET_TEXT in line or apple_apps.MESSAGES_SECRET in line]
    r.check("No message or note text in the log", not leaked, leaked[0] if leaked else "")
    r.check("No password in the log", not any(SIM_PASSWORD in line for line in capture.lines))

    sim.transfers.journal_for(SIM_UDID, sim.android.serial).path.unlink()
    _, again = sim.transfer(opened, _everything())
    r.check("Second run, even without the journal, copies nothing twice",
            not again.report.copied and len(again.report.skipped) == len(plan.items),
            f"{len(again.report.copied)} copied")
    _no_destructive_commands(sim, r)
    opened.close()
    return r


def scenario_everything_cable_pull(root: Path) -> ScenarioResult:
    r = ScenarioResult("Every category, cable pulled twice", "The Android phone disconnects "
                       "twice while notes, voice memos and the archives are being copied.")
    sim = Sim(root, android_faults=AndroidFaults(disconnect_after_pushes=6))
    sim.backup()
    opened = sim.open()
    pulls = 0
    plan = outcome = None
    for _attempt in range(5):
        try:
            plan, outcome = sim.transfer(opened, _everything())
            break
        except TransferInterrupted:
            pulls += 1
            sim.android.reconnect()
            if pulls == 1:
                sim.android.faults.disconnect_after_pushes = sim.android.pushes + 9
    r.check("Two disconnects reported", pulls == 2, str(pulls))
    if outcome is None or plan is None:
        r.check("Finished after resuming", False)
        return r
    r.check("Everything is there after resuming", not outcome.report.failed
            and len(outcome.report.copied) + len(outcome.report.skipped) == len(plan.items))
    extra = set(sim.android.files()) - {item.dest_path for item in plan.items}
    r.check("No duplicate or leftover files", not extra, ", ".join(sorted(extra)))
    _no_destructive_commands(sim, r)
    opened.close()
    return r


# --- Android to Android -----------------------------------------------------------------

A2A_ALL = frozenset({Category.PHOTOS, Category.CONTACTS, Category.FILES, Category.MUSIC,
                     Category.VOICE_MEMOS})


class TwoAndroids:
    """A PC with an old and a new Android phone plugged in."""

    def __init__(self, root: Path, old_faults: AndroidFaults | None = None,
                 new_faults: AndroidFaults | None = None):
        from phonebridge.devices.android_source import AndroidSource
        from phonebridge.domain.devices import AndroidInfo
        from phonebridge.simulator.android import UsbHub
        from phonebridge.simulator.old_android import OLD_SERIAL, make_old_phone
        from phonebridge.transfer.android_plan import AndroidSession, scan

        self.old = make_old_phone(root / "old", faults=old_faults or AndroidFaults())
        self.new = SimulatedAndroid(root / "new", serial="SIMNEWPHONE01", model="Pixel 9",
                                    faults=new_faults or AndroidFaults())
        self.adb = Adb("adb", runner=UsbHub(self.old, self.new))
        self.monitor = DeviceMonitor(SimulatedIPhone(), AndroidDetector(lambda: self.adb))
        self.source = AndroidSource(self.adb, OLD_SERIAL)
        info = AndroidInfo(OLD_SERIAL, AndroidStatus.READY, "Samsung", "Galaxy S10", "12", 31)
        self.session = AndroidSession(self.source, info, scan(self.source))
        self.transfers = TransferService(root / "work")
        self.target = AndroidTarget(self.adb, self.new.serial, self.new.sdk)

    def run(self, categories=A2A_ALL):
        plan = self.transfers.plan(self.session, Selection(categories))
        journal = self.transfers.journal_for(self.session.source_id, self.new.serial)
        return plan, self.transfers.run(plan, self.target, journal)

    def old_untouched(self, before: dict[str, bytes], r: ScenarioResult) -> None:
        r.check("The old phone was only read (nothing written, moved or deleted)",
                self.old.files() == before and self.old.pushes == 0
                and not any(w in f" {c} " for c in self.old.shell_log for w in DESTRUCTIVE_WORDS))


def scenario_android_to_android(root: Path) -> ScenarioResult:
    from phonebridge.simulator.old_android import GOOGLE_CONTACT, LOCAL_CONTACT, SIM_CONTACT

    r = ScenarioResult("Android to Android", "A Samsung Galaxy S10 moves to a Pixel 9: photos, "
                       "downloads, music, recordings and the contacts saved on the phone.")
    rig = TwoAndroids(root)
    pair = rig.monitor.poll().android_pair()
    r.check("Both phones found, the older Android guessed as the old phone",
            pair is not None and pair[0].serial == rig.old.serial, str(pair))
    before = rig.old.files()
    plan, outcome = rig.run()
    report = outcome.report
    r.check("Everything copied and verified", not report.failed
            and len(report.copied) == len(plan.items), f"{len(report.copied)}/{len(plan.items)}")
    new_files = rig.new.files()
    same = all(new_files.get(f"/sdcard/{f.relative}") == (rig.old.root / f.relative).read_bytes()
               for files in rig.session.result.files.values() for f in files)
    r.check("Every file is in the same folder with the same contents", same)
    dates = all(int((rig.new.root / f.relative).stat().st_mtime) == int(f.mtime)
                for files in rig.session.result.files.values() for f in files)
    r.check("Every file keeps its original date", dates)
    r.check("Thumbnails, the gallery's trash and app data are left behind",
            not any("/." in p or "Android/data" in p for p in new_files))
    vcf = new_files.get("/sdcard/Download/PhoneBridge/Old phone contacts.vcf", b"").decode()
    r.check("Phone and SIM contacts copied; Google contacts left to sync by themselves",
            LOCAL_CONTACT in vcf and SIM_CONTACT in vcf and GOOGLE_CONTACT not in vcf)
    rig.old_untouched(before, r)
    _, again = rig.run()
    r.check("Running again copies nothing twice",
            not any(x for x in again.report.copied if "earlier run" not in x.reason))
    return r


def scenario_android_to_android_unplugged(root: Path) -> ScenarioResult:
    r = ScenarioResult("Android to Android, old phone unplugged", "The old phone's cable comes "
                       "out after 3 files have been read; the user plugs it back in.")
    rig = TwoAndroids(root, old_faults=AndroidFaults(disconnect_after_pulls=3))
    before = rig.old.files()
    try:
        rig.run()
        r.check("Disconnect reported", False, "no error raised")
    except TransferInterrupted as exc:
        r.check("Disconnect reported, nothing marked as failed",
                not exc.report.failed and len(exc.report.copied) == 4,
                f"{len(exc.report.copied)} copied, {len(exc.report.failed)} failed")
    rig.old.reconnect()
    rig.old.faults.disconnect_after_pulls = None
    plan, outcome = rig.run()
    r.check("Everything is there after resuming", not outcome.report.failed
            and len(outcome.report.copied) == len(plan.items))
    extra = set(rig.new.files()) - {i.dest_path for i in plan.items}
    r.check("No duplicate or leftover files", not extra, ", ".join(sorted(extra)))
    rig.old_untouched(before, r)
    return r


def scenario_android_contacts_locked(root: Path) -> ScenarioResult:
    from phonebridge.ui.transfer_presenter import choice_rows

    r = ScenarioResult("Android to Android, contacts locked", "The old phone doesn't let a PC "
                       "read its contacts (some makers block it).")
    rig = TwoAndroids(root, old_faults=AndroidFaults(contacts_readable=False))
    row = next(x for x in choice_rows(rig.session.stats, "android")
               if x.category is Category.CONTACTS)
    r.check("Contacts shown as unavailable, with the Export to .vcf steps",
            not row.available and "Export" in row.note, row.note)
    plan, outcome = rig.run()
    r.check("Everything else still copies", not outcome.report.failed
            and len(outcome.report.copied) == len(plan.items) > 0)
    return r


# --- iPhone to iPhone --------------------------------------------------------------------


class TwoIPhones:
    """A PC with the old iPhone and a new iPhone still on its setup screens."""

    def __init__(self, root: Path, encrypted: bool = False, **new_kwargs):
        from phonebridge.services.restore_service import RestoreService
        from phonebridge.simulator.iphone import IPhoneHub, make_new_iphone

        self.old = SimulatedIPhone(encrypted=encrypted)
        self.new = make_new_iphone(**new_kwargs)
        self.hub = IPhoneHub(self.old, self.new)
        self.backups = BackupService(self.hub, root / "work", disk_free=lambda _p: 500 * 10**9)
        self.restores = RestoreService(self.hub)
        self.monitor = DeviceMonitor(self.hub, AndroidDetector(lambda: None))

    def backup(self):
        plan = asyncio.run(self.backups.plan(self.old.udid))
        return asyncio.run(self.backups.run(plan, lambda _p: None))

    def restore(self, info, password=None):
        return asyncio.run(self.restores.run(info, self.new.info(), password, lambda _p: None,
                                             user_confirmed=True))


def _folder_hash(folder: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        digest.update(path.relative_to(folder).as_posix().encode() + path.read_bytes())
    return digest.hexdigest()


def scenario_iphone_to_iphone(root: Path) -> ScenarioResult:
    r = ScenarioResult("iPhone to iPhone", "An iPhone 13 (encrypted backups) moves to a new "
                       "iPhone 16 that's still on its setup screens, through this PC.")
    rig = TwoIPhones(root, encrypted=True)
    pair = rig.monitor.poll().iphone_pair()
    r.check("Both iPhones found, the one on its setup screens guessed as the new one",
            pair is not None and pair[0].udid == rig.old.udid and pair[1].udid == rig.new.udid)
    capture = _LogCapture()
    logger = logging.getLogger("phonebridge")
    logger.addHandler(capture)
    previous_level = logger.level
    logger.setLevel(logging.DEBUG)
    try:
        info = rig.backup()
        before = _folder_hash(info.folder)
        try:
            rig.restore(info, SIM_PASSWORD)
            r.check("Backup restored onto the new iPhone",
                    [x["source"] for x in rig.new.restored_from] == [rig.old.udid])
        except PhoneBridgeError as exc:
            r.check("Backup restored onto the new iPhone", False, exc.guidance.title)
    finally:
        logger.removeHandler(capture)
        logger.setLevel(previous_level)
    r.check("Nothing was written to the old iPhone", rig.old.writes == 0)
    r.check("The backup on the PC is unchanged", _folder_hash(info.folder) == before)
    r.check("The backup password never reaches the log",
            not any(SIM_PASSWORD in line for line in capture.lines))
    try:
        rig.restore(info, SIM_PASSWORD)
        r.check("A second restore is refused now that the new iPhone is set up", False)
    except PhoneBridgeError as exc:
        r.check("A second restore is refused now that the new iPhone is set up",
                exc.guidance is guidance.NEW_IPHONE_ALREADY_SET_UP and rig.new.writes == 1)
    return r


def scenario_iphone_restore_refused(root: Path) -> ScenarioResult:
    r = ScenarioResult("iPhone to iPhone, restore refused", "The new iPhone is already set up, "
                       "on an older iOS, or is really the old iPhone; or its state can't be "
                       "read. PhoneBridge must not write in any of these cases.")

    def refused(rig: TwoIPhones, target, expected) -> bool:
        info = rig.backup()
        try:
            asyncio.run(rig.restores.run(info, target, None, lambda _p: None, user_confirmed=True))
        except PhoneBridgeError as exc:
            return exc.guidance is expected and rig.new.writes == 0 and rig.old.writes == 0
        return False

    rig = TwoIPhones(root / "a", setup_done=True)
    r.check("Already set up: refused, with steps to check or erase it themselves",
            refused(rig, rig.new.info(), guidance.NEW_IPHONE_ALREADY_SET_UP))
    rig = TwoIPhones(root / "b", ios_version="17.5")
    r.check("Older iOS than the backup: refused, with update steps",
            refused(rig, rig.new.info(), guidance.NEW_IPHONE_TOO_OLD))
    rig = TwoIPhones(root / "c")
    old = rig.old.info()
    r.check("Never onto the iPhone the backup came from",
            refused(rig, old, guidance.RESTORE_ONTO_OLD_IPHONE))
    rig = TwoIPhones(root / "d")
    rig.new.faults.setup_state_unreadable = True
    r.check("Setup state can't be read: refused rather than guessed",
            refused(rig, rig.new.info(), guidance.NEW_IPHONE_SETUP_UNKNOWN))
    rig = TwoIPhones(root / "e")
    seen = rig.new.info()
    rig.new.setup_done = True  # The user finished setup after the screen last looked.
    r.check("The phone's own answer is checked right before writing",
            refused(rig, seen, guidance.NEW_IPHONE_ALREADY_SET_UP))
    return r


def scenario_iphone_restore_cable_pull(root: Path) -> ScenarioResult:
    r = ScenarioResult("iPhone to iPhone, cable pulled during the restore", "The new iPhone's "
                       "cable comes out at 40%; the user plugs it back in and restores again.")
    from phonebridge.services.restore_service import RestoreInterrupted

    rig = TwoIPhones(root)
    rig.new.faults.restore_disconnect_at_percent = 40
    info = rig.backup()
    try:
        rig.restore(info)
        r.check("Disconnect reported", False, "no error raised")
    except RestoreInterrupted as exc:
        r.check("Disconnect reported with steps to restore again",
                exc.guidance is guidance.RESTORE_INTERRUPTED)
    r.check("The new iPhone is still on its setup screens", rig.new.info().is_fresh)
    rig.restore(info)
    r.check("Restoring again finishes", len(rig.new.restored_from) == 1)
    r.check("Nothing was written to the old iPhone", rig.old.writes == 0)
    return r


# --- Version 2: phone toolkit --------------------------------------------------------------


def scenario_device_info(root: Path) -> ScenarioResult:
    from phonebridge.services.device_info_service import DeviceInfoService, phones_in
    from phonebridge.ui.device_info_presenter import NOT_AVAILABLE, sections

    r = ScenarioResult("Toolkit: device info", "Model, software, storage and battery health "
                       "for an iPhone, a new Android phone and an older one that doesn't "
                       "report charge cycles. Read-only.")
    sim = Sim(root)
    old = SimulatedAndroid(root / "old-android", serial="SIMOLD10", sdk=29, release="10",
                           battery_cycles=None)
    from phonebridge.simulator.android import UsbHub

    sim.adb = Adb("adb", runner=UsbHub(sim.android, old))
    service = DeviceInfoService(sim.iphone, lambda: sim.adb)
    phones = phones_in(sim.monitor().poll())
    r.check("Every ready phone is offered", [p.kind for p in phones] == ["iphone", "android",
                                                                         "android"])
    infos = {p.id: service.read(p) for p in phones}
    iphone = infos[sim.iphone.udid]
    r.check("iPhone: model, iOS, storage and battery health (estimate)",
            iphone.model == "iPhone 13" and iphone.os_version == "18.1"
            and iphone.storage.total_bytes and iphone.battery.health_percent == 86
            and iphone.battery.cycle_count == 538)
    r.check("iPhone: says where to check replaced parts instead of guessing",
            any("Parts and Service History" in n for n in iphone.notes))
    new = infos[sim.android.serial]
    r.check("Android 14: charge, cycle count and health",
            new.battery.level_percent == 76 and new.battery.cycle_count == 412
            and new.battery.health_percent == 88)
    older = infos["SIMOLD10"]
    rows = dict(next(s for s in sections(older) if s.title == "Battery").rows)
    r.check("Android 10: missing cycle count shown as not available, not guessed",
            older.battery.cycle_count is None and rows["Charge cycles"] == NOT_AVAILABLE)
    r.check("Serial numbers are hidden unless the user asks",
            all("Hidden" in dict(sections(i)[0].rows)["Serial number"] for i in infos.values()))
    bad = [c for c in sim.android.shell_log + old.shell_log
           if c.split()[0] not in {"getprop", "dumpsys", "cat", "df"}]
    r.check("Only read commands were sent (getprop, dumpsys, cat, df)", not bad, "; ".join(bad))
    _no_destructive_commands(sim, r)
    return r


def scenario_iphone_files(root: Path) -> ScenarioResult:
    from phonebridge.services.iphone_files_service import (
        PART_PREFIX,
        FilesInterrupted,
        IPhoneFilesService,
        SharingApp,
    )
    from phonebridge.simulator.iphone_files import SimulatedIPhoneFiles

    r = ScenarioResult("Toolkit: files to an iPhone app", "Films and documents go from the PC "
                       "into VLC on the iPhone. One name is already taken, the cable comes out "
                       "half-way through a big file, and a file is copied back to the PC.")
    phone = SimulatedIPhoneFiles(root / "iphone")
    service = IPhoneFilesService(phone)
    vlc = SharingApp("org.videolan.vlc-ios", "VLC")
    pc = root / "pc"
    pc.mkdir()
    (phone.folder(vlc.bundle_id) / "Trailer.mp4").write_bytes(b"the user's own trailer")
    files = []
    for name, data in (("Trailer.mp4", b"a different trailer"), ("Lecture.mp4", b"L" * 2_000_000),
                       ("Notes.pdf", b"%PDF-1.7" + b"n" * 5000)):
        (pc / name).write_bytes(data)
        files.append(pc / name)
    apps = asyncio.run(service.apps("U"))
    r.check("Apps that take files are listed", [a.name for a in apps] == ["Documents", "VLC", "Word"])
    phone.disconnect_after_bytes = 1_000_000
    try:
        asyncio.run(service.add("U", vlc, files, lambda _p: None))
        r.check("Disconnect reported", False, "no error raised")
    except FilesInterrupted as exc:
        r.check("Disconnect reported; files before it are safe",
                [x.status for x in exc.report.results] == ["added", "failed"])
    phone.reconnect()
    report = asyncio.run(service.add("U", vlc, files, lambda _p: None))
    on_phone = phone.files(vlc.bundle_id)
    r.check("The user's own file with the same name is untouched",
            on_phone["Trailer.mp4"] == b"the user's own trailer")
    r.check("The new file went alongside with a new name",
            on_phone.get("Trailer (2).mp4") == b"a different trailer")
    r.check("The big file carried on from where the cable came out",
            on_phone.get("Lecture.mp4") == files[1].read_bytes()
            and any(line.startswith("append") and not line.endswith(" from 0")
                    for line in phone.log))
    r.check("Every file arrived whole and nothing was added twice",
            sorted(on_phone) == ["Lecture.mp4", "Notes.pdf", "Trailer (2).mp4", "Trailer.mp4"]
            and [x.status for x in report.results] == ["already there", "added", "added"])
    r.check("No unfinished part files are left", not any(n.startswith(PART_PREFIX) for n in on_phone))
    back = pc / "from iphone"
    asyncio.run(service.copy_to_pc("U", vlc, ["Trailer.mp4"], back, lambda _p: None))
    r.check("Copying back to the PC works", (back / "Trailer.mp4").read_bytes()
            == b"the user's own trailer")
    writes = [line for line in phone.log if line.startswith(("append", "rename"))]
    r.check("Only PhoneBridge's own part files were written or renamed",
            all(PART_PREFIX in line.split()[1] for line in writes), "; ".join(writes))
    return r


def scenario_android_files_and_apps(root: Path) -> ScenarioResult:
    from phonebridge.services.android_files_service import AndroidFilesService
    from phonebridge.services.app_list_service import AppListService
    from phonebridge.services.device_info_service import PhoneRef

    r = ScenarioResult("Toolkit: Android files and apps", "Browse the phone, add a folder of "
                       "music from the PC (one name taken, cable pulled once), copy a file "
                       "back, and list the installed apps.")
    sim = Sim(root, android_faults=AndroidFaults(disconnect_after_pushes=2))
    music = sim.android.root / "Music"
    music.mkdir(parents=True)
    (music / "Song 1.mp3").write_bytes(b"the phone's own song")
    pc = root / "pc"
    pc.mkdir()
    files = []
    for n in range(1, 5):
        (pc / f"Song {n}.mp3").write_bytes(f"pc song {n}".encode() * 1000)
        files.append(pc / f"Song {n}.mp3")
    service = AndroidFilesService(lambda: sim.adb, root / "work")
    top = [e.name for e in service.list(sim.android.serial, "/sdcard")]
    r.check("Browsing shows the phone's folders", "Music" in top)
    pulls = 0
    report = None
    for _attempt in range(3):
        try:
            report = service.add(sim.android.serial, "/sdcard/Music", files, lambda _p: None)
            break
        except TransferInterrupted:
            pulls += 1
            sim.android.reconnect()
    r.check("Cable pull reported, then finished after plugging back in",
            pulls == 1 and report is not None)
    on_phone = sim.phone_files("/sdcard/Music")
    r.check("The phone's own song is untouched",
            on_phone["/sdcard/Music/Song 1.mp3"] == b"the phone's own song")
    r.check("Every PC song arrived once, the clashing one under a new name",
            sorted(p.rsplit("/", 1)[-1] for p in on_phone) ==
            ["Song 1 (2).mp3", "Song 1.mp3", "Song 2.mp3", "Song 3.mp3", "Song 4.mp3"])
    entry = next(e for e in service.list(sim.android.serial, "/sdcard/Music")
                 if e.name == "Song 1.mp3")
    back = root / "back"
    service.copy_to_pc(sim.android.serial, [entry], back, lambda _p: None)
    r.check("Copying to the PC works", (back / "Song 1.mp3").read_bytes() == b"the phone's own song")
    apps = AppListService(None, lambda: sim.adb).list(PhoneRef("android", sim.android.serial, ""))
    r.check("Installed apps listed (read-only)", [a.id for a in apps] ==
            ["com.spotify.music", "com.whatsapp", "org.videolan.vlc"])
    _no_destructive_commands(sim, r)
    return r


def scenario_backups_apks_screenshots(root: Path) -> ScenarioResult:
    from phonebridge.devices.app_list import AppInfo
    from phonebridge.services.android_apps_service import (
        INSTALL_DONE,
        INSTALL_ERRORS,
        AndroidAppsService,
    )
    from phonebridge.services.backups_service import (
        backup_android_media,
        export_category,
        find_iphone_backups,
    )
    from phonebridge.simulator.old_android import make_old_phone
    from phonebridge.transfer.target import DeviceDisconnected

    r = ScenarioResult("Toolkit: backups, APKs and screenshots", "Browse an encrypted iPhone "
                       "backup and copy its photos out; back up an Android phone's media with "
                       "a cable pull; back up and install APKs; take a screenshot.")
    sim = Sim(root, encrypted=True)
    sim.backup()
    found = find_iphone_backups([sim.work / "backups"])
    r.check("The iPhone backup is found on the PC", len(found) == 1 and found[0].encrypted)
    opened = sim.open(SIM_PASSWORD)
    photos = export_category(opened, Category.PHOTOS, root / "out-photos", lambda _p: None)
    r.check("Photos copied out of the backup without restoring it",
            len(photos.by("copied")) == opened.stats[Category.PHOTOS].items and not photos.by("failed"))
    opened.close()

    old = make_old_phone(root / "old", faults=AndroidFaults(disconnect_after_pulls=3))
    adb = Adb("adb", runner=old)
    destination = root / "galaxy-backup"
    try:
        backup_android_media(adb, old.serial, destination, lambda _p: None)
        r.check("Cable pull reported", False)
    except DeviceDisconnected:
        r.check("Cable pull reported", True)
    old.reconnect()
    old.faults.disconnect_after_pulls = None
    report = backup_android_media(adb, old.serial, destination, lambda _p: None)
    r.check("Running again copies only what's missing",
            len(report.by("already there")) == 3 and not report.by("failed"))
    r.check("Folders kept; thumbnails, trash and app data left out",
            (destination / "Music" / "Some Artist" / "First Album" / "01 Opening.mp3").is_file()
            and not any(p.name.startswith(".") for p in destination.rglob("*"))
            and not (destination / "Android").exists())
    r.check("The phone was only read", old.pushes == 0)

    phone = sim.android
    apps = AndroidAppsService(lambda: sim.adb)
    saved = apps.backup_apks(phone.serial, [AppInfo("com.spotify.music", "Spotify", "9010")],
                             root / "apks", lambda _p: None)
    r.check("APK backup includes every split APK",
            saved.by("copied") and len(list((root / "apks").rglob("*.apk"))) == 2)
    existing = root / "whatsapp.apk"
    existing.write_bytes(b"PKcom.whatsapp\n")
    fresh = root / "fresh.apk"
    fresh.write_bytes(b"PKcom.example.fresh\n")
    r.check("Installing an app that's already there changes nothing",
            apps.install(phone.serial, [existing], user_confirmed=True)
            is INSTALL_ERRORS["INSTALL_FAILED_ALREADY_EXISTS"])
    r.check("A new app installs after confirming",
            apps.install(phone.serial, [fresh], user_confirmed=True) is INSTALL_DONE)
    shot = apps.screenshot(phone.serial, root / "shots")
    r.check("Screenshot saved on the PC, nothing left on the phone",
            shot.read_bytes().startswith(b"\x89PNG") and not phone.files())
    _no_destructive_commands(sim, r)
    return r


def scenario_bloatware(root: Path) -> ScenarioResult:
    from phonebridge.devices.adb import is_allowed_package_change
    from phonebridge.domain.bloatware import is_core
    from phonebridge.services.bloatware_service import BloatwareService, RestoreList
    from phonebridge.transfer.target import DeviceDisconnected

    r = ScenarioResult("Toolkit: preinstalled apps (opt-in)", "Offer only non-core "
                       "preinstalled apps; turn off and remove apps one at a time; a protected "
                       "app is refused; a cable pull mid-way; restore everything from the list.")
    phone = SimulatedAndroid(root / "phone", serial="BLOAT1")
    list_path = root / "pc" / "restore.json"
    service = BloatwareService(lambda: Adb("adb", runner=phone), RestoreList.load(list_path))
    offered = [c.package for c in service.candidates(phone.serial)]
    r.check("Only preinstalled, non-core apps are offered",
            offered and not any(is_core(p) for p in offered)
            and "com.whatsapp" not in offered and "com.android.systemui" not in offered)
    choices = [("com.facebook.appmanager", "disable"), ("com.facebook.services", "disable"),
               ("com.netflix.partner.activation", "uninstall"), ("com.android.chrome", "disable")]

    def unplug(index: int, _total: int, _package: str) -> None:
        if index == 3:
            phone.connected = False

    try:
        service.change(phone.serial, "Pixel 6a", 34, choices, user_confirmed=True,
                       progress=unplug)
        r.check("Cable pull reported", False)
    except DeviceDisconnected:
        r.check("Cable pull reported", True)
    saved = RestoreList.load(list_path)
    r.check("Restore list on the PC has every change made before the pull",
            [(e.package, e.action) for e in saved.entries] ==
            [("com.facebook.appmanager", "disable"),
             ("com.netflix.partner.activation", "uninstall")])
    r.check("The protected app was left alone",
            "com.facebook.services" not in phone.package_states)
    phone.connected = True
    results = service.change(phone.serial, "Pixel 6a", 34, [("com.android.chrome", "disable")],
                             user_confirmed=True)
    r.check("Carrying on after plugging back in works", results[0].ok)
    restored = service.restore(phone.serial,
                               list(reversed(service.restore_list.pending(phone.serial))),
                               user_confirmed=True)
    r.check("Every app comes back from the restore list",
            all(x.ok for x in restored) and set(phone.package_states.values()) == {"enabled"}
            and not RestoreList.load(list_path).pending())
    other = [c for c in phone.shell_log if ("uninstall" in c or "disable" in c or "enable" in c)
             and not is_allowed_package_change(c)]
    r.check("Only the allowed per-app package commands were sent", not other, "; ".join(other))
    r.check("No files on the phone were touched", phone.pushes == 0 and not phone.files())
    return r


def scenario_troubleshooting(root: Path) -> ScenarioResult:
    from phonebridge.devices.android import AndroidDetector
    from phonebridge.domain.devices import IPhoneStatus
    from phonebridge.services.connection_doctor import ConnectionDoctor, Fix, Status, diagnose
    from phonebridge.services.device_info_service import PhoneRef
    from phonebridge.services.device_monitor import DeviceMonitor
    from phonebridge.services.health_check import HealthCheckService
    from phonebridge.services.logs_service import LogsService
    from phonebridge.services.recovery_helpers import IPHONE_LEFT_RECOVERY, RecoveryHelpers
    from phonebridge.transfer.target import DeviceDisconnected

    r = ScenarioResult("Toolkit: troubleshooting", "An iPhone waiting for Trust and an Android "
                       "phone not yet allowed are fixed from the connection doctor; health "
                       "check, logs with a cable pull, and recovery restarts.")
    phone = SimulatedAndroid(root / "phone", serial="TS1",
                             faults=AndroidFaults(unauthorized=True))
    adb = Adb("adb", runner=phone)
    iphone = SimulatedIPhone()
    iphone.status = IPhoneStatus.WAITING_FOR_TRUST
    monitor = DeviceMonitor(iphone, AndroidDetector(lambda: adb))
    findings = diagnose(monitor.poll(), True)
    fixes = [f.fix for f in findings if f.status is Status.PROBLEM]
    r.check("Both problems found, each with a fix", fixes == [Fix.ASK_TRUST, Fix.RESTART_ADB])
    doctor = ConnectionDoctor(lambda: adb, iphone, lambda _u: None)
    for finding in findings:
        if finding.fix is not None:
            doctor.apply(finding)
    r.check("After the fixes every check passes",
            all(f.status is Status.OK for f in diagnose(monitor.poll(), True)))

    android_ref = PhoneRef("android", phone.serial, "Pixel 6a")
    iphone_ref = PhoneRef("iphone", iphone.udid, iphone.name)
    health = HealthCheckService(lambda: adb, iphone, iphone)
    report = health.check(android_ref)
    r.check("Android health check names the crashing app and the battery hog",
            {"com.spotify.music keeps crashing", "com.spotify.music uses the most battery"}
            <= {i.title for i in report.issues})
    r.check("iPhone health check counts crash reports and says what USB can't show",
            health.check(iphone_ref).crash_report_count == 4)

    logs = LogsService(lambda: adb, iphone, root / "logs")
    iphone.connected = False
    try:
        logs.save(iphone_ref, 5)
        r.check("Unplugged iPhone reported", False)
    except DeviceDisconnected:
        r.check("Unplugged iPhone reported", True)
    iphone.connected = True
    saved = logs.save(iphone_ref, 5)
    r.check("Crash reports copied, still on the iPhone",
            saved.crash_reports == 4 and len(iphone.crash_files) == 4)
    android_logs = logs.save(android_ref)
    r.check("Android log, crashes and freezes saved to the PC", len(android_logs.files) == 3)

    helpers = RecoveryHelpers(lambda: adb, iphone)
    helpers.android_restart(phone.serial, "bootloader", user_confirmed=True)
    iphone.in_recovery = True
    r.check("Restarts only, nothing erased",
            phone.reboots == ["bootloader"]
            and helpers.iphone_leave_recovery(user_confirmed=True) is IPHONE_LEFT_RECOVERY
            and iphone.writes == 0 and not phone.files())
    bad = [c for c in phone.shell_log if any(w in f" {c} " for w in DESTRUCTIVE_WORDS)
           or c.startswith("logcat -c")]
    r.check("Nothing was deleted or cleared on the phone", not bad, "; ".join(bad))
    return r


def scenario_pc_cleanup_and_report(root: Path) -> ScenarioResult:
    from phonebridge.services.backups_service import backup_android_media
    from phonebridge.services.contacts_cleanup import clean_contacts
    from phonebridge.services.device_info_service import PhoneRef
    from phonebridge.services.diagnostics_report import build_report_html
    from phonebridge.services.duplicates import find_duplicates, move_to_review, put_back
    from phonebridge.services.health_check import HealthCheckService
    from phonebridge.services.mirror_service import MirrorService
    from phonebridge.simulator.old_android import make_old_phone

    r = ScenarioResult("Toolkit: PC clean-up, report and screen", "Back up an Android phone, "
                       "find duplicate photos in the PC copy and move them to review, merge "
                       "duplicate contacts into a new file, make a report without IDs, and "
                       "view an iPhone screen.")
    old = make_old_phone(root / "old")
    camera = old.root / "DCIM" / "Camera"
    first = next(p for p in sorted(camera.iterdir()) if p.is_file())
    (old.root / "Download").mkdir(exist_ok=True)
    (old.root / "Download" / f"{first.stem} copy{first.suffix}").write_bytes(first.read_bytes())
    adb = Adb("adb", runner=old)
    copy = root / "pc-copy"
    backup_android_media(adb, old.serial, copy, lambda _p: None)
    on_phone = sorted(old.files())
    scan = find_duplicates(copy)
    r.check("The duplicate photo is found in the PC copy", scan.extra_count == 1
            and scan.groups[0].keep.parent.name == "Camera")
    count = sum(1 for p in copy.rglob("*") if p.is_file())
    move_to_review(scan, user_confirmed=True)
    r.check("Moved to review, nothing deleted",
            sum(1 for p in copy.rglob("*") if p.is_file() and p.suffix != ".csv") == count)
    r.check("Put back restores it", put_back(copy) == 1)
    r.check("The phone itself was never touched",
            sorted(old.files()) == on_phone and old.pushes == 0)

    vcf = root / "contacts.vcf"
    vcf.write_text("BEGIN:VCARD\r\nFN:Ana\r\nTEL:+44 7700 900123\r\nEND:VCARD\r\n"
                   "BEGIN:VCARD\r\nFN:Ana Silva\r\nTEL:07700 900123\r\nEND:VCARD\r\n",
                   encoding="utf-8")
    original = vcf.read_bytes()
    cleaned = clean_contacts(vcf)
    r.check("Contacts merged into a new file, original kept",
            cleaned.after == 1 and vcf.read_bytes() == original and cleaned.output.is_file())

    iphone = SimulatedIPhone()
    report = HealthCheckService(lambda: None, iphone, iphone).check(
        PhoneRef("iphone", iphone.udid, iphone.name))
    html = build_report_html(report, include_ids=False)
    r.check("Report leaves out serial number and IMEI by default",
            "F2LSIMULATED" not in html and "356789104512345" not in html)
    frame = MirrorService(lambda: None, root, iphone).iphone_frame(iphone.udid)
    r.check("iPhone screen view returns a picture, nothing written", frame.startswith(b"\x89PNG")
            and iphone.writes == 0)
    return r


def scenario_diagnostics(root: Path) -> ScenarioResult:
    from datetime import datetime, timedelta

    from phonebridge.services.charging import ChargingService
    from phonebridge.services.device_info_service import DeviceInfoService, PhoneRef
    from phonebridge.services.hardware_checks import HardwareChecks
    from phonebridge.services.health_history import HealthHistory
    from phonebridge.services.panic_analyser import PanicAnalyser

    r = ScenarioResult("Toolkit: diagnostics", "Analyse iPhone panics, measure charging on "
                       "both phones, run the Android hardware checks with the touch test, and "
                       "build a battery history.")
    iphone = SimulatedIPhone()
    phone = SimulatedAndroid(root / "phone", serial="DIAG1")
    adb = Adb("adb", runner=phone)
    summary = PanicAnalyser(iphone).from_phone(iphone.udid)
    finding = summary.findings[0]
    r.check("The mic1 panic points to the charging-port flex, as a likelihood",
            finding.likely and "charging-port flex" in (finding.part or "")
            and finding.evidence == "Missing sensor(s): mic1")
    r.check("Crash reports stay on the iPhone", len(iphone.crash_files) == 4
            and iphone.writes == 0)

    charging = ChargingService(lambda: adb, iphone)
    android_ref = PhoneRef("android", phone.serial, "Pixel 6a")
    r.check("Android charging current read in the right units",
            charging.sample(android_ref).current_ma == 512)
    phone.current_now = "850"  # Ambiguous units on some phones.
    r.check("Unclear current shown as not available, not guessed",
            charging.sample(android_ref).current_ma is None)
    r.check("iPhone battery voltage read",
            charging.sample(PhoneRef("iphone", iphone.udid, "iPhone")).voltage_mv == 3880)

    hw = HardwareChecks(lambda: adb)
    r.check("Sensors listed", len(hw.sensors(phone.serial)) == 3)
    pictures = hw.save_colour_screens(phone.serial)
    r.check("Colour pictures added to PhoneBridge's own folder only",
            all("PhoneBridge colour test" in p for p in pictures)
            and all("PhoneBridge colour test" in name for name in phone.files()))
    hw.touch_test(phone.serial, True, user_confirmed=True)
    hw.touch_test(phone.serial, False)
    r.check("Touch test turns Pointer location off again",
            phone.settings.get("pointer_location") == "0")

    history = HealthHistory(root / "history")
    info = DeviceInfoService(iphone, lambda: adb)
    start = datetime(2026, 9, 1, 10, 0)
    for week in range(4):
        iphone.battery_health_percent = 90 - week
        history.record(info.read(PhoneRef("iphone", iphone.udid, "iPhone")),
                       start + timedelta(weeks=week))
    snaps = history.load("iphone", iphone.udid)
    r.check("History keeps one snapshot per visit, oldest first",
            [s.health_percent for s in snaps] == [90, 89, 88, 87])
    bad = [c for c in phone.shell_log if any(w in f" {c} " for w in DESTRUCTIVE_WORDS)]
    r.check("Nothing deleted on the phone", not bad, "; ".join(bad))
    return r


def scenario_security_network_extras(root: Path) -> ScenarioResult:
    from phonebridge.devices.fastboot import Fastboot
    from phonebridge.services.android_advanced import RECORDING_UNSUPPORTED, AndroidAdvanced
    from phonebridge.services.network_info import IPHONE_LIMIT, NetworkInfo
    from phonebridge.services.security_audit import SecurityAudit

    r = ScenarioResult("Toolkit: security, network and Android extras",
                       "Audit a managed iPhone and an Android phone with a suspicious "
                       "accessibility service, read network and SIM, save a bug report, record "
                       "the screen, restart a phone from fastboot and use ADB over Wi-Fi.")
    iphone = SimulatedIPhone(managed_by="Contoso School")
    phone = SimulatedAndroid(root / "phone", serial="SEC1")
    adb = Adb("adb", runner=phone)
    audit = SecurityAudit(lambda: adb, iphone)
    ireport = audit.iphone_report(iphone.udid)
    r.check("Managed iPhone flagged with the organisation's name",
            any(i.flagged and "Contoso School" in i.title for i in ireport.items))
    r.check("Activation Lock shown as a Settings check, never guessed",
            "Find My" in " ".join(ireport.guidance.steps))
    r.check("Nothing written to the iPhone", iphone.writes == 0)
    areport = audit.android_report(phone.serial)
    flagged = [i.title for i in areport.items if i.flagged]
    r.check("Unknown accessibility service flagged, Google Play services not",
            "Accessibility services: 1 app(s)" in flagged
            and not any(t.startswith("Device admin") for t in flagged), ", ".join(flagged))

    net = NetworkInfo(lambda: adb, iphone)
    report = net.android_report(phone.serial)
    r.check("Android signal, carrier and Wi-Fi read",
            (report.signal_dbm, report.carrier, report.wifi_band) == (-96, "EE", "5 GHz"))
    inet = net.iphone_report(iphone.udid)
    r.check("iPhone says signal and Wi-Fi aren't readable",
            inet.signal_dbm is None and inet.notes == [IPHONE_LIMIT] and inet.sim == "Ready")

    fastboot_calls: list[list[str]] = []

    def fastboot_runner(args, timeout):
        fastboot_calls.append(list(args[1:]))
        return RunResult(0, "FB1\tfastboot\n", "")

    advanced = AndroidAdvanced(lambda: adb, fastboot_factory=lambda _a: Fastboot(
        "fastboot", runner=fastboot_runner))
    bug = advanced.bugreport(phone.serial, root / "extras")
    r.check("Bug report saved as a zip on the PC", bug.suffix == ".zip" and bug.is_file())
    rec = advanced.record_screen(phone.serial, 10, root / "extras")
    r.check("Screen recording streamed to the PC", rec.is_file() and phone.recordings == 1)
    old = SimulatedAndroid(root / "old", serial="OLD1", sdk=24)
    try:
        AndroidAdvanced(lambda: Adb("adb", runner=old)).record_screen("OLD1", 10, root / "o")
        unsupported = False
    except PhoneBridgeError as exc:
        unsupported = exc.guidance is RECORDING_UNSUPPORTED
    r.check("Old Android told to use scrcpy instead", unsupported)
    advanced.fastboot_restart(user_confirmed=True)
    r.check("Fastboot only lists and restarts",
            fastboot_calls == [["devices"], ["-s", "FB1", "reboot"]], str(fastboot_calls))

    address = advanced.wifi_on(phone.serial, user_confirmed=True)
    r.check("ADB over Wi-Fi connects after confirming", phone.wifi_connected == address)
    advanced.wifi_off(address)
    r.check("Back to USB only closes the port",
            phone.tcpip_port is None and phone.wifi_connected is None)
    bad = [c for c in phone.shell_log if any(w in f" {c} " for w in DESTRUCTIVE_WORDS)]
    r.check("Nothing deleted or changed on the phone", not bad and not phone.package_changes,
            "; ".join(bad))
    return r


SCENARIOS: list[Callable[[Path], ScenarioResult]] = [
    scenario_happy_path,
    scenario_modern_android_keeps_heic,
    scenario_choose_categories,
    scenario_live_and_video_conversion,
    scenario_cable_pulled_during_backup,
    scenario_cable_pulled_during_transfer,
    scenario_run_twice_and_existing_files,
    scenario_low_storage,
    scenario_wrong_password,
    scenario_verification,
    scenario_detection_problems,
    scenario_whatsapp_archive,
    scenario_whatsapp_cable_pull,
    scenario_whatsapp_guide,
    scenario_everything,
    scenario_everything_cable_pull,
    scenario_android_to_android,
    scenario_android_to_android_unplugged,
    scenario_android_contacts_locked,
    scenario_iphone_to_iphone,
    scenario_iphone_restore_refused,
    scenario_iphone_restore_cable_pull,
    scenario_device_info,
    scenario_iphone_files,
    scenario_android_files_and_apps,
    scenario_backups_apks_screenshots,
    scenario_bloatware,
    scenario_troubleshooting,
    scenario_pc_cleanup_and_report,
    scenario_diagnostics,
    scenario_security_network_extras,
]


def run_all(selected: list[str] | None = None) -> list[ScenarioResult]:
    results = []
    for scenario in SCENARIOS:
        if selected and scenario.__name__ not in selected:
            continue
        start = time.perf_counter()
        with tempfile.TemporaryDirectory(prefix="pb-sim-") as tmp:
            try:
                result = scenario(Path(tmp))
            except Exception as exc:  # noqa: BLE001 - reported as a failed scenario
                import traceback

                result = ScenarioResult(scenario.__name__, "crashed")
                result.error = "".join(traceback.format_exception(exc))
        result.seconds = time.perf_counter() - start
        results.append(result)
    return results


def as_markdown(results: list[ScenarioResult]) -> str:
    passed = sum(r.passed for r in results)
    checks = sum(len(r.checks) for r in results)
    lines = ["# PhoneBridge simulation report", "",
             f"**{passed} of {len(results)} scenarios passed** ({checks} checks).", ""]
    for result in results:
        mark = "PASS" if result.passed else "FAIL"
        lines += [f"## {mark}: {result.name} ({result.seconds:.1f}s)", "", result.summary, ""]
        for check in result.checks:
            lines.append(f"- {'✅' if check.passed else '❌'} {check.description}"
                         + (f" ({check.detail})" if check.detail and not check.passed else ""))
        if result.error:
            lines += ["", "```", result.error.strip(), "```"]
        lines.append("")
    return "\n".join(lines)
