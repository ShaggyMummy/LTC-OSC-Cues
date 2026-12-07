"""Prefer a bundled libportaudio.so.2 when the system one is absent.

sounddevice asks ctypes.util.find_library, which only consults the ldconfig
cache. An AppImage cannot register a library there, so if the cache misses
we point at the copy next to the frozen binary or under $APPDIR/usr/lib.
A library the system already has is left alone.
"""

from __future__ import annotations

import os
import sys
import ctypes.util

_original_find_library = ctypes.util.find_library


def _bundled_portaudio() -> str | None:
    roots: list[str] = []
    if getattr(sys, "frozen", False):
        roots.append(os.path.dirname(os.path.abspath(sys.executable)))
    appdir = os.environ.get("APPDIR")
    if appdir:
        roots.append(os.path.join(appdir, "usr", "lib"))
        roots.append(os.path.join(appdir, "usr", "bin", "osc-cues"))
    for entry in os.environ.get("LD_LIBRARY_PATH", "").split(":"):
        if entry:
            roots.append(entry)
    for root in roots:
        path = os.path.join(root, "libportaudio.so.2")
        if os.path.isfile(path):
            return path
    return None


def _find_library(name: str):
    found = _original_find_library(name)
    if found or name != "portaudio":
        return found
    return _bundled_portaudio()


ctypes.util.find_library = _find_library
