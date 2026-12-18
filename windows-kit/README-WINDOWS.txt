DECKD - Windows kit
===================

Kit ini berisi deckd untuk Windows (daemon + GUI + Python runtime lengkap).
Deckmon ada di foldernya sendiri: C:\deckmon.

CARA PASANG (sekali saja)
-------------------------
1. Ekstrak seluruh isi ZIP ini ke  C:\deckd
   (jangan dijalankan langsung dari dalam ZIP / folder Downloads).
2. Klik dua kali  SETUP-AUTOSTART.bat
   - memasang autostart di folder Startup Windows
   - membuat shortcut "deckd" di Start Menu untuk membuka GUI
   - langsung menjalankan daemon deckd di background
3. Selesai. Setiap login Windows, daemon deckd otomatis jalan.
   Untuk mengatur app/OBS/icon, buka Start Menu -> deckd.

TIDAK PERLU INSTALL PYTHON
--------------------------
Python 3.12 (embeddable) + pyserial, PyYAML, Pillow, PyQt5 sudah dibundel
di folder  python\  dan  python\Lib\site-packages.

YANG ADA DI FOLDER INI
----------------------
  deck.py, deck_gui.py, obs_client.py   program deckd
  config.yaml          konfigurasi (port auto, daftar app, OBS websocket)
  icons\               ikon yang dikirim ke layar TFT
  python\              runtime Python Windows + semua dependency
  deckd-launcher.vbs   menjalankan daemon tanpa jendela console
  deckd-gui.vbs        menjalankan GUI tanpa jendela console
  SETUP-AUTOSTART.bat  pasang autostart + shortcut Start Menu
  setup-autostart.ps1  dipanggil oleh SETUP-AUTOSTART.bat
  REMOVE-AUTOSTART.bat lepas autostart + shortcut Start Menu
  uninstall-autostart.ps1  dipanggil oleh REMOVE-AUTOSTART.bat
  deckd.ico            ikon shortcut Windows
  RUN-WINDOWS-TESTS.bat  test otomatis (runtime, GUI/Qt, daemon, autostart)
  windows_smoke_test.py  script test yang dipanggil RUN-WINDOWS-TESTS.bat
  HANDOFF-WINDOWS-TEST.md  panduan test manual untuk agen Windows

CARA PAKAI / PERINTAH
---------------------
- Buka pengaturan: Start Menu -> deckd, atau klik dua kali deckd-gui.vbs
- Start / Stop / Restart daemon: tombol di bar bawah GUI deckd
- "Start at login": checkbox di bar bawah GUI (Startup folder Windows)
- Log daemon: C:\deckd\deckd.log
- Cek proses: tasklist | findstr /I pythonw.exe
- Serial port: config.yaml memakai  port: auto  (mendeteksi otomatis
  Nano / CH340 / FTDI / CP210x). Kalau mau manual, isi mis.  port: COM3
  lalu restart daemon lewat GUI.
- OBS: klik chip OBS di header GUI, samakan host/port/password dengan
  Tools -> WebSocket Server Settings di OBS Windows.

TEST DI WINDOWS
--------------
Klik dua kali RUN-WINDOWS-TESTS.bat. Hasil lengkap ditulis ke
C:\deckd\WINDOWS-TEST-REPORT.txt. Test ini sempat stop/start daemon dan
toggle autostart sebentar, lalu mengembalikan state semula.

CATATAN DRIVER SERIAL
---------------------
Kalau Arduino Nano tidak terdeteksi di Windows (Device Manager ->
Ports (COM & LPT) tidak ada port baru saat Nano dicabut/dipasang):
install driver USB serial CH340 (Untuk clone Nano) atau FTDI (untuk
Nano asli), lalu colok ulang Nano dan restart daemon dari GUI.

TROUBLESHOOTING
---------------
- Daemon tidak jalan: buka C:\deckd\deckd.log, atau jalankan dari cmd:
    C:\deckd\python\python.exe C:\deckd\deck.py
- GUI tidak mau terbuka: jalankan dari cmd:
    C:\deckd\python\python.exe C:\deckd\deck_gui.py
- Kalau Windows menampilkan "Windows protected your PC" saat menjalankan
  file, klik "More info" -> "Run anyway". Bisa juga: klik kanan ZIP ->
  Properties -> Unblock sebelum diekstrak.
- Layar TFT/OLED tidak update: pastikan kabel USB Nano tersambung dan
  tidak dipakai program lain (Arduino IDE Serial Monitor).
