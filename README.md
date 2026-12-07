# LTC-OSC-Cues

LTC-OSC-Cues chases SMPTE LTC timecode on an audio input and sends OSC to Resolume (or any other target) when the timecode is inside a cue's range. It is a standalone replacement for an older Unreal Engine project: one operator, beside the Resolume computer. Linux (CachyOS) is the first test machine; Windows is the show machine later.

It runs on Python 3.11+ with open-source libraries only (PySide6, sounddevice, python-osc, numpy). The LTC decoder is built in. There is no network account and no API key.

## What it does during a show

* Listens to one channel of an audio input and decodes Linear Timecode (24, 25, 29.97 drop-frame, or 30 fps). The rate is detected from the audio. Either polarity is fine, and a rewinding tape is recognised.
* Shows a large clock, the detected rate, an input meter, and a lock state: **LOCKED**, **FREEWHEEL**, **HOLD**, **TC LOST**, or **TC LOST - EJECTED**.
* Fires OSC cues from a list you edit in the window.
* Listens for the OSC echo Resolume sends back, and marks each cue pending, confirmed, or unconfirmed. Targets that only receive (Protokol) are marked sent.
* If timecode disappears for longer than the loss timeout, sends an eject list once (for example `/composition/disconnectall`) and shows **TC LOST - EJECTED**.
* Saves the show as JSON, and can round-trip the cue list through CSV.

An internal generator runs the same firing path with no audio, for rehearsal. `python -m osc_cues.ltc.encode` writes a WAV of LTC you can play into the input.

## How a cue fires

Cues are ranges, not single frames. Each cue has a start timecode. It stays active until its own end time, or until its own duration, or — if you leave those blank — for the show's **default window**. That window ships as 15 minutes because the old show was built that way. It is a setting (`default_window` in the show file, "Default cue window" in the Timing tab), not a hard-coded show length. Change it per show, or give one cue its own end.

While timecode sits inside a range, that cue is a candidate. If several ranges overlap, **the one with the latest start time wins**, and only that cue is sent. That is also the catch-up rule: jumping forward past three cues sends only the most recent one that covers the new position.

* Locking onto tape in the middle of a range sends that cue. So does locating into the middle of a range.
* A cue is sent once per visit. Playing forward through the same range does not send it again.
* Leaving the range (the winner changes, including to nothing) and coming back sends it again.
* A jump that lands back inside the same range sends it again, because the tape was relocated.
* Playing in reverse sends a cue when it becomes the winner. A jump backward into an earlier range sends that range's cue.
* Dropouts shorter than the freewheel time (default 500 ms) do not count. The clock keeps running and cues still fire. Between freewheel and the loss timeout the clock holds. After the loss timeout (default 2 seconds, and it must be longer than freewheel) the eject list is sent once.
* When timecode comes back after a loss, the ranges are re-armed and the cue that contains the new position is sent.
* **Eject / Panic** sends the eject list immediately. It does not re-fire the cue you are sitting in; scrub out of the range, or locate, to bring a clip back. The checkbox gates automatic eject on timecode loss only. Panic always sends.
* A timecode offset is added to the decoded clock before cues are matched. `+00:00:01:00` means "the show is one second ahead of the LTC".

Each target has **Confirm** (expect an OSC echo). The built-in Resolume target starts with it on. A target you add starts with it off, which is what you want for Protokol: Protokol only receives, so waiting for an echo would mark every cue unconfirmed. With Confirm off, a successful send shows **sent** and stays there.

When Confirm is on, the app waits for a message with the same address and arguments. Integers and floats compare numerically (`1` confirms `1.0`). Bools accept `true`/`false` and `1`/`0`. If nothing matching arrives within the confirm timeout (default 500 ms), the row is marked **UNCONFIRMED** and the log says so. Retries default to 0. Set a global default, or type a number in the cue's Retries cell to override it. A blank cell uses the global default. Retries apply only when Confirm is on.

