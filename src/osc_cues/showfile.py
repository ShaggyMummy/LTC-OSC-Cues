"""JSON show files and CSV cue lists.

The JSON file is the show: settings, OSC targets, eject messages, and cues.
CSV is just the cue list so it can be edited in a spreadsheet and merged
back onto the current targets.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

from osc_cues.model import (
    Cue,
    EjectMessage,
    OscArg,
    Settings,
    Show,
    Target,
    format_args,
    new_id,
    parse_args,
)

CSV_FIELDS = [
    "enabled",
    "start",
    "end",
    "label",
    "target",
    "address",
    "args",
    "retry_count",
]


def save_show(path: str | Path, show: Show) -> None:
    Path(path).write_text(json.dumps(show_to_dict(show), indent=2) + "\n", encoding="utf-8")


def load_show(path: str | Path) -> Show:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Show file must be a JSON object")
    version = int(data.get("version", 1))
    if version != 1:
        raise ValueError(f"Unsupported show file version {version}")
    return show_from_dict(data)


def show_to_dict(show: Show) -> dict:
    settings = show.settings
    return {
        "version": 1,
        "settings": {
            "timecode_offset": settings.timecode_offset,
            "freewheel_ms": settings.freewheel_ms,
            "loss_timeout_ms": settings.loss_timeout_ms,
            "confirm_timeout_ms": settings.confirm_timeout_ms,
            "default_retry_count": settings.default_retry_count,
            "default_window": settings.default_window,
            "osc_input_port": settings.osc_input_port,
            "nominal_fps": settings.nominal_fps,
            "jump_tolerance_frames": settings.jump_tolerance_frames,
            "eject_enabled": settings.eject_enabled,
            "audio_device": settings.audio_device,
            "audio_channel": settings.audio_channel,
            "sample_rate": settings.sample_rate,
            "eject_messages": [
                {
                    "target_id": message.target_id,
                    "address": message.address,
                    "args": [_arg_dict(arg) for arg in message.args],
                }
                for message in settings.eject_messages
            ],
        },
        "targets": [
            {
                "id": target.id,
                "name": target.name,
                "host": target.host,
                "port": target.port,
                "expect_confirmation": target.expect_confirmation,
            }
            for target in show.targets
        ],
        "cues": [_cue_dict(cue) for cue in show.cues],
    }


def show_from_dict(data: dict) -> Show:
    raw_settings = data.get("settings") or {}
    settings = Settings(
        timecode_offset=str(raw_settings.get("timecode_offset", "00:00:00:00")),
        freewheel_ms=int(raw_settings.get("freewheel_ms", 500)),
        loss_timeout_ms=int(raw_settings.get("loss_timeout_ms", 2000)),
        confirm_timeout_ms=int(raw_settings.get("confirm_timeout_ms", 500)),
        default_retry_count=int(raw_settings.get("default_retry_count", 0)),
        default_window=str(raw_settings.get("default_window", "00:15:00:00")),
        osc_input_port=int(raw_settings.get("osc_input_port", 7001)),
        nominal_fps=str(raw_settings.get("nominal_fps", "30")),
        jump_tolerance_frames=int(raw_settings.get("jump_tolerance_frames", 8)),
        eject_enabled=bool(raw_settings.get("eject_enabled", True)),
        audio_device=raw_settings.get("audio_device") or None,
        audio_channel=int(raw_settings.get("audio_channel", 0)),
        sample_rate=raw_settings.get("sample_rate"),
        eject_messages=[_eject_from(item) for item in raw_settings.get("eject_messages") or []],
    )
    if settings.sample_rate is not None:
        settings.sample_rate = int(settings.sample_rate)
    targets = [_target_from(item) for item in data.get("targets") or []]
    cues = [_cue_from(item) for item in data.get("cues") or []]
    return Show(settings=settings, targets=targets, cues=cues, version=1)


def export_cues_csv(path: str | Path, show: Show) -> None:
    names = {target.id: target.name for target in show.targets}
    with Path(path).open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for cue in show.cues:
            writer.writerow(
                {
                    "enabled": "true" if cue.enabled else "false",
                    "start": cue.start,
                    "end": cue.end or "",
                    "label": cue.label,
                    "target": names.get(cue.target_id, ""),
                    "address": cue.address,
                    "args": format_args(cue.args),
                    "retry_count": "" if cue.retry_count is None else str(cue.retry_count),
                }
            )


def import_cues_csv(path: str | Path, show: Show) -> list[Cue]:
    """Read cues. Target cells match an existing target name.

    An unknown name leaves `target_id` empty so the operator can assign it.
    Duration overrides are not in the CSV; put an absolute end in the end column
    or leave it blank to use the show's default window.
    """
    names = {target.name: target.id for target in show.targets}
    cues: list[Cue] = []
    with Path(path).open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ValueError("CSV has no header row")
        missing = [name for name in ("start", "address") if name not in reader.fieldnames]
        if missing:
            raise ValueError("CSV is missing columns: " + ", ".join(missing))
        for line, row in enumerate(reader, start=2):
            start = (row.get("start") or "").strip()
            address = (row.get("address") or "").strip()
            if not start and not address:
                continue
            if not start or not address:
                raise ValueError(f"CSV row {line} needs both start and address")
            target_name = (row.get("target") or "").strip()
            retry_raw = (row.get("retry_count") or "").strip()
            retry = int(retry_raw) if retry_raw else None
            enabled_raw = (row.get("enabled") or "true").strip().lower()
            cues.append(
                Cue(
                    id=new_id(),
                    enabled=enabled_raw not in ("0", "false", "no", "off"),
                    start=start,
                    end=(row.get("end") or "").strip() or None,
                    label=(row.get("label") or "").strip(),
                    target_id=names.get(target_name, ""),
                    address=address,
                    args=parse_args(row.get("args") or ""),
                    retry_count=retry,
                )
            )
    return cues


def _arg_dict(arg: OscArg) -> dict:
    value: object = arg.value
    if arg.kind == "bool":
        value = bool(arg.value)
    return {"type": arg.kind, "value": value}


def _arg_from(item: dict) -> OscArg:
    kind = str(item.get("type", "string")).lower()
    value = item.get("value")
    if kind == "int":
        return OscArg("int", int(value))
    if kind == "float":
        return OscArg("float", float(value))
    if kind == "bool":
        return OscArg("bool", bool(value))
    return OscArg("string", "" if value is None else str(value))


def _cue_dict(cue: Cue) -> dict:
    data = {
        "id": cue.id,
        "enabled": cue.enabled,
        "start": cue.start,
        "label": cue.label,
        "target_id": cue.target_id,
        "address": cue.address,
        "args": [_arg_dict(arg) for arg in cue.args],
    }
    if cue.end:
        data["end"] = cue.end
    if cue.duration:
        data["duration"] = cue.duration
    if cue.retry_count is not None:
        data["retry_count"] = cue.retry_count
    return data


def _cue_from(item: dict) -> Cue:
    retry = item.get("retry_count", None)
    return Cue(
        id=str(item.get("id") or new_id()),
        enabled=bool(item.get("enabled", True)),
        start=str(item["start"]),
        end=item.get("end") or None,
        duration=item.get("duration") or None,
        label=str(item.get("label", "")),
        target_id=str(item.get("target_id", "")),
        address=str(item.get("address", "")),
        args=[_arg_from(arg) for arg in item.get("args") or []],
        retry_count=None if retry is None else int(retry),
    )


def _target_from(item: dict) -> Target:
    # Shows saved before this field existed always waited for an echo.
    if "expect_confirmation" in item:
        expect = bool(item.get("expect_confirmation"))
    else:
        expect = True
    return Target(
        id=str(item.get("id") or new_id()),
        name=str(item.get("name") or "Target"),
        host=str(item.get("host") or "127.0.0.1"),
        port=int(item.get("port", 7000)),
        expect_confirmation=expect,
    )


def _eject_from(item: dict) -> EjectMessage:
    return EjectMessage(
        target_id=str(item.get("target_id", "")),
        address=str(item.get("address", "")),
        args=[_arg_from(arg) for arg in item.get("args") or []],
    )
