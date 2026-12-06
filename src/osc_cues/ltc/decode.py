"""SMPTE 12M LTC decoder.

The audio path is intentionally small and dependency-free so it can run
inside a sounddevice callback and survive level changes:

1. A one-pole high-pass (~15 Hz) strips DC offset.
2. A Schmitt trigger with an adaptive peak follower finds edges. Thresholds
   sit halfway between the recent peak and zero, so polarity does not
   matter and small noise around zero is ignored.
3. Edge spacing is biphase-mark: a long gap (one bit cell) is a 0, two
   short gaps are a 1. The bit-cell length is measured from the audio, so
   the frame rate does not have to be configured.
4. A shift of the last 16 bits is compared with the forward sync word
   0x3FFD (0011111111111101). The reverse word 0xBFFC, or that same pattern
   sitting at the start of an 80-bit window, marks a rewinding tape.
5. BCD ranges reject false syncs. 24/25/29.97 DF/30 are classified from the
   measured frame period; the drop-frame flag distinguishes 29.97 DF from 30.

A bad initial rate guess is discarded if a second of healthy signal produces
no frame, and the estimator starts over.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass

import numpy as np

from osc_cues.timecode import Rate, classify_rate, is_drop_frame_number

# libltc checks these same constants (decoder.c). The register is shifted
# with the newest bit in the LSB, so the numeric value's MSB is the oldest bit.
SYNC_FWD = 0x3FFD  # 0011 1111 1111 1101
SYNC_REV = 0xBFFC  # 1011 1111 1111 1100
_SYNC_FWD_BITS = (0, 0, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 0, 1)


@dataclass(frozen=True)
class DecodedFrame:
    hours: int
    minutes: int
    seconds: int
    frames: int
    drop_frame: bool
    rate: Rate
    measured_fps: float
    reverse: bool
    sample_index: int
    parity_ok: bool


class LTCDecoder:
    def __init__(self, sample_rate: int, highpass_hz: float = 15.0):
        if sample_rate < 8000:
            raise ValueError("sample rate must be at least 8000 Hz")
        self.sample_rate = int(sample_rate)
        dt = 1.0 / self.sample_rate
        rc = 1.0 / (2.0 * math.pi * highpass_hz)
        self._hp_a = rc / (rc + dt)
        self._hp_x = 0.0
        self._hp_y = 0.0
        # Envelope release ~4 ms. Fast enough to follow a level cut, slow
        # enough that one bit cell does not collapse the threshold.
        self._release = math.exp(-1.0 / (self.sample_rate * 0.004))
        self.reset()

    def reset(self) -> None:
        self._min = 0.0
        self._max = 0.0
        self._state = 0  # 0: waiting to go low, 1: waiting to go high
        self._count = 0
        self._period: float | None = None  # samples per bit cell
        self._boot: list[float] = []
        self._pending_short = False
        self._bits: deque[int] = deque()
        self._sync = 0
        # Set when the reverse sync word has just arrived. On a rewinding
        # tape that word leads the frame, so the next 64 bits complete it.
        self._rev_collecting = False
        self._abs = 0
        self._since_frame = 0
        self._last_sync_sample: int | None = None
        self._signal = False

    def feed(self, samples: np.ndarray) -> list[DecodedFrame]:
        """Decode a mono block. Returns every complete, valid frame in it."""
        data = np.asarray(samples, dtype=np.float64)
        if data.ndim != 1:
            raise ValueError("LTCDecoder.feed expects a 1-D mono array")
        out: list[DecodedFrame] = []
        # Locals for the sample loop.
        hp_a = self._hp_a
        hp_x = self._hp_x
        hp_y = self._hp_y
        env_min = self._min
        env_max = self._max
        release = self._release
        state = self._state
        count = self._count
        n = data.shape[0]
        for i in range(n):
            raw = data[i]
            hp_y = hp_a * (hp_y + raw - hp_x)
            hp_x = raw
            sample = hp_y
            env_min *= release
            env_max *= release
            if sample < env_min:
                env_min = sample
            if sample > env_max:
                env_max = sample
            excursion = env_max - env_min
            if excursion >= 0.008:
                self._signal = True
                hi = env_max * 0.5
                lo = env_min * 0.5
                crossed = (state == 1 and sample > hi) or (state == 0 and sample < lo)
                if crossed:
                    glitch = (
                        self._period is not None
                        and 0 < count < self._period * 0.22
                    )
                    if not glitch:
                        frame = self._on_edge(count, self._abs + i)
                        if frame is not None:
                            out.append(frame)
                        count = 0
                        state = 1 - state
            count += 1
        self._hp_x = hp_x
        self._hp_y = hp_y
        self._min = env_min
        self._max = env_max
        self._state = state
        self._count = count
        self._abs += n
        if self._last_sync_sample is not None:
            self._since_frame = self._abs - self._last_sync_sample
        else:
            self._since_frame += n
        # Give up on a stuck bit-period estimate and measure again.
        if (
            self._period is not None
            and self._since_frame > self.sample_rate
            and self._signal
        ):
            self._period = None
            self._boot.clear()
            self._bits.clear()
            self._sync = 0
            self._pending_short = False
            self._rev_collecting = False
            self._since_frame = 0
            self._signal = False
            self._last_sync_sample = None
        return out

    def _on_edge(self, count: int, sample_index: int) -> DecodedFrame | None:
        if count < 2:
            return None
        if self._period is None:
            self._boot.append(float(count))
            if len(self._boot) >= 24:
                estimate = _estimate_period(self._boot, self.sample_rate)
                self._boot.clear()
                if estimate is not None:
                    self._period = estimate
                    self._pending_short = False
                    self._bits.clear()
                    self._sync = 0
            return None
        period = self._period
        if count > period * 2.6:
            # Dropout or a stretch of silence. Drop any half-built word.
            self._pending_short = False
            self._bits.clear()
            self._sync = 0
            return None
        short = count < period * 0.75
        if short:
            if self._pending_short:
                frame = self._push_bit(1, sample_index)
                self._pending_short = False
            else:
                self._pending_short = True
                frame = None
            measured = count * 2.0
        else:
            if self._pending_short:
                # Started in the middle of a 1. The short half is not a bit.
                self._pending_short = False
            frame = self._push_bit(0, sample_index)
            measured = float(count)
        if period * 0.55 < measured < period * 1.6:
            self._period = period * 0.85 + measured * 0.15
        return frame

    def _push_bit(self, bit: int, sample_index: int) -> DecodedFrame | None:
        self._bits.append(bit)
        self._sync = ((self._sync << 1) | bit) & 0xFFFF
        if len(self._bits) > 80:
            self._bits.popleft()

        # Rewound LTC plays the sync word first (it normally ends the frame).
        # Once that 16-bit word is recognized, the following 64 bits are the
        # rest of the frame in reverse bit order.
        if self._rev_collecting:
            if len(self._bits) < 80:
                return None
            bits = list(self._bits)
            self._bits.clear()
            self._rev_collecting = False
            frame = self._parse(bits[::-1], sample_index, reverse=True)
            if frame is None:
                frame = self._parse(_libltc_unreverse(bits), sample_index, reverse=True)
            return frame

        if self._sync == SYNC_REV:
            while len(self._bits) > 16:
                self._bits.popleft()
            self._rev_collecting = True
            return None

        if self._sync != SYNC_FWD:
            return None
        if len(self._bits) != 80:
            # Forward sync only lands on a frame boundary when 80 bits are in hand.
            self._bits.clear()
            return None
        bits = list(self._bits)
        self._bits.clear()
        return self._parse(bits, sample_index, reverse=False)

    def _parse(self, bits: list[int], sample_index: int, reverse: bool) -> DecodedFrame | None:
        if len(bits) != 80:
            return None
        if tuple(bits[64:80]) != _SYNC_FWD_BITS:
            return None
        hours = _bcd(bits, 48, 4) + 10 * _bcd(bits, 56, 2)
        minutes = _bcd(bits, 32, 4) + 10 * _bcd(bits, 40, 3)
        seconds = _bcd(bits, 16, 4) + 10 * _bcd(bits, 24, 3)
        frames = _bcd(bits, 0, 4) + 10 * _bcd(bits, 8, 2)
        drop = bool(bits[10])
        if hours > 23 or minutes > 59 or seconds > 59 or frames > 29:
            return None
        measured = self._measured_fps(sample_index)
        rate = classify_rate(measured, drop)
        if rate is None:
            return None
        if frames > rate.max_frame:
            return None
        if rate.drop_frame and is_drop_frame_number(hours, minutes, seconds, frames):
            return None
        parity = 0
        for bit in bits:
            parity ^= bit
        self._since_frame = 0
        self._last_sync_sample = sample_index
        return DecodedFrame(
            hours=hours,
            minutes=minutes,
            seconds=seconds,
            frames=frames,
            drop_frame=drop,
            rate=rate,
            measured_fps=measured,
            reverse=reverse,
            sample_index=sample_index,
            parity_ok=(parity == 0),
        )

    def _measured_fps(self, sample_index: int) -> float:
        period_fps = 0.0
        if self._period:
            period_fps = self.sample_rate / (self._period * 80.0)
        if self._last_sync_sample is not None:
            span = sample_index - self._last_sync_sample
            if span > 0:
                span_fps = self.sample_rate / span
                if 20.0 <= span_fps <= 35.0:
                    return span_fps
        return period_fps


def _bcd(bits: list[int], pos: int, width: int) -> int:
    value = 0
    for i in range(width):
        if bits[pos + i]:
            value |= 1 << i
    return value


def _estimate_period(intervals: list[float], sample_rate: int) -> float | None:
    """Guess the bit cell from a handful of edge gaps.

    Ones produce half-cell gaps and zeros produce full-cell gaps. The lower
    cluster is the half cell when the sync word's long run of ones is in
    view; if the audio is mostly zeros, every gap is already a full cell.
    """
    vals = sorted(v for v in intervals if v >= 2.0)
    if len(vals) < 12:
        return None
    quartile = vals[len(vals) // 4]
    shorts = [v for v in vals if v <= quartile * 1.45]
    if len(shorts) < 4:
        return None
    half = sum(shorts) / len(shorts)
    full = half * 2.0
    if _fps_ok(sample_rate / (full * 80.0)):
        return full
    # The "short" cluster was actually the full cell (few ones).
    if _fps_ok(sample_rate / (quartile * 80.0)):
        return quartile
    return None


def _fps_ok(fps: float) -> bool:
    return 20.0 <= fps <= 35.0


def _libltc_unreverse(bits: list[int]) -> list[int]:
    """Undo the byte-wise reversal libltc applies to a reverse-sync frame.

    Each of the 10 bytes is bit-reversed, then the eight data bytes are
    swapped end-for-end (the sync bytes stay in place, already bit-reversed
    back into the forward sync when the input was the reversed word).
    """
    data = bits[:]
    out = [0] * 80
    for byte in range(10):
        for bit in range(8):
            out[byte * 8 + bit] = data[byte * 8 + (7 - bit)]
    # Swap data bytes 0..7; bytes 8 and 9 are the sync word.
    body = out[:64]
    swapped: list[int] = []
    for byte in range(7, -1, -1):
        swapped.extend(body[byte * 8 : byte * 8 + 8])
    return swapped + out[64:]
