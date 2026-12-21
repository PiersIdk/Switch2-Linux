"""Start a Steam game that mixes up a controller and Steam's copy of it.

With Steam Input on, some native Linux games (Unity ones, mostly) see both, and
switch between them on every press: a held direction drops and sticks do
nothing. With it off, some don't know these controllers' buttons. Used as the
game's launch option: ``.../switch2-controllers game %command%``.

If Steam's copy is there, the game runs with our controllers hidden from it (no
other program is affected). If not, it's told their button layout. Controllers
have to be on before the game starts. Whatever goes wrong, the game still starts.

Hiding ends if a virtual gamepad is removed and made again, so the service keeps
those of disconnected controllers until the game closes: see hiding_game_running.

Runs as a plain script with only the standard library, so it starts fast and
changes nothing else about how the game runs.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

SYS_INPUT = Path("/sys/class/input")
OURS = "ngc/"                     # start of the "phys" our gamepads and sensors have
STEAM_PAD = ("28de", "11ff")
STEAM_WAIT_S = 3.0                # Steam makes its copy around when the game starts

# SDL's name for each evdev button and axis. X and Y are by position.
_BUTTONS = {0x130: "a", 0x131: "b", 0x134: "y", 0x133: "x", 0x13a: "back", 0x13b: "start",
            0x13c: "guide", 0x13d: "leftstick", 0x13e: "rightstick", 0x136: "leftshoulder",
            0x137: "rightshoulder"}
_AXES = {0: "leftx", 1: "lefty", 2: "lefttrigger", 3: "rightx", 4: "righty", 5: "righttrigger"}
_DPAD = "dpup:h0.1,dpdown:h0.4,dpleft:h0.8,dpright:h0.2"


def _read(path: Path) -> str:
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def _nodes() -> list[Path]:
    return sorted(p for p in SYS_INPUT.glob("*") if p.name.startswith(("event", "js")))


def our_nodes() -> list[Path]:
    return [n for n in _nodes() if _read(n / "device/phys").startswith(OURS)]


def steam_pad_present() -> bool:
    return any((_read(n / "device/id/vendor"), _read(n / "device/id/product")) == STEAM_PAD
               for n in _nodes())


def _bits(text: str) -> list[int]:
    """The set bits of a sysfs capability bitmap (64-bit words, highest first)."""
    out = []
    for i, word in enumerate(reversed(text.split())):
        value = int(word, 16)
        out += [i * 64 + b for b in range(64) if value >> b & 1]
    return out


def sdl_mapping(node: Path) -> str:
    """SDL's description of one of our gamepads, or "" for a motion sensor."""
    dev = node / "device"
    keys = [k for k in _bits(_read(dev / "capabilities/key")) if k >= 0x120]
    if 0x130 not in keys:
        return ""
    axes = [a for a in _bits(_read(dev / "capabilities/abs")) if a < 0x10]
    guid = b"".join(int(_read(dev / "id" / name) or "0", 16).to_bytes(2, "little") + b"\0\0"
                    for name in ("bustype", "vendor", "product", "version")).hex()
    parts = [guid, _read(dev / "name").replace(",", " ")]
    parts += [f"{_BUTTONS[k]}:b{i}" for i, k in enumerate(keys) if k in _BUTTONS]
    parts += [f"{_AXES[a]}:a{i}" for i, a in enumerate(axes) if a in _AXES]
    return ",".join([*parts, _DPAD, "platform:Linux"]) + ","


def find_bwrap() -> str:
    """The distro's bubblewrap, else the one Steam comes with; "" if neither works."""
    found = [shutil.which("bwrap")]
    steam = os.environ.get("STEAM_COMPAT_CLIENT_INSTALL_PATH")
    if steam:
        found += Path(steam).glob("steamrt64/pv-runtime/*/pressure-vessel/libexec/*/srt-bwrap")
    for path in filter(None, found):
        try:
            if subprocess.run([str(path), "--dev-bind", "/", "/", "--", "true"],
                              capture_output=True, timeout=5).returncode == 0:
                return str(path)
        except (OSError, subprocess.SubprocessError):
            pass
    return ""


def _folder() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "nso-gc"


def _started(pid: str) -> str:
    """When a process started, so a reused process id isn't mistaken for it."""
    stat = _read(Path("/proc") / pid / "stat")
    return stat.rpartition(")")[2].split()[19] if stat else ""


def _note_running() -> None:
    # The game replaces this process, so it has the same id and start time.
    pid = str(os.getpid())
    (_folder() / "hiding-game").write_text(f"{pid} {_started(pid)}")


def hiding_game_running() -> bool:
    """For the service: is a game running with our controllers hidden from it?"""
    pid, _, started = _read(_folder() / "hiding-game").partition(" ")
    return pid.isdigit() and bool(started) and _started(pid) == started


def prepare(command: list[str], env: dict[str, str]) -> tuple[list[str], str]:
    """The command to run instead, and what was done. Adds to ``env``."""
    nodes = our_nodes()
    if not nodes:
        return command, "no controller was on, so nothing was changed"
    end = time.monotonic() + STEAM_WAIT_S
    while not (steam := steam_pad_present()) and time.monotonic() < end:
        time.sleep(0.1)
    if not steam:
        mappings = {m for n in nodes if n.name.startswith("event") and (m := sdl_mapping(n))}
        old = env.get("SDL_GAMECONTROLLERCONFIG", "")
        env["SDL_GAMECONTROLLERCONFIG"] = "\n".join(filter(None, [old, *sorted(mappings)]))
        return command, f"Steam Input is off: described {len(mappings)} controller(s) to the game"
    bwrap = find_bwrap()
    if not bwrap:
        return command, "Steam Input is on, but bubblewrap doesn't work here: nothing was changed"
    hide = [arg for n in nodes if (dev := Path("/dev/input") / n.name).exists()
            for arg in ("--bind", "/dev/null", str(dev))]
    return ([bwrap, "--dev-bind", "/", "/", *hide, "--", *command],
            "Steam Input is on: hid " + ", ".join(n.name for n in nodes))


def main(command: list[str]) -> int:
    if not command:
        print("usage: switch2-controllers game COMMAND...", file=sys.stderr)
        return 2
    env = dict(os.environ)
    try:
        run, note = prepare(command, env)
    except Exception as exc:  # noqa: BLE001 - the game must start regardless
        run, note, env = command, f"nothing was changed: {exc!r}", dict(os.environ)
    try:
        _folder().mkdir(parents=True, exist_ok=True)
        (_folder() / "last-game.log").write_text(f"{time.strftime('%F %T')} {note}\n")
        if run != command:
            _note_running()
    except OSError:
        pass
    try:
        os.execvpe(run[0], run, env)
    except OSError as exc:
        print(f"couldn't start {run[0]}: {exc}", file=sys.stderr)
        return 127


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
