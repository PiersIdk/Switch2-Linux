#!/usr/bin/env python3
"""Ground truth for the Pro Controller 2's packed motion data.

The extended (headset) reports carry motion only in an undocumented packed
format, and the controller sends one input characteristic at a time. So for
each pose or movement this records the normal 63-byte reports (plain
accel/gyro) and then the extended 112-byte reports, back to back, for
comparison.

Press A to record a step: one buzz = recording (hold the pose / start the
movement), two buzzes = done, move to the next step. Stop nso-gc first.

    .venv312/bin/python tools/motion_capture.py <controller MAC> <adapter MAC> [log.tsv]
"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ngc import protocol as P
from ngc.device import SwitchController

MAC, ADAPTER = sys.argv[1], sys.argv[2]
LOG = Path(sys.argv[3]) if len(sys.argv) > 3 else Path("motion_capture.tsv")
NORMAL_UUID = P.INPUT_REPORT_UUID
EXT_UUID = P.EXTENDED_INPUT_UUID
SETTLE_S = 0.7
CHANNEL_S = 3.0

STEPS = [
    "flat_up", "flat_down", "stand_grips", "stand_shoulders", "left_side_down", "right_side_down",
    "spin_cw", "spin_ccw", "pitch_rock", "roll_rock", "hands_still", "free_motion",
]


def main() -> int:
    ctrl = SwitchController(MAC, ADAPTER)
    print("Press a button on the controller... connecting", flush=True)
    deadline = time.time() + 90
    while not ctrl.connect(timeout=6):
        if time.time() > deadline:
            print("could not connect")
            return 1
    ctrl.initialize(player=1)  # normal reports, motion on, HD rumble worker running
    normal = ctrl._by_uuid[NORMAL_UUID]
    ext = ctrl._by_uuid[EXT_UUID]
    print(f"connected: {ctrl.name}", flush=True)

    lock = threading.Lock()
    state = {"step": "", "channel": "", "recording": False, "a_down": False}
    a_pressed = threading.Event()
    log = LOG.open("w")
    log.write("t\tstep\tchannel\thex\n")
    t0 = time.monotonic()
    a_ext = 0x000002  # A in the extended report's 24-bit button word

    def on_note(handle: int, data: bytes) -> None:
        if handle == ctrl.h_cmd_resp:
            ctrl._cmd_response = data
            ctrl._cmd_event.set()
            return
        if handle == normal.value_handle:
            a = bool(P.decodeu(data[4:8]) & P.SWITCH_BUTTONS["A"])
            channel = "normal"
        elif handle == ext.value_handle:
            a = bool(P.decodeu(data[2:5]) & a_ext)
            channel = "extended"
        else:
            return
        with lock:
            if a and not state["a_down"]:
                a_pressed.set()
            state["a_down"] = a
            if state["recording"] and channel == state["channel"]:
                log.write(f"{time.monotonic() - t0:.4f}\t{state['step']}\t{channel}\t{data.hex()}\n")

    ctrl.att.notification_cb = on_note

    def buzz(times: int) -> None:
        for _ in range(times):
            ctrl.set_rumble(0.7, 0.0)
            time.sleep(0.12)
            ctrl.set_rumble(0.0, 0.0)
            time.sleep(0.15)

    def use(channel: str) -> None:
        # The controller sends on whichever input characteristic was subscribed last.
        on, off = (normal, ext) if channel == "normal" else (ext, normal)
        ctrl.att.subscribe(on.cccd_handle, True)
        ctrl.att.subscribe(off.cccd_handle, False)

    for i, step in enumerate(STEPS, 1):
        print(f"[{i}/{len(STEPS)}] {step}: press A", flush=True)
        use("normal")
        a_pressed.clear()
        a_pressed.wait()
        buzz(1)
        time.sleep(SETTLE_S)
        for channel in ("normal", "extended"):
            use(channel)
            time.sleep(0.15)  # let the switch take effect before logging
            with lock:
                state.update(step=step, channel=channel, recording=True)
            time.sleep(CHANNEL_S)
            with lock:
                state["recording"] = False
        log.flush()
        buzz(2)
    use("normal")
    log.close()
    ctrl.close()
    print(f"done: {LOG}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
