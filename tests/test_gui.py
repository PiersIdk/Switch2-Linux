"""The settings app against a real Bridge with Bluetooth faked.

Run with: QT_QPA_PLATFORM=offscreen python -m pytest tests/test_gui.py
"""

import json
import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from gui import backend as gui_backend, installer
from gui.window import MainWindow, PairDialog
from ngc import client, config
from test_first_run import NEW, FakeCtrl, running  # noqa: F401 (fixture)


@pytest.fixture
def app():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, monkeypatch):
    # Never touch the real service from a test.
    monkeypatch.setattr(gui_backend, "systemctl", lambda *a, **k: (True, "enabled"))
    monkeypatch.setattr(installer, "status", lambda: installer.Status("current", "/x", True))
    monkeypatch.setattr(installer, "steam_scanning", lambda: None)
    monkeypatch.setattr(gui_backend, "service_logs", lambda *a: "")
    backend = gui_backend.Backend()
    w = MainWindow(backend)
    w.show()
    yield w
    backend.close()
    w.close()


def _until(app, check, timeout=12.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if check():
            return True
        time.sleep(0.01)
    return False


def _row(page, key):
    return next(r for r in page.rows if r.key == key)


def test_pair_change_and_remove(running, app, window, monkeypatch):
    bridge, _thread, path = running
    monkeypatch.setattr(FakeCtrl, "extended", True)
    monkeypatch.setattr(bridge, "headset_mic_for", lambda mac: None)
    assert window.key() == "empty" and window.add.isEnabled()

    dialog = PairDialog(window.backend, window)
    assert _until(app, lambda: dialog.found == NEW)
    assert "connected" in dialog.title.text()
    dialog.accept()
    assert _until(app, lambda: not bridge.hub.pairing())

    assert window.key() == NEW  # the new controller is shown
    page = window.pages[NEW]
    ctrl = bridge.workers[0].controller

    row = _row(page, "stick_deadzone_left")
    assert not page.reset.isEnabled()
    row.slider.setValue(15)
    assert _until(app, lambda: ctrl.stick_deadzones == (0.15, 0.0))
    _row(page, "idle_sleep_s").combo.setCurrentIndex(0)
    assert _until(app, lambda: bridge.config.setting("idle_sleep_s", NEW) == 0)
    assert _until(app, lambda: page.reset.isEnabled() and len(page._changed) == 2)
    assert row.spin.value() == 15
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Cancel)
    page.reset.click()
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    assert row.spin.value() == 15  # cancelled
    page.reset.click()
    assert _until(app, lambda: ctrl.stick_deadzones == (0.0, 0.0) and row.spin.value() == 0)
    assert _until(app, lambda: not page.reset.isEnabled())
    assert bridge.config.setting("idle_sleep_s", NEW) == 300

    # The preview: raw stick from the service, deadzone from the slider.
    assert _until(app, lambda: ctrl.stick_monitor is not None)
    assert ctrl.stick_monitor is not None
    time.sleep(0.05)
    ctrl.stick_monitor((0.6, 0.0), (0.0, -1.0))
    dial = page.preview.dials["left"]
    assert _until(app, lambda: dial.position is not None)
    assert dial.position == pytest.approx((0.6, 0.0)) and dial.output == dial.position
    row.slider.setValue(20)
    assert dial.output == pytest.approx((0.5, 0.0)) and "60% → 50%" in page.preview.texts["left"].text()
    assert page.preview.texts["right"].text() == "Right: 100% → 100%"
    # Calibrating: sticks at rest a little off centre.
    page.preview.READY_S, page.preview.MEASURE_S = 0.2, 2.5
    page.preview.calibrate.click()
    assert not page.preview.calibrate.isEnabled()

    def resting() -> bool:
        if ctrl.stick_monitor is not None:
            ctrl.stick_monitor((0.03, 0.02), (0.0, -0.011))
        return page.preview.calibrate.isEnabled()

    assert _until(app, resting)
    assert "left stick 6%, right stick 4%" in page.preview.hint.text()
    assert _until(app, lambda: ctrl.stick_deadzones == (0.06, 0.04))
    window.list.setCurrentRow(1)  # another page: the service stops sending by itself
    assert _until(app, lambda: ctrl.stick_monitor is None)
    window.list.setCurrentRow(0)
    assert _until(app, lambda: ctrl.stick_monitor is not None)

    mic = _row(page, "pro2_mic")
    assert mic.isEnabled()
    mic.box.click()
    assert _until(app, lambda: bridge.config.setting("pro2_mic", NEW) is True)
    assert bridge.config.pro2_mic is False  # only this controller's

    gl = page.back_rows[0]
    gl.combo.setCurrentIndex(gl.combo.findData("ZR"))
    gl.combo.activated.emit(gl.combo.currentIndex())
    assert _until(app, lambda: bridge.back_buttons.assignments == {"GL": "ZR"})
    gl.press.click()
    assert _until(app, lambda: bridge.back_buttons.capturing == "GL")
    assert _until(app, lambda: "Press the button GL" in page.capture.text())

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    page._remove()
    assert _until(app, lambda: window.key() == "empty")
    assert not window.pages and not bridge.workers


