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

**Update 2026-12-01:** the owner approved every remaining phase (5, 6, 7 and Version 2)
up front and said not to wait for their approval. Go from one phase to the next without
stopping, still one PR per phase, and post a short note when each PR is up. Don't merge
unless the owner asks. That approval also covers the review gates below for the bloatware
remover and PC-to-iPhone writes, so they can be built, but their safety rules still hold.

Run `pytest` before calling a phase done. Keep README setup steps current. Real-device
behaviour (drivers, USB, trust prompts) can't be tested in CI; list what needs manual
testing in the PR.

## Later plan (not started)
- Phases 6 and 7, after phase 5: Android to Android, and iPhone to iPhone.
- **Version 2**, after that (owner's request, 2026-12-01):
  1. **Device info tab** for both phones, read-only. It shows model, OS, storage and battery
     level and charging state.
     - iPhone battery health and cycle count come from the diagnostics service over USB. They
       are estimates and can differ from Settings > Battery.
     - Android battery comes from `dumpsys battery`. The cycle count only shows where the
       phone exposes it (often Android 14+).
     - Replaced or non-genuine parts can't be read reliably over USB from either phone. On
       iPhone, show how to check Settings > General > About > Parts and Service History
       instead of guessing.
  2. **PC to iPhone file transfer.** Files go into apps that accept them (the same apps
     Apple Devices lists under Files, such as VLC or Documents). This only adds files: it
     never replaces or deletes. It can't add photos to the iPhone's Photos library, so for
     that, point to Apple Devices sync or iCloud Photos.
     - This is the one planned exception to "no writes to the iPhone". It needs its own
       review before it is built.
  3. **All-in-one phone toolkit** (owner said yes, 2026-12-01). It has its own original
     design and must not copy another product's look, names or layout. It brings together:
     - device info and battery health (item 1)
     - two-way file management for both phones, add-only on the iPhone (item 2)
     - backups and restore-free browsing of backups (iPhone backups exist; add Android
       app-data-free backups of media and files)
     - lists of installed apps, read-only
  4. **The same toolkit for Android** (owner asked, 2026-12-01). It works over ADB:
     - device info and battery (`dumpsys battery`, getprop, storage)
     - two-way file management (pull, and add-only push)
     - the app list, plus backing up APKs to the PC
     - installing an APK the user picks, as a confirmed action (`adb install` without
       `-r`, so nothing is replaced)
     - screenshots (`screencap` piped straight to the PC, so nothing is left on the phone)
     The ADB safety guard stays: no rm, mv, uninstall or clear.
  5. **Android bloatware remover** (owner said yes, 2026-12-01). Opt-in, Android only (an
     iPhone can't do this over USB).
     - Uses only `pm disable-user --user 0` or `pm uninstall --user 0`. Both keep the app in
       the system image, so `cmd package install-existing` (or `pm enable`) undoes them.
       No root, no removal from the system partition, no `pm clear`.
     - The user confirms each app separately; nothing is removed in bulk without a
       per-app tick, and core system packages are never offered.
     - Every change is written to a restore list on the PC (package, action, date, phone
       serial), with a one-click "Restore" for each entry and for all.
     - Say plainly that it frees less space than people expect (the APK stays on the
       system partition; only updates and app data go).
     - This is the one exception to the ADB guard's "no uninstall": the guard allows only
       these exact `--user 0` forms, only when called from this feature. It needs its own
       review before it is built.
  6. **Troubleshooting tools** (owner said yes to all of them, 2026-12-01). They make the
     toolkit an all-in-one troubleshooting tool.
     - **Connection doctor.** Finds driver, trust and USB-debugging problems and fixes what
       it can: it restarts the ADB server, asks the iPhone to show the trust prompt again,
       and opens the right download page. *Windows:* it can't install the Apple or OEM USB
       drivers silently, so the user installs those from a link.
     - **Health check.** Shows storage hogs, battery wear and temperature. On Android it
       also shows apps that crash or drain the battery (`dumpsys batterystats`, dropbox
       crash entries). On iPhone, USB only gives storage, battery and crash logs, with no
       per-app battery use. It never deletes anything; it only points to it.
     - **Live logs and crash reports.** iPhone syslog and crash reports (pymobiledevice3),
       and Android logcat, saved to a report the user can share. Crash reports are only
       copied, never cleared from the phone. Logs can hold personal data, so warn the user
       before they share them, and never upload anything automatically.
     - **Screen mirroring and control.** Android uses scrcpy (Apache-2.0, GPL-compatible),
       but only if USB debugging was already on: a broken screen can't turn it on, and the
       app says so. iPhone is view-only and uses repeated screenshots, which gives a few
       frames a second. *Windows:* iOS 17+ needs Developer Mode and a tunnel that needs
       admin rights, so the app must say this may not work on every PC.
     - **Recovery helpers, non-destructive only.** Android: reboot to recovery or the
       bootloader with `adb reboot`, plus guided button steps for safe mode (there is no
       reliable ADB command for it). iPhone: exit a stuck recovery mode (set auto-boot,
       then reboot). *Windows:* this needs Apple's recovery-mode driver, so mark it "may
       not work on every PC". No restore, erase, wipe, flashing or factory reset, ever.
     - **Diagnostics report.** One PDF made with Qt's own PDF writer, so no new dependency.
       It covers device info, battery, storage and the issues found, for a repair shop or a
       buyer. Serial number and IMEI are left out unless the user ticks a box.
     - **Duplicate photo finder and contacts cleanup.** These run only on the copy on the
       PC, never on a phone. Duplicates are moved to a review folder after the user
       confirms, not deleted. Contacts cleanup writes a new merged .vcf and keeps the
       original.
  - **Out of scope:**
    - Genuine-parts verification: there are no factory records to check against. Only
      what the phone itself reports is shown.
    - Firmware flashing, jailbreaking and rooting.
    - Anything that deletes or changes data without an explicit, confirmed user action
      and its own review.

## Minimum versions
- Android 5.0 (API 21): the oldest Android current WhatsApp runs on.
- WhatsApp's official iPhone to Android migration needs Android 12 (API 31) or newer and a
  phone that is fresh or factory-reset.
