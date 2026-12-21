"""Live preview of a controller's sticks and their deadzones."""

from __future__ import annotations

import json
import math
import os
import shutil
import socket
import tempfile
import time
from typing import Callable, Optional

from PySide6.QtCore import QObject, QPointF, QRectF, QSize, QSocketNotifier, Qt, QTimer, Signal
from PySide6.QtGui import QPainter, QPainterPath, QPalette, QPen
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from ngc import client
from ngc.monitor import RENEW_S, SAMPLE
from ngc.settings import radial_deadzone, rotate_sideways

from .widgets import label


MARGIN = 2          # % added above the highest resting position
MOVED = 0.06        # further than this from the average: someone moved it
MAX_REST = 0.25     # resting further out than this isn't something to hide
MIN_SAMPLES = 40    # of about 150 in 5 seconds


def rest_deadzone(samples: list[tuple[float, float]]) -> int:
    """The deadzone (%) that covers a stick at rest. Raises ValueError, with
    what to tell the user, if the samples don't show one."""
    if len(samples) < MIN_SAMPLES:
        raise ValueError("Not enough readings came from the controller. Try again.")
    middle = [sum(axis) / len(samples) for axis in zip(*samples)]
    if max(math.dist(xy, middle) for xy in samples) > MOVED:
        raise ValueError("A stick moved. Put the controller down and try again.")
    highest = max(math.hypot(*xy) for xy in samples)
    if highest > MAX_REST:
        raise ValueError(f"A stick is resting {highest:.0%} from its centre. Check nothing is "
                         "pushing it, then try again.")
    return math.ceil(round(highest * 100, 3)) + MARGIN


class StickListener(QObject):
    """Asks the service for a controller's (or a Joy-Con pair's) sticks and
    receives them."""

    moved = Signal(str, object, object)   # MAC, left (x, y), right (x, y)
    pulled = Signal(str, int, int)        # MAC, left trigger, right trigger (0-255)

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
        latest = {}
        while self._sock is not None:
            try:
                data = self._sock.recv(64)
            except OSError:
                break
            if len(data) == SAMPLE.size:
                index, lx, ly, rx, ry, lt, rt = SAMPLE.unpack(data)
                latest[index] = (lx, ly), (rx, ry), lt, rt
        macs = self._mac.split("+")
        for index, (left, right, lt, rt) in latest.items():
            if index < len(macs):
                self.moved.emit(macs[index], left, right)
                self.pulled.emit(macs[index], lt, rt)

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


class TriggerBar(QWidget):
    """How far an analog trigger is pulled, as games see it."""

    def __init__(self, name: str) -> None:
        super().__init__()
        self.setAccessibleName(name)
        self.setFixedSize(StickDial.SIZE - 18, 10)   # as wide as the dial's circle
        self.value: Optional[int] = None   # 0-255; None while it's off

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        colors = self.palette()
        area = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        shape = QPainterPath()
        shape.addRoundedRect(area, area.height() / 2, area.height() / 2)
        if self.value:
            p.save()
            p.setClipPath(shape)
            p.fillRect(QRectF(area.x(), area.y(), area.width() * self.value / 255, area.height()),
                       colors.color(QPalette.ColorGroup.Active, QPalette.ColorRole.Highlight))
            p.restore()
        p.setPen(QPen(colors.color(QPalette.ColorRole.PlaceholderText), 1.3))
        p.drawPath(shape)


