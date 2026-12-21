# Switch2-Linux

> Started from [trevlars/switch2-controllers-linux](https://github.com/trevlars/switch2-controllers-linux)
> (MIT), with Joy-Con 2, Pro Controller 2 audio and back-button remapping added.

Wireless **Nintendo Switch 2** controller support for Linux. The **NSO GameCube
controller**, **Pro Controller 2** and **Joy-Con 2** (as a pair or on their own)
are tested and working — buttons, analog sticks/triggers, **rumble**,
**gyro/accelerometer** (via a built-in DSU/cemuhook server), battery reporting,
and reliable wake-from-sleep reconnection. A headset plugged into the **Pro
Controller 2** works as **headphones and a microphone** at the same time as
motion controls, and a **Joy-Con 2 becomes a mouse** when you set it down on a
surface, like on a Switch 2.

The Switch 2 controllers use a proprietary Bluetooth LE (GATT) protocol that
standard Linux gamepad stacks don't understand. This project talks to them
directly over a **raw L2CAP ATT socket** (bypassing BlueZ's GATT layer
entirely), decodes the input reports, and exposes each controller as a normal
`uinput` gamepad that Steam, SDL, and emulators see as a standard pad. It runs
fully in user space — no kernel modules, no root.

> Unofficial and not affiliated with or endorsed by Nintendo. Built from
> community protocol research (see [Credits](#credits)). Use at your own risk.

## Features

- **Multiple controllers at once** (local multiplayer): one worker per pad, each
  with its own virtual gamepad, rumble, and DSU motion slot.
- **Wake-connect after pairing**: a shared BLE scan watches for your bonded
  controllers; press any button to wake and the bridge connects. This replaces
  the earlier blind retry loop, but **still needs real-world confirmation** on
  your box — especially with two pads waking at once.
- **Rumble**: HD rumble for Pro Controller 2 and Joy-Con 2 (real motor
  packets); preset-based, edge-driven rumble for the NSO GameCube pad (no HD
  actuator).
- **Gyro everywhere**: an embedded **DSU (cemuhook) UDP server** on
  `127.0.0.1:26760` feeds accel/gyro to Dolphin, Cemu, Ryujinx, etc.
- **Analog triggers + C-stick** on the NSO GameCube pad; calibrated sticks.
- **Joy-Con 2, paired or single**: a Left + Right pair merges into one
  "Joy-Con 2 Pair" controller; a lone Joy-Con is its own controller, held sideways or upright.
  A connected pair can be split into two players and rejoined at runtime.
  See [Joy-Con 2](#joy-con-2).
- **Joy-Con 2 mouse mode, switched automatically**: rest a Joy-Con on a desk
  and it becomes a mouse; pick it up and it's a controller again. The switch is
  driven by the optical sensor's lift-off distance (LOD). See
  [Joy-Con 2 mouse](#joy-con-2-mouse-automatic).
- **Pro Controller 2 headset audio**: headphones in the controller's 3.5 mm jack
  show up as a PipeWire output, and a headset mic as a PipeWire input.
  Headphones, mic and motion all run **at the same time** (with fewer gyro
  updates per second, see below). See [Pro Controller 2 headset](#pro-controller-2-headset-headphones--mic).
- **Auto-reconnect** with bonding (no re-pairing after the first time).
- **Desktop app** for pairing and checking status (no terminal needed after
  install), plus an optional Decky plugin for Steam Game Mode.
- **systemd --user service** for hands-off background operation.

## Supported controllers

| Controller              | Status   | Buttons | Sticks | Triggers      | Rumble       | Gyro | Extras |
| ----------------------- | -------- | ------- | ------ | ------------- | ------------ | ---- | ------ |
| NSO GameCube            | ✅ tested | ✅      | ✅     | ✅ analog L/R | ✅ presets   | ✅   | |
| Pro Controller 2        | ✅ tested | ✅      | ✅     | digital ZL/ZR | ✅ HD rumble | ✅   | headphones + mic, GL/GR back buttons |
| Joy-Con 2 pair (L + R)  | ✅ tested | ✅      | ✅     | digital ZL/ZR | ✅ HD rumble | ✅   | mouse mode on either half |
| Joy-Con 2 single (L / R)| ✅ tested | ✅      | ✅ (sideways or upright) | — | ✅ HD rumble | ✅   | mouse mode |

## How it works

```
Controller (BLE)
   │  raw L2CAP ATT socket (BT_SECURITY_LOW), no BlueZ GATT
   ▼
ngc.att        — minimal ATT client (read/write/notify) over L2CAP
ngc.protocol   — input-report parsing, calibration, vibration, button maps
ngc.device     — SwitchController: handshake, GATT discovery, LEDs, rumble
   │
   ├─► ngc.gamepad — uinput virtual pad (buttons/axes/triggers + force-feedback)
   └─► ngc.dsu     — DSU/cemuhook UDP server (motion) on 127.0.0.1:26760
   │
ngc.bridge     — multi-controller manager: connect, reconnect, own gamepad+rumble
   ├─► ngc.joycon      — merges Joy-Con halves into a pair, or one lone pad
   ├─► ngc.mouse       — Joy-Con optical mouse + surface (lift-off) detection
   ├─► ngc.headphones  — PipeWire sink → Opus → Pro Controller 2 headphone jack
   └─► ngc.headset_mic — Pro Controller 2 headset mic → Opus decode → PipeWire source
```

Key design choices:

- **Raw L2CAP instead of BlueZ GATT.** BlueZ's service discovery is unreliable
  with these controllers; a direct ATT socket with `BT_SECURITY_LOW` connects
  fast and predictably.
- **Serialized create-connection.** Most adapters allow only one outstanding LE
  connection initiation at a time, so the bridge serializes connects behind a
  lock — the fix for "only one of my two controllers wakes up."
- **Standard `uinput` layout.** The virtual pad uses the conventional
  Xbox-style evdev button positions so Steam Input and SDL map A/B/X/Y to the
  printed labels with no custom database entry required.

## Requirements

- Linux with **systemd** and **BlueZ**, and a Bluetooth LE adapter that is
  switched on
- `curl` (the installer uses it to fetch [uv](https://github.com/astral-sh/uv),
  which sets up its own Python 3.12, `bleak==0.22.2` and `evdev`; your system
  Python isn't touched)
- `/dev/uinput` writable by your user. Most desktop distros grant this to the
  logged-in user; if `ls -l /dev/uinput` shows otherwise, add a udev rule
- Optional, for the desktop app: Python 3 with GTK 3 bindings (PyGObject)
- Optional, for Pro Controller 2 headset audio: **PipeWire** with its
  PulseAudio layer (so `pactl` works) and **libopus** (`libopus.so.0`).
  Without them the controller still works; only the headphone output and mic
  are skipped

## Install

### With the app

Download `Switch2-Controllers-x86_64.AppImage` from the
[releases page](https://github.com/PiersIdk/Switch2-Linux/releases), make it
executable and open it. If there's no release yet,
[build it yourself](#building-the-appimage).

It needs an x86_64 distro from about 2019 on (glibc 2.28) with systemd and
BlueZ, so not Alpine, Void or Artix. NixOS needs `appimage-run`. If it says FUSE
is missing, run it with `--appimage-extract-and-run`.

Click **Set up**. It copies the app and its own Python to
`~/.local/share/switch2-controllers`, installs and starts the `nso-gc` user
service, and adds **Switch 2 Controllers** to your app menu. The AppImage can
be deleted afterwards. Your password is only asked for if your user can't
already use `/dev/uinput`. Updating and uninstalling are done from the app too,
and commands are available as
`~/.local/share/switch2-controllers/switch2-controllers cli ...`.

Setup leaves Steam alone. If controllers won't connect, close Steam and turn off
its Bluetooth scanning on the app's Service page (shown if Steam has saved that
setting).

If a Steam game's sticks do nothing, directions drop when you press a button, or
the controller isn't seen, use **Fix a Steam game** on the Service page. It copies
a launch option to paste into that game's Properties in Steam. With Steam Input
on, it hides the real controller from that game so only Steam's copy is left
(this needs bubblewrap, which Steam comes with). With it off, it tells the game
the controller's button layout. Turn the controller on before starting the game;
it can sleep and reconnect while you play. What it did is written to
`~/.config/nso-gc/last-game.log`.

On KDE with a see-through colour scheme and the Better Blur DX effect, add
`switch2-controllers` to the effect's window class list and reopen the app to
make its window glass too. Otherwise the window stays solid.

### From a terminal

This also installs the optional [Decky plugin](decky/) and
[emulator profiles](#emulator-integration-optional).

1. Clone the repo somewhere permanent (the service runs from this folder, so
   don't delete or move it afterwards; if you do, run the installer again):

   ```bash
   git clone https://github.com/PiersIdk/Switch2-Linux.git ~/switch2-controllers-linux
   cd ~/switch2-controllers-linux
   ```

2. Run the installer as your normal user (no `sudo`):

   ```bash
   bash scripts/install.sh
   ```

   It sets up a private Python environment in `.venv312`, installs the
   `nso-gc` systemd user service, adds a **Switch 2 Controllers** entry to your
   app menu, and turns off Steam's own Bluetooth setting if Steam is installed
   (Steam's constant scanning blocks these controllers from connecting; other
   Bluetooth pads keep working through the system). It also enables a
   watchdog timer for the bridge, and if Decky Loader or Dolphin / Ryujinx
   configs are present, it installs the
   [Decky plugin](decky/) and the [emulator profiles](#emulator-integration-optional).

3. Start the bridge and have it start on login:

   ```bash
   systemctl --user enable --now nso-gc.service
   ```

   It's fine to start it before pairing anything; it waits for your first
   controller.

4. Pair your controllers (next section).

To update later, `git pull` in the same folder, run `bash scripts/install.sh`
again, then `systemctl --user restart nso-gc.service`.

## Usage

### First time only: pair each controller

1. Hold **Sync** until the player LEDs sweep (pairing mode).
2. Open **Switch 2 Controllers** from the app menu and choose **Add
   Controller**, or run this from the install folder:

   ```bash
   .venv312/bin/python -m ngc pair
   ```

3. Repeat for each controller.
4. **Joy-Con 2:** pair the Left and Right Joy-Con separately, one after the
   other (each is its own Bluetooth link). Once both are paired they join up
   automatically when they connect.

Pairing bonds the controller, so it reconnects later without pairing mode.

### Every day: wake and play

1. **Press any button** on a paired controller to wake it.
2. The bridge sees its advertisement and connects automatically.

The **Switch 2 Controllers** app shows what's paired, which controllers are
connected and whether the service is running.

> **Honest status:** pairing, input, rumble, and gyro are tested on real
> hardware (NSO GameCube, Pro Controller 2 and Joy-Con 2). Routine wake-connect *should* work
> after bonding, but it has been flaky in development (adapter scanning
> conflicts, Decky BT Wake plugin). The bridge now uses advertisement-driven
> wake-connect instead of blind retries — please verify on your box and report
> issues. Simultaneous dual-pad wake is still best-effort.

```bash
# Terminal equivalents (from the install folder, using .venv312/bin/python)
python -m ngc list          # show paired controllers
python -m ngc run           # foreground bridge (service uses this)
journalctl --user -u nso-gc.service -f   # live logs
```

## Gyro / motion (DSU)

When the bridge runs it starts a DSU/cemuhook server on `127.0.0.1:26760`
exposing one slot per controller (slot = player − 1). Point any cemuhook-capable
emulator at it:

- **Dolphin**: `DSUClient.ini` → add `127.0.0.1:26760`, enable in Wii motion
  bindings as needed.
- **Ryujinx**: set the controller's motion backend to **CemuHook**, host
  `127.0.0.1`, port `26760`, matching slot.
- **Cemu**: add the DSU server in the motion source settings.

## Joy-Con 2

Each Joy-Con keeps its own Bluetooth link, but the bridge decides how they show
up to games, like a Switch does:

- **Pair:** with both halves connected you get one **"Joy-Con 2 Pair"**
  controller. The left stick comes from the Left Joy-Con and the right stick
  from the Right; buttons from both are combined; rumble goes to both. Motion
  comes from the Right Joy-Con, and the Left Joy-Con's motion is published on a
  second DSU slot so emulators with a dual-Joy-Con mode can use both. The pad
  reports as a combined Joy-Con controller, so Steam shows Joy-Con glyphs.
- **Single:** with only one half connected it becomes its own sideways
  controller, **"Joy-Con 2 (L)"** or **"Joy-Con 2 (R)"**. The stick is rotated,
  SL/SR become the shoulder buttons, and each face button acts as the full-pad
  button in the same position. On a lone Left Joy-Con, Capture acts as Home.
  When the other half connects it is replaced by the pair.
- **Split / join:** to play two players on one set of Joy-Cons, split a
  connected pair into two controllers and join them back later:

  ```bash
  python -m ngc joycons split   # two separate players
  python -m ngc joycons join    # back to one pair
  ```

  A split lasts until both Joy-Cons are off; the next time they connect they
  pair up again.

A single Joy-Con can also be held upright: tick **Vertical mode** on its page in
the app, or turn `joycon_single_sideways` off for it (see
[Configuration](#configuration)). Its buttons, stick and L/ZL or R/ZR then work
as labelled, so a Right Joy-Con's stick is the right stick.

### Joy-Con 2 mouse (automatic)

Every Joy-Con 2 has an optical sensor on its rail. The bridge reads the
sensor's **lift-off distance (LOD)** from each input report (about 3080 when
held up, about 130–160 resting on a desk) and switches modes on its own:

- LOD below the threshold (default **1000**) for **1 s** → the Joy-Con becomes
  a mouse ("Joy-Con 2 Mouse (L)" / "(R)").
- Lifted for **0.4 s** → it's a controller again.

While it's a mouse, sliding it moves the pointer, the shoulder button (L / R)
is left click, the trigger (ZL / ZR) is right click, the stick click is middle
click and the stick scrolls. Every other button stays on the gamepad, so you
can mix mouse and controller input. This works on either half, paired or
single.

If mouse mode doesn't kick in on your desk surface, or you want it to stay on
while the Joy-Con is slightly lifted, raise `joycon_mouse_lift_off`; set
`joycon_mouse` to `false` to turn it off.

## Pro Controller 2 headset (headphones + mic)

Plug headphones or a 4-pole (CTIA) headset into the Pro Controller 2's 3.5 mm
jack and the bridge adds two PipeWire devices:

- **"Pro Controller 2 Headphones"** — an output. Pick it as your sound output
  and audio is encoded to Opus and streamed to the controller the same way a
  Switch 2 console does it.
- **"Pro Controller 2 Headset Mic"** — an input. Pick it in Discord, OBS, a
  game, etc. The mic's Opus audio is decoded from the controller's input
  reports.

Headphones, mic and **motion controls all work at the same time**: the bridge
always uses the controller's extended input reports, which carry buttons,
sticks, motion, battery and mic together, and streams headphone audio
alongside. Turn off `pro2_headphones` or `pro2_mic` (see
[Configuration](#configuration)) to hide either device.

> **Drawback: fewer motion updates.** Getting the mic and motion at the same
> time means using those extended reports, and they carry gyro far less often:
> about **38 gyro updates per second instead of about 133** (the bridge holds
> the last value in between). In testing with motion-control games such as
> **Super Mario Odyssey**, the drop wasn't noticeable.

Protocol details (report layout, Opus formats, how the headphone stream was
sniffed from a console) are in [docs/headset-audio.md](docs/headset-audio.md).

## Settings app

A desktop app for pairing controllers and changing their settings, with a page
for each controller and a live view of its sticks, with a button that sets the deadzones for you. It needs PySide6 (`requirements-gui.txt`):

```bash
python -m gui
```

Changes apply straight away while the service is running. If you installed with
`scripts/install.sh`, the app menu entry still opens the older GTK window.

## Configuration

Change settings with `ngc settings`. While the service is running, changes
go through it and apply straight away, with no restart. Otherwise they're
saved to `~/.config/nso-gc/config.json` for the next start.

```bash
python -m ngc settings                                  # list every setting
python -m ngc settings set stick_deadzone_left 8        # 8% radial deadzone
python -m ngc settings set joycon_mouse_speed 150       # faster pointer
python -m ngc settings set pro2_mic off pro2_headphones off
python -m ngc settings --mac AA:BB:CC:DD:EE:FF          # one controller's settings
python -m ngc settings --mac AA:BB:CC:DD:EE:FF set stick_deadzone_left 12
python -m ngc settings --mac AA:BB:CC:DD:EE:FF set stick_deadzone_left default
python -m ngc backbutton set GL A                       # GL acts as A
python -m ngc backbutton assign GR                      # press the button GR should copy
python -m ngc backbutton clear                          # both back to paddles
python -m ngc pairing start                             # 60 s pairing window
```

| Key                      | Default | What it does |
| ------------------------ | ------- | ------------ |
| `stick_deadzone_left`    | `0`     | left stick radial deadzone, % of full tilt (0-50) |
| `stick_deadzone_right`   | `0`     | right stick radial deadzone, % of full tilt (0-50) |
| `pro2_headphones`        | `true`  | show the Pro Controller 2 headphone output |
| `pro2_mic`               | `true`  | show the Pro Controller 2 headset mic input |
| `joycon_single_sideways` | `true`  | a lone Joy-Con is held sideways (`false`: upright) |
| `joycon_mouse`           | `true`  | automatic Joy-Con mouse mode |
| `joycon_mouse_lift_off`  | `1000`  | LOD below which a Joy-Con counts as on a surface |
| `joycon_mouse_speed`     | `100`   | Joy-Con mouse pointer speed, % (10-500) |
| `joycon_scroll_speed`    | `100`   | Joy-Con mouse stick-scroll speed, % (10-500) |
| `enable_rumble`          | `true`  | rumble |
| `idle_sleep_s`           | `300`   | sleep a pad after this many idle seconds (0 = never) |

Turning `pro2_mic` or `pro2_headphones` off removes that PipeWire device, so
the desktop never switches to it automatically. Use this if you'd rather use
another headset. `pro2_mic` can only be changed while a Pro Controller 2 is
connected.

Values apply to every controller unless one has its own, set with `--mac` (see
`python -m ngc list` for the addresses). The Left and Right Joy-Con each have
their own address. `default` goes back to the shared value.

GUIs talk to the running service the same way: write a JSON object of
changes to `~/.config/nso-gc/settings-request` (or, for one controller,
`{"controller": "<MAC>", "changes": {...}}`), and read the current values
and the outcome from `settings` / `settings_result` in
`~/.config/nso-gc/state.json` (see `ngc/settings.py`).

## Rumble notes

- **Pro Controller 2 / Joy-Con 2** have real HD-rumble actuators driven by a
  sustaining worker thread, so effects feel continuous. Joy-Con rumble is
  softened to suit their smaller motors; on a pair it goes to both halves.
- **NSO GameCube** has no HD actuator (writing the HD characteristic powers it
  off), so it replays built-in presets. Rumble is edge-driven: a fresh onset
  fires a strong buzz, while sustained effects emit gentle light pulses — punchy
  hits without a constant slam.

## Emulator integration (optional)

The [`system/`](system/) folder contains example emulator integration, written
for an EmuDeck setup (the installer applies it when it finds those configs):

- `bazzite-controller-detect.py` — assigns emulator player order and per-pad
  profiles (recognizes the new virtual pads by name).
- `dolphin/GC_nso_gamecube.ini` — native GameCube Dolphin profile.
- `ryujinx/Switch2_Pro.json` + `patch_ryujinx_motion.py` — Switch 2 Pro profile
  and CemuHook motion wiring.

To apply it on its own, run `scripts/install-emulator-integration.sh`. Per-device MACs are
read from `BAZZITE_*_MAC` env vars (empty by default; name-based classification
works without them).

## Building the AppImage

Needs podman or docker:

```bash
bash scripts/build-appimage.sh      # -> dist/Switch2-Controllers-x86_64.AppImage
bash packaging/test-distros.sh      # opens it on five distros in containers
```

Pushing a tag like `v1.0.0` builds it on GitHub and attaches it to a release. To
run the app without building anything, install `requirements-gui.txt` and use
`python3 -m gui`.

## Project layout

```
ngc/        core bridge (att, protocol, device, gamepad, dsu, bridge, cli,
            joycon, mouse, headphones, headset_mic)
docs/       protocol notes (headset-audio.md)
scripts/    install / deploy / bluetooth-prep helpers
systemd/    user service units
system/     optional emulator integration (example)
tools/      diagnostics: scanning, GATT discovery, rumble/preset tests, DSU test,
            Joy-Con / headset captures and audio probes
```

## Credits

This stands on the shoulders of prior community work:

- [trevlars/switch2-controllers-linux](https://github.com/trevlars/switch2-controllers-linux)
  — the original bridge this project started from (MIT).
- [TommyWabg/switch2-controllers-windows10-gyro](https://github.com/TommyWabg/switch2-controllers-windows10-gyro)
  — Switch 2 BLE protocol research.
- [joaorb64/joycond-cemuhook](https://github.com/joaorb64/joycond-cemuhook) and
  [TheDrHax/ds4drv-cemuhook](https://github.com/TheDrHax/ds4drv-cemuhook)
  — DSU server reference.
- [v1993/cemuhook-protocol](https://github.com/v1993/cemuhook-protocol)
  — the cemuhook UDP protocol documentation.
- [bleak](https://github.com/hbldh/bleak) and
  [python-evdev](https://github.com/gvalkov/python-evdev).

## License

[MIT](LICENSE)
