"""A saved, human-readable record of what was copied, skipped and why anything failed."""

from __future__ import annotations

import html
from datetime import datetime
from pathlib import Path

from phonebridge.backup.categories import SPEC_BY_CATEGORY, format_size
from phonebridge.transfer.models import ItemStatus, TransferReport

_STATUS_TEXT = {ItemStatus.COPIED: "Copied", ItemStatus.SKIPPED: "Skipped",
                ItemStatus.FAILED: "Failed"}


def write_html_report(report: TransferReport, folder: Path, device_from: str, device_to: str,
                      now: datetime | None = None) -> Path:
    now = now or datetime.now()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"PhoneBridge report {now:%Y-%m-%d %H%M%S}.html"
    rows = []
    for result in sorted(report.results, key=lambda r: (r.status is not ItemStatus.FAILED,
                                                       r.status.value, r.label)):
        rows.append(
            "<tr class='{cls}'><td>{status}</td><td>{cat}</td><td>{label}</td><td>{dest}</td>"
            "<td>{reason}</td></tr>".format(
                cls=result.status.value,
                status=_STATUS_TEXT[result.status],
                cat=html.escape(SPEC_BY_CATEGORY[result.category].title),
                label=html.escape(result.label),
                dest=html.escape(result.dest_path or ""),
                reason=html.escape(result.reason),
            )
        )
    state = ("Finished" if report.complete else
             "Stopped by you" if report.cancelled else "Interrupted")
    body = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>PhoneBridge transfer report</title>
<style>
body{{font-family:Segoe UI,system-ui,sans-serif;margin:32px;color:#14161a;background:#f6f7f9}}
h1{{margin:0 0 4px}} .muted{{color:#4a5260}}
.tiles{{display:flex;gap:12px;margin:20px 0}}
.tile{{background:#fff;border:1px solid #dde1e7;border-radius:12px;padding:12px 18px}}
.tile b{{display:block;font-size:24px}}
table{{border-collapse:collapse;width:100%;background:#fff;border:1px solid #dde1e7}}
th,td{{text-align:left;padding:6px 10px;border-bottom:1px solid #eef0f4;font-size:13px}}
tr.failed td:first-child{{color:#b42318;font-weight:600}}
tr.copied td:first-child{{color:#137a3f}}
</style></head><body>
<h1>PhoneBridge transfer report</h1>
<div class="muted">{html.escape(device_from)} &rarr; {html.escape(device_to)} &middot;
{now:%d %B %Y, %H:%M} &middot; {state}</div>
<div class="tiles">
<div class="tile"><b>{len(report.copied):,}</b>copied ({format_size(report.bytes_copied)})</div>
<div class="tile"><b>{len(report.skipped):,}</b>skipped</div>
<div class="tile"><b>{len(report.failed):,}</b>failed</div></div>
<table><tr><th>Result</th><th>Category</th><th>Item</th><th>On the Android phone</th>
<th>Details</th></tr>{''.join(rows)}</table>
<p class="muted">Nothing was deleted from either phone.</p>
</body></html>"""
    path.write_text(body, encoding="utf-8")
    return path
