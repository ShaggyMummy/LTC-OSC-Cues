# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for a single-file OSC-Cues executable.

Build from the repository root, on the OS you want a binary for
(a Windows .exe has to be built on Windows):

    pip install -e ".[dev]"
    pyinstaller packaging/osc_cues.spec --noconfirm --clean

The script scripts/build_windows.ps1 does those steps.
"""

import os

from PyInstaller.utils.hooks import collect_all

root = os.path.abspath(os.path.join(SPECPATH, ".."))

datas = []
binaries = []
hidden = []
# sounddevice ships PortAudio next to the package; the default hook sometimes
# misses it. python-osc is a namespace of small modules.
for package in ("sounddevice", "pythonosc"):
    try:
        package_datas, package_binaries, package_hidden = collect_all(package)
    except Exception:
        continue
    datas += package_datas
    binaries += package_binaries
    hidden += package_hidden

block_cipher = None

a = Analysis(
    [os.path.join(root, "src", "osc_cues", "__main__.py")],
    pathex=[os.path.join(root, "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden
    + [
        "osc_cues",
        "osc_cues.ui.main_window",
        "osc_cues.ltc.decode",
        "osc_cues.ltc.encode",
        "pythonosc.udp_client",
        "pythonosc.osc_server",
        "pythonosc.dispatcher",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="OSC-Cues",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
