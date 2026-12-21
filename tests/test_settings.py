"""Settings schema, deadzones, GL/GR direct assignment and live apply.

Run with: python -m pytest tests
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from ngc import settings as S
from ngc.back_buttons import BackButtons
from ngc.config import Config

ROOT = Path(__file__).resolve().parents[1]


def test_coerce_bools_and_ranges():
    assert S.coerce("pro2_mic", "off") is False
    assert S.coerce("pro2_mic", "ON") is True
    assert S.coerce("stick_deadzone_left", "12") == 12
    with pytest.raises(ValueError):
        S.coerce("stick_deadzone_left", 80)
    with pytest.raises(ValueError):
        S.coerce("pro2_mic", "maybe")
    with pytest.raises(ValueError):
        S.coerce("nope", 1)


def test_every_setting_is_a_config_field():
    fields = Config.__dataclass_fields__
    for key in S.SETTINGS:
        assert key in fields, key


def test_radial_deadzone():
    assert S.radial_deadzone(0.05, 0.05, 0.1) == (0.0, 0.0)
    x, y = S.radial_deadzone(1.0, 0.0, 0.2)
    assert (x, y) == (1.0, 0.0)
    x, _ = S.radial_deadzone(0.6, 0.0, 0.2)
    assert x == pytest.approx(0.5)
    assert S.radial_deadzone(0.3, -0.2, 0.0) == (0.3, -0.2)


class _Cfg(SimpleNamespace):
    def save(self):
        self.saved = True


def test_back_button_set_request():
    cfg = _Cfg(pro2_back_buttons={"GR": "B"})
    bb = BackButtons(cfg)
    bb.handle_request("set GL A")
    assert cfg.pro2_back_buttons == {"GR": "B", "GL": "A"}
    assert cfg.saved
    bb.handle_request("set GL NOTABUTTON")
    assert cfg.pro2_back_buttons["GL"] == "A"
    bb.handle_request("clear GR")
    assert cfg.pro2_back_buttons == {"GL": "A"}


def _cli(tmp_path, *args):
    env = {**os.environ, "XDG_CONFIG_HOME": str(tmp_path), "HOME": str(tmp_path)}
    return subprocess.run([sys.executable, "-m", "ngc", *args], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=30)


def test_cli_settings_offline(tmp_path):
    out = _cli(tmp_path, "settings", "set", "stick_deadzone_right", "15", "pro2_mic", "off")
    assert out.returncode == 0, out.stdout + out.stderr
    data = json.loads((tmp_path / "nso-gc" / "config.json").read_text())
    assert data["stick_deadzone_right"] == 15
    assert data["pro2_mic"] is False
    bad = _cli(tmp_path, "settings", "set", "stick_deadzone_right", "99")
    assert bad.returncode == 1
    shown = _cli(tmp_path, "settings")
    assert "stick_deadzone_right" in shown.stdout and "15" in shown.stdout


def test_cli_backbutton_offline(tmp_path):
    out = _cli(tmp_path, "backbutton", "set", "gl", "a")
    assert out.returncode == 0, out.stdout + out.stderr
    data = json.loads((tmp_path / "nso-gc" / "config.json").read_text())
    assert data["pro2_back_buttons"] == {"GL": "A"}
    assert _cli(tmp_path, "backbutton", "assign", "GL").returncode == 1  # needs the service


def test_bridge_apply_settings_live(monkeypatch):
    from ngc import bridge as B

    cfg = Config()
    monkeypatch.setattr(cfg, "save", lambda: None)
    closed = []

    class FakeWorker:
        def __init__(self, mac):
            self.entry = SimpleNamespace(mac=mac)
            self.controller = SimpleNamespace(stick_deadzones=(0.0, 0.0), extended=True,
                                              mic_callback=lambda *_: None)

        def is_connected(self):
            return True

    class FakePair:
        def set_options(self, **kw):
            self.options = kw

    bridge = B.Bridge.__new__(B.Bridge)
    bridge.config = cfg
    bridge.workers = [FakeWorker("AA"), FakeWorker("BB")]
    bridge._joycon_pairs = {"pair": FakePair()}
    bridge._joycon_pair_lock = __import__("threading").Lock()
    bridge.close_headset_mic = lambda mac: closed.append(mac)

    bridge.apply_settings(S.validate({"stick_deadzone_left": 10, "pro2_mic": False,
                                      "joycon_mouse": False}))
    for w in bridge.workers:
        assert w.controller.stick_deadzones == (0.10, 0.0)
        assert w.controller.mic_callback is None
    assert closed == ["AA", "BB"]
    assert bridge._joycon_pairs["pair"].options["mouse"] is False
