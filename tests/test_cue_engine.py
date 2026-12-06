"""Range firing: entry, overlap, jumps, re-arm, default window."""

from __future__ import annotations

from osc_cues.cues import CueEngine
from osc_cues.model import Cue, OscArg, new_id
from osc_cues.timecode import Rate, Timecode, parse_timecode


def cue(start: str, address: str, **kwargs) -> Cue:
    return Cue(
        id=kwargs.get("id", new_id()),
        enabled=kwargs.get("enabled", True),
        start=start,
        end=kwargs.get("end"),
        duration=kwargs.get("duration"),
        label=kwargs.get("label", address),
        target_id="resolume",
        address=address,
        args=[OscArg("int", 1)],
    )


def at(text: str, rate: Rate = Rate.F30) -> Timecode:
    return parse_timecode(text, rate)


def test_entry_fires_once_until_the_range_is_left() -> None:
    engine = CueEngine([cue("00:01:00:00", "/a")])
    first = engine.update(at("00:01:00:00"), discontinuity=True)
    assert [c.address for c in first] == ["/a"]
    assert engine.update(at("00:01:00:01"), False) == []
    assert engine.update(at("00:02:00:00"), False) == []
    # Past the default 15 minute window.
    assert engine.update(at("00:16:00:00"), False) == []
    again = engine.update(at("00:01:30:00"), False)
    assert [c.address for c in again] == ["/a"]


def test_overlap_latest_start_wins_and_catches_up() -> None:
    engine = CueEngine(
        [
            cue("00:00:00:00", "/a"),
            cue("00:05:00:00", "/b"),
            cue("00:10:00:00", "/c"),
        ]
    )
    assert [c.address for c in engine.update(at("00:00:00:00"), True)] == ["/a"]
    assert engine.update(at("00:04:00:00"), False) == []
    assert [c.address for c in engine.update(at("00:05:00:00"), False)] == ["/b"]
    assert [c.address for c in engine.update(at("00:10:00:00"), False)] == ["/c"]

    # Forward jump from the top into the overlap: only the latest start.
    engine.rearm()
    fired = engine.update(at("00:12:00:00"), True)
    assert [c.address for c in fired] == ["/c"]
    assert engine.update(at("00:12:00:05"), False) == []


def test_backward_jump_fires_the_range_landed_in() -> None:
    engine = CueEngine(
        [
            cue("00:00:00:00", "/a", end="00:05:00:00"),
            cue("00:05:00:00", "/b", end="00:10:00:00"),
        ]
    )
    assert [c.address for c in engine.update(at("00:06:00:00"), True)] == ["/b"]
    # Relocate backward into A. A is not still "inside" from before.
    assert [c.address for c in engine.update(at("00:02:00:00"), True)] == ["/a"]
    # Continuous step backward inside A does not send again.
    assert engine.update(at("00:01:59:00"), False) == []


def test_discontinuity_inside_the_same_range_refires() -> None:
    engine = CueEngine([cue("00:00:00:00", "/a")])
    engine.update(at("00:01:00:00"), True)
    assert engine.update(at("00:01:00:01"), False) == []
    assert [c.address for c in engine.update(at("00:03:00:00"), True)] == ["/a"]


def test_disabled_cue_is_skipped_and_tie_uses_later_row() -> None:
    engine = CueEngine(
        [
            cue("00:00:00:00", "/off", enabled=False),
            cue("00:00:00:00", "/first"),
            cue("00:00:00:00", "/second"),
        ]
    )
    assert [c.address for c in engine.update(at("00:00:01:00"), True)] == ["/second"]


def test_custom_end_and_duration_override_the_default_window() -> None:
    short = CueEngine([cue("00:00:00:00", "/short", end="00:00:10:00")])
    assert [c.address for c in short.update(at("00:00:09:29"), True)] == ["/short"]
    assert short.update(at("00:00:10:00"), False) == []

    timed = CueEngine([cue("00:00:00:00", "/dur", duration="00:00:02:00")])
    assert [c.address for c in timed.update(at("00:00:01:00"), True)] == ["/dur"]
    assert timed.update(at("00:00:02:00"), False) == []


def test_next_cue_is_the_earliest_future_start() -> None:
    engine = CueEngine(
        [
            cue("00:00:10:00", "/a"),
            cue("00:00:20:00", "/b"),
        ]
    )
    assert engine.next_cue(None, Rate.F30).address == "/a"
    assert engine.next_cue(at("00:00:10:00"), Rate.F30).address == "/b"
    assert engine.next_cue(at("00:00:20:00"), Rate.F30) is None


def test_window_is_configurable() -> None:
    engine = CueEngine([cue("01:00:00:00", "/a")], default_window="00:01:00:00")
    assert engine.winner(at("01:00:30:00")) is not None
    assert engine.winner(at("01:01:00:00")) is None
    assert engine.end_text(engine.cues[0], Rate.F30) == "01:01:00:00"
