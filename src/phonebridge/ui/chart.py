"""A small single-series line chart for the health history (no QtCharts dependency).

One measure per chart (small multiples, never two y-axes). Thin 2px line in the accent
colour, 8px markers, a recessive grid, labels in text colours, and a hover tooltip on the
nearest point. The chart's title names the series, so there's no legend box.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from phonebridge.ui import theme


class LineChart(QWidget):
    def __init__(self, title: str, fmt: Callable[[float], str], parent: QWidget | None = None):
        super().__init__(parent)
        self.title = title
        self.fmt = fmt
        self.points: list[tuple[datetime, float]] = []
        self.setMinimumHeight(150)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)
        self.setAccessibleName(title)
        self._plotted: list[QPointF] = []

    def set_points(self, points: list[tuple[datetime, float]]) -> None:
        self.points = sorted(points)
        values = ", ".join(f"{t:%d %b}: {self.fmt(v)}" for t, v in self.points[-12:])
        self.setAccessibleDescription(f"{self.title}. {values or 'No data yet.'}")
        self.update()

    def _plot_rect(self) -> QRectF:
        return QRectF(56, 30, max(self.width() - 72, 10), max(self.height() - 58, 10))

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
        p = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        title_font = QFont(self.font())
        title_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(title_font)
        painter.setPen(QColor(p.text))
        painter.drawText(QRectF(0, 0, self.width(), 22), Qt.AlignmentFlag.AlignLeft, self.title)
        painter.setFont(self.font())
        rect = self._plot_rect()
        self._plotted = []
        if len(self.points) < 2:
            painter.setPen(QColor(p.text_muted))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter,
                             "Not enough snapshots yet. One is saved each time you look at "
                             "this phone (at most every 10 minutes)."
                             if not self.points else
                             f"One snapshot so far: {self.fmt(self.points[0][1])}")
            painter.end()
            return
        times = [t.timestamp() for t, _v in self.points]
        values = [v for _t, v in self.points]
        lo, hi = min(values), max(values)
        if hi - lo < 1e-9:
            lo, hi = lo - 1, hi + 1
        pad = (hi - lo) * 0.1
        lo, hi = lo - pad, hi + pad
        t0, t1 = times[0], times[-1] if times[-1] > times[0] else times[0] + 1

        def at(t: float, v: float) -> QPointF:
            return QPointF(rect.left() + (t - t0) / (t1 - t0) * rect.width(),
                           rect.bottom() - (v - lo) / (hi - lo) * rect.height())

        grid = QPen(QColor(p.border), 1)
        painter.setPen(grid)
        small = QFont(self.font())
        small.setPointSizeF(max(self.font().pointSizeF() - 1.5, 7))
        painter.setFont(small)
        for i in range(3):
            v = lo + (hi - lo) * i / 2
            y = at(t0, v).y()
            painter.setPen(grid)
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            painter.setPen(QColor(p.text_muted))
            painter.drawText(QRectF(0, y - 9, rect.left() - 8, 18),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                             self.fmt(v))
        painter.setPen(QColor(p.text_muted))
        first, last = self.points[0][0], self.points[-1][0]
        painter.drawText(QRectF(rect.left(), rect.bottom() + 6, 120, 18),
                         Qt.AlignmentFlag.AlignLeft, f"{first:%d %b %Y}")
        painter.drawText(QRectF(rect.right() - 120, rect.bottom() + 6, 120, 18),
                         Qt.AlignmentFlag.AlignRight, f"{last:%d %b %Y}")
        path = QPainterPath()
        for index, (t, v) in enumerate(zip(times, values, strict=True)):
            point = at(t, v)
            self._plotted.append(point)
            path.moveTo(point) if index == 0 else path.lineTo(point)
        accent = QColor(p.accent)
        painter.setPen(QPen(accent, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                            Qt.PenJoinStyle.RoundJoin))
        painter.drawPath(path)
        painter.setPen(QPen(QColor(p.surface), 2))  # Surface ring keeps markers distinct.
        painter.setBrush(accent)
        for point in self._plotted:
            painter.drawEllipse(point, 4, 4)
        painter.end()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt API
        if not self._plotted:
            return
        x = event.position().x()
        index = min(range(len(self._plotted)), key=lambda i: abs(self._plotted[i].x() - x))
        if abs(self._plotted[index].x() - x) > 24:
            QToolTip.hideText()
            return
        when, value = self.points[index]
        QToolTip.showText(event.globalPosition().toPoint(),
                          f"{when:%d %b %Y, %H:%M}\n{self.title}: {self.fmt(value)}", self)
