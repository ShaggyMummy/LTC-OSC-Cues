"""Freewheel, loss eject, confirmation, and relocate behavior through Runtime."""

from __future__ import annotations

from osc_cues.model import Cue, OscArg, default_show, new_id
from osc_cues.runtime import Runtime
from osc_cues.timecode import Rate, Timecode


class FakeSender:
    def __init__(self) -> None:
        self.sent: list[tuple] = []

    def send(self, host, port, address, args) -> None:
        self.sent.append((host, int(port), address, list(args)))


def _cue(start: str, address: str, **kwargs) -> Cue:
    return Cue(
        id=kwargs.get("id", new_id()),
        enabled=True,
        start=start,
        end=kwargs.get("end"),
        label=kwargs.get("label", address),
        target_id="resolume",
        address=address,
        args=kwargs.get("args", [OscArg("int", 1)]),
        retry_count=kwargs.get("retry_count"),
    )


def _at(frame: int) -> Timecode:
    return Timecode.from_frame_index(frame, Rate.F30)


def _runtime(*cues: Cue, **settings):
    show = default_show()
    show.cues.extend(cues)
    for key, value in settings.items():
        setattr(show.settings, key, value)
    sender = FakeSender()
    return Runtime(show, sender), sender


def _addresses(sender: FakeSender) -> list[str]:
    return [item[2] for item in sender.sent]


def test_freewheel_fires_cue_then_loss_ejects_once() -> None:
    runtime, sender = _runtime(
        _cue("00:00:00:10", "/inside"),
        _cue("00:00:01:10", "/too-far"),
    )
    runtime.ingest(_at(0), 0.0, trusted=True)
    runtime.ingest(_at(1), 1 / 30, trusted=True)
    # One poll well past the loss timeout. Freewheel still covers the first
    # 500 ms (the /inside cue) and then ejects. /too-far is outside that window.
    runtime.poll(1 / 30 + 2.2)
    assert _addresses(sender).count("/inside") == 1
    assert "/too-far" not in _addresses(sender)
    assert _addresses(sender).count("/composition/disconnectall") == 1
    assert any("TC LOST - EJECTED" in line for line in runtime.messages)
    runtime.poll(10)
    assert _addresses(sender).count("/composition/disconnectall") == 1


def test_short_dropout_does_not_eject() -> None:
    runtime, sender = _runtime(_cue("00:00:00:08", "/inside"))
    runtime.ingest(_at(0), 0.0, trusted=True)
    runtime.ingest(_at(1), 1 / 30, trusted=True)
    runtime.poll(1 / 30 + 0.30)
    assert "/inside" in _addresses(sender)
    assert "/composition/disconnectall" not in _addresses(sender)
    assert not runtime.clock.lost
    # Signal returns on the frame freewheel already reached: no second fire, no eject.
    runtime.ingest(_at(runtime.clock.timecode.to_frame_index()), 1 / 30 + 0.30, trusted=True)
    runtime.poll(1 / 30 + 0.40)
    assert _addresses(sender).count("/inside") == 1
    assert "/composition/disconnectall" not in _addresses(sender)


def test_hold_between_freewheel_and_loss_does_not_keep_chasing() -> None:
    runtime, sender = _runtime(_cue("00:00:01:00", "/later"))
    runtime.ingest(_at(0), 0.0, trusted=True)
    runtime.ingest(_at(1), 1 / 30, trusted=True)
    runtime.poll(1 / 30 + 1.0)
    assert runtime.clock.holding
    assert not runtime.clock.lost
    assert "/later" not in _addresses(sender)
    assert "/composition/disconnectall" not in _addresses(sender)


def test_loss_return_refires_the_range_that_contains_timecode() -> None:
    runtime, sender = _runtime(
        _cue("00:00:00:00", "/a", end="00:00:10:00"),
        _cue("00:00:10:00", "/b", end="00:00:20:00"),
    )
    runtime.ingest(_at(5), 0.0, trusted=True)
    assert _addresses(sender) == ["/a"]
    runtime.poll(2.5)
    assert runtime.ejected
    assert "/composition/disconnectall" in _addresses(sender)
    # Timecode comes back inside B. The loss re-arms, so B is sent even
    # though this is a fresh lock rather than a continuous play-through.
    runtime.ingest(_at(12 * 30), 3.0, trusted=True)
    assert _addresses(sender).count("/b") == 1
    assert not runtime.ejected
    # A later loss can eject again.
    runtime.hold(3.0)
    runtime.poll(3.0 + 2.5)
    assert _addresses(sender).count("/composition/disconnectall") == 2


def test_eject_can_be_disabled() -> None:
    runtime, sender = _runtime(_cue("00:00:00:00", "/a"), eject_enabled=False)
    runtime.ingest(_at(0), 0.0, trusted=True)
    runtime.poll(3.0)
    assert "/composition/disconnectall" not in _addresses(sender)
    assert any("TC LOST" in line for line in runtime.messages)
    assert not runtime.ejected


def test_manual_panic_does_not_immediately_refire() -> None:
    runtime, sender = _runtime(_cue("00:00:00:00", "/a"))
    runtime.ingest(_at(10), 0.0, trusted=True)
    runtime.ingest(_at(11), 1 / 30, trusted=True)
    assert _addresses(sender).count("/a") == 1
    runtime.panic(1 / 30)
    assert runtime.ejected
    runtime.ingest(_at(12), 2 / 30, trusted=True)
    assert _addresses(sender).count("/a") == 1
    # A relocate inside the same window states the cue again.
    runtime.ingest(_at(80), 3 / 30, trusted=True)
    assert _addresses(sender).count("/a") == 2
    assert not runtime.ejected


