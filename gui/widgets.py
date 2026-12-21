"""Rows that show and change one setting each, and small layout helpers."""

from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QPainter, QPalette, QPen
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QSlider, QSpinBox,
    QVBoxLayout, QWidget,
)

from ngc import settings as S

if TYPE_CHECKING:
    from .backend import Backend

# Friendlier wording than the CLI's where a row has room for it.
TITLES = {
    "stick_deadzone_left": "Left stick deadzone",
    "stick_deadzone_right": "Right stick deadzone",
    "pro2_headphones": "Use headphones",
    "pro2_mic": "Use microphone",
    "joycon_mouse": "Mouse mode",
    "joycon_mouse_lift_off": "Lift-off distance",
    "joycon_mouse_speed": "Pointer speed",
    "joycon_scroll_speed": "Scroll speed",
    "joycon_single_sideways": "Vertical mode",
    "idle_sleep_s": "Turn off when idle",
}
HELP = {
    "stick_deadzone_left": "Ignores small movements. Raise it if the stick drifts.",
    "stick_deadzone_right": "Ignores small movements. Raise it if the stick drifts.",
    "pro2_headphones": "Shows the controller's headphone jack as a sound output. Untick it to "
                       "stop your computer switching to it.",
    "pro2_mic": "Shows a headset mic plugged into the controller as a sound input. Leave it off "
                "for motion controls: they work poorly or not at all while it's on. "
                "Can only be changed while the controller is on.",
    "joycon_mouse": "Resting a Joy-Con on a surface turns it into a mouse.",
    "joycon_mouse_lift_off": "How far you can lift the Joy-Con before it stops being a mouse. "
                             "Raise it if mouse mode doesn't start on your desk.",
    "joycon_mouse_speed": "How far the pointer moves as you slide the Joy-Con.",
    "joycon_scroll_speed": "How fast the stick scrolls in mouse mode.",
    "joycon_single_sideways": "Hold a Joy-Con upright when it's used by itself, with everything "
                              "working as labelled. Otherwise it's held sideways, with SL and SR "
                              "as L and R.",
    "idle_sleep_s": "Disconnects the controller after this long without a button press.",
}
_IDLE_CHOICES = [(0, "Never"), (60, "1 minute"), (300, "5 minutes"), (600, "10 minutes"),
                 (900, "15 minutes"), (1800, "30 minutes"), (3600, "1 hour")]


def label(text: str = "", name: str = "", wrap: bool = False) -> QLabel:
    w = QLabel(text)
    w.setTextFormat(Qt.TextFormat.PlainText)
    w.setWordWrap(wrap)
    if name:
        w.setObjectName(name)
    if name in ("help", "subtitle"):
        w.setForegroundRole(QPalette.ColorRole.PlaceholderText)
    return w


