"""Starting with no controllers saved, and pairing the first one.

Run with: python -m pytest tests
"""

import json
import threading
import time
from types import SimpleNamespace

import pytest

from ngc import __main__ as cli, bridge as B, client, config as C, protocol as P, settings, status

HOST = "00:11:22:33:44:55"
NEW = "AA:BB:CC:DD:EE:FF"


def _advert():
    """A Pro Controller 2 in pairing mode (all-zero host address)."""
    data = bytearray(16)
    data[3:5] = P.NINTENDO_VENDOR_ID.to_bytes(2, "little")
    data[5:7] = P.PRO_CONTROLLER2_PID.to_bytes(2, "little")
    return SimpleNamespace(manufacturer_data={P.NINTENDO_COMPANY_ID: bytes(data)})


class FakeScanner:
    scans = 0

    def __init__(self, detection_callback):
        self._seen = detection_callback

    async def start(self):
        FakeScanner.scans += 1
        self._seen(SimpleNamespace(address=NEW), _advert())

    async def stop(self):
        pass


class FakeCtrl:
    product_id = P.PRO_CONTROLLER2_PID
    name = "Pro Controller 2"
    extended = has_headphone_out = False
    battery_mv = battery_current_raw = temperature_c = mic_callback = None
    bonds = 0

    def __init__(self, mac, adapter):
        assert adapter == HOST
        self.att = SimpleNamespace(mtu=512, dst_type=None, _connect_once=lambda *a: (True, "ok"))
        self.is_connected = True
        self.last_button_at = time.monotonic()
        self.stick_monitor = None

    def initialize(self, player):
        pass

    def set_extended(self, on):
        self.extended = on

    def bond(self):
        FakeCtrl.bonds += 1

    def close(self):
        self.is_connected = False


@pytest.fixture
def running(monkeypatch, tmp_path):
    """A real Bridge running on a fresh config, with Bluetooth faked and the
    adapter not there yet."""
    monkeypatch.setattr(C, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(C, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(C, "CONFIG_BACKUP", tmp_path / "config.json.bak")
    monkeypatch.setattr(status, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(status, "STATE_PATH", tmp_path / "state.json")
    for name in ("PAIR_REQUEST_PATH", "SETTINGS_REQUEST_PATH", "BACK_BUTTON_REQUEST_PATH",
                 "JOYCON_REQUEST_PATH", "HEADSET_REQUEST_PATH", "REMOVE_REQUEST_PATH",
                 "MONITOR_REQUEST_PATH"):
        for module in (B, client, settings):
            if hasattr(module, name):
                monkeypatch.setattr(module, name, tmp_path / name)
    for name in ("prepare_bluez_global", "_force_le_scan_off", "_bluez_remove_device",
                 "run_emulator_reorder"):
        monkeypatch.setattr(B, name, lambda *a, **k: None)
    monkeypatch.setattr(B, "DSUServer", lambda: SimpleNamespace(start=lambda: False))
    monkeypatch.setattr(B, "BleakScanner", FakeScanner)
    monkeypatch.setattr(B, "SwitchController", FakeCtrl)
    monkeypatch.setattr(B, "detect_adapter", lambda: HOST)
    monkeypatch.setattr(B._Worker, "_ensure_gamepad", lambda self, ctrl: None)
    FakeScanner.scans = FakeCtrl.bonds = 0

    bridge = B.Bridge(C.Config())
    thread = threading.Thread(target=bridge.run, daemon=True)
    thread.start()
    assert _wait(lambda: (tmp_path / "state.json").exists())
    yield bridge, thread, tmp_path
    bridge.stop()
    thread.join(timeout=10)
    assert not thread.is_alive()


def _wait(check, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.02)
    return False


def test_waits_without_controllers(running):
    bridge, thread, path = running
    time.sleep(1.0)
    assert thread.is_alive()
    assert FakeScanner.scans == 0  # nothing is added until asked
    assert json.loads((path / "state.json").read_text())["headline"] == "Set up"


def test_pairs_the_first_controller_through_the_service(running, capsys):
    bridge, _thread, path = running
    assert cli.main(["pair", "--timeout", "15"]) == 0
    assert NEW in capsys.readouterr().out
    saved = json.loads((path / "config.json").read_text())
    assert [(c["mac"], c["player"], c["bonded"]) for c in saved["controllers"]] == [(NEW, 1, True)]
    assert saved["adapter_mac"] == HOST  # found after the bridge had started
    assert FakeCtrl.bonds == 1
    assert not bridge.hub.pairing()  # the window is closed again


def test_settings_and_removal_through_the_service(running):
    bridge, _thread, path = running
    assert cli.main(["pair", "--timeout", "15"]) == 0
    worker = bridge.workers[0]
    ctrl = worker.controller
    assert client.change_settings({"stick_deadzone_left": 10}, NEW) == (True, "Saved.")
    assert ctrl.stick_deadzones == (0.10, 0.0)
    ok, message = client.change_settings({"pro2_mic": False}, "11:11:11:11:11:11")
    assert not ok and message.startswith("Not changed")
    assert client.remove_controller(NEW) == (True, f"Removed {NEW}.")
    assert not ctrl.is_connected and worker.controller is None
    assert not bridge.workers and not bridge.hub.workers_by_mac
    assert json.loads((path / "config.json").read_text())["controllers"] == []
    assert client.remove_controller(NEW)[0] is False