class StickPreview(QWidget):
    """One dial per stick. ``sticks`` maps "left" / "right" to a function
    giving that stick's deadzone in percent (the slider's, so dragging it
    shows straight away); ``apply`` takes new deadzones by stick. ``triggers``
    adds a bar for each analog trigger."""

    READY_S = 2.0
    MEASURE_S = 5.0

    def __init__(self, listener: StickListener, mac: str,
                 sticks: dict[str, Callable[[], int]],
                 apply: Callable[[dict[str, int]], None], triggers: bool = False) -> None:
        super().__init__()
        self._apply = apply
        self._started = 0.0
        self._samples: dict[str, list[tuple[float, float]]] = {}
        self._timer = QTimer(self, interval=100)
        self._timer.timeout.connect(self._tick)
        self._deadzones = sticks
        # A pair ("LEFT+RIGHT") has a stick on each half.
        macs = mac.split("+")
        self._macs = {"left": macs[0], "right": macs[-1]}
        self.sideways = False   # a single Joy-Con held sideways: show it that way up
        self.dials: dict[str, StickDial] = {}
        self.texts = {}
        self.bars: dict[str, TriggerBar] = {}
        self.bar_texts = {}
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        line = QHBoxLayout()
        line.setSpacing(28)
        for side in sticks:
            dial = self.dials[side] = StickDial(f"{side.capitalize()} stick position")
            text = self.texts[side] = label("", "help")
            text.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            # Room for the longest text, so the dials don't shift as it changes.
            text.setFixedWidth(text.fontMetrics().horizontalAdvance("Right: 100% → 100%") + 8)
            column = QVBoxLayout()
            column.setSpacing(4)
            column.addWidget(dial, 0, Qt.AlignmentFlag.AlignHCenter)
            column.addWidget(text, 0, Qt.AlignmentFlag.AlignHCenter)
            if triggers:
                bar = self.bars[side] = TriggerBar(f"{side.capitalize()} trigger")
                text = self.bar_texts[side] = label("", "help")
                column.addSpacing(8)
                column.addWidget(bar, 0, Qt.AlignmentFlag.AlignHCenter)
                column.addWidget(text, 0, Qt.AlignmentFlag.AlignHCenter)
            column.addStretch()
            line.addLayout(column)
        line.addStretch()
        box.setSpacing(8)
        box.addLayout(line)
        self.hint = label("", "help", wrap=True)
        box.addWidget(self.hint)
        self.calibrate = QPushButton("Calibrate deadzones")
        self.calibrate.setToolTip("Measures the sticks at rest and sets deadzones just above that")
        self.calibrate.clicked.connect(self._start)
        line = QHBoxLayout()
        line.addWidget(self.calibrate)
        line.addStretch()
        box.addLayout(line)
        listener.moved.connect(self._moved)
        if triggers:
            listener.pulled.connect(self._pulled)
        self.set_connected(False)

    # Calibrating --------------------------------------------------------

    def _start(self) -> None:
        self._samples = {side: [] for side in self.dials}
        self._started = time.monotonic()
        self.calibrate.setEnabled(False)
        self._timer.start()
        self._tick()

    def _finish(self, text: str) -> None:
        self._timer.stop()
        self.calibrate.setEnabled(True)
        self.hint.setText(text)

    def _tick(self) -> None:
        left = self.READY_S + self.MEASURE_S - (time.monotonic() - self._started)
        if left > self.MEASURE_S:
            self.hint.setText("Put the controller down and let go of the sticks…")
            return
        if left > 0:
            self.hint.setText(f"Measuring. Keep the controller still for {math.ceil(left)} "
                              "more seconds…")
            return
        try:
            found = {side: rest_deadzone(samples) for side, samples in self._samples.items()}
        except ValueError as exc:
            self._finish(f"{exc} Your deadzones haven't changed.")
            return
        self._apply(found)
        self._finish("Calibrated: " + ", ".join(f"{side} stick {value}%"
                                                for side, value in found.items())
                     + ". If a stick still drifts after you use it, raise its deadzone a little.")

    @property
    def _measuring(self) -> bool:
        return self._timer.isActive() and time.monotonic() - self._started >= self.READY_S

    def set_connected(self, on: bool, off_text: str = "Turn the controller on to see its "
                      "sticks move here.") -> None:
        """Call when it connects or disconnects; a pair is on if both halves are."""
        self._timer.stop()
        self.calibrate.setEnabled(on)
        self.hint.setText("Move the sticks: the ring is where the stick is, the dot is what games "
                          "see. Inside the shaded area, games see no movement." if on else
                          off_text)
        if not on:
            for dial in self.dials.values():
                dial.position = None
            for bar in self.bars.values():
                bar.value = None
        self.redraw()

    def _moved(self, mac: str, left, right) -> None:
        if mac not in self._macs.values():
            return
        for side, position in (("left", left), ("right", right)):
            if side in self.dials and self._macs[side] == mac:
                if self.sideways:
                    position = rotate_sideways(side, position)
                self.dials[side].position = position
                if self._measuring:
                    self._samples[side].append(position)
        self.redraw()

    def _pulled(self, mac: str, left: int, right: int) -> None:
        if mac == self._macs["left"]:
            self.bars["left"].value, self.bars["right"].value = left, right
            self.redraw()

    def redraw(self, *_args) -> None:
        for side, bar in self.bars.items():
            name = side[0].upper()
            self.bar_texts[side].setText(
                name if bar.value is None else f"{name}: {round(bar.value / 2.55)}%")
            bar.update()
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
