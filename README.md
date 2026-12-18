# deckd

Small Python 3 daemon for a 3-button, 2-screen Arduino Nano "stream deck" on
Linux Mint and Windows. The Nano only reports button presses, draws the UI, and
displays icons; the PC keeps the menu, launches apps, talks to OBS, and runs the
service. `deck_gui.py` edits the deck without hand-editing YAML.

The 320x240 TFT (landscape) shows the current page (icon, title, page dots,
button hints).
The 128x64 OLED is now an **OBS dashboard** instead of a CPU/RAM/temp panel:
it shows recording/streaming/virtual-camera state, a live timer, and whether
OBS is reachable.

## Protocol (250000 baud, ASCII lines)

- Nano to PC: `BTN:L`, `BTN:E`, `BTN:R`, and `RDY` during an icon transfer.
- PC to Nano:
  - `PAGE:<page>|<total>`
  - `TFT:<title>|<subtitle>`
  - `OBS:<online>|<rec>|<paused>|<recSec>|<stream>|<streamSec>|<cam>`
  - `IMG:64`, then wait up to 2 seconds for `RDY`, then send 8192 raw bytes
    (64x64 RGB565, big-endian, row-major).

`PAGE:` keeps the TFT page dots correct on OBS pages, whose subtitles are status
text instead of a `page/total` counter. Older firmware ignores the line.

`OBS:` fields are integers: `1`/`0` flags followed by elapsed seconds. The
firmware renders the OLED dashboard and blinks the REC/LIVE dot locally, so the
PC only needs to send a new line when the state or timer changes.

After every TFT update, the daemon sends the selected page's icon when one is
set. The firmware must use 250000 baud, matching `baud:` in `config.yaml`.

## Setup with a virtual environment

```sh
cd /home/nandaffa/deckd
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

If `venv` reports that `ensurepip` is missing, install the system venv package
first: `sudo apt install python3-venv`.

An existing `.venv` is already present in this folder; use it directly if you
do not need a fresh install. OBS control uses a small built-in obs-websocket v5
client (`obs_client.py`) and needs no extra pip package.

## Run

```sh
source .venv/bin/activate

python deck.py            # real hardware
python deck.py --sim      # no hardware: type l, e, r + Enter
python deck_gui.py        # app/OBS manager and service controls
```

In simulation, outgoing lines are printed to the terminal, including
`PAGE:...`, `TFT:...`, `OBS:...`, and `IMG:64 (8192 bytes)`. Press `Ctrl-C` to
stop. Only the `Test` app (`touch /tmp/deck_test`) is harmless; edit the real
app commands as needed.

The GUI never opens the serial port. It edits `config.yaml`, files under
`icons/`, polls OBS in a background thread for the header status chip, sends an
action when you press **Run now**, and controls the deckd user service through
`systemctl --user`.

## Add an app or OBS action

1. Start the GUI: `python deck_gui.py`.
2. Click **Add from installed apps** (search by name, then pick), **Add app**
   for a custom shell command, or **+ OBS** for a dedicated OBS action. Save.
3. Leave `deck.py` running: it notices the new `config.yaml` within about one
   second and resends the current page.

Installed apps come from `/usr/share/applications` and
`~/.local/share/applications`; `NoDisplay=true` and `Hidden=true` entries are
skipped. Field codes such as `%U`, `%u`, `%f`, and `%F` are removed from `Exec`.

The **+ OBS** dialog lists all supported actions and lets you add several at
once. OBS pages show an `OBS` badge in the app list, a dedicated action card,
live state, and a **Run now** button. They are otherwise normal pages, so you
can reorder them with the arrow buttons. The sample layout uses the compact
record/pause/stream toggles; add explicit start, stop, pause, and resume pages
from **+ OBS** if you prefer separate buttons.

## OBS WebSocket integration

deckd uses the obs-websocket v5 server built into OBS 28 and newer. Enable it
inside OBS:

1. Open **Tools → WebSocket Server Settings**.
2. Tick **Enable WebSocket server**.
3. Note the port (default `4455`) and set/copy the password.
4. In deckd, click the **OBS** chip in the header, enter the same host, port,
   and password, then press **Test connection**.
5. Press **Save settings**, then **Save changes**.

The settings live in `config.yaml`:

```yaml
obs:
  host: 127.0.0.1
  port: 4455
  password: your-websocket-password
```

The password is stored in plain text in `config.yaml`; keep that file readable
only by your user. If OBS does not require authentication, leave it empty.

The daemon polls OBS once per second in a background thread. The OLED shows:

- `REC` / `PAUSE` + recording timer
- `LIVE` + stream timer when streaming
- `REC`, `LIVE`, and `CAM` badges in the top row
- `OFFLINE` with a short hint when OBS is unreachable

Supported actions:

- Recording: toggle, start, stop, pause/resume, pause, resume
- Streaming: toggle, start, stop
- Virtual camera: toggle, start, stop
- Replay buffer: save, start, stop
- Scenes: next, previous
- Studio mode: toggle

If OBS is closed or the WebSocket server is disabled, OBS pages show
`OBS offline` and actions are queued until the connection returns. Nothing is
launched through the shell for OBS pages.

## Icons and config format

`config.yaml` keeps `port:`, `baud:`, an optional `obs:` block, and the page
list. Each page has either a shell `command:` or an `action:`:

```yaml
port: /dev/ttyUSB0
baud: 250000

