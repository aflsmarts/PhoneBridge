"""Reusable, theme-aware building blocks. Screens compose these; they hold no app logic."""

from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from phonebridge.domain.guidance import Guidance
from phonebridge.ui import theme
from phonebridge.ui.theme import Tone

SPACE_CARD_H = theme.SPACE_6


def styled(widget: QWidget, cls: str, **props: str) -> QWidget:
    """Tag a widget with a design-system class (and optional properties) and re-polish it."""
    widget.setProperty("class", cls)
    for key, value in props.items():
        widget.setProperty(key, value)
    repolish(widget)
    return widget


def repolish(widget: QWidget) -> None:
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def label(text: str = "", cls: str | None = None, wrap: bool = False,
          rich: bool = False) -> QLabel:
    """A label. Plain text unless ``rich``: names from a backup (chats, folders, devices)
    are never interpreted as HTML."""
    lbl = QLabel(text)
    lbl.setTextFormat(Qt.TextFormat.RichText if rich else Qt.TextFormat.PlainText)
    if cls:
        styled(lbl, cls)
    lbl.setWordWrap(wrap)
    lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return lbl


def divider() -> QFrame:
    line = QFrame()
    styled(line, "divider")
    return line


def clear_layout(layout) -> None:
    """Remove and delete every widget in a layout (used when re-rendering lists)."""
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().deleteLater()
        elif item.layout():
            clear_layout(item.layout())


class Card(QFrame):
    """A titled surface. Add content to ``card.content``."""

    def __init__(self, title: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        styled(self, "card")
        self.content = QVBoxLayout(self)
        self.content.setContentsMargins(SPACE_CARD_H, theme.SPACE_5, SPACE_CARD_H, theme.SPACE_5)
        self.content.setSpacing(theme.SPACE_3)
        self.heading = label(title, "h2")
        self.heading.setVisible(bool(title))
        self.content.addWidget(self.heading)
        if title:
            self.setAccessibleName(title)


class StatTile(QFrame):
    """A big number with a caption, e.g. "128 / Copied"."""

    def __init__(self, caption: str, tone: Tone = Tone.NEUTRAL, parent: QWidget | None = None):
        super().__init__(parent)
        styled(self, "tile")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_5, theme.SPACE_4, theme.SPACE_5, theme.SPACE_4)
        layout.setSpacing(2)
        self.number = label("0", "tile-number")
        self.number.setProperty("tone", tone.value)
        self.caption = label(caption, "tile-label")
        layout.addWidget(self.number)
        layout.addWidget(self.caption)

    def set_value(self, value: int, tone: Tone | None = None) -> None:
        self.number.setText(f"{value:,}")
        if tone is not None:
            self.number.setProperty("tone", tone.value)
            repolish(self.number)
        self.setAccessibleName(f"{self.caption.text()}: {value:,}")


class StatusPill(QLabel):
    def __init__(self, text: str = "", tone: Tone = Tone.NEUTRAL):
        super().__init__(text)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        styled(self, "pill", tone=tone.value)

    def set_status(self, text: str, tone: Tone) -> None:
        self.setText(text)
        self.setProperty("tone", tone.value)
        self.setAccessibleName(f"Status: {text}")
        repolish(self)


class PhoneGlyph(QWidget):
    """A simple drawn phone outline. ``kind`` is "iphone" or "android"."""

    def __init__(self, kind: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.kind = kind
        self.tone = Tone.NEUTRAL
        self.setFixedSize(QSize(44, 64))

    def set_tone(self, tone: Tone) -> None:
        self.tone = tone
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt naming
        palette = theme.current()
        fg, soft = palette.tones[self.tone]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        body = QRectF(5, 2, 34, 60)
        painter.setPen(QPen(QColor(fg), 2))
        painter.setBrush(QColor(soft))
        painter.drawRoundedRect(body, 8, 8)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(fg))
        if self.kind == "iphone":
            painter.drawRoundedRect(QRectF(16, 7, 12, 4), 2, 2)  # Dynamic Island
        else:
            painter.drawEllipse(QRectF(20, 7, 4, 4))  # Punch-hole camera
        painter.drawRoundedRect(QRectF(16, 54, 12, 2), 1, 1)
        painter.end()


