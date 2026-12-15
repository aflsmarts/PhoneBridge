# PyInstaller build for Windows: a folder build (faster start-up and fewer antivirus false
# alarms than a one-file exe), windowed, with our icon and version details.
#
#     python tools/make_icon.py
#     pyinstaller packaging/phonebridge.spec --noconfirm
#     dist\PhoneBridge\PhoneBridge.exe --self-test self-test.txt
#
# ADB is NOT bundled: PhoneBridge downloads Google's platform-tools on first run, after
# asking (see README).
import re
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent  # noqa: F821 - defined by PyInstaller
version = re.search(r'__version__ = "([^"]+)"',
                    (ROOT / "src" / "phonebridge" / "__init__.py").read_text()).group(1)
numbers = tuple(int(n) for n in (version.split(".") + ["0"] * 4)[:4])

datas, binaries, hiddenimports = [], [], []
# pymobiledevice3: its library modules and data, but not its command-line tool (which pulls
# in IPython and friends that the app never uses).
datas += collect_data_files("pymobiledevice3")
datas += copy_metadata("pymobiledevice3", recursive=True)  # It checks versions at import.
hiddenimports += collect_submodules("pymobiledevice3",
                                    filter=lambda name: not name.startswith("pymobiledevice3.cli"))
for package in ("pillow_heif", "imageio_ffmpeg", "iphone_backup_decrypt"):
    d, b, h = collect_all(package)
    datas += d
    binaries += b
    hiddenimports += h
hiddenimports += collect_submodules("phonebridge")
datas += [(str(ROOT / "src" / "phonebridge" / "ui" / "assets"), "phonebridge/ui/assets"),
          (str(ROOT / "LICENSE"), ".")]

a = Analysis(  # noqa: F821
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(ROOT / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "IPython", "jedi", "parso", "av", "numpy", "matplotlib", "PySide6.QtWebEngineCore", "PySide6.Qt3DCore", "PySide6.QtQuick3D",
              "PySide6.QtMultimedia", "PySide6.QtCharts", "PySide6.QtDataVisualization",
              "pytest", "pytestqt"],
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821


def windows_version_info():
    from PyInstaller.utils.win32.versioninfo import (
        FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct,
        VSVersionInfo,
    )

    return VSVersionInfo(
        ffi=FixedFileInfo(filevers=numbers, prodvers=numbers),
        kids=[
            StringFileInfo([StringTable("040904B0", [
                StringStruct("CompanyName", "PhoneBridge"),
                StringStruct("FileDescription", "PhoneBridge: move data from an iPhone to Android"),
                StringStruct("FileVersion", version),
                StringStruct("InternalName", "PhoneBridge"),
                StringStruct("LegalCopyright", "GPL-3.0-or-later"),
                StringStruct("OriginalFilename", "PhoneBridge.exe"),
                StringStruct("ProductName", "PhoneBridge"),
                StringStruct("ProductVersion", version),
            ])]),
            VarFileInfo([VarStruct("Translation", [1033, 1200])]),
        ],
    )

exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="PhoneBridge",
    icon=str(ROOT / "packaging" / "phonebridge.ico"),
    version=windows_version_info() if sys.platform == "win32" else None,
    console=False,
    upx=False,  # UPX-packed files trigger more antivirus false alarms.
)
coll = COLLECT(exe, a.binaries, a.datas, name="PhoneBridge", upx=False)  # noqa: F821
