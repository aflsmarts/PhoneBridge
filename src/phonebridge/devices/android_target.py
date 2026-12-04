"""ADB implementation of :class:`TransferTarget` for an Android phone.

Writes only ever add files. The single exception: re-pushing to a path that the resume
journal shows *we* started writing and never finished (our own partial file).
"""

from __future__ import annotations

import logging
import re
import shlex
from pathlib import Path

from phonebridge.devices.adb import Adb, AdbError, RunResult
from phonebridge.transfer.target import DeviceDisconnected, StorageFull

log = logging.getLogger(__name__)

_DISCONNECT_MARKERS = (
    "no devices", "device not found", "device offline", "device unauthorized",
    "closed", "protocol fault", "connection reset", "no such device",
)
_FULL_MARKERS = ("no space left", "enospc", "not enough space")
_SHA_LINE = re.compile(r"^([0-9a-fA-F]{64})\s")


def _q(path: str) -> str:
    return shlex.quote(path)


class AndroidTarget:
    def __init__(self, adb: Adb, serial: str, sdk: int | None = None):
        self.adb = adb
        self.serial = serial
        self.sdk = sdk
        self._has_sha256: bool | None = None

    def _check(self, result: RunResult, what: str) -> RunResult:
        text = f"{result.stdout}\n{result.stderr}".lower()
        if result.returncode != 0:
            if any(marker in text for marker in _FULL_MARKERS):
                raise StorageFull(what)
            if any(marker in text for marker in _DISCONNECT_MARKERS):
                raise DeviceDisconnected(f"{what}: {result.stderr.strip()}")
        return result

    def _shell(self, command: str, timeout: float = 60) -> RunResult:
        try:
            result = self.adb.shell(self.serial, command, timeout=timeout)
        except AdbError as exc:
            raise DeviceDisconnected(str(exc)) from exc
        return self._check(result, command.split()[0])

    def free_bytes(self) -> int | None:
        return self.adb.free_bytes(self.serial)

    def make_dirs(self, remote_dir: str) -> None:
        result = self._shell(f"mkdir -p {_q(remote_dir)}")
        if result.returncode != 0:
            raise OSError(f"Couldn't create {remote_dir} on the phone: {result.stderr.strip()}")

    def list_files(self, remote_dir: str) -> dict[str, int]:
        result = self._shell(
            f"find {_q(remote_dir)} -maxdepth 1 -type f -exec stat -c '%s|%n' {{}} +"
        )
        files: dict[str, int] = {}
        if result.returncode != 0:
            return files
        for line in result.stdout.splitlines():
            size, sep, path = line.strip().partition("|")
            if sep and size.isdigit():
                files[path.rsplit("/", 1)[-1]] = int(size)
        return files

    def size_of(self, remote_path: str) -> int | None:
        result = self._shell(f"stat -c %s {_q(remote_path)}")
        text = result.stdout.strip()
        return int(text) if result.returncode == 0 and text.isdigit() else None

    def sha256(self, remote_path: str) -> str | None:
        if self._has_sha256 is False:
            return None
        result = self._shell(f"sha256sum {_q(remote_path)}", timeout=600)
        match = _SHA_LINE.match(result.stdout.strip()) if result.returncode == 0 else None
        if match is None:
            if self._has_sha256 is None:
                log.info("Phone has no sha256sum; verifying by size only")
            self._has_sha256 = False
            return None
        self._has_sha256 = True
        return match.group(1).lower()

    def push(self, local: Path, remote_path: str) -> None:
        try:
            result = self.adb.run("push", str(local), remote_path, serial=self.serial,
                                  timeout=3600)
        except AdbError as exc:
            raise DeviceDisconnected(str(exc)) from exc
        self._check(result, "push")
        if result.returncode != 0:
            raise OSError(result.stderr.strip() or "adb push failed")

    def refresh_media(self, remote_paths: list[str]) -> None:
        """Best effort; a failure here never fails the transfer."""
        try:
            if self.sdk is not None and self.sdk >= 29:
                self._shell("content call --uri content://media/ --method scan_volume "
                            "--arg external_primary", timeout=300)
            else:
                for path in remote_paths:
                    self._shell("am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE "
                                f"-d {_q('file://' + path)}")
        except DeviceDisconnected:
            log.warning("Phone disconnected before the gallery refresh")

    def open_contacts_import(self, remote_vcf: str) -> bool:
        """Open the phone's contact import screen for a .vcf. Returns True if it opened.

        Android needs the user to confirm the import on the phone; there is no reliable,
        silent way to do it over USB.
        """
        return self.open_file(remote_vcf, "text/x-vcard")

    def open_calendar_import(self, remote_ics: str) -> bool:
        """Offer a .ics to the phone's calendar app (the user confirms on the phone)."""
        return self.open_file(remote_ics, "text/calendar")

    def open_file(self, remote_path: str, mime: str) -> bool:
        uri = self._content_uri_for(remote_path)
        target = uri or f"file://{remote_path}"
        result = self._shell(
            "am start -a android.intent.action.VIEW --grant-read-uri-permission "
            f"-t {_q(mime)} -d {_q(target)}"
        )
        opened = result.returncode == 0 and "Error" not in result.stdout
        log.info("Opening %s on the phone: %s", mime, "done" if opened else "not possible")
        return opened

    def _content_uri_for(self, remote_path: str) -> str | None:
        storage_path = remote_path.replace("/sdcard/", "/storage/emulated/0/", 1)
        result = self._shell(
            "content query --uri content://media/external/file --projection _id "
            f"--where {_q('_data=' + repr(storage_path))}"
        )
        match = re.search(r"_id=(\d+)", result.stdout)
        return f"content://media/external/file/{match.group(1)}" if match else None
