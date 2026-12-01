# PhoneBridge

Move your photos, contacts, messages and more from an iPhone to an Android phone, with both
phones plugged into a Windows PC. PhoneBridge only **reads** from the iPhone and only **adds**
files to the Android phone. It never deletes anything on either phone.

> **Status:** Phase 1 of 5 (project structure and device detection). Backup and transfer
> arrive in later phases.

![Both phones ready](docs/screenshots/4-ready-light.png)

![Waiting for Trust and USB debugging, dark mode](docs/screenshots/3-trust-and-allow-dark.png)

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
- Follows Windows' light or dark mode.
- Logs to `%LOCALAPPDATA%\PhoneBridge\logs\phonebridge.log`.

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

## Design

```
src/phonebridge/
  domain/      Pure data and user-facing messages (no device libraries, no Qt)
  devices/     Adapters: ADB wrapper, Android and iPhone detection, ADB download
  services/    Use cases built on the domain (device monitoring; backup/transfer later)
  ui/          PySide6: design tokens (theme.py), widgets, presenters, screens, workers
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
