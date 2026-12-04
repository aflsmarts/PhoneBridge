"""Version 2, item 5: which preinstalled Android apps the bloatware remover may offer.

Pure data, no I/O. The rule is conservative on purpose: anything the phone needs to start,
call, text, connect, type, install or update is never offered, whatever the brand. When in
doubt, a package is treated as core. The "commonly removed" list is only a hint shown next
to an app; the user still ticks each one.
"""

from __future__ import annotations

from dataclasses import dataclass

from phonebridge.domain.guidance import Guidance

# Exact package names that are never offered.
CORE_PACKAGES = frozenset({
    "android", "com.android.systemui", "com.android.settings", "com.android.phone",
    "com.android.shell", "com.android.vending", "com.google.android.gms",
    "com.google.android.gsf", "com.android.packageinstaller",
    "com.google.android.packageinstaller", "com.android.permissioncontroller",
    "com.google.android.permissioncontroller", "com.android.bluetooth", "com.android.nfc",
    "com.android.server.telecom", "com.android.externalstorage", "com.android.mtp",
    "com.android.location.fused", "com.android.keychain", "com.android.certinstaller",
    "com.android.se", "com.android.emergency", "com.android.documentsui",
    "com.google.android.documentsui", "com.android.dialer", "com.google.android.dialer",
    "com.samsung.android.dialer", "com.android.mms", "com.google.android.apps.messaging",
    "com.samsung.android.messaging", "com.android.contacts", "com.google.android.contacts",
    "com.samsung.android.app.contacts", "com.android.stk", "com.android.provision",
    "com.google.android.setupwizard", "com.sec.android.app.SecSetupWizard",
    "com.android.carrierconfig", "com.google.android.webview", "com.android.webview",
    "com.google.android.trichromelibrary", "com.android.wallpaperbackup",
    "com.android.sharedstoragebackup", "com.android.backupconfirm", "com.android.musicfx",
    "com.android.camera", "com.android.camera2", "com.google.android.GoogleCamera",
    "com.sec.android.app.camera", "com.android.deskclock", "com.google.android.deskclock",
    "com.sec.android.app.clockpackage", "com.google.android.apps.wellbeing",
})

# Prefixes of system parts, chip vendors' services, and framework overlays.
CORE_PREFIXES = (
    "com.android.providers.", "com.google.android.providers.", "com.android.internal.",
    "com.android.server.", "com.android.networkstack", "com.google.android.networkstack",
    "com.android.wifi", "com.google.android.wifi", "com.android.cellbroadcast",
    "com.google.android.cellbroadcast", "com.android.ext.", "com.google.android.ext.",
    "com.android.ons", "com.android.ims", "com.google.android.ims", "com.qualcomm.",
    "com.qti.", "org.codeaurora.", "vendor.", "com.mediatek.", "com.android.bips",
    "com.android.companiondevicemanager", "com.android.credentialmanager",
    "com.android.devicelock", "com.android.healthconnect", "com.android.inputdevices",
    "com.android.localtransport", "com.android.proxyhandler", "com.android.statementservice",
    "com.android.vpndialogs", "com.android.uwb", "com.android.virtualmachine",
)

# Words that mean "the phone needs this": launchers, keyboards, overlays, telephony and so on.
CORE_WORDS = (
    "launcher", "inputmethod", "keyboard", "honeyboard", "systemui", "framework",
    "overlay", "telephony", "telecom", "provider", "setupwizard", "permission",
    "packageinstaller", "biometric", "fingerprint", "faceunlock", "securitylog",
    "knox", "security", "carrier", "modem", "radio", "bluetooth", "wallpaper",
    "biometrics", "home",
)

