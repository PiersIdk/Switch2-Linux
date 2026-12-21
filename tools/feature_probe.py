#!/usr/bin/env python3
"""Which feature bits fill the normal 63-byte report's extra fields?

Subscribes ONLY to the normal input characteristic (ab7de9be-...-fd2), then
enables the base features plus one extra bit at a time (0x08, 0x20, 0x40,
0x80, then all), ~2 s each, and logs every report. Checks that the reports
stay 63 bytes on the normal channel (i.e. the extra bits don't switch to the
extended format) and which bits fill magnetometer (25-30), battery current
(33-34) and temperature (46-47). Lay the controller still. Stop nso-gc first.

    .venv312/bin/python tools/feature_probe.py <controller MAC> <adapter MAC> [log] [bits,...] [hold s]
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
LOG = Path(sys.argv[3]) if len(sys.argv) > 3 else Path("feature_probe.tsv")
BASE = 0x03 | P.FEATURE_MOTION


def main() -> int:
    ctrl = SwitchController(MAC, ADAPTER)
    print("Hold Sync (or press a button) on the controller... connecting", flush=True)
    deadline = time.time() + 90
    while not ctrl.connect(timeout=6):
        if time.time() > deadline:
            print("could not connect")
            return 1
    ctrl._resolve_handles(use_cache=False)
    ctrl.enable_commands()
    ctrl.info = ctrl.read_controller_info()
    print("connected:", ctrl.info.name, flush=True)

    lock = threading.Lock()
    phase = {"name": "setup"}
    rows: list[str] = []
    original = ctrl.att.notification_cb

    def on_notification(handle: int, data: bytes) -> None:
        if handle not in (ctrl.h_cmd_resp,):
            with lock:
                rows.append(f"{time.monotonic():.3f}\t{phase['name']}\t{handle:#06x}\t{data.hex()}")
        original(handle, data)

    ctrl.att.notification_cb = on_notification
    ctrl.att.subscribe(ctrl.h_input_cccd, True)
    extra = 0x10 if P.is_joycon(ctrl.product_id) else 0
    steps = ((("base", 0), ("0x08", 0x08), ("0x20", 0x20), ("0x40", 0x40),
              ("0x80", 0x80), ("all", 0xF8)) if len(sys.argv) <= 4
             else tuple((f"{b:#04x}", b) for b in (int(x, 16) for x in sys.argv[4].split(","))))
    hold_s = float(sys.argv[5]) if len(sys.argv) > 5 else 2.0
    for name, bits in steps:
        with lock:
            phase["name"] = name
        try:
            ctrl.enable_features(BASE | extra | bits)
        except Exception as exc:  # noqa: BLE001
            print(f"{name}: enable failed: {exc}", flush=True)
        time.sleep(hold_s)
        if not ctrl.is_connected:
            print(f"{name}: link dropped", flush=True)
            break
    ctrl.close()
    LOG.write_text("# t\tphase\thandle\thex\n" + "\n".join(rows) + "\n")
    print(f"saved {len(rows)} reports to {LOG}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
