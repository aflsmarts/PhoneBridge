"""Writing HTML to a PDF with Qt's own PDF writer (no extra dependency)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QMarginsF
from PySide6.QtGui import QPageLayout, QPageSize, QPdfWriter, QTextDocument


def write_pdf(html: str, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    writer = QPdfWriter(str(path))
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setPageMargins(QMarginsF(18, 18, 18, 18), QPageLayout.Unit.Millimeter)
    writer.setTitle("Phone diagnostics report")
    writer.setCreator("PhoneBridge")
    document = QTextDocument()
    document.setHtml(html)
    document.print_(writer)
    del writer  # Finishes the file.
    if not path.is_file() or path.stat().st_size == 0:
        raise OSError(f"The PDF wasn't written to {path}")
    return path
