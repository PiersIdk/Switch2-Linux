"""A left and a right Joy-Con as one page in the settings app, against a fake
service. Run with: QT_QPA_PLATFORM=offscreen python -m pytest tests"""

import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QMessageBox  # noqa: E402

from gui.backend import Controller, paired  # noqa: E402
from ngc import client, settings as S  # noqa: E402
from ngc.config import Config  # noqa: E402
from test_gui import _row, _until, app, window  # noqa: E402,F401 (fixtures)

PRO, L, R = "AA:AA:AA:AA:AA:01", "AA:AA:AA:AA:AA:02", "AA:AA:AA:AA:AA:03"
PAIR = f"{L}+{R}"


@pytest.fixture
def service(monkeypatch):
    """state.json's contents, plus what the app asked for."""
    state = {"joycons_split": False, "joycons_connected": 2, "settings": S.current(Config()),
             "controllers": [
                 {"mac": mac, "player": player, "name": name, "connected": True, "battery_pct": pct,
                  "settings": S.current(Config()), "own_settings": []}
                 for mac, player, name, pct in ((PRO, 1, "Pro Controller 2", 55),
                                                (L, 2, "Joy-Con 2 (Left)", 42),
                                                (R, 2, "Joy-Con 2 (Right)", 60))]}
    asked = []

    def change(changes, mac=None):
        asked.append((mac, changes))
        for c in state["controllers"]:
            if c["mac"] == mac:
                c["settings"] = {**c["settings"], **changes}
        return True, "Saved."

    def request(path, payload, *a, **k):
        asked.append((path.name, payload))
        return True

    monkeypatch.setattr(client, "live_state", lambda: state)
    monkeypatch.setattr(client, "change_settings", change)
    monkeypatch.setattr(client, "send_request", request)
    monkeypatch.setattr(client, "remove_controller", lambda mac: asked.append(("remove", mac)) or (True, ""))
    return state, asked


def _keys(window):
    return [k for k, _ in window._items]


def test_pair_page(service, app, window, monkeypatch):
    state, asked = service
    assert _until(app, lambda: _keys(window) == [PRO, PAIR, "shared", "service", "app"])
    assert "Joy-Con 2 (Pair)\nConnected · L 42% · R 60%" in dict(window._items)[PAIR]
    window.list.setCurrentRow(1)
    page = window.pages[PAIR]

    # Each stick belongs to its own half; other settings go to both.
    _row(page, "stick_deadzone_right").spin.setValue(7)
    assert _until(app, lambda: (R, {"stick_deadzone_right": 7}) in asked)
    assert not any(mac == L for mac, _ in asked)
    _row(page, "joycon_mouse_speed").spin.setValue(150)
    assert _until(app, lambda: asked[-2:] == [(L, {"joycon_mouse_speed": 150}),
                                              (R, {"joycon_mouse_speed": 150})])
    page.preview._moved(L, (0.5, 0.0), (0.0, 0.0))
    page.preview._moved(R, (0.0, 0.0), (0.0, 1.0))
    assert page.preview.dials["left"].position == (0.5, 0.0)
    assert page.preview.dials["right"].position == (0.0, 1.0)

    # Split: two pages, staying on the Joy-Cons; then back.
    assert page.pair_button.text() == "Split" and page.pair_button.isEnabled()
    page.pair_button.click()
    assert _until(app, lambda: ("joycon-request", "split") in asked)
    assert not page.pair_button.isEnabled()
    state["joycons_split"] = True
    assert _until(app, lambda: _keys(window) == [PRO, L, R, "shared", "service", "app"])
    assert window.key() == L
    window.list.setCurrentRow(2)
    page = window.pages[R]
    assert [r.key for r in page.rows][0] == "stick_deadzone_right"
    assert _row(page, "stick_deadzone_right").value() == 7
    # Held sideways unless it's in vertical mode, and the preview turns with it.
    vertical = _row(page, "joycon_single_sideways")
    assert not vertical.box.isChecked()
    page.preview._moved(R, (0.0, 0.0), (0.0, 1.0))
    assert page.preview.dials["right"].position == (1.0, 0.0)
    vertical.box.click()
    assert _until(app, lambda: asked[-1] == (R, {"joycon_single_sideways": False}))
    assert _until(app, lambda: not page.preview.sideways)
    page.preview._moved(R, (0.0, 0.0), (0.0, 1.0))
    assert page.preview.dials["right"].position == (0.0, 1.0) and vertical.box.isChecked()
    assert page.pair_button.text() == "Join" and page.pair_button.isEnabled()
    page.pair_button.click()
    assert _until(app, lambda: ("joycon-request", "join") in asked)
    state["joycons_split"] = False
    assert _until(app, lambda: window.key() == PAIR)

    # Splitting from elsewhere doesn't change the page being looked at.
    window.list.setCurrentRow(3)
    state["joycons_split"] = True
    assert _until(app, lambda: len(_keys(window)) == 6)
    assert window.key() == "service"
    state["joycons_split"] = False
    assert _until(app, lambda: len(_keys(window)) == 5)

    # One half off: still one page, but it can't be split or calibrated.
    window.list.setCurrentRow(1)
    page = window.pages[PAIR]
    state["controllers"][2]["connected"], state["joycons_connected"] = False, 1
    assert _until(app, lambda: "Only left on 42%" in page.subtitle.text())
    assert not page.pair_button.isEnabled() and not page.preview.calibrate.isEnabled()
    assert "both Joy-Cons" in page.preview.hint.text()

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    page._remove()
    assert _until(app, lambda: asked[-2:] == [("remove", L), ("remove", R)])


