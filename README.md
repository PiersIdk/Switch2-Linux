# Switch2-Linux

Use **Nintendo Switch 2 controllers** wirelessly on Linux: pair them, set them
up from an app, and play in Steam, emulators and anything else that takes a
gamepad. It runs as a normal user, with no kernel modules.

> Unofficial, and not affiliated with or endorsed by Nintendo. Use at your own risk.

| Controller | Rumble | Motion | Also |
| ---------- | ------ | ------ | ---- |
| Pro Controller 2 | HD | ✅ | headphones, headset mic, GL/GR buttons |
| Joy-Con 2, as a pair | HD | ✅ | mouse mode on either half |
| Joy-Con 2, on its own | HD | ✅ | mouse mode; held sideways or upright |
| NSO GameCube controller | basic | ✅ | analog triggers |

Several controllers can be used at once, and they reconnect when you press a
button.

- [Install](#install)
- [Everyday use](#everyday-use)
- [Steam games](#steam-games)
- [Emulators: motion and rumble](#emulators-motion-and-rumble)
- [Joy-Con 2](#joy-con-2)
- [Pro Controller 2](#pro-controller-2)
- [Commands](#commands)
- [Make your own GUI](#make-your-own-gui)
- [Install without the app](#install-without-the-app)
- [Problems](#problems)
- [Development](#development)

## Install

You need a 64-bit Intel/AMD distro from about 2019 on, with systemd, BlueZ and a
Bluetooth LE adapter. Headset audio also needs PipeWire with `pactl`. Alpine,
Void and Artix aren't supported, and NixOS needs `appimage-run`.

1. Download `Switch2-Controllers-x86_64.AppImage` from the
   [releases page](https://github.com/PiersIdk/Switch2-Linux/releases).
2. Make it executable: right-click → Properties, or
   `chmod +x Switch2-Controllers-x86_64.AppImage`.
3. Open it and click **Set up**. You're only asked for your password if your
   system doesn't already allow virtual controllers.
4. Click **Add controller…** and hold **Sync** on the controller until its lights
   sweep. Add the left and right Joy-Con one at a time.

Setup copies the app to `~/.local/share/switch2-controllers`, starts a background
service (`nso-gc.service`) and adds **Switch 2 Controllers** to your app menu. You
can then delete the AppImage.

**To update,** download the new AppImage, open it and click **Update**. The app tells
you when there's a new version, by asking GitHub once a day while it's open; you can
turn that off on the Service page. **To uninstall,** use the Service page.

## Everyday use

Press any button on a paired controller and it connects. It turns off by itself
after 5 minutes without a button press, which you can change.

The app has a page for each controller, with its settings, a live view of its
sticks, and a button that measures them and sets the deadzones for you. Changes
apply straight away. **Appearance** on the Service page switches between light,
dark, and matching your desktop.

## Steam games

If a game's sticks do nothing, directions drop when you press a button, or the
controller isn't seen, the game is probably mixing up the controller and Steam's
copy of it. On the app's Service page, use **Fix a Steam game** to copy a launch
option, then paste it into that game's Properties → Launch Options in Steam:

```
~/.local/share/switch2-controllers/switch2-controllers game %command%
```

Turn the controller on before starting the game; it can sleep and reconnect while
you play. With Steam Input on, this hides the real controller from that game
(using bubblewrap, which Steam comes with). With it off, it tells the game the
controller's button layout. What it did is written to
`~/.config/nso-gc/last-game.log`.

## Emulators: motion and rumble

Motion is sent by a DSU (CemuHook) server at `127.0.0.1`, port `26760`. The slot is
the player number minus one, so player 1 is slot 0.

- **Ryujinx:** in the controller's motion settings, choose **CemuHook** and enter
  that address, port and slot. For rumble, turn rumble on and **Use HD Rumble** off,
  then restart Ryujinx. If the input settings look cleared when you reopen them,
  don't save: your settings can still be there.
- **Dolphin, Cemu and others:** add a DSU server with the same address and port in
  the motion settings.

Motion and rumble have been tested with the Pro Controller 2 in Ryujinx and Eden.

## Joy-Con 2

**As a pair:** with both connected, they act as one controller. Motion comes from the
right one; the left one's motion has its own DSU slot. To play with two people,
split them in the app or with `joycons split`. They pair up again the next time
they connect.

**On its own:** it's held sideways, with SL and SR as the shoulder buttons. For
upright, tick **Vertical mode** on its page. The buttons then work as labelled, so a
right Joy-Con's stick is the right stick.

**As a mouse:** rest a Joy-Con on a desk for a second and it becomes a mouse; lift it
and it's a controller again. L/R is left click, ZL/ZR is right click, pressing the
stick is middle click, and the stick scrolls. If it doesn't start on your desk, raise
the lift-off distance.

## Pro Controller 2

**Headphones:** plug them into the controller and pick **Pro Controller 2 Headphones**
as your sound output.

**Headset mic:** off by default, because motion controls work poorly or not at all
while it's on. Turn it on from the controller's page while the controller is
connected, then pick **Pro Controller 2 Headset Mic** as your sound input.

**GL and GR** can each act as another button. Otherwise games and Steam see them as
extra buttons.

## Commands

Everything in the app can also be done from a terminal. If you used the app's
setup, this makes the commands shorter:

```bash
alias s2c="$HOME/.local/share/switch2-controllers/switch2-controllers cli"
```

If you [installed without the app](#install-without-the-app), run
`.venv312/bin/python -m ngc` from the project folder instead of `s2c`.

### Controllers

| Command | What it does |
| ------- | ------------ |
| `s2c list` | Show saved controllers, with their addresses |
| `s2c pair` | Pair a controller: run it, then hold Sync. Waits 30 seconds (`--timeout 60` for longer) |
| `s2c pairing start` | Let the service pair anything held in Sync for 60 seconds, and return straight away |
| `s2c pairing stop` | Close that window early |
| `s2c remove --mac AA:BB:CC:DD:EE:FF` | Disconnect and forget a controller |
| `s2c joycons split` | Use a connected Joy-Con pair as two controllers |
| `s2c joycons join` | Make them one controller again |

### Settings

| Command | What it does |
| ------- | ------------ |
| `s2c settings` | Show every setting |
| `s2c settings get KEY` | Print one value |
| `s2c settings set KEY VALUE [KEY VALUE ...]` | Change one or more, for every controller |
| `s2c settings set KEY default` | Put one back to its default |
| `s2c settings --mac MAC ...` | Any of the above, for one controller. Its own values win over the shared ones, and `default` goes back to the shared one |

| Key | Values | Default | |
| --- | ------ | ------- | - |
| `stick_deadzone_left` | 0–50 | `0` | Left stick deadzone, % |
| `stick_deadzone_right` | 0–50 | `0` | Right stick deadzone, % |
| `enable_rumble` | on, off | `on` | Rumble |
| `idle_sleep_s` | 0–3600 | `300` | Turn off after this many seconds idle; 0 = never |
| `pro2_headphones` | on, off | `on` | Show the Pro Controller 2's headphones as a sound output |
| `pro2_mic` | on, off | `off` | Show its headset mic as a sound input. Only changes while a Pro Controller 2 is connected |
| `joycon_single_sideways` | on, off | `on` | A Joy-Con on its own is held sideways; off = upright |
| `joycon_mouse` | on, off | `on` | Mouse mode |
| `joycon_mouse_lift_off` | 100–3000 | `1000` | How far it can be lifted and still be a mouse |
| `joycon_mouse_speed` | 10–500 | `100` | Pointer speed, % |
| `joycon_scroll_speed` | 10–500 | `100` | Scroll speed, % |

### GL and GR

| Command | What it does |
| ------- | ------------ |
| `s2c backbutton show` | Show what they're set to |
| `s2c backbutton set GL A` | Make GL act as A |
| `s2c backbutton assign GR` | Make GR act as the next button you press, within 5 seconds |
| `s2c backbutton clear GL` | Put GL back to normal; leave out `GL` for both |

The buttons are `A B X Y L R ZL ZR PLUS MINUS L_STK R_STK UP DOWN LEFT RIGHT HOME CAPTURE C`.
These apply to every Pro Controller 2.

### The service

```bash
systemctl --user status nso-gc.service       # or start, stop, restart
systemctl --user enable --now nso-gc.service # start now and at login
journalctl --user -u nso-gc.service -f       # live log
```

## Make your own GUI

Your GUI needs the background service, but not our app. Run the app's setup once and
ignore the window, or [install without it](#install-without-the-app). Then there are
two ways to talk to the service, and you can mix them.

### Run the commands

The commands above exit with `0` if it worked and something else if not, and print a
message you can show. Their output is meant for people and may be reworded, so read
values from the file below instead.

### Read the live state

The service writes `~/.config/nso-gc/state.json` about every 1.5 seconds, and
straight after some changes. If `updated_at` (Unix time) is more than 8 seconds old,
treat the service as stopped.

| Field | |
| ----- | - |
| `headline`, `detail` | Status text to show |
| `hub_error` | A Bluetooth problem, or empty |
| `controllers` | A list, each with `mac`, `name`, `player`, `connected`, `battery_pct` (empty while off), `settings` (the values it uses) and `own_settings` (which of those are its own) |
| `settings` | The shared settings |
| `settings_count`, `settings_result` | The count goes up when a settings change has been handled. The result is `Saved.` or what was wrong |
| `pairing`, `pairing_left_s` | Whether a pairing window is open, and for how long |
| `joycons_connected`, `joycons_split` | How many Joy-Cons are on, and whether a pair is split |
| `pro2_connected`, `pro2_back_buttons` | How many Pro Controller 2s are on, and what GL and GR do |
| `back_button_capture`, `back_button_result` | Which button `assign` is waiting for, and how the last one went |

### Send requests

Instead of running commands, you can write a request to a file in
`~/.config/nso-gc/`. The service deletes the file when it takes it. Write to a
temporary name first and rename it, so it's never read half-written.

| File | Contents |
| ---- | -------- |
| `settings-request` | `{"stick_deadzone_left": 8, "enable_rumble": false}`, or for one controller `{"controller": "MAC", "changes": {"stick_deadzone_left": 12}}`. `null` resets a value |
| `pair-request` | `start` or `stop` |
| `remove-request` | A controller's address |
| `joycon-request` | `split` or `join` |
| `backbutton-request` | `assign GL`, `set GL A`, `clear GL` or `clear` |
| `monitor-request` | `{"controller": "MAC", "socket": "/path/to/socket"}` for live sticks, below |

Don't edit `config.json` while the service is running: it will overwrite your change.

### Live sticks and triggers

Bind a Unix datagram socket, write its path in `monitor-request`, and repeat the
request every second. You get 20 to 30 packets a second, which stop 3 seconds after
the last request. Each is 19 bytes: one byte, then four little-endian floats, then
two bytes (`<B4f2B` in Python's `struct`):

1. Which controller (0, or 1 for the second of a Joy-Con pair requested as `"MAC+MAC"`)
2. Left stick x and y, then right stick x and y, from -1 to 1 and before any deadzone.
   Up and right are positive
3. Left and right trigger, 0 to 255

### From Python

`ngc/client.py` does all this using only the standard library. Run this from the
project folder, or from `~/.local/share/switch2-controllers`:

```python
from ngc import client

state = client.live_state()          # None if the service isn't running
for c in (state or {}).get("controllers", []):
    print(c["player"], c["name"], "on" if c["connected"] else "off", c["battery_pct"])

ok, message = client.change_settings({"stick_deadzone_left": 8})
ok, message = client.change_settings({"stick_deadzone_left": 12}, "AA:BB:CC:DD:EE:FF")
client.send_request(client.PAIR_REQUEST_PATH, "start")
```

## Install without the app

This sets up only the service. You need git, a C compiler, Linux kernel headers and
[uv](https://docs.astral.sh/uv/). Clone it somewhere permanent, as the service runs
from that folder:

```bash
git clone https://github.com/PiersIdk/Switch2-Linux.git
cd Switch2-Linux
uv venv --python 3.12 .venv312
uv pip install --python .venv312 -r requirements.txt
mkdir -p ~/.config/systemd/user
sed "s#@PROJECT_DIR@#$PWD#g" systemd/nso-gc.service > ~/.config/systemd/user/nso-gc.service
systemctl --user daemon-reload
systemctl --user enable --now nso-gc.service
.venv312/bin/python -m ngc pair
```

Your user has to be able to write to `/dev/uinput`, which most desktop distros
already allow. If yours doesn't, add this udev rule and restart:

```bash
echo 'KERNEL=="uinput", SUBSYSTEM=="misc", TAG+="uaccess", OPTIONS+="static_node=uinput"' \
  | sudo tee /etc/udev/rules.d/70-switch2-controllers.rules
echo uinput | sudo tee /etc/modules-load.d/switch2-controllers.conf
```

Headset audio also needs libopus. To update, run `git pull`, repeat the
`uv pip install` line, then restart the service.

## Problems

- **It says FUSE is missing:** run the AppImage with `--appimage-extract-and-run`.
- **A controller won't connect:** Steam's constant Bluetooth scanning can get in the
  way. Close Steam and try again. If that helps, untick **Let Steam scan for
  Bluetooth controllers** on the Service page (shown if Steam has saved that setting).
- **Motion throws or aiming only register as a shake:** turn the headset mic off.
- **The window isn't see-through on KDE:** set **Appearance** to **Match system**.
  With the Better Blur DX effect, add `switch2-controllers` to its window class
  list and reopen the app.
- **Reporting a problem:** include the log from the Service page.

## Development

The controllers use Nintendo's own Bluetooth LE protocol. The service talks to them
over a raw L2CAP socket rather than through BlueZ's GATT layer, and gives each one a
virtual gamepad through `uinput`.

| Folder | |
| ------ | - |
| `ngc/` | The service and commands |
| `gui/` | The app and its installer |
| `docs/` | [Notes on the headset audio and motion formats](docs/headset-audio.md) |
| `packaging/`, `scripts/build-*.sh` | The AppImage |
| `tests/` | Run with `python -m pytest tests` |
| `system/`, `systemd/` | The service file, and a check that restarts the service if it gets stuck |
| `tools/` | Scripts for exploring the protocol |

To run the app from a checkout, install `requirements-gui.txt` as well and use
`python -m gui`. To build the AppImage, you need podman or docker:

```bash
bash scripts/build-appimage.sh   # makes dist/Switch2-Controllers-x86_64.AppImage
bash packaging/test-distros.sh   # opens it on five distros in containers
```

Pushing a tag like `v1.0.0` builds it on GitHub and publishes a release.

## Credits

- [trevlars/switch2-controllers-linux](https://github.com/trevlars/switch2-controllers-linux),
  the project this started from
- [TommyWabg/switch2-controllers-windows10-gyro](https://github.com/TommyWabg/switch2-controllers-windows10-gyro),
  for Switch 2 Bluetooth protocol research
- [joaorb64/joycond-cemuhook](https://github.com/joaorb64/joycond-cemuhook),
  [TheDrHax/ds4drv-cemuhook](https://github.com/TheDrHax/ds4drv-cemuhook) and
  [v1993/cemuhook-protocol](https://github.com/v1993/cemuhook-protocol), for the motion server
- [bleak](https://github.com/hbldh/bleak) and [python-evdev](https://github.com/gvalkov/python-evdev)

Licensed under [MIT](LICENSE). The AppImage also includes Qt and other
software under their own licences: see [the list](packaging/licenses/THIRD-PARTY.md).
