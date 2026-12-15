# PhoneBridge

Move your photos, contacts, messages and more from an iPhone (or an old Android phone) to
an Android phone, with both phones plugged into a Windows PC. PhoneBridge only **reads**
from the old phone and only **adds** files to the new one. It never deletes anything on
either phone.

> **Status:** Phase 7. iPhone to Android moves every category: photos and videos, contacts,
> calendar, texts and iMessages, WhatsApp, voice memos, notes and Files-app documents.
> Android to Android moves photos, files, music, recordings and phone contacts. iPhone to
> iPhone backs up the old iPhone and guides Quick Start, or restores the backup onto a new
> iPhone that isn't set up yet. There is a Windows installer. Version 2 (the phone toolkit)
> is built: Device info, Files on iPhone, Files on Android, Apps, Backups, Preinstalled
> apps (Android), Troubleshoot, Connection doctor, Screen, PC clean-up, Diagnostics,
> Security and network, and Android extras.

## Installing on Windows

Download `PhoneBridge-<version>-setup.exe` (from a release, or from the **Windows app and
installer** job's artifacts in CI) and run it. It installs for your Windows account only,
so it doesn't need admin rights, and it adds a Start menu entry plus a "demo" entry that
runs with simulated phones. You also need:

- Apple's driver: install **Apple Devices** from the Microsoft Store (or iTunes).
- Google's Android tools (ADB): PhoneBridge offers to download them from Google the first
  time. They aren't bundled because their licence doesn't clearly allow it.

Uninstalling removes the program but keeps your backups, reports and logs in
`%LOCALAPPDATA%\PhoneBridge`, because a backup can be the only copy of someone's data.
Delete that folder yourself when you no longer need it.

Windows SmartScreen may warn about an unsigned app the first time. Signing needs a
code-signing certificate, which the project doesn't have yet.

![Both phones ready](docs/screenshots/4-ready-light.png)

![Choosing what to move, dark mode](docs/screenshots/8-choose-dark.png)

![Review before anything is copied](docs/screenshots/9-review-light.png)

![Cable pulled mid-transfer: nothing is lost, click Resume](docs/screenshots/11-cable-pulled-light.png)

![Results with reasons](docs/screenshots/12-done-light.png)

![Guide to WhatsApp's own move](docs/screenshots/13-whatsapp-guide-light.png)

<img alt="The WhatsApp archive in the Android phone's browser" src="docs/screenshots/wa-chat-light.png" width="320">

## What works today

- Detects a connected iPhone and shows its name, model, iOS version and whether it trusts
  this PC. If it doesn't, the iPhone's "Trust This Computer?" prompt is triggered and the app
  explains what to tap.
- Detects a connected Android phone and shows its model, Android version and USB debugging
  state, with step-by-step help when USB debugging is off or not yet allowed.
- Checks whether the Android phone supports WhatsApp (Android 5.0+) and WhatsApp's official
  iPhone migration (Android 12+).
- Detects a missing Apple driver and offers to download Google's Android tools (ADB) on
  first run, after asking.
- Backs up the iPhone to the PC with a progress bar, checking free space first. If the
  cable comes out, the next run carries on from where it stopped instead of starting over.
- Works with encrypted and unencrypted backups. The backup password is asked for when
  needed, used only in memory and never saved or logged. A wrong password gets a clear
  message and another try.
- Can also use a backup you already made with iTunes or Apple Devices.
- Reads the backup's index (`Manifest.db`) and shows what's inside: photos and videos,
  contacts, calendar, messages, WhatsApp, voice memos, notes and Files-app documents, with
  counts, sizes and what isn't included (for example iCloud-only photos).
- **Choose what to move.** Tick or untick each category, for example untick photos you've
  already saved elsewhere. For photos and videos you can also pick photos only, videos only,
  or a date range.
- **Photos and videos** go to `DCIM/FromiPhone` on the Android phone, keeping their dates
  (EXIF and file date), so the gallery sorts them correctly:
  - HEIC photos can be converted to JPG with the date, location and colour profile kept
    and the rotation baked in. This is on by default only for Android 9 and older, which
    can't reliably open HEIC.
  - Edited photos are copied as they look on the iPhone. The unedited originals can be
    copied too. Apple's `.AAE` edit files are left out because Android can't use them.
  - Live Photos: the still photo is always copied. The motion clip is optional and is
    copied as a separate video.
  - HEVC videos can optionally be converted to H.264 for older phones (uses a bundled
    ffmpeg).
- **Contacts** become a standard vCard file (`Download/PhoneBridge/iPhone contacts.vcf`)
  with names, phones, emails, addresses, birthdays, notes and photos. PhoneBridge then opens
  Android's import screen on the phone. Android requires a tap on the phone to confirm.
- **Calendar** events saved on the iPhone become `Download/PhoneBridge/iPhone calendar.ics`,
  with repeating events (and single occurrences that were moved), all-day events, places
  and alerts. Reminders aren't events and are left out. Android asks before adding events,
  so the results screen has an **Open on the phone** button. Google Calendar's phone app
  can't import a file, so a copy is also saved on the PC for calendar.google.com > Settings
  > Import & export. Google, Exchange and iCloud calendars sync on their own once the
  account is added on Android.
- **Texts and iMessages** become a readable archive in `Messages-Archive/<iPhone name>
  <date>`, in the same format as the WhatsApp archive, with names from the iPhone's
  contacts, photos, voice messages, reactions ("Loved a message") and group names. Text
  that iOS 16 and later keeps only in its newer format is read too. Android's Messages app
  can't take messages from an iPhone (only the default SMS app may write there), so an
  archive is the reliable option. Remember to turn off iMessage before moving your SIM.
- **Notes** become one text file per note in `Documents/iPhone Notes/<folder>`, keeping the
  date each was last edited. Drawings and attachments show as `[attachment]`. Locked notes
  can't be read without their password and are left out (the app says how many). Notes
  kept in iCloud aren't in a local backup.
- **Voice memos** go to `Recordings/From iPhone`, named with the title you gave them and
  the date they were recorded.
- **Files-app documents** saved "On My iPhone" go to `Documents/From iPhone`, keeping their
  folders and dates. Hidden files and the Files app's trash are left out.
- **WhatsApp, two ways:**
  - **Into WhatsApp itself:** PhoneBridge checks whether WhatsApp's own "Move chats to
    Android" can work (Android 12 or newer, a freshly set-up phone, the same number) and
    walks you through it. WhatsApp does the move. PhoneBridge never writes to WhatsApp's
    data and never touches its encryption. Because the move needs a freshly reset phone, the
    app reminds you to do it *before* copying anything else.
  - **A readable archive:** every chat as an HTML page you can open in the phone's browser,
    in `WhatsApp-Archive/<iPhone name> <date>`. It includes photos (with thumbnails),
    videos, voice notes, documents, locations, group members' names and a plain-text copy
    of each chat. It works offline and contains no scripts. Message text is never written
    to the log.
- **A review screen before copying** shows what will be copied and the space needed. If the
  phone doesn't have room, the app says so up front.
- **Safe copying:**
  - Nothing on the phone is ever replaced. A different file with the same name gets a new
    name like `IMG_0001 (2).jpg`. Files that are already there are skipped.
  - Every file is checked after copying: size always, plus SHA-256 when the phone supports
    it.
  - If a cable comes out or the phone fills up, nothing is lost. Click **Resume** to carry
    on, and nothing is copied twice.
- **A results screen** shows what was copied, skipped and failed, with reasons. A full HTML
  report is saved in `%LOCALAPPDATA%\PhoneBridge\reports`.
- **Deleting the PC backup** is offered only at the end, and only after you confirm.
- **The results screen says where everything went**, category by category, with the steps
  still to do on the phone (contacts and calendar import, opening the archives).
- **Keyboard and screen readers:** Enter does the main action and Alt+Left goes back on
  every screen. Banners, cards and checkboxes have names that screen readers announce.
- Follows Windows' light or dark mode.
- Logs to `%LOCALAPPDATA%\PhoneBridge\logs\phonebridge.log`.

## Android to Android

Pick **Android to Android** at the top of the Connect screen and plug in both phones. The
phone with the older Android version is guessed to be the old one; **Swap old and new
phone** fixes a wrong guess. The second step then reads the old phone instead of backing up
an iPhone.

- **Photos and videos** (`DCIM`, `Pictures`, `Movies`), **downloads and documents**,
  **music and ringtones** (`Music`, `Ringtones`, `Notifications`, `Alarms`, `Podcasts`,
  `Audiobooks`) and **recordings** (`Recordings`, `Sounds`, `Call`) are copied to the same
  folders on the new phone, keeping their dates, so the gallery, music player and Files app
  show them where you expect.
- Hidden folders are left behind: thumbnails, the gallery's trash (`.trashed-…`) and
  half-saved files (`.pending-…`).
- **Contacts saved on the phone or SIM** become `Download/PhoneBridge/Old phone
  contacts.vcf`, with the same import step as for an iPhone. Contacts in a Google, Exchange,
  WhatsApp or other syncing account are left out on purpose: they come back when you sign
  in, and copying them would make duplicates. Some phones don't let a PC read contacts; the
  app then explains how to export them to a `.vcf` file on the old phone instead.
- The old phone is only read (`find`, `stat`, `adb pull` and a contacts query). Nothing is
  written to it, and the same safety guard as everywhere else blocks any delete or move.
- If the old phone's cable comes out, click **Resume** after plugging it back in. Nothing is
  copied twice.

What can't move over USB, and why: apps and their data (including WhatsApp chats) are
private to each app on Android without root, so the app points to the tools that can move
them: **Copy apps & data** when setting up a Pixel, **Smart Switch** on Samsung,
WhatsApp's own **Transfer chats**, and Google sync for contacts, calendar and photos backed
up to Google Photos.

## iPhone to iPhone

Pick **iPhone to iPhone** on the Connect screen and plug in the old iPhone (the new one can
come later). An iPhone still on its setup screens is guessed to be the new one; **Swap old
and new iPhone** fixes a wrong guess.

1. **Back up the old iPhone** to this PC, exactly as for the Android routes. It's a safety
   copy while you move.
2. **Set up the new iPhone**, one of two ways:
   - **Quick Start (recommended):** Apple's own phone-to-phone move. It's the only way that
     carries everything (app data, Health, Wallet, settings), so PhoneBridge shows the steps
     and doesn't try to imitate it.
   - **Restore from this PC's backup:** for when Quick Start can't work, such as a broken
     Wi-Fi or Bluetooth on the old iPhone. On the new iPhone, choose *From Mac or PC* in
     setup, then click **Restore to new iPhone**.

The restore is the one time PhoneBridge writes to an iPhone, and it's fenced in:

- It only restores onto an iPhone that is **still on its setup screens**, so nothing on it is
  replaced. This is asked of the phone itself right before writing. If the phone can't say,
  PhoneBridge refuses rather than guessing.
- It never restores onto the iPhone the backup came from.
- The new iPhone needs the same or a newer iOS than the backup; otherwise the app explains
  how to update it in setup.
- You confirm first. Nothing that isn't in the backup is removed, and the PC backup isn't
  changed. An encrypted backup's password goes straight to the phone and is never kept.
- If the cable comes out, the new iPhone goes back to its setup screens and you can restore
  again.
- PhoneBridge never erases a phone. If the new iPhone is already set up, it shows where to
  erase it yourself, or how to use iCloud instead.

## Phone toolkit

Click **Phone toolkit** in the sidebar to look after any phone plugged into the PC, one at
a time. A move that's in progress carries on and is waiting when you click **Move to a new
phone** again. Every tool is read-only unless it says otherwise and you confirm.

### Device info

Model, software version, storage and battery for an iPhone or an Android phone:

- **iPhone:** name, model and model number, iOS and build, storage, battery charge and
  charging state, plus battery health (full-charge capacity compared with new), cycle count
  and temperature from the diagnostics service over USB. Health and cycles are estimates
  and can differ slightly from Settings > Battery.
- **Android:** model, Android version and build, storage, and `dumpsys battery` (charge,
  charging state, temperature, Android's own health rating). Cycle count and health in
  percent only show where the phone reports them, often Android 14 and newer; otherwise the
  tab says "Not available on this phone" rather than guessing.
- Serial numbers are hidden until you tick **Show serial number**.
- Replaced or non-genuine parts can't be read reliably over USB from either phone. For an
  iPhone, the tab points to Settings > General > About > Parts and Service History.

### Files on iPhone

Add files from the PC to iPhone apps, or copy them back to the PC. Only apps that share
files with a computer can take them (the same ones Apple Devices lists under Files, such as
VLC, Documents by Readdle or Word).

- **Add-only.** A name that's taken gets a new one (`Trailer (2).mp4`), and a file that's
  already there (same name and size) is skipped. Nothing on the iPhone is replaced or
  deleted.
- Each file is written under a private unfinished name first, checked by size, then given
  its real name. If the cable comes out, adding the same file again carries on where it
  stopped.
- Copying to the PC never replaces a file on the PC either.
- Photos can't be added to the Photos library from a PC this way. The tab explains the
  options: Apple Devices photo sync, iCloud Photos, or saving from an app.

### Files on Android

Browse the phone's shared storage (photos, downloads, music and so on), copy files to the
PC, or add files from it. Adding uses the same engine as a phone move: a taken name gets a
new one, every file is checked after copying, and a pulled cable resumes without copying
anything twice. Copying to the PC keeps the files' dates and never replaces a PC file. App
data folders (`Android/data`) aren't reachable without root, and the app doesn't try.

### Apps

The apps installed on either phone, with version and (on iPhone) size, a search box and
**Save list as CSV**. On Android you can include system apps. The list is read-only. Also
on Android:

- **Back up selected apps (APK):** copies each app's APK files to the PC (all of them for
  apps delivered as split APKs). It's the app only, not its data.
- **Install an app from an APK:** after you confirm, installs with `adb install` (or
  `install-multiple` for split apps), never with `-r` or `-d`. An app that's already on
  the phone is left exactly as it is, with a plain message saying so.

**Take a screenshot** on the Device info tab (Android) streams the screen straight to
`Pictures\PhoneBridge` on the PC with `exec-out screencap`, so nothing is saved on the phone.

### Backups

- **iPhone backups on this PC:** finds PhoneBridge's backups and the ones Apple Devices or
  iTunes made, opens one (asking for its password if needed, never saving it) and copies a
  category's original files out to a PC folder, without restoring anything to a phone.
- **Back up an Android phone:** copies photos, videos, music, recordings, downloads and
  documents to a PC folder, keeping folders and dates. Running it again copies only what's
  new; a pulled cable just means running it again. App data isn't reachable without root.

### Preinstalled apps (Android only, opt-in)

Turns off, or removes for the phone's user, apps the phone maker or carrier preinstalled.
It is hidden until you tick "I understand", and it is careful on purpose:

- Only preinstalled apps are offered. Apps the phone needs (home screen, keyboard, calls,
  messages, Play Store, Google Play services, system parts, chip-maker services) are never
  listed, and the service refuses them even if asked. Apps you installed yourself aren't
  listed either: removing those for the user would delete them for good.
- You tick each app. Nothing is changed in bulk without a tick per app, and PhoneBridge
  asks once more, naming every app.
- Only two commands are ever sent, one app at a time: `pm disable-user --user 0` (Turn
  off) and `pm uninstall --user 0` (Remove for this user, Android 8+). Both keep the
  original app in the system image. No root, no system partition changes, no `pm clear`.
- Each change is saved straight away in a restore list on the PC
  (`%LOCALAPPDATA%\PhoneBridge\bloatware-restore-list.json`: app, what was done, date,
  phone serial and model). Restore brings an app back (`pm enable` or `pm install-existing`)
  one at a time or all at once. A factory reset also brings every app back.
- It frees less space than people expect: the original copy stays in read-only system
  storage. Only updates and app data go, and only with "Remove for this user".
- After each change PhoneBridge reads the app's state back from the phone instead of
  trusting pm's message. Apps the phone protects are reported as not changed.

### Connection doctor

Works even when no phone is ready. It lists what PhoneBridge can see: Apple's driver, each
iPhone's Trust state, the Android tools, and each Android phone's USB debugging state. Where
it can help, there's a fix button:

- **Restart Android tools** restarts ADB on the PC, so a phone asks to allow USB debugging
  again and an "offline" phone usually comes back.
- **Ask the iPhone again** shows "Trust This Computer?" again.
- **Open the download page** opens the page for Apple's driver or the phone maker's USB
  driver. *Windows:* PhoneBridge can't install drivers silently, so you install them from
  there.
- **iPhone stuck in recovery mode:** "Start the iPhone normally" turns auto-boot on and
  restarts it. Nothing is restored or erased. It needs Apple's recovery-mode driver, so it
  may not work on every PC.
- **Android stuck on the bootloader screen:** "Restart the Android phone normally" sends
  `fastboot reboot`, after you confirm. That's the only fastboot command PhoneBridge can
  send (`devices/fastboot.py` refuses everything else): no flashing, unlocking or erasing.
  It uses the `fastboot` that comes with Google's platform-tools, next to adb. On Windows
  the phone may need its maker's USB driver in bootloader mode.

### Troubleshoot

- **Health check** (read-only): storage almost full and the biggest folders, a worn or hot
  battery, and on Android the apps that crash or freeze (`dumpsys dropbox`) and use the most
  battery (`dumpsys batterystats`). Over USB an iPhone only shares storage, battery and
  crash reports, with no per-app battery use, and the report says so.
- **Logs and crash reports:** saves `logcat -d`, crash and freeze entries (Android), or the
  iPhone's crash reports and N seconds of its system log, to
  `Documents\PhoneBridge logs`. Crash reports are copied, never cleared (`logcat -c` is
  blocked by the ADB guard). Logs can hold personal data, so the tab warns before you share
  them, and nothing is uploaded.
- **Restart into recovery or the bootloader** (Android, after confirming): `adb reboot
  recovery` / `adb reboot bootloader`, with steps for leaving without picking a wipe
  option. Safe mode is guided button steps, since there's no reliable ADB command for it.
  No restore, erase, wipe, flashing or factory reset, ever.
- **Diagnostics report (PDF):** device details, battery, storage, the issues found and
  what can't be read over USB, written with Qt's own PDF writer. The serial number and
  IMEI are left out unless you tick the box.

### Screen

- **Android, mirror and control** with [scrcpy](https://github.com/Genymobile/scrcpy)
  (Apache-2.0). It isn't bundled: put the Windows zip in PhoneBridge's `tools\scrcpy`
  folder (the tab opens it) or on your PATH. It needs USB debugging to be on already, so a
  phone whose broken screen never had it turned on can't be mirrored, and the tab says so.
  scrcpy copies its small helper to the phone's temporary folder while it runs and removes
  it afterwards.
- **iPhone, view only:** repeated screenshots, a few frames a second. *Limit:* the
  screenshot service needs Apple's developer image, and on iOS 17+ Developer Mode and an
  admin-rights tunnel on Windows, so it may not work on every PC. PhoneBridge doesn't set
  any of that up.

### PC clean-up

Works on copies on the PC, never on a phone.

- **Duplicate photos and videos:** exact duplicates only (same size and SHA-256). One copy
  stays (not one named like a copy, preferring the camera folder, then the oldest). After
  you confirm, the rest are moved to a `Duplicates to review` folder, keeping their
  sub-folders, with a CSV of what moved. Nothing is deleted, and "Put them back" undoes it.
- **Merge duplicate contacts:** merges cards in a .vcf that share a phone number (ignoring
  spaces and country codes), an email, or the same full name. Every distinct line is kept,
  including fields PhoneBridge doesn't know. It writes `<name> (cleaned).vcf` next to the
  original, which isn't changed.

### Diagnostics

- **Panic analyser (iPhone):** copies the crash reports (they stay on the phone) and reads
  each `panic-full` file. Known patterns are matched, for example `Missing sensor(s): mic1`
  (charging-port flex), `Prs0` (barometer), `TG0B` (battery), thermalmonitord timeouts,
  NAND, baseband and AOP entries. *Limit:* a match is a strong hint, not proof, so each one
  says "Likely" or "Possible" with the line it's based on. "Analyse a folder on the PC"
  works on reports copied earlier.
- **Live system log (iPhone):** streams the iPhone's syslog over USB (no Developer Mode
  needed), with a filter and Save. Same privacy warning as the other logs.
- **Charging, cable and port:** iPhone current, voltage and the charger it reports (from
  AppleSmartBattery); Android `dumpsys battery` plus `current_now` / `voltage_now` where
  shown. *Limits:* plugged into the PC it measures the PC's port and the cable, not a wall
  charger; fast charging only shows as the reported wattage; a current in unclear units is
  shown as "not available on this phone" instead of a wrong number; USB link speed isn't
  shown because Windows can't read it reliably.
- **Hardware check:** Android sensor list and latest readings, a vibration test, full-screen
  colour pictures added to a "PhoneBridge colour test" album (add-only), and a touch test
  that turns on "Pointer location" only after you confirm and turns it off again when you
  stop or leave the phone. iPhone (and the speaker, mic and camera on both) is a guided
  checklist with Works / Problem ticks you can save.
- **Battery and storage over time:** a snapshot per phone is saved on the PC each time you
  look at it in the toolkit (at most every 10 minutes) and charted: battery health, charge
  and free storage, each in its own chart, with a table view.

### Security and network

Read-only on both phones.

- **Origin and security (iPhone):** the model number's first letter (M new retail,
  F refurbished, N Apple replacement, P engraved), the region it was sold for, whether an
  organisation supervises or manages it, and any configuration profiles. *Limit:* Find My
  / Activation Lock and carrier lock can't be read reliably over USB, so the tab shows
  where to check them in Settings instead of guessing.
- **Spyware and adware check (Android):** lists apps with device admin, accessibility,
  notification access, display over other apps or install unknown apps. Common expected
  holders (Google Play services, the launcher, TalkBack) are shown but not flagged. Each
  flag says where to review it in Settings. Nothing is turned off or removed.
- **Network, mobile signal and SIM:** on Android, SIM state, carrier, signal in dBm
  (RSRP on LTE/5G) from `dumpsys telephony.registry`, Wi-Fi name, band, signal and link
  speed from `dumpsys wifi`, and a ping and DNS check. *Limit:* an iPhone only shares SIM
  state and carrier over USB, so signal and Wi-Fi show as not available, and the tab says
  why.

### Android extras

- **Bug report:** `adb bugreport` saved as a zip in `Documents\PhoneBridge logs`, after a
  warning that it holds a lot of personal information. Android also keeps its own copy, as
  it does for every bug report; PhoneBridge can't delete it (that would need `rm`).
- **Record the screen** (5 s to 3 min): `screenrecord --output-format=h264` streamed through
  `exec-out` straight to the PC, then remuxed to MP4 with the bundled ffmpeg, so nothing is
  saved on the phone. Without ffmpeg the raw `.h264` file is kept (VLC plays it). *Limit:*
  phones that can't stream it (Android 7 and older, some makers) are told to use the
  phone's own recorder or scrcpy.
- **ADB over Wi-Fi** (off by default, confirmed first): `adb tcpip 5555` and `connect`, or
  Android 11+ Wireless debugging with a pairing code. It leaves a debugging port open on
  your network until the phone restarts, so there's a "Back to USB only" button
  (`adb usb` + `disconnect`), and PhoneBridge closes it again when you quit.

## Setting up a Windows PC to run it from source

1. **Python 3.11 or newer** from [python.org](https://www.python.org/downloads/windows/).
   Tick "Add python.exe to PATH" during install.
2. **Apple's iPhone driver.** Install **Apple Devices** from the Microsoft Store (Windows 10
   or 11). If it isn't available, install **iTunes** instead. Open it once, then close it.
3. **Get the code and install:**
   ```powershell
   git clone https://github.com/aflsmarts/PhoneBridge.git
   cd PhoneBridge
   py -m venv .venv
   .venv\Scripts\activate
   pip install -e ".[dev]"
   ```
4. **Run it:**
   ```powershell
   python -m phonebridge
   ```
5. **Android tools.** The first time you run it, click **Download Android tools** on the
   Android card. PhoneBridge downloads Google's platform-tools from `dl.google.com` into
   `%LOCALAPPDATA%\PhoneBridge\tools`. If you already have `adb` on your PATH, that copy is
   used instead.

### Trying it without phones (demo mode)

```powershell
python -m phonebridge --simulate
```

This runs the real app against a simulated iPhone and Android phone, using real HEIC, JPEG,
PNG and HEVC files, a real address book and real ADB commands checked by the same safety
guard. Everything stays in a temporary folder. To try the problem cases:

| Option | What it simulates |
| --- | --- |
| `--sim-encrypted` | Encrypted backup. The password is `correct horse battery staple`. |
| `--sim-android 28` | An Android 9 phone, so HEIC conversion is on by default. |
| `--sim-cable-pull 3` | The Android cable comes out after 3 files. **Resume** plugs it back in. |
| `--sim-low-storage` | An Android phone that's almost full. |
| `--sim-new-iphone` | A second, brand-new iPhone 16 still on its setup screens, for the iPhone to iPhone route. |
| `--sim-old-android` | A second, older Android phone (a Galaxy S10 with photos, music, recordings and contacts) for the Android to Android route. |

### Where backups go

By default backups are saved in `%LOCALAPPDATA%\PhoneBridge\work\backups`. A full iPhone
backup can be tens of gigabytes; use **Change folder** to put it on another drive.
PhoneBridge never deletes a backup without asking you first.

### Preparing the phones

**iPhone:** plug it in with a data cable, unlock it, and tap **Trust** when asked.

**Android:**
1. Settings > About phone, tap **Build number** 7 times (Samsung: Settings > About phone >
   Software information).
2. Settings > System > **Developer options** (Samsung: at the bottom of Settings), turn on
   **USB debugging**.
3. Plug it in, choose **File transfer** if asked, and tap **Allow** on the USB debugging
   prompt.
4. Some phones need the maker's USB driver on Windows (for example Samsung's).

