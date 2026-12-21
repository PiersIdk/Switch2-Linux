"""What the window shows, polled from the service, and the actions it takes.

Everything that can block (requests, systemctl) runs on one worker thread, in
order, so two quick changes can't overwrite each other's request file.
"""

from __future__ import annotations

import json
import subprocess
import threading
from dataclasses import dataclass, field
from typing import Callable, Optional

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Signal

from ngc import client, config as config_mod, settings as S
from ngc.config import Config

from . import installer, updates
from .installer import SERVICE, systemctl
from .sticks import StickListener

POLL_MS = 500
SERVICE_POLL_MS = 3000
UPDATE_CHECK_MS = 24 * 3600 * 1000

PRO2, JOYCON_L, JOYCON_R, GAMECUBE, OTHER = "pro2", "joycon-l", "joycon-r", "gamecube", "other"
JOYCON_PAIR = "joycon-pair"


def kind_of(name: str) -> str:
    name = name.lower()
    if "joy-con" in name:
        return JOYCON_L if "left" in name else JOYCON_R if "right" in name else OTHER
    if "pro controller" in name:
        return PRO2
    return GAMECUBE if "gamecube" in name else OTHER


@dataclass
class Controller:
    mac: str
    name: str
    player: int
    connected: bool = False
    battery: Optional[int] = None
    settings: dict = field(default_factory=dict)
    own: list = field(default_factory=list)
    # A Joy-Con pair is one of these with its left and right in ``parts`` and
    # both addresses, joined with "+", as its ``mac``. ``mixed``: settings the
    # two have different values for.
    parts: list[Controller] = field(default_factory=list)
    mixed: list = field(default_factory=list)

    @property
    def kind(self) -> str:
        return JOYCON_PAIR if self.parts else kind_of(self.name)


def paired(controllers: list[Controller]) -> list[Controller]:
    """The list with a left and a right Joy-Con shown as one controller. Left
    alone if there are several of a side, as it isn't known who goes with whom."""
    lefts = [c for c in controllers if c.kind == JOYCON_L]
    rights = [c for c in controllers if c.kind == JOYCON_R]
    if len(lefts) != 1 or len(rights) != 1:
        return controllers
    left, right = lefts[0], rights[0]
    settings = {**left.settings}
    if "stick_deadzone_right" in right.settings:
        settings["stick_deadzone_right"] = right.settings["stick_deadzone_right"]
    pair = Controller(
        f"{left.mac}+{right.mac}", "Joy-Con 2 (Pair)", (left if left.connected else right).player,
        left.connected or right.connected, None, settings, sorted({*left.own, *right.own}),
        [left, right],
        [k for k, v in left.settings.items()
         if not k.startswith("stick_deadzone") and right.settings.get(k) != v])
    first = min(controllers.index(left), controllers.index(right))
    rest = [c for c in controllers if c is not left and c is not right]
    return [*rest[:first], pair, *rest[first:]]


@dataclass
class Snapshot:
    installed: bool = True
    running: bool = False
    controllers: list[Controller] = field(default_factory=list)
    settings: dict = field(default_factory=dict)
    state: dict = field(default_factory=dict)   # the service's state.json

    @property
    def singles(self) -> list[Controller]:
        """Every controller, with a pair's two Joy-Cons separately."""
        return [part for c in self.controllers for part in (c.parts or [c])]


def _each(mac: Optional[str], action: Callable) -> tuple[bool, str]:
    """Do something for a controller, or for each half of a pair."""
    ok, message = True, ""
    for one in mac.split("+") if mac else [None]:
        ok, message = action(one)
        if not ok:
            break
    return ok, message


def _saved_config() -> Config:
    """config.json as it is on disk (Config.load also looks for an adapter)."""
    try:
        data = json.loads(config_mod.CONFIG_PATH.read_text())
        config = Config(**{k: v for k, v in data.items() if k in Config.__dataclass_fields__})
        config._migrate()
        return config
    except (OSError, ValueError, TypeError, AttributeError):
        return Config()


def snapshot(installed: bool) -> Snapshot:
    state = client.live_state()
    if state is not None:
        controllers = [
            Controller(c["mac"], c.get("name") or "Switch 2 controller", c.get("player") or 0,
                       bool(c.get("connected")), c.get("battery_pct"),
                       c.get("settings") or {}, c.get("own_settings") or [])
            for c in state.get("controllers") or []
        ]
        if not state.get("joycons_split"):
            controllers = paired(controllers)
        # Connected ones first, by player; the rest stay in the order they were added.
        controllers.sort(key=lambda c: (not c.connected, c.player if c.connected else 0))
        return Snapshot(True, True, controllers, state.get("settings") or {}, state)
    config = _saved_config()
    controllers = [
        Controller(e.mac, e.name or "Switch 2 controller", e.player,
                   settings=S.current(config, e.mac), own=sorted(config.overrides(e.mac)))
        for e in config.entries()
    ]
    return Snapshot(installed, False, paired(controllers), S.current(config),
                    {"pro2_back_buttons": config.pro2_back_buttons})


def service_action(action: str) -> tuple[bool, str]:
    """start / stop / restart / enable / disable the service."""
    if action in ("start", "restart"):
        systemctl("reset-failed", SERVICE)
    ok, out = systemctl(action, SERVICE)
    return ok, "" if ok else f"Couldn't {action} the controller service: {out}"


def service_logs(lines: int = 200) -> str:
    try:
        r = subprocess.run(["journalctl", "--user", "-u", SERVICE, "-n", str(lines),
                            "--no-pager", "-o", "short-iso"],
                           capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError) as exc:
        return str(exc)
    return (r.stdout or r.stderr).strip()


