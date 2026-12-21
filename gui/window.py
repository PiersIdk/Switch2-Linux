"""The main window: controllers down the side, a page of settings for each."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFrame, QHBoxLayout, QListWidget, QListWidgetItem, QMainWindow,
    QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QStackedWidget,
    QVBoxLayout, QWidget,
)

from ngc.back_buttons import ASSIGNABLE, BACK_BUTTONS

from .backend import JOYCON_L, JOYCON_R, PRO2, Backend, Controller, Snapshot
from .widgets import Card, CheckBox, Row, label, setting_row

STYLE = """
#card { background: palette(base); border: 1px solid palette(midlight); border-radius: 8px; }
#cardTitle { font-weight: 600; }
#title { font-size: 20px; font-weight: 600; }
#banner { background: palette(alternate-base); border: 1px solid palette(mid); border-radius: 8px; }
QListWidget { border: none; background: transparent; outline: none; }
QListWidget::item { padding: 8px 10px; border-radius: 6px; }
QListWidget::item:selected { background: palette(highlight); color: palette(highlighted-text); }
QScrollArea, #pageBody { border: none; background: transparent; }
"""

BUTTON_NAMES = {"PLUS": "+", "MINUS": "−", "L_STK": "Left stick click", "R_STK": "Right stick click",
                "UP": "D-pad up", "DOWN": "D-pad down", "LEFT": "D-pad left",
                "RIGHT": "D-pad right", "HOME": "Home", "CAPTURE": "Capture"}
MOUSE = ["joycon_mouse", "joycon_mouse_speed", "joycon_scroll_speed", "joycon_mouse_lift_off"]
STICKS = {JOYCON_L: ["stick_deadzone_left"], JOYCON_R: ["stick_deadzone_right"]}
GENERAL = ["enable_rumble", "idle_sleep_s"]


def status_text(c: Controller, running: bool) -> str:
    if not running:
        return "Service stopped"
    if not c.connected:
        return "Off"
    return "Connected" + (f" · {c.battery}%" if c.battery is not None else "")


class Page(QScrollArea):
    def __init__(self, title: str, subtitle: str = "") -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget(objectName="pageBody")
        self.box = QVBoxLayout(body)
        self.box.setContentsMargins(24, 20, 24, 24)
        self.box.setSpacing(16)
        self.title = label(title, "title")
        self.subtitle = label(subtitle, "subtitle", wrap=True)
        self.box.addWidget(self.title)
        self.box.addWidget(self.subtitle)
        self.setWidget(body)
        self.rows: list = []

    def card(self, title: str) -> Card:
        card = Card(title)
        self.box.addWidget(card)
        return card

    def settings_card(self, backend: Backend, title: str, keys: list[str],
                      mac: Optional[str]) -> Card:
        card = self.card(title)
        for key in keys:
            self.rows.append(card.add(setting_row(backend, key, mac)))
        return card


class BackButtonRow(Row):
    """GL or GR: pick a button from the list, or press it on the controller."""

    def __init__(self, backend: Backend, back: str) -> None:
        super().__init__(f"{back} acts as")
        self.backend, self.back = backend, back
        self._busy = False
        self.combo = QComboBox()
        self.combo.setAccessibleName(f"{back} acts as")
        self.combo.wheelEvent = lambda event: event.ignore()
        self.combo.addItem(f"{back} (not assigned)", "")
        for name in ASSIGNABLE:
            self.combo.addItem(BUTTON_NAMES.get(name, name), name)
        self.combo.activated.connect(self._picked)
        self.press = QPushButton("Press a button…")
        self.press.clicked.connect(lambda: self._request(f"assign {back}"))
        self.controls.addWidget(self.combo)
        self.controls.addWidget(self.press)

    def _picked(self) -> None:
        target = self.combo.currentData()
        self._request(f"set {self.back} {target}" if target else f"clear {self.back}")

    def _request(self, request: str) -> None:
        self._busy = True
        self.backend.request("BACK_BUTTON_REQUEST_PATH", request, self._done)

    def _done(self, _ok: bool) -> None:
        self._busy = False

    def refresh(self, snap: Snapshot) -> None:
        capturing = snap.state.get("back_button_capture") or ""
        self.combo.setEnabled(snap.running and not capturing)
        self.press.setEnabled(snap.running and not capturing
                              and bool(snap.state.get("pro2_connected")))
        self.press.setText("Press it now…" if capturing == self.back else "Press a button…")
        if not self._busy and not self.combo.view().isVisible():
            target = (snap.state.get("pro2_back_buttons") or {}).get(self.back, "")
            self.combo.setCurrentIndex(max(0, self.combo.findData(target)))


class ControllerPage(Page):
    def __init__(self, backend: Backend, c: Controller) -> None:
        super().__init__(c.name)
        self.backend, self.mac, self.kind, self.name = backend, c.mac, c.kind, c.name
        self.back_rows: list[BackButtonRow] = []
        self.mic_row = self.pair_button = None

        self.settings_card(backend, "Sticks", STICKS.get(
            c.kind, ["stick_deadzone_left", "stick_deadzone_right"]), c.mac)
        if c.kind == PRO2:
            card = self.card("Back buttons")
            card.add(label("These apply to every Pro Controller 2.", "help"))
            for back in BACK_BUTTONS:
                self.back_rows.append(card.add(BackButtonRow(backend, back)))
            self.capture = card.add(label("", "help", wrap=True))
            self.settings_card(backend, "Headphone jack", ["pro2_headphones", "pro2_mic"], c.mac)
            self.mic_row = self.rows[-1]
        elif c.kind in (JOYCON_L, JOYCON_R):
            self.settings_card(backend, "Mouse", MOUSE, c.mac)
            row = self.card("Joy-Con pair").add(Row(
                "Use as two controllers", "Splits a connected pair so two people can play. They "
                "pair up again after both are turned off."))
            self.pair_button = QPushButton("Split")
            self.pair_button.clicked.connect(self._split_or_join)
            row.controls.addWidget(self.pair_button)
        self.settings_card(backend, "General", GENERAL, c.mac)

        remove = QPushButton("Remove controller…")
        remove.clicked.connect(self._remove)
        line = QHBoxLayout()
        line.addWidget(remove)
        line.addStretch()
        self.box.addLayout(line)
        self.box.addStretch()

    def refresh(self, c: Controller, snap: Snapshot) -> None:
        text = status_text(c, snap.running)
        if c.connected:
            text = f"Player {c.player} · {text}"
        self.subtitle.setText(f"{text} · {c.mac}")
        for row in self.rows:
            row.update_from(c)
        for row in self.back_rows:
            row.refresh(snap)
        if self.back_rows:
            back = snap.state.get("back_button_capture")
            self.capture.setText(
                f"Press the button {back} should act as on your controller. Press {back} to cancel."
                if back else snap.state.get("back_button_result") or "")
            self.capture.setVisible(bool(self.capture.text()))
        if self.mic_row is not None:
            self.mic_row.setEnabled(c.connected)
        if self.pair_button is not None:
            split = bool(snap.state.get("joycons_split"))
            self.pair_button.setText("Join" if split else "Split")
            self.pair_button.setEnabled((snap.state.get("joycons_connected") or 0) >= 2)

    def _split_or_join(self) -> None:
        action = "join" if self.backend.now.state.get("joycons_split") else "split"
        self.backend.request("JOYCON_REQUEST_PATH", action)

    def _remove(self) -> None:
        answer = QMessageBox.question(
            self, "Remove controller", f"Remove {self.name}?\n\nIts settings are deleted too. "
            "To use it again you'll need to pair it.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Yes:
            self.backend.remove(self.mac)


class SharedPage(Page):
    def __init__(self, backend: Backend) -> None:
        super().__init__("All controllers",
                         "Used by every controller, except where you've changed a setting on the "
                         "controller's own page.")
        self.settings_card(backend, "Sticks", ["stick_deadzone_left", "stick_deadzone_right"], None)
        self.settings_card(backend, "Pro Controller 2 headphone jack",
                           ["pro2_headphones", "pro2_mic"], None)
        self.mic_row = self.rows[-1]
        self.settings_card(backend, "Joy-Con 2", [*MOUSE, "joycon_single_sideways"], None)
        self.settings_card(backend, "General", GENERAL, None)
        self.box.addStretch()

    def refresh(self, snap: Snapshot) -> None:
        for row in self.rows:
            row.update_from(snap)
        self.mic_row.setEnabled(bool(snap.running and snap.state.get("pro2_connected")))


class ServicePage(Page):
    def __init__(self, backend: Backend) -> None:
        super().__init__("Service", "Runs in the background and connects your controllers.")
        self.backend = backend
        card = self.card("Status")
        row = card.add(Row("Controller service", " "))
        self.status = row.help
        self.toggle = QPushButton("Start")
        self.toggle.clicked.connect(
            lambda: backend.service("stop" if backend.now.running else "start"))
        self.restart = QPushButton("Restart")
        self.restart.clicked.connect(lambda: backend.service("restart"))
        row.controls.addWidget(self.toggle)
        row.controls.addWidget(self.restart)
        row = card.add(Row("Start when I log in"))
        self.login = CheckBox("Start when I log in")
        self.login.clicked.connect(lambda on: backend.service("enable" if on else "disable"))
        row.controls.addWidget(self.login)

        card = self.card("Log")
        self.log = QPlainTextEdit(readOnly=True)
        self.log.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.log.setMinimumHeight(240)
        card.add(self.log)
        button = QPushButton("Refresh log")
        button.clicked.connect(self.load_log)
        line = QHBoxLayout()
        line.addWidget(button)
        line.addStretch()
        card.box.addLayout(line)
        self.box.addStretch()

    def load_log(self) -> None:
        def show(text) -> None:
            self.log.setPlainText(text if isinstance(text, str) else text[1])
            bar = self.log.verticalScrollBar()
            bar.setValue(bar.maximum())

        self.backend.logs(show)

    def refresh(self, snap: Snapshot) -> None:
        self.status.setText("Running" if snap.running else
                            "Stopped" if snap.installed else "Not installed")
        self.toggle.setText("Stop" if snap.running else "Start")
        for w in (self.toggle, self.restart, self.login):
            w.setEnabled(snap.installed)
        self.login.setChecked(self.backend.enabled)


class PairDialog(QDialog):
    """Opens the service's pairing window and waits for a controller."""

    WINDOW_S = 60

    def __init__(self, backend: Backend, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle("Add a controller")
        self.setMinimumWidth(420)
        self.backend = backend
        self.found: Optional[str] = None
        self._opened = False
        box = QVBoxLayout(self)
        box.setContentsMargins(24, 20, 24, 20)
        box.setSpacing(12)
        self.title = label("", "title", wrap=True)
        self.text = label("", wrap=True)
        self.bar = QProgressBar(textVisible=False, maximum=self.WINDOW_S)
        self.left = label("", "help")
        self.again = QPushButton()
        self.again.clicked.connect(self.start)
        self.finish = QPushButton()
        self.finish.clicked.connect(self.accept)
        line = QHBoxLayout()
        line.addStretch()
        line.addWidget(self.again)
        line.addWidget(self.finish)
        for w in (self.title, self.text, self.bar, self.left):
            box.addWidget(w)
        box.addLayout(line)
        backend.updated.connect(self.refresh)
        self.finished.connect(self._close)
        self.start()

    def start(self) -> None:
        self.found, self._opened = None, False
        self._before = {c.mac for c in self.backend.now.controllers if c.connected}
        self._show("Hold Sync on the controller",
                   "Keep holding until its lights sweep from side to side. For Joy-Cons, add the "
                   "left and right one at a time.", waiting=True)
        self.backend.request("PAIR_REQUEST_PATH", "start", self._started)

    def _started(self, ok: bool) -> None:
        if not ok:
            self._show("Pairing didn't start", "The controller service didn't respond. Try "
                       "restarting it from the Service page.")

    def _show(self, title: str, text: str, waiting: bool = False) -> None:
        self.waiting = waiting
        self.title.setText(title)
        self.text.setText(text)
        self.bar.setVisible(waiting)
        self.bar.setValue(self.WINDOW_S)
        self.left.setVisible(waiting)
        self.left.setText("Starting…")
        self.again.setVisible(not waiting)
        self.again.setText("Add another" if self.found else "Try again")
        self.finish.setText("Cancel" if waiting else "Done" if self.found else "Close")
        self.adjustSize()

    def refresh(self, snap: Snapshot) -> None:
        if not self.waiting:
            return
        for c in snap.controllers:
            if c.connected and c.mac not in self._before:
                self.found = c.mac
                self._show(f"{c.name} is connected",
                           f"It's player {c.player}. From now on, press any button on it to "
                           "connect.")
                return
        if snap.state.get("pairing"):
            self._opened = True
            left = int(snap.state.get("pairing_left_s") or 0)
            self.bar.setValue(left)
            error = snap.state.get("hub_error")
            self.left.setText(f"Bluetooth problem: {error}" if error else f"{left} seconds left")
        elif self._opened or not snap.running:
            self._show("No controller found",
                       "Check it's charged and close by, then hold Sync until the lights sweep.")

    def _close(self) -> None:
        self.backend.updated.disconnect(self.refresh)
        if self.backend.now.running:
            self.backend.request("PAIR_REQUEST_PATH", "stop")


class MainWindow(QMainWindow):
    def __init__(self, backend: Backend) -> None:
        super().__init__()
        self.backend = backend
        self.setWindowTitle("Switch 2 Controllers")
        self.resize(940, 680)
        self.setMinimumSize(QSize(760, 480))
        self.setStyleSheet(STYLE)

        self.add = QPushButton("Add controller…")
        self.add.clicked.connect(self._pair)
        self.list = QListWidget()
        self.list.setAccessibleName("Controllers and settings")
        self.list.currentItemChanged.connect(self._selected)
        side = QVBoxLayout()
        side.setContentsMargins(12, 16, 0, 12)
        side.addWidget(self.list, 1)
        side.addWidget(self.add)
        side_widget = QWidget()
        side_widget.setLayout(side)
        side_widget.setFixedWidth(230)

        self.banner = QFrame(objectName="banner")
        line = QHBoxLayout(self.banner)
        line.setContentsMargins(14, 10, 14, 10)
        self.banner_text = label("", wrap=True)
        self.banner_button = QPushButton("Start")
        self.banner_button.clicked.connect(lambda: backend.service("start"))
        line.addWidget(self.banner_text, 1)
        line.addWidget(self.banner_button)
        banner_box = QVBoxLayout()
        banner_box.setContentsMargins(24, 16, 24, 0)
        banner_box.addWidget(self.banner)

        self.stack = QStackedWidget()
        self.empty = Page("Add your first controller",
                          "Click “Add controller…”, then hold Sync on the controller.")
        self.empty.box.addStretch()
        self.shared = SharedPage(backend)
        self.service = ServicePage(backend)
        for page in (self.empty, self.shared, self.service):
            self.stack.addWidget(page)
        main = QVBoxLayout()
        main.setSpacing(0)
        main.addLayout(banner_box)
        main.addWidget(self.stack, 1)

        root = QWidget()
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(side_widget)
        outer.addLayout(main, 1)
        self.setCentralWidget(root)

        self.pages: dict[str, ControllerPage] = {}
        self._items: list[tuple[str, str]] = []
        backend.updated.connect(self.refresh)
        backend.message.connect(self._message)
        backend.refresh()

    # Sidebar ------------------------------------------------------------

    def _fill_list(self, snap: Snapshot) -> None:
        """Keys are MACs, or "empty" / "shared" / "service"."""
        items = [(c.mac, f"{c.name}\n{status_text(c, snap.running)}") for c in snap.controllers]
        items = items or [("empty", "No controllers yet")]
        items += [("shared", "All controllers"), ("service", "Service")]
        if items == self._items:
            return
        if [k for k, _ in items] == [k for k, _ in self._items]:
            for i, (_, text) in enumerate(items):
                self.list.item(i).setText(text)
        else:
            old = {k for k, _ in self._items}
            current = self.key()
            new = [k for k, _ in items if ":" in k and k not in old] if self._items else []
            self.list.blockSignals(True)
            self.list.clear()
            for key, text in items:
                item = QListWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, key)
                self.list.addItem(item)
            keys = [k for k, _ in items]
            # Show a controller that was just added.
            want = new[0] if new else current if current in keys else keys[0]
            self.list.setCurrentRow(keys.index(want))
            self.list.blockSignals(False)
        self._items = items

    def key(self) -> str:
        item = self.list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else ""

    def _selected(self, *_args) -> None:
        self._show_page(self.backend.now)
        if self.key() == "service":
            self.service.load_log()

    def _show_page(self, snap: Snapshot) -> None:
        key = self.key()
        page = {"empty": self.empty, "shared": self.shared, "service": self.service}.get(key)
        controller = next((c for c in snap.controllers if c.mac == key), None)
        if controller is not None:
            page = self.pages.get(key)
            if page is None or page.name != controller.name:
                if page is not None:
                    self._drop(key)
                page = self.pages[key] = ControllerPage(self.backend, controller)
                self.stack.addWidget(page)
            page.refresh(controller, snap)
        elif key in ("shared", "service"):
            page.refresh(snap)
        if page is not None:
            self.stack.setCurrentWidget(page)

    def _drop(self, mac: str) -> None:
        page = self.pages.pop(mac)
        self.stack.removeWidget(page)
        page.deleteLater()

    # Updates ------------------------------------------------------------

    def refresh(self, snap: Snapshot) -> None:
        self._fill_list(snap)
        self._show_page(snap)
        saved = {c.mac for c in snap.controllers}
        for mac in [m for m in self.pages if m not in saved]:
            self._drop(mac)
        self.add.setEnabled(snap.running)
        error = snap.state.get("hub_error") if snap.running else ""
        if snap.running:
            text = f"Bluetooth problem: {error}" if error else ""
        elif snap.installed:
            text = "The controller service is stopped, so controllers can't connect."
        else:
            text = ("The controller service isn't installed yet. Run “bash scripts/install.sh” in "
                    "the project folder, then come back here.")
        self.banner_text.setText(text)
        self.banner_button.setVisible(snap.installed and not snap.running)
        self.banner.setVisible(bool(text))

    def _message(self, text: str, is_error: bool) -> None:
        self.statusBar().setStyleSheet("color: #d64545;" if is_error else "")
        self.statusBar().showMessage(text, 8000)

    def _pair(self) -> None:
        PairDialog(self.backend, self).exec()
