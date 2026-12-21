"""Keep the app readable whatever the desktop's colour scheme is.

Qt takes its colours from the desktop, but can end up with only some of them:
the bundled Qt can't read KDE schemes with see-through backgrounds, for
example, and pairs their pale text with its own light background.
"""

from __future__ import annotations

from PySide6.QtGui import QColor, QPalette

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
