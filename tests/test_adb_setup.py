import zipfile

import pytest

from phonebridge.devices import adb_setup
from phonebridge.devices.adb_setup import (
    AdbDownloadError,
    adb_executable_name,
    find_adb,
    install_platform_tools_from_zip,
)


def make_zip(path, entries):
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return path


def test_install_and_find(tmp_path, monkeypatch):
    monkeypatch.setattr(adb_setup.shutil, "which", lambda _name: None)
    exe = adb_executable_name()
    archive = make_zip(tmp_path / "pt.zip", {f"platform-tools/{exe}": b"bin",
                                             "platform-tools/NOTICE.txt": b"n"})
    install_dir = tmp_path / "tools"
    adb = install_platform_tools_from_zip(archive, install_dir)
    assert adb.read_bytes() == b"bin"
    assert find_adb(install_dir) == adb
    # No leftover staging folders.
    assert [p.name for p in install_dir.iterdir()] == ["platform-tools"]


def test_reinstall_replaces_old_copy(tmp_path):
    exe = adb_executable_name()
    install_dir = tmp_path / "tools"
    install_platform_tools_from_zip(make_zip(tmp_path / "a.zip", {f"platform-tools/{exe}": b"v1"}), install_dir)
    adb = install_platform_tools_from_zip(make_zip(tmp_path / "b.zip", {f"platform-tools/{exe}": b"v2"}), install_dir)
    assert adb.read_bytes() == b"v2"


def test_rejects_zip_without_adb(tmp_path):
    archive = make_zip(tmp_path / "x.zip", {"something/else": b""})
    with pytest.raises(AdbDownloadError):
        install_platform_tools_from_zip(archive, tmp_path / "tools")


def test_rejects_path_traversal(tmp_path):
    exe = adb_executable_name()
    archive = make_zip(tmp_path / "evil.zip", {f"platform-tools/{exe}": b"x", "../escape.txt": b"x"})
    with pytest.raises(AdbDownloadError):
        install_platform_tools_from_zip(archive, tmp_path / "tools")
    assert not (tmp_path / "escape.txt").exists()
    assert not (tmp_path / "tools" / "platform-tools").exists()


def test_rejects_corrupt_download(tmp_path):
    bad = tmp_path / "bad.zip"
    bad.write_bytes(b"not a zip")
    with pytest.raises(AdbDownloadError):
        install_platform_tools_from_zip(bad, tmp_path / "tools")


def test_find_adb_falls_back_to_path(tmp_path, monkeypatch):
    monkeypatch.setattr(adb_setup.shutil, "which", lambda _name: "/usr/bin/adb")
    assert str(find_adb(tmp_path)).replace("\\", "/").endswith("/usr/bin/adb")


def test_download_uses_platform_url_and_installs(tmp_path, monkeypatch):
    exe = adb_executable_name()
    payload = make_zip(tmp_path / "src.zip", {f"platform-tools/{exe}": b"bin"}).read_bytes()
    seen = {}

    class FakeResponse:
        headers = {"Content-Length": str(len(payload))}

        def __init__(self):
            self._data = [payload, b""]

        def read(self, _n):
            return self._data.pop(0)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(url, timeout):
        seen["url"] = url
        return FakeResponse()

    monkeypatch.setattr(adb_setup.urllib.request, "urlopen", fake_urlopen)
    progress = []
    adb = adb_setup.download_platform_tools(lambda d, t: progress.append((d, t)), tmp_path / "tools")
    assert adb.read_bytes() == b"bin"
    assert seen["url"].startswith("https://dl.google.com/android/repository/platform-tools-latest-")
    assert progress[-1] == (len(payload), len(payload))
    assert not list((tmp_path / "tools").glob("*.zip"))


def test_download_network_error(tmp_path, monkeypatch):
    def boom(url, timeout):
        raise OSError("offline")

    monkeypatch.setattr(adb_setup.urllib.request, "urlopen", boom)
    with pytest.raises(AdbDownloadError, match="internet"):
        adb_setup.download_platform_tools(install_dir=tmp_path / "tools")
