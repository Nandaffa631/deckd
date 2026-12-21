#!/usr/bin/env python3
"""Stream deck enclosure: chassis + lid. All units in mm.

Axes: X = width (left to right), Y = depth (0 = front of switch shelf),
Z = height (0 = bottom). Everything marked PARAM can be edited.
Run:  python3 deck_model.py   -> writes deck_chassis.stl and deck_lid.stl
"""
import math
import sys
import numpy as np
from shapely.geometry import Polygon, box as sbox
from shapely.geometry.polygon import orient
from manifold3d import Manifold, CrossSection

# ------------------------------------------------------------------ PARAMS
W = 70.0            # front width (7 cm)
BASE_H = 15.0       # switch shelf height (1.5 cm)
SHELF = 20.0        # flat shelf depth (2 cm)
CH_RUN, CH_RISE = 3.0, 4.0     # chamfer 0.3 x 0.4 (0.5 cm slope)
UP_D = 45.0         # upright depth (4.5 cm)
TAIL_RUN, TAIL_DROP = 20.0, 15.0   # rear slope: 2 cm run, 1.5 cm drop (2.5 cm long)
FACE_H = 65.0       # face height (6.5 cm)
WALL = 2.4          # wall thickness
CORNER_R = 11.0     # apple-like corner, top-left of the face
CORNER_N = 4.0      # superellipse exponent (2 = circle, higher = squarer)

LID_T = 3.0         # lid plate thickness
FIT = 0.2           # clearance lid rails <-> chassis

TFT_X0, TFT_W, TFT_H = 10.0, 50.0, 36.0     # window 5 x 3.6 cm, 1 cm margins
TFT_BOTTOM = 3.5                            # window bottom above face bottom
OLED_W, OLED_H = 28.0, 16.0                 # window 2.8 x 1.6 cm
OLED_GAP = 5.0                              # gap above TFT window (0.5 cm)
TFT_BOARD = (60.5, 43.0)                    # ASSUMED 2.4" module PCB, measure yours

MX_PITCH = 19.05
MX_HOLE = 14.2      # 14 mm + print tolerance
MX_RELIEF = 16.4    # underside relief so the plate is 1.5 mm at the cutout
MX_PLATE = 1.5
KEY_Y = 10.5        # switch center depth on the shelf

USB_SIDE = "right"  # "right" or "left" wall (viewed from the front)
USB_Y0, USB_W, USB_H = 15.0, 9.0, 7.0   # hole starts 1.5 cm behind the face
USB_Z0 = 40.0       # hole bottom above the face bottom (sketch label reads "9cm", drawn ~4 cm)

NANO_LEDGE = True   # small ledge + 45 deg gusset under the Nano's USB end (prints without support)

# ---------------------------------------------------------------- DERIVED
Y_FACE = SHELF + CH_RUN
Z_FACE0 = BASE_H + CH_RISE
Z_TOP = Z_FACE0 + FACE_H
Y_TOPBACK = Y_FACE + UP_D
Y_REAR = Y_TOPBACK + TAIL_RUN
Z_REARTOP = Z_TOP - TAIL_DROP


# ---------------------------------------------------------------- HELPERS
def cs_from(poly):
    """Shapely polygon -> manifold CrossSection (exterior + holes)."""
    poly = orient(poly, 1.0)   # exterior CCW, holes CW
    rings = [np.array(poly.exterior.coords[:-1], dtype=float)]
    rings += [np.array(r.coords[:-1], dtype=float) for r in poly.interiors]
    return CrossSection(rings)


def ext_x(poly_yz, x0, x1):
    """Extrude a (Y,Z) polygon along X from x0 to x1."""
    m = Manifold.extrude(cs_from(poly_yz), x1 - x0)
    # local (x,y,z) -> world (X=z, Y=x, Z=y)
    M = np.array([[0, 0, 1, x0], [1, 0, 0, 0], [0, 1, 0, 0]], dtype=float)
    return m.transform(M)


def ext_y(poly_xz, y0, y1):
    """Extrude an (X,Z) polygon along Y from y0 to y1."""
    m = Manifold.extrude(cs_from(poly_xz), y1 - y0)
    # local (x,y,z) -> world (X=x, Y=-z+y1, Z=y)
    M = np.array([[1, 0, 0, 0], [0, 0, -1, y1], [0, 1, 0, 0]], dtype=float)
    return m.transform(M)


def cube(x0, x1, y0, y1, z0, z1):
    return Manifold.cube([x1 - x0, y1 - y0, z1 - z0]).translate([x0, y0, z0])


