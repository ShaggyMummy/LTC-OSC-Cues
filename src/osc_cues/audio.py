"""Audio input for LTC.

The sounddevice callback only decodes and queues. Cue logic runs on the UI
thread, which drains `queue`. If PortAudio is missing the rest of the app
still runs (the generator does not need an input device).
"""

from __future__ import annotations

import queue
from dataclasses import dataclass

import numpy as np

from osc_cues.ltc import LTCDecoder

try:
    import sounddevice as sd
except Exception as exc:  # pragma: no cover - environment without PortAudio
    sd = None
    _IMPORT_ERROR = exc
else:
    _IMPORT_ERROR = None


@dataclass
class InputDevice:
    index: int
    name: str
    channels: int
    default_samplerate: int
    hostapi: str

    @property
    def label(self) -> str:
        host = f" [{self.hostapi}]" if self.hostapi else ""
        return f"{self.name}{host} ({self.channels} ch)"


class AudioInput:
    def __init__(self) -> None:
        self.queue: queue.SimpleQueue = queue.SimpleQueue()
        self.decoder: LTCDecoder | None = None
        self.stream = None
        self.sample_rate: int | None = None
        self.channel = 0
        self.error = str(_IMPORT_ERROR) if _IMPORT_ERROR else None

    @staticmethod
    def available() -> bool:
        return sd is not None

    def list_devices(self) -> list[InputDevice]:
        if sd is None:
            return []
        devices = []
        hostapis = sd.query_hostapis()
        for index, info in enumerate(sd.query_devices()):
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
            raise RuntimeError(self.error or "sounddevice is not installed")
        self.stop()
        rate = int(sample_rate or device.default_samplerate or 48000)
        channel = max(0, min(channel, device.channels - 1))
        self.channel = channel
        self.sample_rate = rate
        self.decoder = LTCDecoder(rate)
        self.stream = sd.InputStream(
            device=device.index,
            channels=device.channels,
            samplerate=rate,
            dtype="float32",
            blocksize=2048,
            callback=self._callback,
        )
        self.stream.start()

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