class CheckBox(QCheckBox):
    """A bare tick box. Fusion's own outline all but disappears on dark
    themes, which hides an unticked box."""

    SIZE = 20

    def __init__(self, name: str) -> None:
        super().__init__()
        self.setAccessibleName(name)

    def sizeHint(self) -> QSize:
        return QSize(self.SIZE + 4, self.SIZE + 4)

    def hitButton(self, pos) -> bool:
        return self.rect().contains(pos)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(0.45)
        colors = self.palette()
        fill = colors.color(QPalette.ColorGroup.Active, QPalette.ColorRole.Highlight)
        edge = colors.color(QPalette.ColorGroup.Active, QPalette.ColorRole.PlaceholderText)
        top = (self.height() - self.SIZE) / 2
        box = QRectF(2.5, top + 0.5, self.SIZE - 1, self.SIZE - 1)
        p.setPen(QPen(fill if self.isChecked() or self.hasFocus() else edge,
                      2 if self.hasFocus() else 1.3))
        p.setBrush(fill if self.isChecked() else Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(box, 4, 4)
        if self.isChecked():
            pen = QPen(colors.color(QPalette.ColorGroup.Active,
                                    QPalette.ColorRole.HighlightedText), 2.2)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            x, y, s = box.x(), box.y(), box.width()
            p.drawPolyline([QPointF(x + s * .24, y + s * .53), QPointF(x + s * .43, y + s * .71),
                            QPointF(x + s * .77, y + s * .32)])


class Card(QFrame):
    """A titled group of rows."""

    def __init__(self, title: str) -> None:
        super().__init__()
        self.setObjectName("card")
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(18, 14, 18, 16)
        self.box.setSpacing(14)
        self.box.addWidget(label(title, "cardTitle"))

    def add(self, widget: QWidget) -> QWidget:
        self.box.addWidget(widget)
        return widget


class Row(QWidget):
    """Title and help text on the left, controls on the right."""

    def __init__(self, title: str, help_text: str = "") -> None:
        super().__init__()
        line = QHBoxLayout(self)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(16)
        text = QVBoxLayout()
        text.setSpacing(2)
        self.title = label(title)
        text.addWidget(self.title)
        self.help = label(help_text, "help", wrap=True)
        self.help.setVisible(bool(help_text))
        text.addWidget(self.help)
        line.addLayout(text, 1)
        self.controls = QHBoxLayout()
        self.controls.setSpacing(8)
        line.addLayout(self.controls)


class SettingRow(Row):
    """One setting, for ``mac`` (both, for a pair) or (None) for every controller. Subclasses
    provide the control; edits are sent after a short pause so dragging a
    slider doesn't send a request per step."""

    DELAY_MS = 300

    def __init__(self, backend: Backend, key: str, mac: Optional[str]) -> None:
        super().__init__(TITLES.get(key, S.SETTINGS[key].label), HELP.get(key, S.SETTINGS[key].help))
        self.backend, self.key, self.mac = backend, key, mac
        self._loading = False
        self._sending = 0
        self._timer = QTimer(self, singleShot=True, interval=self.DELAY_MS)
        self._timer.timeout.connect(self._send)
        self.build()

    def build(self) -> None:
        raise NotImplementedError

    def value(self):
        raise NotImplementedError

    def show_value(self, value) -> None:
        raise NotImplementedError

    def edited(self, *_args) -> None:
        if not self._loading:
            self._timer.start()

    def _send(self) -> None:
        self._sending += 1
        self.backend.change({self.key: self.value()}, self.mac, self._sent)

    def cancel(self) -> None:
        """Drop an edit that hasn't been sent yet."""
        self._timer.stop()

    def _sent(self, _ok: bool) -> None:
        self._sending -= 1
        self.update_from(self._latest)

    MIXED = " The left and right are set differently now; changing it sets both."

    def update_from(self, source) -> None:
        """``source`` is a Controller or a Snapshot (both have .settings)."""
        self._latest = source
        # Don't pull a control back while it's being changed.
        if self._timer.isActive() or self._sending or self.key not in source.settings:
            return
        value = source.settings[self.key]
        text = HELP.get(self.key, S.SETTINGS[self.key].help)
        if self.key in getattr(source, "mixed", ()):
            text += self.MIXED
        self.help.setText(text)
        self._loading = True
        self.show_value(value)
        self._loading = False


class CheckRow(SettingRow):
    DELAY_MS = 0

    def build(self) -> None:
        self.box = CheckBox(TITLES.get(self.key, S.SETTINGS[self.key].label))
        self.box.toggled.connect(self.edited)
        self.controls.addWidget(self.box)

    def value(self) -> bool:
        return self.box.isChecked()

    def show_value(self, value) -> None:
        self.box.setChecked(bool(value))


class VerticalRow(CheckRow):
    """Ticked is the setting's "off": it's stored as held sideways or not."""

    def value(self) -> bool:
        return not super().value()

    def show_value(self, value) -> None:
        super().show_value(not value)


class SliderRow(SettingRow):
    def build(self) -> None:
        setting = S.SETTINGS[self.key]
        low, high = int(setting.minimum), int(setting.maximum)
        step = max(1, (high - low) // 50)
        self.slider = QSlider(Qt.Orientation.Horizontal, minimum=low, maximum=high,
                              singleStep=step, pageStep=step * 5)
        self.slider.setFixedWidth(190)
        self.spin = QSpinBox(minimum=low, maximum=high)
        self.spin.setSuffix(" %" if "%" in setting.label else "")
        self.spin.setFixedWidth(82)
        for w in (self.slider, self.spin):
            w.setAccessibleName(TITLES.get(self.key, setting.label))
            w.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            w.wheelEvent = lambda event: event.ignore()  # scroll the page instead
            self.controls.addWidget(w)
        self.slider.valueChanged.connect(self.spin.setValue)
        self.spin.valueChanged.connect(self.slider.setValue)
        self.spin.valueChanged.connect(self.edited)

    def value(self) -> int:
        return self.spin.value()

    def show_value(self, value) -> None:
        self.spin.setValue(int(value))


class IdleRow(SettingRow):
    def build(self) -> None:
        self.combo = QComboBox()
        self.combo.setAccessibleName(TITLES[self.key])
        self.combo.wheelEvent = lambda event: event.ignore()
        for seconds, text in _IDLE_CHOICES:
            self.combo.addItem(text, seconds)
        self.combo.currentIndexChanged.connect(self.edited)
        self.controls.addWidget(self.combo)

    def value(self) -> int:
        return self.combo.currentData()

    def show_value(self, value) -> None:
        index = self.combo.findData(int(value))
        if index < 0:  # set to something else from the command line
            self.combo.addItem(f"{int(value)} seconds", int(value))
            index = self.combo.count() - 1
        self.combo.setCurrentIndex(index)


def setting_row(backend: Backend, key: str, mac: Optional[str]) -> SettingRow:
    if key == "idle_sleep_s":
        return IdleRow(backend, key, mac)
    if key == "joycon_single_sideways":
        return VerticalRow(backend, key, mac)
    return (CheckRow if S.SETTINGS[key].kind is bool else SliderRow)(backend, key, mac)
