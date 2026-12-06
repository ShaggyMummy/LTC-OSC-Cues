"""Range cue engine.

A cue is not a single frame. It owns a span of timecode: from its start until
its end, or until start + the show's default window (15 minutes unless the
show file says otherwise). While incoming timecode sits inside that span, the
cue is a candidate.

Rules, matching the way the show is actually called:

* Send a cue when timecode is inside its range and it is the winner for this
  visit. Locking on mid-range, or relocating into the middle, sends it.
* The winner is the enabled cue with the latest start time that contains the
  playhead. That is also the catch-up rule: a forward jump fires only the
  most recent cue that covers the new position, not every cue that was skipped.
* The winner is sent once per visit. Continuous play that stays on the same
  winner does not send again. Leaving the range (the winner changes, including
  to nothing) and coming back sends it again.
* A discontinuity — a jump, a fresh lock, timecode returning after a loss —
  sends the winner even if it was already the winner. Relocating the tape
  restates the clip for the section you landed in.
"""

from __future__ import annotations

from osc_cues.model import Cue
from osc_cues.timecode import Rate, Timecode, parse_timecode


class CueEngine:
    def __init__(self, cues: list[Cue], default_window: str = "00:15:00:00"):
        self.cues = cues
        self.default_window = default_window
        self._last_id: str | None = None
        self._have = False

    def rearm(self) -> None:
        """Forget the current visit so the next update sends the winner again."""
        self._last_id = None
        self._have = False

    def update(self, tc: Timecode, discontinuity: bool) -> list[Cue]:
        winner = self.winner(tc)
        winner_id = winner.id if winner else None
        send = winner is not None and (
            not self._have or discontinuity or winner_id != self._last_id
        )
        self._last_id = winner_id
        self._have = True
        return [winner] if send and winner is not None else []

    def winner(self, tc: Timecode) -> Cue | None:
        index = tc.to_frame_index()
        best: Cue | None = None
        best_key: tuple[int, int] | None = None
        for order, cue in enumerate(self.cues):
            if not cue.enabled:
                continue
            bounds = self.bounds(cue, tc.rate)
            if bounds is None:
                continue
            start, end = bounds
            if start <= index < end:
                key = (start, order)
                if best_key is None or key > best_key:
                    best = cue
                    best_key = key
        return best

    def next_cue(self, tc: Timecode | None, rate: Rate) -> Cue | None:
        """Earliest enabled cue whose start is still ahead of `tc`.

        With no timecode yet, that is simply the first cue in the show.
        """
        index = tc.to_frame_index() if tc is not None else -1
        best: Cue | None = None
        best_key: tuple[int, int] | None = None
        for order, cue in enumerate(self.cues):
            if not cue.enabled:
                continue
            bounds = self.bounds(cue, rate)
            if bounds is None:
                continue
            start, _end = bounds
            if start <= index:
                continue
            key = (start, order)
            if best_key is None or key < best_key:
                best = cue
                best_key = key
        return best

    def bounds(self, cue: Cue, rate: Rate) -> tuple[int, int] | None:
        """Half-open frame range [start, end) for this cue at `rate`."""
        try:
            start = parse_timecode(cue.start, rate).to_frame_index()
        except ValueError:
            return None
        if cue.end:
            try:
                end = parse_timecode(cue.end, rate).to_frame_index()
            except ValueError:
                end = -1
            if end > start:
                return start, end
        if cue.duration:
            try:
                duration = parse_timecode(cue.duration, rate).to_frame_index()
            except ValueError:
                duration = 0
            if duration > 0:
                return start, start + duration
        try:
            window = parse_timecode(self.default_window, rate).to_frame_index()
        except ValueError:
            window = parse_timecode("00:15:00:00", rate).to_frame_index()
        if window <= 0:
            return None
        return start, start + window

    def end_text(self, cue: Cue, rate: Rate) -> str:
        bounds = self.bounds(cue, rate)
        if bounds is None:
            return ""
        return Timecode.from_frame_index(bounds[1], rate).format()
