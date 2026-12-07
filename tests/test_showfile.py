"""JSON show files and CSV cue lists."""

from __future__ import annotations

import json
from pathlib import Path

from osc_cues.cues import CueEngine
from osc_cues.model import Cue, OscArg, default_show, format_args, parse_args
from osc_cues.showfile import export_cues_csv, import_cues_csv, load_show, save_show
from osc_cues.timecode import Rate, parse_timecode

_ROOT = Path(__file__).resolve().parents[1]


def test_arg_roundtrip_text() -> None:
    text = 'int:1; float:0.5; string:"hello; world"; bool:true'
    args = parse_args(text)
    assert [a.kind for a in args] == ["int", "float", "string", "bool"]
    assert args[2].value == "hello; world"
    assert "hello; world" in format_args(args)
    again = parse_args(format_args(args))
    assert [(a.kind, a.value) for a in again] == [(a.kind, a.value) for a in args]


def test_json_roundtrip(tmp_path) -> None:
    show = default_show()
    show.settings.default_window = "00:02:00:00"
    show.settings.timecode_offset = "-00:00:01:00"
    show.settings.freewheel_ms = 400
    show.settings.loss_timeout_ms = 2500
    show.cues.append(
        Cue(
            id="cue1",
            enabled=True,
            start="01:00:00:00",
            end="01:00:10:00",
            label="Intro",
            target_id="resolume",
            address="/composition/layers/1/clips/1/connect",
            args=[OscArg("int", 1), OscArg("string", "go")],
            retry_count=2,
        )
    )
    path = tmp_path / "show.json"
    save_show(path, show)
    loaded = load_show(path)
    assert loaded.settings.default_window == "00:02:00:00"
    assert loaded.settings.timecode_offset == "-00:00:01:00"
    assert loaded.settings.loss_timeout_ms == 2500
    assert loaded.targets[0].port == 7000
    assert loaded.settings.eject_messages[0].address == "/composition/disconnectall"
    assert loaded.cues[0].label == "Intro"
    assert loaded.cues[0].retry_count == 2
    assert loaded.cues[0].args[1].value == "go"
    assert loaded.cues[0].end == "01:00:10:00"
    assert loaded.targets[0].expect_confirmation is True
    loaded.targets[0].expect_confirmation = False
    save_show(path, loaded)
    again = load_show(path)
    assert again.targets[0].expect_confirmation is False


def test_csv_roundtrip_matches_targets_by_name(tmp_path) -> None:
    show = default_show()
    show.cues.append(
        Cue(
            id="c",
            enabled=False,
            start="00:00:05:00",
            label="Logo",
            target_id="resolume",
            address="/composition/layers/1/clips/2/connect",
            args=[OscArg("float", 1.0)],
        )
    )
    path = tmp_path / "cues.csv"
    export_cues_csv(path, show)
    imported = import_cues_csv(path, show)
    assert len(imported) == 1
    assert imported[0].enabled is False
    assert imported[0].start == "00:00:05:00"
    assert imported[0].target_id == "resolume"
    assert imported[0].address.endswith("/connect")
    assert imported[0].args[0].value == 1.0
    assert imported[0].end is None


def test_old_show_without_confirm_flag_still_expects_an_echo(tmp_path) -> None:
    show = default_show()
    path = tmp_path / "old.json"
    save_show(path, show)
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["targets"][0]["expect_confirmation"]
    path.write_text(json.dumps(data), encoding="utf-8")
    loaded = load_show(path)
    assert loaded.targets[0].expect_confirmation is True


def test_example_show_picks_the_latest_start_in_range() -> None:
    show = load_show(_ROOT / "examples" / "example_show.json")
    engine = CueEngine(show.cues, show.settings.default_window)
    rate = Rate.parse(show.settings.nominal_fps)

    def winner(text: str) -> str:
        cue = engine.winner(parse_timecode(text, rate))
        assert cue is not None
        return cue.label

    # 01:00:40 is inside "Open wide" (15 min) and "Logo" (started 01:00:30).
    assert winner("01:00:40:00") == "Logo"
    # Cam 2's own end cuts it off at 01:02:15, and it outranks Logo while it lasts.
    assert winner("01:02:10:00") == "Cam 2"
    assert winner("01:02:20:00") == "Logo"
    assert winner("01:10:00:00") == "Clear layer 1"
    imported = import_cues_csv(_ROOT / "examples" / "example_cues.csv", show)
    assert [cue.label for cue in imported] == ["Open wide", "Logo", "Cam 2", "Clear layer 1"]
    assert imported[2].end == "01:02:15:00"
