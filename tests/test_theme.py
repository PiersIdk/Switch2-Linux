"""The settings app's colours. Run with: python -m pytest tests"""

from pathlib import Path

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
    palette, colors = theme.kde_colors(QPalette(), tmp_path)
    assert theme.readable(palette) and palette.color(Role.Window) == QColor(24, 24, 37)
    assert (colors is not None) == glass
    if colors:
        assert colors == (QColor(24, 24, 37, 115), QColor(30, 30, 46, 70))


def test_missing_kde_scheme_is_left_to_qt(tmp_path):
    assert theme.kde_colors(QPalette(), tmp_path) is None
    (tmp_path / "kdeglobals").write_text("[General]\nColorScheme=BreezeLight\n")
    assert theme.kde_colors(QPalette(), tmp_path) is None


@pytest.mark.parametrize("name, dark", [("BreezeLight", False), ("BreezeDark", True),
                                        ("BreezeClassic", False)])
def test_solid_kde_schemes(tmp_path, name, dark):
    # Qt can't read these either, and shows its own grey instead.
    scheme = Path(f"/usr/share/color-schemes/{name}.colors")
    if not scheme.exists():
        pytest.skip("KDE's colour schemes aren't installed")
    (tmp_path / "kdeglobals").write_text(scheme.read_text())
    (tmp_path / "kwinrc").write_text(KWIN % ("\nswitch2-controllers", "true"))
    palette, colors = theme.kde_colors(QPalette(), tmp_path)
    scheme_colors = theme._read(scheme)
    assert colors is None and theme.readable(palette) and theme.is_dark(palette) == dark
    assert palette.color(Role.Window) == theme._color(scheme_colors["Colors:Window"]["BackgroundNormal"])
    assert palette.color(Role.Highlight) == theme._color(
        scheme_colors["Colors:Selection"]["BackgroundNormal"])


def test_solid_catppuccin_scheme(tmp_path):
    (tmp_path / "kdeglobals").write_text(KDE % 255)
    (tmp_path / "kwinrc").write_text(KWIN % ("\nswitch2-controllers", "true"))
    palette, colors = theme.kde_colors(QPalette(), tmp_path)
    assert colors is None and palette.color(Role.Window) == QColor(24, 24, 37)


def _kde(monkeypatch, tmp_path, glass=True):
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    (tmp_path / "kdeglobals").write_text(KDE % 115)
    (tmp_path / "kwinrc").write_text(KWIN % ("\\nswitch2-controllers", "true" if glass else "false"))


@pytest.mark.parametrize("mode, dark", [("light", False), ("dark", True)])
def test_light_and_dark_ignore_the_desktop(monkeypatch, tmp_path, mode, dark):
    _kde(monkeypatch, tmp_path)
    for desktop in (theme.LIGHT, theme.DARK):
        palette, glass = theme.pick(_palette(desktop, Highlight="#fab387"), mode, not dark)
        expected = theme.DARK if dark else theme.LIGHT
        assert glass is None and palette.color(Role.Window) == QColor(expected[Role.Window])
        assert theme.readable(palette) and theme.is_dark(palette) == dark
        assert palette.color(Role.Highlight) == QColor("#fab387")   # the desktop's accent
    (tmp_path / "kdeglobals").write_text(KDE % 115 + "[Colors:Selection]\nBackgroundNormal=166,227,161\n")
    palette, _ = theme.pick(_palette(theme.LIGHT), mode)
    assert palette.color(Role.Highlight) == QColor(166, 227, 161)   # KDE's, which Qt didn't get


def test_system_keeps_a_see_through_kde_scheme(monkeypatch, tmp_path):
    _kde(monkeypatch, tmp_path)
    palette, glass = theme.pick(_palette(theme.LIGHT), "system", False)
    assert glass is not None and palette.color(Role.Window) == QColor(24, 24, 37)


@pytest.mark.parametrize("desktop, system_dark, dark", [
    (theme.LIGHT, True, True), (theme.LIGHT, False, False), (theme.LIGHT, None, False),
    (theme.DARK, False, False), (theme.DARK, True, True), (theme.DARK, None, True)])
def test_system_follows_the_desktops_dark_setting(monkeypatch, desktop, system_dark, dark):
    # Such as GNOME in dark mode, where Qt is given light colours.
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "GNOME")
    palette, glass = theme.pick(_palette(desktop), "system", system_dark)
    assert glass is None and theme.readable(palette) and theme.is_dark(palette) == dark
