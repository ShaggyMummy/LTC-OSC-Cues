"""Timecode arithmetic, drop-frame conversion, and parsing."""

from __future__ import annotations

import pytest

from osc_cues.timecode import (
    Rate,
    Timecode,
    classify_rate,
    frames_per_day,
    parse_offset_frames,
    parse_timecode,
)


def test_non_drop_roundtrip() -> None:
    rate = Rate.F30
    tc = Timecode(1, 2, 3, 4, rate)
    assert Timecode.from_frame_index(tc.to_frame_index(), rate) == tc
    assert tc.format() == "01:02:03:04"


def test_add_frames_rolls_seconds() -> None:
    tc = Timecode(0, 0, 0, 29, Rate.F30).add_frames(1)
    assert tc.format() == "00:00:01:00"


def test_drop_frame_known_values() -> None:
    rate = Rate.F2997DF
    assert Timecode(0, 0, 0, 0, rate).to_frame_index() == 0
    # First skipped numbers are 00:01:00;00 and ;01, so ;02 is frame 1800.
    assert Timecode(0, 1, 0, 2, rate).to_frame_index() == 1800
    assert Timecode(0, 10, 0, 0, rate).to_frame_index() == 17982
    assert Timecode(1, 0, 0, 0, rate).to_frame_index() == 107892
    assert frames_per_day(rate) == 2_589_408


def test_drop_frame_skips_at_minute_boundary() -> None:
    start = Timecode(0, 0, 59, 28, Rate.F2997DF)
    got = [start.add_frames(i).format() for i in range(6)]
    assert got == [
        "00:00:59;28",
        "00:00:59;29",
        "00:01:00;02",
        "00:01:00;03",
        "00:01:00;04",
        "00:01:00;05",
    ]


def test_tenth_minute_does_not_drop() -> None:
    start = Timecode(0, 9, 59, 28, Rate.F2997DF)
    got = [start.add_frames(i).format() for i in range(4)]
    assert got == [
        "00:09:59;28",
        "00:09:59;29",
        "00:10:00;00",
        "00:10:00;01",
    ]


def test_parse_and_offset() -> None:
    tc = parse_timecode("01:02:03;04", Rate.F2997DF)
    assert tc.frames == 4
    assert parse_offset_frames("-00:00:01:00", Rate.F30) == -30
    assert parse_offset_frames("+00:00:00:02", Rate.F24) == 2
    with pytest.raises(ValueError):
        parse_timecode("00:01:00:00", Rate.F2997DF)
    with pytest.raises(ValueError):
        parse_timecode("00:00:00:24", Rate.F24)


def test_classify_rate() -> None:
    assert classify_rate(24.0, False) is Rate.F24
    assert classify_rate(25.0, False) is Rate.F25
    assert classify_rate(29.97, True) is Rate.F2997DF
    assert classify_rate(30.0, False) is Rate.F30
    assert classify_rate(29.97, False) is Rate.F30
    assert classify_rate(10.0, False) is None


def test_day_wrap_clamps_rather_than_wrapping_the_clock_display() -> None:
    # Negative indexes clamp at midnight so a small negative offset at 0
    # does not jump to the end of the day.
    assert Timecode.from_frame_index(-5, Rate.F30).format() == "00:00:00:00"
