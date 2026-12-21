# Pro Controller 2 headset (3.5 mm jack) — what's known

The headset mic was found by probing a Pro Controller 2 over the raw ATT link
with a 4-pole (CTIA) headset plugged in (tools/audio_probe*.py,
tools/decode_mic.py). Headphone output and the packed motion format were
found by sniffing a Switch 2 console with an nRF52840 BLE sniffer and by
recording ground truth on this PC (tools/input_probe.py,
tools/motion_capture.py, tools/headphone_test.py). Not standard Bluetooth LE
Audio: the controller exposes no LE Audio services (no 0x1850 PACS / 0x184E
ASCS) — everything is in Nintendo's own service.

## Which input report the controller sends

The controller sends input on **one** characteristic at a time: whichever of
`ab7de9be-…-fd2` (normal, 63 bytes), `7492866c-…-f8` (what a Switch 2 console
uses, 63 bytes) and `7492866c-…-f9` (extended, 112 bytes) was subscribed
last. Feature bits don't choose it.

Order matters for what the extended reports carry:

- Motion only starts while the **normal** reports are subscribed. From a
  fresh connection, subscribing straight to the extended ones (or enabling
  all feature bits, 0xFF) gives an empty motion block.
- The mic only starts when the features are enabled while the **extended**
  reports are subscribed.

So the handshake (`SwitchController.set_extended`) subscribes the
normal reports, waits 0.5 s, subscribes the extended ones, sends the
features again (0x87) with both subscribed, then unsubscribes the normal
ones. Motion, mic and headphone output then all run together.

## Extended input report (112 bytes)

| Bytes  | Meaning |
|--------|---------|
| 0      | report counter |
| 1      | power info: bit 0 external power, bit 1 charging, bits 2-5 battery level 0-9 |
| 2–4    | buttons (24-bit, see `protocol.EXTENDED_BUTTONS`) |
| 5–10   | sticks (packed 12-bit) |
| 13     | headset state. Low nibble: `0x0F` first mic fragment, `0x07` continuation (`0x0D`/`0x05` headphones without a mic, `0x00` nothing plugged in). The **high nibble counts up while headphone audio is being sent** (`0x6F`, `0x77`, …), so mask it off |
| 14     | mic fragment length — `0x32` (50) when present |
| 15–64  | mic fragment (50 bytes) |
| 65     | motion block length: 0, 30 or 40 |
| 66+    | motion block |

## Headset mic: Opus

Each mic packet is **Opus, 48 kHz mono, 20 ms, 100 bytes** (TOC byte `0xF8`:
CELT-only fullband, 20 ms, one frame), split into two 50-byte fragments
(byte 13 low nibble `0x0F`, then `0x07`). All packets decode with libopus,
and speech and tones show up clearly.

## Packed motion block

Decoded against the normal report's raw accel/gyro (same units and axes:
accel 4096 = 1 g, gyro 2000/32767 dps per LSB). Block byte 0 is an IMU sample
counter (one tick = 1.205 ms, ~830 Hz); byte 3 is the block type.

- **Type `0x0C`, 30 bytes** (~70% of reports): accel X/Y/Z as int32 LE 16.16
  fixed point at bytes 16/20/24. Bytes 4–15 hold a 96-bit motion state that
  is **not decoded**. It changes smoothly, and creeps while the controller
  is still. It isn't a Q31 quaternion, a smallest-three quaternion or
  per-axis integrated gyro. Its third value also appears in the 40-byte
  block. A Switch 2 console gets almost only this block type, so it takes
  its motion from that state.
- **Type `0x0D`, 40 bytes** (~30%, ~38/s): twelve signed 22-bit fields with
  8 fraction bits, starting at bit 40 (LSB-first over the block): 3 undecoded
  (the state above, with flag bits in the top of the first two), then accel
  X/Y/Z, **gyro X/Y/Z**, and accel again. The 14-bit integer part limits gyro
  to ±8191 raw (±500 dps) and accel to ±2 g.
- Type `0x0E` (and rarely `0x0F`): occasional 40-byte variants, not decoded.

The bridge holds the last accel and gyro between blocks, so in extended mode
gyro updates ~38 times a second instead of ~133. It felt fine in Super Mario
Odyssey. Decoding the 96-bit state would bring it to the full rate.

In a later session (headphones in, mic setting off) no `0x0D` blocks arrived at
all after the start, so gyro stayed frozen while accel carried on. Why isn't
known. The bridge now logs what share of extended reports carry gyro.

## Headphone output

Sniffed from a Switch 2 console (handles as on this controller; the bridge
resolves them by UUID):

1. `18 91 01 01` (query; reply not decoded) and `18 91 01 04` + `01`
   (enable) on the command characteristic.
2. On the second command characteristic `3dacbc7e-…-6f9809e8b380` (each
   write starts with a `0x00` byte): `18 91 01 03` + `07` (probably volume;
   unconfirmed), then `17 91 01 02` + `80bb0000 02 f000` (stream format:
   48000 Hz, 2 channels, 240 bytes per packet).
3. Every 20 ms, one **Opus packet, 48 kHz stereo, 20 ms, CELT-only
   fullband, constant 240 bytes (96 kbps, TOC `0xFC`)**, written to
   `cc483f51-…-630c31f72b06` as two halves 5 ms apart:
   `00 04 78` + bytes 0–119, then `00 02 78` + bytes 120–239. The console
   sends silence as the 3-byte Opus silence packet padded with zeros.

The earlier attempts failed because they streamed Opus to `…b380` (which is a
command channel, so the controller dropped the link) and never sent the setup
commands. Streamed without them, `…b06` plays through the rumble actuator.

In the bridge (`ngc/headphones.py`) this is a PipeWire output, "Pro
Controller 2 Headphones" (module-pipe-sink), encoded with libopus
(RESTRICTED_LOWDELAY, CBR 96 kbps, fullband) and sent on a fixed 20 ms clock
while anything plays. Config: `pro2_headphones` (default on).

## In the bridge

With `pro2_mic` on, a Pro Controller 2 uses the extended reports: buttons,
sticks, motion, battery level and the mic ("Pro Controller 2 Headset Mic", via
module-pipe-source) all come from them. With it off it uses the normal ones, for
full-rate motion; changing the setting switches live
(`SwitchController.set_extended`). Headphone output runs alongside either.

Note for cues: on the Pro 2, vibration preset 0x02 is the "find
controller" chime; use short HD-rumble pulses (set_rumble) for countable
cues.
