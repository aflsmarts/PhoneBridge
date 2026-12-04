"""The phone toolkit: one page with a tab per tool, for whichever phone is picked."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QPushButton, QTabWidget, QWidget

from phonebridge.domain.guidance import Guidance
from phonebridge.services.device_info_service import PhoneRef
from phonebridge.ui import theme
from phonebridge.ui.screens.base import Screen
from phonebridge.ui.theme import Tone
from phonebridge.ui.widgets import GuidanceBanner, label, styled

NO_PHONE = Guidance(
    "Plug in a phone",
    "The toolkit works with one phone at a time, iPhone or Android. Nothing on the phone is "
    "changed unless a tool says so and you confirm.",
    ("iPhone: unlock it and tap Trust when it asks about this PC.",
     "Android: turn on USB debugging and tap Allow when the phone asks.",),
)


class ToolkitScreen(Screen):
    phone_changed = Signal(object)  # PhoneRef or None
    refresh_clicked = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__("Phone toolkit", "Look after any phone plugged into this PC.", parent)
        picker = QHBoxLayout()
        picker.setSpacing(theme.SPACE_2)
        picker.addWidget(label("Phone", "body-muted"))
        self.phone_combo = QComboBox()
        self.phone_combo.setAccessibleName("Phone")
        self.phone_combo.setMinimumWidth(280)
        self.phone_combo.currentIndexChanged.connect(self._on_index)
        picker.addWidget(self.phone_combo)
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self.refresh_clicked)
        picker.addWidget(self.refresh_button)
        picker.addStretch(1)
        self.body.addLayout(picker)
        self.body.addSpacing(theme.SPACE_3)
        self.empty = GuidanceBanner()
        self.body.addWidget(self.empty)
        self.tabs = QTabWidget()
        styled(self.tabs, "tabs")
        self.body.addWidget(self.tabs, 1)
        self.footer_text.setText("Read-only unless a tool says otherwise.")
        self._phones: list[PhoneRef] | None = None  # None: not rendered yet.
        self._kinds: dict[QWidget, tuple[str, ...]] = {}
        self.set_phones([])

    def add_tool(self, widget: QWidget, title: str, kinds: tuple[str, ...] = ("iphone", "android")) -> None:
        """Add a tab; it shows only while the picked phone is one of ``kinds``. Include
        "none" for a tool that is useful with no phone ready (the connection doctor)."""
        self.tabs.addTab(widget, title)
        self._kinds[widget] = kinds
        self._update_tabs()

    def _update_tabs(self) -> None:
        phone = self.phone
        for index in range(self.tabs.count()):
            kinds = self._kinds.get(self.tabs.widget(index), ())
            self.tabs.setTabVisible(index, (phone.kind if phone else "none") in kinds)
        self.tabs.setVisible(phone is not None or any("none" in k for k in self._kinds.values()))

    @property
    def phone(self) -> PhoneRef | None:
        index = self.phone_combo.currentIndex()
        phones = self._phones or []
        return phones[index] if 0 <= index < len(phones) else None

    def set_phones(self, phones: list[PhoneRef]) -> None:
        if phones == self._phones:
            return
        current = self.phone
        self._phones = list(phones)
        self.phone_combo.blockSignals(True)
        self.phone_combo.clear()
        for phone in phones:
            kind = "iPhone" if phone.kind == "iphone" else "Android"
            self.phone_combo.addItem(f"{phone.label}  ({kind})")
        keep = phones.index(current) if current in phones else 0
        self.phone_combo.setCurrentIndex(keep if phones else -1)
        self.phone_combo.blockSignals(False)
        self.phone_combo.setEnabled(bool(phones))
        self.refresh_button.setEnabled(bool(phones))
        self.empty.show_guidance(None if phones else NO_PHONE, Tone.INFO)
        self._update_tabs()
        if self.phone != current:
            self.phone_changed.emit(self.phone)

    def _on_index(self, _index: int) -> None:
        self._update_tabs()
        self.phone_changed.emit(self.phone)
