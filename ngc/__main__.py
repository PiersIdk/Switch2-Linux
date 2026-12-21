"""Entry point: pair (discover + save) and run (bridge) commands.

    python -m ngc pair     # scan for a controller in pairing mode, save its address
    python -m ngc run      # run the bridge (virtual gamepad + auto-reconnect)
    python -m ngc          # same as run
    python -m ngc joycons split|join   # separate / rejoin a connected Joy-Con pair
    python -m ngc settings [get KEY | set KEY VALUE ...]   # show / change settings
    python -m ngc backbutton assign|set|clear ...          # Pro Controller 2 GL / GR
    python -m ngc pairing start|stop   # open / close the bridge's pairing window
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys
import time

from . import protocol as P
from .config import Config


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def _bond_sync(mac: str, player: int, adapter: str) -> bool:
    """Connect over raw ATT and run the bonding handshake so the controller
    reconnects automatically afterward."""
    from .bridge import prepare_bluez
    from .device import SwitchController

    prepare_bluez(mac, remove=True)
    ctrl = SwitchController(mac, adapter)
    connected = False
    for _ in range(15):
        if ctrl.connect(timeout=6):
            connected = True
            break
    if not connected:
        print("Bonding: could not establish raw link.")
        return False
    try:
        ctrl.initialize(player=player)
        ctrl.bond()
        time.sleep(1.5)
        print(f"Bonded {ctrl.info.name} ({mac}) as player {player} to adapter {adapter}.")
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"Bonding failed: {exc}")
        return False
    finally:
        ctrl.close()


async def _pair(cfg: Config, timeout: float, player: int | None = None) -> bool:
    from .scanner import find_first

    print(
        "Put a Switch 2 controller (GameCube / Pro Controller 2 / Joy-Con 2) "
        "in pairing mode (hold sync until LEDs sweep)..."
    )
    found = await find_first(timeout=timeout, require_pairing=True)
    if not found:
        print("No controller found in pairing mode.")
        return False
    if not cfg.adapter_mac:
        from .config import detect_adapter

        cfg.adapter_mac = detect_adapter()
    entry = cfg.add_controller(found.device.address, name=found.name, player=player)
    cfg.save()
    print(f"Discovered {found.name} at {entry.mac} (player {entry.player}); bonding...")
    ok = await asyncio.get_event_loop().run_in_executor(
        None, _bond_sync, entry.mac, entry.player, cfg.adapter_mac
    )
    if ok:
        cfg.mark_bonded(entry.mac, True)
        cfg.save()
    return ok


async def _rebond(cfg: Config, timeout: float) -> bool:
    """Re-run the bonding handshake for a controller already in config."""
    from .scanner import find_first

    print(
        "Hold Sync on the controller until the LEDs sweep (pairing mode), "
        "then release — this re-bonds it for button-wake reconnect."
    )
    found = await find_first(timeout=timeout, require_pairing=True)
    if not found:
        print("No controller found in pairing mode.")
        return False
    macs = {e.mac.upper() for e in cfg.entries()}
    if found.device.address.upper() not in macs:
        print(f"{found.device.address} is not in your saved list — use 'pair' to add it.")
        return False
    if not cfg.adapter_mac:
        from .config import detect_adapter

        cfg.adapter_mac = detect_adapter()
    entry = cfg.add_controller(found.device.address, name=found.name)
    cfg.save()
    cfg.mark_bonded(found.device.address, False)
    cfg.save()
    print(f"Re-bonding {found.name} at {entry.mac} (player {entry.player})...")
    ok = await asyncio.get_event_loop().run_in_executor(
        None, _bond_sync, entry.mac, entry.player, cfg.adapter_mac
    )
    if ok:
        cfg.mark_bonded(entry.mac, True)
        cfg.save()
    return ok


def _list(cfg: Config) -> int:
    entries = cfg.entries()
    if not entries:
        print("No controllers configured. Run: python -m ngc pair")
        return 0
    print(f"Adapter: {cfg.adapter_mac}")
    for e in entries:
        label = e.name or "Switch 2 Controller"
        bond = "bonded" if e.bonded else "needs bond (connect once with Sync)"
        print(f"  P{e.player}  {e.mac}  {label}  [{bond}]")
    return 0


def _remove(cfg: Config, mac: str) -> int:
    if not cfg.remove_controller(mac):
        print(f"Controller {mac} is not in your saved list.")
        return 1
    cfg.save()
    print(f"Removed {mac.upper()}. Restart the bridge to apply.")
    return 0


def _swap(cfg: Config, player_a: int, player_b: int) -> int:
    ca = cfg.find_by_player(player_a)
    cb = cfg.find_by_player(player_b)
    if not ca or not cb:
        print(f"Could not swap player {player_a} and {player_b} — check both are saved.")
        return 1
    if not cfg.swap_players(player_a, player_b):
        return 1
    cfg.save()
    la = ca.name or ca.mac
    lb = cb.name or cb.mac
    print(f"Swapped: {la} is now P{player_b}, {lb} is now P{player_a}. Restart the bridge to apply.")
    return 0


def _joycons(action: str | None) -> int:
    """Ask the running bridge to split or rejoin the Joy-Con pair. The bridge
    owns the links, so this just leaves a request it picks up within ~1.5 s
    (see Bridge._check_joycon_request)."""
    from .bridge import JOYCON_REQUEST_PATH

    if action not in ("split", "join"):
        print("Usage: ngc joycons split|join")
        return 1
    JOYCON_REQUEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    JOYCON_REQUEST_PATH.write_text(action)
    print(f"Requested Joy-Con {action}.")
    return 0


def _headset(cfg: Config, action: str | None) -> int:
    """Headset mode no longer exists: a Pro Controller 2's headset mic and
    motion now arrive together, so there's nothing to switch."""
    print("Headset mode is gone: the Pro Controller 2 headset mic is always available, "
          "with motion on.")
    return 0


