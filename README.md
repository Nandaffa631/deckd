# deckd

deckd runs a small stream deck made from an Arduino Nano, three buttons and two
screens, on Linux and Windows. The Nano reads the buttons and draws the screens.
The PC keeps the list of pages, starts apps, talks to OBS and renders the icons
and text. `deck_gui.py` edits the pages without hand-editing YAML.

## What it does

The 320x240 TFT shows the current page: a 64x64 icon, a title, a subtitle, page
dots and three button labels. Page changes slide, the pressed button lights up,
and starting an app shows a progress line.

The 128x64 OLED shows either OBS stats or an image or GIF that you choose.

The buttons are Left (D2), Open (D3) and Right (D4). In the printed case they
sit in the order Left, Right, Open. Left and Right change page, and Open runs
the page. Holding Open for 0.6 s switches the OLED mode. The GUI and the
firmware call this the middle button.

## What it needs

- Arduino Nano (ATmega328P, 16 MHz)
- ST7789 TFT, 320x240, SPI
- SSD1306 OLED, 128x64, I2C address 0x3C
- three switches and fifteen 1k resistors for the TFT level dividers
- Linux or Windows with Python 3 and the packages in `requirements.txt`
- for the background service on Linux, systemd user services
- for OBS control, OBS 28 or newer (optional)

Wiring is in [`hardware/wiring/`](hardware/wiring/README.md) and the printed
case in [`hardware/`](hardware/README.md). In short: TFT on D8 (RST), D9 (DC),
D10 (CS), D11 (MOSI) and D13 (SCK) through dividers, OLED on A4 and A5, buttons
on D2, D3 and D4 to ground.

## Install on Linux

From the folder you cloned:

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp config.example.yaml config.yaml
```

If `venv` reports that `ensurepip` is missing, run
`sudo apt install python3-venv` first.

To use the serial port without root, join the `dialout` group, then log out and
back in:

```sh
sudo usermod -aG dialout "$USER"
```

Find the port with the Nano plugged in:

```sh
ls /dev/ttyUSB* /dev/ttyACM*
python -m serial.tools.list_ports
```

Put it under `port:` in `config.yaml`, or use `port: auto` to let deckd look for
a CH340, FTDI, CP210x or Arduino port. Then flash the firmware (see below).

## Run

```sh
python deck.py            # with the hardware
python deck.py --sim      # without it: type l, e, r or h, then Enter
python deck_gui.py        # edit pages and control the service
```

If the serial port is missing or the Nano is unplugged, the daemon tries again
every 2 s.

In simulation `l`, `e` and `r` are the three buttons and `h` is a long press on
Open. The daemon prints what it would send to old firmware (`PAGE:`, `TFT:`,
`OBS:`, `IMG:64`). Open still runs the command of the current page, so check
`config.yaml` before pressing `e`. Stop with Ctrl-C.

## Run as a service

```sh
./install.sh --dry-run    # show what would be written and run
./install.sh
systemctl --user start deckd.service
```

`install.sh` needs the `.venv` folder above and no sudo. It writes
`~/.config/systemd/user/deckd.service` and a menu entry for the GUI in
`~/.local/share/applications/deckd.desktop`, and enables the service at login.
It does not start it.

The unit sets `DISPLAY=:0` and `PATH` to `~/.local/bin`, `/usr/local/bin`,
`/usr/bin` and `/bin`. Commands elsewhere need their full path.

```sh
journalctl --user -u deckd -f    # logs
./uninstall.sh                   # remove the unit and the menu entry
```

## Add pages

Open the GUI, then use **From installed** (Ctrl+I) to pick an app, **+ Add app**
(Ctrl+N) for a shell command, or **+ OBS** for OBS actions. **Save changes**
(Ctrl+S) writes `config.yaml`. A running daemon notices the change within about
a second.

On Linux the list of installed apps comes from `/usr/share/applications` and
`~/.local/share/applications`. Hidden entries are skipped and `%U`-style field
codes are removed from the command.

**Run now** runs the selected page from the GUI. The bar at the bottom starts,
stops and restarts the service and has a **Start at login** box.

The GUI never opens the serial port.

## OLED modes

| Mode | What the OLED shows |
|---|---|
| OBS stats (`obs`) | state, one large timer, CPU use, frame rate, dropped frames |
| Image or GIF (`media`) | your file, in black and white |

Choose it on the **OLED screen** tab of the GUI, where you can also drop a file
onto the card, or in `config.yaml`:

```yaml
oled:
  mode: obs        # obs | media
  file: ""         # GIF, PNG, JPG or WebP; relative paths start at the deckd folder
  fit: cover       # cover | contain
  dither: auto     # auto | bayer | floyd
  invert: false
  fps: 15          # 1 to 30
