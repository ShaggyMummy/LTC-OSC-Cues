"""Glue between the chase clock, the cue engine, OSC, and confirmation.

The UI and the tests both talk to this object. It does not open sockets
itself; pass an `OscSender` (or a fake with the same `send` method).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from osc_cues.clock import ChaseClock, ClockEvent
from osc_cues.confirm import ConfirmationTracker, Pending
from osc_cues.cues import CueEngine
from osc_cues.model import Cue, Settings, Show, format_args, valid_osc_address
from osc_cues.oscio import OscSender
from osc_cues.timecode import Rate, Timecode, parse_offset_frames


@dataclass
class Snapshot:
    timecode: Timecode | None
    raw_timecode: Timecode | None
    rate_label: str
    locked: bool
    freewheeling: bool
    holding: bool
    lost: bool
    ejected: bool
    direction: int
    active_id: str | None
    next_id: str | None
    status: dict[str, str] = field(default_factory=dict)


class Runtime:
    def __init__(self, show: Show, sender: OscSender | None = None):
        self.show = show
        self.sender = sender or OscSender()
        self.clock = ChaseClock()
        self.engine = CueEngine(show.cues, show.settings.default_window)
        self.confirm = ConfirmationTracker(show.settings.confirm_timeout_ms / 1000.0)
        self.messages: list[str] = []
        self.rx_messages: list[tuple[str, tuple]] = []
        self.ejected = False
        self._ejected_for_loss = False
        self._offset_key: tuple[str, Rate] | None = None
        self._seen_rate: Rate | None = None
        self._loss_coerced = False
        self.apply_settings(show.settings)

    def log(self, level: str, message: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        self.messages.append(f"{stamp}  {level.upper():5}  {message}")
        if len(self.messages) > 1000:
            del self.messages[:200]

    def apply_settings(self, settings: Settings) -> None:
        self.show.settings = settings
        self.clock.freewheel_s = max(0.0, settings.freewheel_ms / 1000.0)
        loss = max(0.0, settings.loss_timeout_ms / 1000.0)
        if loss <= self.clock.freewheel_s:
            loss = self.clock.freewheel_s + 0.05
            if not self._loss_coerced:
                self.log("warn", "Loss timeout must be longer than freewheel; it was raised")
                self._loss_coerced = True
        else:
            self._loss_coerced = False
        self.clock.loss_s = loss
        self.clock.jump_tolerance = max(0, int(settings.jump_tolerance_frames))
        self.confirm.timeout_s = max(0.05, settings.confirm_timeout_ms / 1000.0)
        self.engine.default_window = settings.default_window or "00:15:00:00"
        self._offset_key = None

    def load_show(self, show: Show, now: float) -> None:
        self.show = show
        self.engine.cues = show.cues
        self.engine.default_window = show.settings.default_window
        self.confirm.pending.clear()
        self.confirm.status.clear()
        self.apply_settings(show.settings)
        self.engine.rearm()
        self.log("info", "Show loaded")
        if self.clock.locked and self.clock.timecode is not None:
            for cue in self.engine.update(self.clock.timecode, True):
                self._fire(cue, now, manual=False)

    def ingest(
        self,
        tc: Timecode,
        now: float,
        *,
        trusted: bool = False,
        reverse: bool = False,
    ) -> None:
        self._apply_offset(tc.rate)
        if tc.rate != self._seen_rate:
            self._seen_rate = tc.rate
            self.log("info", f"Timecode rate {tc.rate.label}")
        for event in self.clock.submit(tc, now, trusted=trusted, reverse=reverse):
            self._handle(event, now)

    def poll(self, now: float) -> None:
        for event in self.clock.poll(now):
            self._handle(event, now)
        failed = self.confirm.poll(now, self._resend)
        for cue_id in failed:
            cue = self._cue(cue_id)
            name = cue.label if cue and cue.label else cue_id
            self.log("error", f"UNCONFIRMED {name}")

    def hold(self, now: float) -> None:
        self.clock.hold(now)

    def receive_osc(self, address: str, args: tuple | list, now: float) -> None:
        payload = tuple(args)
        self.rx_messages.append((address, payload))
        if len(self.rx_messages) > 80:
            del self.rx_messages[:40]
        rendered = " ".join(repr(item) for item in payload)
        self.log("rx", f"RX {address} {rendered}".rstrip())
        cue_id = self.confirm.receive(address, payload)
        if cue_id:
            cue = self._cue(cue_id)
            name = cue.label if cue and cue.label else cue_id
            self.log("info", f"CONFIRMED {name}")

    def manual_fire(self, cue_id: str, now: float) -> None:
        cue = self._cue(cue_id)
        if cue is None:
            return
        self._fire(cue, now, manual=True)

    def panic(self, now: float) -> None:
        """Manual eject. Does not re-arm the current range, so the clip stays down."""
        self._send_ejects(now, "manual panic")
        self.ejected = True
        self.log("error", "PANIC eject")

    def test_target(self, target_id: str) -> None:
        target = self._target(target_id)
        if target is None:
            self.log("error", "Test send: target not found")
            return
        try:
            self.sender.send(target.host, target.port, "/osc-cues/test", [target.name])
        except OSError as exc:
            self.log("error", f"Test send failed: {exc}")
            return
        self.log("info", f"TEST -> {target.name} {target.host}:{target.port} /osc-cues/test")

    def snapshot(self, rate: Rate) -> Snapshot:
        tc = self.clock.timecode
        active = self.engine.winner(tc) if tc is not None else None
        nxt = self.engine.next_cue(tc, tc.rate if tc is not None else rate)
        label = tc.rate.label if tc is not None else ""
        return Snapshot(
            timecode=tc,
            raw_timecode=self.clock.raw,
            rate_label=label,
            locked=self.clock.locked,
            freewheeling=self.clock.freewheeling,
            holding=self.clock.holding,
            lost=self.clock.lost,
            ejected=self.ejected,
            direction=self.clock.direction,
            active_id=active.id if active else None,
            next_id=nxt.id if nxt else None,
            status=dict(self.confirm.status),
        )

    def _apply_offset(self, rate: Rate) -> None:
        text = self.show.settings.timecode_offset.strip() or "00:00:00:00"
        key = (text, rate)
        if key == self._offset_key:
            return
        try:
            self.clock.offset_frames = parse_offset_frames(text, rate)
        except ValueError:
            self.clock.offset_frames = 0
            self.log("error", f"Bad timecode offset {text!r}; using 0")
        self._offset_key = key

    def _handle(self, event: ClockEvent, now: float) -> None:
        if event.kind == "lost":
            self._on_loss(now)
            return
        if event.kind == "returned":
            self._ejected_for_loss = False
            self.engine.rearm()
            self.log("info", "Timecode returned")
            return
        if event.kind == "position" and event.timecode is not None:
            for cue in self.engine.update(event.timecode, event.discontinuity):
                self._fire(cue, now, manual=False)

    def _on_loss(self, now: float) -> None:
        if self._ejected_for_loss:
            return
        self._ejected_for_loss = True
        if self.show.settings.eject_enabled:
            self._send_ejects(now, "timecode lost")
            self.ejected = True
            self.log("error", "TC LOST - EJECTED")
        else:
            self.log("error", "TC LOST")

    def _fire(self, cue: Cue, now: float, manual: bool) -> None:
        target = self._target(cue.target_id)
        name = cue.label or cue.id
        if target is None:
            self.confirm.mark(cue.id, "unconfirmed")
            self.log("error", f"UNCONFIRMED {name} (no target)")
            return
        if not valid_osc_address(cue.address):
            self.confirm.mark(cue.id, "unconfirmed")
            self.log("error", f"UNCONFIRMED {name} (bad address {cue.address})")
            return
        values = [arg.as_osc() for arg in cue.args]
        try:
            self.sender.send(target.host, int(target.port), cue.address, values)
        except OSError as exc:
            self.confirm.mark(cue.id, "unconfirmed")
            self.log("error", f"UNCONFIRMED {name} (send failed: {exc})")
            return
        self.ejected = False
        where = self.clock.timecode.format() if self.clock.timecode else "--:--:--:--"
        verb = "MANUAL" if manual else "FIRE"
        args_text = format_args(cue.args)
        if target.expect_confirmation:
            retries = (
                cue.retry_count
                if cue.retry_count is not None
                else self.show.settings.default_retry_count
            )
            self.confirm.expect(cue, target, values, now, int(retries))
            self.log("info", f"{verb} {where}  {name}  -> {target.name} {cue.address} {args_text}")
        else:
            # Protokol and other listen-only targets never echo. "sent" means
            # the datagram went out; it must not age into UNCONFIRMED.
            self.confirm.mark(cue.id, "sent")
            self.log(
                "info",
                f"{verb} {where}  {name}  -> {target.name} {cue.address} {args_text} (sent)",
            )

    def _resend(self, pending: Pending) -> None:
        try:
            self.sender.send(pending.host, pending.port, pending.address, pending.values)
        except OSError as exc:
            self.log("error", f"Retry send failed for {pending.label}: {exc}")
            return
        self.log("warn", f"RETRY {pending.label} ({pending.retries_left} left)")

    def _send_ejects(self, now: float, reason: str) -> None:
        del now
        messages = self.show.settings.eject_messages
        if not messages:
            self.log("warn", f"Eject ({reason}) requested but the eject list is empty")
            return
        for message in messages:
            target = self._target(message.target_id)
            if target is None:
                self.log("error", f"Eject ({reason}): target missing")
                continue
            values = [arg.as_osc() for arg in message.args]
            try:
                self.sender.send(target.host, int(target.port), message.address, values)
            except OSError as exc:
                self.log("error", f"Eject send failed: {exc}")
                continue
            self.log(
                "error",
                f"EJECT ({reason}) -> {target.name} {message.address} {format_args(message.args)}",
            )

    def _target(self, target_id: str):
        for target in self.show.targets:
            if target.id == target_id:
                return target
        return None

    def _cue(self, cue_id: str) -> Cue | None:
        for cue in self.show.cues:
            if cue.id == cue_id:
                return cue
        return None