def test_service_stopped_edits_config(app, monkeypatch, tmp_path, request):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config, "CONFIG_BACKUP", tmp_path / "config.json.bak")
    monkeypatch.setattr(config, "detect_adapter", lambda: None)
    monkeypatch.setattr(client.status, "STATE_PATH", tmp_path / "state.json")
    config.CONFIG_PATH.write_text(json.dumps(
        {"controllers": [{"mac": NEW, "player": 1, "name": "Joy-Con 2 (Right)"}]}))
    window = request.getfixturevalue("window")
    assert window.key() == NEW and not window.add.isEnabled()
    assert _until(app, lambda: window.banner_button.isVisible())
    page = window.pages[NEW]
    assert [r.key for r in page.rows][:3] == [
        "stick_deadzone_right", "joycon_single_sideways", "joycon_mouse"]
    _row(page, "joycon_mouse_speed").spin.setValue(150)
    assert _until(app, lambda: json.loads(config.CONFIG_PATH.read_text())["controllers"][0]
                  .get("settings") == {"joycon_mouse_speed": 150})
    window.list.setCurrentRow(1)  # All controllers
    assert not window.shared.mic_row.isEnabled()
    idle = _row(window.shared, "idle_sleep_s")
    idle.combo.setCurrentIndex(0)
    assert _until(app, lambda: json.loads(config.CONFIG_PATH.read_text())["idle_sleep_s"] == 0)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    assert _until(app, lambda: window.shared.reset.isEnabled())
    window.shared.reset.click()
    assert _until(app, lambda: json.loads(config.CONFIG_PATH.read_text())["idle_sleep_s"] == 300)
    assert json.loads(config.CONFIG_PATH.read_text())["controllers"][0]["settings"] == {
        "joycon_mouse_speed": 150}


def test_setup_button(app, monkeypatch, tmp_path, request):
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(client.status, "STATE_PATH", tmp_path / "state.json")
    window = request.getfixturevalue("window")
    now = {"status": installer.Status("missing"), "result": (False, "Setup failed: no network")}

    def install(progress):
        progress("Copying files…")
        if now["result"][0]:
            now["status"] = installer.Status("current", "/x", True)
        return now["result"]

    monkeypatch.setattr(installer, "status", lambda: now["status"])
    monkeypatch.setattr(installer, "install", install)
    window.backend._poll_service()
    assert _until(app, lambda: window.stack.currentWidget() is window.setup)
    assert window.banner.isHidden() and not window.add.isEnabled()
    window.setup.button.click()
    assert not window.setup.button.isEnabled()
    assert _until(app, lambda: window.setup.error.text() == "Setup failed: no network")
    assert _until(app, lambda: window.setup.button.isEnabled())
    now["result"] = (True, "Ready.")
    window.setup.button.click()
    assert _until(app, lambda: window.stack.currentWidget() is window.empty)
    now["status"] = installer.Status("update", "/x", True)
    window.backend._poll_service()
    assert _until(app, lambda: window.banner_button.text() == "Update")


def test_appearance(app, window, monkeypatch, tmp_path):
    from gui import appearance, prefs, theme
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    window_color = lambda: app.palette().color(theme.Role.Window)  # noqa: E731
    box = window.app_page.appearance
    keys = [window.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(window.list.count())]
    assert keys[-2:] == ["service", "app"]
    window.list.setCurrentRow(keys.index("app"))
    assert window.stack.currentWidget() is window.app_page
    monkeypatch.setattr(type(window), "needs_setup", property(lambda self: True))
    window._show_page(window.backend.now)   # still shown before setup
    assert window.stack.currentWidget() is window.app_page
    assert appearance.mode() == "system"   # nothing chosen yet
    for name, colors in (("dark", theme.DARK), ("light", theme.LIGHT)):
        box.setCurrentIndex(box.findData(name))
        box.activated.emit(box.currentIndex())
        assert window_color() == theme.QColor(colors[theme.Role.Window]) and prefs.get("appearance") == name
        assert window.palette().color(theme.Role.Window) == window_color()   # the open window too
    # Following the desktop, including when it changes while the app is open.
    monkeypatch.setattr(appearance, "system_dark", lambda: True)
    box.setCurrentIndex(box.findData("system"))
    box.activated.emit(box.currentIndex())
    assert theme.is_dark(app.palette())
    monkeypatch.setattr(appearance, "system_dark", lambda: False)
    window.theme._system_changed()
    assert not theme.is_dark(app.palette())
    # Kept for next time.
    prefs.put("appearance", "dark")
    assert appearance.Appearance(app).current()[0].color(theme.Role.Window) == theme.QColor(theme.DARK[theme.Role.Window])


def test_follows_kde_theme_changes(app, monkeypatch, tmp_path):
    from gui import appearance, theme
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path / "nso-gc")
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    scheme = "[Colors:%s]\nBackgroundNormal=%s\nForegroundNormal=%s\n"

    def save(back, text):   # replaced, as KDE does
        (tmp_path / "new").write_text("".join(scheme % (g, back, text)
                                              for g in ("Window", "View", "Button")))
        (tmp_path / "new").replace(tmp_path / "kdeglobals")

    save("239,240,241", "35,38,41")
    watcher = appearance.Appearance(app)
    watcher.apply()
    assert app.palette().color(theme.Role.Window) == theme.QColor(239, 240, 241)
    save("32,35,38", "252,252,252")
    assert _until(app, lambda: app.palette().color(theme.Role.Window) == theme.QColor(32, 35, 38))
