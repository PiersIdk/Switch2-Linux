"""One-click setup: install, update and uninstall the service for this user.

Copies the app and its own Python to ~/.local/share/switch2-controllers and runs
the service from there, so the AppImage (or folder) it came from can be moved
or deleted. Only granting access to /dev/uinput needs the admin password, and
only on distros that don't already give it to the logged-in user.

No Qt in here; functions return (ok, message) and may block.
"""

from __future__ import annotations

import hashlib
import os
import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from ngc import config as config_mod

SOURCE = Path(__file__).resolve().parent.parent
SERVICE = "nso-gc.service"
WATCHDOG = "nso-gc-watchdog"
MARKER = ".switch2-controllers-install"   # holds the build id; also "this folder is ours"
UINPUT = Path("/dev/uinput")
UDEV_RULE = Path("/etc/udev/rules.d/70-switch2-controllers.rules")
_COPY = ("ngc", "gui")

Progress = Callable[[str], None]


def _xdg(name: str, default: str) -> Path:
    return Path(os.environ.get(name) or Path.home() / default)


def install_dir() -> Path:
    return _xdg("XDG_DATA_HOME", ".local/share") / "switch2-controllers"


def unit_dir() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / "systemd/user"


def desktop_file() -> Path:
    return _xdg("XDG_DATA_HOME", ".local/share") / "applications/switch2-controllers.desktop"


def systemctl(*args: str, timeout: float = 30.0) -> tuple[bool, str]:
    try:
        r = subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True,
                           timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    return r.returncode == 0, (r.stdout or r.stderr).strip()


# What's there now --------------------------------------------------------

@dataclass(frozen=True)
class Status:
    """kind: "missing" (no service), "current", "update" (ours, but a different
    build than this app), "broken" (its files are gone) or "other" (run from
    another folder, e.g. a git checkout)."""
    kind: str
    folder: str = ""
    enabled: bool = False

    @property
    def installed(self) -> bool:
        return self.kind != "missing"