class GuidanceBanner(QFrame):
    """Shows a :class:`Guidance` as a titled banner with numbered steps."""

    action_clicked = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        styled(self, "banner", tone=Tone.WARNING.value)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(theme.SPACE_4, theme.SPACE_3, theme.SPACE_4, theme.SPACE_3)
        self._layout.setSpacing(theme.SPACE_1 + 2)
        self.title = label("", "banner-title", wrap=True)
        self.message = label("", "banner-step", wrap=True)
        self._steps = QVBoxLayout()
        self._steps.setSpacing(theme.SPACE_1)
        self.action = QPushButton()
        self.action.setVisible(False)
        self.action.clicked.connect(self.action_clicked)
        self._layout.addWidget(self.title)
        self._layout.addWidget(self.message)
        self._layout.addLayout(self._steps)
        self._layout.addWidget(self.action, alignment=Qt.AlignmentFlag.AlignLeft)
        self.setVisible(False)

    def show_guidance(
        self, guidance: Guidance | None, tone: Tone = Tone.WARNING, action: str | None = None
    ) -> None:
        if guidance is None:
            self.setVisible(False)
            return
        self.setProperty("tone", tone.value)
        repolish(self)
        self.title.setText(guidance.title)
        self.message.setText(guidance.message)
        self.message.setVisible(bool(guidance.message))
        while self._steps.count():
            item = self._steps.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for number, step in enumerate(guidance.steps, start=1):
            self._steps.addWidget(label(f"{number}.  {step}", "banner-step", wrap=True))
        if guidance.link:
            accent = theme.current().accent
            link = label(
                f'<a style="color:{accent}; text-decoration:none" href="{guidance.link}">'
                f"{guidance.link_text or 'Open link'} ↗</a>",
                "banner-step", rich=True,
            )
            link.setOpenExternalLinks(True)
            link.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
            self._steps.addWidget(link)
        self.action.setVisible(action is not None)
        if action:
            self.action.setText(action)
            self.action.setAccessibleDescription(guidance.title)
        # Screen readers announce the banner as one unit: its title, then the steps.
        self.setAccessibleName(guidance.title)
        self.setAccessibleDescription(guidance.as_text())
        self.setVisible(True)


class DeviceCard(QFrame):
    """One phone: glyph, role ("Moving from"), name, status pill, details and guidance."""

    action_clicked = Signal()

    def __init__(self, kind: str, role: str, parent: QWidget | None = None):
        super().__init__(parent)
        styled(self, "card")
        self.setMinimumWidth(320)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(theme.SPACE_6, theme.SPACE_6, theme.SPACE_6, theme.SPACE_6)
        outer.setSpacing(theme.SPACE_4)

        header = QHBoxLayout()
        header.setSpacing(theme.SPACE_4)
        self.glyph = PhoneGlyph(kind)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        titles.addWidget(label(role.upper(), "overline"))
        self.title = label("Looking for your phone…", "h2", wrap=True)
        self.title.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        titles.addWidget(self.title)
        titles.addSpacing(theme.SPACE_1)
        self.pill = StatusPill("Searching", Tone.NEUTRAL)
        titles.addWidget(self.pill, alignment=Qt.AlignmentFlag.AlignLeft)
        titles.addStretch(1)
        header.addWidget(self.glyph, 0, Qt.AlignmentFlag.AlignTop)
        header.addLayout(titles, 1)
        outer.addLayout(header)

        outer.addWidget(divider())
        self._grid = QGridLayout()
        self._grid.setHorizontalSpacing(theme.SPACE_4)
        self._grid.setVerticalSpacing(theme.SPACE_2)
        self._grid.setColumnStretch(1, 1)
        outer.addLayout(self._grid)

        self.banner = GuidanceBanner()
        self.banner.action_clicked.connect(self.action_clicked)
        outer.addWidget(self.banner)

    def set_state(
        self,
        title: str,
        status: str,
        tone: Tone,
        details: list[tuple[str, str]],
        guidance: Guidance | None = None,
        guidance_tone: Tone = Tone.WARNING,
        action: str | None = None,
    ) -> None:
        self.title.setText(title)
        self.pill.set_status(status, tone)
        self.glyph.set_tone(tone)
        while self._grid.count():
            item = self._grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for row, (key, value) in enumerate(details):
            self._grid.addWidget(label(key, "key"), row, 0)
            self._grid.addWidget(label(value, "value", wrap=True), row, 1)
        self.banner.show_guidance(guidance, guidance_tone, action)
        self.setAccessibleDescription(f"{title}. {status}.")


