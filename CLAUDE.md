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
  - Exception (phase 7, iPhone to iPhone): restoring the old iPhone's backup onto a *new*
    iPhone, only while it is still on its setup screens (`SetupDone` false, read from the
    phone right before writing; refused if unknown), never onto the source iPhone, with
    `remove=False`, after the user confirms. See `services/restore_service.py`.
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
- Phases 6 and 7 (Android to Android, iPhone to iPhone) are built; see the README.
- Version 2 items 1 to 7 are built (toolkit tabs in `ui/toolkit/`). fastboot is wrapped
  in `devices/fastboot.py`, which only allows `devices` and `reboot`. The touch test's
  `settings put system pointer_location` is the only allowed settings change (`POINTER_LOCATION` in `devices/adb.py`). The bloatware remover's
  guard exception is `PACKAGE_CHANGES` in `devices/adb.py`; only
  `services/bloatware_service.py` may call `Adb.change_package_for_user` (a test checks).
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
  7. **Diagnostics and maintenance additions** (owner asked, 2026-12-01). "Limit" says
     plainly what can't be done reliably over USB from Windows.
     - **iPhone panic analyser.** Parses `panic-full-*.ips` from the copied crash reports
       (copied only, never cleared). It reads the panic string, for example missing sensors
       such as `mic1` or `Prs0`, a thermalmonitord watchdog timeout, or NAND, baseband or
       thermal entries. *Limit:* mapping a panic to a part is a well-known pattern match,
       not proof. Show it as "likely: charging-port flex" with the evidence line, never as
       certain.
     - **Live iPhone syslog** (pymobiledevice3 syslog / os_trace relay over USB). Works on
       Windows without Developer Mode. Same warning as logcat: logs can hold personal data.
     - **Charging and cable/port telemetry.** iPhone: battery current, voltage, adapter
       watts and description from the diagnostics IORegistry (AppleSmartBattery). Android:
       `dumpsys battery` (max charging current and voltage), plus `current_now` and
       `voltage_now` where the phone exposes them. *Limits:*
       - While it's plugged into the PC, the phone charges from the PC's USB port, so this
         tests the cable and port, not a wall charger.
       - Fast-charge negotiation only shows as the adapter wattage the phone reports.
       - Many Android phones hide `current_now` or report it in odd units, so show "not
         available on this phone" rather than a wrong number.
       - The USB link speed can't be read reliably per device from Windows, so it's left
         out.
     - **Hardware and sensor test checklist.**
       - Android: live sensor list and readings from `dumpsys sensorservice`, and a
         vibration test (`cmd vibrator`). Full-screen colour tests use images saved to
         PhoneBridge's own folder (add-only). The touch test turns on "Pointer location"
         only after the user confirms, and turns it off again afterwards.
       - iPhone: nothing can be shown on the screen or read from the sensors over USB, so it
         is a guided manual checklist with pass/fail ticks.
       - Speaker, microphone and camera checks are guided manual steps on both phones.
     - **Security, origin and authenticity audit.**
       - iPhone, reliable: the model number (prefix M = new retail, F = Apple refurbished,
         N = Apple replacement, P = personalised/engraved), the region code, and
         supervised/MDM state (cloud configuration).
       - iPhone, *limit:* Find My / Activation Lock and carrier lock can't be read reliably
         over USB. Show the Settings steps to check them (General > About > Carrier Lock),
         never a guess.
       - Android adware/spyware audit: lists apps holding device admin, accessibility
         services, draw-over-other-apps or install-unknown-apps. It only flags them, with
         the steps to review each in Settings. It never disables or removes anything.
     - **Network, cellular and SIM.**
       - Android: signal (RSRP/dBm) from `dumpsys telephony.registry`, Wi-Fi band, RSSI and
         link speed from `dumpsys wifi`, SIM state, and read-only checks (DNS, ping).
       - iPhone, *limit:* only SIM presence and carrier name are readable over USB. Signal
         strength and Wi-Fi RSSI aren't, so say so.
     - **Battery and storage history.** Timestamped snapshots per phone are saved on the
       PC and charted over time.
     - **Android bugreport and screen recording.**
       - `adb bugreport` is saved as a zip on the PC. It holds personal data, so warn first.
       - Screen recording streams `screenrecord --output-format=h264 -` through exec-out to
         the PC and is remuxed to MP4 with the bundled ffmpeg, so nothing is left on the
         phone (deleting a temp file would need `rm`). *Limit:* where a phone doesn't
         support streaming output, record with scrcpy instead.
     - **Extra Android recovery modes.**
       - Reboot to bootloader/fastboot, reboot only. The only fastboot command PhoneBridge
         may send is `fastboot reboot`: no flashing, unlocking or erasing.
       - ADB over Wi-Fi toggle: `adb tcpip` + `connect`, or Android 11+ pairing. It leaves
         a debugging port open on the network until the phone reboots, so it's off by
         default, needs confirming, and has a one-click "back to USB only" (`adb usb`).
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
