"""Step 1: shows both phones and what to do to get each one ready."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QLabel, QProgressBar, QPushButton, QWidget

from phonebridge.domain.routes import Route
from phonebridge.services.device_monitor import DeviceSnapshot
from phonebridge.ui import theme
from phonebridge.ui.presenters import (
    CardModel,
    android_pair_model,
    iphone_pair_model,
    screen_model,
)
from phonebridge.ui.screens.base import Screen
from phonebridge.ui.widgets import DeviceCard, styled


class ConnectScreen(Screen):
    _iphone_subtitle = ("Plug both phones into this PC with USB cables. PhoneBridge only reads "
                        "from your iPhone and only adds files to your Android phone. Nothing "
                        "is deleted.")

    check_again = Signal()
    continue_clicked = Signal()
    download_adb = Signal()
    route_changed = Signal(object)  # Route

    def __init__(self, parent: QWidget | None = None):
        super().__init__(
            "Connect your phones",
            self._iphone_subtitle,
            parent,
        )
        self.snapshot: DeviceSnapshot | None = None
        self.route = Route.IPHONE_TO_ANDROID
        self.old_serial: str | None = None  # Android to Android: the phone picked as old.
        self.old_udid: str | None = None  # iPhone to iPhone: the iPhone picked as old.

        routes = QHBoxLayout()
        routes.setSpacing(theme.SPACE_2)
        routes.addWidget(label_widget := QLabel("Moving"))
        styled(label_widget, "body-muted")
        self.route_buttons: dict[Route, QPushButton] = {}
        self._route_group = QButtonGroup(self)
        self._route_group.setExclusive(True)
        for route in Route:
            button = QPushButton(route.label)
            button.setCheckable(True)
            styled(button, "segment")
            button.setAccessibleDescription("Which phones you're moving between")
            button.clicked.connect(lambda _c=False, r=route: self.set_route(r))
            self._route_group.addButton(button)
            self.route_buttons[route] = button
            routes.addWidget(button)
        routes.addStretch(1)
        self.route_buttons[self.route].setChecked(True)
        self.body.addLayout(routes)
        self.body.addSpacing(theme.SPACE_4)

        cards = QHBoxLayout()
        cards.setSpacing(theme.SPACE_4)
        self.iphone_card = DeviceCard("iphone", "Moving from")
        self.old_android_card = DeviceCard("android", "Moving from (old phone)")
        self.old_android_card.action_clicked.connect(self.download_adb)
        self.old_android_card.setVisible(False)
        self.android_card = DeviceCard("android", "Moving to")
        self.android_card.action_clicked.connect(self.download_adb)
        self.new_iphone_card = DeviceCard("iphone", "Moving to")
        self.new_iphone_card.setVisible(False)
        arrow = QLabel("\u2192")
        arrow.setAccessibleName("to")
        styled(arrow, "h1")
        arrow.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cards.addWidget(self.iphone_card, 1)
        cards.addWidget(self.old_android_card, 1)
        cards.addWidget(arrow)
        cards.addWidget(self.android_card, 1)
        cards.addWidget(self.new_iphone_card, 1)
        self.body.addLayout(cards)

        self.swap_button = QPushButton("Swap old and new phone")
        styled(self.swap_button, "link")
        self.swap_button.setVisible(False)
        self.swap_button.clicked.connect(self.swap)
        self.body.addWidget(self.swap_button, alignment=Qt.AlignmentFlag.AlignRight)

        self.download_progress = QProgressBar()
        self.download_progress.setVisible(False)
        self.download_progress.setAccessibleName("Download progress")
        self.body.addWidget(self.download_progress)
        self.finish_body()

        self.footer_text.setText("Looking for phones\u2026")
        self.check_button = self.add_footer_button("Check again")
        self.check_button.clicked.connect(self.check_again)
        self.continue_button = self.add_footer_button("Continue", primary=True)
        self.continue_button.setEnabled(False)
        self.continue_button.clicked.connect(self.continue_clicked)

    def set_route(self, route: Route) -> None:
        if route is self.route:
            return
        self.route = route
        self.route_buttons[route].setChecked(True)
        android = route is Route.ANDROID_TO_ANDROID
        iphones = route is Route.IPHONE_TO_IPHONE
        self.iphone_card.setVisible(not android)
        self.old_android_card.setVisible(android)
        self.android_card.setVisible(not iphones)
        self.new_iphone_card.setVisible(iphones)
        self.swap_button.setText("Swap old and new iPhone" if iphones else "Swap old and new phone")
        self.subtitle_label.setText(
            "Plug both Android phones into this PC with USB cables. PhoneBridge only reads "
            "from the old phone and only adds files to the new one. Nothing is deleted."
            if android else
            "Plug both iPhones into this PC with USB cables. PhoneBridge backs up the old "
            "iPhone to this PC first, then helps you move everything to the new one."
            if iphones else self._iphone_subtitle)
        self.route_changed.emit(route)
        if self.snapshot is not None:
            self.render(self.snapshot)

    def swap(self) -> None:
        if self.snapshot is None:
            return
        if self.route is Route.IPHONE_TO_IPHONE:
            pair = self.snapshot.iphone_pair(self.old_udid)
            if pair is not None:
                self.old_udid = pair[1].udid
        else:
            pair = self.snapshot.android_pair(self.old_serial)
            if pair is not None:
                self.old_serial = pair[1].serial
        self.render(self.snapshot)

    def iphone_pair(self):
        """(old, new) iPhones as currently shown, or None."""
        return self.snapshot.iphone_pair(self.old_udid) if self.snapshot else None

    def old_iphone(self):
        """iPhone to iPhone: the iPhone to back up (the new one may not be plugged in yet)."""
        if self.snapshot is None:
            return None
        pair = self.iphone_pair()
        return pair[0] if pair else self.snapshot.iphone

    def android_pair(self):
        """(old, new) Android phones as currently shown, or None."""
        return self.snapshot.android_pair(self.old_serial) if self.snapshot else None

    def render(self, snapshot: DeviceSnapshot) -> None:
        self.snapshot = snapshot
        if self.route is Route.ANDROID_TO_ANDROID:
            model = android_pair_model(snapshot, self.old_serial)
            self._render_card(self.old_android_card, model.iphone)
            pair = snapshot.android_pair(self.old_serial)
            self.swap_button.setVisible(pair is not None)
            self._render_card(self.android_card, model.android)
        elif self.route is Route.IPHONE_TO_IPHONE:
            model = iphone_pair_model(snapshot, self.old_udid)
            self._render_card(self.iphone_card, model.iphone)
            self._render_card(self.new_iphone_card, model.android)
            self.swap_button.setVisible(snapshot.iphone_pair(self.old_udid) is not None)
        else:
            model = screen_model(snapshot)
            self._render_card(self.iphone_card, model.iphone)
            self.swap_button.setVisible(False)
            self._render_card(self.android_card, model.android)
        self.continue_button.setEnabled(model.can_continue)
        self.footer_text.setText(model.footer)

    @staticmethod
    def _render_card(card: DeviceCard, model: CardModel) -> None:
        card.set_state(
            model.title, model.status, model.tone, model.details,
            model.guidance, model.guidance_tone, model.action,
        )

    def set_download_progress(self, done: int, total: int) -> None:
        self.download_progress.setVisible(True)
        self.download_progress.setMaximum(total or 0)  # 0 = busy indicator
        self.download_progress.setValue(done)

    def hide_download_progress(self) -> None:
        self.download_progress.setVisible(False)


