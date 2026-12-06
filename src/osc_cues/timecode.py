"""SMPTE timecode values, drop-frame conversion, and rate classification.

Frame indexes count real frames from 00:00:00:00. For 29.97 drop-frame,
frame numbers 00 and 01 are skipped at the start of every minute except
every tenth minute, and the index uses the SMPTE 12M drop-frame count
(1 hour = 107892 frames).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from enum import Enum


class Rate(Enum):
    """Supported LTC frame rates. 29.97 is drop-frame only."""

    F24 = "24"
    F25 = "25"
    F2997DF = "29.97df"
    F30 = "30"

    @property
    def nominal(self) -> float:
        if self is Rate.F24:
            return 24.0
        if self is Rate.F25:
            return 25.0
        if self is Rate.F2997DF:
            return 30_000 / 1_001
        return 30.0

    @property
    def drop_frame(self) -> bool:
        return self is Rate.F2997DF

    @property
    def label(self) -> str:
        if self is Rate.F2997DF:
            return "29.97 DF"
        return self.value

    @property
    def max_frame(self) -> int:
        """Largest legal frame number (inclusive) for this rate."""
        if self is Rate.F24:
            return 23
        if self is Rate.F25:
            return 24
        return 29

    @staticmethod
    def parse(text: str) -> Rate:
        key = text.strip().lower().replace(" ", "").replace("_", "")
        aliases = {
            "24": Rate.F24,
            "24fps": Rate.F24,
            "25": Rate.F25,
            "25fps": Rate.F25,
            "30": Rate.F30,
            "30fps": Rate.F30,
            "29.97": Rate.F2997DF,
            "29.97df": Rate.F2997DF,
            "2997": Rate.F2997DF,
            "2997df": Rate.F2997DF,
            "df": Rate.F2997DF,
        }
        if key not in aliases:
            raise ValueError(f"Unknown frame rate {text!r}")
        return aliases[key]


def iround(value: float) -> int:
    """Round half away from zero, avoiding Python's bankers' rounding."""
    return int(math.floor(value + 0.5)) if value >= 0 else -int(math.floor(-value + 0.5))


def frames_per_day(rate: Rate) -> int:
    if rate.drop_frame:
        # 24 * 107892. 00:00:00;00 through the frame before the next midnight.
        return 2_589_408
    return iround(rate.nominal) * 24 * 3600


def wrap_index(index: int, rate: Rate) -> int:
    day = frames_per_day(rate)
    return index % day


def clamp_index(index: int, rate: Rate) -> int:
    day = frames_per_day(rate)
    if index < 0:
        return 0
    if index >= day:
        return day - 1
    return index


def _df_to_frames(hours: int, minutes: int, seconds: int, frames: int) -> int:
    """Drop-frame display timecode to a real frame index (29.97 DF)."""
    total_minutes = hours * 60 + minutes
    count = ((hours * 3600) + (minutes * 60) + seconds) * 30 + frames
    count -= (total_minutes - total_minutes // 10) * 2
    return count


def _frames_to_df(frames: int) -> tuple[int, int, int, int]:
    """Inverse of `_df_to_frames`. `frames` must already be in range for one day."""
    ten = frames // 17982
    rem = frames % 17982
    if rem < 1800:
        minute_in_block = 0
        frame_in_minute = rem
    else:
        rem -= 1800
        minute_in_block = 1 + rem // 1798
        frame_in_minute = (rem % 1798) + 2
    total_minutes = ten * 10 + minute_in_block
    hours = total_minutes // 60
    minutes = total_minutes % 60
    seconds = frame_in_minute // 30
    frame = frame_in_minute % 30
    return hours, minutes, seconds, frame


_TC_RE = re.compile(r"^(\d{1,2}):(\d{1,2}):(\d{1,2})[:;.](\d{1,2})$")


@dataclass(frozen=True)
class Timecode:
    hours: int
    minutes: int
    seconds: int
    frames: int
    rate: Rate

    def to_frame_index(self) -> int:
        if self.rate.drop_frame:
            return _df_to_frames(self.hours, self.minutes, self.seconds, self.frames)
        fps = iround(self.rate.nominal)
        return ((self.hours * 3600 + self.minutes * 60 + self.seconds) * fps) + self.frames

    @staticmethod
    def from_frame_index(index: int, rate: Rate) -> Timecode:
        index = clamp_index(index, rate)
        if rate.drop_frame:
            hours, minutes, seconds, frames = _frames_to_df(index)
        else:
            fps = iround(rate.nominal)
            frames = index % fps
            whole = index // fps
            seconds = whole % 60
            whole //= 60
            minutes = whole % 60
            hours = whole // 60
        return Timecode(hours, minutes, seconds, frames, rate)

    def add_frames(self, delta: int) -> Timecode:
        return Timecode.from_frame_index(self.to_frame_index() + delta, self.rate)

    def format(self) -> str:
        sep = ";" if self.rate.drop_frame else ":"
        return f"{self.hours:02d}:{self.minutes:02d}:{self.seconds:02d}{sep}{self.frames:02d}"

    def __str__(self) -> str:
        return self.format()


def parse_timecode(text: str, rate: Rate) -> Timecode:
    """Parse HH:MM:SS:FF. Drop-frame may use a semicolon before the frames."""
    raw = text.strip()
    match = _TC_RE.match(raw)
    if not match:
        raise ValueError(f"Timecode must look like HH:MM:SS:FF, got {text!r}")
    hours, minutes, seconds, frames = (int(part) for part in match.groups())
    if hours > 23 or minutes > 59 or seconds > 59 or frames > rate.max_frame:
        raise ValueError(f"Timecode {text!r} is out of range for {rate.label}")
    if rate.drop_frame and seconds == 0 and minutes % 10 != 0 and frames in (0, 1):
        raise ValueError(f"Timecode {text!r} is not a valid drop-frame number")
    return Timecode(hours, minutes, seconds, frames, rate)


def parse_offset_frames(text: str, rate: Rate) -> int:
    """Signed offset as a frame count. '-00:00:01:00' is one second backward."""
    raw = text.strip()
    sign = 1
    if raw.startswith("+"):
        raw = raw[1:].strip()
    elif raw.startswith("-"):
        sign = -1
        raw = raw[1:].strip()
    if not raw:
        return 0
    return sign * parse_timecode(raw, rate).to_frame_index()


def classify_rate(measured_fps: float, drop_frame: bool) -> Rate | None:
    """Map a measured LTC frame rate to a supported mode.

    29.97 and 30 cannot be separated by pitch (they differ by 0.1%). The
    drop-frame flag selects 29.97 DF; a flag-clear signal near 30 is 30 fps.
    29.97 non-drop is not a separate mode.
    """
    if measured_fps < 22.0 or measured_fps >= 33.0:
        return None
    if measured_fps < 24.45:
        return Rate.F24
    if measured_fps < 27.2:
        return Rate.F25
    return Rate.F2997DF if drop_frame else Rate.F30


def is_drop_frame_number(hours: int, minutes: int, seconds: int, frames: int) -> bool:
    """True when this display number is one that 29.97 DF actually skips."""
    del hours
    return seconds == 0 and minutes % 10 != 0 and frames in (0, 1)
