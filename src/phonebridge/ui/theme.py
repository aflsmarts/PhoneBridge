"""PhoneBridge design system: tokens and the Qt style sheet built from them.

All colours, sizes and fonts come from here. Widgets refer to semantic names through
Qt "class" properties (``widget.setProperty("class", "card")``), never to raw colours,
so light and dark themes stay consistent.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from enum import Enum


class Tone(Enum):
    """Semantic status tones used by pills, banners and icons."""

    SUCCESS = "success"
    WARNING = "warning"
    DANGER = "danger"
    INFO = "info"
    NEUTRAL = "neutral"


@dataclass(frozen=True)
class Palette:
    bg: str  # Window background
    surface: str  # Cards
    surface_alt: str  # Sidebar, subtle fills
    border: str
    text: str
    text_muted: str
    text_subtle: str
    accent: str
    accent_hover: str
    accent_pressed: str
    accent_text: str  # Text on accent
    focus: str
    tones: dict[Tone, tuple[str, str]]  # tone -> (foreground, soft background)


LIGHT = Palette(
    bg="#F6F7F9",
    surface="#FFFFFF",
    surface_alt="#EEF0F4",
    border="#DDE1E7",
    text="#14161A",
    text_muted="#4A5260",
    text_subtle="#7A8291",
    accent="#2557D6",
    accent_hover="#1E4BBD",
    accent_pressed="#193F9E",
    accent_text="#FFFFFF",
    focus="#8DB0FF",
    tones={
        Tone.SUCCESS: ("#137A3F", "#E3F4EA"),
        Tone.WARNING: ("#8A5A00", "#FFF2D6"),
        Tone.DANGER: ("#B42318", "#FDE8E6"),
        Tone.INFO: ("#2557D6", "#E6EDFD"),
        Tone.NEUTRAL: ("#4A5260", "#EEF0F4"),
    },
)

DARK = Palette(
    bg="#111318",
    surface="#1A1D24",
    surface_alt="#151820",
    border="#2C313B",
    text="#ECEEF2",
    text_muted="#B3B9C5",
    text_subtle="#858C99",
    accent="#5B8CFF",
    accent_hover="#7AA2FF",
    accent_pressed="#4A78E6",
    accent_text="#0B0D12",
    focus="#3A5BB0",
    tones={
        Tone.SUCCESS: ("#5FD08F", "#173325"),
        Tone.WARNING: ("#F2C063", "#3A2E12"),
        Tone.DANGER: ("#FF8A80", "#3D1C1A"),
        Tone.INFO: ("#8FB0FF", "#1C2744"),
        Tone.NEUTRAL: ("#B3B9C5", "#232731"),
    },
)

# Spacing scale (px). Use these instead of ad-hoc numbers.
SPACE_1, SPACE_2, SPACE_3, SPACE_4, SPACE_5, SPACE_6, SPACE_8 = 4, 8, 12, 16, 20, 24, 32
RADIUS_SM, RADIUS_MD, RADIUS_LG = 6, 10, 14


def font_family() -> str:
    if sys.platform == "win32":
        return '"Segoe UI Variable Text", "Segoe UI", sans-serif'
    if sys.platform == "darwin":
        return '".AppleSystemUIFont", "Helvetica Neue", sans-serif'
    return '"Inter", "Noto Sans", "DejaVu Sans", sans-serif'


def _check_icon(colour: str) -> str:
    """A tick for checked boxes, written once per colour (QSS needs a file path)."""
    import tempfile
    from pathlib import Path

    folder = Path(tempfile.gettempdir()) / "phonebridge-ui"
    path = folder / f"check-{colour.lstrip('#')}.svg"
    if not path.exists():
        folder.mkdir(parents=True, exist_ok=True)
        path.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 18 18">'
            f'<path d="M4.5 9.5l3 3 6-7" fill="none" stroke="{colour}" stroke-width="2.2" '
            'stroke-linecap="round" stroke-linejoin="round"/></svg>',
            encoding="utf-8",
        )
    return path.as_posix()


def build_stylesheet(p: Palette) -> str:
    _CHECK_ICON = _check_icon(p.accent_text)  # noqa: N806 - reads like a constant in the QSS
    tone_rules = []
    for tone, (fg, soft) in p.tones.items():
        tone_rules.append(
            f"""
