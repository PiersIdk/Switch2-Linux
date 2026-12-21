"""Live stick and trigger positions for the settings app's deadzone preview.

The app binds a Unix datagram socket and leaves a request naming a controller
and that socket, renewing it while its preview is on screen. The service then
sends that controller's stick positions, before any deadzone, about 30 times a
second, and stops a few seconds after the last renewal. Nothing is sent
otherwise. For a Joy-Con pair the request names both, joined with "+".
"""

from __future__ import annotations

import json
import socket
import struct
import time
from functools import partial
from typing import Optional

INTERVAL_S = 1 / 30
VALID_S = 3.0        # how long one request lasts
RENEW_S = 1.0        # how often the app repeats it
# Which of the request's controllers, then left x, y, right x, y (-1..1, up and
# right positive), then the left and right trigger as games see them (0-255).
SAMPLE = struct.Struct("<B4f2B")


class StickMonitor:
    """The service's side: one controller, or a Joy-Con pair, to one socket."""

    def __init__(self) -> None:
        self._macs: list[str] = []
        self._path = ""
        self._until = 0.0
        self._last: dict[int, float] = {}
        self._sock: Optional[socket.socket] = None

    def handle_request(self, raw: bytes, now: float) -> None:
        """Raises ValueError if it isn't a request."""
        data = json.loads(raw)
        if not isinstance(data, dict) or not all(
                isinstance(data.get(k), str) and data[k] for k in ("controller", "socket")):
            raise ValueError("a stick preview request needs a controller and a socket")
        self._macs, self._path = data["controller"].upper().split("+")[:2], data["socket"]
        self._until = now + VALID_S

    def sender_for(self, mac: str, now: float):
        """What a controller should call with its sticks, or None."""
        if now >= self._until or mac.upper() not in self._macs:
            return None
        return partial(self._send, self._macs.index(mac.upper()), self._path)

    def _send(self, index: int, path: str, left: tuple[float, float],
              right: tuple[float, float], lt: int = 0, rt: int = 0) -> None:
        """Called from the input thread for each report; never blocks it."""
        now = time.monotonic()
        if now - self._last.get(index, 0.0) < INTERVAL_S:
            return
        self._last[index] = now
        try:
            if self._sock is None:
                self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
                self._sock.setblocking(False)
            self._sock.sendto(SAMPLE.pack(index, *left, *right, lt, rt), path)
        except OSError:
            pass  # the app is behind or gone; the request runs out by itself
