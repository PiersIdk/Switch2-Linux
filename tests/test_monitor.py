"""Streaming sticks to the settings app's preview.

Run with: python -m pytest tests
"""

import json
import socket
import time

import pytest

from ngc import protocol as P
from ngc.device import SwitchController
from ngc.monitor import SAMPLE, VALID_S, StickMonitor

MAC = "AA:BB:CC:DD:EE:FF"


def test_sends_sticks_before_the_deadzone_and_expires(tmp_path):
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    sock.setblocking(False)
    path = str(tmp_path / "s")
    sock.bind(path)
    monitor = StickMonitor()
    monitor.handle_request(json.dumps({"controller": MAC.lower(), "socket": path}).encode(), 100.0)
    assert monitor.sender_for("11:11:11:11:11:11", 101.0) is None
    assert monitor.sender_for(MAC, 100.0 + VALID_S) is None

    ctrl = SwitchController(MAC, "00:00:00:00:00:00")
    ctrl.left_calib = ctrl.right_calib = P.StickCalibration((2000, 2000), (1000, 1000), (1000, 1000))
    ctrl.stick_deadzones = (0.5, 0.0)
    ctrl.stick_monitor = monitor.sender_for(MAC, 101.0)
    report = P.InputReport.parse(bytes(63))
    report.left_stick_raw, report.right_stick_raw = (2400, 2000), (2000, 1500)
    left, right, _, _ = ctrl.calibrated_input(report)
    assert left == (0.0, 0.0)
    assert SAMPLE.unpack(sock.recv(64)) == pytest.approx((0, 0.4, 0.0, 0.0, -0.5, 0, 0))

    for _ in range(50):  # reports come far faster than the preview needs
        ctrl.calibrated_input(report)
    with pytest.raises(BlockingIOError):
        sock.recv(64)
    sock.close()
    time.sleep(0.05)
    ctrl.calibrated_input(report)  # the app has gone: input carries on


def test_both_halves_of_a_pair(tmp_path):
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    sock.setblocking(False)
    path = str(tmp_path / "s")
    sock.bind(path)
    monitor, other = StickMonitor(), "11:11:11:11:11:11"
    monitor.handle_request(json.dumps({"controller": f"{MAC}+{other}", "socket": path}).encode(), 9.0)
    monitor.sender_for(MAC, 10.0)((0.5, 0.0), (0.0, 0.0))
    monitor.sender_for(other, 10.0)((0.0, 0.0), (0.0, 1.0))  # not held back by the first
    assert SAMPLE.unpack(sock.recv(64)) == (0, 0.5, 0.0, 0.0, 0.0, 0, 0)
    assert SAMPLE.unpack(sock.recv(64)) == (1, 0.0, 0.0, 0.0, 1.0, 0, 0)
    sock.close()


def test_analog_triggers():
    seen = []
    ctrl = SwitchController(MAC, "00:00:00:00:00:00")  # a GameCube pad until identified
    assert ctrl.has_analog_triggers
    ctrl.trigger_neutral = (30, 30)
    ctrl.stick_monitor = lambda left, right, lt, rt: seen.append((lt, rt))
    report = P.InputReport.parse(bytes(63))
    for raw, buttons in ((30, 0), (130, 0), (130, P.SWITCH_BUTTONS["L"])):
        report.left_trigger_raw, report.right_trigger_raw, report.buttons = raw, 30, buttons
        assert ctrl.calibrated_input(report)[2:] == seen[-1]
    (rest, _), (half, _), (click, _) = seen
    assert rest == 0 and 0 < half < 255 and click == 255
    assert {right for _, right in seen} == {0}


def test_bad_requests():
    for raw in (b"x", b"[]", b"{}", b'{"controller": 1, "socket": "x"}', b"\xff"):
        with pytest.raises(ValueError):
            StickMonitor().handle_request(raw, 0.0)
