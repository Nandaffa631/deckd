#!/usr/bin/env python3
"""Verify meshes and render a preview sheet (painter's algorithm, no GPU needed)."""
import sys
import numpy as np
import trimesh
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.collections import PolyCollection
import deck_model as D
from deck_model import cube, to_trimesh


def view_basis(az, el):
    a, e = math.radians(az), math.radians(el)
    cam = np.array([math.sin(a) * math.cos(e), -math.cos(a) * math.cos(e), math.sin(e)])
    fwd = -cam
    right = np.cross(fwd, [0, 0, 1.0]); right /= np.linalg.norm(right)
    up = np.cross(right, fwd)
    return fwd, right, up


import math


def render(ax, meshes, az, el, title):
    fwd, right, up = view_basis(az, el)
    light = -fwd * 0.7 + right * -0.45 + up * 0.55
    light /= np.linalg.norm(light)
    polys, cols, depth = [], [], []
    allv = []
    for mesh, base in meshes:
        v, f = mesh.vertices, mesh.faces
        tri = v[f]
        n = mesh.face_normals
        shade = 0.38 + 0.62 * np.clip(n @ light, 0, 1)
        shade = np.where(n @ fwd > 0, shade * 0.55, shade)   # back faces (seen through cuts) darker
        c = np.clip(np.outer(shade, base), 0, 1)
        sx = tri @ right
        sy = tri @ up
        polys.append(np.stack([sx, sy], axis=-1))
        cols.append(c)
        depth.append((tri @ fwd).mean(axis=1))
        allv.append(np.stack([v @ right, v @ up], axis=-1))
    polys = np.concatenate(polys); cols = np.concatenate(cols); depth = np.concatenate(depth)
    order = np.argsort(-depth)
    pc = PolyCollection(polys[order], facecolors=cols[order], edgecolors=cols[order], linewidths=0.25)
    ax.add_collection(pc)
    allv = np.concatenate(allv)
    pad = 6
    ax.set_xlim(allv[:, 0].min() - pad, allv[:, 0].max() + pad)
    ax.set_ylim(allv[:, 1].min() - pad, allv[:, 1].max() + pad)
    ax.set_aspect("equal"); ax.axis("off")
    ax.set_title(title, fontsize=11, color="#333333")


