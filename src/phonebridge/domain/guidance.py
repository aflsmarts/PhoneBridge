"""Every message a user can see when something goes wrong.

Keep wording plain: what happened, then what to do, as numbered steps. No jargon, no
stack traces. Technical details go to the log file instead.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Guidance:
    """A friendly explanation with steps the user can follow."""

    title: str
    message: str
    steps: tuple[str, ...] = field(default_factory=tuple)
    link: str | None = None
    link_text: str | None = None

    def as_text(self) -> str:
        lines = [self.message]
        lines += [f"{i}. {step}" for i, step in enumerate(self.steps, start=1)]
        if self.link:
            lines.append(self.link)
        return "\n".join(lines)


class PhoneBridgeError(Exception):
    """An error that carries user-facing guidance."""

    def __init__(self, guidance: Guidance, detail: str | None = None):
        super().__init__(detail or guidance.title)
        self.guidance = guidance
        self.detail = detail


# --- iPhone -----------------------------------------------------------------------------

APPLE_DRIVER_MISSING = Guidance(
    title="Apple's iPhone driver isn't installed",
    message=(
        "Windows needs Apple's free device driver to talk to an iPhone. "
        "It comes with Apple's \"Apple Devices\" app or with iTunes."
    ),
    steps=(
        "Open the Microsoft Store and install \"Apple Devices\" (Windows 10 or 11). "
        "If it isn't offered, install \"iTunes\" instead.",
        "Open it once, then close it.",
        "Unplug the iPhone and plug it back in.",
        "Click \"Check again\" in PhoneBridge.",
    ),
    link="https://apps.microsoft.com/detail/9np83lwlpz9k",
    link_text="Get Apple Devices from the Microsoft Store",
)

APPLE_DRIVER_NOT_RUNNING = Guidance(
    title="Apple's iPhone service isn't running",
    message="Apple's device driver is installed, but its background service isn't responding.",
    steps=(
        "Restart your PC. This usually starts the service again.",
        "If that doesn't help, open the \"Apple Devices\" app (or iTunes) once.",
        "Click \"Check again\" in PhoneBridge.",
    ),
)

IPHONE_NOT_FOUND = Guidance(
    title="No iPhone found",
    message="PhoneBridge can't see an iPhone on any USB port.",
    steps=(
        "Plug the iPhone in with a cable that can carry data (some charging-only cables can't).",
        "Unlock the iPhone.",
        "Try a different USB port, ideally one directly on the PC rather than a hub.",
    ),
)

IPHONE_WAITING_FOR_TRUST = Guidance(
    title="Tap \"Trust\" on your iPhone",
    message="Your iPhone is asking whether to trust this computer.",
    steps=(
        "Unlock your iPhone.",
        "Tap \"Trust\" when asked \"Trust This Computer?\".",
        "Enter your iPhone passcode if asked.",
    ),
)

IPHONE_TRUST_DENIED = Guidance(
    title="The iPhone doesn't trust this computer",
    message="\"Don't Trust\" was tapped on the iPhone, so PhoneBridge can't read it.",
    steps=(
        "Unplug the iPhone.",
        "On the iPhone, open Settings > General > Transfer or Reset iPhone > Reset > "
        "Reset Location & Privacy. This only resets trust and privacy choices; "
        "it does not erase any data.",
        "Plug it back in and tap \"Trust\" this time.",
    ),
)

IPHONE_LOCKED = Guidance(
    title="Unlock your iPhone",
    message="The iPhone is locked with a passcode, so it can't be paired yet.",
    steps=("Unlock the iPhone and keep the screen on.", "Click \"Check again\"."),
)

# --- Android ----------------------------------------------------------------------------

ADB_MISSING = Guidance(
    title="Android tools are needed",
    message=(
        "To talk to an Android phone, PhoneBridge uses Google's free \"platform-tools\" (ADB). "
        "They're about 7 MB and come straight from Google."
    ),
    steps=("Click \"Download Android tools\" to get them.",),
)

ANDROID_NOT_FOUND = Guidance(
    title="No Android phone found",
    message=(
        "PhoneBridge can't see an Android phone. Usually this means USB debugging is off "
        "or the phone is only charging."
    ),
    steps=(
        "On the Android phone, open Settings > About phone and tap \"Build number\" "
        "7 times until it says you're a developer. On Samsung it's under "
        "Settings > About phone > Software information.",
        "Go back to Settings, open System > Developer options (on Samsung, Developer "
        "options is at the bottom of Settings) and turn on \"USB debugging\".",
        "Unplug and plug the phone back in. If a USB notification appears, choose "
        "\"File transfer\".",
        "If Windows still doesn't see it, install your phone maker's USB driver "
        "(for example Samsung's USB driver).",
    ),
)

ANDROID_UNAUTHORIZED = Guidance(
    title="Allow USB debugging on your Android phone",
    message="Your Android phone is asking whether to allow this computer.",
    steps=(
        "Unlock the Android phone.",
        "Tick \"Always allow from this computer\" and tap \"Allow\".",
        "If you don't see the prompt, unplug and plug the phone back in.",
    ),
)

ANDROID_OFFLINE = Guidance(
    title="The Android phone isn't responding",
    message="The phone is connected but not answering.",
    steps=(
        "Unplug the phone and plug it back in.",
        "If it keeps happening, turn USB debugging off and on again in Developer options.",
    ),
)

ANDROID_TOO_OLD = Guidance(
    title="This Android version is too old",
    message="PhoneBridge needs Android 5.0 or newer, the same as WhatsApp.",
)

LOW_ANDROID_STORAGE = Guidance(
    title="Not enough space on the Android phone",
    message="The Android phone doesn't have enough free space for what you selected.",
    steps=(
        "Untick some categories, or",
        "Free up space on the Android phone, then click \"Check again\".",
    ),
)

# --- Both phones ---------------------------------------------------------------------

MULTIPLE_IPHONES = Guidance(
    title="More than one iPhone is connected",
    message="Please leave only the iPhone you're moving from plugged in.",
)
MULTIPLE_ANDROIDS = Guidance(
    title="More than one Android phone is connected",
    message="Please leave only the Android phone you're moving to plugged in. (Moving from "
            "one Android phone to another? Choose \"Android to Android\" above.)",
)

NEW_ANDROID_NOT_FOUND = Guidance(
    title="Plug in the new phone too",
    message="PhoneBridge needs both Android phones plugged into this PC, each with USB "
            "debugging allowed.",
    steps=(
        "Plug the new phone in with a USB cable that carries data (not a charge-only one).",
        "Turn on USB debugging on it the same way as on the old phone, then tap Allow when "
        "the phone asks.",
    ),
)

TOO_MANY_ANDROIDS = Guidance(
    title="More than two Android phones are connected",
    message="Please leave only the old phone and the new phone plugged in.",
)

ANDROID_TO_ANDROID_OTHER_DATA = Guidance(
    title="Apps, messages and WhatsApp move with Google's and WhatsApp's own tools",
    message=(
        "Android keeps app data private to each app, so no PC program can copy it safely. "
        "These official ways keep everything working:"
    ),
    steps=(
        "Apps, texts, call history and settings: when you set up the new phone, choose "
        "\"Copy apps & data\" and connect it to the old phone (or restore your Google "
        "backup). Samsung phones can use Smart Switch.",
        "WhatsApp: on the old phone, open WhatsApp > Settings > Chats > Transfer chats, and "
        "follow the steps with both phones on the same Wi-Fi.",
        "Contacts, calendar and photos in your Google account appear once you sign in on "
        "the new phone. PhoneBridge copies what's saved only on the phone itself.",
    ),
)

# --- Backups ----------------------------------------------------------------------------

WRONG_BACKUP_PASSWORD = Guidance(
    title="That backup password didn't work",
    message=(
        "This is the password you chose when you turned on \"Encrypt local backup\", which is "
        "not necessarily your iPhone passcode or Apple Account password."
    ),
    steps=(
        "Check Caps Lock and try again.",
        "If you can't remember it, on the iPhone go to Settings > General > Transfer or "
        "Reset iPhone > Reset > Reset All Settings. This removes the backup password "
        "without erasing your data, but it does reset Wi-Fi passwords and wallpaper.",
    ),
)

NOT_ENOUGH_PC_SPACE = Guidance(
    title="Your PC may not have enough free space",
    message=(
        "The iPhone backup needs room on this PC. PhoneBridge estimates from how full the "
        "iPhone is, so the real backup is usually smaller."
    ),
    steps=(
        "Choose a folder on a drive with more free space (an external drive works), or",
        "Free up space on this PC, or",
        "Start anyway if you know the backup will be smaller.",
    ),
)

BACKUP_INTERRUPTED = Guidance(
    title="The backup was interrupted",
    message=(
        "The connection to the iPhone was lost. Nothing is lost: the next backup carries on "
        "from where this one stopped."
    ),
    steps=(
        "Check the cable is firmly plugged in and the iPhone is unlocked.",
        "Click \"Resume backup\".",
    ),
)

BACKUP_FAILED = Guidance(
    title="The backup didn't finish",
    message="The iPhone stopped the backup. Details are in the log file.",
    steps=(
        "Unlock the iPhone and keep it unlocked during the backup. It may ask for its passcode.",
        "Make sure the iPhone isn't also backing up to iCloud right now.",
        "Click \"Resume backup\". If it keeps failing, restart the iPhone and try again.",
    ),
)

BACKUP_PASSWORD_NEEDED = Guidance(
    title="Enter your backup password",
    message=(
        "Your iPhone encrypts its backups. PhoneBridge needs the backup password to read "
        "this one. It's used only while PhoneBridge is open and is never saved."
    ),
)

NOT_A_BACKUP = Guidance(
    title="That folder isn't an iPhone backup",
    message=(
        "Choose the folder that contains Manifest.db and Manifest.plist. iTunes and Apple "
        "Devices keep backups in %APPDATA%\\Apple Computer\\MobileSync\\Backup or "
        "%USERPROFILE%\\Apple\\MobileSync\\Backup."
    ),
)

TRANSFER_INTERRUPTED = Guidance(
    title="The Android phone was disconnected",
    message=(
        "Everything copied so far is safe on the phone. When you resume, PhoneBridge carries "
        "on from where it stopped and doesn't copy anything twice."
    ),
    steps=(
        "Plug the Android phone back in and unlock it.",
        "If it asks to allow USB debugging again, tap \"Allow\".",
        "Click \"Resume\".",
    ),
)

TRANSFER_STORAGE_FULL = Guidance(
    title="The Android phone is full",
    message="The phone ran out of space part-way through. Everything copied so far is safe.",
    steps=(
        "Free up space on the Android phone.",
        "Click \"Resume\" to copy the rest.",
    ),
)

CONTACTS_IMPORT = Guidance(
    title="One last step for contacts, on the Android phone",
    message=(
        "Android asks you to confirm before adding contacts. PhoneBridge has opened the "
        "import screen on the phone."
    ),
    steps=(
        "On the Android phone, choose where to save the contacts (usually your Google "
        "account, so they're backed up) and tap \"Import\" or \"OK\".",
        "If nothing opened: open the Contacts app, go to Settings (or Fix & manage) > "
        "Import from file, and pick the contacts file (.vcf) in Download > PhoneBridge.",
    ),
)

CONTACTS_IMPORT_MANUAL = Guidance(
    title="One last step for contacts, on the Android phone",
    message=(
        "Your contacts are saved on the Android phone as a contacts file (.vcf) in "
        "Download > PhoneBridge. Android needs you to import them yourself."
    ),
    steps=(
        "Open the Contacts app on the Android phone.",
        "Go to Settings (on some phones: Fix & manage, or Manage contacts) > Import > "
        "\".vcf file\".",
        "Pick the contacts file in Download > PhoneBridge, choose your Google account "
        "so they're backed up, and tap \"Import\".",
    ),
)

TRANSFER_FAILED = Guidance(
    title="Copying stopped unexpectedly",
    message=(
        "Something went wrong that PhoneBridge didn't expect. Everything copied so far is "
        "safe on the phone. Details are in the log file."
    ),
    steps=(
        "Check that both phones are still plugged in and the Android phone is unlocked.",
        "Click \"Resume\". Files that are already copied aren't copied again.",
    ),
)

WHATSAPP_MOVE_FIRST = Guidance(
    title="Want your WhatsApp chats in WhatsApp on the Android phone?",
    message=(
        "WhatsApp's own move needs a freshly set-up Android phone, so do it before copying "
        "anything else. PhoneBridge's WhatsApp option below is a readable archive: a copy "
        "you can read on the phone, not chats inside WhatsApp."
    ),
)


def _shown(folder: str) -> str:
    return folder.replace("/sdcard/", "", 1).replace("/", " > ")


def whatsapp_archive_ready(folder: str) -> Guidance:
    """Shown after the WhatsApp archive has been copied."""
    return Guidance(
        title="Your WhatsApp archive is on the Android phone",
        message=f"It's in {_shown(folder)}.",
        steps=(
            "On the Android phone, open the Files app and go to that folder.",
            "Tap index.html and open it with Chrome or another browser to read your chats.",
            "If photos don't open from a chat, open them from the media folder next to it.",
        ),
    )


def messages_archive_ready(folder: str) -> Guidance:
    """Shown after the texts and iMessages archive has been copied."""
    return Guidance(
        title="Your texts and iMessages are on the Android phone, as an archive",
        message=(f"It's in {_shown(folder)}. Android's Messages app can't take messages from "
                 "an iPhone, so they're kept as pages you can read and search."),
        steps=(
            "On the Android phone, open the Files app and go to that folder.",
            "Tap index.html and open it with Chrome or another browser.",
            "Before you put your SIM in the Android phone, turn off iMessage on the iPhone "
            "(Settings > Messages), so texts from iPhone users reach you.",
        ),
    )


def calendar_import(pc_copy: str | None) -> Guidance:
    """The .ics is on the phone; Android asks before adding events, so the user imports it."""
    steps = [
        "Click \"Open on the phone\", then choose your phone's calendar app. Samsung "
        "Calendar and most others ask which account to add the events to; pick your Google "
        "account so they're backed up.",
        "If nothing opens, open the Files app, go to Download > PhoneBridge and tap "
        "\"iPhone calendar.ics\".",
    ]
    if pc_copy:
        steps.append("Google Calendar's phone app can't import a file. On this PC, open "
                     "calendar.google.com > Settings > Import & export, and pick the copy "
                     f"saved at {pc_copy}.")
    return Guidance(
        title="One last step for your calendar",
        message="Your iPhone's events are on the Android phone as \"iPhone calendar.ics\".",
        steps=tuple(steps),
    )
