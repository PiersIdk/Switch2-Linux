"""Settings schema, deadzones, GL/GR direct assignment and live apply.

Run with: python -m pytest tests
"""

import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from evdev import ecodes

from ngc import bridge as B, joycon, mouse, protocol as P, settings as S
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
    out = _cli(tmp_path, "settings", "set", "stick_deadzone_right", "15",
               "pro2_headphones", "off")
    assert out.returncode == 0, out.stdout + out.stderr
    data = json.loads((tmp_path / "nso-gc" / "config.json").read_text())
    assert data["stick_deadzone_right"] == 15
    assert data["pro2_headphones"] is False
    assert _cli(tmp_path, "settings", "set", "pro2_mic", "off").returncode == 1  # needs the controller on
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


PRO, LEFT_JC, RIGHT_JC = "AA:AA:AA:AA:AA:AA", "BB:BB:BB:BB:BB:BB", "CC:CC:CC:CC:CC:CC"


def test_cli_per_controller_offline(tmp_path):
    path = tmp_path / "nso-gc" / "config.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"controllers": [{"mac": PRO, "player": 1}]}))
    assert _cli(tmp_path, "settings", "--mac", PRO.lower(), "set",
                "stick_deadzone_left", "12").returncode == 0
    assert json.loads(path.read_text())["controllers"][0]["settings"] == {"stick_deadzone_left": 12}
    assert _cli(tmp_path, "settings", "get", "stick_deadzone_left").stdout.strip() == "0"
    assert _cli(tmp_path, "settings", "--mac", PRO, "get", "stick_deadzone_left").stdout.strip() == "12"
    assert _cli(tmp_path, "settings", "--mac", PRO, "set",
                "stick_deadzone_left", "default").returncode == 0
    assert json.loads(path.read_text())["controllers"][0]["settings"] == {}
    assert _cli(tmp_path, "settings", "--mac", LEFT_JC, "set", "idle_sleep_s", "5").returncode == 1


def test_validate_and_parse_request():
    assert S.parse_request('{"joycon_mouse_speed": 150}') == (None, {"joycon_mouse_speed": 150})
    assert S.parse_request(json.dumps({"controller": PRO.lower(), "changes": {"pro2_mic": None}})) \
        == (PRO, {"pro2_mic": None})
    for bad in ('{"idle_sleep_s": 1e999}', "[]", "nonsense", b"\xff\xfe\xfa"):
        with pytest.raises(ValueError):
            S.parse_request(bad)


class FakeCtrl:
    has_headphone_out = extended = True
    is_connected = True
    battery_mv = 0
    name = "fake"

    def __init__(self, mac, product_id=P.PRO_CONTROLLER2_PID, during_connect=None):
        self.mac, self.product_id = mac, product_id
        self.att = SimpleNamespace(mtu=512)
        self.mic_callback = None
        self.stick_deadzones = (0.0, 0.0)
        self.rumble = []
        self.enabled = 0
        self._during_connect = during_connect

    def initialize(self, player):
        pass

    def enable_headphones(self):
        self.enabled += 1
        if self._during_connect:
            self._during_connect()

    def write_audio_packet(self, packet):
        pass

    def set_extended(self, on):
        self.extended = on

    def set_rumble(self, strong, weak):
        self.rumble.append((strong, weak))

    def close(self):
        pass


class FakeAudio:
    def __init__(self, *_):
        self.closed = False

    def feed(self, *_):
        assert not self.closed

    def attach(self, send):
        pass

    def detach(self):
        pass

    def close(self):
        self.closed = True


@pytest.fixture
def bridge(monkeypatch):
    from ngc import headphones, headset_mic

    monkeypatch.setattr(Config, "save", lambda self: None)
    for mod, names in ((headset_mic, ("VirtualMic", "HeadsetMic")),
                       (headphones, ("VirtualSpeaker", "HeadphoneStream"))):
        for name in names:
            monkeypatch.setattr(mod, name, FakeAudio)
    cfg = Config(controllers=[{"mac": m, "player": i + 1, "bonded": True}
                              for i, m in enumerate((PRO, LEFT_JC, RIGHT_JC))],
                 adapter_mac="00:00:00:00:00:00")
    b = B.Bridge(cfg)
    monkeypatch.setattr(b, "_publish_state", lambda: None)
    b.workers = [B._Worker(e, cfg, b._stop, b.hub) for e in cfg.entries()]
    for w in b.workers:
        monkeypatch.setattr(w, "_ensure_gamepad", lambda ctrl: None)
    return b


