"""Which input reports a Pro Controller 2 uses, and the gyro they give.

Run with: python -m pytest tests
"""

import struct
from types import SimpleNamespace

import pytest

from ngc import imu_bias
from ngc import protocol as P
from ngc.device import SwitchController

NORMAL, EXT = 0x10, 0x20


@pytest.fixture
def ctrl(monkeypatch, tmp_path):
    monkeypatch.setattr(imu_bias, "BIAS_PATH", tmp_path / "bias.json")
    monkeypatch.setattr(imu_bias, "CONFIG_DIR", tmp_path)
    c = SwitchController("AA:BB:CC:DD:EE:FF", "00:00:00:00:00:00")
    c.info = SimpleNamespace(product_id=P.PRO_CONTROLLER2_PID)
    c.MOTION_START_S = 0
    c.h_input, c.h_input_cccd = c._normal = (NORMAL, NORMAL + 1)
    c._ext = SimpleNamespace(value_handle=EXT, cccd_handle=EXT + 1)
    c.log = []
    c.att.subscribe = lambda handle, on=True: c.log.append((handle, on))
    c.enable_features = lambda flags: c.log.append("features")
    c.gyros = []
    c.input_callback = lambda _, report: c.gyros.append(tuple(report.gyro))
    return c


def _normal(gyro, accel=(0, 0, 4096)):
    data = bytearray(63)
    data[0x30:0x3C] = struct.pack("<6h", *accel, *gyro)
    return bytes(data)


def _ext_without_gyro():
    data = bytearray(112)
    data[P.EXT_MOTION_LEN_OFFSET] = 30
    data[P.EXT_MOTION_LEN_OFFSET + 1 + 3] = P.MOTION_BLOCK_STATE_ACCEL
    return bytes(data)


def test_switches_both_ways_mid_session(ctrl):
    ctrl.set_extended(True)
    assert ctrl.extended and ctrl.h_input == EXT
    # The mic needs the features sent while both are subscribed.
    assert ctrl.log == [(EXT + 1, True), "features", (NORMAL + 1, False)]
    ctrl.log.clear()
    ctrl.set_extended(False)
    assert not ctrl.extended and ctrl.h_input == NORMAL
    assert ctrl.log == [(NORMAL + 1, True), "features", (EXT + 1, False)]
    ctrl.log.clear()
    ctrl.set_extended(False)
    assert ctrl.log == []
    ctrl.info.product_id = P.JOYCON2_LEFT_PID
    ctrl.set_extended(True)
    assert ctrl.log == []


def test_normal_reports_carry_fast_gyro(ctrl):
    ctrl._on_notification(NORMAL, _normal((30000, -30000, 5)))
    assert ctrl.gyros == [(30000, -30000, 5)]


def test_a_frozen_gyro_is_not_taken_as_the_resting_offset(ctrl):
    ctrl.set_extended(True)
    ctrl._ext_gyro = (-62, 67, 72)
    for _ in range(400):
        ctrl._on_notification(EXT, _ext_without_gyro())
    assert ctrl.gyro_bias.bias == (0.0, 0.0, 0.0)
    # Real readings at rest still are.
    ctrl.set_extended(False)
    for _ in range(imu_bias.WINDOW):
        ctrl._on_notification(NORMAL, _normal((3, -4, 5)))
    assert ctrl.gyro_bias.bias == (3.0, -4.0, 5.0)