def squircle_front():
    """Front outline (X,Z): 70 wide, Z_TOP tall, top-left corner rounded."""
    cx, cz = CORNER_R, Z_TOP - CORNER_R
    pts = [(0, 0), (W, 0), (W, Z_TOP), (CORNER_R, Z_TOP)]
    steps = 40
    for i in range(1, steps):
        t = (math.pi / 2) * (1 - i / steps)
        x = cx - CORNER_R * (math.cos(t) ** (2 / CORNER_N))
        z = cz + CORNER_R * (math.sin(t) ** (2 / CORNER_N))
        pts.append((x, z))
    pts.append((0, Z_TOP - CORNER_R))
    return Polygon(pts)


def logo_polys(x0, z_top):
    """Engraved logo (stack of bars on two legs), sketch top-left. Returns (X,Z) polygons."""
    s = []
    def r(xa, xb, za, zb):
        s.append(sbox(x0 + xa, z_top - zb, x0 + xb, z_top - za))
    r(0.0, 11.0, 0.0, 1.8)            # top bar
    r(1.2, 4.2, 1.7, 2.8)             # second row, left
    r(6.8, 9.8, 1.7, 2.8)             # second row, right
    r(4.0, 7.0, 1.7, 3.8)             # center stem (overlaps neighbours: no pinch points)
    r(3.0, 4.3, 3.6, 8.0)             # left leg
    r(6.7, 8.0, 3.6, 8.0)             # right leg
    return s


# ------------------------------------------------------------------ CHASSIS
def build_chassis():
    side = Polygon([(0, 0), (Y_REAR, 0), (Y_REAR, Z_REARTOP), (Y_TOPBACK, Z_TOP),
                    (Y_FACE, Z_TOP), (Y_FACE, Z_FACE0), (SHELF, BASE_H), (0, BASE_H)])
    front = squircle_front()
    side_in = side.buffer(-WALL, join_style=2)
    front_in = front.buffer(-WALL)

    outer = ext_x(side, 0, W) ^ ext_y(front, -1, Y_REAR + 1)
    cavity = ext_x(side_in, 0, W) ^ ext_y(front_in, -1, Y_REAR + 1)

    ch = outer - cavity

    # open the face for the lid (lid plate occupies Y_FACE .. Y_FACE+LID_T)
    ch = ch - cube(-1, W + 1, Y_FACE - 0.5, Y_FACE + LID_T, Z_FACE0, Z_TOP + 1)

    # bulkhead behind the chamfer: seats the lid, closes the switch compartment
    ch = ch + cube(WALL - 0.01, W - WALL + 0.01, Y_FACE - 0.01, Y_FACE + WALL, WALL - 0.01, Z_FACE0)
    # wire pass-through from switch compartment to main cavity
    ch = ch - cube(W / 2 - 7, W / 2 + 7, Y_FACE - 1, Y_FACE + WALL + 1, 5, 11)

    # MX switch cutouts on the shelf plate, left / right / enter
    for i in (-1, 0, 1):
        xc = W / 2 + i * MX_PITCH
        ch = ch - cube(xc - MX_HOLE / 2, xc + MX_HOLE / 2, KEY_Y - MX_HOLE / 2, KEY_Y + MX_HOLE / 2,
                       BASE_H - WALL - 1, BASE_H + 1)
        ch = ch - cube(xc - MX_RELIEF / 2, xc + MX_RELIEF / 2, max(WALL, KEY_Y - MX_RELIEF / 2),
                       KEY_Y + MX_RELIEF / 2, BASE_H - WALL - 1, BASE_H - MX_PLATE)
    # ribs under the shelf plate, between switches (stiffness + bridging)
    for xr in (W / 2 - MX_PITCH / 2, W / 2 + MX_PITCH / 2):
        ch = ch + cube(xr - 0.8, xr + 0.8, WALL + 0.5, SHELF - 1.0, WALL - 0.01, BASE_H - WALL + 0.01)

    # USB hole for the Arduino Nano (side wall of the upright)
    y0 = Y_FACE + USB_Y0
    z0 = Z_FACE0 + USB_Z0
    xs =(W - WALL - 1, W + 1) if USB_SIDE == "right" else (-1, WALL + 1)
    ch = ch - cube(xs[0], xs[1], y0, y0 + USB_W, z0, z0 + USB_H)

    # Nano ledge: supports the USB end, sits between the pin-header housings
    if NANO_LEDGE:
        z_pcb_bottom = z0 + USB_H / 2 - 1.95 - 1.6   # USB centre sits ~1.95 above PCB top
        ycn = y0 + USB_W / 2
        sgn = -1 if USB_SIDE == "right" else 1
        x_wall = ((W - WALL) if USB_SIDE == "right" else WALL) - sgn * 0.01
        xa, xb = sorted((x_wall, x_wall + sgn * 10.0))
        ch = ch + cube(xa, xb, ycn - 6, ycn + 6, z_pcb_bottom - WALL, z_pcb_bottom)
        gus = Polygon([(x_wall, z_pcb_bottom - WALL - 8), (x_wall, z_pcb_bottom - WALL + 0.01),
                       (x_wall + sgn * 8, z_pcb_bottom - WALL + 0.01)])
        ch = ch + ext_y(gus, ycn - 6, ycn + 6)

    # two fins behind the bulkhead: stiffen the base and let the bulkhead print without support
    for xf in (23.0, 47.0):
        ch = ch + cube(xf - 1, xf + 1, Y_FACE + WALL - 0.01, Y_REAR - WALL + 0.01, WALL - 0.01, Z_FACE0)
    # small pry notch at the lid's bottom edge
    ch = ch - cube(W / 2 - 6, W / 2 + 6, Y_FACE - 0.5, Y_FACE + 1.2, Z_FACE0 - 1.2, Z_FACE0 + 0.01)
    return ch


