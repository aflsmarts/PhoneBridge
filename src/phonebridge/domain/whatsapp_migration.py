"""Guidance for WhatsApp's official "Move chats to Android" (no Qt, no devices).

PhoneBridge never writes WhatsApp's database and never touches its encryption. Moving
chats into the WhatsApp app is done by WhatsApp itself, during the Android phone's first
setup. This module only works out whether that's possible here and explains the steps.

What WhatsApp requires (from its help centre):
* Android 12 or newer, or a Samsung phone using Smart Switch.
* The Android phone must be new or factory reset: the move happens during setup.
* The same phone number on the new phone.
* A cable that connects the two phones (USB-C to Lightning, or USB-C to USB-C for
  iPhone 15 and newer), or Samsung Smart Switch.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from phonebridge.domain.devices import WHATSAPP_MIGRATION_MIN_SDK, AndroidInfo

HELP_LINK = "https://faq.whatsapp.com/"  # Search "Move chats from iPhone to Android" there.


class CheckState(Enum):
    OK = "ok"
    PROBLEM = "problem"
    CONFIRM = "confirm"  # Only the user can tell.


@dataclass(frozen=True)
class MigrationCheck:
    title: str
    state: CheckState
    detail: str


@dataclass(frozen=True)
class MigrationGuide:
    possible: bool | None  # None: depends on things only the user knows.
    headline: str
    checks: tuple[MigrationCheck, ...]
    warning: str
    steps: tuple[str, ...]
    samsung_note: str
    afterwards: str


WARNING = (
    "WhatsApp's move only works while the Android phone is being set up for the first time. "
    "If your Android phone is already set up, it has to be factory reset, which erases "
    "everything on it, including anything PhoneBridge has copied. So move WhatsApp first, "
    "then use PhoneBridge for everything else."
)

STEPS = (
    "On the iPhone, update WhatsApp from the App Store. Keep the iPhone unlocked.",
    "Start with the Android phone new or factory reset. Choose \"Copy apps & data\" when "
    "setup asks, and connect it to the iPhone with the cable.",
    "When Android shows a QR code, scan it with the iPhone's camera. WhatsApp opens on the "
    "iPhone: tap \"Start\" and wait while it gets your chats ready.",
    "Finish setting up the Android phone. Open WhatsApp, sign in with the same phone "
    "number, and tap \"Start\" when it offers to import your chats.",
    "When WhatsApp shows your chats, come back to PhoneBridge. Turn on USB debugging again "
    "(the reset turned it off) and move your photos, contacts and the rest.",
)

SAMSUNG_NOTE = (
    "Samsung phones: use Samsung Smart Switch during setup instead. Choose to copy from an "
    "iPhone with a cable, and scan the QR code with the iPhone when asked."
)

AFTERWARDS = (
    "Your chats stay on the iPhone too. WhatsApp moves your messages, photos and voice "
    "notes, but not call history, and not the names of contacts you never saved."
)


def migration_guide(android: AndroidInfo | None) -> MigrationGuide:
    checks: list[MigrationCheck] = []
    possible: bool | None = None
    sdk = android.sdk if android else None
    version = android.android_version if android else None
    if sdk is None:
        checks.append(MigrationCheck(
            "Android 12 or newer", CheckState.CONFIRM,
            "Plug in the Android phone so PhoneBridge can check its version."))
    elif sdk >= WHATSAPP_MIGRATION_MIN_SDK:
        checks.append(MigrationCheck("Android 12 or newer", CheckState.OK,
                                     f"Your phone has Android {version or sdk}."))
    else:
        possible = False
        checks.append(MigrationCheck(
            "Android 12 or newer", CheckState.PROBLEM,
            f"Your phone has Android {version or sdk}. WhatsApp's move needs Android 12 or "
            "newer (Samsung phones can use Smart Switch on older versions)."))
    checks.append(MigrationCheck(
        "Android phone new or factory reset", CheckState.CONFIRM,
        "The move happens during setup. Resetting erases everything on the Android phone."))
    checks.append(MigrationCheck(
        "Same phone number", CheckState.CONFIRM,
        "Use the same number on the new phone as on the iPhone."))
    checks.append(MigrationCheck(
        "A cable between the phones", CheckState.CONFIRM,
        "USB-C to Lightning, or USB-C to USB-C for iPhone 15 and newer."))

    if possible is False:
        headline = ("WhatsApp's own move isn't available for this phone. The readable "
                    "archive keeps a copy of every chat instead.")
    else:
        headline = ("To keep using your chats in WhatsApp, use WhatsApp's own move. "
                    "PhoneBridge can't do this part for you: only WhatsApp can.")
    return MigrationGuide(possible, headline, tuple(checks), WARNING, STEPS, SAMSUNG_NOTE,
                          AFTERWARDS)
