"""Internal timecode generator for rehearsal with no audio feed."""

from __future__ import annotations

from osc_cues.timecode import Rate, Timecode, iround, parse_timecode


class TimecodeGenerator:
    def __init__(self, rate: Rate):
        self.rate = rate
        self.index = 0
        self.playing = False
        self.speed = 1.0
        self._anchor_now: float | None = None
        self._anchor_index = 0

    def timecode(self) -> Timecode:
        return Timecode.from_frame_index(self.index, self.rate)

    def set_rate(self, rate: Rate) -> None:
        current = self.timecode().format().replace(";", ":")
        self.rate = rate
        try:
            self.index = parse_timecode(current, rate).to_frame_index()
        except ValueError:
            self.index = 0
        self._reanchor()

    def locate(self, tc: Timecode) -> None:
        self.rate = tc.rate
        self.index = tc.to_frame_index()
        self._reanchor()

    def play(self, now: float) -> None:
        self.playing = True
        self._anchor_now = now
        self._anchor_index = self.index

    def stop(self) -> None:
        if self.playing and self._anchor_now is not None:
            # Freeze on the last computed frame. The caller passes `now` via poll.
            pass
        self.playing = False
        self._anchor_now = None

    def set_speed(self, speed: float, now: float) -> None:
        if self.playing:
            self.poll(now)
            self._anchor_now = now
            self._anchor_index = self.index
        self.speed = speed

    def poll(self, now: float) -> Timecode | None:
        if not self.playing:
            return None
        if self._anchor_now is None:
            self._anchor_now = now
            self._anchor_index = self.index
        elapsed = (now - self._anchor_now) * self.speed
        self.index = self._anchor_index + iround(elapsed * self.rate.nominal)
        return self.timecode()

    def _reanchor(self) -> None:
        self._anchor_now = None
        self._anchor_index = self.index