QLabel[class="pill"][tone="{tone.value}"] {{ color: {fg}; background: {soft}; border: 1px solid {soft}; }}
QFrame[class="banner"][tone="{tone.value}"] {{ background: {soft}; border: 1px solid {soft}; }}
QFrame[class="banner"][tone="{tone.value}"] QLabel[class="banner-title"] {{ color: {fg}; }}
QLabel[class="tile-number"][tone="{tone.value}"] {{ color: {fg}; }}
"""
        )
    return f"""
* {{ font-family: {font_family()}; }}
QWidget {{ color: {p.text}; font-size: 14px; }}
QMainWindow, QWidget#Root, QScrollArea#ScreenScroll, QWidget#ScreenBody {{ background: {p.bg}; }}

/* Sidebar */
QFrame#Sidebar {{ background: {p.surface_alt}; border-right: 1px solid {p.border}; }}
QLabel#Brand {{ font-size: 18px; font-weight: 700; }}
QLabel#BrandTagline {{ color: {p.text_subtle}; font-size: 12px; }}
QLabel[class="step"] {{ color: {p.text_subtle}; padding: 8px 12px; border-radius: {RADIUS_SM}px; }}
QLabel[class="step"][state="active"] {{ color: {p.text}; background: {p.surface};
    font-weight: 600; border: 1px solid {p.border}; }}
QLabel[class="step"][state="done"] {{ color: {p.text_muted}; }}
QPushButton[class="nav"] {{ text-align: left; padding: 8px 12px; border: none;
    border-radius: {RADIUS_SM}px; background: transparent; color: {p.text_muted}; font-weight: 600; }}
QPushButton[class="nav"]:hover {{ background: {p.surface}; }}
QPushButton[class="nav"]:checked {{ background: {p.accent}; color: {p.accent_text}; }}
QLabel[class="section-label"] {{ color: {p.text_subtle}; font-size: 11px; font-weight: 600;
    letter-spacing: 1px; padding: 0 12px; }}

/* Typography */
QLabel[class="h1"] {{ font-size: 26px; font-weight: 700; }}
QLabel[class="h2"] {{ font-size: 17px; font-weight: 600; }}
QLabel[class="body-strong"] {{ font-weight: 600; }}
QLabel[class="body-muted"] {{ color: {p.text_muted}; }}
QLabel[class="caption"] {{ color: {p.text_subtle}; font-size: 12px; }}
QLabel[class="overline"] {{ color: {p.text_subtle}; font-size: 11px; font-weight: 600;
    letter-spacing: 1px; }}

/* Cards */
QFrame[class="card"] {{ background: {p.surface}; border: 1px solid {p.border};
    border-radius: {RADIUS_LG}px; }}
QFrame[class="divider"] {{ background: {p.border}; max-height: 1px; min-height: 1px; border: none; }}

/* Detail rows inside device cards */
QLabel[class="key"] {{ color: {p.text_subtle}; }}
QLabel[class="value"] {{ color: {p.text}; font-weight: 500; }}

/* Status pills */
QLabel[class="pill"] {{ border-radius: 11px; padding: 3px 10px; font-size: 12px; font-weight: 600; }}

/* Banners (guidance) */
QFrame[class="banner"] {{ border-radius: {RADIUS_MD}px; }}
QLabel[class="banner-title"] {{ font-weight: 600; }}
QLabel[class="banner-step"] {{ color: {p.text_muted}; }}

/* Buttons */
QPushButton {{ border-radius: {RADIUS_SM + 2}px; padding: 9px 18px; font-weight: 600;
    background: {p.surface}; border: 1px solid {p.border}; }}
QPushButton:hover {{ background: {p.surface_alt}; }}
QPushButton:focus {{ outline: none; border: 2px solid {p.focus}; }}
QPushButton:disabled {{ color: {p.text_subtle}; }}
QPushButton[class="primary"] {{ background: {p.accent}; color: {p.accent_text}; border: none; }}
QPushButton[class="primary"]:hover {{ background: {p.accent_hover}; }}
QPushButton[class="primary"]:pressed {{ background: {p.accent_pressed}; }}
QPushButton[class="primary"]:disabled {{ background: {p.border}; color: {p.text_subtle}; }}
QPushButton[class="link"] {{ background: transparent; border: none; color: {p.accent};
    padding: 4px 0px; margin: 0px; min-width: 0px; text-align: left; }}