def test_mic_only_changes_while_connected(bridge):
    with pytest.raises(ValueError, match="connected"):
        bridge.apply_settings({"pro2_mic": True}, PRO)
    assert bridge.config.setting("pro2_mic", PRO) is False
    worker = bridge.workers[0]
    ctrl = FakeCtrl(PRO)
    assert worker.activate(ctrl)
    assert ctrl.mic_callback is None and ctrl.enabled == 1  # not enabled twice
    with pytest.raises(ValueError):
        bridge.apply_settings({"pro2_mic": True}, LEFT_JC)
    bridge.apply_settings({"pro2_mic": True}, PRO)
    assert ctrl.mic_callback and ctrl.extended and PRO in bridge._headset_mics
    bridge.apply_settings({"pro2_mic": None}, PRO)
    assert ctrl.mic_callback is None and not ctrl.extended and not bridge._headset_mics


@pytest.mark.parametrize("saved, shared, own", [
    ({"pro2_mic": True}, False, True),                         # before 0.1.2
    ({"pro2_mic": True, "settings_version": 1}, True, True),   # chosen since
])
def test_old_mic_default_is_dropped_once(monkeypatch, tmp_path, saved, shared, own):
    from ngc import config as C
    for name, file in (("CONFIG_DIR", ""), ("CONFIG_PATH", "c.json"), ("CONFIG_BACKUP", "c.bak")):
        monkeypatch.setattr(C, name, tmp_path / file)
    controllers = [{"mac": PRO, "settings": {"pro2_mic": True}}, {"mac": LEFT_JC}]
    C.CONFIG_PATH.write_text(json.dumps({**saved, "controllers": controllers, "adapter_mac": "x"}))
    cfg = C.Config.load()
    assert (cfg.setting("pro2_mic", LEFT_JC), cfg.setting("pro2_mic", PRO)) == (shared, own)
    cfg.pro2_mic = True
    cfg.save()
    assert C.Config.load().pro2_mic is True


def test_headphones_toggle_live(bridge):
    ctrl = FakeCtrl(PRO)
    assert bridge.workers[0].activate(ctrl)
    bridge.apply_settings({"pro2_mic": True, "pro2_headphones": False})
    assert not bridge._headphones and bridge._headset_mics
    bridge.apply_settings({"pro2_headphones": True})
    assert PRO in bridge._headphones and ctrl.enabled == 2


def test_change_while_connecting_is_picked_up(bridge):
    other = FakeCtrl(RIGHT_JC)  # a second Pro 2, already on
    assert bridge.workers[2].activate(other)
    ctrl = FakeCtrl(PRO, during_connect=lambda: bridge.apply_settings(
        {"pro2_mic": False, "stick_deadzone_left": 20}))
    assert bridge.workers[0].activate(ctrl)
    assert ctrl.mic_callback is None and other.mic_callback is None
    assert ctrl.stick_deadzones == (0.2, 0.0)
    assert not bridge._headset_mics


def test_late_mic_report_after_close_is_ignored():
    from ngc.headset_mic import HeadsetMic

    try:
        mic = HeadsetMic(SimpleNamespace(write=lambda pcm: None))
    except OSError:
        pytest.skip("libopus not installed")
    mic.close()
    for kind in (0x0F, 0x07):
        mic.feed(bytes(13) + bytes([kind, 50]) + bytes(97))


