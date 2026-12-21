"""Switch 2 BLE controller protocol: identifiers, GATT UUIDs, commands, and
input-report parsing.

Protocol knowledge distilled from:
  - Nadeflore/switch2-controllers (GATT UUIDs, command framing, report layout)
  - ndeadly's switch2 input viewer (GameCube analog-trigger specifics)
  - bitaxislabs Switch 2 BLE protocol writeup

This module is transport-agnostic and has no Bluetooth or OS dependencies so it
can be unit-tested anywhere.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

# --------------------------------------------------------------------------- #
# Controller identification                                                    #
# --------------------------------------------------------------------------- #

NINTENDO_VENDOR_ID = 0x057E
# BLE advertising manufacturer-data company id used by Switch 2 controllers.
NINTENDO_COMPANY_ID = 0x0553

JOYCON2_RIGHT_PID = 0x2066
JOYCON2_LEFT_PID = 0x2067
PRO_CONTROLLER2_PID = 0x2069
NSO_GAMECUBE_PID = 0x2073

CONTROLLER_NAMES = {
    JOYCON2_RIGHT_PID: "Joy-Con 2 (Right)",
    JOYCON2_LEFT_PID: "Joy-Con 2 (Left)",
    PRO_CONTROLLER2_PID: "Pro Controller 2",
    NSO_GAMECUBE_PID: "NSO GameCube Controller",
}

SUPPORTED_PIDS = set(CONTROLLER_NAMES)

# Controllers with true HD-rumble linear actuators. The NSO GameCube pad does
# NOT have one (writing its motor characteristic powers it off), so it uses the
# built-in vibration presets instead.
HD_RUMBLE_PIDS = {JOYCON2_RIGHT_PID, JOYCON2_LEFT_PID, PRO_CONTROLLER2_PID}

# Only the GameCube pad exposes true analog L/R triggers in the input report.
# Everything else reports ZL/ZR as digital buttons.
ANALOG_TRIGGER_PIDS = {NSO_GAMECUBE_PID}


def has_hd_rumble(pid: int) -> bool:
    return pid in HD_RUMBLE_PIDS


def has_analog_triggers(pid: int) -> bool:
    return pid in ANALOG_TRIGGER_PIDS


JOYCON2_PIDS = {JOYCON2_LEFT_PID, JOYCON2_RIGHT_PID}


def is_joycon(pid: int) -> bool:
    return pid in JOYCON2_PIDS

# --------------------------------------------------------------------------- #
# GATT characteristic UUIDs                                                     #
# --------------------------------------------------------------------------- #

INPUT_REPORT_UUID = "ab7de9be-89fe-49ad-828f-118f09df7fd2"
COMMAND_WRITE_UUID = "649d4ac9-8eb7-4e6c-af44-1ea54fe5f005"
COMMAND_RESPONSE_UUID = "c765a961-d9d8-4d36-a20a-5315b111836a"

VIBRATION_WRITE_PRO_CONTROLLER_UUID = "cc483f51-9258-427d-a939-630c31f72b05"
VIBRATION_WRITE_JOYCON_R_UUID = "fa19b0fb-cd1f-46a7-84a1-bbb09e00c149"
VIBRATION_WRITE_JOYCON_L_UUID = "289326cb-a471-485d-a8f4-240c14f18241"


# Pro Controller 2 headphone output (3.5 mm jack), from sniffing a Switch 2
# console (see docs/headset-audio.md): the console sends its audio setup
# commands on a second command characteristic and streams Opus to the
# second "vibration" one.
COMMAND2_WRITE_UUID = "3dacbc7e-6955-40b5-8eaf-6f9809e8b380"
AUDIO_OUT_UUID = "cc483f51-9258-427d-a939-630c31f72b06"


def vibration_uuid_for(pid: int) -> str:
    """Return the HD-rumble characteristic UUID for a controller PID."""
    if pid == JOYCON2_LEFT_PID:
        return VIBRATION_WRITE_JOYCON_L_UUID
    if pid == JOYCON2_RIGHT_PID:
        return VIBRATION_WRITE_JOYCON_R_UUID
    # Pro Controller 2 and the GameCube pad share the "pro" vibration char.
    return VIBRATION_WRITE_PRO_CONTROLLER_UUID

# --------------------------------------------------------------------------- #
# Commands / subcommands                                                        #
# --------------------------------------------------------------------------- #

COMMAND_LEDS = 0x09
SUBCOMMAND_LEDS_SET_PLAYER = 0x07

COMMAND_VIBRATION = 0x0A
SUBCOMMAND_VIBRATION_PLAY_PRESET = 0x02

# NSO GameCube pad built-in haptic clips (no HD motor — preset IDs only).
# Verified on hardware: 3=softest, 1=medium, 2=strongest.
GC_VIBRATION_PRESET_STRONG = 0x02
GC_VIBRATION_PRESET_MEDIUM = 0x01
GC_VIBRATION_PRESET_SOFT = 0x03

COMMAND_MEMORY = 0x02
SUBCOMMAND_MEMORY_READ = 0x04

COMMAND_PAIR = 0x15
SUBCOMMAND_PAIR_SET_MAC = 0x01
SUBCOMMAND_PAIR_LTK1 = 0x04
SUBCOMMAND_PAIR_LTK2 = 0x02
SUBCOMMAND_PAIR_FINISH = 0x03

# Fixed LTK halves the Switch 2 protocol expects during bonding (each prefixed
# with a 0x00 byte). The controller stores the host address + this key so it can
# reconnect to us without re-entering pairing mode.
PAIR_LTK1 = bytes([0x00, 0xEA, 0xBD, 0x47, 0x13, 0x89, 0x35, 0x42, 0xC6, 0x79, 0xEE, 0x07, 0xF2, 0x53, 0x2C, 0x6C, 0x31])
PAIR_LTK2 = bytes([0x00, 0x40, 0xB0, 0x8A, 0x5F, 0xCD, 0x1F, 0x9B, 0x41, 0x12, 0x5C, 0xAC, 0xC6, 0x3F, 0x38, 0xA0, 0x73])


def mac_to_le_bytes(mac: str) -> bytes:
    """Return a 6-byte little-endian representation of a MAC string."""
    return bytes.fromhex(mac.replace(":", ""))[::-1]


def mac_to_int(mac: str) -> int:
    """Return the host MAC as a big-endian integer (Switch 2 reconnect field)."""
    return int.from_bytes(bytes(int(b, 16) for b in mac.split(":")), "big")


def reconnect_mac_from_advertisement(adv) -> Optional[int]:
    """Parse the bonded-host MAC embedded in a Switch 2 advertisement.

    Returns 0 when the controller is in pairing mode, otherwise the host MAC it
    will wake for (big-endian integer, same encoding as ``mac_to_int``).
    """
    manu = getattr(adv, "manufacturer_data", {}).get(NINTENDO_COMPANY_ID)
    if not manu or len(manu) < 16:
        return None
    return decodeu(manu[10:16])

COMMAND_FEATURE = 0x0C
SUBCOMMAND_FEATURE_INIT = 0x02
SUBCOMMAND_FEATURE_ENABLE = 0x04

# Host/session control — Switch-family HCI power states (sleep / reconnect).
COMMAND_HOST = 0x01
SUBCOMMAND_HOST_HCI_STATE = 0x06
HCI_STATE_SLEEP = 0x00

FEATURE_MOTION = 0x04
FEATURE_MOUSE = 0x10
FEATURE_MAGNETOMETER = 0x80

# Headphone output, in the order a Switch 2 console sends it: query (reply
# not decoded), enable, a setting of 7 (probably volume; unconfirmed) and the
# stream format. The last two go to COMMAND2_WRITE_UUID.
COMMAND_AUDIO = 0x18
SUBCOMMAND_AUDIO_QUERY = 0x01
SUBCOMMAND_AUDIO_SETTING = 0x03
SUBCOMMAND_AUDIO_ENABLE = 0x04
AUDIO_SETTING_CONSOLE = 0x07
COMMAND_AUDIO_STREAM = 0x17
SUBCOMMAND_AUDIO_STREAM_FORMAT = 0x02

# Stream format: Opus, 48 kHz stereo, 20 ms CELT frames at a constant 240
# bytes (96 kbps). Each packet goes out as two writes 5 ms apart:
# 00 | 04 | 0x78 | first 120 bytes, then 00 | 02 | 0x78 | last 120 bytes.
AUDIO_SAMPLE_RATE = 48000
AUDIO_CHANNELS = 2
AUDIO_FRAME_SAMPLES = 960
AUDIO_PACKET_BYTES = 240
AUDIO_CHUNK_FIRST = 0x04
AUDIO_CHUNK_SECOND = 0x02


def audio_stream_format() -> bytes:
    """Payload for COMMAND_AUDIO_STREAM / SUBCOMMAND_AUDIO_STREAM_FORMAT."""
    return (AUDIO_SAMPLE_RATE.to_bytes(4, "little") + AUDIO_CHANNELS.to_bytes()
            + AUDIO_PACKET_BYTES.to_bytes(2, "little"))


def audio_chunks(packet: bytes) -> tuple[bytes, bytes]:
    """Split one 240-byte Opus packet into the two AUDIO_OUT writes."""
    if len(packet) != AUDIO_PACKET_BYTES:
        raise ValueError(f"audio packet must be {AUDIO_PACKET_BYTES} bytes, got {len(packet)}")
    half = AUDIO_PACKET_BYTES // 2
    return (bytes([0x00, AUDIO_CHUNK_FIRST, half]) + packet[:half],
            bytes([0x00, AUDIO_CHUNK_SECOND, half]) + packet[half:])

# --------------------------------------------------------------------------- #
# Controller memory addresses                                                   #
# --------------------------------------------------------------------------- #

ADDRESS_CONTROLLER_INFO = 0x00013000
CALIBRATION_JOYSTICK_1 = 0x000130A8
CALIBRATION_JOYSTICK_2 = 0x000130E8
CALIBRATION_USER_JOYSTICK_1 = 0x001FC042
CALIBRATION_USER_JOYSTICK_2 = 0x001FC062
# GameCube analog-trigger calibration (2 bytes: left neutral, right neutral).
CALIBRATION_GC_TRIGGERS = 0x00013140

# Player-LED bit patterns matching the Switch, for up to 8 players.
LED_PATTERN = {1: 0x01, 2: 0x03, 3: 0x07, 4: 0x0F, 5: 0x09, 6: 0x05, 7: 0x0D, 8: 0x06}

# Default GameCube trigger neutral when factory calibration is unreadable
# (value from BlueRetro: neutral ~30, full press ~195/255).
GC_TRIGGER_DEFAULT_NEUTRAL = 30
# Post-calibration deadzone and full-click threshold (reference implementations).
GC_TRIGGER_DEADZONE = 35
GC_TRIGGER_CLICK_THRESHOLD = 209

# --------------------------------------------------------------------------- #
# Button bitmask (32-bit LE, report bytes [4:8])                                #
#
# Shared across Pro / Joy-Con / GameCube BLE reports (Nadeflore, bitaxislabs).
# On the NSO GameCube pad specifically:
#   ZR (0x80) = physical Z button
#   R  (0x40) = R trigger digital full-click
#   ZL (0x00800000) = physical ZL mirror button
#   L  (0x00400000) = L trigger digital full-click
# --------------------------------------------------------------------------- #

SWITCH_BUTTONS = {
    "Y": 0x00000001,
    "X": 0x00000002,
    "B": 0x00000004,
    "A": 0x00000008,
    "SR_R": 0x00000010,
    "SL_R": 0x00000020,
    "R": 0x00000040,
    "ZR": 0x00000080,
    "MINUS": 0x00000100,
    "PLUS": 0x00000200,
    "R_STK": 0x00000400,
    "L_STK": 0x00000800,
    "HOME": 0x00001000,
    "CAPTURE": 0x00002000,
    "C": 0x00004000,
    "DOWN": 0x00010000,
    "UP": 0x00020000,
    "RIGHT": 0x00040000,
    "LEFT": 0x00080000,
    "SR_L": 0x00100000,
    "SL_L": 0x00200000,
    "L": 0x00400000,
    "ZL": 0x00800000,
    "GR": 0x01000000,
    "GL": 0x02000000,
}

# Pro Controller 2 extended (headset) report: 112 bytes on
# 7492866c-...-f9, sent while that characteristic is the input one
# subscribed (see docs/headset-audio.md). Buttons are a 24-bit word at bytes
# 2-4, mapped to the shared names below from a per-button capture; sticks at
# 5-7 / 8-10; mic at 13-64; then a packed motion block (byte 65 = its
# length). Battery comes from the 0-9 level in byte 1.
EXTENDED_INPUT_UUID = "7492866c-ec3e-4619-8258-32755ffcc0f9"

# Packed motion block types (block byte 3), decoded against the normal
# report's raw accel/gyro. Same units and axes as InputReport.accel/gyro.
#   0x0C, 30 bytes: accel X/Y/Z as int32 16.16 at bytes 16/20/24. Bytes 4-15
#        hold a 96-bit motion state that isn't decoded (no gyro here).
#   0x0D, 40 bytes: 12 signed 22-bit fields (8 fraction bits) from bit 40,
#        LSB first: 3 undecoded, accel X/Y/Z, gyro X/Y/Z, accel again. The
#        integer part is 14 bits, so gyro saturates at +-8191 raw (+-500 dps)
#        and accel at +-2 g. About 30% of reports carry this one.
EXT_MOTION_LEN_OFFSET = 65

# Byte 1 is power info (ndeadly): bit 0 external power, bit 1 charging, bits
# 2-5 battery level 0-9. The level is spread over the bridge's empty..full
# range so battery_mv works the same as from the normal report.
EXT_BATTERY_EMPTY_MV = 2950
EXT_BATTERY_FULL_MV = 4200


def extended_battery_mv(power_info: int) -> int:
    level = (power_info >> 2) & 0x0F
    if level > 9:
        return 0
    return round(EXT_BATTERY_EMPTY_MV + level * (EXT_BATTERY_FULL_MV - EXT_BATTERY_EMPTY_MV) / 9)
MOTION_BLOCK_STATE_ACCEL = 0x0C
MOTION_BLOCK_GYRO_ACCEL = 0x0D
_GYRO_BLOCK_ACCEL_BITS = (106, 128, 150)
_GYRO_BLOCK_GYRO_BITS = (172, 194, 216)


def _signed_bits(value: int, offset: int, width: int) -> int:
    x = (value >> offset) & ((1 << width) - 1)
    return x - (1 << width) if x >> (width - 1) else x


def parse_extended_motion(data: bytes) -> tuple[Optional[tuple], Optional[tuple]]:
    """(accel, gyro) from an extended report's motion block; either is None
    when this report's block doesn't carry it."""
    if len(data) <= EXT_MOTION_LEN_OFFSET:
        return None, None
    n = data[EXT_MOTION_LEN_OFFSET]
    block = data[EXT_MOTION_LEN_OFFSET + 1:EXT_MOTION_LEN_OFFSET + 1 + n]
    if len(block) != n or n < 4:
        return None, None
    if n == 30 and block[3] == MOTION_BLOCK_STATE_ACCEL:
        return tuple(round(decodes(block[o:o + 4]) / 65536) for o in (16, 20, 24)), None
    if n == 40 and block[3] == MOTION_BLOCK_GYRO_ACCEL:
        v = decodeu(block)
        accel = tuple(round(_signed_bits(v, o, 22) / 256) for o in _GYRO_BLOCK_ACCEL_BITS)
        gyro = tuple(round(_signed_bits(v, o, 22) / 256) for o in _GYRO_BLOCK_GYRO_BITS)
        return accel, gyro
    return None, None
EXTENDED_BUTTONS = {
    0x000001: "B", 0x000002: "A", 0x000004: "Y", 0x000008: "X",
    0x000010: "R", 0x000020: "ZR", 0x000040: "PLUS", 0x000080: "R_STK",
    0x000100: "DOWN", 0x000200: "RIGHT", 0x000400: "LEFT", 0x000800: "UP",
    0x001000: "L", 0x002000: "ZL", 0x004000: "MINUS", 0x008000: "L_STK",
    0x010000: "HOME", 0x020000: "CAPTURE", 0x040000: "GR", 0x080000: "GL",
    0x100000: "C",
}


def parse_extended_report(data: bytes) -> "InputReport":
    """Parse an extended report. Motion the block doesn't carry reads (0, 0, 0)
    with accel_fresh / gyro_fresh False, so the caller can hold the last value."""
    word = decodeu(data[2:5])
    buttons = 0
    for bit, name in EXTENDED_BUTTONS.items():
        if word & bit:
            buttons |= SWITCH_BUTTONS[name]
    accel, gyro = parse_extended_motion(data)
    return InputReport(
        raw=bytes(data),
        timestamp=data[0],
        buttons=buttons,
        left_stick_raw=get_stick_xy(data[5:8]),
        right_stick_raw=get_stick_xy(data[8:11]),
        battery_mv=extended_battery_mv(data[1]),
        accel=accel or (0, 0, 0),
        gyro=gyro or (0, 0, 0),
        left_trigger_raw=0,
        right_trigger_raw=0,
        accel_fresh=accel is not None,
        gyro_fresh=gyro is not None,
    )


# Which bits of the shared bitmask each Joy-Con 2 half drives (verified from
# raw captures). Bits 29-31 are always set on both halves and carry no input,
# so masking also strips them before two halves are OR'd into one pad.
JOYCON_RIGHT_BUTTONS = sum(SWITCH_BUTTONS[n] for n in (
    "Y", "X", "B", "A", "SR_R", "SL_R", "R", "ZR", "PLUS", "R_STK", "HOME", "C",
))
JOYCON_LEFT_BUTTONS = sum(SWITCH_BUTTONS[n] for n in (
    "MINUS", "L_STK", "CAPTURE", "DOWN", "UP", "RIGHT", "LEFT", "SR_L", "SL_L", "L", "ZL",
))


# --------------------------------------------------------------------------- #
# Helpers                                                                       #
# --------------------------------------------------------------------------- #


def decodeu(data: bytes) -> int:
    return int.from_bytes(data, byteorder="little", signed=False)


def decodes(data: bytes) -> int:
    return int.from_bytes(data, byteorder="little", signed=True)


def to_hex(buffer: bytes) -> str:
    return " ".join(f"{b:02x}" for b in buffer)


def get_stick_xy(data: bytes) -> tuple[int, int]:
    """Decode 3 packed bytes into two 12-bit (0..4095) stick axis values."""
    value = decodeu(data)
    return value & 0xFFF, value >> 12


def reverse_bits(n: int, no_of_bits: int) -> int:
    result = 0
    for _ in range(no_of_bits):
        result = (result << 1) | (n & 1)
        n >>= 1
    return result


# --------------------------------------------------------------------------- #
# Calibration                                                                   #
# --------------------------------------------------------------------------- #


@dataclass
class StickCalibration:
    center: tuple[int, int]
    max: tuple[int, int]
    min: tuple[int, int]

    @classmethod
    def from_bytes(cls, data: bytes) -> "StickCalibration":
        return cls(
            center=get_stick_xy(data[0:3]),
            max=get_stick_xy(data[3:6]),
            min=get_stick_xy(data[6:9]),
        )

    @staticmethod
    def _axis(raw: int, center: int, max_abs: int, min_abs: int, deadzone: int) -> float:
        signed = raw - center
        if signed > deadzone:
            return min(signed / max_abs, 1.0) if max_abs else 0.0
        if signed < -deadzone:
            return -min(-signed / min_abs, 1.0) if min_abs else 0.0
        return 0.0

    def apply(self, raw: tuple[int, int], deadzone: int = 0) -> tuple[float, float]:
        return (
            self._axis(raw[0], self.center[0], self.max[0], self.min[0], deadzone),
            self._axis(raw[1], self.center[1], self.max[1], self.min[1], deadzone),
        )


def normalize_trigger(raw: int, neutral: int) -> int:
    """Normalize a raw 0..255 analog-trigger reading to 0..255 using its
    neutral (rest) value as the zero point."""
    if neutral >= 255:
        return 0
    val = (raw - neutral) * 255 // (255 - neutral)
    return apply_trigger_deadzone(val, GC_TRIGGER_DEADZONE)


def apply_trigger_deadzone(value: int, deadzone: int = GC_TRIGGER_DEADZONE) -> int:
    """Zero small trigger noise and snap to full scale past the click threshold."""
    if value <= deadzone:
        return 0
    if value >= GC_TRIGGER_CLICK_THRESHOLD:
        return 255
    span = GC_TRIGGER_CLICK_THRESHOLD - deadzone
    if span <= 0:
        return 255
    scaled = (value - deadzone) * 255 // span
    return max(0, min(255, scaled))


# --------------------------------------------------------------------------- #
# Controller info                                                               #
# --------------------------------------------------------------------------- #


@dataclass
class ControllerInfo:
    serial_number: str
    vendor_id: int
    product_id: int
    colors: tuple[bytes, bytes, bytes, bytes]

    @classmethod
    def from_bytes(cls, data: bytes) -> "ControllerInfo":
        return cls(
            serial_number=data[2:16].decode(errors="replace").rstrip("\x00"),
            vendor_id=decodeu(data[18:20]),
            product_id=decodeu(data[20:22]),
            colors=(data[25:28], data[28:31], data[31:34], data[34:37]),
        )

    @property
    def name(self) -> str:
        return CONTROLLER_NAMES.get(self.product_id, f"Switch 2 Controller {self.product_id:#06x}")


# --------------------------------------------------------------------------- #
# Input report                                                                  #
# --------------------------------------------------------------------------- #


@dataclass
class InputReport:
    """Parsed 63-byte input report (INPUT_REPORT characteristic)."""

    raw: bytes
    timestamp: int
    buttons: int
    left_stick_raw: tuple[int, int]
    right_stick_raw: tuple[int, int]
    battery_mv: int
    accel: tuple[int, int, int]
    gyro: tuple[int, int, int]
    left_trigger_raw: int
    right_trigger_raw: int
    # Extra fields (layout from TommyWabg/Switch2Connect, checked against our
    # captures): Joy-Con optical sensor surface roughness and lift-off
    # distance (~3080 held up, ~130-160 on a surface), magnetometer (needs
    # FEATURE_MAGNETOMETER), battery current and temperature. Not meaningful
    # on the NSO GameCube pad.
    mouse_roughness: int = 0
    mouse_distance: int = 0
    magnetometer: tuple[int, int, int] = (0, 0, 0)
    battery_current_raw: int = 0
    temperature_c: float = 0.0
    # False when an extended report's motion block didn't carry this value.
    accel_fresh: bool = True
    gyro_fresh: bool = True

    @classmethod
    def parse(cls, data: bytes) -> "InputReport":
        return cls(
            raw=bytes(data),
            timestamp=decodeu(data[0:4]),
            buttons=decodeu(data[4:8]),
            left_stick_raw=get_stick_xy(data[10:13]),
            right_stick_raw=get_stick_xy(data[13:16]),
            battery_mv=decodeu(data[0x1F:0x21]),
            accel=(decodes(data[0x30:0x32]), decodes(data[0x32:0x34]), decodes(data[0x34:0x36])),
            gyro=(decodes(data[0x36:0x38]), decodes(data[0x38:0x3A]), decodes(data[0x3A:0x3C])),
            left_trigger_raw=data[0x3C] if len(data) > 0x3C else 0,
            right_trigger_raw=data[0x3D] if len(data) > 0x3D else 0,
            mouse_roughness=decodeu(data[20:22]),
            mouse_distance=decodeu(data[22:24]),
            magnetometer=(decodes(data[25:27]), decodes(data[27:29]), decodes(data[29:31])),
            battery_current_raw=decodes(data[33:35]),
            # Signed: unsigned (as in Switch2Connect) gave ~540 C on Joy-Cons.
            temperature_c=round(25 + decodes(data[46:48]) / 127, 1),
        )

    def pressed(self) -> list[str]:
        return [name for name, mask in SWITCH_BUTTONS.items() if self.buttons & mask]


# --------------------------------------------------------------------------- #
# Vibration                                                                     #
# --------------------------------------------------------------------------- #


@dataclass
class VibrationData:
    lf_freq: int = 0x0E1
    lf_en_tone: bool = False
    lf_amp: int = 0x000
    hf_freq: int = 0x1E1
    hf_en_tone: bool = False
    hf_amp: int = 0x000

    def to_bytes(self) -> bytes:
        value = 0
        value |= self.lf_freq & 0x1FF
        value |= int(self.lf_en_tone) << 9
        value |= (self.lf_amp & 0x3FF) << 10
        value |= (self.hf_freq & 0x1FF) << 20
        value |= int(self.hf_en_tone) << 29
        value |= (self.hf_amp & 0x3FF) << 30
        return value.to_bytes(length=5, byteorder="little")


def build_command(command_id: int, subcommand_id: int, data: bytes = b"") -> bytes:
    """Frame a controller command (the shared 0x91 protocol)."""
    return (
        command_id.to_bytes()
        + b"\x91\x01"
        + subcommand_id.to_bytes()
        + b"\x00"
        + len(data).to_bytes()
        + b"\x00\x00"
        + data
    )
