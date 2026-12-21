"""The stick preview, and working out a deadzone from a stick at rest. Run with: python -m pytest tests"""

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QObject, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from gui.sticks import StickPreview, rest_deadzone  # noqa: E402


def test_just_above_the_highest_resting_position():
    assert rest_deadzone([(0.03, 0.0), (0.04, 0.0)] * 50) == 6
    assert rest_deadzone([(0.0, -0.031)] * 50) == 6
    assert rest_deadzone([(0.0, 0.0)] * 50) == 2


@pytest.mark.parametrize("samples, problem", [
    ([(0.0, 0.0)] * 10, "Not enough"),
    ([(0.02, 0.0)] * 99 + [(0.5, 0.0)], "moved"),
    ([(0.3, 0.0)] * 50, "resting 30%")])
def test_not_at_rest(samples, problem):
    with pytest.raises(ValueError, match=problem):
        rest_deadzone(samples)


class _Listener(QObject):
    moved = Signal(str, object, object)
    pulled = Signal(str, int, int)


def test_dials_stay_put_as_the_numbers_get_longer():
    app = QApplication.instance() or QApplication([])
    normal = app.font()
    font = app.font()
    font.setPointSize(16)  # wide enough for the text to be wider than a dial
    app.setFont(font)
    try:
        listener = _Listener()
        preview = StickPreview(listener, "M", {"left": lambda: 0, "right": lambda: 0}, None)
        preview.resize(700, 400)
        preview.show()
        places = []
        for x in (0.0, 1.0):
            listener.moved.emit("M", (x, 0.0), (x, 0.0))
            for _ in range(5):
                app.processEvents()
            places.append([dial.x() for dial in preview.dials.values()])
            for text in preview.texts.values():
                assert text.fontMetrics().horizontalAdvance(text.text()) <= text.width()
        assert places[0] == places[1]
        preview.close()
    finally:
        app.setFont(normal)


def test_trigger_bars():
    app = QApplication.instance() or QApplication([])  # noqa: F841 (kept alive)
    listener, sticks = _Listener(), {"left": lambda: 0, "right": lambda: 0}
    assert not StickPreview(listener, "M", sticks, None).bars
    preview = StickPreview(listener, "M", sticks, None, triggers=True)
    preview.set_connected(True)
    listener.pulled.emit("other", 9, 9)
    assert preview.bars["left"].value is None and preview.bar_texts["left"].text() == "L"
    listener.pulled.emit("M", 128, 255)
    assert [t.text() for t in preview.bar_texts.values()] == ["L: 50%", "R: 100%"]
    preview.grab()
    preview.set_connected(False)
    assert preview.bars["right"].value is None
