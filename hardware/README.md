# Hardware

A 3D printed case, a viewer for it and the wiring.

| Folder | Contents |
|---|---|
| `chassis/` | `deck_chassis.stl`, `deck_lid.stl` and `deck_model.py`, which generates them; dimensions are at the top of the file |
| `viewer/` | `deck_viewer.html`, a 3D view in the browser with rotate, lid lift and section cut |
| `wiring/` | [pin table](wiring/README.md) and `wiring.svg` |
| `reference/` | the original 2D sketches as PDF, v1 and the more complete v2 |

## Case

- Two parts: the chassis and a lid that carries the screens. The lid has no
  screws; side rails locate it and friction bumps hold it.
- Outer size 70 x 88 x 84 mm.
- Print the chassis on its back and the lid face down. The models were drawn for
  white PLA.
- Holes for MX switches are 14.2 mm square at 19.05 mm spacing. Keycaps are not
  part of the design.
- TFT window 50 x 36 mm, OLED window 28 x 16 mm.
- USB hole 9 x 7 mm in the right wall. A ledge supports the USB end of the Nano;
  fix the rest with hot glue or double-sided tape.
- The lid's TFT supports assume a 2.4" module with a 60.5 x 43 mm board. Measure
  yours before printing.

## Changing the model

```sh
cd hardware/chassis
python3 deck_model.py               # needs manifold3d, trimesh, numpy, shapely
python3 ../viewer/build_viewer.py   # rebuild the viewer with the new STL files
```

## Viewer

Open `viewer/deck_viewer.html` in a browser with WebGL. It needs an internet
connection, because it loads these from public CDNs:

| Component | Licence |
|---|---|
| [three.js](https://github.com/mrdoob/three.js) 0.147.0 and OrbitControls | MIT |
| [IBM Plex](https://github.com/IBM/plex) Sans and Mono, via Google Fonts | SIL OFL 1.1 |