obs:
  host: 127.0.0.1
  port: 4455
  password: ""

apps:
  - name: Firefox
    command: firefox
    icon: icons/firefox.png

  - name: Record
    action: obs.record.toggle
    icon: icons/record.png
```

The GUI resolves each entry from the current desktop icon theme with
`QIcon.fromTheme`, using the `.desktop` `Icon=` name, the OBS action mapping,
or a best guess from the command, and writes a 64x64 transparent PNG under
`icons/<slug>.png`. The optional `theme_icon:` key stores that theme name for
later refreshes; `deck.py` ignores it.

Use **Refresh icons** to redo every entry at once. Entries with no matching
theme icon get a generated `icons/placeholder-<slug>.png` and a `placeholder`
badge in the list.

`deck.py` accepts any PNG, scales it to fit 64x64 without distortion, pads with
black, composites transparency onto black, and caches the resulting 8192 RGB565
bytes in memory.

## deckmon integration

Optional deckmon actions are ordinary shell pages whose command calls the
local [deckmon](../projects/deckmon) HTTP API on `127.0.0.1:8080`. Add them
with **Add app** or keep them in `config.yaml`. They are independent of the OBS
integration and are not required.

## Find the serial port

With the Nano plugged in:

```sh
ls /dev/ttyUSB* /dev/ttyACM*
dmesg | tail -20
python -m serial.tools.list_ports
```

Usually it is `/dev/ttyUSB0` (or `/dev/ttyACM0`). Put that path under `port:` in
`config.yaml`. `deck.py` also reconnects automatically if the port or baud rate
changes in the config.

## Allow serial access without root

Add your user to the `dialout` group, then log out and back in:

```sh
sudo usermod -aG dialout "$USER"
groups    # after logging in again, should include dialout
```

## Install as a user service

```sh
./install.sh --dry-run   # print the unit, desktop entry, and commands
./install.sh             # write them and enable at login
systemctl --user start deckd.service
systemctl --user status deckd.service
```

`install.sh` needs no sudo. It writes
`~/.config/systemd/user/deckd.service` and
`~/.local/share/applications/deckd.desktop`, then enables the unit at login.
It does **not** start the service. The desktop entry opens `deck_gui.py` from
the app menu without a terminal.

The GUI status bar shows `running`, `stopped`, or `not installed` and provides
Start, Stop, Restart, and **Start at login** controls, all through
`systemctl --user`.

After changing the firmware or `baud:` in `config.yaml`, restart the daemon so
both sides use 250000 baud:

```sh
systemctl --user restart deckd.service
```

### Logs

```sh
journalctl --user -u deckd -f
```

### Uninstall

```sh
./uninstall.sh --dry-run
./uninstall.sh
```

This removes the user unit and desktop entry only; the repo and icons remain.

## Windows

The ready-to-copy standalone Windows folder lives in `windows-kit/`; see
[`windows-kit/README-WINDOWS.txt`](windows-kit/README-WINDOWS.txt). It bundles
an embeddable Python 3.12 runtime with pyserial, PyYAML, Pillow, and PyQt5, so
**no Python install is needed on Windows**.

1. Copy everything in `windows-kit/` to `C:\deckd` (or extract
   `deckd-windows-kit.zip` there).
2. Run `SETUP-AUTOSTART.bat` once. It creates `deckd-autostart.vbs` in the
   Windows Startup folder, a `deckd` shortcut in the Start Menu, and starts the
   daemon hidden in the background.
3. Open **Start Menu → deckd** for the GUI. Start, Stop, Restart, and
   **Start at login** now use the Windows background process + Startup folder
   instead of `systemctl --user`.

Windows specifics:

- `config.yaml` defaults to `port: auto` (detects CH340/FTDI/CP210x/Arduino
  serial ports) and the GUI reads/writes the same YAML format. A leftover
  `/dev/ttyUSB0` in config is also treated as `auto` on Windows.
- Install the CH340 or FTDI USB serial driver if Device Manager shows no COM
  port when the Nano is plugged in.
- Installed apps are read from Start Menu `.lnk` shortcuts via PowerShell
  (`WScript.Shell`), and icons are extracted through `QFileIconProvider`.
  `Refresh icons` keeps an existing non-placeholder PNG if no Windows icon can
  be resolved.
- The daemon writes `deckd.pid` and `deckd.log` in `C:\deckd`. Only one daemon
  instance runs per session (named Windows mutex).
- Launching apps uses a detached Windows process; `deck.py` does not rely on
  POSIX `select` in `--sim` mode on Windows.
- `windows_smoke_test.py` / `RUN-WINDOWS-TESTS.bat` and
  `HANDOFF-WINDOWS-TEST.md` document and automate Windows-side verification.

## Behavior notes

- The daemon retries an unavailable serial port every 2 seconds, so starting it
  before the Nano is plugged in is safe. It reconnects after unplug/replug.
- It waits 2 seconds after opening the port because the Nano resets on connect.
- OBS status is polled in a background thread; the serial loop stays
  responsive if OBS is slow or offline.
- The OLED blinks the REC/LIVE dot locally at 2 Hz while recording or
  streaming. The rest of the dashboard updates when state or timers change.
- Unknown or malformed input lines, including `RDY` outside an icon transfer,
  are ignored.