def test_per_controller_deadzone_and_rumble(bridge):
    pro, left = FakeCtrl(PRO), FakeCtrl(LEFT_JC)
    assert bridge.workers[0].activate(pro) and bridge.workers[1].activate(left)
    bridge.apply_settings({"stick_deadzone_left": 5})
    bridge.apply_settings({"stick_deadzone_left": 20, "enable_rumble": False}, PRO)
    assert pro.stick_deadzones == (0.20, 0.0) and left.stick_deadzones == (0.05, 0.0)
    assert pro.rumble == [(0.0, 0.0)]  # stops anything already buzzing
    bridge.workers[0]._on_rumble(1, 1)
    bridge.workers[1]._on_rumble(1, 1)
    assert pro.rumble == [(0.0, 0.0)] and left.rumble == [(1, 1)]


def test_idle_sleep_reads_live(bridge):
    bridge.apply_settings({"idle_sleep_s": 60}, PRO)
    assert bridge.workers[0]._idle_sleep_s() == 60
    assert bridge.workers[1]._idle_sleep_s() == 300


class FakeUI:
    def __init__(self, *_, **__):
        self.events = []

    def write(self, kind, code, value):
        self.events.append((code, value))

    def syn(self):
        pass

    def total(self, code):
        return sum(v for c, v in self.events if c == code)


def _raw(x, lift=150):
    raw = bytearray(63)
    raw[16:18] = (x & 0xFFFF).to_bytes(2, "little")
    raw[20:22] = (500).to_bytes(2, "little")
    raw[22:24] = lift.to_bytes(2, "little")
    return bytes(raw)


def test_mouse_speeds(monkeypatch):
    monkeypatch.setattr(mouse, "UInput", FakeUI)

    def run(**speeds):
        m = mouse.OpticalMouse("test")
        for i in range(101):
            m.update(_raw(i * 100), False, False, False, 1.0, i * 0.01, **speeds)
        return m.ui.total(ecodes.REL_X), m.ui.total(ecodes.REL_WHEEL_HI_RES)

    x, wheel = run()
    x2, wheel2 = run(speed=2.0, scroll_speed=0.5)
    assert x == pytest.approx(1500, abs=2) and x2 == pytest.approx(3000, abs=2)
    assert wheel == pytest.approx(1440, abs=2) and wheel2 == pytest.approx(720, abs=2)


def test_joycon_mouse_settings_live_per_joycon(bridge, monkeypatch):
    monkeypatch.setattr(mouse, "UInput", FakeUI)
    now = [0.0]
    monkeypatch.setattr(joycon.time, "monotonic", lambda: now[0])
    pair = bridge.joycon_pair_for(None)
    monkeypatch.setattr(pair, "_ensure_device", lambda: None)
    pair.gamepad = SimpleNamespace(update=lambda *a: None, rumble_cb=None)
    halves = {}
    for side, mac, pid in (("left", LEFT_JC, P.JOYCON2_LEFT_PID), ("right", RIGHT_JC, P.JOYCON2_RIGHT_PID)):
        ctrl = FakeCtrl(mac, pid)
        ctrl.calibrated_input = lambda report: ((0.0, 0.0), (0.0, 0.0), 0, 0)
        pair.attach(ctrl)
        halves[side] = ctrl
    x = [0]

    def slide(n):
        for _ in range(n):
            now[0] += 0.01
            x[0] += 100
            for ctrl in halves.values():
                pair.on_input(ctrl, P.InputReport.parse(_raw(x[0])))

    slide(120)
    assert set(pair._mice) == {"left", "right"}
    bridge.apply_settings({"joycon_mouse_speed": 200}, RIGHT_JC)
    before = {s: m.ui.total(ecodes.REL_X) for s, m in pair._mice.items()}
    slide(100)
    moved = {s: m.ui.total(ecodes.REL_X) - before[s] for s, m in pair._mice.items()}
    assert moved["left"] == pytest.approx(1500, abs=2)
    assert moved["right"] == pytest.approx(3000, abs=2)
    bridge.apply_settings({"joycon_mouse": False}, LEFT_JC)
    slide(1)
    assert not pair._halves["left"].surface.active and pair._halves["right"].surface.active
    bridge.apply_settings({"enable_rumble": False}, LEFT_JC)
    pair._on_rumble(1, 1)
    assert (1, 1) not in halves["left"].rumble and (1, 1) in halves["right"].rumble