The **GO** button manually fires the next cue (the earliest start still ahead of the playhead). Each row also has its own Fire button. Manual fires do not change what the chase will do on its own.

## Setup

```bash
git clone https://origin.cursor.com/git/shaggymummy/LTC-OSC-Cues.git
cd LTC-OSC-Cues
python -m venv .venv
```

Activate the venv, then install. Python 3.11 or newer.

bash (and Windows Git Bash):

```bash
source .venv/bin/activate
pip install -e ".[dev]"
```

fish:

```fish
source .venv/bin/activate.fish
pip install -e ".[dev]"
```

Windows Command Prompt: `.venv\Scripts\activate.bat`. PowerShell: `.venv\Scripts\Activate.ps1`. On Windows the `sounddevice` wheel brings PortAudio with it. On Linux, PortAudio is a system package; see below. If it is missing, the window still opens, the log names the install command, and the internal generator still runs.

## Linux

CachyOS is the Linux machine this is written for (Arch-based, fish shell). The same steps work on other Arch systems. Qt 6 follows the session: Wayland when you are on Wayland, X11 (`xcb`) otherwise. You do not set `QT_QPA_PLATFORM` unless a compositor misbehaves (`QT_QPA_PLATFORM=wayland` or `QT_QPA_PLATFORM=xcb`).

### Packages

```fish
sudo pacman -S portaudio python
```

`python` on CachyOS is 3.11 or newer. `portaudio` is `libportaudio.so.2`, which `sounddevice` opens at runtime. The pip wheel does not bundle it on Linux.

Fedora, if you are on a dnf system instead: `sudo dnf install portaudio python3`.

### venv

```fish
git clone https://origin.cursor.com/git/shaggymummy/LTC-OSC-Cues.git
cd LTC-OSC-Cues
python -m venv .venv
source .venv/bin/activate.fish
pip install -e ".[dev]"
python -m osc_cues
```

bash is the same commands with `source .venv/bin/activate` instead of `activate.fish`.

### Audio devices

CachyOS uses PipeWire. PortAudio does not have a PipeWire host of its own; it reaches PipeWire through the PulseAudio and ALSA host APIs, and sometimes JACK. The input picker shows that name in brackets, for example `Analog [ALSA] (2 ch)` or `HD Audio [PulseAudio] (8 ch)`. Pick the interface the LTC cable is plugged into.

The channel box is 1-based. Channel 1 is the first input of the device you picked. On a multichannel interface, LTC is often a single channel of a larger bank; choose that channel and watch the meter. A quiet meter means the wrong device or the wrong channel, not a decoder failure.

### Firewall

OSC in and out is UDP. Traffic to `127.0.0.1` (Protokol or Resolume on this machine) does not need a firewall hole. If Resolume is on another machine and echoes never arrive, open the receive port (default 7001).

CachyOS does not enable a firewall by default. If you turned **firewalld** on:

```fish
sudo firewall-cmd --add-port=7001/udp --permanent && sudo firewall-cmd --reload
```

If you turned **ufw** on:

```fish
sudo ufw allow 7001/udp
```

### AppImage

From the repository root:

```fish
bash scripts/build_linux.sh
./dist/LTC-OSC-Cues-x86_64.AppImage
```

The script builds an onedir bundle with PyInstaller, copies `libportaudio.so.2` in when the system has it, and packs one file with appimagetool (downloaded on first run; FUSE is not required to run the tool). Build it on Linux. It is not a Windows exe.

### Protokol