_STATE_FRESH_S = 8.0


def _bridge_running() -> bool:
    """Whether a bridge is publishing state.json right now."""
    state = _read_state_dict()
    return bool(state) and time.time() - float(state.get("updated_at") or 0) < _STATE_FRESH_S


def _read_state_dict() -> dict:
    import json

    from .status import STATE_PATH

    try:
        return json.loads(STATE_PATH.read_text())
    except (OSError, ValueError):
        return {}


def _send_request(path, payload: str, timeout: float = 3.0) -> bool:
    """Leave a request for the running bridge and wait until it takes it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(payload)
    tmp.replace(path)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not path.exists():
            return True
        time.sleep(0.1)
    try:
        path.unlink()
    except OSError:
        pass
    return False


def _settings(cfg: Config, rest: list[str], mac: str | None = None) -> int:
    """Show or change settings, shared or (``mac``) one controller's own. With
    the bridge running the change goes through it (applied live); otherwise
    config.json is edited directly."""
    import json

    from . import settings as S

    if mac is not None:
        mac = mac.upper()
        if mac not in {e.mac.upper() for e in cfg.entries()}:
            print(f"Controller {mac} is not in your saved list. Run `ngc list` to see it.")
            return 1
    action = rest[0] if rest else "show"
    if action == "show":
        own = cfg.overrides(mac)
        for key, value in S.current(cfg, mac).items():
            setting = S.SETTINGS[key]
            shown = ("on" if value else "off") if setting.kind is bool else value
            note = "  [this controller only]" if key in own else ""
            print(f"{key:24} {shown!s:>6}   {setting.label}{note}")
        return 0
    if action == "get" and len(rest) == 2:
        if rest[1] not in S.SETTINGS:
            print(f"Unknown setting {rest[1]!r}. Run `ngc settings` to list them.")
            return 1
        print(S.current(cfg, mac)[rest[1]])
        return 0
    if action == "set" and len(rest) >= 3 and len(rest) % 2 == 1:
        wanted = {k: None if v.lower() == "default" else v
                  for k, v in zip(rest[1::2], rest[2::2])}
        try:
            changes = S.validate(wanted, mac)
        except ValueError as exc:
            print(f"Not changed: {exc}")
            return 1
        if _bridge_running():
            request = changes if mac is None else {"controller": mac, "changes": changes}
            if not _send_request(S.SETTINGS_REQUEST_PATH, json.dumps(request)):
                print("The controller service didn't respond; nothing changed.")
                return 1
            time.sleep(0.3)
            result = _read_state_dict().get("settings_result") or "Saved."
            print(result)
            return 0 if result == "Saved." else 1
        needs = [k for k in changes if S.SETTINGS[k].needs_pro2]
        if needs:
            print(f"Not changed: {needs[0]} can only be changed while the "
                  "Pro Controller 2 is connected, and the controller service isn't running.")
            return 1
        cfg.change_settings(changes, mac)
        cfg.save()
        print("Saved. The controller service isn't running; it'll use these when it starts.")
        return 0
    print("Usage: ngc settings [show | get KEY | set KEY VALUE [KEY VALUE ...]] [--mac MAC]\n"
          "  VALUE can be `default`; --mac shows / changes one controller only")
    return 1


def _backbutton(cfg: Config, rest: list[str]) -> int:
    """Pro Controller 2 GL / GR: assign by pressing (`assign GL`), directly
    (`set GL A`), or clear (`clear [GL|GR]`); `show` lists assignments."""
    from .back_buttons import ASSIGNABLE, BACK_BUTTONS, CAPTURE_S
    from .bridge import BACK_BUTTON_REQUEST_PATH

    usage = ("Usage: ngc backbutton show | assign GL|GR | set GL|GR BUTTON | clear [GL|GR]\n"
             f"  BUTTON is one of: {' '.join(ASSIGNABLE)}")
    rest = [r.upper() if i else r.lower() for i, r in enumerate(rest)]
    action = rest[0] if rest else "show"
    backs = rest[1:]
    if action == "show":
        current = cfg.pro2_back_buttons or {}
        for back in BACK_BUTTONS:
            print(f"{back}: {current.get(back, 'paddle (not assigned)')}")
        return 0
    valid = (
        (action == "assign" and len(backs) == 1 and backs[0] in BACK_BUTTONS)
        or (action == "set" and len(backs) == 2 and backs[0] in BACK_BUTTONS and backs[1] in ASSIGNABLE)
        or (action == "clear" and len(backs) <= 1 and all(b in BACK_BUTTONS for b in backs))
    )
    if not valid:
        print(usage)
        return 1
    request = " ".join([action, *backs])
    if not _bridge_running():
        if action == "assign":
            print("The controller service isn't running. Start it, or use `set` instead.")
            return 1
        current = dict(cfg.pro2_back_buttons or {})
        if action == "set":
            current[backs[0]] = backs[1]
        else:
            for back in backs or BACK_BUTTONS:
                current.pop(back, None)
        cfg.pro2_back_buttons = current
        cfg.save()
        print("Saved.")
        return 0
    if not _send_request(BACK_BUTTON_REQUEST_PATH, request):
        print("The controller service didn't respond; nothing changed.")
        return 1
    if action == "assign":
        print(f"Press the button {backs[0]} should act as on a Pro Controller 2 "
              f"within {CAPTURE_S:.0f} seconds (press {backs[0]} to cancel)...")
        deadline = time.monotonic() + CAPTURE_S + 2.0
        time.sleep(0.3)
        while time.monotonic() < deadline:
            if _read_state_dict().get("back_button_capture") != backs[0]:
                break
            time.sleep(0.1)
    else:
        time.sleep(0.3)
    print(_read_state_dict().get("back_button_result") or "Done.")
    return 0


def _pair_via_bridge(timeout: float) -> bool | None:
    """Pair through the running bridge, which owns config.json and would
    overwrite a controller saved behind its back. None if it isn't answering."""
    from .bridge import PAIR_REQUEST_PATH

    def connected() -> dict:
        return {c.get("mac"): c for c in _read_state_dict().get("controllers") or []
                if c.get("connected")}

    before = connected()
    if not _send_request(PAIR_REQUEST_PATH, "start"):
        return None
    print("Hold Sync on the controller until its lights sweep...")
    deadline = time.monotonic() + timeout
    try:
        while time.monotonic() < deadline:
            for mac, c in connected().items():
                if mac not in before:
                    print(f"{c.get('name') or 'Controller'} ({mac}) is connected as "
                          f"player {c.get('player')}.")
                    return True
            time.sleep(0.3)
        print("No controller connected in time.")
        error = _read_state_dict().get("hub_error")
        if error:
            print(f"Bluetooth problem: {error}")
        return False
    finally:
        _send_request(PAIR_REQUEST_PATH, "stop")