def build_id(root: Path = SOURCE) -> str:
    """Changes whenever the app's own files do."""
    digest = hashlib.sha256()
    for name in _COPY:
        for path in sorted((root / name).rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                digest.update(str(path.relative_to(root)).encode() + b"\0" + path.read_bytes())
    return digest.hexdigest()[:16]


def status() -> Status:
    try:
        unit = (unit_dir() / SERVICE).read_text()
    except OSError:
        return Status("missing")
    enabled = systemctl("is-enabled", SERVICE, timeout=10) == (True, "enabled")
    match = re.search(r"^WorkingDirectory=(.+)$", unit, re.M)
    if match is None:
        return Status("broken", "", enabled)
    folder = Path(match.group(1).strip().replace("%%", "%"))
    if folder != install_dir():
        if folder == SOURCE:  # this app runs from the folder the service runs from
            return Status("current", str(folder), enabled)
        kind = "other" if (folder / "ngc").is_dir() else "broken"
        return Status(kind, str(folder), enabled)
    if not (_ours(folder) and _python(folder).exists() and (folder / "ngc").is_dir()):
        return Status("broken", str(folder), enabled)
    same = SOURCE == folder or (folder / MARKER).read_text().strip() == build_id()
    return Status("current" if same else "update", str(folder), enabled)


def _python(root: Path) -> Path:
    return root / "runtime/bin/python3"


def has_runtime() -> bool:
    """Whether this copy came with its own Python (the AppImage does)."""
    return _python(SOURCE).exists()


# Install / update --------------------------------------------------------

def _unit(root: Path, old_unit: str) -> str:
    # In unit files % starts a specifier, and quotes allow spaces in a path.
    folder = str(root).replace("%", "%%")
    # Keep Environment= lines someone added by hand (e.g. NGC_IDLE_SLEEP_S).
    kept = [line for line in old_unit.splitlines() if line.startswith("Environment=")
            and "PYTHONNOUSERSITE" not in line]
    return "\n".join([
        "[Unit]",
        "Description=Switch 2 controller service",
        "After=bluetooth.target",
        "Wants=bluetooth.target",
        "StartLimitIntervalSec=0",
        "",
        "[Service]",
        "Type=simple",
        f"WorkingDirectory={folder}",
        f'ExecStart="{folder}/runtime/bin/python3" -m ngc run',
        "Environment=PYTHONNOUSERSITE=1",
        *kept,
        "Restart=always",
        "RestartSec=3",
        "",
        "[Install]",
        "WantedBy=default.target",
        "",
    ])


def _watchdog_unit(root: Path) -> str:
    folder = str(root).replace("%", "%%")
    return (
        "[Unit]\nDescription=Restart the Switch 2 controller service if it gets stuck\n\n"
        "[Service]\nType=oneshot\n"
        # The script calls python3: use ours, not whatever the distro has.
        f'Environment="PATH={folder}/runtime/bin:/usr/local/bin:/usr/bin:/bin"\n'
        f'ExecStart=/usr/bin/env bash "{folder}/watchdog.sh"\n'
    )


_LAUNCHER = """#!/bin/sh
# Opens the settings app; `cli ...` runs a command, e.g. `cli settings`.
# `game ...` starts a Steam game: see ngc/steam_game.py.
here="$(dirname "$(readlink -f "$0")")"
if [ "$1" = game ]; then
  shift
  [ -x "$here/runtime/bin/python3" ] || exec "$@"
  exec "$here/runtime/bin/python3" -I "$here/ngc/steam_game.py" "$@"
fi
cd "$here" || exit 1
export PYTHONNOUSERSITE=1
if [ "$1" = cli ]; then shift; exec runtime/bin/python3 -m ngc "$@"; fi
exec runtime/bin/python3 -m gui
"""


def game_option() -> str:
    """The Steam launch option for ngc/steam_game.py; "" if the installed copy
    doesn't have it yet."""
    root = install_dir()
    if not (root / "ngc/steam_game.py").is_file():
        return ""
    return shlex.quote(str(root / "switch2-controllers")) + " game %command%"


def _desktop(root: Path) -> str:
    quoted = re.sub(r'(["`$\\])', r"\\\1", str(root / "switch2-controllers"))
    quoted = quoted.replace("\\", "\\\\").replace("%", "%%")
    return ("[Desktop Entry]\nType=Application\nName=Switch 2 Controllers\n"
            "Comment=Pair and set up Nintendo Switch 2 controllers\n"
            f'Exec="{quoted}"\nIcon={root / "gui/icon.svg"}\nTerminal=false\n'
            "StartupWMClass=switch2-controllers\nCategories=Settings;HardwareSettings;\n"
            "Keywords=switch;nintendo;joycon;gamecube;controller;bluetooth;\n")


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text)
    tmp.replace(path)


def _ours(folder: Path) -> bool:
    return (folder / MARKER).is_file()


def _delete_ours(folder: Path) -> None:
    """Delete a folder this app made; anything else is left alone."""
    if _ours(folder):
        shutil.rmtree(folder)


