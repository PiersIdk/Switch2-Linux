"""Working out a deadzone from a stick at rest. Run with: python -m pytest tests"""

import pytest

pytest.importorskip("PySide6")

from gui.sticks import rest_deadzone  # noqa: E402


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
