# -*- mode: python ; coding: utf-8 -*-
"""Onedir build used by scripts/build_linux.sh to assemble an AppImage.

This is not the Windows exe. packaging/osc_cues.spec stays a single-file
Windows executable.
"""

import os

from PyInstaller.utils.hooks import collect_all

root = os.path.abspath(os.path.join(SPECPATH, ".."))

datas = []
binaries = []
hidden = []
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
    runtime_hooks=[os.path.join(root, "packaging", "rthook_portaudio.py")],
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
    [],
    exclude_binaries=True,
    name="OSC-Cues",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    name="OSC-Cues",
)
