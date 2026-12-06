"""OSC send and receive.

Sending is a thin cache of UDP clients. Receiving runs a daemon thread and
pushes messages onto a queue so the UI thread is the only one that touches
cue state. Nothing here is Resolume-specific; any OSC target works.
"""

from __future__ import annotations

import queue
import threading
import time

from pythonosc.dispatcher import Dispatcher
from pythonosc.osc_server import ThreadingOSCUDPServer
from pythonosc.udp_client import SimpleUDPClient


class OscSender:
    def __init__(self) -> None:
        self._clients: dict[tuple[str, int], SimpleUDPClient] = {}

    def send(self, host: str, port: int, address: str, args: list) -> None:
        key = (host, int(port))
        client = self._clients.get(key)
        if client is None:
            client = SimpleUDPClient(host, int(port))
            self._clients[key] = client
        client.send_message(address, list(args))


class OscReceiver:
    """Listen on one UDP port. Call `start` again to move to a new port."""

    def __init__(self) -> None:
        self.queue: queue.SimpleQueue = queue.SimpleQueue()
        self._server: ThreadingOSCUDPServer | None = None
        self._thread: threading.Thread | None = None
        self.port: int | None = None

    def start(self, port: int) -> str | None:
        """Bind `port`. Returns an error string, or None on success."""
        self.stop()
        dispatcher = Dispatcher()
        dispatcher.set_default_handler(self._on_message)
        try:
            server = ThreadingOSCUDPServer(("0.0.0.0", int(port)), dispatcher)
        except OSError as exc:
            return f"OSC input port {port} is not available ({exc})"
        self._server = server
        self.port = int(port)
        self._thread = threading.Thread(
            target=server.serve_forever,
            name="osc-cues-rx",
            daemon=True,
        )
        self._thread.start()
        return None

    def stop(self) -> None:
        server = self._server
        self._server = None
        self.port = None
        if server is not None:
            server.shutdown()
            server.server_close()
        self._thread = None

    def _on_message(self, address: str, *args) -> None:
        self.queue.put((time.monotonic(), str(address), args))