def test_vertical_mode_for_one_split_joycon(bridge, monkeypatch):
    class Pad:
        def __init__(self, **kwargs):
            self.version, self.rumble_cb, self.last = kwargs["version"], None, None

        def update(self, buttons, left, right, lt, rt):
            self.last = buttons, left, right, lt, rt

        def release_all(self):
            pass

        close = release_all

    monkeypatch.setattr(joycon, "SwitchGamepad", Pad)
    monkeypatch.setattr(joycon, "MotionEvdev",
                        lambda *a, **k: SimpleNamespace(update=lambda imu: None, close=lambda: None))
    bridge._joycons_split = True
    b = P.SWITCH_BUTTONS
    pads = {}
    for side, mac, pid, keys in (("left", LEFT_JC, P.JOYCON2_LEFT_PID, ("UP", "SL_L", "ZL")),
                                 ("right", RIGHT_JC, P.JOYCON2_RIGHT_PID, ("X", "SR_R", "ZR"))):
        ctrl = FakeCtrl(mac, pid)
        ctrl.calibrated_input = lambda report: ((0.0, 1.0), (0.0, 1.0), 0, 0)
        pads[side] = pair = bridge.joycon_pair_for(side)
        pair.attach(ctrl)
        report = P.InputReport.parse(bytes(63))
        report.buttons = sum(b[k] for k in keys)
        pair.on_input(ctrl, report)
        pair.replay = lambda pair=pair, ctrl=ctrl, report=report: pair.on_input(ctrl, report)
    left, right = pads["left"], pads["right"]

    # Sideways by default: SL / SR are L / R, up on the stick is left (or right).
    assert left.gamepad.last == (b["Y"] | b["L"], (-1.0, 0.0), (0.0, 0.0), 0, 0)
    assert right.gamepad.last == (b["A"] | b["R"], (1.0, 0.0), (0.0, 0.0), 0, 0)

    # Vertical for the right one only: everything as labelled, on a new pad.
    old = left.gamepad, right.gamepad
    bridge.apply_settings({"joycon_single_sideways": False}, RIGHT_JC)
    assert left.gamepad is old[0] and right.gamepad is not old[1]
    assert right.gamepad.version not in (old[0].version, old[1].version)
    left.replay()
    right.replay()
    assert left.gamepad.last[1] == (-1.0, 0.0)
    assert right.gamepad.last == (b["X"] | b["SR_R"] | b["ZR"], (0.0, 0.0), (0.0, 1.0), 0, 255)
    bridge.apply_settings({"joycon_single_sideways": None}, RIGHT_JC)
    right.replay()
    assert right.gamepad.last[1] == (1.0, 0.0)


def test_bad_request_doesnt_stop_the_loop(bridge, monkeypatch, tmp_path):
    request = tmp_path / "settings-request"
    monkeypatch.setattr(B, "SETTINGS_REQUEST_PATH", request)
    for raw in (b'{"idle_sleep_s": 1e999}', b"\xff\xfe", b'{"pro2_mic": false}'):
        request.write_bytes(raw)
        bridge._check_settings_request()
        assert bridge.settings_result.startswith("Not changed") and not request.exists()
    request.write_text('{"idle_sleep_s": 30}')
    bridge._check_settings_request()
    assert bridge.settings_result == "Saved." and bridge.config.idle_sleep_s == 30


def test_mic_setting_picks_the_report_type(monkeypatch, tmp_path):
    from ngc.bridge import _Worker
    ctrl = FakeCtrl(PRO)
    on = {"pro2_mic": True, "pro2_headphones": False}
    bridge = SimpleNamespace(close_headset_mic=lambda m: None, close_headphones=lambda m: None,
                             headset_mic_for=lambda m: None)
    worker = SimpleNamespace(hub=SimpleNamespace(bridge=bridge), entry=SimpleNamespace(mac=PRO),
                             _audio_lock=threading.RLock(), _headphones_ctrl=None,
                             config=SimpleNamespace(setting=lambda key, mac: on[key]))
    for value in (False, True):
        on["pro2_mic"] = value
        _Worker.sync_audio(worker, ctrl)
        assert ctrl.extended is value
