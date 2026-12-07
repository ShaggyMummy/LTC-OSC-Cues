"""Show data: targets, cues, eject messages, and typed OSC arguments.

Cue times are stored as timecode strings so a show file does not depend on
which frame rate happened to be locked when it was saved. The cue engine
interprets them at the active rate.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field


def new_id() -> str:
    return uuid.uuid4().hex[:12]


@dataclass
class OscArg:
    kind: str  # "int", "float", "string", "bool"
    value: int | float | str | bool

    def as_osc(self) -> int | float | str | bool:
        if self.kind == "int":
            return int(self.value)
        if self.kind == "float":
            return float(self.value)
        if self.kind == "bool":
            return bool(self.value)
        return str(self.value)

    def format(self) -> str:
        if self.kind == "string":
            text = str(self.value).replace("\\", "\\\\").replace('"', '\\"')
            return f'string:"{text}"'
        if self.kind == "bool":
            return f"bool:{'true' if self.value else 'false'}"
        if self.kind == "float":
            return f"float:{self.value}"
        return f"int:{int(self.value)}"


@dataclass
class Target:
    id: str
    name: str
    host: str = "127.0.0.1"
    port: int = 7000
    # Resolume echoes the message it applied. Protokol and other monitors only
    # receive, so a new generic target does not wait for an echo.
    expect_confirmation: bool = False


@dataclass
class EjectMessage:
    target_id: str
    address: str
    args: list[OscArg] = field(default_factory=list)


@dataclass
class Cue:
    id: str
    enabled: bool
    start: str
    label: str
    target_id: str
    address: str
    args: list[OscArg] = field(default_factory=list)
    # Absolute end timecode. None means "start + default window".
    end: str | None = None
    # Alternative to `end`: a duration string. Ignored when `end` is set.
    duration: str | None = None
    # None means "use the global default retry count".
    retry_count: int | None = None


@dataclass
class Settings:
    timecode_offset: str = "00:00:00:00"
    freewheel_ms: int = 500
    loss_timeout_ms: int = 2000
    confirm_timeout_ms: int = 500
    default_retry_count: int = 0
    # How long a cue stays active after its start when it has no end/duration.
    # Joshua's Unreal show used 15 minutes; that is only the default here.
    default_window: str = "00:15:00:00"
    osc_input_port: int = 7001
    nominal_fps: str = "30"
    # A decoded step farther than this from the expected frame is a relocate,
    # not normal play (and not a one-frame decoder glitch).
    jump_tolerance_frames: int = 8
    eject_enabled: bool = True
    eject_messages: list[EjectMessage] = field(default_factory=list)
    audio_device: str | None = None
    audio_channel: int = 0
    sample_rate: int | None = None


@dataclass
class Show:
    settings: Settings = field(default_factory=Settings)
    targets: list[Target] = field(default_factory=list)
    cues: list[Cue] = field(default_factory=list)
    version: int = 1


def default_show() -> Show:
    target = Target(
        id="resolume",
        name="Resolume",
        host="127.0.0.1",
        port=7000,
        expect_confirmation=True,
    )
    settings = Settings(
        eject_messages=[
            EjectMessage(target_id="resolume", address="/composition/disconnectall"),
        ]
    )
    return Show(settings=settings, targets=[target], cues=[])


_KIND = {
    "int": "int",
    "i": "int",
    "float": "float",
    "f": "float",
    "double": "float",
    "string": "string",
    "str": "string",
    "s": "string",
    "bool": "bool",
    "b": "bool",
    "boolean": "bool",
}


def format_args(args: list[OscArg]) -> str:
    return "; ".join(arg.format() for arg in args)


def _split_args(text: str) -> list[str]:
    """Split on semicolons that are not inside quotes."""
    parts: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    escape = False
    for ch in text:
        if escape:
            buf.append(ch)
            escape = False
            continue
        if ch == "\\" and quote:
            buf.append(ch)
            escape = True
            continue
        if quote:
            if ch == quote:
                quote = None
            buf.append(ch)
            continue
        if ch in "\"'":
            quote = ch
            buf.append(ch)
            continue
        if ch == ";":
            parts.append("".join(buf))
            buf = []
            continue
        buf.append(ch)
    parts.append("".join(buf))
    return parts


def _unquote(raw: str) -> str:
    raw = raw.strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        inner = raw[1:-1]
        return inner.replace('\\"', '"').replace("\\\\", "\\")
    return raw


def parse_args(text: str) -> list[OscArg]:
    """Parse `int:1; float:0.5; string:"hi"; bool:true`."""
    raw = text.strip()
    if not raw:
        return []
    out: list[OscArg] = []
    for part in _split_args(raw):
        piece = part.strip()
        if not piece:
            continue
        if ":" not in piece:
            raise ValueError(
                f"Argument {piece!r} needs a type, like int:1 or string:\"go\""
            )
        kind_raw, _, value_raw = piece.partition(":")
        kind = _KIND.get(kind_raw.strip().lower())
        if kind is None:
            raise ValueError(f"Unknown argument type {kind_raw!r}")
        value_text = value_raw.strip()
        if kind == "int":
            out.append(OscArg("int", int(value_text, 10)))
        elif kind == "float":
            out.append(OscArg("float", float(value_text)))
        elif kind == "bool":
            token = value_text.lower()
            if token in ("1", "true", "yes", "on"):
                out.append(OscArg("bool", True))
            elif token in ("0", "false", "no", "off"):
                out.append(OscArg("bool", False))
            else:
                raise ValueError(f"Bad bool {value_text!r}")
        else:
            out.append(OscArg("string", _unquote(value_text)))
    return out


def args_match(expected: list[OscArg], received: tuple | list) -> bool:
    """True when an OSC echo carries the same values we sent.

    Integers and floats compare numerically, so an echo of 1.0 confirms an
    int 1. Bools accept True/False and 0/1, which is how some OSC stacks
    re-encode booleans.
    """
    if len(expected) != len(received):
        return False
    for exp, got in zip(expected, received):
        if not _value_match(exp, got):
            return False
    return True


def _value_match(expected: OscArg, got: object) -> bool:
    if expected.kind == "bool":
        if isinstance(got, bool):
            return bool(got) is bool(expected.value)
        if isinstance(got, (int, float)) and not isinstance(got, bool):
            return (got == 1 and bool(expected.value)) or (got == 0 and not bool(expected.value))
        return False
    if expected.kind in ("int", "float"):
        if isinstance(got, bool) or not isinstance(got, (int, float)):
            return False
        return float(got) == float(expected.value)
    return str(got) == str(expected.value)


_OSC_ADDRESS = re.compile(r"^/[\x21-\x7e]+$")


def valid_osc_address(address: str) -> bool:
    return bool(_OSC_ADDRESS.match(address)) and " " not in address
