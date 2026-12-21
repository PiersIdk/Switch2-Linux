"""Pro Controller 2 back buttons (GL / GR) assigned to other buttons.

Unassigned, GL and GR are their own keys on the virtual pad (paddles, see
gamepad.PRO2_BUTTON_MAP). Assigned, the bridge presses the chosen button
instead - so it works the same in games, Steam and the TV launcher - and the
paddle key itself stays up.

A request "set GL A" assigns directly. Otherwise assigning is done by
pressing the button: a request ("assign GL", "assign GR",
"clear GL", "clear GR" or "clear" for both, written to BACK_BUTTON_REQUEST_PATH by e.g. the TV launcher) arms
a capture, and the next button pressed on any Pro Controller 2 within
CAPTURE_S becomes the assignment. Pressing the back button being assigned
cancels. While capturing (and until every button is released afterwards) the
Pro 2's buttons and sticks are held off the virtual pad, so the press that
picks a button doesn't also act on whatever is on screen.

The assignments are saved in config (pro2_back_buttons) and apply to every
Pro Controller 2.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Optional

from . import protocol as P

logger = logging.getLogger(__name__)

CAPTURE_S = 5.0
BACK_BUTTONS = ("GL", "GR")

# Buttons a back button can stand in for, in the order a capture checks them
# when several go down in the same report.
ASSIGNABLE = (
    "A", "B", "X", "Y", "L", "R", "ZL", "ZR", "PLUS", "MINUS",
    "L_STK", "R_STK", "UP", "DOWN", "LEFT", "RIGHT", "HOME", "CAPTURE", "C",
)

# Real buttons only. The report's button word can carry other bits that stay
# set (see filter), which must not count as a button still held down.
KNOWN_BUTTONS = sum(P.SWITCH_BUTTONS.values())


class BackButtons:
    def __init__(self, config, on_change: Optional[Callable[[], None]] = None):
        self.config = config
        self._on_change = on_change  # e.g. republish state.json straight away
        self._lock = threading.Lock()
        self.capturing: str = ""          # "GL" / "GR" while armed
        self._deadline = 0.0
        self._held = 0                    # buttons down when the capture armed
        self._swallow = False             # hold buttons off until all released
        self.blocking = False             # set by filter(): hold sticks off too
        self.result: str = ""             # last outcome, for the launcher

    @property
    def assignments(self) -> dict:
        return {k: v for k, v in (self.config.pro2_back_buttons or {}).items()
                if k in BACK_BUTTONS and v in ASSIGNABLE}

    def handle_request(self, request: str) -> None:
        parts = request.split()
        if parts and parts[0] == "clear" and all(p in BACK_BUTTONS for p in parts[1:]):
            which = parts[1:] or list(BACK_BUTTONS)
            with self._lock:
                self.capturing = ""
                self.config.pro2_back_buttons = {
                    k: v for k, v in self.assignments.items() if k not in which}
                self.config.save()
                self.result = (f"{which[0]} cleared." if len(which) == 1
                               else "Back buttons cleared.")
            logger.info("back buttons cleared: %s", ", ".join(which))
        elif (len(parts) == 3 and parts[0] == "set" and parts[1] in BACK_BUTTONS
              and parts[2] in ASSIGNABLE):
            # Assign directly (a GUI's drop-down) instead of by pressing.
            back, target = parts[1], parts[2]
            with self._lock:
                self.capturing = ""
                self.config.pro2_back_buttons = {**self.assignments, back: target}
                self.config.save()
                self.result = f"{back} now acts as {target}."
            logger.info("back button %s -> %s", back, target)
        elif len(parts) == 2 and parts[0] == "assign" and parts[1] in BACK_BUTTONS:
            with self._lock:
                self.capturing = parts[1]
                self._deadline = time.monotonic() + CAPTURE_S
                self._held = -1  # taken from the first report after arming
                self.result = ""
            logger.info("back button %s: waiting %.0fs for a button", parts[1], CAPTURE_S)
        else:
            return
        self._changed()

    def tick(self, now: float) -> None:
        """End a capture nobody answered."""
        with self._lock:
            if not self.capturing or now < self._deadline:
                return
            self.result = f"No button pressed — {self.capturing} unchanged."
            logger.info("back button %s: capture timed out", self.capturing)
            self.capturing = ""
        self._changed()

    def filter(self, buttons: int) -> int:
        """Feed one Pro 2 report's buttons; returns the buttons to put on the
        virtual pad (remapped, or none while capturing)."""
        finished = False
        out = 0
        # A stray non-button bit would otherwise keep _swallow on for good and
        # leave the controller dead after a capture.
        buttons &= KNOWN_BUTTONS
        with self._lock:
            self.blocking = True
            if self.capturing:
                if self._held == -1:
                    self._held = buttons
                pressed = buttons & ~self._held
                self._held &= buttons  # a released button can count next time
                if pressed:
                    finished = self._capture(pressed)
                    self._swallow = True
            elif self._swallow and buttons:
                pass
            else:
                self._swallow = False
                self.blocking = False
                out = buttons
                for back, target in self.assignments.items():
                    bit = P.SWITCH_BUTTONS[back]
                    if out & bit:
                        out = (out & ~bit) | P.SWITCH_BUTTONS[target]
        if finished:
            self._changed()
        return out

    def _capture(self, pressed: int) -> bool:
        back = self.capturing
        if pressed & P.SWITCH_BUTTONS[back]:
            self.result = f"Cancelled — {back} unchanged."
        else:
            target = next((n for n in ASSIGNABLE if pressed & P.SWITCH_BUTTONS[n]), None)
            if target is None:  # only the other back button: keep waiting
                return False
            self.config.pro2_back_buttons = {**self.assignments, back: target}
            self.config.save()
            self.result = f"{back} now acts as {target}."
            logger.info("back button %s -> %s", back, target)
        self.capturing = ""
        return True

    def _changed(self) -> None:
        if self._on_change is not None:
            try:
                self._on_change()
            except Exception as exc:  # noqa: BLE001
                logger.debug("back button state publish failed: %s", exc)
