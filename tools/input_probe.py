#!/usr/bin/env python3
"""Can a Pro Controller 2 send motion and the headset mic at the same time?

Subscribes to all three input characteristics at once - the normal 63-byte
reports (ab7de9be-...-fd2), the ones a Switch 2 console uses
(7492866c-...-f8) and the extended headset ones (7492866c-...-f9) - then
steps through feature masks, HOLD_S each, and logs every report. Per step it
prints which characteristic is sending, report sizes, whether the normal
report's accel/gyro move, and whether mic fragments (0x0F/0x07 + 0x32) show
up. Plug in a headset with a mic, talk and move the controller throughout.
Stop nso-gc.service first.

    .venv312/bin/python tools/input_probe.py <controller MAC> <adapter MAC> [log.tsv]
"""

from __future__ import annotations

import sys
import threading
import time
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ngc import protocol as P
from ngc.device import SwitchController

MAC, ADAPTER = sys.argv[1], sys.argv[2]
LOG = Path(sys.argv[3]) if len(sys.argv) > 3 else Path("input_probe.tsv")
HOLD_S = 4.0

CHANNELS = {
    "normal": "ab7de9be-89fe-49ad-828f-118f09df7fd2",
    "console": "7492866c-ec3e-4619-8258-32755ffcc0f8",
    "extended": P.EXTENDED_INPUT_UUID,
}
NORMAL = 0x03 | P.FEATURE_MOTION | P.FEATURE_MAGNETOMETER  # what the bridge uses
STEPS = [
    ("bridge normal", NORMAL),
    ("normal + 0x08", NORMAL | 0x08),
    ("normal + 0x20", NORMAL | 0x20),
    ("normal + 0x40", NORMAL | 0x40),
    ("console 0x27", 0x27),
    ("all 0xFF", 0xFF),
    ("back to normal", NORMAL),
]


def main() -> int:
    ctrl = SwitchController(MAC, ADAPTER)
    print("Press a button on the controller (or hold Sync)... connecting", flush=True)
    deadline = time.time() + 90
    while not ctrl.connect(timeout=6):
        if time.time() > deadline:
            print("could not connect")
            return 1
    ctrl._resolve_handles(use_cache=False)
    ctrl.enable_commands()
    ctrl.info = ctrl.read_controller_info()
    print(f"connected: {ctrl.name}", flush=True)

    by_handle = {}
    for name, uuid in CHANNELS.items():
        ch = ctrl._by_uuid.get(uuid)
        if ch is None or not ch.cccd_handle:
            print(f"  {name}: not found")
            continue
        by_handle[ch.value_handle] = name
        print(f"  {name}: value {ch.value_handle:#06x} cccd {ch.cccd_handle:#06x}")

    lock = threading.Lock()
    step = {"label": "", "stats": defaultdict(list)}
    log = LOG.open("w")
    log.write("t\tstep\tmask\tchannel\thex\n")
    t0 = time.monotonic()

    def on_note(handle: int, data: bytes) -> None:
        name = by_handle.get(handle)
        if name is None:
            if handle == ctrl.h_cmd_resp:
                ctrl._cmd_response = data
                ctrl._cmd_event.set()
            return
        with lock:
            step["stats"][name].append(bytes(data))
            log.write(f"{time.monotonic() - t0:.4f}\t{step['label']}\t{step['mask']:#04x}\t{name}\t{data.hex()}\n")

    ctrl.att.notification_cb = on_note
    for handle in by_handle:
        ch = next(c for c in ctrl._by_uuid.values() if c.value_handle == handle)
        ctrl.att.subscribe(ch.cccd_handle, True)

    for label, mask in STEPS:
        with lock:
            step["label"], step["mask"], step["stats"] = label, mask, defaultdict(list)
        ctrl.enable_features(mask)
        print(f"\n== {label} (features {mask:#04x}) — talk into the mic and move the controller", flush=True)
        time.sleep(HOLD_S)
        with lock:
            stats = step["stats"]
        if not stats:
            print("   no reports on any channel")
        for name, reports in stats.items():
            sizes = Counter(len(r) for r in reports)
            line = f"   {name:8} {len(reports) / HOLD_S:6.1f}/s sizes {dict(sizes)}"
            if name == "normal":
                accel = {r[0x30:0x36] for r in reports if len(r) >= 0x3C}
                gyro = {r[0x36:0x3C] for r in reports if len(r) >= 0x3C}
                line += f"  distinct accel {len(accel)} gyro {len(gyro)}"
            else:
                b13 = Counter(r[13] for r in reports if len(r) > 14)
                mic = sum(1 for r in reports if len(r) > 14 and r[13] in (0x0F, 0x07) and r[14] == 0x32)
                line += f"  byte13 {dict(b13.most_common(4))}  mic fragments {mic}"
            print(line, flush=True)
    log.close()
    ctrl.close()
    print(f"\nlog: {LOG}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
