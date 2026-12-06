"""SMPTE 12M LTC encoder.

Used by the WAV generator and by the decoder tests. The bit layout matches
libltc / SMPTE ST 12-1:

    0-3    frame units          32-35  minutes units
    8-9    frame tens           40-42  minutes tens
    10     drop-frame flag      43     BGF0 (24/30 fps)
    11     color-frame flag     48-51  hours units
    16-19  seconds units        56-57  hours tens
    24-26  seconds tens         64-79  sync 0011111111111101
    27     parity (24/30 fps)   59     parity (25 fps)

User bits are left clear. The parity bit is chosen so the 80-bit word has
an even number of ones (XOR of every bit is 0), which keeps the biphase
polarity of the sync word stable.

Biphase-mark: every bit cell starts with a level transition. A 1 has a
second transition halfway through the cell; a 0 does not.
"""

from __future__ import annotations

import argparse
import wave
from pathlib import Path

import numpy as np

from osc_cues.timecode import Rate, Timecode, iround, parse_timecode

# Transmission order, bit 64 first. This is 0x3FFD in the decoder shift register.
SYNC_BITS: tuple[int, ...] = (0, 0, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 0, 1)


def _put(bits: list[int], pos: int, value: int, width: int) -> None:
    for i in range(width):
        bits[pos + i] = (value >> i) & 1


def encode_frame_bits(
    hours: int,
    minutes: int,
    seconds: int,
    frames: int,
    rate: Rate,
) -> list[int]:
    """Pack one 80-bit LTC word, LSB of each BCD digit first."""
    bits = [0] * 80
    _put(bits, 0, frames % 10, 4)
    _put(bits, 8, frames // 10, 2)
    bits[10] = 1 if rate.drop_frame else 0
    _put(bits, 16, seconds % 10, 4)
    _put(bits, 24, seconds // 10, 3)
    _put(bits, 32, minutes % 10, 4)
    _put(bits, 40, minutes // 10, 3)
    _put(bits, 48, hours % 10, 4)
    _put(bits, 56, hours // 10, 2)
    for i, bit in enumerate(SYNC_BITS):
        bits[64 + i] = bit
    _apply_parity(bits, rate)
    return bits


def _apply_parity(bits: list[int], rate: Rate) -> None:
    # 25 fps stores the biphase parity on bit 59; 24 and 30 fps use bit 27.
    parity_bit = 59 if rate is Rate.F25 else 27
    bits[parity_bit] = 0
    parity = 0
    for bit in bits:
        parity ^= bit
    bits[parity_bit] = parity


def encode_bits(
    bits: list[int],
    sample_rate: int,
    fps: float,
    amplitude: float = 0.5,
    polarity: float = 1.0,
) -> np.ndarray:
    """Render one or more LTC words as a float32 biphase waveform in -1..1."""
    samples_per_bit = sample_rate / (fps * 80.0)
    total = int(round(len(bits) * samples_per_bit))
    out = np.zeros(total, dtype=np.float32)
    # First transition of the frame lands on `polarity`.
    level = -float(polarity) * float(amplitude)
    cursor = 0.0
    write = 0
    for bit in bits:
        cursor_end = cursor + samples_per_bit
        mid = cursor + samples_per_bit * 0.5
        level = -level
        mid_i = int(round(mid))
        end_i = int(round(cursor_end))
        if mid_i > write:
            out[write:mid_i] = level
        if bit:
            level = -level
        if end_i > max(mid_i, write):
            out[max(mid_i, write) : end_i] = level
        write = max(write, end_i)
        cursor = cursor_end
    if write < total and total:
        out[write:] = level
    return out


def encode_sequence(
    start: Timecode,
    n_frames: int,
    sample_rate: int,
    amplitude: float = 0.5,
    polarity: float = 1.0,
) -> np.ndarray:
    """Encode `n_frames` of LTC beginning at `start`, incrementing one frame at a time."""
    if n_frames <= 0:
        return np.zeros(0, dtype=np.float32)
    chunks: list[np.ndarray] = []
    tc = start
    for _ in range(n_frames):
        bits = encode_frame_bits(tc.hours, tc.minutes, tc.seconds, tc.frames, tc.rate)
        chunks.append(
            encode_bits(bits, sample_rate, tc.rate.nominal, amplitude, polarity)
        )
        tc = tc.add_frames(1)
    return np.concatenate(chunks)


def write_wav(path: str | Path, samples: np.ndarray, sample_rate: int) -> None:
    pcm = np.clip(samples.astype(np.float64), -1.0, 1.0)
    ints = (pcm * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(int(sample_rate))
        handle.writeframes(ints.tobytes())


def main(argv: list[str] | None = None) -> None:
    """Write a WAV of LTC. `python -m osc_cues.ltc.encode -o ltc.wav`."""
    parser = argparse.ArgumentParser(description="Generate an SMPTE LTC WAV file")
    parser.add_argument("-o", "--output", required=True, help="Output .wav path")
    parser.add_argument("--start", default="01:00:00:00", help="Start timecode HH:MM:SS:FF")
    parser.add_argument(
        "--fps",
        default="30",
        help="24, 25, 29.97df, or 30",
    )
    parser.add_argument("--duration", type=float, default=10.0, help="Length in seconds")
    parser.add_argument("--samplerate", type=int, default=48000)
    parser.add_argument("--amplitude", type=float, default=0.5)
    parser.add_argument("--invert", action="store_true", help="Flip waveform polarity")
    parser.add_argument(
        "--reverse",
        action="store_true",
        help="Time-reverse the audio, as if the tape were rewinding",
    )
    parser.add_argument(
        "--lead-in",
        type=float,
        default=0.0,
        help="Seconds of silence before the LTC",
    )
    args = parser.parse_args(argv)
    rate = Rate.parse(args.fps)
    start = parse_timecode(args.start, rate)
    n_frames = max(1, iround(args.duration * rate.nominal))
    audio = encode_sequence(
        start,
        n_frames,
        args.samplerate,
        amplitude=args.amplitude,
        polarity=-1.0 if args.invert else 1.0,
    )
    if args.lead_in > 0:
        silence = np.zeros(int(args.lead_in * args.samplerate), dtype=np.float32)
        audio = np.concatenate([silence, audio])
    if args.reverse:
        audio = audio[::-1].copy()
    write_wav(args.output, audio, args.samplerate)
    end = start.add_frames(n_frames - 1)
    print(
        f"Wrote {args.output}: {n_frames} frames at {rate.label} "
        f"from {start.format()} to {end.format()} ({args.samplerate} Hz)"
    )


if __name__ == "__main__":
    main()
