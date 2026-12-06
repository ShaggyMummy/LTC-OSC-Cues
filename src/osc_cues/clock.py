"""Chase clock.

Incoming LTC is turned into a show position. Short dropouts (the freewheel
window) keep the clock running at the last rate and direction so cues still
happen on time. A longer dropout, the loss timeout, is reported once so the
runtime can eject clips. The two windows are separate: freewheel is a brief
excuse for a missing frame, loss means the timecode is actually gone.

A step that does not match elapsed time is a relocate. Untrusted audio (the
decoder) must see a second frame that continues the new position before the
clock follows it, so a single bad decode cannot fire a cue. The internal
generator is trusted and is followed immediately.
"""

from __future__ import annotations

from dataclasses import dataclass

from osc_cues.timecode import Rate, Timecode, clamp_index, frames_per_day, iround


@dataclass
class ClockEvent:
    kind: str  # "position", "lost", "returned"
    timecode: Timecode | None = None
    raw: Timecode | None = None
    discontinuity: bool = False
    freewheeling: bool = False
    direction: int = 0


class ChaseClock:
    def __init__(
        self,
        freewheel_s: float = 0.5,
        loss_s: float = 2.0,
        jump_tolerance: int = 8,
        offset_frames: int = 0,
    ):
        self.freewheel_s = freewheel_s
        self.loss_s = loss_s
        self.jump_tolerance = jump_tolerance
        self.offset_frames = offset_frames
        self.reset()

    def reset(self) -> None:
        self.locked = False
        self.freewheeling = False
        self.holding = False
        self.lost = False
        self.direction = 0
        self.timecode: Timecode | None = None
        self.raw: Timecode | None = None
        self._real_index: int | None = None
        self._real_now: float | None = None
        self._rate: Rate | None = None
        self._last_emit: int | None = None
        self._lock_run = 0
        self._candidate: tuple | None = None
        self._pending: tuple | None = None
        self._loss_announced = False

    def submit(
        self,
        tc: Timecode,
        now: float,
        *,
        trusted: bool = False,
        reverse: bool = False,
    ) -> list[ClockEvent]:
        """Ingest one timecode sample. `reverse` is informational; motion comes from the numbers."""
        del reverse  # direction is taken from the frame sequence, which is unambiguous
        rate = tc.rate
        index = clamp_index(tc.to_frame_index() + self.offset_frames, rate)
        show = Timecode.from_frame_index(index, rate)
        if trusted or self.locked:
            if not trusted:
                return self._measured(show, tc, index, now)
            return self._accept(show, tc, index, now)
        return self._acquire(show, tc, index, now)

    def poll(self, now: float) -> list[ClockEvent]:
        """Advance freewheel or announce loss. Call this from the UI timer.

        A late poll still runs the freewheel horizon (so a cue inside that
        window is not skipped) before the loss timeout is allowed to fire.
        """
        if self._real_now is None or self._real_index is None or self._rate is None:
            return []
        if self._loss_announced:
            return []
        gap = now - self._real_now
        if gap < 0:
            return []
        frame_period = 1.0 / self._rate.nominal
        events: list[ClockEvent] = []
        if gap > 2.5 * frame_period and self.direction != 0 and not self.lost:
            horizon = self._real_now + self.freewheel_s
            events.extend(self._freewheel(min(now, horizon)))
        loss_at = max(self.loss_s, self.freewheel_s + 0.05)
        if gap <= 2.5 * frame_period or gap <= self.freewheel_s:
            return events
        if gap <= loss_at:
            self.freewheeling = False
            self.holding = True
            return events
        self._loss_announced = True
        self.lost = True
        self.locked = False
        self.freewheeling = False
        self.holding = False
        self._pending = None
        self._candidate = None
        self._lock_run = 0
        events.append(ClockEvent("lost", self.timecode, self.raw, False, False, 0))
        return events

    def hold(self, now: float) -> None:
        """A paused, trusted source (the test generator) is still present.

        Refresh the watchdog and do not extrapolate. A real loss leaves the
        clock alone so the loss timeout can still expire.
        """
        if self.lost or self._real_now is None:
            return
        self.direction = 0
        self._real_now = now
        self.freewheeling = False
        self.holding = False

    def _acquire(self, show: Timecode, raw: Timecode, index: int, now: float) -> list[ClockEvent]:
        """Require two consistent frames before the first lock."""
        rate = show.rate
        if self._candidate is None:
            self._candidate = (index, now)
            self._lock_run = 1
            return []
        prev_index, prev_now = self._candidate
        if _matches(prev_index, prev_now, index, now, rate, self.jump_tolerance):
            self._lock_run += 1
        else:
            self._candidate = (index, now)
            self._lock_run = 1
            return []
        self._candidate = (index, now)
        if self._lock_run < 2:
            return []
        # Seed the anchor one step back so _accept sees ordinary motion,
        # then force discontinuity: locking on mid-roll is a locate.
        self._real_index = prev_index
        self._real_now = prev_now
        self._rate = rate
        self._last_emit = None
        events = self._accept(show, raw, index, now)
        # _accept already emits "returned" if this lock ends a loss.
        # Force discontinuity so the containing cue fires on the first good lock.
        for event in events:
            if event.kind == "position":
                event.discontinuity = True
        return events

    def _measured(self, show: Timecode, raw: Timecode, index: int, now: float) -> list[ClockEvent]:
        rate = show.rate
        if not self.locked:
            return self._acquire(show, raw, index, now)
        if self._pending is not None:
            pending_index, pending_now = self._pending
            if _matches(pending_index, pending_now, index, now, rate, self.jump_tolerance):
                self._pending = None
                return self._accept(show, raw, index, now)
            if not self._is_jump(index, now, rate):
                self._pending = None
            else:
                self._pending = (index, now)
                return []
        if self._is_jump(index, now, rate):
            self._pending = (index, now)
            return []
        return self._accept(show, raw, index, now)

    def _accept(self, show: Timecode, raw: Timecode, index: int, now: float) -> list[ClockEvent]:
        rate = show.rate
        first = self._real_index is None
        jump = False if first else self._is_jump(index, now, rate)
        # A fresh lock or a relocate does not freewheel until the next real
        # step shows which way the tape is moving. A repeated frame keeps
        # the direction we already had.
        if first or jump:
            direction = 0
        else:
            delta = _unwrap(index - (self._real_index or 0), rate)
            if delta > 0:
                direction = 1
            elif delta < 0:
                direction = -1
            else:
                direction = self.direction
        was_lost = self.lost or self._loss_announced
        self.lost = False
        self._loss_announced = False
        self.locked = True
        self.freewheeling = False
        self.holding = False
        self._pending = None
        self._real_index = index
        self._real_now = now
        self._rate = rate
        self.direction = direction
        events: list[ClockEvent] = []
        if was_lost:
            events.append(ClockEvent("returned", show, raw, True, False, direction))
        disc = first or jump or was_lost
        if disc or index != self._last_emit:
            self.timecode = show
            self.raw = raw
            self._last_emit = index
            events.append(ClockEvent("position", show, raw, disc, False, direction))
        else:
            self.timecode = show
            self.raw = raw
        return events

    def _is_jump(self, index: int, now: float, rate: Rate) -> bool:
        if self._real_index is None or self._real_now is None:
            return False
        return not _matches(self._real_index, self._real_now, index, now, rate, self.jump_tolerance)

    def _freewheel(self, now: float) -> list[ClockEvent]:
        assert self._rate is not None and self._real_index is not None and self._real_now is not None
        rate = self._rate
        adv = iround((now - self._real_now) * rate.nominal) * self.direction
        target = clamp_index(self._real_index + adv, rate)
        if self._last_emit is None:
            self._last_emit = self._real_index
        self.freewheeling = True
        self.holding = False
        if target == self._last_emit:
            return []
        step = 1 if self.direction > 0 else -1
        events: list[ClockEvent] = []
        cursor = self._last_emit
        limit = int(self.freewheel_s * rate.nominal) + 3
        for _ in range(limit):
            if cursor == target:
                break
            nxt = clamp_index(cursor + step, rate)
            if nxt == cursor:
                break
            cursor = nxt
            show = Timecode.from_frame_index(cursor, rate)
            self.timecode = show
            self._last_emit = cursor
            events.append(ClockEvent("position", show, self.raw, False, True, self.direction))
        return events


def _unwrap(delta: int, rate: Rate) -> int:
    day = frames_per_day(rate)
    if delta > day // 2:
        return delta - day
    if delta < -(day // 2):
        return delta + day
    return delta


def _matches(
    index_a: int,
    now_a: float,
    index_b: int,
    now_b: float,
    rate: Rate,
    tolerance: int,
) -> bool:
    """True when the step from A to B is what realtime playback would have done."""
    dt = max(0.0, now_b - now_a)
    expected = dt * rate.nominal
    delta = _unwrap(index_b - index_a, rate)
    return abs(abs(delta) - expected) <= tolerance