def main():
    ch_m, lid_m = D.build_chassis(), D.build_lid()
    ch, lid = to_trimesh(ch_m), to_trimesh(lid_m)

    print("== mesh checks ==")
    for name, m in (("chassis", ch), ("lid", lid)):
        print(f"{name}: watertight={m.is_watertight} winding_ok={m.is_winding_consistent} "
              f"volume={m.volume/1000:.2f} cm3 bodies={len(m.split(only_watertight=False))} "
              f"bbox={np.round(m.bounds[1]-m.bounds[0],1).tolist()}")
    print("fits Bambu A1 mini bed (180x180x180):",
          all((m.bounds[1]-m.bounds[0]) < 180).item() if False else all(np.all((m.bounds[1]-m.bounds[0]) < 180) for m in (ch, lid)))

    inter = (ch_m ^ lid_m).volume()
    print(f"assembled interference volume: {inter:.1f} mm3 (expect only tiny friction bumps)")

    # point probes: True = solid, False = empty
    zf = D.Z_FACE0
    probes = {
        "TFT window empty": (lid, (35, D.Y_FACE + 1.5, zf + D.TFT_BOTTOM + D.TFT_H / 2), False),
        "OLED window empty": (lid, (46, D.Y_FACE + 1.5, zf + D.TFT_BOTTOM + D.TFT_H + D.OLED_GAP + D.OLED_H / 2), False),
        "lid plate solid between windows": (lid, (35, D.Y_FACE + 1.5, zf + D.TFT_BOTTOM + D.TFT_H + 2.5), True),
        "logo recess empty (0.3 mm deep)": (lid, (11.0 + 5.5, D.Y_FACE + 0.3, D.Z_TOP - 2.5 - 0.9), False),
        "squircle corner removed": (lid, (0.8, D.Y_FACE + 1.5, D.Z_TOP - 0.8), False),
        "MX hole 1 empty": (ch, (D.W / 2 - D.MX_PITCH, D.KEY_Y, D.BASE_H - 0.8), False),
        "MX hole 2 empty": (ch, (D.W / 2, D.KEY_Y, D.BASE_H - 0.8), False),
        "MX hole 3 empty": (ch, (D.W / 2 + D.MX_PITCH, D.KEY_Y, D.BASE_H - 0.8), False),
        "shelf plate solid beside hole": (ch, (D.W / 2 - D.MX_PITCH / 2, D.KEY_Y, D.BASE_H - 1.0), True),
        "USB hole empty": (ch, (D.W - 1.2, D.Y_FACE + D.USB_Y0 + D.USB_W / 2, zf + D.USB_Z0 + D.USB_H / 2), False),
        "side wall solid next to USB hole": (ch, (D.W - 1.2, D.Y_FACE + D.USB_Y0 + D.USB_W + 2, zf + D.USB_Z0 + D.USB_H / 2), True),
        "Nano ledge solid": (ch, (D.W - D.WALL - 4, D.Y_FACE + D.USB_Y0 + D.USB_W / 2, D.Z_FACE0 + D.USB_Z0 + D.USB_H / 2 - 1.95 - 1.6 - 1.0), True),
        "fin behind bulkhead solid": (ch, (23.0, 50.0, 10.0), True),
        "slope wall solid": (ch, (D.W / 2, D.Y_TOPBACK + 10, D.Z_TOP - 0.75 * 10 - 1.0), True),
        "cavity empty (upright)": (ch, (D.W / 2, D.Y_FACE + 20, 40), False),
        "rear wall solid": (ch, (D.W / 2, D.Y_REAR - 1.0, 30), True),
        "bulkhead solid": (ch, (D.W / 2 - 15, D.Y_FACE + 1.0, 12), True),
        "wire slot empty": (ch, (D.W / 2, D.Y_FACE + 1.0, 8), False),
    }
    ok = True
    for k, (m, p, want) in probes.items():
        mf = ch_m if m is ch else lid_m
        r = 0.15
        pc = cube(p[0]-r, p[0]+r, p[1]-r, p[1]+r, p[2]-r, p[2]+r)
        got = (mf ^ pc).volume() > 0.5 * (2*r)**3
        flag = "ok " if got == want else "FAIL"
        ok &= (got == want)
        print(f"  [{flag}] {k}: solid={got}")
    print("all probes ok:", ok)

    # key dimensions measured on the meshes (compare with sketch)
    print("== measured vs sketch ==")
    print(f" total width  {ch.bounds[1][0]-ch.bounds[0][0]:.1f}  (sketch 70)")
    print(f" total height {ch.bounds[1][2]:.1f}  (face 65 + chamfer 4 + shelf 15 = 84)")
    print(f" total depth  {ch.bounds[1][1]:.1f}  (20+3+45+20 = 88; sketch total says 83)")
    print(f" face height  {D.Z_TOP-D.Z_FACE0:.1f}  (sketch 65)")

    # ------------------------------------------------------- render sheet
    import raster
    from PIL import Image, ImageDraw, ImageFont
    white = np.array([0.95, 0.95, 0.93])
    cream = np.array([0.86, 0.89, 0.95])
    lid_exploded = lid.copy(); lid_exploded.apply_translation([0, -34, 0])
    half_t = to_trimesh(ch_m ^ cube(-1, 35, -1, 100, -1, 100))
    half_lid_t = to_trimesh(lid_m ^ cube(-1, 35, -1, 100, -1, 100))

    def label(img, text):
        im = Image.fromarray(img); d = ImageDraw.Draw(im)
        try:
            font = ImageFont.truetype("DejaVuSans.ttf", 26)
        except Exception:
            font = ImageFont.load_default()
        d.text((24, 18), text, fill=(50, 50, 55), font=font)
        return np.array(im)

    tiles = [
        label(raster.render([(ch, white), (lid, cream)], -38, 24), "depan kiri, assembled"),
        label(raster.render([(ch, white), (lid, cream)], 148, 26), "belakang kanan, lubang USB"),
        label(raster.render([(ch, white), (lid_exploded, cream)], -38, 22), "lid dilepas"),
        label(raster.render([(half_t, white), (half_lid_t, cream)], 62, 24), "potongan tengah, isi dalam"),
    ]
    sheet = np.vstack([np.hstack(tiles[:2]), np.hstack(tiles[2:])])
    Image.fromarray(sheet).save("deck_preview.png")

    v1 = label(raster.render([(ch, white), (lid, cream)], 0, 0, size=(900, 800)), "tampak depan")
    v2 = label(raster.render([(ch, white), (lid, cream)], 90, 0, size=(900, 800)), "tampak samping kanan")
    Image.fromarray(np.hstack([v1, v2])).save("deck_views.png")
    print("rendered deck_preview.png, deck_views.png")


if __name__ == "__main__":
    main()
