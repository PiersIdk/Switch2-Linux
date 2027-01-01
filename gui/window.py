"""The main window: controllers down the side, a page of settings for each."""

from __future__ import annotations

import time
from typing import Optional

from PySide6.QtCore import QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QPainter
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFrame, QHBoxLayout, QListWidget, QListWidgetItem, QMainWindow,
    QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QStackedWidget,
    QVBoxLayout, QWidget,
)

from ngc import __version__
from ngc.back_buttons import ASSIGNABLE, BACK_BUTTONS
from ngc.config import Config

from . import appearance, installer, updates
from .backend import GAMECUBE, JOYCON_L, JOYCON_PAIR, JOYCON_R, PRO2, Backend, Controller, Snapshot
from .sticks import StickPreview
from .theme import Glass
from .widgets import Card, CheckBox, Row, label, setting_row

_DEFAULTS = Config()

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
    if c.parts:
        def battery(part: Controller) -> str:
            return f" {part.battery}%" if part.battery is not None else ""
        left, right = c.parts
        if left.connected and right.connected:
            return f"Connected · L{battery(left)} · R{battery(right)}"
        return f"Only left on{battery(left)}" if left.connected else f"Only right on{battery(right)}"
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

    def reset_button(self, backend: Backend, mac: Optional[str], question: str) -> QPushButton:
        """Puts this page's settings back. Off while there's nothing to reset."""
        def reset() -> None:
            answer = QMessageBox.question(
                self, "Reset settings", question,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel)
            if answer == QMessageBox.StandardButton.Yes and self._changed:
                for row in self.rows:
                    row.cancel()
                backend.change(dict.fromkeys(self._changed), mac)

        self._changed: list[str] = []
        self.reset = QPushButton("Reset settings to default…")
        self.reset.setEnabled(False)
        self.reset.clicked.connect(reset)
        return self.reset

    def set_changed(self, keys) -> None:
        """Which settings aren't at their default. Ones that can't be changed
        now (the mic, with its controller off) are left out."""
        self._changed = [row.key for row in self.rows if row.key in keys and row.isEnabled()]
        self.reset.setEnabled(bool(self._changed))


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

        if c.parts:
            left, right = c.parts
            card = self.settings_card(backend, "Sticks", ["stick_deadzone_left"], left.mac)
            self.rows.append(card.add(setting_row(backend, "stick_deadzone_right", right.mac)))
        else:
            card = self.settings_card(backend, "Sticks and triggers" if c.kind == GAMECUBE else "Sticks", STICKS.get(
                c.kind, ["stick_deadzone_left", "stick_deadzone_right"]), c.mac)
        sliders = {row.key.rsplit("_", 1)[1]: row for row in self.rows}
        self.preview = StickPreview(backend.sticks, c.mac,
                                    {side: row.value for side, row in sliders.items()},
                                    lambda found: [sliders[side].spin.setValue(value)
                                                   for side, value in found.items()],
                                    triggers=c.kind == GAMECUBE)
        for row in sliders.values():
            row.spin.valueChanged.connect(self.preview.redraw)
        card.box.insertWidget(1, self.preview)
        self._was_connected: list[bool] = []
        self._switched_at = 0.0
        if c.kind == PRO2:
            card = self.card("Back buttons")
            card.add(label("These apply to every Pro Controller 2.", "help"))
            for back in BACK_BUTTONS:
                self.back_rows.append(card.add(BackButtonRow(backend, back)))
            self.capture = card.add(label("", "help", wrap=True))
            self.settings_card(backend, "Headphone jack", ["pro2_headphones", "pro2_mic"], c.mac)
            self.mic_row = self.rows[-1]
        elif c.kind in (JOYCON_L, JOYCON_R, JOYCON_PAIR):
            if not c.parts:
                self.settings_card(backend, "Orientation", ["joycon_single_sideways"], c.mac)
            self.settings_card(backend, "Mouse", MOUSE, c.mac)
            row = self.pair_row = Row("Use as two controllers" if c.parts else "Use as a pair", " ")
            self.card("Joy-Con pair").add(row)
            self.pair_button = QPushButton("Split" if c.parts else "Join")
            self.pair_button.clicked.connect(self._split_or_join)
            row.controls.addWidget(self.pair_button)
        self.settings_card(backend, "General", GENERAL, c.mac)

        remove = QPushButton("Remove both…" if c.parts else "Remove controller…")
        remove.clicked.connect(self._remove)
        line = QHBoxLayout()
        text = (f"Reset the settings on this page for {c.name}?\n\nIt'll use the ones on the All "
                "controllers page, which are the defaults unless you've changed them.")
        if c.kind == PRO2:
            text += " The GL and GR buttons keep what they're set to."
        line.addWidget(self.reset_button(backend, c.mac, text))
        line.addWidget(remove)
        line.addStretch()
        self.box.addLayout(line)
        self.box.addStretch()

    def refresh(self, c: Controller, snap: Snapshot) -> None:
        text = status_text(c, snap.running)
        if c.connected:
            text = f"Player {c.player} · {text}"
        self.subtitle.setText(f"{text} · {c.mac.replace('+', ' and ')}")
        connected = [part.connected for part in c.parts or [c]]
        if connected != self._was_connected:
            self._was_connected = connected
            if c.parts:
                self.preview.set_connected(all(connected), "Turn both Joy-Cons on to calibrate them."
                                           if any(connected) else
                                           "Turn the Joy-Cons on to see their sticks move here.")
            else:
                self.preview.set_connected(c.connected)
        window = self.window()
        if c.connected and window.isVisible() and not window.isMinimized():
            self.backend.sticks.watch(c.mac)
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
        self.set_changed(c.own)
        if self.pair_button is not None:
            both = (snap.state.get("joycons_connected") or 0) >= 2
            split = bool(snap.state.get("joycons_split"))
            self.preview.sideways = (not c.parts and (split or not both)
                                     and bool(c.settings.get("joycon_single_sideways")))
            # The service takes a moment, then this page is replaced.
            waiting = time.monotonic() - self._switched_at < 5.0
            self.pair_button.setEnabled(both and (split or bool(c.parts)) and not waiting)
            self.pair_row.help.setText(
                ("Splitting…" if c.parts else "Joining…") if waiting else
                "Splits them so two people can play, each with one Joy-Con. They pair up again "
                "after both are turned off." if c.parts else
                "Makes the left and right one controller again." if split else
                "A left and a right Joy-Con pair up by themselves when both are on.")

    def _split_or_join(self) -> None:
        action = "join" if self.backend.now.state.get("joycons_split") else "split"
        self._switched_at = time.monotonic()
        self.pair_button.setEnabled(False)

        def done(ok: bool) -> None:
            if not ok:
                self._switched_at = 0.0

        self.backend.request("JOYCON_REQUEST_PATH", action, done)

    def _remove(self) -> None:
        answer = QMessageBox.question(
            self, "Remove controller", (
                "Remove both Joy-Cons?\n\nTheir settings are deleted too. To use them again "
                "you'll need to pair them." if self.kind == JOYCON_PAIR else
                f"Remove {self.name}?\n\nIts settings are deleted too. To use it again you'll "
                "need to pair it."),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Yes:
            self.backend.remove(self.mac)


class SetupPage(Page):
    """First run: nothing is installed yet."""

    def __init__(self, backend: Backend) -> None:
        super().__init__("Set up Switch 2 controllers",
                         "Installs a small service that connects your controllers in the "
                         "background, starting when you log in.")
        self.backend = backend
        card = self.card("What happens")
        for text in (
            f"The app is copied to {installer.install_dir()} and added to your app menu.",
            "Your system already allows virtual controllers, so no password is needed."
            if installer.uinput_ready() else
            "You'll be asked for your password, to let apps create virtual controllers.",
            "Pairings and settings from an earlier install are kept. You can uninstall from the "
            "Service page.",
        ):
            card.add(label(text, wrap=True))
        if not installer.has_runtime():
            card.add(label("You're running from source, so this downloads Python and Qt first.",
                           "help", wrap=True))
        self.button = QPushButton("Set up")
        self.button.clicked.connect(backend.install)
        self.bar = QProgressBar(textVisible=False, minimum=0, maximum=0)
        self.progress = label("", "help", wrap=True)
        self.error = label("", wrap=True)
        backend.message.connect(self._message)
        line = QHBoxLayout()
        line.addWidget(self.button)
        line.addStretch()
        self.box.addLayout(line)
        for w in (self.bar, self.progress, self.error):
            self.box.addWidget(w)
        self.box.addStretch()

    def _message(self, text: str, is_error: bool) -> None:
        self.error.setText(text if is_error else "")

    def refresh(self) -> None:
        busy = self.backend.busy
        self.button.setEnabled(not busy)
        self.bar.setVisible(bool(busy))
        self.progress.setVisible(bool(busy))
        self.progress.setText(busy)
        self.error.setVisible(bool(self.error.text()) and not busy)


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
        line = QHBoxLayout()
        line.addWidget(self.reset_button(
            backend, None, "Reset the settings on this page to their defaults?\n\nSettings you've "
            "changed on a controller's own page stay as they are."))
        line.addStretch()
        self.box.addLayout(line)
        self.box.addStretch()

    def refresh(self, snap: Snapshot) -> None:
        for row in self.rows:
            row.update_from(snap)
        self.mic_row.setEnabled(bool(snap.running and snap.state.get("pro2_connected")))
        self.set_changed([key for key, value in snap.settings.items()
                          if value != getattr(_DEFAULTS, key)])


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

        self.steam_row = card.add(Row(
            "Let Steam scan for Bluetooth controllers",
            "Steam scans all the time, which can stop these controllers connecting. If they won't "
            "connect, close Steam and untick this. If Steam then turns Bluetooth off in Game "
            "Mode, tick it again."))
        self.steam = CheckBox("Let Steam scan for Bluetooth controllers")
        self.steam.clicked.connect(backend.set_steam)
        self.steam_row.controls.addWidget(self.steam)
        self.motion_row = card.add(Row(
            "Motion controls in Steam games",
            "Your system may stop games reading the motion sensors directly. Allowing it needs "
            "your password. Emulators that use a motion server (DSU) don't need this."))
        allow = QPushButton("Allow…")
        allow.clicked.connect(backend.grant_motion)
        self.motion_row.controls.addWidget(allow)
        self.game_row = card.add(Row(
            "Fix a Steam game",
            "For games where the sticks do nothing, directions drop when you press a button, or "
            "the controller isn't seen. Copy this, then in Steam right-click the game, choose "
            "Properties, and paste it into Launch Options. Turn the controller on before "
            "starting the game."))
        self.copy = QPushButton("Copy launch option")
        self.copy.clicked.connect(self._copy_option)
        self.game_row.controls.addWidget(self.copy)
        self.remove_row = card.add(Row("Uninstall", " "))
        remove = QPushButton("Uninstall…")
        remove.clicked.connect(self._uninstall)
        self.remove_row.controls.addWidget(remove)
        self.actions = [allow, remove, self.steam]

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
            w.setEnabled(self.backend.setup.installed and not self.backend.busy)
        for w in self.actions:
            w.setEnabled(not self.backend.busy)
        self.login.setChecked(self.backend.setup.enabled)
        self.steam_row.setVisible(self.backend.steam is not None)
        self.steam.setChecked(bool(self.backend.steam))
        self.motion_row.setVisible(self.backend.motion_blocked)
        self.game_row.setVisible(bool(installer.game_option()))
        self.remove_row.setVisible(self.backend.setup.installed)
        self.remove_row.help.setText(f"Installed in {self.backend.setup.folder}")

    def _copy_option(self) -> None:
        QApplication.clipboard().setText(installer.game_option())
        self.copy.setText("Copied")
        QTimer.singleShot(2000, self.copy, lambda: self.copy.setText("Copy launch option"))

    def _uninstall(self) -> None:
        box = QMessageBox(QMessageBox.Icon.Question, "Uninstall",
                          "Uninstall the controller service?\n\nYour controllers won't work with "
                          "this computer until you set it up again.", parent=self)
        settings = QCheckBox("Also delete pairings and settings")
        box.setCheckBox(settings)
        yes = box.addButton("Uninstall", QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(box.addButton(QMessageBox.StandardButton.Cancel))
        box.exec()
        if box.clickedButton() is yes:
            self.backend.uninstall(settings.isChecked(), self._uninstalled)

    def _uninstalled(self, ok: bool) -> None:
        if ok and installer.SOURCE == installer.install_dir():
            # This window was running from the files that are now gone.
            QMessageBox.information(self, "Uninstalled", "Switch 2 Controllers was uninstalled.")
            QApplication.quit()


class AppPage(Page):
    """Settings for this app's window, not the service."""

    def __init__(self, backend: Backend) -> None:
        super().__init__("App", f"Settings for this window. This is version {__version__}.")
        card = self.card("Appearance")
        row = card.add(Row("Theme", "Match system follows your desktop's light or dark setting."))
        self.appearance = QComboBox()
        self.appearance.setAccessibleName("Theme")
        for key, name in appearance.MODES.items():
            self.appearance.addItem(name, key)
        self.appearance.setCurrentIndex(self.appearance.findData(appearance.mode()))
        row.controls.addWidget(self.appearance)
        card = self.card("Updates")
        row = card.add(Row(
            "Check for new versions",
            "Asks GitHub once a day while the app is open, and shows a banner when there's "
            "a new version."))
        self.updates = CheckBox("Check for new versions")
        self.updates.setChecked(updates.enabled())
        self.updates.clicked.connect(backend.set_update_check)
        row.controls.addWidget(self.updates)
        self.box.addStretch()

    def refresh(self, _snap: Snapshot) -> None:
        pass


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
        self._before = {c.mac for c in self.backend.now.singles if c.connected}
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
        for c in snap.singles:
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
        self._glass: Optional[Glass] = None
        self.setWindowTitle("Switch 2 Controllers")
        self.resize(940, 680)
        self.setMinimumSize(QSize(760, 480))
        self.theme = appearance.Appearance(QApplication.instance())
        if self.theme.can_glass:
            # Only possible before the window is shown; a solid background is
            # painted instead whenever the see-through colours aren't used.
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.theme.changed.connect(self._set_colors)
        self.theme.apply()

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
        self.banner_button.clicked.connect(self._banner_action)
        line.addWidget(self.banner_text, 1)
        line.addWidget(self.banner_button)
        self.banner_later = QPushButton("Not now")
        self.banner_later.clicked.connect(self._skip_version)
        line.addWidget(self.banner_later)
        banner_box = QVBoxLayout()
        banner_box.setContentsMargins(24, 16, 24, 0)
        banner_box.addWidget(self.banner)

        self.stack = QStackedWidget()
        self.empty = Page("Add your first controller",
                          "Click “Add controller…”, then hold Sync on the controller.")
        self.empty.box.addStretch()
        self.setup = SetupPage(backend)
        self.shared = SharedPage(backend)
        self.service = ServicePage(backend)
        self.app_page = AppPage(backend)
        for page in (self.empty, self.setup, self.shared, self.service, self.app_page):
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
        self._skipped = ""   # a new version the user said "Not now" to
        backend.updated.connect(self.refresh)
        backend.message.connect(self._message)
        self.app_page.appearance.activated.connect(self._choose_appearance)
        backend.refresh()

    def _choose_appearance(self, index: int) -> None:
        try:
            self.theme.choose(self.app_page.appearance.itemData(index))
        except OSError as exc:
            self._message(f"Couldn't save that: {exc}", True)

    def _set_colors(self, _palette, glass: Optional[Glass]) -> None:
        if not self.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground):
            glass = None   # a see-through scheme chosen after the window opened
        self._glass = glass
        style = STYLE
        if glass is not None:
            style += "#card, #banner { background: rgba(%d, %d, %d, %d); }" % glass.card.getRgb()
        self.setStyleSheet("")   # so palette() in the style is looked up again
        self.setStyleSheet(style)
        self.update()

    def paintEvent(self, event) -> None:
        if not self.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground):
            super().paintEvent(event)
            return
        p = QPainter(self)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.fillRect(event.rect(), self._glass.window if self._glass else self.palette().window())

    @property
    def needs_setup(self) -> bool:
        return not self.backend.setup.installed and not self.backend.now.running

    def _skip_version(self) -> None:
        self._skipped = self.backend.new_version
        self.refresh(self.backend.now)

    def _banner_action(self) -> None:
        if self.banner_button.text() == "Download":
            QDesktopServices.openUrl(QUrl(updates.page(self.backend.new_version)))
        elif self.backend.setup.kind in ("update", "broken", "other"):
            self.backend.install()
        else:
            self.backend.service("start")

    # Sidebar ------------------------------------------------------------

    def _fill_list(self, snap: Snapshot) -> None:
        """Keys are MACs ("LEFT+RIGHT" for a pair), or "empty" / "shared" / "service" / "app"."""
        items = [(c.mac, f"{c.name}\n{status_text(c, snap.running)}") for c in snap.controllers]
        items = items or [("empty", "No controllers yet")]
        items += [("shared", "All controllers"), ("service", "Service"), ("app", "App")]
        if items == self._items:
            return
        if [k for k, _ in items] == [k for k, _ in self._items]:
            for i, (_, text) in enumerate(items):
                self.list.item(i).setText(text)
        else:
            old = {mac for k, _ in self._items for mac in k.split("+")}
            current = self.key()
            new = [k for k, _ in items
                   if ":" in k and not old.issuperset(k.split("+"))] if self._items else []
            # The page's Joy-Cons, after they've been split or joined.
            same = [k for k, _ in items if set(k.split("+")) & set(current.split("+"))]
            self.list.blockSignals(True)
            self.list.clear()
            for key, text in items:
                item = QListWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, key)
                self.list.addItem(item)
            keys = [k for k, _ in items]
            # Show a controller that was just added.
            want = (new or same or keys)[0]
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
        page = {"empty": self.empty, "shared": self.shared, "service": self.service,
                "app": self.app_page}.get(key)
        controller = next((c for c in snap.controllers if c.mac == key), None)
        if controller is not None:
            page = self.pages.get(key)
            if page is None or page.name != controller.name:
                if page is not None:
                    self._drop(key)
                page = self.pages[key] = ControllerPage(self.backend, controller)
                self.stack.addWidget(page)
            page.refresh(controller, snap)
        elif key in ("shared", "service", "app"):
            page.refresh(snap)
        if self.needs_setup and key not in ("service", "app"):
            page = self.setup
            page.refresh()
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
        text, button = self._banner(snap)
        self.banner_text.setText(text)
        self.banner_button.setText(button)
        self.banner_button.setVisible(bool(button))
        self.banner_later.setVisible(button == "Download")
        self.banner.setVisible(bool(text))

    def _banner(self, snap: Snapshot) -> tuple[str, str]:
        """The notice above the page and its button's text."""
        setup, error = self.backend.setup, snap.state.get("hub_error")
        if self.needs_setup or not self.backend.checked:
            return "", ""  # the setup page says it all
        if self.backend.busy:
            return self.backend.busy, ""
        if setup.kind == "broken":
            return "The controller service's files are missing.", "Repair"
        if setup.kind == "update":
            return "The installed controller service is a different version from this app.", "Update"
        if setup.kind == "other":
            return (f"The controller service runs from {setup.folder}. You can switch to this "
                    "app's own copy; pairings and settings are kept."), "Switch"
        if snap.running and error:
            return f"Bluetooth problem: {error}", ""
        if not snap.running:
            return "The controller service is stopped, so controllers can't connect.", "Start"
        new = self.backend.new_version
        if new and new != self._skipped:
            return f"Version {new} is available. Download it, open it and click Update.", "Download"
        return "", ""

    def _message(self, text: str, is_error: bool) -> None:
        self.statusBar().setStyleSheet("color: #d64545;" if is_error else "")
        self.statusBar().showMessage(text, 8000)

    def _pair(self) -> None:
        PairDialog(self.backend, self).exec()