# ---------------------------------------------------------------------- LID
def build_lid():
    front = squircle_front()
    lid_out = front.intersection(sbox(-1, Z_FACE0, W + 1, Z_TOP + 1))
    lid = ext_y(lid_out, Y_FACE, Y_FACE + LID_T)

    tft_z0 = Z_FACE0 + TFT_BOTTOM
    oled_z0 = tft_z0 + TFT_H + OLED_GAP
    oled_x0 = TFT_X0 + TFT_W - OLED_W

    # windows
    lid = lid - cube(TFT_X0, TFT_X0 + TFT_W, Y_FACE - 1, Y_FACE + LID_T + 1, tft_z0, tft_z0 + TFT_H)
    lid = lid - cube(oled_x0, oled_x0 + OLED_W, Y_FACE - 1, Y_FACE + LID_T + 1, oled_z0, oled_z0 + OLED_H)

    # engraved logo, top-left (0.6 mm deep)
    for p in logo_polys(11.0, Z_TOP - 2.5):
        lid = lid - ext_y(p, Y_FACE - 1, Y_FACE + 0.6)

    # side rails: locate the lid in the chassis, friction bumps hold it
    yb = Y_FACE + LID_T
    z0r, z1r = Z_FACE0 + 0.3, Z_TOP - WALL - FIT
    xl = (WALL + FIT, WALL + FIT + 1.6)
    xr = (W - WALL - FIT - 1.6, W - WALL - FIT)
    for xa, xb in (xl, xr):
        lid = lid + cube(xa, xb, yb - 0.01, yb + 8, z0r, z1r)
    for zb in (Z_FACE0 + 14, Z_FACE0 + 46):
        lid = lid + cube(xl[0] - 0.35, xl[0] + 0.01, yb + 1.5, yb + 6.5, zb, zb + 6)
        lid = lid + cube(xr[1] - 0.01, xr[1] + 0.35, yb + 1.5, yb + 6.5, zb, zb + 6)

    # TFT locators: two feet under the board and two blocks over its top edge
    board_z0 = Z_FACE0 + 1.0
    board_z1 = board_z0 + TFT_BOARD[1]
    for xa in (8.0, 62.0):
        lid = lid + cube(xa, xa + 4.0, yb - 0.01, yb + 4.5, Z_FACE0, board_z0)
        lid = lid + cube(xa, xa + 4.0, yb - 0.01, yb + 4.5, board_z1 + 0.3, board_z1 + 1.9)
    return lid


# --------------------------------------------------------------------- MAIN
def to_trimesh(m):
    import trimesh
    mesh = m.to_mesh()
    return trimesh.Trimesh(np.asarray(mesh.vert_properties)[:, :3], np.asarray(mesh.tri_verts), process=True)


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "."
    ch, lid = build_chassis(), build_lid()
    to_trimesh(ch).export(f"{out}/deck_chassis.stl")
    to_trimesh(lid).export(f"{out}/deck_lid.stl")
    print("chassis vol", round(ch.volume() / 1000, 2), "cm3  bbox", [round(v, 1) for v in ch.bounding_box()])
    print("lid vol", round(lid.volume() / 1000, 2), "cm3  bbox", [round(v, 1) for v in lid.bounding_box()])
