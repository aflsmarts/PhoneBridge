import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Keep every test's app data (logs, tools) in a temporary folder."""
    home = tmp_path / "phonebridge-home"
    monkeypatch.setenv("PHONEBRIDGE_HOME", str(home))
    return home