def test_connected_controllers_come_first_by_player(service, app, window):
    state, _ = service
    pro, left, right = state["controllers"]
    pro["connected"], left["player"], right["player"] = False, 1, 1
    assert _until(app, lambda: _keys(window) == [PAIR, PRO, "shared", "service", "app"])
    pro["connected"], pro["player"] = True, 2
    window.list.setCurrentRow(1)
    assert _until(app, lambda: "Player 2" in window.pages[PRO].subtitle.text())
    assert _keys(window)[0] == PAIR
    # The order changes under the page being looked at, which stays open.
    pro["player"], left["player"], right["player"] = 1, 2, 2
    assert _until(app, lambda: _keys(window) == [PRO, PAIR, "shared", "service", "app"])
    assert window.key() == PRO
    # Off ones keep the order they were added in, whatever player they were.
    for c in (pro, left, right):
        c["connected"] = False
    pro["player"] = 4
    assert _until(app, lambda: "Off" in dict(window._items)[PRO] and "Off" in dict(window._items)[PAIR])
    assert _keys(window)[:2] == [PRO, PAIR]


def test_opens_on_player_1(service, app, monkeypatch, request):
    state, _ = service
    state["controllers"][0]["connected"] = False
    window = request.getfixturevalue("window")
    assert _until(app, lambda: window.key() == PAIR)


def test_different_values_are_pointed_out(service, app, window):
    state, _ = service
    state["controllers"][2]["settings"]["joycon_mouse"] = False
    assert _until(app, lambda: PAIR in _keys(window))
    window.list.setCurrentRow(1)
    row = _row(window.pages[PAIR], "joycon_mouse")
    assert _until(app, lambda: "set differently" in row.help.text())
    row.box.click()
    assert _until(app, lambda: "set differently" not in row.help.text())


def test_only_one_left_and_one_right_are_paired():
    def joycon(mac, side):
        return Controller(mac, f"Joy-Con 2 ({side})", 1)

    left, right = joycon("a", "Left"), joycon("b", "Right")
    assert [c.mac for c in paired([right, left])] == ["a+b"]
    assert paired([left]) == [left]
    three = [left, right, joycon("c", "Left")]
    assert paired(three) == three
