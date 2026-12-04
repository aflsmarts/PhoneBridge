"""Which way the data goes. Pure data."""

from __future__ import annotations

from enum import Enum


class Route(Enum):
    IPHONE_TO_ANDROID = "iphone-android"
    ANDROID_TO_ANDROID = "android-android"

    @property
    def label(self) -> str:
        return {Route.IPHONE_TO_ANDROID: "iPhone to Android",
                Route.ANDROID_TO_ANDROID: "Android to Android"}[self]

    @property
    def second_step(self) -> str:
        """The sidebar's step 2: backing up an iPhone, or reading the old Android phone."""
        return {Route.IPHONE_TO_ANDROID: "Back up iPhone",
                Route.ANDROID_TO_ANDROID: "Read old phone"}[self]
