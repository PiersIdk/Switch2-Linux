"""Talking to the running controller service, for the CLI and the GUI.

The service owns config.json while it runs. Others leave it a request file and
read the outcome from state.json. With no service running, settings and GL/GR
assignments are written to config.json directly. Doesn't import the Bluetooth
or uinput code, so a GUI can use it with only the standard library.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Optional

from . import settings as S
from . import status
from .config import CONFIG_DIR, Config

# "split" / "join": checked every status interval (1.5 s).
JOYCON_REQUEST_PATH = CONFIG_DIR / "joycon-request"
# "assign GL|GR" / "set GL|GR BUTTON" / "clear [GL|GR]": checked every 0.1 s so
# the 5 s capture window starts right away.
BACK_BUTTON_REQUEST_PATH = CONFIG_DIR / "backbutton-request"
# "start" / "stop" a pairing window, during which the service also takes
# Switch 2 controllers that aren't saved yet (Sync held), saves and bonds them.
PAIR_REQUEST_PATH = CONFIG_DIR / "pair-request"
# MAC of a saved controller to disconnect and forget.
REMOVE_REQUEST_PATH = CONFIG_DIR / "remove-request"
# {"controller": MAC or "MAC+MAC", "socket": path}: send that controller's sticks there for a
# few seconds (see monitor.py).
MONITOR_REQUEST_PATH = CONFIG_DIR / "monitor-request"

STATE_FRESH_S = 8.0
NO_ANSWER = "The controller service didn't respond; nothing changed."


def read_state() -> dict:
    """The service's last published state, however old ({} if none)."""
    try:
        data = json.loads(status.STATE_PATH.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def live_state() -> Optional[dict]:
    """The service's state, or None if it isn't running."""
    state = read_state()
    if state and time.time() - float(state.get("updated_at") or 0) < STATE_FRESH_S:
        return state
    return None


def send_request(path: Path, payload: str, timeout: float = 4.0) -> bool:
    """Leave a request for the running service and wait until it takes it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(payload)
    tmp.replace(path)
    if _wait(lambda: not path.exists(), timeout):
        return True
    path.unlink(missing_ok=True)
    return False


def _wait(check, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.05)
    return False


def change_settings(changes: dict, mac: Optional[str] = None) -> tuple[bool, str]:
    """Change settings for every controller, or just ``mac`` (None as a value
    resets it). Returns (changed, message)."""
    mac = mac.upper() if mac else None
    try:
        changes = S.validate(changes, mac)
        state = live_state()
        if state is None:
            needs = [k for k in changes if S.SETTINGS[k].needs_pro2]
            if needs:
                raise ValueError(f"{needs[0]} can only be changed while the Pro Controller 2 "
                                 "is connected, and the controller service isn't running")
            config = Config.load()
            config.change_settings(changes, mac)
            config.save()
            return True, "Saved. The controller service isn't running; it'll use these when it starts."
    except ValueError as exc:
        return False, f"Not changed: {exc}"
    before = state.get("settings_count")
    request = changes if mac is None else {"controller": mac, "changes": changes}
    if not send_request(S.SETTINGS_REQUEST_PATH, json.dumps(request)):
        return False, NO_ANSWER
    # Turning audio devices on or off can take a few seconds.
    if not _wait(lambda: read_state().get("settings_count") != before, 15.0):
        return False, "The controller service took the change but hasn't confirmed it."
    result = read_state().get("settings_result") or "Saved."
    return result == "Saved.", result


def remove_controller(mac: str) -> tuple[bool, str]:
    """Forget a saved controller, disconnecting it if it's on."""
    mac = mac.upper()

    def saved(controllers) -> bool:
        return any(str(c.get("mac", "")).upper() == mac for c in controllers or [])

    state = live_state()
    if state is None:
        config = Config.load()
        if not config.remove_controller(mac):
            return False, f"Controller {mac} is not in your saved list."
        config.save()
        return True, f"Removed {mac}."
    if not saved(state.get("controllers")):
        return False, f"Controller {mac} is not in your saved list."
    if not send_request(REMOVE_REQUEST_PATH, mac):
        return False, NO_ANSWER
    if not _wait(lambda: not saved(read_state().get("controllers")), 10.0):
        return False, f"The controller service hasn't removed {mac} yet."
    return True, f"Removed {mac}."
