"""The Steam launch helper, against a fake /sys/class/input.

Run with: python -m pytest tests
"""

import os
import subprocess
import sys
import time
from types import SimpleNamespace
from pathlib import Path

import pytest

from gui import installer
from ngc import steam_game as G
from ngc.bridge import Bridge


@pytest.fixture
def sysfs(monkeypatch, tmp_path):
    monkeypatch.setattr(G, "SYS_INPUT", tmp_path)
    monkeypatch.setattr(G, "STEAM_WAIT_S", 0)
    monkeypatch.setattr(G, "find_bwrap", lambda: "bwrap")
    monkeypatch.setattr(G.Path, "exists", lambda self: True)

    def add(node, name, phys="", vendor="057e", product="2069", key="0", abs_="3003f"):
        for path, text in {"name": name, "phys": phys, "id/bustype": "0005",
                           "id/vendor": vendor, "id/product": product, "id/version": "0100",
                           "capabilities/key": key, "capabilities/abs": abs_}.items():
            file = tmp_path / node / "device" / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text + "\n")
    return add


PRO2_KEYS = "3 0 0 0 0 0 0 7fff000000000000 0 0 0 0"


def _pro2(add):
    add("event25", "Pro Controller 2", "ngc/AA", key=PRO2_KEYS)
    add("js1", "Pro Controller 2", "ngc/AA", key=PRO2_KEYS)
    add("event26", "Pro Controller 2 IMU", "ngc/AA", abs_="3f")
    add("event3", "Some mouse", "usb-1", vendor="046d")


def test_steam_input_on_hides_only_our_controllers(sysfs):
    _pro2(sysfs)
    sysfs("event27", "Microsoft X-Box 360 pad 0", vendor="28de", product="11ff")
    env = {}
    run, _ = G.prepare(["game", "a b"], env)
    assert run == ["bwrap", "--dev-bind", "/", "/", "--bind", "/dev/null", "/dev/input/event25",
                   "--bind", "/dev/null", "/dev/input/event26",
                   "--bind", "/dev/null", "/dev/input/js1", "--", "game", "a b"]
    assert env == {}


def test_steam_input_off_describes_the_controller(sysfs):
    _pro2(sysfs)
    env = {"SDL_GAMECONTROLLERCONFIG": "theirs"}
    run, _ = G.prepare(["game"], env)
    assert run == ["game"]
    first, ours = env["SDL_GAMECONTROLLERCONFIG"].split("\n")
    assert first == "theirs"
    # What SDL 2.32 works out for the real one.
    want = ("a:b0,b:b1,x:b3,y:b4,back:b10,guide:b12,start:b11,leftstick:b13,rightstick:b14,"
            "leftshoulder:b6,rightshoulder:b7,dpup:h0.1,dpdown:h0.4,dpleft:h0.8,dpright:h0.2,"
            "leftx:a0,lefty:a1,rightx:a3,righty:a4,lefttrigger:a2,righttrigger:a5")
    guid, name, *parts = ours.strip(",").split(",")
    assert (guid, name) == ("050000007e0500006920000000010000", "Pro Controller 2")
    assert set(parts) == {*want.split(","), "platform:Linux"}


def test_nothing_changes_without_a_controller_or_bubblewrap(sysfs, monkeypatch):
    assert G.prepare(["game"], {})[0] == ["game"]
    _pro2(sysfs)
    sysfs("event27", "pad", vendor="28de", product="11ff")
    monkeypatch.setattr(G, "find_bwrap", lambda: "")
    assert G.prepare(["game"], {})[0] == ["game"]


@pytest.mark.parametrize("runtime", [True, False])
def test_launcher_starts_the_game_where_steam_did(tmp_path, runtime):
    root = tmp_path / "in stalled"
    (root / "ngc").mkdir(parents=True)
    (root / "ngc/steam_game.py").write_text(Path(G.__file__).read_text())
    launcher = root / "switch2-controllers"
    launcher.write_text(installer._LAUNCHER)
    launcher.chmod(0o755)
    if runtime:
        (root / "runtime/bin").mkdir(parents=True)
        python = root / "runtime/bin/python3"
        python.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
        python.chmod(0o755)
    cwd = tmp_path / "game dir"
    cwd.mkdir()
    r = subprocess.run([str(launcher), "game", "sh", "-c", 'pwd; echo "$1"; exit 7', "x", "a  b"],
                       cwd=cwd, capture_output=True, text=True, timeout=30,
                       env={**os.environ, "XDG_CONFIG_HOME": str(tmp_path / "config")})
    assert (r.stdout.split("\n")[:2], r.returncode) == ([str(cwd), "a  b"], 7), r.stderr


@pytest.mark.parametrize("hidden", [True, False])
def test_pads_are_kept_while_a_game_they_are_hidden_from_runs(monkeypatch, tmp_path, hidden):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    removed = []
    pad = SimpleNamespace(remove_stale_pad=lambda *a: removed.append(a))
    bridge = SimpleNamespace(workers=[pad], _joycon_pairs={"pair": pad})
    code = (f"import sys; sys.path.insert(0, {str(Path(G.__file__).parent)!r})\n"
            "import steam_game as G\n"
            f"G.prepare = lambda c, e: ({['env'] if hidden else []!r} + c, 'note')\n"
            "G.main(['sleep', '30'])")
    game = subprocess.Popen([sys.executable, "-c", code])
    try:
        end = time.monotonic() + 10
        while "sleep" not in Path(f"/proc/{game.pid}/comm").read_text():
            assert time.monotonic() < end
            time.sleep(0.02)
        Bridge._remove_stale_pads(bridge, 0.0)
        assert len(removed) == (0 if hidden else 2)
    finally:
        game.kill()
        game.wait()
    removed.clear()
    Bridge._remove_stale_pads(bridge, 0.0)
    assert len(removed) == 2


def test_a_reused_process_id_is_not_the_game(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    (tmp_path / "nso-gc").mkdir()
    (tmp_path / "nso-gc/hiding-game").write_text(f"{os.getpid()} 1")
    assert not G.hiding_game_running()
