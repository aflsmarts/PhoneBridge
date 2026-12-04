"""Version 2, item 6: contacts cleanup on a .vcf file on the PC (never on a phone).

Cards that share a phone number, an email address, or exactly the same full name are merged
into one card that keeps every distinct line of each (numbers, emails, addresses, notes and
any fields PhoneBridge doesn't know). The result is written to a *new* file next to the
original, which is never changed. No Qt here.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

SINGLE = {"N", "FN", "BDAY", "PHOTO", "VERSION", "BEGIN", "END", "REV", "UID", "PRODID"}


@dataclass
class Card:
    lines: list[str] = field(default_factory=list)  # Unfolded "NAME;PARAMS:VALUE" lines.

    def values(self, name: str) -> list[str]:
        out = []
        for line in self.lines:
            key, _, value = line.partition(":")
            if key.split(";", 1)[0].upper().split(".")[-1] == name:
                out.append(value)
        return out

    @property
    def full_name(self) -> str:
        names = self.values("FN")
        return names[0].strip() if names else ""


@dataclass
class CleanupResult:
    source: Path
    output: Path
    before: int
    after: int
    merged_groups: list[list[str]]  # Full names in each merged group.


def unfold(text: str) -> list[str]:
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]
        elif raw:
            lines.append(raw)
    return lines


def parse_vcf(text: str) -> list[Card]:
    cards, current = [], None
    for line in unfold(text):
        upper = line.upper()
        if upper.startswith("BEGIN:VCARD"):
            current = Card()
        elif upper.startswith("END:VCARD"):
            if current is not None:
                cards.append(current)
            current = None
        elif current is not None:
            current.lines.append(line)
    return cards


def _phone_key(value: str) -> str | None:
    digits = re.sub(r"\D", "", value)
    return digits[-9:] if len(digits) >= 7 else None  # Ignores country codes and spacing.


def _keys(card: Card) -> set[str]:
    keys = set()
    for value in card.values("TEL"):
        if (k := _phone_key(value)) is not None:
            keys.add("tel:" + k)
    for value in card.values("EMAIL"):
        if value.strip():
            keys.add("email:" + value.strip().lower())
    name = re.sub(r"\s+", " ", card.full_name).lower()
    if name:
        keys.add("name:" + name)
    return keys


def _merge(cards: list[Card]) -> Card:
    merged = Card()
    seen_single: set[str] = set()
    seen_lines: set[str] = set()
    seen_phones: set[str] = set()
    for card in cards:
        for line in card.lines:
            key = line.partition(":")[0].split(";", 1)[0].upper().split(".")[-1]
            if key in SINGLE:
                if key in seen_single:
                    continue
                seen_single.add(key)
            if key == "TEL":
                phone = _phone_key(line.partition(":")[2])
                if phone is not None and phone in seen_phones:
                    continue
                if phone is not None:
                    seen_phones.add(phone)
            normal = line.strip().lower()
            if normal in seen_lines:
                continue
            seen_lines.add(normal)
            merged.lines.append(line)
    return merged


def group_duplicates(cards: list[Card]) -> list[list[int]]:
    parent = list(range(len(cards)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    owner: dict[str, int] = {}
    for index, card in enumerate(cards):
        for key in _keys(card):
            if key in owner:
                parent[find(index)] = find(owner[key])
            else:
                owner[key] = index
    groups: dict[int, list[int]] = {}
    for index in range(len(cards)):
        groups.setdefault(find(index), []).append(index)
    return sorted(groups.values(), key=lambda g: g[0])


def _fold(line: str) -> str:
    data = line.encode("utf-8")
    if len(data) <= 75:
        return line
    out, current = [], b""
    for char in line:
        encoded = char.encode("utf-8")
        if len(current) + len(encoded) > (75 if not out else 74):
            out.append(current.decode("utf-8"))
            current = b""
        current += encoded
    out.append(current.decode("utf-8"))
    return "\r\n ".join(out)


def to_vcf(cards: list[Card]) -> str:
    out = []
    for card in cards:
        lines = ["BEGIN:VCARD"]
        if not card.values("VERSION"):
            lines.append("VERSION:3.0")
        lines += card.lines
        lines.append("END:VCARD")
        out.append("\r\n".join(_fold(x) for x in lines) + "\r\n")
    return "".join(out)


def clean_contacts(source: Path) -> CleanupResult:
    """Writes "<name> (cleaned).vcf" next to ``source`` and leaves ``source`` unchanged."""
    text = source.read_text(encoding="utf-8-sig", errors="replace")
    cards = parse_vcf(text)
    groups = group_duplicates(cards)
    merged = [_merge([cards[i] for i in g]) if len(g) > 1 else cards[g[0]] for g in groups]
    output = source.with_name(f"{source.stem} (cleaned).vcf")
    n = 2
    while output.exists():
        output = source.with_name(f"{source.stem} (cleaned {n}).vcf")
        n += 1
    output.write_text(to_vcf(merged), encoding="utf-8", newline="")
    named = [[cards[i].full_name or "(no name)" for i in g] for g in groups if len(g) > 1]
    log.info("Contacts cleanup: %d cards became %d", len(cards), len(merged))
    return CleanupResult(source, output, len(cards), len(merged), named)
