"""PipeWire / PulseAudio output -> a Pro Controller 2's 3.5 mm headphone jack.

A `module-pipe-sink` virtual speaker ("Pro Controller 2 Headphones") writes
48 kHz stereo PCM into a pipe. HeadphoneStream reads it, encodes each 20 ms
with libopus exactly as a Switch 2 console does (CELT-only, constant 240-byte
packets, see docs/headset-audio.md) and sends it to whichever controller is
attached, on a fixed 20 ms clock so the controller gets an even stream.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import logging
import os
import select
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from . import protocol as P

logger = logging.getLogger(__name__)

FRAME_BYTES = P.AUDIO_FRAME_SAMPLES * P.AUDIO_CHANNELS * 2  # s16le
FRAME_S = P.AUDIO_FRAME_SAMPLES / P.AUDIO_SAMPLE_RATE

# libopus constants (opus_defines.h).
OPUS_APPLICATION_RESTRICTED_LOWDELAY = 2051  # CELT only, like the console
OPUS_SET_BITRATE_REQUEST = 4002
OPUS_SET_VBR_REQUEST = 4006
OPUS_SET_BANDWIDTH_REQUEST = 4008
OPUS_BANDWIDTH_FULLBAND = 1105


class OpusEncoder:
    """48 kHz stereo, 20 ms, constant 240-byte packets (96 kbps CBR)."""

    def __init__(self) -> None:
        name = ctypes.util.find_library("opus") or "libopus.so.0"
        lib = ctypes.CDLL(name)
        lib.opus_encoder_create.restype = ctypes.c_void_p
        lib.opus_encoder_create.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                            ctypes.POINTER(ctypes.c_int)]
        lib.opus_encode.restype = ctypes.c_int
        lib.opus_encode.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int,
                                    ctypes.c_char_p, ctypes.c_int]
        lib.opus_encoder_destroy.argtypes = [ctypes.c_void_p]
        self._lib = lib
        err = ctypes.c_int()
        self._enc = lib.opus_encoder_create(P.AUDIO_SAMPLE_RATE, P.AUDIO_CHANNELS,
                                            OPUS_APPLICATION_RESTRICTED_LOWDELAY, ctypes.byref(err))
        if not self._enc:
            raise RuntimeError(f"opus_encoder_create failed ({err.value})")
        bitrate = P.AUDIO_PACKET_BYTES * 8 * P.AUDIO_SAMPLE_RATE // P.AUDIO_FRAME_SAMPLES
        lib.opus_encoder_ctl(ctypes.c_void_p(self._enc), OPUS_SET_BITRATE_REQUEST, ctypes.c_int(bitrate))
        lib.opus_encoder_ctl(ctypes.c_void_p(self._enc), OPUS_SET_VBR_REQUEST, ctypes.c_int(0))
        lib.opus_encoder_ctl(ctypes.c_void_p(self._enc), OPUS_SET_BANDWIDTH_REQUEST,
                             ctypes.c_int(OPUS_BANDWIDTH_FULLBAND))
        self._out = ctypes.create_string_buffer(P.AUDIO_PACKET_BYTES)

    def encode(self, pcm: bytes) -> bytes:
        """One 20 ms frame of s16le stereo PCM -> a 240-byte packet."""
        n = self._lib.opus_encode(self._enc, pcm, P.AUDIO_FRAME_SAMPLES, self._out, P.AUDIO_PACKET_BYTES)
        if n < 0:
            raise RuntimeError(f"opus_encode failed ({n})")
        # CBR gives exactly 240; pad anything shorter the way the console pads silence.
        return self._out.raw[:n].ljust(P.AUDIO_PACKET_BYTES, b"\x00")

    def close(self) -> None:
        if self._enc:
            self._lib.opus_encoder_destroy(self._enc)
            self._enc = None


class VirtualSpeaker:
    """A module-pipe-sink output whose 48 kHz stereo s16le PCM we read."""

    def __init__(self, sink_name: str, description: str) -> None:
        self._dir = tempfile.mkdtemp(prefix="ngc-headphones-")
        self.fifo = os.path.join(self._dir, "pcm")
        os.mkfifo(self.fifo)
        # Open our end first (non-blocking) so the sink can open the writer.
        self.fd = os.open(self.fifo, os.O_RDONLY | os.O_NONBLOCK)
        self.module_id: Optional[str] = None
        desc = description.replace(" ", "\\ ")
        out = subprocess.run(
            ["pactl", "load-module", "module-pipe-sink",
             f"sink_name={sink_name}", f"file={self.fifo}",
             "format=s16le", f"rate={P.AUDIO_SAMPLE_RATE}", f"channels={P.AUDIO_CHANNELS}",
             f"sink_properties=device.description={desc}"],
            capture_output=True, text=True, timeout=5,
        )
        if out.returncode != 0:
            self.close()
            raise RuntimeError(out.stderr.strip() or "pactl load-module failed")
        self.module_id = out.stdout.strip()
        logger.info("virtual headphones ready: %s (module %s)", description, self.module_id)

    def close(self) -> None:
        if self.module_id:
            subprocess.run(["pactl", "unload-module", self.module_id], capture_output=True, timeout=5)
            self.module_id = None
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None
        try:
            Path(self.fifo).unlink(missing_ok=True)
            os.rmdir(self._dir)
        except OSError:
            pass


class HeadphoneStream:
    """Pipe PCM -> Opus -> the attached controller, one packet every 20 ms.

    Sends nothing while the speaker is idle. Once audio starts it keeps the
    stream continuous (silence fills short gaps, as the console does) until
    IDLE_AFTER_S without new audio."""

    PREBUFFER_FRAMES = 2      # wait for 40 ms before starting, to ride out jitter
    MAX_BUFFER_FRAMES = 10    # cap latency at ~200 ms by dropping the oldest audio
    IDLE_AFTER_S = 1.0

    def __init__(self, speaker: VirtualSpeaker) -> None:
        self._speaker = speaker
        self._encoder = OpusEncoder()
        self._silence = bytes(FRAME_BYTES)
        self._buf = bytearray()
        self._lock = threading.Lock()
        self._send: Optional[Callable[[bytes], None]] = None
        self._running = True
        self._reader = threading.Thread(target=self._read_loop, name="headphones-read", daemon=True)
        self._sender = threading.Thread(target=self._send_loop, name="headphones-send", daemon=True)
        self._reader.start()
        self._sender.start()

    def attach(self, send: Callable[[bytes], None]) -> None:
        """Start sending to `send` (e.g. SwitchController.write_audio_packet)."""
        with self._lock:
            self._send = send

    def detach(self) -> None:
        with self._lock:
            self._send = None

    def _read_loop(self) -> None:
        fd = self._speaker.fd
        while self._running:
            ready, _, _ = select.select([fd], [], [], 0.5)
            if not ready:
                continue
            try:
                data = os.read(fd, 65536)
            except BlockingIOError:
                continue
            except OSError:
                break
            if not data:
                time.sleep(0.01)  # writer closed (sink suspended); wait for it to reopen
                continue
            with self._lock:
                self._buf += data
                excess = len(self._buf) - self.MAX_BUFFER_FRAMES * FRAME_BYTES
                if excess > 0:
                    del self._buf[:excess - excess % 4]

    def _send_loop(self) -> None:
        active = False
        last_audio = 0.0
        warned = False
        next_t = time.monotonic()
        while self._running:
            now = time.monotonic()
            with self._lock:
                send = self._send
                have = len(self._buf) // FRAME_BYTES
                frame = None
                if have >= (1 if active else self.PREBUFFER_FRAMES):
                    frame = bytes(self._buf[:FRAME_BYTES])
                    del self._buf[:FRAME_BYTES]
            if frame is not None:
                active, last_audio = True, now
            elif active and now - last_audio > self.IDLE_AFTER_S:
                active = False
            if active and send is not None:
                try:
                    send(self._encoder.encode(frame or self._silence))
                    warned = False
                except Exception as exc:  # noqa: BLE001
                    if not warned:
                        warned = True
                        logger.warning("headphone audio write failed: %s", exc)
            next_t += FRAME_S
            delay = next_t - time.monotonic()
            if delay < -0.1:
                next_t = time.monotonic()  # fell far behind (e.g. suspend): resync
            elif delay > 0:
                time.sleep(delay)

    def close(self) -> None:
        self._running = False
        self.detach()
        self._sender.join(timeout=1)
        self._reader.join(timeout=1)
        self._encoder.close()
