"""User-facing settings: one schema shared by the bridge, the CLI and GUIs.

Every setting here is a field on Config. A GUI or `ngc settings set` changes
them through a request file (SETTINGS_REQUEST_PATH, a JSON object of
key -> value) that the running bridge picks up, validates, saves and applies
straight away, so the bridge stays the only writer of config.json while it
runs. The current values are published in state.json under "settings". With
no bridge running, the CLI writes config.json directly.

To change one controller only, wrap the change set:
{"controller": "AA:BB:CC:DD:EE:FF", "changes": {...}}. Its own values are saved
with it in config.json and win over the shared ones. In either form, null puts
a setting back to its default (or, for one controller, to the shared value).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Optional

from .config import CONFIG_DIR

SETTINGS_REQUEST_PATH = CONFIG_DIR / "settings-request"


@dataclass(frozen=True)
class Setting:
    key: str
    kind: type            # bool, int or float
    label: str
    help: str
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    needs_pro2: bool = False      # only changes while a Pro Controller 2 is on


SETTINGS: dict[str, Setting] = {s.key: s for s in (
    Setting("stick_deadzone_left", int, "Left stick deadzone (%)",
            "Stick movement below this share of full tilt is ignored. 0 = off.", 0, 50),
    Setting("stick_deadzone_right", int, "Right stick deadzone (%)",
            "Stick movement below this share of full tilt is ignored. 0 = off.", 0, 50),
    Setting("pro2_headphones", bool, "Pro Controller 2 headphones",
            "Show the Pro Controller 2's headphone jack as an audio output."),
    Setting("pro2_mic", bool, "Pro Controller 2 headset mic",
            "Show a headset mic plugged into the Pro Controller 2 as an audio input. "
            "Motion controls work poorly or not at all while it's on. "
            "Can only be changed while the controller is connected.", needs_pro2=True),
    Setting("joycon_mouse", bool, "Joy-Con mouse mode",
            "A Joy-Con 2 resting on a surface becomes a mouse."),
    Setting("joycon_mouse_lift_off", int, "Joy-Con mouse lift-off distance",
            "Optical reading below which a Joy-Con counts as on a surface "
            "(~150 on a desk, ~3000 held up). Raise to keep mouse mode while lifted.",
            100, 3000),
    Setting("joycon_mouse_speed", int, "Joy-Con mouse pointer speed (%)",
            "How far the pointer moves as a Joy-Con slides. 100 = normal.", 10, 500),
    Setting("joycon_scroll_speed", int, "Joy-Con mouse scroll speed (%)",
            "How fast the stick scrolls while a Joy-Con is a mouse. 100 = normal.", 10, 500),
    Setting("joycon_single_sideways", bool, "Lone Joy-Con held sideways",
            "On: a Joy-Con used by itself is held sideways, with SL / SR as L / R. "
            "Off: it's held upright and works as labelled."),
    Setting("enable_rumble", bool, "Rumble",
            "Let games rumble the controllers."),
    Setting("idle_sleep_s", int, "Sleep after idle (seconds)",
            "Disconnect a controller after this long without a button press. 0 = never.",
            0, 3600),
)}

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


def coerce(key: str, value: Any) -> Any:
    """Validate one setting; returns the stored value or raises ValueError."""
    setting = SETTINGS.get(key)
    if setting is None:
        raise ValueError(f"unknown setting {key!r}")
    if setting.kind is bool:
        if isinstance(value, bool):
            return value
        text = str(value).strip().lower()
        if text in _TRUE:
            return True
        if text in _FALSE:
            return False
        raise ValueError(f"{key} must be on or off")
    try:
        number = setting.kind(float(value))
    except (TypeError, ValueError, OverflowError):  # Overflow: infinity
        raise ValueError(f"{key} must be a number") from None
    if setting.minimum is not None and number < setting.minimum:
        raise ValueError(f"{key} must be at least {setting.minimum:g}")
    if setting.maximum is not None and number > setting.maximum:
        raise ValueError(f"{key} must be at most {setting.maximum:g}")
    return number


def validate(changes: dict, mac: Optional[str] = None) -> dict:
    """Coerce every key of a change set (None = reset); raises ValueError on
    the first bad one. With ``mac``, it's for that controller only."""
    if not isinstance(changes, dict):
        raise ValueError("settings request must be a JSON object")
    out = {}
    for key, value in changes.items():
        if key not in SETTINGS:
            raise ValueError(f"unknown setting {key!r}")
        out[key] = None if value is None else coerce(key, value)
    return out


def parse_request(raw) -> tuple[Optional[str], dict]:
    """A settings-request file's contents -> (controller MAC or None, changes)."""
    data = json.loads(raw)
    mac = None
    if isinstance(data, dict) and "controller" in data:
        mac, data = data["controller"], data.get("changes")
        if not isinstance(mac, str):
            raise ValueError("controller must be a MAC address")
        mac = mac.upper()
    return mac, validate(data, mac)


def current(config, mac: Optional[str] = None) -> dict:
    """Every setting's value, for one controller if ``mac`` is given."""
    return {key: config.setting(key, mac) for key in SETTINGS}


def rotate_sideways(side: str, stick: tuple[float, float]) -> tuple[float, float]:
    """A "left" / "right" Joy-Con's stick (x right, y up when upright) -> what
    it means with the Joy-Con held sideways."""
    x, y = stick
    if side == "right":  # turned clockwise: its up points right
        return y, -x
    return -y, x         # turned anticlockwise: its up points left


def radial_deadzone(x: float, y: float, deadzone: float) -> tuple[float, float]:
    """Scaled radial deadzone: inside `deadzone` (0..1 of full tilt) the stick
    reads centred; outside, the rest of the range is stretched back to 0..1
    so there's no jump at the edge and full tilt still reaches 1."""
    if deadzone <= 0.0:
        return x, y
    magnitude = (x * x + y * y) ** 0.5
    if magnitude <= deadzone:
        return 0.0, 0.0
    scale = min(1.0, (magnitude - deadzone) / (1.0 - deadzone)) / magnitude
    return x * scale, y * scale
