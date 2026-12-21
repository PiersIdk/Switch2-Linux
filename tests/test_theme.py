"""The settings app's colours. Run with: python -m pytest tests"""

import pytest

pytest.importorskip("PySide6")

from PySide6.QtGui import QColor, QPalette  # noqa: E402

from gui import theme  # noqa: E402
from gui.theme import Role  # noqa: E402


def _palette(colors, **changes):
    palette = QPalette()
    for role, color in {**colors, **{Role[k]: v for k, v in changes.items()}}.items():
        palette.setColor(role, QColor(color))
    return palette


@pytest.mark.parametrize("colors", [theme.DARK, theme.LIGHT])
def test_readable_palettes_are_left_alone(colors):
    palette = _palette(colors)
    assert theme.readable(palette) and theme.fixed(palette) is palette


def test_pale_text_on_a_light_background_becomes_dark():
    # What Qt makes of a KDE scheme with see-through backgrounds.
    palette = _palette(theme.LIGHT, WindowText="#cdd6f4", Text="#cdd6f4", ButtonText="#cdd6f4",
                       Button="#313244", Highlight="#fab387")
    assert not theme.readable(palette)
    new = theme.fixed(palette)
    assert theme.readable(new) and new.color(Role.Window) == QColor(theme.DARK[Role.Window])
    assert new.color(Role.Highlight) == QColor("#fab387")
    assert theme.contrast(new.color(Role.HighlightedText), new.color(Role.Highlight)) > 4.5


def test_dark_text_on_a_dark_background_becomes_light():
    new = theme.fixed(_palette(theme.DARK, WindowText="#111111", Text="#111111"))
    assert theme.readable(new) and new.color(Role.Window) == QColor(theme.LIGHT[Role.Window])