MODE_MOVE = "move"
MODE_TOOLKIT = "toolkit"


class StepSidebar(QFrame):
    """The left-hand list of wizard steps, below a switch between moving and the toolkit."""

    mode_changed = Signal(str)  # MODE_MOVE or MODE_TOOLKIT

    def __init__(self, steps: list[str], parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setFixedWidth(232)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_5, theme.SPACE_6, theme.SPACE_5, theme.SPACE_5)
        layout.setSpacing(theme.SPACE_1)
        brand = QLabel("PhoneBridge")
        brand.setObjectName("Brand")
        tagline = QLabel("Move to a new phone, safely")
        tagline.setObjectName("BrandTagline")
        layout.addWidget(brand)
        layout.addWidget(tagline)
        layout.addSpacing(theme.SPACE_5)
        self.mode_buttons: dict[str, QPushButton] = {}
        group = QButtonGroup(self)
        for mode, text in ((MODE_MOVE, "Move to a new phone"), (MODE_TOOLKIT, "Phone toolkit")):
            button = QPushButton(text)
            button.setCheckable(True)
            styled(button, "nav")
            button.clicked.connect(lambda _c=False, m=mode: self.set_mode(m, emit=True))
            group.addButton(button)
            self.mode_buttons[mode] = button
            layout.addWidget(button)
        self.mode_buttons[MODE_MOVE].setChecked(True)
        self.mode = MODE_MOVE
        layout.addSpacing(theme.SPACE_4)
        self.steps_label = label("STEPS", "section-label")
        layout.addWidget(self.steps_label)
        self._labels: list[QLabel] = []
        for number, name in enumerate(steps, start=1):
            step = QLabel(f"{number}   {name}")
            styled(step, "step", state="todo")
            layout.addWidget(step)
            self._labels.append(step)
        layout.addStretch(1)
        self.footer = label("Nothing is ever deleted from either phone.", "caption", wrap=True)
        layout.addWidget(self.footer)
        self.set_current(0)

    def set_step_name(self, index: int, name: str) -> None:
        step = self._labels[index]
        step.setText(f"{step.text().split('   ', 1)[0]}   {name}")

    def set_step_count(self, count: int) -> None:
        """Show only the first ``count`` steps (iPhone to iPhone has fewer)."""
        self._step_count = count
        for i, step in enumerate(self._labels):
            step.setVisible(i < count and self.mode == MODE_MOVE)

    def set_mode(self, mode: str, emit: bool = False) -> None:
        """The steps only make sense while moving; the toolkit has its own tabs."""
        self.mode = mode
        self.mode_buttons[mode].setChecked(True)
        self.steps_label.setVisible(mode == MODE_MOVE)
        self.set_step_count(getattr(self, "_step_count", len(self._labels)))
        if emit:
            self.mode_changed.emit(mode)

    def set_current(self, index: int) -> None:
        for i, step in enumerate(self._labels):
            state = "done" if i < index else "active" if i == index else "todo"
            prefix = "✓" if state == "done" else str(i + 1)
            step.setText(f"{prefix}   {step.text().split('   ', 1)[1]}")
            step.setProperty("state", state)
            repolish(step)
