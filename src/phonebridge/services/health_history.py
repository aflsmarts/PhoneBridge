"""Version 2, item 7: battery and storage history. Snapshots are saved on the PC only, one
file per phone, so the toolkit can chart them over time. No Qt here.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from phonebridge.domain.device_info import DeviceInfo

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Snapshot:
    when: str  # ISO time
    battery_percent: int | None = None
    health_percent: int | None = None
    cycle_count: int | None = None
    temperature_c: float | None = None
    free_bytes: int | None = None
    total_bytes: int | None = None

    @property
    def time(self) -> datetime:
        return datetime.fromisoformat(self.when)


def snapshot_from(info: DeviceInfo, when: datetime | None = None) -> Snapshot:
    b, s = info.battery, info.storage
    return Snapshot((when or datetime.now()).isoformat(timespec="seconds"), b.level_percent,
                    b.health_percent, b.cycle_count, b.temperature_c, s.free_bytes,
                    s.total_bytes)


class HealthHistory:
    """JSON-lines files in ``folder``, named by a hash of the phone's ID (the file name
    doesn't show the serial number)."""

    MIN_GAP_SECONDS = 600  # Don't record more than one snapshot per phone every 10 minutes.

    def __init__(self, folder: Path):
        self.folder = folder

    def _path(self, kind: str, phone_id: str) -> Path:
        digest = hashlib.sha1(f"{kind}:{phone_id}".encode()).hexdigest()[:16]
        return self.folder / f"{kind}-{digest}.jsonl"

    def load(self, kind: str, phone_id: str) -> list[Snapshot]:
        path = self._path(kind, phone_id)
        if not path.is_file():
            return []
        out = []
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                out.append(Snapshot(**json.loads(line)))
            except (ValueError, TypeError):
                continue  # A damaged line is skipped, the rest still count.
        return sorted(out, key=lambda s: s.when)

    def record(self, info: DeviceInfo, when: datetime | None = None,
               force: bool = False) -> Snapshot | None:
        snap = snapshot_from(info, when)
        existing = self.load(info.kind, info.id)
        if existing and not force:
            gap = (snap.time - existing[-1].time).total_seconds()
            if 0 <= gap < self.MIN_GAP_SECONDS:
                return None
        self.folder.mkdir(parents=True, exist_ok=True)
        with self._path(info.kind, info.id).open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(asdict(snap)) + "\n")
        return snap
