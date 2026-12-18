# HANDOFF - Test deckd + cek deckmon di Windows

Status dari Linux (18 Des 2026):

- `C:\deckd` sudah terisi lengkap (kode, `config.yaml`, `icons\`, runtime
  Python 3.12 embeddable + pyserial, PyYAML, Pillow, PyQt5).
- Autostart sudah terpasang:
  `C:\Users\fabri\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Startup\deckd-autostart.vbs`
- Shortcut GUI sudah ada:
  `C:\Users\fabri\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\deckd.lnk`
- `C:\deckmon` tidak diubah dari sisi Linux selain menyamakan sumber repo
  dengan file v5.1 yang sudah ada di sana (deckmon.exe, start-deckmon.bat,
  deckmon-watchdog.ps1, deckmon-launcher.vbs, README). Shortcut Startup
  `deckmon.lnk` tetap ada.
- Dari Linux tidak bisa menjalankan binary Windows (tidak ada Wine), jadi
  validasi runtime harus dilakukan dari Windows.

## 1. Test otomatis (wajib, paling cepat)

Di Windows, buka `cmd` lalu jalankan:

```bat
cd /d C:\deckd
RUN-WINDOWS-TESTS.bat
```

Atau klik dua kali `C:\deckd\RUN-WINDOWS-TESTS.bat`.

Yang diuji otomatis:

1. Runtime bundled: Python 3.12 + import `serial`, `yaml`, `PIL`, `PyQt5`.
2. `config.yaml` + auto-detect serial (`port: auto`) — mencetak COM port yang
   terdeteksi (boleh kosong kalau Nano belum dicabut/dipasang).
3. `deck.py --sim` (input `r`, `e`, `l`) — harus keluar `PAGE:`, `TFT:`,
   `IMG:64 (8192 bytes)`, `OBS:`, exit code 0.
4. PyQt5 platform Windows + `QFileIconProvider` + `save_icon` +
   `find_theme_icon` + `refresh_icon` tidak menimpa ikon custom yang ada.
5. Enumerasi aplikasi Start Menu via PowerShell; `deckd` harus muncul,
   OpenCode ikut terdeteksi kalau shortcut-nya valid.
6. Start / Stop / Restart daemon lewat fungsi GUI, cek `deckd.pid`,
   `deckd.log`, proses benar-benar hidup/mati, dan single-instance mutex
   (menjalankan `deck.py` kedua harus langsung keluar dengan pesan
   "another deckd instance is already running").
7. Toggle autostart VBS (disable/enable), cek isi + CRLF + quoting, lalu
   mengembalikan keadaan semula.
8. Kelengkapan file, script `.bat/.vbs/.ps1` harus CRLF, shortcut Startup dan
   Start Menu ada.
9. File deckmon v5.1 di `C:\deckmon` cocok hash SHA-256 dan `.bat` CRLF.
   Test ini TIDAK mengubah/menjalankan/mematikan deckmon.

Hasil otomatis ditulis ke:

```text
C:\deckd\WINDOWS-TEST-REPORT.txt
```

Catatan: test nomor 6 sempat stop/start/restart daemon. Kalau daemon sedang
jalan sebelum test, test membiarkannya tetap jalan; kalau sebelumnya mati,
test mengembalikannya ke mati.

## 2. Test manual / visual (kerjakan yang relevan)

Centang di laporan akhir. Kalau ada yang gagal, tulis pesan error persisnya.

### A. GUI deckd

- Buka Start Menu -> `deckd` (atau jalankan dari cmd:
  `C:\deckd\python\python.exe C:\deckd\deck_gui.py` supaya error terlihat).
- Jendela muncul tanpa jendela console, ikon dan font wajar.
- Header menampilkan `auto · 250000 baud`; chip OBS bisa diklik.
- Tombol Start / Stop / Restart bekerja, label service berubah
  Running/Stopped, tidak ada dialog error.
- Checkbox "Start at login" sesuai dengan keberadaan
  `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\deckd-autostart.vbs`.
- Klik "Add from installed apps" (Ctrl+I): daftar muncul (OpenCode, Chrome,
  deckd, dll), ikon tampil, pencarian bekerja. Tambahkan satu app lalu Save;
  cek `config.yaml` berubah dan file ikon muncul di `C:\deckd\icons\`.
- Klik "Refresh icons" (Ctrl+R): ikon non-placeholder yang sudah ada tidak
  berubah jadi placeholder.
- Tutup GUI lalu buka lagi: perubahan tersimpan.

### B. Serial + hardware Nano

- Colok Arduino Nano. Cek Device Manager -> Ports (COM & LPT) ada COMx baru.
  Kalau tidak ada: install driver CH340 (clone) atau FTDI (asli), colok ulang.
- Jalankan/restart daemon dari GUI. Lihat `C:\deckd\deckd.log`:
  harus ada `auto-detected serial port COMx` dan `opened COMx at 250000 baud`.
- Layar TFT menampilkan halaman + ikon, OLED menampilkan dashboard OBS.
- Tombol kiri/tengah/kanan di Nano mengganti halaman / menjalankan aksi.
- Cabut lalu colok ulang Nano saat daemon jalan: daemon harus reconnect
  otomatis dalam ~2 detik (tanpa restart).
- Kalau Nano tidak ada, cukup catat "hardware tidak dites".

### C. Launch aplikasi dari deck

- Di halaman OpenCode / Calculator / Files, tekan tombol tengah/aksi:
  aplikasi terbuka, tidak ada jendela console `cmd` yang tertinggal.
- OpenCode path:
  `C:\Users\fabri\AppData\Local\Programs\ai.opencode.desktop\OpenCode.exe`
  (kalau sudah pindah/versi baru, tambahkan lewat GUI, jangan edit manual).

### D. OBS (kalau OBS Windows sudah terpasang)

- Buka OBS -> Tools -> WebSocket Server Settings -> Enable WebSocket server,
  port 4455. Samakan password dengan `config.yaml` (saat ini
  `<REDACTED-OBS-PASSWORD>`) atau ganti lewat chip OBS di GUI lalu Test connection.
- Halaman Record / Pause / Next scene / Previous scene harus mengontrol OBS
  dan OLED menampilkan status REC/LIVE/OFFLINE dengan benar.
- Kalau OBS belum terpasang di Windows, tulis "OBS belum ada / skip".

### E. Autostart / login

- Pastikan Startup berisi `deckd-autostart.vbs` dan tidak ada proses deckd
  ganda. Logout/login Windows (atau jalankan
  `wscript.exe "C:\deckd\deckd-launcher.vbs"`), lalu cek:
  - `C:\deckd\deckd.pid` ada dan proses `pythonw.exe` hidup.
  - `C:\deckd\deckd.log` bertambah.
  - Menjalankan launcher lagi tidak membuat instance kedua.
- Cek shortcut Start Menu `deckd.lnk` membuka GUI.
- Opsional: `C:\deckd\REMOVE-AUTOSTART.bat` menghapus autostart + shortcut;
  `SETUP-AUTOSTART.bat` memasangnya kembali.

### F. deckmon (hanya verifikasi, jangan rusak)

- Jangan hapus/ubah `C:\deckmon\config.windows.json`, `adbkey`, atau backup
  `.bak-*` di sana.
- Pastikan shortcut Startup `deckmon.lnk` masih valid dan menunjuk
  `C:\deckmon\deckmon-launcher.vbs`.
- Kalau deckmon sedang jalan, cek `C:\deckmon\deckmon-watchdog.log` dan
  `C:\deckmon\deckmon-start.log` tidak menunjukkan error baru. Kalau perlu,
  jalankan `C:\deckmon\start-deckmon.bat` atau lewat shortcut Startup.
- File yang diharapkan (SHA-256):
  - `deckmon.exe` = `d0835b7707d15043f4ed755069d4452fc20c052318e51c7aaaef7d0e278c4bc8`
  - `start-deckmon.bat` = `88560289e6fa1693ab07c020b116e6c4219fa49f8767e0f574128201a8fa01cd`
  - `deckmon-watchdog.ps1` = `4be4d9183986f9b41bbef9f8e1abbf765aef28d744e3e6936e19387e3295682a`
  - `deckmon-launcher.vbs` = `c1ba93c70654fcab983a0cff35dfbd7ff5ae2981a57d1e8d95c0e884e9f660e1`

## 3. Laporan akhir untuk agen Windows

Tulis ringkasan ke `C:\deckd\WINDOWS-TEST-REPORT.md` (atau tambahkan bagian
di bawah report txt), dengan format:

```text
Tanggal:
Agen/sesi:

A. RUN-WINDOWS-TESTS.bat: PASS/FAIL (exit code, ringkasan)
B. GUI manual: PASS/FAIL (catatan)
C. Serial + Nano: PASS/FAIL/SKIP (COM port, isi log)
D. Launch app: PASS/FAIL (OpenCode/Calculator/Files)
E. OBS: PASS/FAIL/SKIP (versi OBS, error)
F. Autostart/login: PASS/FAIL/SKIP
G. deckmon: PASS/FAIL (hash cocok? startup shortcut? log?)
Masalah yang ditemukan + langkah reproduksi + error persis:
Perubahan file yang dilakukan (kalau ada):
```

Kalau ada bug yang bisa diperbaiki langsung di `C:\deckd`, perbaiki lalu
catat file yang diubah beserta diff/salinannya. Jangan mengubah file di
`C:\deckmon` kecuali benar-benar perlu; jangan hapus `config.yaml` atau
`icons\` milik user.