def test_untrusted_glitch_does_not_fire_and_a_real_jump_does() -> None:
    runtime, sender = _runtime(
        _cue("00:00:00:00", "/early", end="00:00:02:00"),
        _cue("00:01:00:00", "/late"),
    )
    for frame, t in ((0, 0.0), (1, 1 / 30), (2, 2 / 30)):
        runtime.ingest(_at(frame), t, trusted=False)
    assert _addresses(sender) == ["/early"]
    # One absurd frame, then the real stream continues.
    runtime.ingest(_at(30 * 60), 3 / 30, trusted=False)
    runtime.ingest(_at(3), 4 / 30, trusted=False)
    assert "/late" not in _addresses(sender)
    assert runtime.clock.timecode.to_frame_index() == 3
    # A jump that sticks for two frames catches up to the later cue only.
    base = 4 / 30
    runtime.ingest(_at(30 * 60), base + 1 / 30, trusted=False)
    runtime.ingest(_at(30 * 60 + 1), base + 2 / 30, trusted=False)
    assert "/late" in _addresses(sender)
    assert _addresses(sender).count("/early") == 1


def test_forward_jump_fires_only_the_latest_covering_cue() -> None:
    runtime, sender = _runtime(
        _cue("00:00:00:00", "/a"),
        _cue("00:05:00:00", "/b"),
        _cue("00:10:00:00", "/c"),
    )
    runtime.ingest(_at(0), 0.0, trusted=True)
    runtime.ingest(_at(12 * 60 * 30), 1 / 30, trusted=True)
    assert "/a" in _addresses(sender)
    assert "/b" not in _addresses(sender)
    assert "/c" in _addresses(sender)


def test_confirmation_match_timeout_and_retry() -> None:
    runtime, sender = _runtime(
        _cue("00:00:00:00", "/match", args=[OscArg("int", 1)]),
    )
    runtime.ingest(_at(0), 0.0, trusted=True)
    assert runtime.confirm.state(runtime.show.cues[0].id) == "pending"
    # A different payload does not confirm.
    runtime.receive_osc("/match", [2], 0.1)
    assert runtime.confirm.state(runtime.show.cues[0].id) == "pending"
    # Numeric echo of the same value does, even as a float.
    runtime.receive_osc("/match", [1.0], 0.2)
    assert runtime.confirm.state(runtime.show.cues[0].id) == "confirmed"
    assert any("CONFIRMED" in line for line in runtime.messages)
    assert any(line.split()[1] == "RX" or "  RX " in line for line in runtime.messages)

    # Second cue: timeout with no retry.
    runtime.show.cues[0].address = "/quiet"
    runtime.show.cues[0].id = "quiet"
    runtime.engine.rearm()
    runtime.ingest(_at(10), 1.0, trusted=True)
    runtime.hold(1.6)
    runtime.poll(1.6)
    assert runtime.confirm.state("quiet") == "unconfirmed"
    assert any("UNCONFIRMED" in line for line in runtime.messages)
    assert _addresses(sender).count("/quiet") == 1

    # Third: one retry, then a matching echo.
    runtime.show.cues[0].address = "/retry"
    runtime.show.cues[0].id = "retry"
    runtime.show.cues[0].retry_count = 1
    runtime.show.cues[0].args = [OscArg("bool", True)]
    runtime.engine.rearm()
    runtime.ingest(_at(20), 2.0, trusted=True)
    runtime.hold(2.6)
    runtime.poll(2.6)
    assert _addresses(sender).count("/retry") == 2
    assert runtime.confirm.state("retry") == "pending"
    runtime.receive_osc("/retry", [1], 2.7)
    assert runtime.confirm.state("retry") == "confirmed"


def test_listen_only_target_is_sent_not_unconfirmed() -> None:
    runtime, sender = _runtime(_cue("00:00:00:00", "/protokol", args=[OscArg("int", 1)]))
    runtime.show.targets[0].expect_confirmation = False
    runtime.ingest(_at(0), 0.0, trusted=True)
    cue_id = runtime.show.cues[0].id
    assert runtime.confirm.state(cue_id) == "sent"
    assert _addresses(sender) == ["/protokol"]
    runtime.hold(2.0)
    runtime.poll(2.0)
    assert runtime.confirm.state(cue_id) == "sent"
    assert not any("UNCONFIRMED" in line for line in runtime.messages)
    assert any("(sent)" in line for line in runtime.messages)


def test_offset_shifts_the_show_clock() -> None:
    runtime, sender = _runtime(_cue("00:00:01:00", "/shifted"))
    runtime.show.settings.timecode_offset = "00:00:01:00"
    runtime.apply_settings(runtime.show.settings)
    runtime.ingest(_at(0), 0.0, trusted=True)
    assert runtime.clock.timecode.format() == "00:00:01:00"
    assert "/shifted" in _addresses(sender)


def test_backward_relocate_fires_containing_cue() -> None:
    runtime, sender = _runtime(
        _cue("00:00:00:00", "/a", end="00:01:00:00"),
        _cue("00:01:00:00", "/b", end="00:02:00:00"),
    )
    runtime.ingest(_at(90 * 30), 0.0, trusted=True)
    assert _addresses(sender) == ["/b"]
    runtime.ingest(_at(30), 1 / 30, trusted=True)
    assert _addresses(sender)[-1] == "/a"
