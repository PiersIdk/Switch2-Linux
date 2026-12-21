"""Finding libopus: the app's own copy if it came with one, else the system's."""

from __future__ import annotations

import ctypes
import ctypes.util
import sys
from pathlib import Path


def load_opus() -> ctypes.CDLL:
    bundled = Path(sys.prefix) / "lib/libopus.so.0"
    if bundled.exists():
        return ctypes.CDLL(str(bundled))
    return ctypes.CDLL(ctypes.util.find_library("opus") or "libopus.so.0")
