# Testing deckd on Windows

This guide assumes an assembled kit in `C:\deckd` (see the Windows section of
`README.md`).

## Automated test

```bat
cd /d C:\deckd
RUN-WINDOWS-TESTS.bat
```

The result is written to `C:\deckd\WINDOWS-TEST-REPORT.txt`.

The script was written for one machine, and some of its checks fail on any
other setup unless you edit `windows_smoke_test.py`:

- `config.yaml` must have at least four pages, starting with OpenCode and
  Calculator, with Files third and Record fourth, and baud 250000.
- `icons\opencode.png` must exist.
- A separate program called deckmon must be installed in `C:\deckmon`, with a
  `deckmon.lnk` entry in the Startup folder. Its files are compared by SHA-256.
  The test does not change or run them.

It checks:

1. the bundled Python 3.12 and the `serial`, `yaml`, `PIL` and `PyQt5` imports
2. `config.yaml` and serial port detection (no port is fine if the Nano is
   unplugged)
3. `deck.py --sim` with scripted button presses
4. rendering of the screen assets by `deck_assets.py`
5. PyQt5 icon extraction, and that a custom icon is not overwritten
6. the list of apps from the Start Menu
7. start, stop and restart of the daemon, and that a second instance exits
8. turning autostart off and on, then restoring it
9. that the files are present, the `.bat`, `.vbs` and `.ps1` files use CRLF, and
   the shortcuts exist
10. the deckmon files

The daemon is stopped and started during test 7. It is left in the state it was
in before.

## Manual checks

Note the exact error message for anything that fails.

### GUI

- Open deckd from the Start Menu. To see errors, run
  `C:\deckd\python\python.exe C:\deckd\deck_gui.py` instead.
- The window opens without a console window.
- The header shows the port and `250000 baud`, and the OBS chip can be clicked.
- Start, Stop and Restart work and the state changes between Running and
  Stopped.
- The **Start at login** box matches whether `deckd-autostart.vbs` exists in
  `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup`.
- **From installed** (Ctrl+I) lists apps with icons and search works. Add one,
  save, and check that `config.yaml` changed and an icon appeared in
  `C:\deckd\icons\`.
- **Refresh icons** (Ctrl+R) does not replace an existing icon with a
  placeholder.
- Close and reopen the GUI. The change is still there.

### Nano

- Plug in the Nano. Device Manager, under Ports (COM & LPT), shows a new COM
  port. If not, install the CH340 or FTDI driver and plug it in again.
- Restart the daemon. `C:\deckd\deckd.log` shows
  `auto-detected serial port COMx`, `opened COMx at 250000 baud` and
  `nano speaks protocol v4` (`v3` with old firmware).
- The TFT shows the page and icon. The OLED shows the OBS screen or your image.
- The three buttons change page and run the page.
- Holding Open for 0.6 s switches the OLED mode.
- Unplug and replug the Nano. The daemon reconnects without a restart.

### Apps and OBS

- Press Open on an app page. The app opens and no console window stays behind.
- With OBS installed, enable its WebSocket server (Tools, WebSocket Server
  Settings), enter the same password in the GUI, and check that record, pause
  and scene pages control OBS.

### Autostart

- Log out and in. `deckd.pid` exists, `pythonw.exe` is running and `deckd.log`
  grows.
- Running `wscript.exe C:\deckd\deckd-launcher.vbs` again does not start a
  second daemon.
- The Start Menu shortcut opens the GUI.
- `REMOVE-AUTOSTART.bat` removes the Startup entry and shortcut.
  `SETUP-AUTOSTART.bat` adds them again.

## Report

```text
Date:
Automated test: PASS/FAIL (exit code, failed checks)
GUI: PASS/FAIL
Nano: PASS/FAIL/SKIP (COM port, log lines)
Apps: PASS/FAIL
OBS: PASS/FAIL/SKIP (OBS version)
Autostart: PASS/FAIL/SKIP
Problems, with steps to reproduce and the exact error:
Files changed:
```

Remove passwords and personal paths before you share a report or log.