[Protokol](https://hexler.net/protokol) only receives OSC. It does not echo, so leave **Confirm** unchecked on that target. New targets start that way. The Resolume target starts with Confirm on.

1. In Protokol, note the listen port (8000 is a common choice).
2. In LTC-OSC-Cues, add a target: name `Protokol`, host `127.0.0.1`, port `8000`, Confirm off.
3. Point a cue at that target, or use an existing cue and switch its target.
4. Press **Fire**, or open the Generator tab, enable it, and Locate into that cue's range.
5. The cue row shows **sent**. Protokol shows the address and the arguments. Nothing comes back on the OSC receive port, and the row does not turn unconfirmed.

If Confirm was left on, the same send shows pending and then **UNCONFIRMED** after the timeout. That is the echo check working, not a failed UDP send.

## Run

```bash
python -m osc_cues
```

1. Pick the LTC input and channel. The meter should move. When the decoder is happy the badge turns **LOCKED** and the clock shows the timecode and the rate.
2. The default target is Resolume at `127.0.0.1:7000`. Add others if you need them. **Test** sends `/osc-cues/test` with the target's name.
3. Set the OSC receive port to the port Resolume transmits on (default here is `7001`).
4. Edit cues. Arguments look like `int:1; float:0.5; string:"hello"; bool:true`. An empty End cell means "start + the default window".
5. Save. The show autosaves every 20 seconds to the open file, and also to `~/.osc-cues/autosave.json`. Recent files are under File. A text log is appended to `~/.osc-cues/osc-cues.log`.

To rehearse without audio, open the Generator tab, enable it, Locate or Play. To make a file you can drop on an audio track:

```bash
python -m osc_cues.ltc.encode -o ltc.wav --start 01:00:00:00 --fps 30 --duration 60
# also: python scripts/generate_ltc_wav.py -o ltc.wav --fps 25 --duration 10
```

`--fps` is `24`, `25`, `29.97df`, or `30`. `--invert` flips polarity. `--reverse` writes the audio backwards.

## Tests

```bash
pytest
```

The decoder tests generate LTC at 24, 25, 29.97 DF, and 30 fps, at 48 kHz and 44.1 kHz, including noise, level fades, DC offset, inverted polarity, a dropped frame-number boundary, and reverse playback. The cue tests cover range entry, overlapping ranges, forward catch-up, backward relocates, freewheel, the loss-timeout eject (including "only once", and again after timecode returns), confirmation matching, timeouts, and retries.

## Build a Windows .exe

PyInstaller does not cross-compile. Build on Windows, from the repository root. No GitHub Actions run is required.

PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build_windows.ps1
```

Command Prompt (`scripts\build_windows.bat`) does the same thing: create `.venv`, `pip install -e ".[dev]"`, then

```bat
pyinstaller packaging\osc_cues.spec --noconfirm --clean
```

The executable is `dist\OSC-Cues.exe` (one file, no console window). The spec collects the PortAudio library that `sounddevice` ships on Windows. A Linux AppImage is a separate build: `scripts/build_linux.sh`.

## Resolume

In Resolume Arena or Avenue: **Preferences → OSC**.

* Turn **OSC Input** on. Set the input port to **7000** if you kept the default target in OSC-Cues (or change the target to whatever port you chose).
* Turn **OSC Output** on so Resolume echoes what it applied. Set the output port to **7001** (OSC-Cues' receive port) and the output host to `127.0.0.1` when both programs are on the same machine. If Resolume is on another machine, point the output at the OSC-Cues machine and open UDP 7001.

Addresses that show up constantly in Resolume's own OSC map:

| Action | Address |
| --- | --- |
| Trigger layer 1, clip 1 | `/composition/layers/1/clips/1/connect` |
| Trigger column 1 | `/composition/columns/1/connect` |
| Clear layer 1 | `/composition/layers/1/clear` |
| Clear the composition | `/composition/disconnectall` |

Layer and clip numbers in the address are the numbers you see in the UI. Resolume's OSC shortcut list (the address shown when you edit a shortcut, or the incoming monitor) is the list to trust if a build uses a different path. Put the same arguments Resolume echoes into the cue. If a cue sits on **UNCONFIRMED**, look at the RX lines in the log: that is the echo, and the cue's arguments need to match it. A target that does not echo, with Confirm left on, will go unconfirmed. Turn Confirm off for those targets (see Protokol above).

`examples/example_show.json` is a small show aimed at `127.0.0.1:7000`, with a 15 minute default window, one short cue that ends early, and `/composition/disconnectall` as the eject message.

## Show file

JSON, version 1. `examples/example_show.json` is a complete one.

```json
{
  "version": 1,
  "settings": {
    "timecode_offset": "00:00:00:00",
    "freewheel_ms": 500,
    "loss_timeout_ms": 2000,
    "confirm_timeout_ms": 500,
    "default_retry_count": 0,
    "default_window": "00:15:00:00",
    "osc_input_port": 7001,
    "nominal_fps": "30",
    "jump_tolerance_frames": 8,
    "eject_enabled": true,
    "audio_device": null,
    "audio_channel": 0,
    "sample_rate": null,
    "eject_messages": [
      {"target_id": "resolume", "address": "/composition/disconnectall", "args": []}
    ]
  },
  "targets": [
    {"id": "resolume", "name": "Resolume", "host": "127.0.0.1", "port": 7000, "expect_confirmation": true}
  ],
  "cues": [
    {
      "id": "open",
      "enabled": true,
      "start": "01:00:00:00",
      "label": "Open wide",
      "target_id": "resolume",
      "address": "/composition/layers/1/clips/1/connect",
      "args": [{"type": "int", "value": 1}]
    }
  ]
}
```

* `start` is `HH:MM:SS:FF`. Drop-frame may use a semicolon before the frames (`HH:MM:SS;FF`).
* `end` is an absolute timecode. Omit it to use `default_window` after `start`. `duration` (`HH:MM:SS:FF` from the start) is an alternative; `end` wins if both are set.
* `args[].type` is `int`, `float`, `string`, or `bool`.
* `retry_count` on a cue overrides `default_retry_count`. Omit it to use the global number.
* `nominal_fps` is `24`, `25`, `29.97df`, or `30`. It is the rate used before LTC locks, and the generator's rate. Once LTC locks, cue times are read at the detected rate.
* `jump_tolerance_frames` is how far a single decoded frame may stray before it is treated as a locate rather than a glitch. The decoder has to see the new position twice before the clock follows it.
* `expect_confirmation` on a target. `true` waits for an echo (Resolume). `false` marks the cue sent (Protokol). Files saved before this field existed still wait for an echo.

CSV columns, for a spreadsheet: `enabled,start,end,label,target,address,args,retry_count`. The target cell is the target's **name**. `args` uses the same `int:1; string:"go"` text as the grid. A blank `end` means the default window. Import replaces the cue list. `examples/example_cues.csv` matches the example show.

## Layout

| Module | Role |
| --- | --- |
| `osc_cues/ltc` | Biphase-mark LTC encode and decode (SMPTE 12M, sync word `0x3FFD`) |
| `osc_cues/clock.py` | Lock, freewheel, loss, locate |
| `osc_cues/cues.py` | Range winner and once-per-visit firing |
| `osc_cues/confirm.py` | Echo match, timeout, retry |
| `osc_cues/runtime.py` | Wires clock, cues, OSC, and eject |
| `osc_cues/oscio.py` | UDP send and the receive thread |
| `osc_cues/showfile.py` | JSON and CSV |
| `osc_cues/ui` | The window |

## Limitations

* The decoder is pure Python. It tolerates level changes, DC offset, inverted polarity, and a useful amount of noise (the tests add it). A very distorted, heavily filtered, or badly clipped feed can fail to lock. The meter and the badge are the check.
* 29.97 and 30 cannot be told apart by speed (they differ by 0.1%). A signal near 30 fps is **29.97 DF** when the drop-frame flag is set, and **30** when it is clear. 29.97 non-drop is reported as 30. 23.976 is reported as 24.
* User bits and the date are ignored. There is no MIDI timecode.
* One input channel. The clock does not generate LTC out.
* Confirmation only completes when the target echoes the same address and arguments and **Confirm** is on for that target. With Confirm off, the row stays on sent after a successful UDP send.
* A Windows `.exe` has to be built on Windows. A Linux AppImage has to be built on Linux (`scripts/build_linux.sh`).
* Overlapping ranges do not all fire. The latest start wins. That is intentional.
