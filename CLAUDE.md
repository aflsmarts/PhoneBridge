# PhoneBridge: notes for Claude

## Goal
A Windows desktop app that copies a user's data from an iPhone to an Android phone, with
both phones plugged into the PC by USB. The users are ordinary people switching phones, so
the app must be simple, safe, and must never lose or delete data.

## Stack
- Python 3.11+, PySide6 GUI
- pymobiledevice3 for the iPhone (needs Apple's Windows driver: "Apple Devices" app or iTunes)
- ADB (Android platform-tools), downloaded from Google on first run **after asking the user**
  (we do not bundle it, because redistribution under Google's licence is unclear)
- iphone_backup_decrypt for encrypted backups; sqlite3 for backup databases
- pillow-heif for optional HEIC to JPG conversion (added in phase 3)
- PyInstaller for packaging (folder build plus installer preferred over one-file; see README)
- Licence: GPL-3.0 (required because pymobiledevice3 is GPL-3.0)

## Hard rules
- **Never delete or overwrite anything on either phone.** No `adb shell rm`, no AFC delete,
  no writes to the iPhone at all apart from what a backup needs. If a destination file
  exists, skip it or write alongside it with a new name.
- **WhatsApp:** never inject into Android WhatsApp's database and never bypass its
  encryption. We only (a) guide the user through WhatsApp's official "Move chats to Android"
  flow and (b) export a readable HTML archive to `/sdcard/WhatsApp-Archive`.
- **Backup passwords are never stored**: not on disk, not in logs, not in settings.
- Show a summary screen before any transfer and a report afterwards (copied / skipped /
  failed with reasons).
- Verify every transferred file (size at minimum, hash where practical).
- Support resuming after a cable disconnect (journal in the working folder).
- Delete the temporary backup only after the user confirms.
- Log everything to a log file (`%LOCALAPPDATA%\PhoneBridge\logs`), but never passwords or
  message contents.
- Friendly messages for: device not trusted, USB debugging off, low Android storage, wrong
  backup password, Apple driver missing.
- If something can't be done reliably on Windows, say so and pick a robust alternative.

## Code layout
- `src/phonebridge/devices/`: iPhone and Android detection, ADB wrapper, driver checks.
  No Qt imports here, so it can be unit-tested.
- `src/phonebridge/ui/`: PySide6 screens. Long work runs in worker threads, never on the
  GUI thread.
- `src/phonebridge/domain/`: pure data and every user-facing message (`guidance.py`).
- `src/phonebridge/backup/`: reading iPhone backups (Manifest.db, encrypted or not). No Qt.
- `src/phonebridge/services/`: use cases (device monitoring, creating backups). No Qt.
- `src/phonebridge/transfer/`: copying to the Android phone (engine, journal, photos,
  contacts, media conversion, report). No Qt.
- `src/phonebridge/simulator/`: simulated iPhone and Android phone, end-to-end scenarios
  (`python tools/simulate.py`), and demo mode (`python -m phonebridge --simulate`). Run the
  scenarios as well as pytest before calling a phase done.
- `tests/`: pytest. Device access is faked (fake ADB runner, mocked pymobiledevice3).

## Working agreement
Built in five phases, stopping for the owner's review after each:
1. Project structure + device detection
2. iPhone backup + Manifest.db parsing
3. Photos/videos and contacts transfer
4. WhatsApp archive export + migration wizard
5. Remaining categories, polish, packaging

Run `pytest` before calling a phase done. Keep README setup steps current. Real-device
behaviour (drivers, USB, trust prompts) can't be tested in CI; list what needs manual
testing in the PR.

## Minimum versions
- Android 5.0 (API 21): the oldest Android current WhatsApp runs on.
- WhatsApp's official iPhone to Android migration needs Android 12 (API 31) or newer and a
  phone that is fresh or factory-reset.
