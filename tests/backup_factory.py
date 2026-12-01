"""Builds small, realistic iPhone backup folders for tests."""

from __future__ import annotations

import hashlib
import plistlib
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

MTIME = int(datetime(2023, 7, 14, 9, 30, tzinfo=timezone.utc).timestamp())


@dataclass
class FakeFile:
    domain: str
    path: str
    data: bytes = b"x"
    mtime: int = MTIME
    flags: int = 1


def file_id(domain: str, path: str) -> str:
    return hashlib.sha1(f"{domain}-{path}".encode()).hexdigest()


def mbfile_blob(size: int, mtime: int, encrypted: bool = False) -> bytes:
    root = {
        "Size": size,
        "LastModified": mtime,
        "Birth": mtime - 60,
        "ProtectionClass": 3,
        "Mode": 0o100644,
        "$class": plistlib.UID(2),
    }
    objects = ["$null", root, {"$classname": "MBFile", "$classes": ["MBFile", "NSObject"]}]
    if encrypted:
        root["EncryptionKey"] = plistlib.UID(3)
        objects.append({"NS.data": b"\x03\x00\x00\x00" + b"k" * 40})
    archive = {
        "$version": 100000,
        "$archiver": "NSKeyedArchiver",
        "$top": {"root": plistlib.UID(1)},
        "$objects": objects,
    }
    return plistlib.dumps(archive, fmt=plistlib.FMT_BINARY)


def make_backup(
    folder: Path,
    files: list[FakeFile],
    *,
    encrypted: bool = False,
    device_name: str = "Dana's iPhone",
) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(folder / "Manifest.db")
    db.execute(
        "CREATE TABLE Files (fileID TEXT PRIMARY KEY, domain TEXT, relativePath TEXT, "
        "flags INTEGER, file BLOB)"
    )
    for f in files:
        fid = file_id(f.domain, f.path)
        db.execute(
            "INSERT INTO Files VALUES (?, ?, ?, ?, ?)",
            (fid, f.domain, f.path, f.flags, mbfile_blob(len(f.data), f.mtime, encrypted)),
        )
        if f.flags == 1:
            target = folder / fid[:2] / fid
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(f.data)
    db.commit()
    db.close()
    with (folder / "Manifest.plist").open("wb") as handle:
        plistlib.dump({"IsEncrypted": encrypted, "Version": "10.0",
                       "Lockdown": {"ProductVersion": "18.1", "DeviceName": device_name}}, handle)
    with (folder / "Info.plist").open("wb") as handle:
        plistlib.dump({
            "Device Name": device_name,
            "Product Type": "iPhone14,5",
            "Product Version": "18.1",
            "Unique Identifier": "00008110-000A",
            "Last Backup Date": datetime(2026, 12, 1, 10, 0),
        }, handle)
    return folder


WA = "AppDomainGroup-group.net.whatsapp.WhatsApp.shared"

SAMPLE_FILES = [
    FakeFile("CameraRollDomain", "Media/DCIM/100APPLE/IMG_0001.HEIC", b"heic" * 100),
    FakeFile("CameraRollDomain", "Media/DCIM/100APPLE/IMG_0002.MOV", b"mov" * 1000),
    FakeFile("CameraRollDomain", "Media/DCIM/100APPLE/IMG_0002.AAE", b"<plist/>"),  # sidecar
    FakeFile("CameraRollDomain", "Media/DCIM/100APPLE", flags=2),  # directory
    FakeFile("CameraRollDomain", "Media/PhotoData/Photos.sqlite", b"db"),
    FakeFile("HomeDomain", "Library/AddressBook/AddressBook.sqlitedb", b"contacts"),
    FakeFile("HomeDomain", "Library/SMS/sms.db", b"sms"),
    FakeFile("MediaDomain", "Library/SMS/Attachments/ab/01/IMG_1.jpeg", b"att"),
    FakeFile(WA, "ChatStorage.sqlite", b"wa"),
    FakeFile(WA, "Message/Media/123@s.whatsapp.net/a/b/photo.jpg", b"wamedia"),
    FakeFile("MediaDomain", "Media/Recordings/20230101 101010.m4a", b"memo"),
    FakeFile("AppDomainGroup-group.com.apple.FileProvider.LocalStorage",
             "File Provider Storage/Tax 2023.pdf", b"pdf"),
]
