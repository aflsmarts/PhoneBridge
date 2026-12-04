"""Append-only record of transfer progress, so an interrupted transfer can resume.

Each line is one JSON event: ``{"id": ..., "state": "pushing"|"done"|"skipped", ...}``.
Appending (never rewriting) means a crash or power cut can at worst lose the last line.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class JournalEntry:
    item_id: str
    state: str  # "pushing", "done" or "skipped"
    remote: str | None = None
    size: int | None = None
    reason: str | None = None


class Journal:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._entries: dict[str, JournalEntry] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        with self.path.open(encoding="utf-8") as handle:
            for line in handle:
                try:
                    data = json.loads(line)
                    entry = JournalEntry(
                        item_id=data["id"], state=data["state"], remote=data.get("remote"),
                        size=data.get("size"), reason=data.get("reason"),
                    )
                except (ValueError, KeyError, TypeError):
                    continue  # A torn last line after a crash is simply ignored.
                self._entries[entry.item_id] = entry

    def get(self, item_id: str) -> JournalEntry | None:
        return self._entries.get(item_id)

    def record(self, entry: JournalEntry) -> None:
        data = {"id": entry.item_id, "state": entry.state}
        for key in ("remote", "size", "reason"):
            value = getattr(entry, key)
            if value is not None:
                data[key] = value
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(data) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        self._entries[entry.item_id] = entry

    def in_flight_paths(self) -> set[str]:
        """Remote paths we started writing but never confirmed (our own partial files)."""
        return {e.remote for e in self._entries.values() if e.state == "pushing" and e.remote}

    def __len__(self) -> int:
        return len(self._entries)
