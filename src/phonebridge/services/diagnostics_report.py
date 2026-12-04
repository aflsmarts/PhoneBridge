"""Version 2, item 6: the diagnostics report, for a repair shop or a buyer.

Builds the report as simple HTML (no Qt here); the UI turns it into a PDF with Qt's own PDF
writer, so there's no new dependency. The serial number and IMEI are left out unless the
user ticks the box, because they identify the phone.
"""

from __future__ import annotations

from datetime import datetime
from html import escape

from phonebridge import __version__
from phonebridge.backup.categories import format_size
from phonebridge.services.health_check import HealthReport

NOT_AVAILABLE = "Not available on this phone"


def _row(label: str, value: object) -> str:
    text = NOT_AVAILABLE if value in (None, "") else str(value)
    return f"<tr><th>{escape(label)}</th><td>{escape(text)}</td></tr>"


def build_report_html(report: HealthReport, include_ids: bool,
                      when: datetime | None = None) -> str:
    info, battery, storage = report.info, report.info.battery, report.info.storage
    when = when or datetime.now()
    rows = [
        _row("Phone", info.title),
        _row("Model", " ".join(p for p in (info.manufacturer, info.model) if p) or None),
        _row("Model number", info.model_number),
        _row("Software", f"{info.os_name} {info.os_version or ''}".strip()),
        _row("Build", info.build),
    ]
    if include_ids:
        rows.append(_row("Serial number", info.serial_number))
        rows.append(_row("IMEI", info.imei))
    storage_rows = [
        _row("Capacity", format_size(storage.total_bytes) if storage.total_bytes else None),
        _row("Free", format_size(storage.free_bytes) if storage.free_bytes is not None
             else None),
    ]
    battery_rows = [
        _row("Charge", f"{battery.level_percent}%" if battery.level_percent is not None
             else None),
        _row("Health (estimate)", f"{battery.health_percent}% of its original capacity"
             if battery.health_percent is not None else None),
        _row("Phone's own rating", battery.health_text),
        _row("Charge cycles", battery.cycle_count),
        _row("Temperature", f"{battery.temperature_c:.1f} °C"
             if battery.temperature_c is not None else None),
    ]
    issues = "".join(
        f"<li><b>{escape(i.title)}</b><br>{escape(i.detail)}</li>" for i in report.issues
    ) or "<li>No problems found.</li>"
    extra = []
    if report.big_folders:
        extra.append("Biggest folders: " + ", ".join(
            f"{f.name} ({format_size(f.bytes)})" for f in report.big_folders[:5]))
    if report.crashes:
        extra.append("Recent crashes and freezes: " + ", ".join(
            f"{c.package} ({c.count})" for c in report.crashes[:8]))
    if report.battery_use:
        extra.append("Battery use since the last full charge: " + ", ".join(
            f"{a.package} ({a.mah:g} mAh)" for a in report.battery_use[:5]))
    if report.crash_report_count is not None:
        extra.append(f"Crash reports on the iPhone: {report.crash_report_count}")
    notes = list(info.notes) + report.notes
    ids_line = ("Serial number and IMEI included at the owner's request." if include_ids else
                "Serial number and IMEI left out.")
    return f"""<html><head><meta charset="utf-8"><style>
body {{ font-family: 'Segoe UI', Arial, sans-serif; font-size: 10pt; color: #1b1f24; }}
h1 {{ font-size: 18pt; margin-bottom: 0; }}
h2 {{ font-size: 12pt; margin-top: 16pt; border-bottom: 1px solid #ccd; }}
table {{ border-collapse: collapse; }}
th {{ text-align: left; font-weight: normal; color: #555; padding: 2pt 16pt 2pt 0; }}
td {{ padding: 2pt 0; }}
.muted {{ color: #666; font-size: 9pt; }}
</style></head><body>
<h1>Phone diagnostics report</h1>
<p class="muted">{escape(when.strftime('%d %B %Y, %H:%M'))} · PhoneBridge {escape(__version__)}
 · {escape(ids_line)}</p>
<h2>Phone</h2><table>{''.join(rows)}</table>
<h2>Storage</h2><table>{''.join(storage_rows)}</table>
<h2>Battery</h2><table>{''.join(battery_rows)}</table>
<h2>Issues found</h2><ul>{issues}</ul>
{''.join(f'<p>{escape(x)}</p>' for x in extra)}
<h2>What this report can't show</h2>
<ul>{''.join(f'<li>{escape(n)}</li>' for n in notes) or '<li>Nothing to add.</li>'}
<li>Whether parts are genuine or have been replaced: there are no factory records to check
against over USB. Only what the phone itself reports is shown.</li></ul>
<p class="muted">Battery health is the phone's own estimate and can differ from what its
Settings show. This report was made on the owner's PC; nothing was uploaded.</p>
</body></html>"""
