"""One-click setup into a temporary home, with systemctl faked.

Run with: python -m pytest tests
"""

import json
from pathlib import Path

import pytest

from gui import installer as I
from ngc import config


@pytest.fixture
def home(monkeypatch, tmp_path):
    """An app with its own Python to install from, and an empty home."""
    source = tmp_path / "app image"
    for path in ("ngc/a.py", "gui/icon.svg", "system/bazzite-nso-gc-watchdog.sh",
                 "systemd/nso-gc-watchdog.timer"):
        (source / path).parent.mkdir(parents=True, exist_ok=True)
        (source / path).write_text("x")
    python = source / "runtime/bin/python3"
    python.parent.mkdir(parents=True)
    python.write_text("#!/bin/sh\nexit 0\n")
    python.chmod(0o755)
    monkeypatch.setattr(I, "SOURCE", source)
    monkeypatch.setattr(I.build_id, "__defaults__", (source,))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "home/da ta"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "home/config"))
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path / "home/config/nso-gc")
    monkeypatch.setattr(I, "UDEV_RULE", tmp_path / "rule")
    monkeypatch.setattr(I, "uinput_ready", lambda: True)
    monkeypatch.setattr(I.shutil, "which", lambda name: f"/usr/bin/{name}")
    calls = []
    fail = set()

    def systemctl(*args, **_):
        calls.append(args)
        return (False, "it broke") if args[0] in fail else (True, "enabled")

    monkeypatch.setattr(I, "systemctl", systemctl)
    return type("Home", (), {"source": source, "calls": calls, "fail": fail})


def _snapshot(folder: Path) -> dict:
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def test_install_update_uninstall(home):
    assert I.status().kind == "missing"
    assert I.install()[0]
    target = I.install_dir()
    unit = (I.unit_dir() / I.SERVICE).read_text()
    assert f'ExecStart="{target}/runtime/bin/python3" -m ngc run' in unit
    assert ("enable", I.SERVICE) in home.calls and ("restart", I.SERVICE) in home.calls
    assert I.desktop_file().exists()
    assert I.status() == I.Status("current", str(target), True)

    (home.source / "ngc/a.py").write_text("new version")
    (I.unit_dir() / I.SERVICE).write_text(unit.replace(
        "Restart=always", "Environment=NGC_IDLE_SLEEP_S=60\nRestart=always"))
    assert I.status().kind == "update"
    assert I.install()[0]
    assert (target / "ngc/a.py").read_text() == "new version"
    unit = (I.unit_dir() / I.SERVICE).read_text()
    assert unit.count("NGC_IDLE_SLEEP_S=60") == 1 and unit.count("PYTHONNOUSERSITE") == 1
    assert sorted(p.name for p in target.parent.iterdir()) == ["applications", target.name]

    (target / "runtime/bin/python3").unlink()
    assert I.status().kind == "broken"

    config.CONFIG_DIR.mkdir(parents=True)
    (config.CONFIG_DIR / "config.json").write_text("{}")
    (config.CONFIG_DIR / "app.json").write_text("{}")
    (config.CONFIG_DIR / "mine.txt").write_text("keep")
    assert I.uninstall()[0]
    assert I.status().kind == "missing" and not target.exists() and not I.desktop_file().exists()
    assert not list(I.unit_dir().iterdir())
    assert (config.CONFIG_DIR / "config.json").exists()
    assert I.uninstall(delete_settings=True)[0]
    assert [p.name for p in config.CONFIG_DIR.iterdir()] == ["mine.txt"]


@pytest.mark.parametrize("step", ["restart", "enable"])
def test_failed_update_puts_the_old_one_back(home, step):
    assert I.install()[0]
    before, unit = _snapshot(I.install_dir()), (I.unit_dir() / I.SERVICE).read_text()
    (home.source / "ngc/a.py").write_text("new version")
    home.fail.add(step)
    ok, message = I.install()
    assert not ok and "it broke" in message
    assert _snapshot(I.install_dir()) == before
    assert (I.unit_dir() / I.SERVICE).read_text() == unit
    assert not I.install_dir().with_name("switch2-controllers.new").exists()


def test_failed_first_install_leaves_nothing(home):
    home.fail.add("restart")
    assert not I.install()[0]
    assert I.status().kind == "missing" and not I.install_dir().exists()


def test_switch_from_a_git_install_leaves_the_checkout(home, tmp_path):
    checkout = tmp_path / "checkout"
    (checkout / "ngc").mkdir(parents=True)
    I._write(I.unit_dir() / I.SERVICE, f"[Service]\nWorkingDirectory={checkout}\n")
    assert I.status().kind == "other"
    assert I.install()[0]
    assert I.status().kind == "current" and (checkout / "ngc").is_dir()


def test_someone_elses_folder_is_never_touched(home):
    I.install_dir().mkdir(parents=True)
    (I.install_dir() / "notes").write_text("mine")
    ok, message = I.install()
    assert not ok and "isn't from this app" in message
    I.uninstall()
    assert (I.install_dir() / "notes").read_text() == "mine"


def test_password_refused_changes_nothing(home, monkeypatch):
    monkeypatch.setattr(I, "uinput_ready", lambda: False)
    monkeypatch.setattr(I, "grant_access", lambda: (False, "Cancelled"))
    assert I.install() == (False, "Cancelled")
    assert I.status().kind == "missing" and not I.install_dir().exists() and not home.calls


def test_steam_setting(home, monkeypatch):
    assert I.steam_scanning() is None
    path = Path.home() / ".steam/steam/config/config.vdf"
    path.parent.mkdir(parents=True)
    text = b'"Install"\n{\n\t"Name"\t"\xff"\n\t"Bluetooth"\n\t{\n\t\t"Enabled"\t\t"1"\n\t}\n}\n'
    path.write_bytes(text)
    monkeypatch.setattr(I, "_steam_running", lambda: True)
    assert not I.set_steam_scanning(False)[0] and path.read_bytes() == text
    monkeypatch.setattr(I, "_steam_running", lambda: False)
    assert I.set_steam_scanning(False)[0]
    assert I.steam_scanning() is False
    assert path.read_bytes() == text.replace(b'"1"', b'"0"')
    assert I.set_steam_scanning(True)[0] and path.read_bytes() == text
