"""User-facing settings: one schema shared by the bridge, the CLI and GUIs.

Every setting here is a field on Config. A GUI or `ngc settings set` changes
them through a request file (SETTINGS_REQUEST_PATH, a JSON object of
key -> value) that the running bridge picks up, validates, saves and applies
straight away, so the bridge stays the only writer of config.json while it
runs. The current values are published in state.json under "settings". With
no bridge running, the CLI writes config.json directly.
"""

from __future__ import annotations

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


SETTINGS: dict[str, Setting] = {s.key: s for s in (
    Setting("stick_deadzone_left", int, "Left stick deadzone (%)",
            "Stick movement below this share of full tilt is ignored. 0 = off.", 0, 50),
    Setting("stick_deadzone_right", int, "Right stick deadzone (%)",
            "Stick movement below this share of full tilt is ignored. 0 = off.", 0, 50),
    Setting("pro2_headphones", bool, "Pro Controller 2 headphones",
            "Show the Pro Controller 2's headphone jack as an audio output."),
    Setting("pro2_mic", bool, "Pro Controller 2 headset mic",
            "Show a headset mic plugged into the Pro Controller 2 as an audio input."),
    Setting("joycon_mouse", bool, "Joy-Con mouse mode",
            "A Joy-Con 2 resting on a surface becomes a mouse."),
    Setting("joycon_mouse_lift_off", int, "Joy-Con mouse lift-off distance",
            "Optical reading below which a Joy-Con counts as on a surface "
            "(~150 on a desk, ~3000 held up). Raise to keep mouse mode while lifted.",
            100, 3000),
    Setting("joycon_single_sideways", bool, "Lone Joy-Con held sideways",
            "A single Joy-Con with no partner connected becomes a sideways controller."),
    Setting("enable_rumble", bool, "Rumble",
            "Let games rumble the controllers (applies when a controller next connects)."),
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
    except (TypeError, ValueError):
        raise ValueError(f"{key} must be a number") from None
    if setting.minimum is not None and number < setting.minimum:
        raise ValueError(f"{key} must be at least {setting.minimum:g}")
    if setting.maximum is not None and number > setting.maximum:
        raise ValueError(f"{key} must be at most {setting.maximum:g}")
    return number


def validate(changes: dict) -> dict:
    """Coerce every key of a change set; raises ValueError on the first bad one."""
    if not isinstance(changes, dict):
        raise ValueError("settings request must be a JSON object")
    return {key: coerce(key, value) for key, value in changes.items()}


def current(config) -> dict:
    return {key: getattr(config, key) for key in SETTINGS}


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