## Running the tests

```powershell
pytest -q
```

The tests use fakes for ADB and the iPhone library, so no phones are needed. CI runs them
on Windows and Linux for every pull request and also renders screenshots of the main
window (download them from the workflow run's **Artifacts**).

### End-to-end simulations

```powershell
python tools/simulate.py --out simulation-report.md
```

These run the whole pipeline (detection, backup, reading, planning, copying, checking and
resuming) against simulated phones, in real-life situations:

- a cable pulled during the backup
- a cable pulled during the copy
- a phone that fills up part-way through
- a wrong backup password
- a corrupted copy, and a phone that can't compute checksums
- running the transfer twice, with a file of the user's own already on the phone
- an untrusted iPhone, USB debugging not allowed, and a missing Apple driver
- the WhatsApp archive. It checks group chats, attachments missing from the backup, text
  that looks like HTML, right-to-left text, a 3,200-message chat split into pages, that
  every link in the archive works, and that no message text reaches the log
- the WhatsApp archive with a cable pull, from an encrypted backup
- the WhatsApp guidance for old and new Android versions
- every category at once from an encrypted backup. It checks the calendar file, notes
  (locked and deleted ones left out), voice memo titles, Files folders, the messages
  archive, that nothing lands outside PhoneBridge's own folders, and that no message or
  note text and no password reaches the log
- every category with the cable pulled twice, then resumed
- Android to Android: everything copied to the same folders with the same dates, hidden
  files and app data left behind, only phone and SIM contacts copied, and the old phone
  left untouched
- Android to Android with the old phone unplugged, then resumed
- Android to Android on a phone that won't let a PC read its contacts
- iPhone to iPhone: an encrypted backup restored onto a new iPhone, with the old iPhone and
  the PC backup unchanged and no password in the log
- iPhone to iPhone, refused: a new iPhone that's already set up, on an older iOS, whose
  state can't be read, or that is really the old iPhone, and setup finished after the screen
  last looked
- iPhone to iPhone with the cable pulled during the restore, then restored again
- Toolkit files to an iPhone app: a taken name, a cable pull half-way through a big file
  (resumed), files already there, and copying back to the PC
- Toolkit Android files and apps: browsing, adding a folder of music with a taken name and
  a cable pull, copying back, and the app list
- Toolkit backups, APKs and screenshots: an encrypted backup's photos copied out, an
  Android media backup with a cable pull, split-APK backup, installing (refused for an app
  that's already there) and a screenshot that leaves nothing on the phone
- Toolkit device info for an iPhone, an Android 14 phone and an Android 10 phone without a
  cycle count, checking that only read commands are sent and serial numbers stay hidden

Each scenario also checks that no delete, move or uninstall command ever reached the phone.
CI runs them on Windows and puts the report on the workflow run's summary page.

### Building the Windows app

```powershell
pip install -e . pyinstaller
python tools/make_icon.py
pyinstaller packaging/phonebridge.spec --noconfirm
dist\PhoneBridge\PhoneBridge.exe --self-test self-test.txt
iscc packaging\installer.iss      # Inno Setup 6, makes dist\PhoneBridge-<version>-setup.exe
```

It's a folder build rather than a single .exe: it starts faster and antivirus programs
flag it less often. `--self-test` checks the packaged app without phones. It loads every
library, converts a HEIC photo, finds the bundled ffmpeg, draws the window offscreen and
runs all the simulations, then writes PASS or FAIL to the file. CI builds the app and the
installer on Windows for every pull request and runs the self-test on the packaged app.

### Needs testing on real phones

The simulations can't cover USB drivers, real trust prompts, or each Android maker's own
contacts and gallery apps. Before a release, test these on real devices:

- The contacts import screen opening on Samsung, Pixel and Xiaomi phones.
- The gallery showing new photos straight away (the media scan).
- HEIC conversion speed on a library of several thousand photos.
- Pulling the USB cable mid-transfer on Windows 10 and Windows 11.
- WhatsApp: the official move on a Pixel (Android 12+) and with Samsung Smart Switch,
  following the in-app guide.
- Calendar: "Open on the phone" with Samsung Calendar, and with a phone that only has
  Google Calendar (the PC copy route).
- Messages: a real sms.db from iOS 17 and 18, including group chats and audio messages
  (.caf files need a player such as VLC on most phones; the archive says so).
- Notes: a real NoteStore.sqlite from iOS 17 and 18 (the note format isn't documented by
  Apple).
- Voice memos: titles on iOS 17 and 18, where the recordings database moved.
- Android to Android: listing and pulling from Samsung, Pixel, Xiaomi and an Android 5–7
  phone (older `find` and `stat` builds), the contacts query on each maker's contacts app
  (some block it), and dates kept on the new phone after a media scan.
- iPhone to iPhone: reading `SetupDone` from a new iPhone on its setup screens (before and
  after choosing *From Mac or PC*), whether it pairs without a Trust prompt there, a real
  restore of an encrypted and an unencrypted backup on iOS 17 and 18, the wrong-password
  message, and pulling the cable mid-restore.
- Device info: battery health and cycle count on iPhones from iOS 15 to 18 (compare with
  Settings > Battery), and `dumpsys battery` / `/sys/class/power_supply` on Samsung,
  Pixel and Xiaomi phones, including ones that report capacity in odd units.
- Files on iPhone: VLC, Documents and Word on iOS 17 and 18 (house_arrest `VendDocuments`),
  appending to a part file after a cable pull, and that the renamed file appears in the app
  and in the Files app's "On My iPhone".
- Files on Android: browsing on Android 8 to 15 (`find -mindepth`, `stat -c %f`), and the
  app list with and without `--show-versioncode`; iPhone app sizes on iOS 17 and 18.
- APK install on Xiaomi ("Install via USB"), Samsung and Pixel, including split APKs and
  Play Protect prompts; `exec-out screencap` on Android 5 to 7 (line-ending quirks); and
  finding Apple Devices / iTunes backups in both Windows locations.
- Preinstalled apps: Turn off and Remove for this user, then Restore, on Samsung (One UI),
  Xiaomi (MIUI/HyperOS), Oppo/Realme and Pixel phones on Android 8 to 15, and Turn off on an
  Android 6/7 phone; check which packages each maker protects and that the core list hides
  every launcher and keyboard they ship.
- Troubleshooting: the Trust prompt coming back after "Ask the iPhone again" (and after
  "Don't Trust"), ADB restart bringing back an "unauthorized" Samsung and Xiaomi, `dumpsys
  dropbox` and `batterystats` output on Android 8 to 15 (some makers hide them), `du` on
  Android 11+ scoped storage, iPhone crash report copy and syslog on iOS 17 and 18, and
  leaving recovery mode with the Apple Devices app's driver on Windows 10 and 11.
- Screen: scrcpy 2.x and 3.x from the tools folder with PhoneBridge's ADB; iPhone screenshots
  on iOS 15/16 with the developer image and on iOS 17/18 (expected to fail without a
  tunnel, which should show the "may not work" message). The PDF report opening in Edge and
  Acrobat. Contacts cleanup on exports from iCloud, Google Contacts and Samsung.
- Diagnostics: real panic-full files from iPhones with a faulty charging flex and battery;
  AppleSmartBattery `InstantAmperage` / `AdapterDetails` on iOS 16 to 18; `current_now`
  units on Samsung, Xiaomi and Pixel; `dumpsys sensorservice` on Android 8 to 15; `cmd
  vibrator` / `vibrator_manager`; Pointer location on and off on Samsung.
- Security and network: the iPhone management state on a supervised (school or company)
  iPhone; carrier bundle names on a few carriers; `cmd appops query-op` output on Android 8
  to 15 (older phones print nothing, which shows as "none"); `dumpsys telephony.registry`
  and `dumpsys wifi` on Samsung, Xiaomi and Pixel, and on a phone with no SIM.
- Android extras: `adb bugreport` on Android 7+ (zip) and older (text); screen recording on
  Android 8 to 15 and the MP4 remux with the bundled ffmpeg; ADB over Wi-Fi with `tcpip`
  and with Android 11+ pairing, Windows Firewall's prompt, and "Back to USB only";
  `fastboot reboot` from the bootloader on a Pixel and a Samsung (Download mode isn't
  fastboot, so a Samsung there isn't found, which should show the "No phone found" message).
- The installer on a clean Windows 10 and Windows 11 PC, including SmartScreen's warning
  and uninstalling.
- WhatsApp archive: reading a real ChatStorage.sqlite from a recent WhatsApp version, and
  opening index.html from the Files app in Chrome and Samsung Internet. Some file managers
  open a page without letting it follow links; the text and thumbnails still show, and
  full-size media can be opened from the `media` folder.

## Design

```
src/phonebridge/
  domain/      Pure data and user-facing messages (no device libraries, no Qt)
  devices/     Adapters: ADB wrapper, Android and iPhone detection, ADB download
  backup/      Reading backups: Manifest.db index, encrypted backups, data categories
  transfer/    Moving data: engine (verify, never overwrite, resume journal), photos,
               contacts, WhatsApp reader and archive, media conversion, HTML report
  services/    Use cases: device monitoring, backups, transfers
  simulator/   Simulated iPhone and Android phone, scenarios, and the --simulate demo
  ui/          PySide6: design tokens (theme.py), widgets, presenters, screens/, workers
  app.py       Composition root: wires everything together
```

- **Layers depend inwards only.** `ui` uses `services`, which use `domain`; `devices`
  implements the detector interfaces that `services` define. Nothing below `ui` imports Qt.
- **Presenters** turn device state into exactly what the screen shows, as plain data, so
  wording and status rules are unit-tested without a GUI.
- **Background threads** do all device work; the window never freezes.
- **Safety net:** every ADB shell command passes through a guard that refuses anything that
  could delete or change data on the phone (`rm`, `mv`, `pm uninstall`, redirection, and so
  on).

## Licence

GPL-3.0-or-later (required because PhoneBridge uses
[pymobiledevice3](https://github.com/doronz88/pymobiledevice3), which is GPL-3.0).
