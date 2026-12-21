#!/usr/bin/env python3
"""Play a test tone through a Pro Controller 2's 3.5 mm headphone jack.

Connects, runs the normal handshake, sends the console's headphone setup
(SwitchController.enable_headphones) and streams Opus every 20 ms: a tone in
both ears, then left only, then right only. Plug headphones into the
controller first and stop nso-gc.service.

    .venv312/bin/python tools/headphone_test.py <controller MAC> <adapter MAC> [wav file]

With a wav file (48 kHz stereo s16) it plays that instead of the tones.
"""

from __future__ import annotations

import array
import math
import sys
import time
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ngc.device import SwitchController
from ngc.headphones import FRAME_BYTES, FRAME_S, OpusEncoder

MAC, ADAPTER = sys.argv[1], sys.argv[2]
WAV = Path(sys.argv[3]) if len(sys.argv) > 3 else None
RATE = 48000


def tone_frames():
    """(label, frame) pairs: 3 s both ears, 2 s left, 2 s right, 440 Hz."""
    n = 0
    for label, left, right, seconds in (("both", 1, 1, 3), ("left", 1, 0, 2), ("right", 0, 1, 2)):
        for _ in range(int(seconds / FRAME_S)):
            samples = array.array("h")
            for i in range(960):
                v = int(6000 * math.sin(2 * math.pi * 440 * (n + i) / RATE))
                samples.extend((v * left, v * right))
            n += 960
            yield label, samples.tobytes()


def wav_frames(path: Path):
    with wave.open(str(path)) as w:
        if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (RATE, 2, 2):
            sys.exit("wav must be 48 kHz stereo 16-bit")
        while True:
            data = w.readframes(960)
            if len(data) < FRAME_BYTES:
                return
            yield "wav", data


def main() -> int:
    ctrl = SwitchController(MAC, ADAPTER)
    dropped = []
    ctrl.disconnect_callback = lambda: dropped.append(time.monotonic())
    print("Press a button on the controller (or hold Sync)... connecting", flush=True)
    deadline = time.time() + 90
    while not ctrl.connect(timeout=6):
        if time.time() > deadline:
            print("could not connect")
            return 1
    ctrl.initialize(player=1)
    print(f"connected: {ctrl.name}  cmd2={ctrl.h_cmd2_write:#06x} audio={ctrl.h_audio_out:#06x}", flush=True)
    ctrl.enable_headphones()
    print("headphone output enabled; streaming", flush=True)

    enc = OpusEncoder()
    frames = wav_frames(WAV) if WAV else tone_frames()
    label_now = None
    next_t = time.monotonic()
    sent = 0
    for label, pcm in frames:
        if dropped:
            print(f"controller dropped the link after {sent} packets")
            return 1
        if label != label_now:
            label_now = label
            print(f"  playing: {label}", flush=True)
        ctrl.write_audio_packet(enc.encode(pcm))
        sent += 1
        next_t += FRAME_S
        time.sleep(max(0.0, next_t - time.monotonic()))
    time.sleep(0.5)
    print(f"done: {sent} packets, link {'dropped' if dropped else 'still up'}")
    ctrl.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