QPushButton[class="link"]:hover {{ text-decoration: underline; }}
QPushButton[class="link"]:disabled {{ color: {p.text_subtle}; }}
QPushButton[class="segment"] {{ border-radius: 16px; padding: 6px 16px; font-weight: 600;
    background: transparent; color: {p.text_muted}; border: 1px solid {p.border}; }}
QPushButton[class="segment"]:hover {{ background: {p.surface_alt}; }}
QPushButton[class="segment"]:checked {{ background: {p.accent}; color: {p.accent_text};
    border: 1px solid {p.accent}; }}

/* Scroll bars */
QScrollBar:vertical {{ background: transparent; width: 12px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {p.border}; border-radius: 4px; min-height: 32px; }}
QScrollBar::handle:vertical:hover {{ background: {p.text_subtle}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}

/* Footer */
QFrame#Footer {{ background: {p.surface}; border-top: 1px solid {p.border}; }}

QProgressBar {{ background: {p.surface_alt}; border: none; border-radius: 4px; height: 8px;
    text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {p.accent}; border-radius: 4px; }}
QLineEdit {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: {RADIUS_SM}px;
    padding: 8px 10px; selection-background-color: {p.accent}; }}
QLineEdit:focus {{ border: 2px solid {p.focus}; padding: 7px 9px; }}
QDialog {{ background: {p.bg}; }}
QLabel[class="row-title"] {{ font-weight: 600; }}
QLabel[class="row-unavailable"] {{ color: {p.text_subtle}; font-weight: 600; }}

/* Choices */
QCheckBox {{ spacing: 10px; }}
QCheckBox:disabled {{ color: {p.text_subtle}; }}
QCheckBox::indicator {{ width: 18px; height: 18px; border-radius: 5px;
    border: 1.5px solid {p.text_subtle}; background: {p.surface}; }}
QCheckBox::indicator:hover {{ border-color: {p.accent}; }}
QCheckBox::indicator:checked {{ background: {p.accent}; border-color: {p.accent};
    image: url("{_CHECK_ICON}"); }}
QCheckBox::indicator:disabled {{ background: {p.surface_alt}; border-color: {p.border}; }}
QCheckBox[class="row-check"] {{ font-weight: 600; }}
QDateEdit {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: {RADIUS_SM}px;
    padding: 6px 8px; min-width: 120px; }}
QDateEdit:disabled {{ color: {p.text_subtle}; background: {p.surface_alt}; }}
QDateEdit:focus {{ border: 2px solid {p.focus}; padding: 5px 7px; }}
QDateEdit::drop-down {{ border: none; width: 20px; }}

/* Result tiles */
QFrame[class="tile"] {{ background: {p.surface}; border: 1px solid {p.border};
    border-radius: {RADIUS_LG}px; }}
QLabel[class="tile-number"] {{ font-size: 28px; font-weight: 700; }}
QLabel[class="tile-label"] {{ color: {p.text_muted}; }}
QToolTip {{ background: {p.surface}; color: {p.text}; border: 1px solid {p.border}; padding: 6px; }}
{''.join(tone_rules)}
"""


# --- Applying the theme -----------------------------------------------------------------

_current: Palette = LIGHT  # noqa: PLW0603


def current() -> Palette:
    """The palette in use right now (for widgets that paint themselves)."""
    return _current


def apply(app, force: str | None = None) -> Palette:
    """Apply the theme to a QApplication, following the system light/dark setting.

    ``force`` may be "light" or "dark" (used by tests and screenshots). When following the
    system, the theme switches live if the user changes Windows' colour mode.
    """
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QWidget

    def choose() -> Palette:
        if force:
            return DARK if force == "dark" else LIGHT
        scheme = app.styleHints().colorScheme()
        return DARK if scheme == Qt.ColorScheme.Dark else LIGHT

    def refresh(*_args) -> None:
        global _current
        _current = choose()
        app.setStyleSheet(build_stylesheet(_current))
        for widget in app.allWidgets():
            if isinstance(widget, QWidget):
                widget.update()

    app.setStyle("Fusion")  # Consistent base across Windows versions; QSS does the rest.
    refresh()
    if not force:
        app.styleHints().colorSchemeChanged.connect(refresh)
    return _current
