"""Tiny numpy z-buffer renderer: flat shading + crease/silhouette lines. No GPU."""
import math
import numpy as np


def basis(az, el):
    a, e = math.radians(az), math.radians(el)
    cam = np.array([math.sin(a) * math.cos(e), -math.cos(a) * math.cos(e), math.sin(e)])
    fwd = -cam
    right = np.cross(fwd, [0, 0, 1.0]); right /= np.linalg.norm(right)
    up = np.cross(right, fwd)
    return fwd, right, up


def render(meshes, az, el, size=(1100, 900), ss=2, bg=(233, 234, 238), pad=0.06):
    """meshes: list of (trimesh, rgb 0..1). Returns uint8 HxWx3."""
    Wd, Hd = size[0] * ss, size[1] * ss
    fwd, right, up = basis(az, el)
    light1 = -fwd * 0.6 - right * 0.5 + up * 0.7
    light2 = -fwd * 0.5 + right * 0.6 + up * 0.2
    light1 /= np.linalg.norm(light1); light2 /= np.linalg.norm(light2)

    allv = np.concatenate([m.vertices for m, _ in meshes])
    sx_all, sy_all = allv @ right, allv @ up
    x0, x1, y0, y1 = sx_all.min(), sx_all.max(), sy_all.min(), sy_all.max()
    sc = min(Wd * (1 - 2 * pad) / (x1 - x0), Hd * (1 - 2 * pad) / (y1 - y0))
    ox = (Wd - sc * (x1 - x0)) / 2 - sc * x0
    oy = (Hd - sc * (y1 - y0)) / 2 + sc * y1

    zbuf = np.full((Hd, Wd), np.inf)
    col = np.zeros((Hd, Wd, 3))
    nrm = np.zeros((Hd, Wd, 3))
    oid = np.full((Hd, Wd), -1, dtype=np.int32)
    bgc = np.array(bg) / 255.0
    col[:] = bgc

    for k, (mesh, base) in enumerate(meshes):
        v, f, n = mesh.vertices, mesh.faces, mesh.face_normals
        px = v @ right * sc + ox
        py = oy - v @ up * sc
        pz = v @ fwd
        base = np.asarray(base)
        for fi in range(len(f)):
            if n[fi] @ fwd >= -1e-9:
                continue                      # back face
            a, b, c = f[fi]
            xs = np.array([px[a], px[b], px[c]]); ys = np.array([py[a], py[b], py[c]])
            zs = np.array([pz[a], pz[b], pz[c]])
            xmin, xmax = int(max(0, math.floor(xs.min()))), int(min(Wd - 1, math.ceil(xs.max())))
            ymin, ymax = int(max(0, math.floor(ys.min()))), int(min(Hd - 1, math.ceil(ys.max())))
            if xmax < xmin or ymax < ymin:
                continue
            d = (ys[1] - ys[2]) * (xs[0] - xs[2]) + (xs[2] - xs[1]) * (ys[0] - ys[2])
            if abs(d) < 1e-12:
                continue
            gx, gy = np.meshgrid(np.arange(xmin, xmax + 1) + 0.5, np.arange(ymin, ymax + 1) + 0.5)
            w0 = ((ys[1] - ys[2]) * (gx - xs[2]) + (xs[2] - xs[1]) * (gy - ys[2])) / d
            w1 = ((ys[2] - ys[0]) * (gx - xs[2]) + (xs[0] - xs[2]) * (gy - ys[2])) / d
            w2 = 1 - w0 - w1
            m = (w0 >= -1e-9) & (w1 >= -1e-9) & (w2 >= -1e-9)
            if not m.any():
                continue
            z = w0 * zs[0] + w1 * zs[1] + w2 * zs[2]
            sub = zbuf[ymin:ymax + 1, xmin:xmax + 1]
            upd = m & (z < sub)
            if not upd.any():
                continue
            sub[upd] = z[upd]
            shade = 0.30 + 0.55 * max(0.0, n[fi] @ light1) + 0.25 * max(0.0, n[fi] @ light2)
            col[ymin:ymax + 1, xmin:xmax + 1][upd] = np.clip(base * shade, 0, 1)
            nrm[ymin:ymax + 1, xmin:xmax + 1][upd] = n[fi]
            oid[ymin:ymax + 1, xmin:xmax + 1][upd] = k

    # outlines: silhouette (id / depth jump) and creases (normal jump)
    edge = np.zeros((Hd, Wd), dtype=bool)
    zf = np.where(np.isinf(zbuf), 1e6, zbuf)
    for dy, dx in ((0, 1), (1, 0)):
        za, zb = zf[:Hd - dy, :Wd - dx], zf[dy:, dx:]
        e = np.abs(za - zb) > 1.5
        e |= (oid[:Hd - dy, :Wd - dx] != oid[dy:, dx:])
        e |= (nrm[:Hd - dy, :Wd - dx] * nrm[dy:, dx:]).sum(-1) < 0.8
        edge[:Hd - dy, :Wd - dx] |= e
    col[edge] = col[edge] * 0.35

    img = col.reshape(Hd // ss, ss, Wd // ss, ss, 3).mean(axis=(1, 3))
    return (np.clip(img, 0, 1) * 255).astype(np.uint8)
