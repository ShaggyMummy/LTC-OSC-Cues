"""LTC decoder against generated audio at each frame rate."""

from __future__ import annotations

import numpy as np
import pytest

from osc_cues.ltc import LTCDecoder
from osc_cues.ltc.encode import encode_sequence
from osc_cues.timecode import Rate, Timecode


def _expected(start: Timecode, n: int) -> list[Timecode]:
    return [start.add_frames(i) for i in range(n)]


def _decode(samples: np.ndarray, sample_rate: int, chunk: int | None = None):
    decoder = LTCDecoder(sample_rate)
    if chunk is None:
        return decoder.feed(samples)
    frames = []
    for offset in range(0, len(samples), chunk):
        frames.extend(decoder.feed(samples[offset : offset + chunk]))
    return frames


def _assert_covers(frames, start: Timecode, n: int, minimum_ratio: float) -> None:
    """Decoded frames are an in-order subset of the generated timecode."""
    expected = _expected(start, n)
    got = [(f.hours, f.minutes, f.seconds, f.frames, f.rate) for f in frames]
    exp = [(t.hours, t.minutes, t.seconds, t.frames, t.rate) for t in expected]
    assert got, "decoder returned no frames"
    # Every decoded value is one we generated, and they move forward in time.
    positions = []
    cursor = 0
    for item in got:
        while cursor < len(exp) and exp[cursor] != item:
            cursor += 1
        assert cursor < len(exp), f"unexpected timecode {item} in {got[:8]}..."
        positions.append(cursor)
        cursor += 1
    assert len(got) >= minimum_ratio * n, (
        f"only decoded {len(got)}/{n}: {got[:12]}"
    )
    assert positions == sorted(positions)


@pytest.mark.parametrize("rate", [Rate.F24, Rate.F25, Rate.F2997DF, Rate.F30])
@pytest.mark.parametrize("sample_rate", [48_000, 44_100])
def test_clean_ltc_each_rate(rate: Rate, sample_rate: int) -> None:
    start = Timecode(1, 0, 0, 0, rate)
    n = 40
    audio = encode_sequence(start, n, sample_rate, amplitude=0.6)
    frames = _decode(audio, sample_rate, chunk=1024)
    _assert_covers(frames, start, n, 0.8)
    assert all(not f.reverse for f in frames)
    assert all(f.parity_ok for f in frames)


def test_drop_frame_minute_boundary() -> None:
    rate = Rate.F2997DF
    start = Timecode(0, 0, 59, 20, rate)
    n = 20
    audio = encode_sequence(start, n, 48_000)
    frames = _decode(audio, 48_000)
    _assert_covers(frames, start, n, 0.75)
    texts = [
        Timecode(f.hours, f.minutes, f.seconds, f.frames, f.rate).format()
        for f in frames
    ]
    assert "00:01:00;02" in texts
    assert "00:01:00;00" not in texts
    assert "00:01:00;01" not in texts


def test_inverted_polarity() -> None:
    start = Timecode(0, 10, 0, 0, Rate.F25)
    n = 30
    audio = encode_sequence(start, n, 48_000, amplitude=0.4, polarity=-1.0)
    frames = _decode(audio, 48_000)
    _assert_covers(frames, start, n, 0.8)


def test_dc_offset_and_level_changes() -> None:
    start = Timecode(0, 0, 5, 0, Rate.F30)
    n = 45
    audio = encode_sequence(start, n, 48_000, amplitude=1.0)
    # Fade from very quiet up to full, then a hard cut down.
    fade = np.linspace(0.08, 1.0, audio.shape[0], dtype=np.float32)
    faded = audio * fade
    cut = audio.shape[0] // 2
    faded[cut:] *= 0.12
    faded = faded + 0.35  # DC offset
    frames = _decode(faded, 48_000, chunk=2048)
    _assert_covers(frames, start, n, 0.55)


def test_added_noise() -> None:
    rng = np.random.default_rng(7)
    start = Timecode(2, 0, 0, 0, Rate.F24)
    n = 48
    audio = encode_sequence(start, n, 48_000, amplitude=0.55)
    noisy = audio + rng.normal(0.0, 0.08, size=audio.shape).astype(np.float32)
    frames = _decode(noisy, 48_000, chunk=960)
    _assert_covers(frames, start, n, 0.7)


def test_louder_noise_still_locks_some_frames() -> None:
    rng = np.random.default_rng(11)
    start = Timecode(0, 0, 12, 0, Rate.F30)
    n = 40
    audio = encode_sequence(start, n, 48_000, amplitude=0.5)
    noisy = audio + rng.normal(0.0, 0.15, size=audio.shape).astype(np.float32)
    frames = _decode(noisy, 48_000)
    _assert_covers(frames, start, n, 0.45)


def test_reverse_playback() -> None:
    start = Timecode(0, 0, 2, 0, Rate.F30)
    n = 40
    audio = encode_sequence(start, n, 48_000, amplitude=0.7)
    backward = audio[::-1].copy()
    frames = _decode(backward, 48_000, chunk=1500)
    assert frames, "reverse audio produced no frames"
    assert all(f.reverse for f in frames)
    # Generated forward order is start .. start+n-1. Reversed audio plays
    # the last frame first, so timecode must be decreasing.
    indexes = [
        Timecode(f.hours, f.minutes, f.seconds, f.frames, f.rate).to_frame_index()
        for f in frames
    ]
    assert indexes == sorted(indexes, reverse=True)
    assert len(frames) >= int(0.6 * n)


def test_silence_then_timecode() -> None:
    start = Timecode(0, 0, 0, 0, Rate.F30)
    n = 25
    audio = encode_sequence(start, n, 48_000)
    silence = np.zeros(int(0.25 * 48_000), dtype=np.float32)
    frames = _decode(np.concatenate([silence, audio]), 48_000, chunk=1024)
    _assert_covers(frames, start, n, 0.6)