def _stage(stage: Path, progress: Progress) -> None:
    """Put a complete copy of this app into ``stage``."""
    stage.mkdir(parents=True)
    (stage / MARKER).write_text(build_id())
    for name in _COPY:
        shutil.copytree(SOURCE / name, stage / name, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(SOURCE / "system/bazzite-nso-gc-watchdog.sh", stage / "watchdog.sh")
    launcher = stage / "switch2-controllers"
    launcher.write_text(_LAUNCHER)
    launcher.chmod(0o755)
    if has_runtime():
        progress("Copying files…")
        shutil.copytree(SOURCE / "runtime", stage / "runtime", symlinks=True)
    else:
        # From a source checkout: make the Python the AppImage would come with.
        progress("Downloading Python and Qt. This can take a few minutes…")
        r = subprocess.run(["bash", str(SOURCE / "scripts/build-runtime.sh"),
                            str(stage / "runtime")], capture_output=True, text=True, timeout=1800)
        if r.returncode != 0:
            raise RuntimeError("couldn't download Python: " + (r.stderr or r.stdout).strip()[-600:])
    progress("Checking…")
    r = subprocess.run([str(_python(stage)), "-c", "import ngc.bridge, PySide6.QtWidgets"],
                       cwd=stage, capture_output=True, text=True, timeout=60,
                       env={**os.environ, "PYTHONNOUSERSITE": "1"})
    if r.returncode != 0:
        raise RuntimeError("the copied app doesn't run: " + r.stderr.strip()[-600:])


def _swap_in(stage: Path, target: Path, backup: Path) -> None:
    """Replace the installed copy and start it; on failure put the old one back."""
    unit_path = unit_dir() / SERVICE
    old_unit = unit_path.read_text() if unit_path.is_file() else None
    if old_unit is not None:
        systemctl("stop", SERVICE)
    if target.exists():
        target.rename(backup)
    try:
        stage.rename(target)
        _write(unit_path, _unit(target, old_unit or ""))
        systemctl("daemon-reload")
        systemctl("reset-failed", SERVICE)
        for args in (("enable", SERVICE), ("restart", SERVICE)):
            ok, text = systemctl(*args)
            if not ok:
                raise RuntimeError(text or f"systemctl {args[0]} failed")
    except Exception:
        _delete_ours(target)
        if backup.exists():
            backup.rename(target)
        if old_unit is not None:
            _write(unit_path, old_unit)
        else:
            systemctl("disable", "--now", SERVICE)
            unit_path.unlink(missing_ok=True)
        systemctl("daemon-reload")
        if old_unit is not None:
            systemctl("restart", SERVICE)
        raise


def install(progress: Progress = lambda text: None) -> tuple[bool, str]:
    """Set up, update or repair the service. Pairings and settings are kept.
    A failure leaves whatever was there before in place."""
    if not shutil.which("systemctl"):
        return False, "Setup needs systemd, which this system doesn't use."
    target = install_dir()
    if SOURCE == target:
        return False, "This app is already the installed copy."
    stage, backup = target.with_name(target.name + ".new"), target.with_name(target.name + ".old")
    for folder in (target, stage, backup):
        if folder.exists() and not _ours(folder):
            return False, f"{folder} already exists and isn't from this app. Move it away first."
    try:
        # An earlier update that was cut off mid-swap: the backup is the real copy.
        if backup.exists() and not target.exists():
            backup.rename(target)
        _delete_ours(stage)
        _delete_ours(backup)
        _stage(stage, progress)
        if not uinput_ready():
            progress("Waiting for your password, to allow virtual controllers…")
            ok, text = grant_access()
            if not ok:
                _delete_ours(stage)
                return False, text
        progress("Starting the service…")
        _swap_in(stage, target, backup)
        _write(unit_dir() / f"{WATCHDOG}.service", _watchdog_unit(target))
        shutil.copy(SOURCE / f"systemd/{WATCHDOG}.timer", unit_dir() / f"{WATCHDOG}.timer")
        systemctl("daemon-reload")
        systemctl("enable", "--now", f"{WATCHDOG}.timer")
        _write(desktop_file(), _desktop(target))
        _delete_ours(backup)
    except Exception as exc:  # noqa: BLE001
        _delete_ours(stage)
        return False, f"Setup failed: {exc}"
    return True, "Ready. You can add your controllers now."


def uninstall(delete_settings: bool = False) -> tuple[bool, str]:
    """Remove the service and the installed copy; pairings and settings only
    if asked. A git checkout the service ran from is left alone."""
    for unit in (f"{WATCHDOG}.timer", SERVICE):
        systemctl("disable", "--now", unit)
    for name in (SERVICE, f"{WATCHDOG}.service", f"{WATCHDOG}.timer"):
        (unit_dir() / name).unlink(missing_ok=True)
    systemctl("daemon-reload")
    desktop_file().unlink(missing_ok=True)
    try:
        _delete_ours(install_dir())
    except OSError as exc:
        return False, f"The service is gone, but some files couldn't be deleted: {exc}"
    if delete_settings:
        settings = config_mod.CONFIG_DIR
        for name in ("config.json", "config.json.bak", "state.json", "led-players.json", "gui.log",
                     "app.json"):
            (settings / name).unlink(missing_ok=True)
        try:
            settings.rmdir()
        except OSError:
            pass  # not there, or something else is in it: not ours to delete
    text = "Uninstalled."
    if UDEV_RULE.exists():
        text += f" The permission rule is still at {UDEV_RULE}; it's harmless to leave."
    return True, text


# Device access (needs the admin password) -----------------------------------

# Passed to root's shell as text: root can't read inside a mounted AppImage.
# Numbered below 73 so logind's uaccess rule sees the tags.
_ROOT_SCRIPT = f"""set -e
cat > {UDEV_RULE} <<'RULES'
# Switch 2 Controllers: let the logged-in user create virtual controllers, and
# games read their motion sensors.
KERNEL=="uinput", SUBSYSTEM=="misc", TAG+="uaccess", OPTIONS+="static_node=uinput"
SUBSYSTEM=="input", ENV{{PHYS}}=="ngc/*", ENV{{ID_INPUT_ACCELEROMETER}}=="1", TAG+="uaccess"
RULES
chmod 644 {UDEV_RULE}
mkdir -p /etc/modules-load.d
echo uinput > /etc/modules-load.d/switch2-controllers.conf
modprobe uinput || true
udevadm control --reload
udevadm trigger --action=change --subsystem-match=misc --sysname-match=uinput
udevadm trigger --action=change --subsystem-match=input
udevadm settle --timeout=10 || true
"""


def uinput_ready() -> bool:
    return os.access(UINPUT, os.R_OK | os.W_OK)


def motion_rule_present() -> bool:
    """Whether games may read the virtual controllers' motion sensors."""
    return UDEV_RULE.exists() or Path("/etc/udev/rules.d/70-ngc-imu-uaccess.rules").exists()


def grant_access() -> tuple[bool, str]:
    if not shutil.which("pkexec"):
        return False, ("This app needs permission to create virtual controllers, and pkexec isn't "
                       "available to ask for it. Install polkit, then try again.")
    try:
        r = subprocess.run(["pkexec", "/bin/sh", "-c", _ROOT_SCRIPT], capture_output=True,
                           text=True, timeout=300)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"Couldn't ask for permission: {exc}"
    if r.returncode == 126:
        return False, "Cancelled: the password wasn't entered."
    if r.returncode != 0:
        return False, "Couldn't get permission: " + (r.stderr or r.stdout).strip()[-300:]
    if not uinput_ready():
        return False, "Permission was added, but needs a restart. Restart your computer, then try again."
    return True, "Permission added."


# Steam's Bluetooth scanning ----------------------------------------------

_STEAM_KEY = re.compile(rb'("Bluetooth"\s*\{\s*"Enabled"\s*")([01])(")')


def _steam_config() -> Optional[Path]:
    home = Path.home()
    for path in (home / ".steam/steam", _xdg("XDG_DATA_HOME", ".local/share") / "Steam",
                 home / ".var/app/com.valvesoftware.Steam/.local/share/Steam"):
        if (path / "config/config.vdf").is_file():
            return (path / "config/config.vdf").resolve()
    return None


def steam_scanning() -> Optional[bool]:
    """Steam's own Bluetooth setting; None if Steam isn't here or never saved it."""
    path = _steam_config()
    try:
        match = _STEAM_KEY.search(path.read_bytes()) if path else None
    except OSError:
        return None
    return match.group(2) == b"1" if match else None


def _steam_running() -> bool:
    return subprocess.run(["pgrep", "-x", "-u", str(os.getuid()), "steam"],
                          capture_output=True).returncode == 0


def set_steam_scanning(on: bool) -> tuple[bool, str]:
    path = _steam_config()
    if path is None or steam_scanning() is None:
        return False, "Steam's Bluetooth setting wasn't found."
    if _steam_running():
        return False, "Close Steam first: it saves over this setting when it exits."
    data = path.read_bytes()
    new = _STEAM_KEY.sub(lambda m: m[1] + (b"1" if on else b"0") + m[3], data, count=1)
    backup = path.with_name("config.vdf.switch2-controllers.bak")
    if not backup.exists():
        shutil.copy2(path, backup)
    tmp = path.with_name("config.vdf.switch2-controllers.tmp")
    tmp.write_bytes(new)
    shutil.copymode(path, tmp)
    tmp.replace(path)
    return True, f"Steam's Bluetooth is {'on' if on else 'off'}."