```

The file is converted once into `cache/oled-<hash>.o1`, with at most 600 frames.
Transparent areas become black. `auto` uses a Bayer pattern for animations,
which stays steady between frames, and Floyd-Steinberg for still images.

A long press on Open switches mode. The choice is kept in
`~/.local/state/deckd/state.json` (Windows: `%LOCALAPPDATA%\deckd\state.json`)
until the `oled:` block in the config changes. With no usable file, the OLED
stays on the OBS stats.

When the footer does not have room for words, dropped frames appear as a down
arrow and a count. While streaming the number counts frames the stream skipped;
otherwise it counts frames OBS skipped while encoding.

## OBS

deckd talks to the obs-websocket v5 server built into OBS 28 and newer. It has
its own client, so there is nothing extra to install.

1. In OBS open **Tools**, then **WebSocket Server Settings**.
2. Tick **Enable WebSocket server** and note the port (default 4455) and
   password.
3. In the deckd GUI click the **OBS** chip, enter the host, port and password,
   and press **Test connection**.
4. Press **Save settings**, then **Save changes**.

```yaml
obs:
  host: 127.0.0.1
  port: 4455
  password: ""     # leave empty if OBS does not require one
```

The password is stored in plain text in `config.yaml`. The GUI writes that file
with mode 0600. It is listed in `.gitignore`; do not commit it.

| Group | Actions |
|---|---|
| Recording | toggle, start, stop, pause or resume, pause, resume |
| Streaming | toggle, start, stop |
| Virtual camera | toggle, start, stop |
| Replay buffer | save, start, stop |
| Scenes | next, previous |
| Studio mode | toggle |

OBS is polled once a second. While it is unreachable, OBS pages show
`OBS offline`. An action pressed then stays queued and runs when the connection
returns, which can start a recording later than you expect.

## config.yaml

```yaml
port: /dev/ttyUSB0
baud: 250000

apps:
  - name: Firefox
    command: firefox
    icon: icons/firefox.png

  - name: Record
    action: obs.record.toggle
    icon: icons/placeholder-record.png
