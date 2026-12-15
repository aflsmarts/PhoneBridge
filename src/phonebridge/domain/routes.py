"""Which way the data goes. Pure data."""

from __future__ import annotations

from enum import Enum


class Route(Enum):
    IPHONE_TO_ANDROID = "iphone-android"
    ANDROID_TO_ANDROID = "android-android"
    IPHONE_TO_IPHONE = "iphone-iphone"

    @property
    def label(self) -> str:
        return {Route.IPHONE_TO_ANDROID: "iPhone to Android",
                Route.ANDROID_TO_ANDROID: "Android to Android",
                Route.IPHONE_TO_IPHONE: "iPhone to iPhone"}[self]

    @property
    def second_step(self) -> str:
        """The sidebar's step 2: backing up an iPhone, or reading the old Android phone."""
        return {Route.IPHONE_TO_ANDROID: "Back up iPhone",
                Route.ANDROID_TO_ANDROID: "Read old phone",
                Route.IPHONE_TO_IPHONE: "Back up old iPhone"}[self]

    @property
    def third_step(self) -> str:
        """The sidebar's step 3."""
        return "Set up new iPhone" if self is Route.IPHONE_TO_IPHONE else "What to move"

    @property
    def step_count(self) -> int:
        """iPhone to iPhone ends on the set-up screen; the other routes have six steps."""
        return 3 if self is Route.IPHONE_TO_IPHONE else 6
