"""Keep the app readable whatever the desktop's colour scheme is.

Qt takes its colours from the desktop, but can end up with only some of them:
the bundled Qt can't read KDE schemes with see-through backgrounds, for
example, and pairs their pale text with its own light background. Those schemes are read here
instead, and the window is see-through if KWin's Better Blur effect is set to
blur it (without blur, text would be hard to read over other windows).
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import NamedTuple, Optional

from PySide6.QtGui import QColor, QPalette

APP_ID = "switch2-controllers"   # the window class KWin sees

Role, Group = QPalette.ColorRole, QPalette.ColorGroup

MIN_CONTRAST = 3.0
PAIRS = ((Role.WindowText, Role.Window), (Role.Text, Role.Base), (Role.ButtonText, Role.Button),
         (Role.WindowText, Role.Base))

DARK = {
    Role.Window: "#26282c", Role.Base: "#1e2023", Role.AlternateBase: "#2c2f34",
    Role.Button: "#3a3d43", Role.WindowText: "#eceef1", Role.Text: "#eceef1",
    Role.ButtonText: "#eceef1", Role.BrightText: "#ffffff", Role.PlaceholderText: "#a0a5ad",
    Role.Light: "#565a62", Role.Midlight: "#45484f", Role.Mid: "#53575f", Role.Dark: "#17181a",
    Role.Shadow: "#0c0d0e", Role.ToolTipBase: "#33363b", Role.ToolTipText: "#eceef1",
    Role.Link: "#7ab0ff",
}
LIGHT = {
    Role.Window: "#efefef", Role.Base: "#ffffff", Role.AlternateBase: "#f6f6f6",
    Role.Button: "#efefef", Role.WindowText: "#1b1c1e", Role.Text: "#1b1c1e",
    Role.ButtonText: "#1b1c1e", Role.BrightText: "#ffffff", Role.PlaceholderText: "#63676e",
    Role.Light: "#ffffff", Role.Midlight: "#cacaca", Role.Mid: "#b0b0b0", Role.Dark: "#9f9f9f",
    Role.Shadow: "#767676", Role.ToolTipBase: "#ffffff", Role.ToolTipText: "#1b1c1e",
    Role.Link: "#1a5fb4",
}


def _luminance(color: QColor) -> float:
    def channel(v: float) -> float:
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    return (0.2126 * channel(color.redF()) + 0.7152 * channel(color.greenF())
            + 0.0722 * channel(color.blueF()))


def contrast(a: QColor, b: QColor) -> float:
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def readable(palette: QPalette) -> bool:
    return all(contrast(palette.color(Group.Active, text), palette.color(Group.Active, back))
               >= MIN_CONTRAST and palette.color(Group.Active, back).alpha() == 255
               for text, back in PAIRS)


def fixed(palette: QPalette) -> QPalette:
    """The palette as it is if it's readable, else a dark or light one of our
    own (whichever the desktop's text colour is meant for) with its accent."""
    if readable(palette):
        return palette
    dark = _luminance(palette.color(Group.Active, Role.WindowText)) > 0.35
    new = QPalette(palette)
    for role, color in (DARK if dark else LIGHT).items():
        new.setColor(role, QColor(color))
    faded = QColor("#74787f" if dark else "#9a9da2")
    for role in (Role.WindowText, Role.Text, Role.ButtonText):
        new.setColor(Group.Disabled, role, faded)
    accent = palette.color(Group.Active, Role.Highlight)
    accent.setAlpha(255)
    new.setColor(Role.Highlight, accent)
    new.setColor(Role.HighlightedText, max((QColor("#ffffff"), QColor("#1b1c1e")),
                                           key=lambda c: contrast(c, accent)))
    return new


class Glass(NamedTuple):
    """See-through colours for the main window and the cards on it."""
    window: QColor
    card: QColor


def _read(path: Path) -> dict[str, dict[str, str]]:
    """A KDE config file as {group: {key: value}}."""
    groups: dict[str, dict[str, str]] = {}
    group: dict[str, str] = {}
    try:
        lines = path.read_text(errors="replace").splitlines()
    except OSError:
        return groups
    for line in lines:
        if line.startswith("["):
            group = groups.setdefault(line.strip()[1:-1], {})
        elif "=" in line:
            key, value = line.split("=", 1)
            group[key.strip()] = value.strip()
    return groups


def _color(text: Optional[str]) -> Optional[QColor]:
    try:
        parts = [int(p) for p in (text or "").split(",")]
    except ValueError:
        return None
    color = QColor(*parts) if len(parts) in (3, 4) else QColor()
    return color if color.isValid() else None


def _opaque(color: QColor) -> QColor:
    return QColor(color.red(), color.green(), color.blue())


def _mix(a: QColor, b: QColor, amount: float) -> QColor:
    return QColor(*(round(x + (y - x) * amount)
                    for x, y in zip(a.getRgb()[:3], b.getRgb()[:3])))


def blurred(kwin: dict[str, dict[str, str]]) -> bool:
    """Whether Better Blur is on and set to blur this app's window."""
    if kwin.get("Plugins", {}).get("better_blur_dxEnabled") != "true":
        return False
    effect = kwin.get("Effect-better-blur-dx", {})
    listed = False
    for name in effect.get("WindowClasses", "").replace("\\n", "\n").splitlines():
        name = name.strip()
        if len(name) > 2 and name[0] == name[-1] == "/":
            try:
                listed |= re.search(name[1:-1].replace("\\\\", "\\"), APP_ID) is not None
            except re.error:
                pass
        else:
            listed |= name == APP_ID
    if listed:
        return effect.get("BlurMatching", "true") == "true"
    return effect.get("BlurNonMatching", "false") == "true"


def kde_glass(palette: QPalette, config: Path) -> Optional[tuple[QPalette, Optional[Glass]]]:
    """The colours of a KDE scheme with see-through backgrounds, or None if it
    isn't one. The palette is solid, as menus and dialogs use it too."""
    scheme = _read(config / "kdeglobals")

    def get(group: str, key: str) -> Optional[QColor]:
        return _color(scheme.get(f"Colors:{group}", {}).get(key))

    window, view = get("Window", "BackgroundNormal"), get("View", "BackgroundNormal")
    text, button = get("Window", "ForegroundNormal"), get("Button", "BackgroundNormal")
    if not (window and view and text and button) or window.alpha() == 255:
        return None
    solid, base = _opaque(window), _opaque(view)
    button = _opaque(button)
    muted = get("Window", "ForegroundInactive") or _mix(solid, text, 0.65)
    accent = get("Selection", "BackgroundNormal") or palette.color(Group.Active, Role.Highlight)
    new = QPalette(palette)
    for role, color in {
        Role.Window: solid, Role.Base: base, Role.AlternateBase: _mix(base, text, 0.06),
        Role.Button: button, Role.WindowText: text,
        Role.Text: get("View", "ForegroundNormal") or text,
        Role.ButtonText: get("Button", "ForegroundNormal") or text,
        Role.PlaceholderText: muted, Role.Highlight: _opaque(accent),
        Role.HighlightedText: get("Selection", "ForegroundNormal") or solid,
        Role.ToolTipBase: _opaque(get("Tooltip", "BackgroundNormal") or base),
        Role.ToolTipText: get("Tooltip", "ForegroundNormal") or text,
        Role.Link: get("Window", "ForegroundLink") or accent,
        Role.Light: _mix(button, text, 0.2), Role.Midlight: _mix(solid, text, 0.16),
        Role.Mid: _mix(solid, text, 0.25), Role.Dark: _mix(solid, QColor("black"), 0.35),
        Role.Shadow: _mix(solid, QColor("black"), 0.6),
    }.items():
        new.setColor(role, color)
    for role in (Role.WindowText, Role.Text, Role.ButtonText):
        new.setColor(Group.Disabled, role, _mix(solid, text, 0.45))
    if not readable(new):
        return None
    return new, Glass(window, view) if blurred(_read(config / "kwinrc")) else None


def pick(palette: QPalette) -> tuple[QPalette, Optional[Glass]]:
    """The app's colours, and its see-through ones if it should use them."""
    if "KDE" in os.environ.get("XDG_CURRENT_DESKTOP", "").split(":"):
        config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        found = kde_glass(palette, config)
        if found:
            return found
    return fixed(palette), None
