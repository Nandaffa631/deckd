# Wiring

Diagram: [wiring.svg](wiring.svg). Digambar ulang dari wiring yang dipakai dan sudah jalan (kode test dan firmware).

## Pin

| Fungsi | Pin Nano | Ke |
|---|---|---|
| Tombol Left | D2 | switch, sisi lain ke GND (INPUT_PULLUP) |
| Tombol Enter | D3 | switch, sisi lain ke GND |
| Tombol Right | D4 | switch, sisi lain ke GND |
| OLED SDA | A4 | SDA, alamat I2C 0x3C |
| OLED SCL | A5 | SCL |
| TFT RST | D8 | lewat pembagi tegangan |
| TFT DC | D9 | lewat pembagi tegangan |
| TFT CS | D10 | lewat pembagi tegangan |
| TFT SDA (MOSI) | D11 | lewat pembagi tegangan |
| TFT SCL (SCK) | D13 | lewat pembagi tegangan |

Pin `OUT` dan `TF-CS` di modul TFT (slot SD) tidak dipakai.

## Pembagi tegangan (5V ke 3.3V)

Dipasang di lima jalur Nano ke TFT: pin Nano, 1k, titik tengah ke pin TFT, lalu 2k ke GND.
2k dibuat dari dua resistor 1k seri. Jalur OLED dan tombol tidak butuh pembagi.

## Urutan fisik tombol

Di sketch urutan fisik tombol adalah kiri, kanan, enter. Firmware memetakan D2 = Left,
D3 = Enter, D4 = Right, jadi posisi 1 ke D2, posisi 2 ke D4, posisi 3 ke D3.

## Daya

Pakai pin 5V Nano, bukan Vin. VCC OLED dan TFT disesuaikan dengan modul masing-masing
(banyak modul TFT punya regulator onboard, cek tulisan di PCB).
