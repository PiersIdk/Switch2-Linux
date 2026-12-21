"""High-level Switch 2 controller built on the raw L2CAP ATT client.

Supports the NSO GameCube pad, Pro Controller 2, and Joy-Con 2. The connect
handshake discovers the GATT layout dynamically (so handles need not be
hard-coded per model), reads calibration, decodes input reports, and exposes
LED / vibration control.

Per-model differences handled here:
  * Triggers   - GameCube has true analog L/R; others report digital ZL/ZR.
  * Vibration  - GameCube has no HD actuator (uses safe presets); Pro / Joy-Con
                 drive the real HD-rumble characteristic.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Optional

from . import att
from . import protocol as P
from .imu_bias import GyroBias
from .settings import radial_deadzone

logger = logging.getLogger(__name__)

# Fallback handles for the NSO GameCube pad if dynamic discovery fails. Other
# models resolve their handles via discovery (see _resolve_handles).
DEFAULT_HANDLE_INPUT_REPORT = 0x000A
DEFAULT_HANDLE_INPUT_REPORT_CCCD = 0x000B
DEFAULT_HANDLE_VIBRATION = 0x0012
DEFAULT_HANDLE_COMMAND_WRITE = 0x0014
DEFAULT_HANDLE_COMMAND_RESPONSE = 0x001A
DEFAULT_HANDLE_COMMAND_RESPONSE_CCCD = 0x001B

InputCallback = Callable[["SwitchController", P.InputReport], None]

# GATT layout is static per physical controller for the life of its firmware,
# and re-walking it (discover_all) is the slowest part of the post-connect
# handshake. Cache it by MAC so reconnects within this process (sleep/wake,
# idle-scan re-pair) skip discovery; initialize() re-discovers automatically
# if a cached handle ever turns out stale.
_HANDLE_CACHE: dict[str, dict[str, "att.Characteristic"]] = {}


class SwitchController:
    def __init__(self, mac: str, adapter: str):
        self.mac = mac
        self.adapter = adapter
        self.att = att.ATTClient(mac, adapter, dst_type=att.LE_PUBLIC)
        self.info: Optional[P.ControllerInfo] = None
        self.left_calib: Optional[P.StickCalibration] = None
        self.right_calib: Optional[P.StickCalibration] = None
        self.trigger_neutral = (P.GC_TRIGGER_DEFAULT_NEUTRAL, P.GC_TRIGGER_DEFAULT_NEUTRAL)
        # Left / right radial deadzones as 0..1 of full tilt (set by the bridge
        # from config's stick_deadzone_* and updated live, see settings.py).
        self.stick_deadzones: tuple[float, float] = (0.0, 0.0)
        # Called with both sticks before the deadzone and both triggers, while the settings app is
        # showing them (see monitor.py).
        self.stick_monitor: Optional[Callable] = None
        self.battery_mv: Optional[int] = None
        # Latest extras from the normal report (see InputReport): battery
        # current (raw, sign/scale unconfirmed), temperature, magnetometer.
        self.battery_current_raw: Optional[int] = None
        self.temperature_c: Optional[float] = None
        self.magnetometer: tuple[int, int, int] = (0, 0, 0)

        # Resolved GATT handles (start with GameCube defaults, refined by discovery).
        self.h_input = DEFAULT_HANDLE_INPUT_REPORT
        self.h_input_cccd = DEFAULT_HANDLE_INPUT_REPORT_CCCD
        self.h_cmd_write = DEFAULT_HANDLE_COMMAND_WRITE
        self.h_cmd_resp = DEFAULT_HANDLE_COMMAND_RESPONSE
        self.h_cmd_resp_cccd = DEFAULT_HANDLE_COMMAND_RESPONSE_CCCD
        self.h_vibration = DEFAULT_HANDLE_VIBRATION
        # Pro Controller 2 headphone output; 0 until discovery finds them.
        self.h_cmd2_write = 0
        self.h_audio_out = 0

        self._cmd_lock = threading.Lock()
        self._cmd_event = threading.Event()
        self._cmd_response: Optional[bytes] = None
        self._vibration_packet_id = 0
        self._last_rumble_ts = 0.0
        self._last_rumble_mag = 0.0

        # HD-rumble worker (Pro / Joy-Con only): keeps re-sending the motor
        # packet so effects sustain for as long as the game holds them.
        self._hd_target: tuple[float, float] = (0.0, 0.0)
        self._hd_run = False
        self._hd_thread: Optional[threading.Thread] = None
        self._hd_dirty = threading.Event()

        self.input_callback: Optional[InputCallback] = None
        self.disconnect_callback: Optional[Callable[[], None]] = None
        self.last_input_at: float = 0.0
        self.last_button_at: float = 0.0
        self._last_buttons: int = 0

        self.gyro_bias = GyroBias(mac)
        # Pro Controller 2: the extended reports carry the headset mic, but
        # less motion (see docs/headset-audio.md), so they're only for when the
        # mic is wanted. Set before initialize(), or use set_extended() after.
        # mic_callback gets each raw report.
        self.want_extended = False
        self.extended = False
        self._normal: tuple = (None, None)   # the normal reports' handle and CCCD
        self._ext: Optional["att.Characteristic"] = None
        self._features = 0
        self._ext_seen = self._ext_gyro_seen = 0
        self.mic_callback: Optional[Callable[[bytes], None]] = None
        # Each extended report carries accel, but only some (~30%, or none at
        # all) carry gyro: hold the last of each until the next one arrives.
        self._ext_accel: tuple = (0, 0, 0)
        self._ext_gyro: tuple = (0, 0, 0)

        self.att.notification_cb = self._on_notification
        self.att.disconnect_cb = self._on_disconnect

    # ------------------------------------------------------------------ #
    # Identity                                                            #
    # ------------------------------------------------------------------ #

    @property
    def product_id(self) -> int:
        return self.info.product_id if self.info else P.NSO_GAMECUBE_PID

    @property
    def has_hd_rumble(self) -> bool:
        return P.has_hd_rumble(self.product_id)

    @property
    def has_analog_triggers(self) -> bool:
        return P.has_analog_triggers(self.product_id)

    @property
    def name(self) -> str:
        return self.info.name if self.info else "Switch 2 Controller"

    # ------------------------------------------------------------------ #
    # Lifecycle                                                           #
    # ------------------------------------------------------------------ #

    def connect(self, timeout: float = 10.0) -> bool:
        ok, _ = self.att.connect(timeout=timeout)
        return ok

    def close(self) -> None:
        self._hd_run = False
        self._hd_dirty.set()
        self.att.close()

    @property
    def is_connected(self) -> bool:
        return self.att.is_connected

    def _resolve_handles(self, *, use_cache: bool = True) -> None:
        """Discover the GATT table and map the characteristics we use by UUID.

        Keeps the GameCube defaults if a characteristic is missing so a partial
        discovery never makes things worse. Reuses a cached table from a prior
        connection to this MAC (see _HANDLE_CACHE) unless use_cache=False."""
        by_uuid = _HANDLE_CACHE.get(self.mac) if use_cache else None
        if by_uuid is None:
            try:
                services = self.att.discover_all()
            except Exception as exc:  # noqa: BLE001
                logger.warning("GATT discovery failed (%s); using default handles", exc)
                return

            by_uuid = {}
            for svc in services:
                for ch in svc.characteristics:
                    by_uuid[ch.uuid] = ch
            _HANDLE_CACHE[self.mac] = by_uuid

        def val(uuid: str, default: int) -> int:
            ch = by_uuid.get(uuid)
            return ch.value_handle if ch else default

        def cccd(uuid: str, default: int) -> int:
            ch = by_uuid.get(uuid)
            return ch.cccd_handle if ch and ch.cccd_handle else default

        self.h_input = val(P.INPUT_REPORT_UUID, self.h_input)
        self.h_input_cccd = cccd(P.INPUT_REPORT_UUID, self.h_input_cccd)
        self.h_cmd_write = val(P.COMMAND_WRITE_UUID, self.h_cmd_write)
        self.h_cmd_resp = val(P.COMMAND_RESPONSE_UUID, self.h_cmd_resp)
        self.h_cmd_resp_cccd = cccd(P.COMMAND_RESPONSE_UUID, self.h_cmd_resp_cccd)
        self.h_cmd2_write = val(P.COMMAND2_WRITE_UUID, 0)
        self.h_audio_out = val(P.AUDIO_OUT_UUID, 0)
        logger.debug(
            "handles input=%#06x/%#06x cmd_w=%#06x cmd_r=%#06x/%#06x",
            self.h_input, self.h_input_cccd, self.h_cmd_write,
            self.h_cmd_resp, self.h_cmd_resp_cccd,
        )
        self._by_uuid = by_uuid

    def _resolve_vibration_handle(self) -> None:
        uuid = P.vibration_uuid_for(self.product_id)
        ch = getattr(self, "_by_uuid", {}).get(uuid)
        if ch:
            self.h_vibration = ch.value_handle
        logger.debug("vibration handle=%#06x (uuid %s)", self.h_vibration, uuid)

    def enable_commands(self) -> None:
        """Subscribe to the command-response characteristic so write_command
        can correlate replies. Required before any command."""
        self.att.subscribe(self.h_cmd_resp_cccd, True)

    def initialize(self, player: int = 1) -> None:
        """Run the full handshake after a successful connect."""
        used_cache = self.mac in _HANDLE_CACHE
        self._resolve_handles()
        try:
            self._retry("enable commands", self.enable_commands)
        except RuntimeError:
            if not used_cache:
                raise
            logger.warning("cached GATT handles for %s look stale; re-discovering", self.mac)
            _HANDLE_CACHE.pop(self.mac, None)
            self._resolve_handles(use_cache=False)
            self._retry("enable commands", self.enable_commands)

        self.info = self._retry("read info", self.read_controller_info)
        logger.info("identified %s serial=%s", self.info.name, self.info.serial_number)
        self._resolve_vibration_handle()

        self._read_calibration()

        self._retry("player LEDs", lambda: self.set_player_leds(player))
        self._retry("vibration test", lambda: self.play_vibration_preset(P.GC_VIBRATION_PRESET_SOFT))
        features = 0x03 | P.FEATURE_MOTION
        if self.product_id != P.NSO_GAMECUBE_PID:
            # Magnetometer (report bytes 25-30). Held 10 s on a Pro 2: stays on
            # the normal 63-byte reports at the full rate, readings steady.
            features |= P.FEATURE_MAGNETOMETER
        if P.is_joycon(self.product_id):
            # Optical sensor: motion counters + lift-off distance (see mouse.py).
            features |= P.FEATURE_MOUSE
        self._retry("enable features", lambda: self.enable_features(features))

        if self.has_hd_rumble:
            self._start_hd_worker()

        self._retry("input notifications", lambda: self.att.subscribe(self.h_input_cccd, True))
        self._features = features
        self._normal = (self.h_input, self.h_input_cccd)
        self._ext = getattr(self, "_by_uuid", {}).get(P.EXTENDED_INPUT_UUID)
        if self.want_extended:
            self._retry("extended reports", lambda: self.set_extended(True))
        now = time.monotonic()
        self.last_input_at = now
        self.last_button_at = now
        self._last_buttons = 0
        logger.info("input notifications enabled")

    # How long the normal reports run before the switch. 0.5 s was enough on
    # hardware; skipping it leaves the extended reports without motion.
    MOTION_START_S = 0.5

    def set_extended(self, on: bool) -> None:
        """Move a Pro Controller 2 onto the 112-byte reports, which carry the
        3.5 mm headset mic and the packed motion block (P.parse_extended_report),
        or back to the normal ones, with full-rate motion. Works mid-session;
        does nothing on other controllers.

        The controller sends input on whichever characteristic was subscribed
        last. Motion only starts while the normal reports are subscribed and
        the mic only when features are enabled with the extended ones
        subscribed, so: normal reports first, then both subscribed while the
        features are sent again, then the normal ones off."""
        ext = self._ext
        if on == self.extended or ext is None or self.product_id != P.PRO_CONTROLLER2_PID:
            return
        normal, normal_cccd = self._normal
        if on:
            time.sleep(self.MOTION_START_S)
            self._ext_seen = self._ext_gyro_seen = 0
            self.att.subscribe(ext.cccd_handle, True)
            self.h_input, self.h_input_cccd = ext.value_handle, ext.cccd_handle
            self.enable_features(self._features)
            self.att.subscribe(normal_cccd, False)
        else:
            self.att.subscribe(normal_cccd, True)
            self.h_input, self.h_input_cccd = normal, normal_cccd
            self.enable_features(self._features)
            self.att.subscribe(ext.cccd_handle, False)
        self.extended = on
        logger.info("%s input reports", "extended (mic)" if on else "normal")

    def _retry(self, label: str, fn, attempts: int = 3, delay: float = 0.1):
        last_exc: Optional[Exception] = None
        for attempt in range(attempts):
            try:
                return fn()
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if attempt + 1 < attempts:
                    time.sleep(delay)
        raise RuntimeError(f"{label} failed after {attempts} tries: {last_exc}") from last_exc

    # ------------------------------------------------------------------ #
    # Notification handling                                               #
    # ------------------------------------------------------------------ #

    def _on_notification(self, handle: int, data: bytes) -> None:
        ext = self._ext is not None and handle == self._ext.value_handle
        # Either kind counts at any time: they overlap during a switch.
        if handle == self.h_input or ext or handle == self._normal[0]:
            fresh = True
            if ext:
                report = P.parse_extended_report(data)
                fresh = report.gyro_fresh
                self._check_extended_gyro(fresh)
                mic = self.mic_callback  # may be cleared live (pro2_mic off)
                if mic is not None:
                    mic(data)
                if report.accel_fresh:
                    self._ext_accel = report.accel
                if report.gyro_fresh:
                    self._ext_gyro = report.gyro
                report.accel, report.gyro = self._ext_accel, self._ext_gyro
            else:
                report = P.InputReport.parse(data)
            report.gyro = self.gyro_bias.correct(report.accel, report.gyro, fresh)
            self.battery_mv = report.battery_mv
            if not ext and self.product_id != P.NSO_GAMECUBE_PID:
                self.battery_current_raw = report.battery_current_raw
                self.temperature_c = report.temperature_c
                self.magnetometer = report.magnetometer
            now = time.monotonic()
            self.last_input_at = now
            if report.buttons != self._last_buttons:
                self._last_buttons = report.buttons
                self.last_button_at = now
            elif self._stick_deflected(report):
                # A stick held off-centre is use too (e.g. steering with only
                # the left stick); without this the idle timer sleeps the pad.
                self.last_button_at = now
            if self.input_callback is not None:
                self.input_callback(self, report)
        elif handle == self.h_cmd_resp:
            self._cmd_response = data
            self._cmd_event.set()

    def _check_extended_gyro(self, fresh: bool) -> None:
        """Log once, after ~10 s of extended reports, how much gyro they carry."""
        self._ext_seen += 1
        self._ext_gyro_seen += fresh
        if self._ext_seen == 1000:
            level = logging.INFO if self._ext_gyro_seen else logging.WARNING
            logger.log(level, "%d%% of the extended reports carry gyro%s",
                       self._ext_gyro_seen // 10,
                       "" if self._ext_gyro_seen else ": motion controls need the mic setting off")

    # Calibrated deflection that counts as the stick being used. Resting drift
    # in the captures stayed under ~0.05.
    STICK_ACTIVITY_THRESHOLD = 0.25

    def _stick_deflected(self, report: P.InputReport) -> bool:
        for calib, raw in ((self.left_calib, report.left_stick_raw),
                           (self.right_calib, report.right_stick_raw)):
            if calib is not None:
                x, y = calib.apply(raw)
                if max(abs(x), abs(y)) >= self.STICK_ACTIVITY_THRESHOLD:
                    return True
        return False

    def _on_disconnect(self) -> None:
        self._hd_run = False
        self._hd_dirty.set()
        if self.disconnect_callback is not None:
            self.disconnect_callback()

    # ------------------------------------------------------------------ #
    # Commands                                                            #
    # ------------------------------------------------------------------ #

    def write_command(self, command_id: int, subcommand_id: int, data: bytes = b"", timeout: float = 2.0,
                      secondary: bool = False) -> bytes:
        """Send a command and return the reply's payload. secondary=True uses
        COMMAND2_WRITE_UUID, which takes a 0x00 byte before the command."""
        buf = P.build_command(command_id, subcommand_id, data)
        handle = self.h_cmd_write
        if secondary:
            if not self.h_cmd2_write:
                raise RuntimeError("secondary command characteristic not found")
            handle, buf = self.h_cmd2_write, b"\x00" + buf
        with self._cmd_lock:
            self._cmd_event.clear()
            self._cmd_response = None
            self.att.write_command(handle, buf)
            if not self._cmd_event.wait(timeout):
                raise TimeoutError(f"command {command_id:#04x}/{subcommand_id:#04x} timed out")
            resp = self._cmd_response
        if len(resp) < 8 or resp[0] != command_id or resp[1] != 0x01:
            raise RuntimeError(f"unexpected response: {P.to_hex(resp)}")
        return resp[8:]

    def read_memory(self, length: int, address: int) -> bytes:
        if length > 0x4F:
            raise ValueError("max read size is 0x4F")
        payload = length.to_bytes() + b"\x7e\x00\x00" + address.to_bytes(4, "little")
        data = self.write_command(P.COMMAND_MEMORY, P.SUBCOMMAND_MEMORY_READ, payload)
        if data[0] != length or P.decodeu(data[4:8]) != address:
            raise RuntimeError(f"unexpected read response: {P.to_hex(data)}")
        return data[8:]

    def read_controller_info(self) -> P.ControllerInfo:
        return P.ControllerInfo.from_bytes(self.read_memory(0x40, P.ADDRESS_CONTROLLER_INFO))

    def _read_calibration(self) -> None:
        primary = self._read_stick(P.CALIBRATION_USER_JOYSTICK_1, P.CALIBRATION_JOYSTICK_1)
        if self.product_id == P.JOYCON2_RIGHT_PID:
            # A Joy-Con's one stick is calibrated in slot 1 whichever side it
            # is (slot 2 reads all-FF), but the Right one reports it in the
            # right-stick bytes. The unused stick gets no calibration -> 0.
            self.left_calib, self.right_calib = None, primary
        elif self.product_id == P.JOYCON2_LEFT_PID:
            self.left_calib, self.right_calib = primary, None
        else:
            self.left_calib = primary
            self.right_calib = self._read_stick(P.CALIBRATION_USER_JOYSTICK_2, P.CALIBRATION_JOYSTICK_2)
        if self.has_analog_triggers:
            try:
                cal = self.read_memory(0x02, P.CALIBRATION_GC_TRIGGERS)
                if cal and cal[0] not in (0x00, 0xFF):
                    self.trigger_neutral = (cal[0], cal[1])
            except Exception as exc:  # noqa: BLE001
                logger.warning("GC trigger calibration read failed: %s", exc)
        logger.info("calib L=%s R=%s triggers=%s", self.left_calib, self.right_calib, self.trigger_neutral)

    def _read_stick(self, user_addr: int, factory_addr: int) -> P.StickCalibration:
        data = self.read_memory(0x0B, user_addr)
        if P.decodeu(data[:3]) == 0xFFFFFF:
            data = self.read_memory(0x0B, factory_addr)
        return P.StickCalibration.from_bytes(data)

    def enable_features(self, flags: int) -> None:
        payload = flags.to_bytes().ljust(4, b"\x00")
        self.write_command(P.COMMAND_FEATURE, P.SUBCOMMAND_FEATURE_INIT, payload)
        self.write_command(P.COMMAND_FEATURE, P.SUBCOMMAND_FEATURE_ENABLE, payload)

    def bond(self) -> None:
        """Store this host's address + the protocol LTK on the controller so it
        will reconnect to us without re-entering pairing mode."""
        mac_le = P.mac_to_le_bytes(self.adapter)
        self.write_command(P.COMMAND_PAIR, P.SUBCOMMAND_PAIR_SET_MAC, b"\x00\x02" + mac_le + mac_le)
        self.write_command(P.COMMAND_PAIR, P.SUBCOMMAND_PAIR_LTK1, P.PAIR_LTK1)
        self.write_command(P.COMMAND_PAIR, P.SUBCOMMAND_PAIR_LTK2, P.PAIR_LTK2)
        self.write_command(P.COMMAND_PAIR, P.SUBCOMMAND_PAIR_FINISH, b"\x00")
        logger.info("bonded to adapter %s", self.adapter)

    def set_player_leds(self, player: int) -> None:
        player = min(max(player, 1), 8)
        value = P.LED_PATTERN[player]
        self.write_command(P.COMMAND_LEDS, P.SUBCOMMAND_LEDS_SET_PLAYER, value.to_bytes().ljust(4, b"\x00"))

    def sleep(self) -> None:
        """Put the controller into sleep/page-scan mode after host idle timeout."""
        if not self.is_connected:
            return
        payload = bytes([P.HCI_STATE_SLEEP]).ljust(4, b"\x00")
        try:
            self.write_command(
                P.COMMAND_HOST,
                P.SUBCOMMAND_HOST_HCI_STATE,
                payload,
                timeout=1.0,
            )
            logger.info("controller %s entering sleep", self.mac)
        except Exception as exc:  # noqa: BLE001
            logger.warning("sleep command failed for %s (%s); dropping link", self.mac, exc)
        finally:
            self.close()

    @property
    def has_headphone_out(self) -> bool:
        return self.product_id == P.PRO_CONTROLLER2_PID and bool(self.h_cmd2_write and self.h_audio_out)

    def enable_headphones(self) -> None:
        """Open the Pro Controller 2's 3.5 mm output with the same commands a
        Switch 2 console sends; then write_audio_packet() every 20 ms."""
        if not self.has_headphone_out:
            raise RuntimeError("no headphone output on this controller")
        self.write_command(P.COMMAND_AUDIO, P.SUBCOMMAND_AUDIO_QUERY)
        self.write_command(P.COMMAND_AUDIO, P.SUBCOMMAND_AUDIO_ENABLE, b"\x01")
        self.write_command(P.COMMAND_AUDIO, P.SUBCOMMAND_AUDIO_SETTING,
                           bytes([P.AUDIO_SETTING_CONSOLE]), secondary=True)
        self.write_command(P.COMMAND_AUDIO_STREAM, P.SUBCOMMAND_AUDIO_STREAM_FORMAT,
                           P.audio_stream_format(), secondary=True)
        logger.info("headphone output enabled on %s", self.mac)

    # The console sends a packet's second half 5 ms after the first.
    AUDIO_CHUNK_GAP_S = 0.005

    def write_audio_packet(self, packet: bytes) -> None:
        """Send one 240-byte Opus packet (20 ms) as its two chunks."""
        first, second = P.audio_chunks(packet)
        self.att.write_command(self.h_audio_out, first)
        time.sleep(self.AUDIO_CHUNK_GAP_S)
        self.att.write_command(self.h_audio_out, second)

    def play_vibration_preset(self, preset_id: int) -> None:
        self.write_command(P.COMMAND_VIBRATION, P.SUBCOMMAND_VIBRATION_PLAY_PRESET, preset_id.to_bytes().ljust(4, b"\x00"))

    # ------------------------------------------------------------------ #
    # Vibration                                                          #
    # ------------------------------------------------------------------ #

    def _write_motor(self, vib: P.VibrationData) -> None:
        """Write one HD-rumble motor packet. Each block holds three consecutive
        sub-frame vibration samples; fill all three with the same waveform so the
        actuator runs continuously instead of pulsing at ~1/3 duty. Pro
        Controller takes a duplicated block (left + right motors); Joy-Con takes
        a single block."""
        header = (0x50 + (self._vibration_packet_id & 0x0F)).to_bytes()
        sample = vib.to_bytes()
        block = header + sample + sample + sample
        if self.product_id == P.PRO_CONTROLLER2_PID:
            payload = b"\x00" + block + block
        else:
            payload = b"\x00" + block
        self.att.write_command(self.h_vibration, payload)
        self._vibration_packet_id += 1

    def _start_hd_worker(self) -> None:
        if self._hd_thread and self._hd_thread.is_alive():
            return
        self._hd_run = True
        self._hd_dirty.clear()
        self._hd_thread = threading.Thread(target=self._hd_loop, daemon=True)
        self._hd_thread.start()

    # Resonant low-frequency band for this actuator. Driving a fixed frequency
    # and only scaling amplitude gives a monotonic, natural-feeling rumble;
    # changing frequency by magnitude felt uneven because off-resonance drive is
    # far weaker for the same amplitude.
    HD_LF_FREQ = 0x0E1

    @classmethod
    def _hd_waveform(cls, strong: float, weak: float) -> P.VibrationData:
        """Map dual-rumble magnitudes to a natural-feeling HD waveform.

        Tuning (Pro Controller 2): drive only the low-frequency resonant band
        (the high band reads as a harsh buzz) and scale amplitude with the
        combined magnitude. The weak motor folds in at reduced weight.
        """
        mag = min(1.0, strong + weak * 0.5)
        return P.VibrationData(lf_freq=cls.HD_LF_FREQ, lf_amp=int(mag * 0x3FF))

    # Joy-Con 2 actuators are much smaller than the Pro's: at the Pro tuning a
    # strong effect rattles the shoulder buttons, so scale them down.
    JOYCON_HD_GAIN = 0.45

    def _hd_loop(self) -> None:
        """Continuously drive the HD motor while a force-feedback effect is
        active. Re-sends at ~60 Hz (matching the console) so the rumble sustains
        smoothly; idles on an event when there is nothing to play."""
        active = False
        gain = self.JOYCON_HD_GAIN if P.is_joycon(self.product_id) else 1.0
        while self._hd_run:
            strong, weak = self._hd_target
            strong, weak = strong * gain, weak * gain
            if strong <= 0.001 and weak <= 0.001:
                if active:
                    try:
                        self._write_motor(P.VibrationData())  # stop
                    except Exception:  # noqa: BLE001
                        pass
                    active = False
                self._hd_dirty.wait(timeout=1.0)
                self._hd_dirty.clear()
                continue
            try:
                self._write_motor(self._hd_waveform(strong, weak))
            except Exception as exc:  # noqa: BLE001
                # Retried at 60 Hz, so only say so once per session.
                if not getattr(self, "_hd_warned", False):
                    self._hd_warned = True
                    logger.warning("HD rumble write failed for %s: %s", self.mac, exc)
            active = True
            time.sleep(0.016)

    # GameCube preset rumble: map SDL/Steam FF magnitude to one of three clips.
    # Real GC titles mostly use soft motor output; hard hits spike briefly.
    GC_IMPACT_THRESHOLD = 0.52   # strong preset — explosions, heavy hits
    GC_LIGHT_THRESHOLD = 0.06      # below this, ignore (FF noise floor)
    GC_SUSTAIN_INTERVAL_S = 0.22   # retrigger soft preset while FF is held

    def _gc_preset_for_magnitude(self, magnitude: float) -> int | None:
        """Pick a built-in preset from combined FF magnitude (0..1).

        Preset 3 is softest, 2 is strongest; preset 1 (medium) is unused in
        games — it reads too harsh for ambient rumble.
        """
        if magnitude < self.GC_LIGHT_THRESHOLD:
            return None
        if magnitude >= self.GC_IMPACT_THRESHOLD:
            return P.GC_VIBRATION_PRESET_STRONG
        return P.GC_VIBRATION_PRESET_SOFT

    def set_rumble(self, strong: float, weak: float) -> None:
        """Drive vibration from normalised 0..1 force-feedback magnitudes.

        HD-rumble controllers (Pro / Joy-Con) get the real motor packet via the
        sustaining worker. The GameCube pad replays built-in presets only:
        soft (3) for most feedback, strong (2) for heavy impacts.
        """
        if self.has_hd_rumble:
            self._hd_target = (max(0.0, strong), max(0.0, weak))
            self._hd_dirty.set()
            return

        magnitude = max(strong, weak)
        now = time.monotonic()
        prev = self._last_rumble_mag
        self._last_rumble_mag = magnitude
        if magnitude <= self.GC_LIGHT_THRESHOLD:
            return

        rising = prev <= self.GC_LIGHT_THRESHOLD
        if rising:
            preset = self._gc_preset_for_magnitude(magnitude)
            if preset is None:
                return
            self._last_rumble_ts = now
            self.play_vibration_preset(preset)
        elif now - self._last_rumble_ts >= self.GC_SUSTAIN_INTERVAL_S:
            preset = self._gc_preset_for_magnitude(magnitude)
            if preset is None:
                return
            self._last_rumble_ts = now
            self.play_vibration_preset(preset)

    # ------------------------------------------------------------------ #

    def calibrated_input(self, report: P.InputReport):
        """Return (left_xy, right_xy floats, lt, rt 0-255) from a report."""
        lx, ly = self.left_calib.apply(report.left_stick_raw) if self.left_calib else (0.0, 0.0)
        rx, ry = self.right_calib.apply(report.right_stick_raw) if self.right_calib else (0.0, 0.0)
        raw = (lx, ly), (rx, ry)
        dz_left, dz_right = self.stick_deadzones
        lx, ly = radial_deadzone(lx, ly, dz_left)
        rx, ry = radial_deadzone(rx, ry, dz_right)
        if self.has_analog_triggers:
            lt = P.normalize_trigger(report.left_trigger_raw, self.trigger_neutral[0])
            rt = P.normalize_trigger(report.right_trigger_raw, self.trigger_neutral[1])
            # Digital L/R bits fire at full pull; keep axes in sync with shoulders.
            if report.buttons & P.SWITCH_BUTTONS["L"]:
                lt = 255
            if report.buttons & P.SWITCH_BUTTONS["R"]:
                rt = 255
        else:
            # Digital ZL/ZR -> full-scale trigger axis.
            lt = 255 if report.buttons & P.SWITCH_BUTTONS["ZL"] else 0
            rt = 255 if report.buttons & P.SWITCH_BUTTONS["ZR"] else 0
        monitor = self.stick_monitor  # may be cleared by another thread
        if monitor is not None:
            monitor(*raw, lt, rt)
        return (lx, ly), (rx, ry), lt, rt


# Backwards-compatible alias (older tools import GameCubeController).
GameCubeController = SwitchController
