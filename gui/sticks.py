"""Live preview of a controller's sticks and their deadzones."""

from __future__ import annotations

import json
import os
import shutil
import socket
import tempfile
import time
from typing import Callable, Optional

from PySide6.QtCore import QObject, QPointF, QSize, QSocketNotifier, Qt, Signal
from PySide6.QtGui import QPainter, QPalette, QPen
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from ngc import client
from ngc.monitor import RENEW_S, SAMPLE
from ngc.settings import radial_deadzone

from .widgets import label


class StickListener(QObject):
    """Asks the service for one controller's sticks and receives them."""

    moved = Signal(str, object, object)   # MAC, left (x, y), right (x, y)

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self._dir = tempfile.mkdtemp(prefix="ngc-sticks-", dir=os.environ.get("XDG_RUNTIME_DIR"))
        self._sock: Optional[socket.socket] = None
        self._path = ""
        self._mac = ""
        self._asked = 0.0
        self._count = 0

    def watch(self, mac: str) -> None:
        """Call repeatedly while the preview is on screen."""
        now = time.monotonic()
        if mac == self._mac and now - self._asked < RENEW_S:
            return
        try:
            if mac != self._mac:
                self._open(mac)
            self._asked = now
            path = client.MONITOR_REQUEST_PATH
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps({"controller": mac, "socket": self._path}))
            tmp.replace(path)
        except OSError:
            self._mac = ""  # try again next time

    def _open(self, mac: str) -> None:
        # A new socket for each controller, so late samples from the last one
        # can't be taken for this one's.
        self._shut()
        self._count += 1
        self._path = os.path.join(self._dir, str(self._count))
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self._sock.setblocking(False)
        self._sock.bind(self._path)
        self._mac = mac
        self._notifier = QSocketNotifier(self._sock.fileno(), QSocketNotifier.Type.Read, self)
        self._notifier.activated.connect(self._read)

    def _read(self, *_args) -> None:
        latest = None
        while self._sock is not None:
            try:
                latest = self._sock.recv(64)
            except OSError:
                break
        if latest is not None and len(latest) == SAMPLE.size:
            lx, ly, rx, ry = SAMPLE.unpack(latest)
            self.moved.emit(self._mac, (lx, ly), (rx, ry))

    def _shut(self) -> None:
        if self._sock is not None:
            self._notifier.setEnabled(False)
            self._notifier.deleteLater()
            self._sock.close()
            self._sock = None
            try:
                os.unlink(self._path)
            except OSError:
                pass
        self._mac = ""

    def close(self) -> None:
        self._shut()
        shutil.rmtree(self._dir, ignore_errors=True)


class StickDial(QWidget):
    """The stick's range, with its deadzone shaded. The ring is where the stick
    is; the dot is what games see."""

    SIZE = 116

    def __init__(self, name: str) -> None:
        super().__init__()
        self.setAccessibleName(name)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.position: Optional[tuple[float, float]] = None
        self.deadzone = 0.0

    def sizeHint(self) -> QSize:
        return QSize(self.SIZE, self.SIZE)

    @property
    def output(self) -> tuple[float, float]:
        return radial_deadzone(*(self.position or (0.0, 0.0)), self.deadzone)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        colors = self.palette()
        line = colors.color(QPalette.ColorRole.PlaceholderText)
        accent = colors.color(QPalette.ColorGroup.Active, QPalette.ColorRole.Highlight)
        ring = 7
        centre = QPointF(self.width() / 2, self.height() / 2)
        radius = min(self.width(), self.height()) / 2 - ring - 2

        def at(xy: tuple[float, float]) -> QPointF:
            return QPointF(centre.x() + xy[0] * radius, centre.y() - xy[1] * radius)

        p.setPen(QPen(line, 1.3))
        p.drawEllipse(centre, radius, radius)
        if self.deadzone > 0:
            shade = colors.color(QPalette.ColorRole.PlaceholderText)
            shade.setAlpha(70)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(shade)
            p.drawEllipse(centre, radius * self.deadzone, radius * self.deadzone)
        if self.position is None:
            return
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(colors.color(QPalette.ColorRole.WindowText), 1.6))
        p.drawEllipse(at(self.position), ring, ring)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(accent)
        p.drawEllipse(at(self.output), 4, 4)


class StickPreview(QWidget):
    """One dial per stick. ``sticks`` maps "left" / "right" to a function
    giving that stick's deadzone in percent (the slider's, so dragging it
    shows straight away)."""

    def __init__(self, listener: StickListener, mac: str,
                 sticks: dict[str, Callable[[], int]]) -> None:
        super().__init__()
        self.mac, self._deadzones = mac, sticks
        self.dials: dict[str, StickDial] = {}
        self.texts = {}
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        line = QHBoxLayout()
        line.setSpacing(28)
        for side in sticks:
            dial = self.dials[side] = StickDial(f"{side.capitalize()} stick position")
            text = self.texts[side] = label("", "help")
            column = QVBoxLayout()
            column.setSpacing(4)
            column.addWidget(dial, 0, Qt.AlignmentFlag.AlignHCenter)
            column.addWidget(text, 0, Qt.AlignmentFlag.AlignHCenter)
            column.addStretch()
            line.addLayout(column)
        line.addStretch()
        box.setSpacing(8)
        box.addLayout(line)
        self.hint = label("", "help", wrap=True)
        box.addWidget(self.hint)
        listener.moved.connect(self._moved)
        self.set_connected(False)

    def set_connected(self, on: bool) -> None:
        self.hint.setText("Move the sticks: the ring is where the stick is, the dot is what games "
                          "see. Inside the shaded area, games see no movement." if on else
                          "Turn the controller on to see its sticks move here.")
        if not on:
            for dial in self.dials.values():
                dial.position = None
        self.redraw()

    def _moved(self, mac: str, left, right) -> None:
        if mac != self.mac:
            return
        for side, position in (("left", left), ("right", right)):
            if side in self.dials:
                self.dials[side].position = position
        self.redraw()

    def redraw(self, *_args) -> None:
        for side, dial in self.dials.items():
            dial.deadzone = self._deadzones[side]() / 100.0
            name = side.capitalize()
            if dial.position is None:
                self.texts[side].setText(name)
            else:
                def percent(xy) -> int:
                    return round(min(1.0, (xy[0] ** 2 + xy[1] ** 2) ** 0.5) * 100)

                self.texts[side].setText(f"{name}: {percent(dial.position)}% → "
                                         f"{percent(dial.output)}%")
            dial.update()
