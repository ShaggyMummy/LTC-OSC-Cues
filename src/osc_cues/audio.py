"""Audio input for LTC.

The sounddevice callback only decodes and queues. Cue logic runs on the UI
thread, which drains `queue`. If PortAudio is missing the rest of the app
still runs (the generator does not need an input device) and the UI shows
the install command for this distro.
"""

from __future__ import annotations

import queue
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from osc_cues.ltc import LTCDecoder

try:
    import sounddevice as sd
except Exception as exc:  # pragma: no cover - environment without PortAudio
    sd = None
    _IMPORT_ERROR = exc
else:
    _IMPORT_ERROR = None


def os_release_ids(text: str | None = None) -> set[str]:
    """Tokens from /etc/os-release (`ID` and `ID_LIKE`)."""
    if text is None:
        path = Path("/etc/os-release")
        text = path.read_text(encoding="utf-8") if path.exists() else ""
    tokens: set[str] = set()
    for line in text.splitlines():
        if line.startswith("ID=") or line.startswith("ID_LIKE="):
            _, _, raw = line.partition("=")
            raw = raw.strip().strip('"').strip("'")
            tokens.update(part.strip().lower() for part in raw.replace(",", " ").split() if part.strip())
    return tokens


def portaudio_install_command(tokens: set[str] | None = None) -> str:
    """Shell command that installs libportaudio on this distro.

    CachyOS and other Arch systems are the primary Linux path. Fedora is the
    other one-liner. Debian-family is included because that is where the
    library package name differs.
    """
    tokens = os_release_ids() if tokens is None else tokens
    arch = {"cachyos", "arch", "manjaro", "endeavouros", "garuda", "artix"}
    fedora = {"fedora", "rhel", "centos", "nobara", "rocky", "alma"}
    debian = {"debian", "ubuntu", "linuxmint", "pop"}
    if tokens & arch:
        return "sudo pacman -S portaudio"
    if tokens & fedora:
        return "sudo dnf install portaudio"
    if tokens & debian:
        return "sudo apt install libportaudio2"
    return "sudo pacman -S portaudio  (CachyOS/Arch)    or    sudo dnf install portaudio  (Fedora)"


def missing_portaudio_message(detail: str = "") -> str:
    extra = f" ({detail})" if detail else ""
    return (
        "PortAudio is missing, so the audio input cannot open"
        f"{extra}. Install it and start the app again: {portaudio_install_command()}. "
        "The internal generator still runs without it."
    )


def explain_audio_failure(exc: BaseException) -> str:
    text = str(exc).strip()
    lowered = text.lower()
    if "portaudio" in lowered or "libportaudio" in lowered:
        return missing_portaudio_message(text)
    return (
        f"Audio input failed ({text}). If PortAudio is not installed: {portaudio_install_command()}."
    )


@dataclass
class InputDevice:
    index: int
    name: str
    channels: int
    default_samplerate: int
    hostapi: str

    @property
    def label(self) -> str:
        # Host API is how PortAudio reached the device (ALSA, PulseAudio, JACK).
        # On PipeWire both PulseAudio and ALSA entries usually appear.
        host = self.hostapi or "unknown API"
        return f"{self.name} [{host}] ({self.channels} ch)"


class AudioInput:
    def __init__(self) -> None:
        self.queue: queue.SimpleQueue = queue.SimpleQueue()
        self.decoder: LTCDecoder | None = None
        self.stream = None
        self.sample_rate: int | None = None
        self.channel = 0
        self.error = explain_audio_failure(_IMPORT_ERROR) if _IMPORT_ERROR else None

    @staticmethod
    def available() -> bool:
        return sd is not None

    def list_devices(self) -> list[InputDevice]:
        if sd is None:
            return []
        devices = []
        try:
            hostapis = sd.query_hostapis()
            enumerated = list(enumerate(sd.query_devices()))
        except Exception as exc:
            self.error = explain_audio_failure(exc)
            return []
        for index, info in enumerated:
            channels = int(info.get("max_input_channels") or 0)
            if channels < 1:
                continue
            host = ""
            host_index = info.get("hostapi")
            if host_index is not None and 0 <= int(host_index) < len(hostapis):
                host = str(hostapis[int(host_index)].get("name", ""))
            devices.append(
                InputDevice(
                    index=index,
                    name=str(info.get("name", f"Device {index}")),
                    channels=channels,
                    default_samplerate=int(info.get("default_samplerate") or 48000),
                    hostapi=host,
                )
            )
        return devices

    def start(self, device: InputDevice, channel: int, sample_rate: int | None = None) -> None:
        if sd is None:
            raise RuntimeError(self.error or missing_portaudio_message())
        self.stop()
        rate = int(sample_rate or device.default_samplerate or 48000)
        channel = max(0, min(channel, device.channels - 1))
        self.channel = channel
        self.sample_rate = rate
        self.decoder = LTCDecoder(rate)
        try:
            self.stream = sd.InputStream(
                device=device.index,
                channels=device.channels,
                samplerate=rate,
                dtype="float32",
                blocksize=2048,
                callback=self._callback,
            )
            self.stream.start()
        except Exception as exc:
            self.stream = None
            self.error = explain_audio_failure(exc)
            raise RuntimeError(self.error) from exc

    def stop(self) -> None:
        stream = self.stream
        self.stream = None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception as exc:
                self.queue.put(("error", f"Audio stop: {exc}"))

    def _callback(self, indata, frames, time_info, status) -> None:
        del frames, time_info
        try:
            if status:
                self.queue.put(("error", str(status)))
            if self.decoder is None or indata is None or len(indata) == 0:
                return
            channel = min(self.channel, indata.shape[1] - 1)
            mono = np.array(indata[:, channel], dtype=np.float32, copy=True)
            peak = float(np.max(np.abs(mono))) if mono.size else 0.0
            decoded = self.decoder.feed(mono)
            self.queue.put(("level", peak))
            if decoded:
                self.queue.put(("frames", decoded))
        except Exception as exc:
            self.queue.put(("error", f"Audio callback: {exc}"))
