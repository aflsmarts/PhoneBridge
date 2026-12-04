"""Turns domain snapshots into exactly what the screen shows.

Pure Python (no Qt), so every wording and status decision is unit-tested.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from phonebridge.domain import guidance as messages
from phonebridge.domain.devices import AndroidInfo, AndroidStatus, IPhoneInfo, IPhoneStatus
from phonebridge.domain.guidance import Guidance
from phonebridge.services.device_monitor import DeviceSnapshot, Readiness
from phonebridge.ui.theme import Tone

ACTION_DOWNLOAD_ADB = "Download Android tools"


@dataclass(frozen=True)
class CardModel:
    title: str
    status: str
    tone: Tone
    details: list[tuple[str, str]] = field(default_factory=list)
    guidance: Guidance | None = None
    guidance_tone: Tone = Tone.WARNING
    action: str | None = None


@dataclass(frozen=True)
class ScreenModel:
    iphone: CardModel
    android: CardModel
    can_continue: bool
    footer: str


def _yes_no(value: bool | None, yes: str = "Yes", no: str = "No") -> str:
    return "Unknown" if value is None else yes if value else no


_IPHONE_STATUS = {
    IPhoneStatus.READY: ("Ready", Tone.SUCCESS, "Trusted"),
    IPhoneStatus.WAITING_FOR_TRUST: ("Waiting for Trust", Tone.WARNING, "Waiting for you to tap Trust"),
    IPhoneStatus.TRUST_DENIED: ("Not trusted", Tone.DANGER, "Not trusted"),
    IPhoneStatus.LOCKED: ("Locked", Tone.WARNING, "Unlock to continue"),
    IPhoneStatus.ERROR: ("Problem", Tone.DANGER, "Unknown"),
}

_ANDROID_STATUS = {
    AndroidStatus.READY: ("Ready", Tone.SUCCESS),
    AndroidStatus.UNAUTHORIZED: ("Allow on phone", Tone.WARNING),
    AndroidStatus.OFFLINE: ("Not responding", Tone.WARNING),
    AndroidStatus.TOO_OLD: ("Not supported", Tone.DANGER),
    AndroidStatus.ERROR: ("Problem", Tone.DANGER),
}


def iphone_card(snapshot: DeviceSnapshot) -> CardModel:
    problem = snapshot.iphone_problem
    phone: IPhoneInfo | None = snapshot.iphone
    if snapshot.iphone_result.problem is not None:  # Driver missing or not running.
        return CardModel(
            title="iPhone driver needed",
            status="Setup needed",
            tone=Tone.WARNING,
            guidance=problem,
            guidance_tone=Tone.WARNING,
        )
    if phone is None or len(snapshot.iphone_result.devices) > 1:
        return CardModel(
            title="No iPhone yet" if phone is None else "Several iPhones",
            status="Not connected" if phone is None else "Too many",
            tone=Tone.NEUTRAL if problem is messages.IPHONE_NOT_FOUND else Tone.WARNING,
            guidance=problem,
            guidance_tone=Tone.INFO if problem is messages.IPHONE_NOT_FOUND else Tone.WARNING,
        )
    status, tone, trust = _IPHONE_STATUS[phone.status]
    details = [("Model", phone.display_model)]
    details += [("iOS", phone.ios_version or "Unknown"), ("Trust", trust)]
    guidance = problem
    if phone.status is IPhoneStatus.ERROR:
        guidance = Guidance(
            "Couldn't read this iPhone",
            "Something unexpected happened. Details are in the log file.",
            ("Unplug the iPhone, unlock it, plug it back in and click \"Check again\".",),
        )
    return CardModel(
        title=phone.name or phone.display_model,
        status=status,
        tone=tone,
        details=details,
        guidance=guidance,
        guidance_tone=Tone.DANGER if tone is Tone.DANGER else Tone.WARNING,
    )


def _iphone_card(phone: IPhoneInfo, *, new: bool = False) -> CardModel:
    status, tone, trust = _IPHONE_STATUS[phone.status]
    details = [("Model", phone.display_model), ("iOS", phone.ios_version or "Unknown"),
               ("Trust", trust)]
    if new and phone.status is IPhoneStatus.READY:
        details.append(("Set up", {False: "Not yet (ready to receive)", True: "Already set up",
                                   None: "Unknown"}[phone.setup_done]))
    guidance = phone.guidance
    if new and phone.setup_done is True:
        guidance = messages.NEW_IPHONE_ALREADY_SET_UP
    if phone.status is IPhoneStatus.ERROR:
        guidance = Guidance(
            "Couldn't read this iPhone",
            "Something unexpected happened. Details are in the log file.",
            ("Unplug the iPhone, unlock it, plug it back in and click \"Check again\".",),
        )
    return CardModel(
        title=phone.name or phone.display_model,
        status=status,
        tone=tone,
        details=details,
        guidance=guidance,
        guidance_tone=Tone.DANGER if tone is Tone.DANGER else Tone.WARNING,
    )


def iphone_pair_model(snapshot: DeviceSnapshot, old_udid: str | None) -> ScreenModel:
    """iPhone to iPhone: the old iPhone on the left, the new one on the right."""
    result = snapshot.iphone_result
    if result.problem is not None:
        card = iphone_card(snapshot)
        return ScreenModel(card, card, False, "Apple's iPhone driver is needed first.")
    phones = result.devices
    if len(phones) > 2:
        card = CardModel("Too many iPhones", "Too many", Tone.WARNING,
                         guidance=messages.TOO_MANY_IPHONES)
        return ScreenModel(card, card, False, "Leave only the old and the new iPhone plugged in.")
    ready = snapshot.iphone_to_iphone_ready(old_udid)
    pair = snapshot.iphone_pair(old_udid)
    new_missing = CardModel("No new iPhone yet", "Not connected", Tone.NEUTRAL,
                            guidance=messages.NEW_IPHONE_NOT_FOUND, guidance_tone=Tone.INFO)
    if pair is None:
        if not phones:
            old = CardModel("No iPhone yet", "Not connected", Tone.NEUTRAL,
                            guidance=messages.IPHONE_NOT_FOUND, guidance_tone=Tone.INFO)
            return ScreenModel(old, new_missing, False, "Connect the old iPhone to continue.")
        if phones[0].is_fresh:  # Only the new iPhone so far.
            old = CardModel("No old iPhone yet", "Not connected", Tone.NEUTRAL,
                            guidance=messages.IPHONE_NOT_FOUND, guidance_tone=Tone.INFO)
            return ScreenModel(old, _iphone_card(phones[0], new=True), False,
                               "Plug in the old iPhone too.")
        footer = ("The old iPhone is ready. You can back it up now and plug in the new one "
                  "later." if ready else "Almost there: the iPhone needs attention.")
        return ScreenModel(_iphone_card(phones[0]), new_missing, ready, footer)
    footer = ("Both iPhones are here. Check which one is the old iPhone; use Swap if needed."
              if ready else "Almost there: the old iPhone needs attention.")
    return ScreenModel(_iphone_card(pair[0]), _iphone_card(pair[1], new=True), ready, footer)


def android_card(snapshot: DeviceSnapshot) -> CardModel:
    return _android_card(snapshot.android_problem, snapshot.android,
                         len(snapshot.android_result.devices) > 1)


def _android_card(problem: Guidance | None, phone: AndroidInfo | None,
                  too_many: bool = False, whatsapp_rows: bool = True) -> CardModel:
    if problem is messages.ADB_MISSING:
        return CardModel(
            title="Android tools needed",
            status="Setup needed",
            tone=Tone.INFO,
            guidance=problem,
            guidance_tone=Tone.INFO,
            action=ACTION_DOWNLOAD_ADB,
        )
    if phone is None or too_many:
        return CardModel(
            title="No Android phone yet" if phone is None else "Several Android phones",
            status="Not connected" if phone is None else "Too many",
            tone=Tone.NEUTRAL if phone is None else Tone.WARNING,
            guidance=problem,
            guidance_tone=Tone.INFO if phone is None else Tone.WARNING,
        )
    status, tone = _ANDROID_STATUS[phone.status]
    version = f"Android {phone.android_version}" if phone.android_version else "Unknown"
    details = [("Model", phone.display_model)]
    if phone.android_version:  # Unknown until the phone allows USB debugging.
        details.append(("Version", version))
    details.append(
        ("USB debugging", "On" if phone.status is AndroidStatus.READY else "Waiting for you to allow")
    )
    if phone.sdk is not None and whatsapp_rows:
        details.append(("WhatsApp", _yes_no(phone.supports_whatsapp, "Supported", "Not supported")))
        details.append((
            "WhatsApp move",
            _yes_no(phone.supports_whatsapp_migration, "Available", "Needs Android 12+"),
        ))
    guidance = problem
    if phone.status is AndroidStatus.ERROR:
        guidance = Guidance(
            "Couldn't read this phone",
            "Something unexpected happened. Details are in the log file.",
            ("Unplug the phone, plug it back in and click \"Check again\".",),
        )
    return CardModel(
        title=phone.display_model,
        status=status,
        tone=tone,
        details=details,
        guidance=guidance,
        guidance_tone=Tone.DANGER if tone is Tone.DANGER else Tone.WARNING,
    )


def android_pair_model(snapshot: DeviceSnapshot, old_serial: str | None) -> ScreenModel:
    """Android to Android: the old phone on the left, the new one on the right."""
    result = snapshot.android_result
    if result.problem is not None:
        card = _android_card(result.problem, None)
        return ScreenModel(card, card, False, "Android's tools are needed first.")
    phones = sorted(result.devices, key=lambda p: p.serial)
    if len(phones) > 2:
        card = CardModel("Too many phones", "Too many", Tone.WARNING,
                         guidance=messages.TOO_MANY_ANDROIDS)
        return ScreenModel(card, card, False, "Leave only the old and the new phone plugged in.")
    pair = snapshot.android_pair(old_serial)
    if pair is None:
        old = _android_card(None if phones else messages.ANDROID_NOT_FOUND,
                            phones[0] if phones else None, whatsapp_rows=False)
        new = CardModel("No new phone yet", "Not connected", Tone.NEUTRAL,
                        guidance=messages.NEW_ANDROID_NOT_FOUND if phones else None,
                        guidance_tone=Tone.INFO)
        footer = "Plug in the new phone too." if phones else "Connect both Android phones to continue."
        return ScreenModel(old, new, False, footer)
    old_card = _android_card(pair[0].guidance, pair[0], whatsapp_rows=False)
    new_card = _android_card(pair[1].guidance, pair[1], whatsapp_rows=False)
    ready = snapshot.android_to_android_ready(old_serial)
    footer = ("Both phones are ready. Check which one is the old phone; use Swap if needed."
              if ready else "Almost there: a phone needs attention.")
    return ScreenModel(old_card, new_card, ready, footer)


def screen_model(snapshot: DeviceSnapshot) -> ScreenModel:
    ready = snapshot.readiness is Readiness.READY
    if ready:
        footer = "Both phones are ready."
    elif snapshot.iphone_problem and snapshot.android_problem:
        footer = "Connect both phones to continue."
    elif snapshot.iphone_problem:
        footer = "Almost there: the iPhone needs attention."
    else:
        footer = "Almost there: the Android phone needs attention."
    return ScreenModel(iphone_card(snapshot), android_card(snapshot), ready, footer)