class _Job(QRunnable):
    def __init__(self, fn: Callable, done: Callable) -> None:
        super().__init__()
        self._fn, self._done = fn, done

    def run(self) -> None:
        try:
            result = self._fn()
        except Exception as exc:  # noqa: BLE001
            result = (False, str(exc))
        try:
            self._done(result)
        except RuntimeError:
            pass  # the app closed while this was running


class Backend(QObject):
    updated = Signal(object)          # Snapshot
    message = Signal(str, bool)       # text, is an error
    _finished = Signal(object, object)
    _progress = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.now = Snapshot()
        self.setup = installer.Status("current")
        self.steam: Optional[bool] = None   # Steam's Bluetooth setting, if it has one
        self.motion_blocked = False         # games may not read motion sensors
        self.checked = False                # the above have been looked up
        self.busy = ""                      # what setup is doing right now
        self.new_version = ""               # a newer release on GitHub
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        # systemctl polling mustn't wait behind a slow request.
        self._poll_pool = QThreadPool(self)
        self._poll_pool.setMaxThreadCount(1)
        self._update_timer = QTimer(self, interval=UPDATE_CHECK_MS)
        self._update_timer.timeout.connect(self.check_updates)
        self.sticks = StickListener(self)
        self._finished.connect(lambda callback, result: callback(result))
        self._progress.connect(self._set_busy)
        self._timer = QTimer(self, interval=POLL_MS)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()
        self._service_timer = QTimer(self, interval=SERVICE_POLL_MS)
        self._service_timer.timeout.connect(self._poll_service)
        self._service_timer.start()
        self._poll_service()

    def close(self) -> None:
        self._timer.stop()
        self._service_timer.stop()
        self._update_timer.stop()
        self._pool.waitForDone(5000)
        self._poll_pool.waitForDone(5000)
        self.sticks.close()

    def refresh(self) -> None:
        self.now = snapshot(self.setup.installed)
        self.updated.emit(self.now)

    def _poll_service(self) -> None:
        def check():
            return (installer.status(), installer.steam_scanning(),
                    installer.uinput_ready() and not installer.motion_rule_present())

        def done(result) -> None:
            if isinstance(result[0], installer.Status):
                self.setup, self.steam, self.motion_blocked = result
                self.checked = True
            self.refresh()

        self._start(self._poll_pool, check, done)

    def _start(self, pool: QThreadPool, fn: Callable, done: Callable) -> None:
        pool.start(_Job(fn, lambda result: self._finished.emit(done, result)))

    def run(self, fn: Callable[[], tuple[bool, str]], done: Optional[Callable] = None,
            quiet: bool = False) -> None:
        """Run a blocking action returning (ok, message), report it, then call
        done(ok) on the GUI thread."""
        def finish(result) -> None:
            ok, text = result
            if text and not (ok and quiet):
                self.message.emit(text, not ok)
            self.refresh()
            if done is not None:
                done(ok)

        self._start(self._pool, fn, finish)

    # Actions ------------------------------------------------------------

    def change(self, changes: dict, mac: Optional[str], done: Optional[Callable] = None) -> None:
        self.run(lambda: _each(mac, lambda m: client.change_settings(changes, m)), done, quiet=True)

    def request(self, path_name: str, payload: str, done: Optional[Callable] = None) -> None:
        def send() -> tuple[bool, str]:
            ok = client.send_request(getattr(client, path_name), payload)
            return ok, "" if ok else client.NO_ANSWER

        self.run(send, done)

    def remove(self, mac: str) -> None:
        self.run(lambda: _each(mac, client.remove_controller))

    def service(self, action: str) -> None:
        self.run(lambda: service_action(action), lambda ok: self._poll_service())

    def _set_busy(self, text: str) -> None:
        self.busy = text
        self.updated.emit(self.now)

    def _long(self, start_text: str, fn, done: Optional[Callable] = None) -> None:
        def finish(ok: bool) -> None:
            self._set_busy("")
            self._poll_service()
            if done is not None:
                done(ok)

        self._set_busy(start_text)
        self.run(fn, finish)

    def install(self) -> None:
        self._long("Setting up…", lambda: installer.install(self._progress.emit))

    def uninstall(self, delete_settings: bool, done: Callable) -> None:
        self._long("Uninstalling…", lambda: installer.uninstall(delete_settings), done)

    def grant_motion(self) -> None:
        self._long("Waiting for your password…", installer.grant_access)

    def set_steam(self, on: bool) -> None:
        self.run(lambda: installer.set_steam_scanning(on), lambda ok: self._poll_service())

    def check_updates(self) -> None:
        """Look for a newer release now, and daily while the app is open."""
        if not updates.enabled():
            return
        self._update_timer.start()

        def done(result) -> None:
            if isinstance(result, str) and updates.enabled():
                self.new_version = result
                self.updated.emit(self.now)

        # Not on a pool: closing the app would wait for a slow connection.
        job = _Job(updates.latest, lambda result: self._finished.emit(done, result))
        threading.Thread(target=job.run, name="update-check", daemon=True).start()

    def set_update_check(self, on: bool) -> None:
        try:
            updates.set_enabled(on)
        except OSError as exc:
            self.message.emit(f"Couldn't save that: {exc}", True)
        self.new_version = ""
        self._update_timer.stop()
        self.check_updates()
        self.updated.emit(self.now)

    def logs(self, done: Callable[[str], None]) -> None:
        self._start(self._poll_pool, service_logs, done)