# Apps that phone makers or carriers often preinstall and that people commonly turn off.
# Only a hint: none of these is removed without the user's tick.
COMMONLY_REMOVED: dict[str, str] = {
    "com.facebook.appmanager": "Facebook App Manager (installs Facebook updates)",
    "com.facebook.services": "Facebook Services",
    "com.facebook.system": "Facebook App Installer",
    "com.facebook.katana": "Facebook (preinstalled)",
    "com.netflix.partner.activation": "Netflix activation helper",
    "com.netflix.mediaclient": "Netflix (preinstalled)",
    "com.microsoft.skydrive": "OneDrive (preinstalled)",
    "com.linkedin.android": "LinkedIn (preinstalled)",
    "com.amazon.mShop.android.shopping": "Amazon Shopping (preinstalled)",
    "com.amazon.appmanager": "Amazon App Manager",
    "com.booking": "Booking.com (preinstalled)",
    "com.google.android.apps.tachyon": "Google Meet (Duo)",
    "com.google.android.videos": "Google TV",
    "com.google.android.apps.magazines": "Google News",
    "com.google.android.apps.books": "Google Play Books",
    "com.google.android.music": "Google Play Music (discontinued)",
    "com.samsung.android.app.tips": "Samsung Tips",
    "com.samsung.android.game.gamehome": "Samsung Game Launcher",
    "com.miui.analytics": "Xiaomi analytics",
    "com.miui.msa.global": "Xiaomi system ads (MSA)",
    "com.heytap.market": "Oppo App Market",
    "com.iqoo.secure": "Vivo i Manager ads",
}


def is_core(package: str) -> bool:
    """True if the remover must never offer this package."""
    if package in CORE_PACKAGES or package.startswith(CORE_PREFIXES):
        return True
    if package in COMMONLY_REMOVED:
        return False
    lowered = package.lower()
    return any(word in lowered for word in CORE_WORDS)


@dataclass(frozen=True)
class Action:
    key: str  # "disable" or "uninstall"
    label: str
    undo: str  # The PACKAGE_CHANGES action that undoes it.
    explanation: str


TURN_OFF = Action("disable", "Turn off", "enable",
                  "The app stops running and disappears from the app drawer. Its updates stay "
                  "on the phone. Easy to turn back on.")
REMOVE_FOR_USER = Action("uninstall", "Remove for this user", "install-existing",
                         "The app, its updates and its data are removed for you. The original "
                         "copy stays in the phone's system, so PhoneBridge can bring it back "
                         "(without its old data). Android 8 or newer.")
ACTIONS = {a.key: a for a in (TURN_OFF, REMOVE_FOR_USER)}
MIN_SDK_FOR_REMOVE = 26  # "Bring back" (install-existing) is reliable from Android 8.

SPACE_NOTE = (
    "This frees less space than you might expect. A preinstalled app's original copy lives "
    "in the phone's read-only system storage and stays there. Only the app's updates and "
    "data are freed, and only when you choose \"Remove for this user\".")

OPT_IN = Guidance(
    "Turn off preinstalled apps (optional)",
    "Some phones come with apps you can't uninstall in Settings. PhoneBridge can turn them "
    "off, or remove them for you, one app at a time. Everything it changes is saved in a "
    "restore list on this PC so you can bring each app back later.",
    ("Apps the phone needs (calls, messages, keyboard, home screen, Play Store, system "
     "parts) are never offered.",
     "Turning off the wrong app can make another app stop working. If that happens, use "
     "Restore below.",
     "A factory reset also brings every app back."))

CHANGED = Guidance("Done", "The apps you chose were changed. They're in the restore list "
                           "below if you change your mind.")
SOME_FAILED = Guidance(
    "Some apps weren't changed",
    "The phone refused to change some apps. That's normal for apps it protects. Nothing "
    "else was touched.")
RESTORED = Guidance("Apps brought back", "They're back on the phone as they came from the "
                                         "factory (without any data that was removed).")
WRONG_PHONE = Guidance(
    "That entry is for a different phone",
    "Plug in the phone it was made on (its serial number is in the restore list), then "
    "click Restore again.")
