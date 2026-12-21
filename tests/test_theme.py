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


KDE = """[Colors:Button]
BackgroundNormal=49, 50, 68
ForegroundNormal=205, 214, 244
[Colors:View]
BackgroundNormal=30,30,46,70
[Colors:Window]
BackgroundNormal=24,24,37,%s
ForegroundNormal=205, 214, 244
"""
KWIN = """[Effect-better-blur-dx]
BlurMatching=true
BlurNonMatching=false
WindowClasses=kitty\\n/^org[.]kde[.](?!x$).+$/%s
[Plugins]
better_blur_dxEnabled=%s
[Tiling][a][]
padding=4
"""


@pytest.mark.parametrize("listed, on, glass", [
    ("\\nswitch2-controllers", "true", True), ("\\n/^switch2-/", "true", True),
    ("", "true", False), ("\\n/(/", "true", False), ("\\nswitch2-controllers", "false", False)])
def test_see_through_kde_scheme(tmp_path, listed, on, glass):
    (tmp_path / "kdeglobals").write_text(KDE % 115)
    (tmp_path / "kwinrc").write_text(KWIN % (listed, on))
    palette, colors = theme.kde_glass(QPalette(), tmp_path)
    assert theme.readable(palette) and palette.color(Role.Window) == QColor(24, 24, 37)
    assert (colors is not None) == glass
    if colors:
        assert colors == (QColor(24, 24, 37, 115), QColor(30, 30, 46, 70))


def test_solid_or_missing_kde_scheme_is_left_to_qt(tmp_path):
    assert theme.kde_glass(QPalette(), tmp_path) is None
    (tmp_path / "kdeglobals").write_text(KDE % 255)
    assert theme.kde_glass(QPalette(), tmp_path) is None
