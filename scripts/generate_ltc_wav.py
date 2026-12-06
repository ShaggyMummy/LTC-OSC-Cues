#!/usr/bin/env python3
"""Generate an LTC WAV without installing the package.

From the repo root:

    python scripts/generate_ltc_wav.py -o ltc.wav --fps 30 --duration 60
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from osc_cues.ltc.encode import main

if __name__ == "__main__":
    main()
