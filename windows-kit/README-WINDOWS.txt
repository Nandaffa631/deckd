deckd - Windows kit
===================

This folder runs deckd on Windows: the daemon, the GUI and a bundled Python
runtime. The runtime is not part of the source repository; see the Windows
section of the repository README for how to assemble the kit.

INSTALL
-------
1. Put the whole folder at  C:\deckd
   If it came as a ZIP, extract it first. Do not run it from inside the ZIP.
2. Double-click  SETUP-AUTOSTART.bat
   - adds an entry to the Windows Startup folder
   - adds a "deckd" shortcut to the Start Menu that opens the GUI
   - starts the daemon in the background
3. The daemon now starts at every login. To edit pages, OBS settings and
   icons, open Start Menu -> deckd.

PYTHON
------
You do not need to install Python if the kit has its  python\  folder, with
Python 3.12 (embeddable) and pyserial, PyYAML, Pillow and PyQt5 in
python\Lib\site-packages.

FILES
-----
  deck.py, deck_gui.py, obs_client.py   the programs
  deck_assets.py, deck_proto.py, deck_oled.py
                           icon and text rendering, Nano protocol, OLED
  config.yaml              port, pages and OBS settings
  icons\                   icons
  python\                  Python runtime and packages
  deckd-launcher.vbs       starts the daemon without a console window
  deckd-gui.vbs            starts the GUI without a console window
  SETUP-AUTOSTART.bat      adds autostart and the Start Menu shortcut
  setup-autostart.ps1      used by SETUP-AUTOSTART.bat
  REMOVE-AUTOSTART.bat     removes autostart and the shortcut
  uninstall-autostart.ps1  used by REMOVE-AUTOSTART.bat
  deckd.ico                shortcut icon
  RUN-WINDOWS-TESTS.bat    automated test
  windows_smoke_test.py    used by RUN-WINDOWS-TESTS.bat
  HANDOFF-WINDOWS-TEST.md  test guide

USE
---
- Settings: Start Menu -> deckd, or double-click deckd-gui.vbs
- Start, stop, restart: buttons in the bar at the bottom of the GUI
- "Start at login": checkbox in the same bar
- Daemon log: C:\deckd\deckd.log
- Check the process:  tasklist | findstr /I pythonw.exe
- Serial port: with  port: auto  in config.yaml the Nano is found by itself
  (CH340, FTDI, CP210x, Arduino). To set it by hand use for example
  port: COM3
- OBS: click the OBS chip in the GUI and enter the host, port and password
  from OBS, Tools -> WebSocket Server Settings.

OLED SCREEN
-----------
On the "OLED screen" tab of the GUI choose "OBS stats" or "Image or GIF" (GIF,
PNG, JPG, WebP; you can drop a file onto the card), then save. On the deck,
hold the Open button for 0.6 s to switch.

FIRMWARE
--------
Upload firmware\deckd_nano from the repository to the Nano with the Arduino
IDE. Older firmware still works with this daemon.

TEST
----
Double-click RUN-WINDOWS-TESTS.bat. The result is written to
C:\deckd\WINDOWS-TEST-REPORT.txt. The test stops and starts the daemon and
changes autostart for a moment, then restores both. It expects one particular
configuration; read HANDOFF-WINDOWS-TEST.md first.

SERIAL DRIVER
-------------
If no new port appears under Device Manager -> Ports (COM & LPT) when you plug
in the Nano, install the CH340 (common on clones) or FTDI USB serial driver,
plug the Nano in again and restart the daemon.

TROUBLESHOOTING
---------------
- The daemon does not run: read C:\deckd\deckd.log, or start it from cmd:
    C:\deckd\python\python.exe C:\deckd\deck.py
- The GUI does not open: start it from cmd:
    C:\deckd\python\python.exe C:\deckd\deck_gui.py
- "Windows protected your PC": if you trust the files, click "More info", then
  "Run anyway". You can also unblock the ZIP in its Properties before you
  extract it.
- The screens do not update: check the USB cable and close any other program
  using the port, such as the Arduino IDE Serial Monitor.
