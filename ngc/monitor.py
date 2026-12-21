"""Live stick positions for the settings app's deadzone preview.

The app binds a Unix datagram socket and leaves a request naming a controller
and that socket, renewing it while its preview is on screen. The service then
sends that controller's stick positions, before any deadzone, about 30 times a
second, and stops a few seconds after the last renewal. Nothing is sent
otherwise.
"""

from __future__ import annotations

import json
import socket
import struct
import time
from typing import Optional

INTERVAL_S = 1 / 30
VALID_S = 3.0        # how long one request lasts
RENEW_S = 1.0        # how often the app repeats it
SAMPLE = struct.Struct("<4f")   # left x, y, right x, y (-1..1, up and right positive)


class StickMonitor:
    """The service's side: at most one controller to one socket."""

    def __init__(self) -> None:
        self.mac = ""
        self._path = ""
        self._until = 0.0
        self._last = 0.0
        self._sock: Optional[socket.socket] = None

    def handle_request(self, raw: bytes, now: float) -> None:
        """Raises ValueError if it isn't a request."""
        data = json.loads(raw)
        if not isinstance(data, dict) or not all(
                isinstance(data.get(k), str) and data[k] for k in ("controller", "socket")):
            raise ValueError("a stick preview request needs a controller and a socket")
        self.mac, self._path = data["controller"].upper(), data["socket"]
        self._until = now + VALID_S

    def sender_for(self, mac: str, now: float):
        """What a controller should call with its sticks: send(), or None."""
        return self.send if now < self._until and mac.upper() == self.mac else None

    def send(self, left: tuple[float, float], right: tuple[float, float]) -> None:
        """Called from the input thread for each report; never blocks it."""
        now = time.monotonic()
        if now - self._last < INTERVAL_S:
            return
        self._last = now
        try:
            if self._sock is None:
                self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
                self._sock.setblocking(False)
            self._sock.sendto(SAMPLE.pack(*left, *right), self._path)
        except OSError:
            pass  # the app is behind or gone; the request runs out by itself
