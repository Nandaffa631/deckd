# Hardware

Casing 3D print, viewer, dan wiring untuk stream deck.

| Folder | Isi |
|---|---|
| `chassis/` | `deck_chassis.stl`, `deck_lid.stl`, dan `deck_model.py` (generator parametrik, ukuran bisa diubah di bagian atas file) |
| `viewer/` | `deck_viewer.html`: buka langsung di browser (putar, lepas lid, potong penampang). `build_viewer.py` membangun ulang dari STL |
| `wiring/` | `wiring.svg` dan tabel pin |
| `reference/` | sketsa 2D asli (PDF), v1 awal dan v2 yang lebih lengkap |

## Casing

- Dua bagian: chassis dan lid (panel layar depan, tanpa sekrup, ditahan rel samping dan tonjolan gesek).
- Ukuran luar 70 x 88 x 84 mm. Muat di bed Bambu A1 mini.
- Cetak PLA putih. Chassis posisi belakang di bawah (tanpa support), lid muka di bawah.
- Keycap tidak didesain, pakai keycap sendiri. Lubang switch MX 14,2 mm dengan jarak 19,05 mm.
- Lubang USB 9 x 7 mm di dinding kanan. Nano ditahan ledge di sisi USB, sisanya lem tembak atau double tape.
- Jendela TFT 50 x 36 mm, OLED 28 x 16 mm.

Regenerate STL: `cd chassis && python3 deck_model.py` (butuh `manifold3d`, `trimesh`, `numpy`, `shapely`).
Setelah itu `python3 viewer/build_viewer.py` untuk memperbarui viewer.

Sudah dicetak dan fit sesuai ukuran di atas.
