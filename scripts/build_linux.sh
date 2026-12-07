#!/usr/bin/env bash
# Build a single-file AppImage. Run on Linux, from anywhere:
#   ./scripts/build_linux.sh
# No CI. PyInstaller does not cross-compile; this produces a Linux AppImage.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

PYTHON="${PYTHON:-python3}"
if ! command -v "$PYTHON" >/dev/null 2>&1; then
  echo "python3 was not found. On CachyOS: sudo pacman -S python" >&2
  exit 1
fi

if [[ ! -d .venv ]]; then
  "$PYTHON" -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"

rm -rf dist/OSC-Cues build/osc_cues_linux
python -m PyInstaller packaging/osc_cues_linux.spec --noconfirm --clean \
  --distpath "$ROOT/dist" --workpath "$ROOT/build/pyinstaller"

ARCH="$(uname -m)"
APPDIR="$ROOT/build/AppDir"
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/bin" "$APPDIR/usr/lib" "$APPDIR/usr/share/applications"
cp -a "$ROOT/dist/OSC-Cues" "$APPDIR/usr/bin/osc-cues"

PA=""
if command -v ldconfig >/dev/null 2>&1; then
  PA="$(ldconfig -p 2>/dev/null | awk '/libportaudio\.so\.2($| )/{print $NF; exit}')"
fi
if [[ -z "$PA" ]]; then
  PA="$(find /usr/lib /usr/lib64 /lib /usr/local/lib -name 'libportaudio.so.2' 2>/dev/null | head -n 1 || true)"
fi
if [[ -n "$PA" && -f "$PA" ]]; then
  cp -a "$PA" "$APPDIR/usr/lib/libportaudio.so.2"
  cp -a "$PA" "$APPDIR/usr/bin/osc-cues/libportaudio.so.2"
  echo "Bundled PortAudio from $PA"
else
  echo "warning: libportaudio.so.2 was not found." >&2
  echo "On CachyOS install it with: sudo pacman -S portaudio" >&2
  echo "The AppImage will still build, but audio input needs that library." >&2
fi

python - "$APPDIR/ltc-osc-cues.png" <<'PY'
import struct
import sys
import zlib

path = sys.argv[1]
width = height = 64
rows = []
for y in range(height):
    row = bytearray([0])  # filter none
    for x in range(width):
        # Amber square with a dark border, readable at small sizes.
        border = x < 3 or y < 3 or x >= width - 3 or y >= height - 3
        if border:
            row += bytes((26, 29, 34, 255))
        else:
            row += bytes((255, 191, 60, 255))
    rows.append(bytes(row))
raw = b"".join(rows)

def chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

png = b"\x89PNG\r\n\x1a\n"
png += chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
png += chunk(b"IDAT", zlib.compress(raw, 9))
png += chunk(b"IEND", b"")
open(path, "wb").write(png)
PY

cat >"$APPDIR/LTC-OSC-Cues.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=LTC-OSC-Cues
Exec=OSC-Cues
Icon=ltc-osc-cues
Categories=AudioVideo;
Terminal=false
EOF
cp "$APPDIR/LTC-OSC-Cues.desktop" "$APPDIR/usr/share/applications/LTC-OSC-Cues.desktop"

cat >"$APPDIR/AppRun" <<'EOF'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
export LD_LIBRARY_PATH="$HERE/usr/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
exec "$HERE/usr/bin/osc-cues/OSC-Cues" "$@"
EOF
chmod +x "$APPDIR/AppRun"

TOOL_DIR="$ROOT/build"
TOOL="$TOOL_DIR/appimagetool-$ARCH.AppImage"
if [[ ! -x "$TOOL" ]]; then
  mkdir -p "$TOOL_DIR"
  URL="https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-${ARCH}.AppImage"
  echo "Downloading $URL"
  if command -v curl >/dev/null 2>&1; then
    curl -fL --retry 3 -o "$TOOL" "$URL"
  elif command -v wget >/dev/null 2>&1; then
    wget -O "$TOOL" "$URL"
  else
    echo "curl or wget is required to download appimagetool." >&2
    exit 1
  fi
  chmod +x "$TOOL"
fi

mkdir -p "$ROOT/dist"
# --appimage-extract-and-run avoids needing FUSE to run appimagetool itself.
(
  cd "$ROOT/dist"
  ARCH="$ARCH" "$TOOL" --appimage-extract-and-run "$APPDIR"
)
OUT="$ROOT/dist/LTC-OSC-Cues-${ARCH}.AppImage"
if [[ ! -f "$OUT" ]]; then
  echo "appimagetool did not write $OUT" >&2
  ls -la "$ROOT/dist" >&2 || true
  exit 1
fi
chmod +x "$OUT"

if [[ "${SKIP_CHECK:-}" != "1" ]]; then
  echo "Launch check (offscreen)..."
  QT_QPA_PLATFORM=offscreen "$OUT" --check
  echo "Launch check passed."
fi

echo "Built $OUT"