def _pairing(rest: list[str]) -> int:
    """Open (60 s) or close the running bridge's pairing window, during which
    any Switch 2 controller held in SYNC is saved and connected."""
    from .bridge import PAIR_REQUEST_PATH

    action = rest[0].lower() if rest else ""
    if action not in ("start", "stop") or len(rest) != 1:
        print("Usage: ngc pairing start|stop")
        return 1
    if not _bridge_running():
        print("The controller service isn't running. Start it first, or use `ngc pair`.")
        return 1
    if not _send_request(PAIR_REQUEST_PATH, action):
        print("The controller service didn't respond.")
        return 1
    print("Pairing window open: hold SYNC on the controller." if action == "start"
          else "Pairing window closed.")
    return 0


def _run(cfg: Config) -> int:
    from .bridge import Bridge

    bridge = Bridge(cfg)

    def _sig(_signum, _frame):
        bridge.stop()

    def _usr1(_signum, _frame):
        # Dolphin: Save to Selected Slot = Back + Shoulder R (C + R on ngc GC pad).
        try:
            bridge.pulse_gamecube_hotkey("C", "R")
        except Exception as exc:  # noqa: BLE001
            logging.getLogger(__name__).warning("hotkey pulse failed: %s", exc)

    signal.signal(signal.SIGINT, _sig)
    signal.signal(signal.SIGTERM, _sig)
    signal.signal(signal.SIGUSR1, _usr1)
    bridge.run()
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="ngc", description="Switch 2 controller bridge (GameCube / Pro Controller 2 / Joy-Con 2)")
    parser.add_argument("command", nargs="?", default="run",
                        choices=["run", "pair", "rebond", "list", "remove", "swap", "joycons", "headset",
                                 "settings", "backbutton", "pairing"])
    parser.add_argument("rest", nargs="*", metavar="ARG",
                        help="joycons: split|join; settings / backbutton / pairing: see --help above")
    parser.add_argument("-v", "--verbose", action="store_true")
    parser.add_argument("--timeout", type=float, default=30.0, help="pairing scan timeout")
    parser.add_argument("--mac", help="controller MAC (for remove, settings)")
    parser.add_argument("--player", type=int, help="player slot 1-8 (for pair)")
    parser.add_argument("--players", nargs=2, type=int, metavar=("A", "B"), help="player slots to swap")
    args = parser.parse_args(argv)
    _setup_logging(args.verbose)

    cfg = Config.load()

    if args.command == "pair" and _bridge_running():
        if args.player is not None:
            print("--player needs the controller service stopped: "
                  "systemctl --user stop nso-gc.service")
            return 1
        paired = _pair_via_bridge(args.timeout)
        if paired is not None:
            return 0 if paired else 1

    if args.command == "pair":
        return 0 if asyncio.run(_pair(cfg, args.timeout, args.player)) else 1

    if args.command == "rebond":
        return 0 if asyncio.run(_rebond(cfg, args.timeout)) else 1

    if args.command == "remove":
        if not args.mac:
            print("Usage: ngc remove --mac AA:BB:CC:DD:EE:FF")
            return 1
        return _remove(cfg, args.mac)

    if args.command == "swap":
        a, b = (args.players if args.players else (1, 2))
        return _swap(cfg, a, b)

    if args.command == "list":
        return _list(cfg)

    if args.command == "joycons":
        return _joycons(args.rest[0] if args.rest else None)

    if args.command == "headset":
        return _headset(cfg, args.rest[0] if args.rest else None)

    if args.command == "settings":
        return _settings(cfg, args.rest, args.mac)

    if args.command == "backbutton":
        return _backbutton(cfg, args.rest)

    if args.command == "pairing":
        return _pairing(args.rest)

    return _run(cfg)


if __name__ == "__main__":
    sys.exit(main())