```

Each page has a `name` and either a shell `command` or an OBS `action`. The GUI
keeps keys it does not know when it saves. On Linux, apps started from the deck
run in their own systemd scope when `systemd-run` works, so restarting the
service does not close them.

### Icons

For the TFT, `deck_assets.py` uses the first of these that applies:

1. `icon_file:`, your own image
2. a bundled glyph from `icons/glyphs/` for OBS and some system actions
3. on Linux, an `icon:` with no `theme_icon:` (one picked by hand)
4. the desktop icon theme, SVG first, then the largest PNG
5. the saved `icon:`
6. a generic glyph

A page gets a system glyph when its name or command looks like microphone mute,
mute, lock screen, screenshot, night light, show desktop or terminal. Rendered
pages are cached in `cache/`. Set `DECKD_ICON_THEME` to force an icon theme.

Text uses the Inter font if it is installed, otherwise Segoe UI on Windows or
DejaVu Sans. Titles that do not fit are cut with an ellipsis.

## Firmware

The sketch is `firmware/deckd_nano/deckd_nano.ino` and a built copy is in
`firmware/deckd_nano.hex`. It uses no Arduino libraries. It takes 15564 bytes of
flash and 1719 of the 2048 bytes of SRAM.

Flash it in one of two ways.

- Arduino IDE: open the sketch, select board **Arduino Nano** and upload. If the
  upload does not answer, choose **ATmega328P (Old Bootloader)**.
- Linux: `tools/flash-firmware.sh [hex] [port] [backup-dir]`. It tries both
  bootloader speeds, saves the present flash to `~/deckd-firmware-backup`,
  writes and verifies, and writes the backup again if that fails. It stops
  `deckd.service` meanwhile. It needs `avrdude` from the IDE or the system, and
  only looks for `/dev/ttyUSB*` ports, so pass the port if yours differs.

`tools/build-firmware.sh` rebuilds the hex with the AVR core installed by the
Arduino IDE. After changing colours, geometry or `icons/deckd.svg`, run
`python tools/gen_firmware_assets.py` first.

## Protocol v4

250000 baud. The daemon sends `HELLO:4`. If no `CAP` line comes back after three
tries, it uses the old line protocol. The new firmware also accepts that line
protocol, so old and new halves work together.

Nano to PC, as ASCII lines:

| Line | Meaning |
|---|---|
| `BTN:L`, `BTN:E`, `BTN:R` | Left, Open, Right |
| `BTN:H` | Open held for 0.6 s |
| `CAP:4\|1152\|192\|0` or `\|1` | version, icon bytes, window; 1 answers `HELLO`, 0 means the Nano is waiting |
| `NAK` | a frame was damaged; the daemon sends the screen again |
| `PONG` | answer to `PING` |
| `RDY` | ready for a raw icon (old protocol) |

A byte `0x80|n` from the Nano is a credit: `n * 16` bytes were consumed. The PC
keeps at most 192 bytes unacknowledged.

PC to Nano, as binary frames: `0x80|type`, length (1 to 128, OLED up to 129),
payload, CRC-8 (polynomial 0x07 over type, length and payload).

| Type | Frame | Payload |
|---|---|---|
| 2 | PAGE | page, total, direction, flags, accent RGB565 |
| 3 | ICON_BEGIN | length (u16 LE), 1 to 14 colours (RGB565 BE) |
| 4 | ICON_DATA | next bytes of the 64x64 RLE4 icon |
| 5 | FILL | x (u16), y, width (u16), height, colour |
| 6 | STRIP | y, x (u16), width, rows, palette, 2-bit text runs |
| 7 | OLED_PAGE | page (bit 7 set if packbits), data |
| 8 | STATUS | 0 idle, 1 launching, 2 ok, 3 error |
| 11 | PING | sequence number |

When bytes stay unacknowledged after a burst, the daemon sends a `PING` (after
10 ms, or 150 ms after a small amount of OLED data) so the Nano can detect a
lost byte. After a `BYE` line, or 13 s without any byte, the Nano returns to its
waiting screen. The codecs are in `deck_proto.py`.

The old protocol is `PAGE:<page>|<total>`, `TFT:<title>|<subtitle>`,
`OBS:<online>|<rec>|<paused>|<recSec>|<stream>|<streamSec>|<cam>`, and `IMG:64`
followed, after `RDY`, by 8192 bytes of RGB565.

## Windows

[`windows-kit/`](windows-kit/README-WINDOWS.txt) holds the launchers and setup
scripts for a self-contained folder. The Python runtime and packages are not in
this repository, so you assemble the folder yourself:

1. Make a folder such as `C:\deckd` and put an embeddable Python 3.12 in
   `python\`, with pyserial, PyYAML, Pillow and PyQt5 in
   `python\Lib\site-packages`.
2. From Linux or another bash shell, run
   `tools/sync-windows-kit.sh <that folder>`. It copies the programs, icons and
   scripts and does not touch `config.yaml` or `python\`.
3. Add a `config.yaml` with `port: auto` and your own Windows commands.
4. Run `SETUP-AUTOSTART.bat`. It adds a Startup entry and a Start Menu shortcut
   and starts the daemon.

On Windows the GUI controls a background process instead of a systemd service.
The daemon writes `deckd.pid` and `deckd.log` in its folder and allows one
instance per session. Install the CH340 or FTDI driver if no COM port appears.
Installed apps are read from Start Menu shortcuts. A `/dev/...` port in the
config is treated as `auto`.

## Tests

```sh
python -m unittest discover -s tests      # no hardware, no OBS
python tools/nanosim/acceptance.py        # needs gcc, Pillow, PyQt5, PyYAML
```

The second command runs the built hex on a simulated ATmega328P and checks
button latency, frame time, lost presses and link recovery. It does not replace
a look at the real screens.

## Limits

- The layout is fixed to three buttons and these two screen types and sizes.
- Page dots are not drawn when there are more than 16 pages.
- The OLED is 1-bit, so images lose their shades.
- `tools/flash-firmware.sh` and `install.sh` are for Linux.
- The Windows smoke test expects one particular configuration, see
  [`HANDOFF-WINDOWS-TEST.md`](HANDOFF-WINDOWS-TEST.md).

## Third-party software

| Component | Licence |
|---|---|
| [pyserial](https://github.com/pyserial/pyserial) | BSD |
| [PyYAML](https://github.com/yaml/pyyaml) | MIT |
| [Pillow](https://github.com/python-pillow/Pillow) | MIT-CMU |
| [PyQt5](https://www.riverbankcomputing.com/software/pyqt/) | GPL v3 (or commercial) |

The 3D viewer has its own list in [`hardware/README.md`](hardware/README.md).
App icons saved in `icons/` from applications and icon themes remain under their
owners' licences and trademarks.
