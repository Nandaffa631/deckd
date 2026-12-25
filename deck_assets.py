"""Everything the Nano and OLED show, rendered ahead of time on the PC.

The daemon imports this module for cache keys, subtitles and file readers, so
the top level is standard library only. Pillow and PyQt5 are imported inside the
builders, which run in a short-lived helper process:

    python deck_assets.py build --config config.yaml --cache cache

cache/<key>.d4           ready-made icon, title and subtitle frames for a page
cache/oled-<key>.o1      a GIF or image converted for the 128x64 OLED
cache/oled-font-<n>.bin  glyph bitmaps the daemon composes the OBS screen from
"""

import json
import os
import struct
import subprocess
import sys

# The embeddable Python in the Windows kit does not add the script's folder.
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import deck_oled
import deck_proto as proto
import obs_client

try:                      # the built-in SHA-1: hashlib would load OpenSSL, ~4 MB
    from _sha1 import sha1
except ImportError:
    from hashlib import sha1

VERSION = 2          # bump when the rendering changes, so caches rebuild
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
GLYPH_DIR = os.path.join(BASE_DIR, "icons", "glyphs")
IS_WINDOWS = os.name == "nt"
PLACEHOLDER_PREFIX = "placeholder-"
LAUNCHING = "Launching..."
MONO_TINT = (236, 244, 246)
MAX_MEDIA_FRAMES = 600
OLED_W, OLED_H = 128, 64
FONT_FILE = f"oled-font3-{VERSION}.bin"


# ---- subtitles (shared by the daemon and the builder) -----------------------
def status_subtitle(action, status):
    """Short TFT subtitle for an OBS action page."""
    if not status.get("connected"):
        return "OBS offline"
    if action.startswith("obs.record."):
        if status.get("paused"):
            return "PAUSED"
        if status.get("recording"):
            return "Recording"
        return "Ready to record"
    if action.startswith("obs.stream."):
        return "Streaming" if status.get("streaming") else "Ready to stream"
    if action.startswith("obs.vcam."):
        return "CAM ON" if status.get("virtual_cam") else "CAM off"
    if action.startswith("obs.replay."):
        return "Replay buffer"
    return "OBS ready"


def event_subtitle(action, accepted, connected):
    """Subtitle shown briefly after the middle button ran an OBS action."""
    if not accepted:
        return "OBS error"
    if not connected:
        return "OBS offline"
    return f"OBS {obs_client.action_label(action)}"


# The wire strings above are what the v3 firmware parses; v4 renders nicer ones.
_DISPLAY = {"PAUSED": "Paused", "CAM ON": "Camera on", "CAM off": "Camera off",
            LAUNCHING: "Launching\u2026", "0/0": "Add apps in deckd"}


def display_subtitle(raw):
    left, sep, right = raw.partition("/")
    if sep and left.isdigit() and right.isdigit() and raw != "0/0":
        return f"{left} of {right}"
    return _DISPLAY.get(raw, raw)


def subtitle_palette(raw):
    if raw in ("OBS offline", "OBS error", "PAUSED", LAUNCHING):
        return proto.PAL_WARN
    if raw in ("Recording", "Streaming"):
        return proto.PAL_LIVE
    return proto.PAL_SUB


def subtitle_variants(app, index, total):
    """Every subtitle this page can ever show."""
    action = app.get("action") or ""
    if not action:
        return [f"{index + 1}/{total}" if total else "0/0", LAUNCHING]
    out = []
    for connected in (False, True):
        for flags in range(16):
            status = {"connected": connected, "recording": flags & 1,
                      "paused": flags & 2, "streaming": flags & 4,
                      "virtual_cam": flags & 8}
            out.append(status_subtitle(action, status))
        out.append(event_subtitle(action, True, connected))
    out.append(event_subtitle(action, False, True))
    return list(dict.fromkeys(out))


# ---- page cache -------------------------------------------------------------
def _stamp(path):
    try:
        info = os.stat(path)
        return [info.st_mtime_ns, info.st_size]
    except OSError:
        return None


def resolve_path(path, base=None):
    path = os.path.expanduser(str(path or ""))
    if path and not os.path.isabs(path):
        path = os.path.join(base or BASE_DIR, path)
    return path


def page_key(app, index, total):
    """Cache file name for one page; computable without Pillow or Qt."""
    fields = [app.get(k) or "" for k in
              ("name", "action", "command", "theme_icon", "icon", "icon_file")]
    stamps = [_stamp(resolve_path(app.get(k))) if app.get(k) else None
              for k in ("icon", "icon_file")]
    blob = json.dumps([VERSION, fields, stamps, index, total])
    return sha1(blob.encode()).hexdigest()[:16]


NO_APPS = {"name": "No apps"}


def _record(tag, key, data):
    key = key.encode("utf-8")
    return tag + bytes((len(key),)) + key + struct.pack("<I", len(data)) + data


def write_page(path, theme, icon, title, subtitles, accent, raw565):
    blob = b"D4A\x01" + _record(b"H", "theme", theme.encode("utf-8"))
    blob += _record(b"I", "", icon) + _record(b"T", "", title)
    blob += _record(b"A", "", bytes(accent)) + _record(b"R", "", raw565)
    for text, frames in subtitles.items():
        blob += _record(b"S", text, frames)
    _write_atomic(path, blob)


def load_page(path):
    """Parsed cache file, or None when missing or damaged."""
    try:
        with open(path, "rb") as handle:
            blob = handle.read()
        if blob[:4] != b"D4A\x01":
            return None
        page, pos = {"sub": {}}, 4
        names = {b"H": "theme", b"I": "icon", b"T": "title", b"A": "accent",
                 b"R": "raw565"}
        while pos < len(blob):
            tag, length = blob[pos:pos + 1], blob[pos + 1]
            key = blob[pos + 2:pos + 2 + length].decode("utf-8")
            pos += 2 + length
            size = struct.unpack_from("<I", blob, pos)[0]
            data = blob[pos + 4:pos + 4 + size]
            pos += 4 + size
            if len(data) != size:
                return None
            if tag == b"S":
                page["sub"][key] = data
            else:
                page[names[tag]] = data
        page["accent"] = tuple(page["accent"])
        page["theme"] = page["theme"].decode("utf-8")
        return page
    except (OSError, KeyError, IndexError, struct.error, UnicodeDecodeError):
        return None


def _write_atomic(path, data):
    temp = f"{path}.{os.getpid()}.tmp"
    with open(temp, "wb") as handle:
        handle.write(data)
    os.replace(temp, path)


def read_app_list(config_path):
    """The pages of config.yaml, filtered exactly as the daemon filters them."""
    import yaml
    try:
        with open(config_path, encoding="utf-8") as handle:
            raw = yaml.safe_load(handle) or {}
    except (OSError, yaml.YAMLError):
        return None
    if not isinstance(raw, dict):
        return None
    apps = []
    for app in raw.get("apps") or []:
        if not isinstance(app, dict) or not app.get("name"):
            continue
        action = str(app.get("action") or "")
        command = str(app.get("command") or "")
        if action:
            if action not in obs_client.ACTIONS:
                continue
        elif not command:
            continue
        apps.append({key: str(app.get(key) or "") for key in
                     ("name", "command", "action", "icon", "theme_icon",
                      "icon_file")})
    return apps, raw.get("oled")


# ---- OLED settings and media cache ------------------------------------------
OLED_DEFAULTS = {"mode": "obs", "file": "", "fit": "cover", "dither": "auto",
                 "invert": False, "fps": 15}


def oled_settings(raw):
    raw = raw if isinstance(raw, dict) else {}
    out = dict(OLED_DEFAULTS)
    for key, choices in (("mode", ("obs", "media")), ("fit", ("cover", "contain")),
                         ("dither", ("auto", "bayer", "floyd"))):
        if str(raw.get(key)) in choices:
            out[key] = str(raw[key])
    out["file"] = str(raw.get("file") or "")
    out["invert"] = raw.get("invert") is True
    try:
        out["fps"] = max(1, min(30, int(raw.get("fps", 15))))
    except (TypeError, ValueError):
        pass
    return out


def media_key(settings, base=None):
    """Cache name of the converted media, or "" when there is no such file."""
    path = resolve_path(settings.get("file"), base)
    stamp = _stamp(path) if path else None
    if stamp is None:
        return ""
    blob = json.dumps([VERSION, path, stamp, settings["fit"], settings["dither"],
                       settings["invert"], settings["fps"]])
    return f"oled-{sha1(blob.encode()).hexdigest()[:16]}.o1"


# ---- icon theme lookup ------------------------------------------------------
def icon_theme_name():
    name = os.environ.get("DECKD_ICON_THEME", "")
    if name or IS_WINDOWS:
        return name
    for schema in ("org.cinnamon.desktop.interface", "org.gnome.desktop.interface"):
        try:
            result = subprocess.run(["gsettings", "get", schema, "icon-theme"],
                                    capture_output=True, text=True, timeout=3)
        except (OSError, subprocess.SubprocessError):
            continue
        name = result.stdout.strip().strip("'\"")
        if result.returncode == 0 and name:
            return name
    return ""


class IconTheme:
    """Minimal freedesktop lookup that prefers the SVG, then the largest PNG."""

    def __init__(self, name):
        self.name = name
        home = os.path.expanduser("~")
        self.bases = [os.path.join(home, ".local/share/icons"),
                      os.path.join(home, ".icons"), "/usr/local/share/icons",
                      "/usr/share/icons"]
        self._chain = None

    def _inherits(self, theme):
        for base in self.bases:
            try:
                with open(os.path.join(base, theme, "index.theme"),
                          encoding="utf-8", errors="replace") as handle:
                    for line in handle:
                        if line.startswith("Inherits="):
                            return [t.strip() for t in line[9:].split(",")]
            except OSError:
                continue
        return []

    def _index(self, theme):
        best, seen = {}, set()
        for base in self.bases:
            top = os.path.join(base, theme)
            for root, dirs, files in os.walk(top, followlinks=True):
                real = os.path.realpath(root)
                if real in seen or "@" in os.path.basename(root):
                    dirs[:] = []
                    continue
                seen.add(real)
                parts = root[len(top):].split(os.sep)
                size = max([int(p.split("x")[0]) for p in parts
                            if p.split("x")[0].isdigit()] or [0])
                for name in files:
                    stem, ext = os.path.splitext(name)
                    if ext not in (".svg", ".png"):
                        continue
                    score = size if ext == ".png" else 5000 + size
                    if ext == ".svg" and "scalable" in parts:
                        score = 10000
                    if "apps" in parts:
                        score += 0.5
                    if score > best.get(stem, (-1, ""))[0]:
                        best[stem] = (score, os.path.join(root, name))
        return best

    def find(self, name):
        if not name:
            return ""
        if os.path.isabs(name):
            return name if os.path.isfile(name) else ""
        if self._chain is None:
            themes, queue = [], [self.name] if self.name else []
            while queue and len(themes) < 8:
                theme = queue.pop(0)
                if theme and theme != "hicolor" and theme not in themes:
                    themes.append(theme)
                    queue += self._inherits(theme)
            self._chain = [[theme, None] for theme in themes + ["hicolor"]]
        stem = name[:-4] if name.endswith((".png", ".svg")) else name
        for entry in self._chain:
            if entry[1] is None:
                entry[1] = self._index(entry[0])
            if stem in entry[1]:
                return entry[1][stem][1]
        pixmap = os.path.join("/usr/share/pixmaps", stem)
        for ext in (".svg", ".png"):
            if os.path.isfile(pixmap + ext):
                return pixmap + ext
        return ""


_GLYPH_FOR_ACTION = {
    "obs.record.toggle": "obs-record", "obs.record.start": "obs-record",
    "obs.record.stop": "obs-record-stop", "obs.record.pause-toggle": "obs-pause",
    "obs.record.pause": "obs-pause", "obs.record.resume": "obs-record",
    "obs.stream.toggle": "obs-stream", "obs.stream.start": "obs-stream",
    "obs.stream.stop": "obs-record-stop", "obs.vcam.toggle": "obs-vcam",
    "obs.vcam.start": "obs-vcam", "obs.vcam.stop": "obs-vcam",
    "obs.replay.save": "obs-replay", "obs.replay.start": "obs-replay",
    "obs.replay.stop": "obs-record-stop", "obs.scene.next": "obs-scene-next",
    "obs.scene.previous": "obs-scene-prev", "obs.studio.toggle": "obs-studio",
}

# System actions: (glyph, command fragments, exact page names)
_SYSTEM = (
    ("mic", ("source-mute", "audio_source", "/api/action/mic"),
     ("mic", "microphone", "mic mute")),
    ("mute", ("/api/action/mute", "sink-mute", "audio_sink", "amixer set master"),
     ("mute",)),
    ("lock", ("/api/action/lock", "screensaver-command -l", "screensaver-command --lock",
              "loginctl lock", "lockworkstation"), ("lock", "lock screen")),
    ("screenshot", ("/api/action/shot", "gnome-screenshot", "flameshot gui",
                    "snippingtool", "ms-screenclip"),
     ("shot", "screenshot", "snip")),
    ("night-light", ("night-light", "nightlight", "redshift", "gammastep",
                     "/api/action/night"), ("night light", "night")),
    ("desktop", ("/api/action/desk", "wmctrl -k", "show-desktop"),
     ("desk", "desktop", "show desktop")),
    ("terminal", ("/api/action/term",), ("term",)),
)


def system_glyph(app):
    command = str(app.get("command") or "").lower()
    name = str(app.get("name") or "").strip().lower()
    for glyph, fragments, names in _SYSTEM:
        if name in names or any(f in command for f in fragments):
            return glyph
    return ""


def _theme_names(app):
    command = str(app.get("command") or "").split()
    words = [w for w in command if w not in ("env", "sudo", "nohup", "flatpak")
             and "=" not in w and not w.startswith("-")]
    exe = os.path.basename(words[0].strip("\"'")) if words else ""
    slug = str(app.get("name") or "").strip().lower().replace(" ", "-")
    names = [app.get("theme_icon"), exe, slug]
    if any(w in exe or w in slug for w in ("terminal", "konsole", "kitty")):
        names.append("utilities-terminal")
    if exe in ("nemo", "nautilus", "thunar", "dolphin") or slug == "files":
        names += ["system-file-manager", "folder"]
    return [n for n in names if n]


def glyph_for(app):
    """Path of our own glyph for this page, or "" when it uses other art."""
    custom = resolve_path(app.get("icon_file"))
    if custom and os.path.isfile(custom):
        return ""
    name = (_GLYPH_FOR_ACTION.get(app.get("action") or "", "")
            or system_glyph(app))
    path = os.path.join(GLYPH_DIR, name + ".svg")
    return path if name and os.path.isfile(path) else ""


def icon_source(app, theme):
    """(path, kind) of the best art for a page; kind is "glyph" or "art"."""
    def glyph(name):
        path = os.path.join(GLYPH_DIR, name + ".svg")
        return (path, "glyph") if name and os.path.isfile(path) else None

    custom = resolve_path(app.get("icon_file"))
    if custom and os.path.isfile(custom):
        return custom, "art"
    if glyph_for(app):
        return glyph_for(app), "glyph"
    saved = resolve_path(app.get("icon"))
    if (not saved or not os.path.isfile(saved)
            or os.path.basename(saved).startswith(PLACEHOLDER_PREFIX)):
        saved = ""
    # An icon with no theme name behind it was picked by hand in the GUI.
    if saved and not app.get("theme_icon") and not IS_WINDOWS:
        return saved, "art"
    for name in _theme_names(app):
        path = theme.find(name)
        if path:
            return path, "art"
    if saved:
        return saved, "art"
    return (glyph("terminal" if "term" in str(app.get("name")).lower() else "app")
            or ("", "letter"))


# ---- raster helpers (Pillow and Qt from here on) ----------------------------
_APP = None


def _qt():
    global _APP
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt5.QtWidgets import QApplication
    _APP = QApplication.instance() or QApplication([])


def render_svg(source, size=512):
    """Rasterise an SVG (path or bytes) into a square RGBA Pillow image."""
    _qt()
    from PIL import Image
    from PyQt5.QtCore import QByteArray, QRectF
    from PyQt5.QtGui import QImage, QPainter
    from PyQt5.QtSvg import QSvgRenderer
    renderer = QSvgRenderer(QByteArray(source) if isinstance(source, bytes) else source)
    if not renderer.isValid():
        raise ValueError("invalid SVG")
    image = QImage(size, size, QImage.Format_RGBA8888)
    image.fill(0)
    natural = renderer.defaultSize()
    scale = size / max(natural.width(), natural.height(), 1)
    width, height = natural.width() * scale, natural.height() * scale
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    renderer.render(painter, QRectF((size - width) / 2, (size - height) / 2,
                                    width, height))
    painter.end()
    bits = image.constBits()
    bits.setsize(image.byteCount())
    return Image.frombytes("RGBA", (size, size), bytes(bits))


def _linear(value):
    c = value / 255
    return c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4


def _srgb(value):
    v = 12.92 * value if value <= .0031308 else 1.055 * value ** (1 / 2.4) - .055
    return max(0, min(255, int(v * 255 + .5)))


def resize_linear(image, size):
    """Lanczos downscale of premultiplied RGBA in linear light."""
    from array import array
    from PIL import Image
    scale = size / max(image.size)
    target = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    alpha = image.getchannel("A").tobytes()
    table = [_linear(i) for i in range(256)]
    planes = []
    for channel in range(3):
        data = image.getchannel(channel).tobytes()
        plane = array("f", [table[v] * a / 255 for v, a in zip(data, alpha)])
        planes.append(Image.frombytes("F", image.size, plane.tobytes())
                      .resize(target, Image.LANCZOS))
    plane_a = image.getchannel("A").convert("F").resize(target, Image.LANCZOS)
    r, g, b = (p.load() for p in planes)
    a = plane_a.load()
    out = []
    for y in range(target[1]):
        row = []
        for x in range(target[0]):
            cover = max(0.0, min(1.0, a[x, y] / 255))
            row.append((max(0.0, r[x, y]), max(0.0, g[x, y]), max(0.0, b[x, y]), cover))
        out.append(row)
    return out


def _prepare_art(image):
    """Trim the margins and decide the drawn size (and tint) of an icon."""
    from PIL import Image
    box = image.getchannel("A").point(lambda a: 255 if a > 8 else 0).getbbox()
    if box:
        image = image.crop(box)
    cover = sum(image.getchannel("A").resize((32, 32)).tobytes()) / 255 / 1024
    sample = image.resize((24, 24)).tobytes()
    pixels = [sample[i:i + 3] for i in range(0, len(sample), 4) if sample[i + 3] > 128]
    mono = cover < .6 and all(max(p) - min(p) < 24 for p in pixels)
    if mono:
        tinted = Image.new("RGBA", image.size, MONO_TINT + (255,))
        tinted.putalpha(image.getchannel("A"))
        return tinted, 50
    return image, ICON_FULL if cover > .80 else 56


ICON_FULL = 64


def compose_icon(image, size, rows=None):
    """Composite over the tile gradient the Nano draws.

    Returns (64x64 list of RGB rows, coverage rows, straight RGBA rows).
    """
    rows = rows or proto.tile_rows()
    small = resize_linear(image, size)
    height, width = len(small), len(small[0])
    left, top = (proto.ICON - width) // 2, (proto.ICON - height) // 2
    pixels, coverage, straight = [], [], []
    for y in range(proto.ICON):
        background = proto.rgb888(rows[y + proto.ICON_Y - proto.TILE_Y])
        under = [_linear(c) for c in background]
        line, cover_line, straight_line = [], [], []
        for x in range(proto.ICON):
            cover, color = 0.0, None
            if 0 <= x - left < width and 0 <= y - top < height:
                pixel = small[y - top][x - left]
                cover = pixel[3]
                if cover > .06:
                    color = tuple(_srgb(pixel[i] + under[i] * (1 - cover))
                                  for i in range(3))
                    straight_line.append(tuple(_srgb(min(1.0, pixel[i] / cover))
                                               for i in range(3)) + (cover,))
            line.append(color or background)
            cover_line.append(cover)
        pixels.append(line)
        coverage.append(cover_line)
        straight.append(straight_line)
    return pixels, coverage, straight


def _distance(a, b):
    return (2 * (a[0] - b[0]) ** 2 + 4 * (a[1] - b[1]) ** 2
            + 3 * (a[2] - b[2]) ** 2)


def _quantize(pixels, coverage, colors, smooth):
    """Index map (0 = tile) with `colors` RGB565 entries.

    Faint edges and soft shadows go back to the tile when that is the closer
    colour. `smooth` lets a pixel keep its left neighbour's colour when that
    costs little: longer runs, fewer bytes.
    """
    from PIL import Image
    solid = [pixels[y][x] for y in range(proto.ICON) for x in range(proto.ICON)
             if coverage[y][x] > .06]
    strip = Image.new("RGB", (len(solid) or 1, 1))
    strip.putdata(solid or [(0, 0, 0)])
    reduced = strip.quantize(colors, method=Image.MEDIANCUT, kmeans=4,
                             dither=Image.NONE)
    flat = reduced.getpalette()[:colors * 3]
    palette = list(dict.fromkeys(proto.rgb565(*flat[i:i + 3])
                                 for i in range(0, len(flat), 3)))
    shown = [proto.rgb888(c) for c in palette]
    memo, index_rows = {}, []
    tile = proto.tile_rows()
    for y in range(proto.ICON):
        row = []
        under = proto.rgb888(tile[y + proto.ICON_Y - proto.TILE_Y])
        for x in range(proto.ICON):
            if coverage[y][x] <= .06:
                row.append(0)
                continue
            color = pixels[y][x]
            if color not in memo:
                memo[color] = 1 + min(range(len(shown)),
                                      key=lambda i: _distance(color, shown[i]))
            index = memo[color]
            if _distance(color, under) <= _distance(color, shown[index - 1]):
                row.append(0)
                continue
            if (smooth and row and row[-1] and row[-1] != index
                    and _distance(color, shown[row[-1] - 1])
                    <= _distance(color, shown[index - 1]) + smooth):
                index = row[-1]
            row.append(index)
        index_rows.append(row)
    return index_rows, palette


def encode_icon(pixels, coverage):
    """RLE4 that fits the Nano's slot: (bytes, palette, index rows)."""
    for colors, smooth in ((14, 0), (14, 150), (14, 500), (12, 500), (10, 900),
                           (8, 1500), (6, 3000), (5, 6000), (3, 20000),
                           (2, 90000)):
        rows, palette = _quantize(pixels, coverage, colors, smooth)
        data = proto.rle4_encode(rows)
        if len(data) <= proto.SLOT:
            return data, palette, rows
    raise ValueError("icon cannot be compressed into the slot")


def accent_color(straight):
    """The icon's dominant saturated hue, made bright enough for the dark UI."""
    import colorsys
    bins = [[0.0, 0.0, 0.0, 0.0] for _ in range(24)]
    for line in straight:
        for r, g, b, cover in line:
            hue, sat, val = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
            if sat < .35 or val < .3:
                continue
            weight = cover * sat * val
            slot = bins[int(hue * 24) % 24]
            for i, value in enumerate((weight, r * weight, g * weight, b * weight)):
                slot[i] += value
    best = max(range(24), key=lambda i: bins[i - 1][0] + 2 * bins[i][0]
               + bins[(i + 1) % 24][0])
    total = bins[best]
    if total[0] < 6:          # black, white or grey art: a quiet neutral
        return (206, 214, 226)
    r, g, b = (total[i] / total[0] / 255 for i in (1, 2, 3))
    hue, light, sat = colorsys.rgb_to_hls(r, g, b)
    light = max(.60, min(.70, light))
    color = colorsys.hls_to_rgb(hue, light, max(.55, min(.92, sat)))
    return tuple(int(c * 255 + .5) for c in color)


def letter_tile(name):
    """Last resort when not even the generic glyph exists: one clean initial."""
    from PIL import Image, ImageDraw
    image = Image.new("RGBA", (512, 512))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((16, 16, 495, 495), 112, fill=(44, 56, 84, 255))
    letter = (name.strip()[:1] or "?").upper()
    draw.text((256, 262), letter, font=font("SemiBold", 270),
              fill=(214, 226, 255, 255), anchor="mm")
    return image


def page_art(app, theme):
    """(RGBA image, drawn size) for a page."""
    from PIL import Image
    path, kind = icon_source(app, theme)
    try:
        if kind == "glyph":
            return render_svg(path), 58
        if kind == "art":
            if path.lower().endswith((".svg", ".svgz")):
                image = render_svg(path)
            else:
                with Image.open(path) as source:
                    image = source.convert("RGBA")
                if max(image.size) > 512:
                    image.thumbnail((512, 512), Image.LANCZOS)
            return _prepare_art(image)
    except Exception as exc:           # a broken theme file must not stop a build
        print(f"deckd: icon {path}: {exc}", file=sys.stderr)
    return letter_tile(app.get("name") or "?"), 56


def render_icon(app, theme):
    """Everything the icon needs: (data, palette, index rows, accent, raw565)."""
    image, size = page_art(app, theme)
    pixels, coverage, straight = compose_icon(image, size)
    data, palette, rows = encode_icon(pixels, coverage)
    # v3 firmware draws the raw icon on its own black panel.
    black, black_cover, _ = compose_icon(image, size, [0] * proto.TILE)
    raw = bytearray()
    for y in range(proto.ICON):
        for x in range(proto.ICON):
            value = proto.rgb565(*black[y][x]) if black_cover[y][x] > .06 else 0
            raw += bytes((value >> 8, value & 255))
    return data, palette, rows, accent_color(straight), bytes(raw)


# ---- text -------------------------------------------------------------------
_FONTS = {}


def font(weight, size):
    """Inter from the system, Segoe UI on Windows; no font files in the repo."""
    key = (weight, size)
    if key not in _FONTS:
        from PIL import ImageFont
        windows = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
        heavy = weight in ("SemiBold", "Bold")
        candidates = [f"/usr/share/fonts/opentype/inter/Inter-{weight}.otf",
                      f"/usr/share/fonts/truetype/inter/Inter-{weight}.ttf",
                      os.path.join(windows, "seguisb.ttf" if heavy else "segoeui.ttf"),
                      os.path.join(windows, "segoeui.ttf"),
                      "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]
        for path in candidates:
            if os.path.isfile(path):
                _FONTS[key] = ImageFont.truetype(path, size)
                break
        else:
            _FONTS[key] = ImageFont.load_default(size)
    return _FONTS[key]


def _missing(face, text):
    """True if the face would draw any of `text` as its empty box."""
    def shape(char):
        mask = face.getmask(char)
        return mask.size, bytes(mask)
    box = shape("\U0010fffd")
    return any(not char.isspace() and shape(char) == box for char in set(text))


def font_for(text, weight, size):
    """The usual face, or a CJK one when the text needs glyphs it lacks."""
    face = font(weight, size)
    if not _missing(face, text):
        return face
    key = ("cjk", weight, size)
    if key not in _FONTS:
        from PIL import ImageFont
        heavy = weight in ("SemiBold", "Bold")
        windows = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
        noto = "NotoSansCJK-%s.ttc" % ("Bold" if heavy else "Regular")
        candidates = [f"/usr/share/fonts/opentype/noto/{noto}",
                      f"/usr/share/fonts/truetype/noto/{noto}",
                      os.path.join(windows, "YuGothB.ttc" if heavy else "YuGothM.ttc"),
                      os.path.join(windows, "msgothic.ttc"),
                      os.path.join(windows, "msyh.ttc")]
        _FONTS[key] = next((ImageFont.truetype(path, size) for path in candidates
                            if os.path.isfile(path)), face)
    return _FONTS[key]


def render_text_rows(text, face, width, height, baseline):
    """Centre `text` in a fixed box and return rows of grey levels 0..3."""
    from PIL import Image, ImageDraw
    image = Image.new("L", (width, height))
    draw = ImageDraw.Draw(image)
    if draw.textlength(text, font=face) > width - 4:
        while text and draw.textlength(text + "\u2026", font=face) > width - 4:
            text = text[:-1]
        text = text.rstrip() + "\u2026"
    left = int((width - draw.textlength(text, font=face)) / 2)
    draw.text((left, baseline), text, font=face, fill=255, anchor="ls")
    # A slight lift keeps thin strokes from fading on the dark background.
    levels = bytes(int((v / 255) ** 0.85 * 3 + .5) for v in range(256))
    data = image.tobytes().translate(levels)
    return [list(data[y * width:(y + 1) * width]) for y in range(height)]


def title_frames(text):
    rows = render_text_rows(text, font_for(text, "SemiBold", 24), proto.TITLE_W,
                            proto.TITLE_H, 21)
    return proto.strip_frames(rows, proto.TITLE_X, proto.TITLE_Y, proto.PAL_TITLE)


def subtitle_frames(raw):
    text = display_subtitle(raw)
    rows = render_text_rows(text, font_for(text, "Medium", 14),
                            proto.SUB_W, proto.SUB_H, 13)
    return proto.strip_frames(rows, proto.SUB_X, proto.SUB_Y, subtitle_palette(raw))


# ---- OLED glyph atlas -------------------------------------------------------
ATLAS_SMALL, ATLAS_MEDIUM, ATLAS_BIG = 0, 1, 2


def _pixel_glyph(face, char, width, offset):
    """A 1-bit glyph with even strokes: tries sub-pixel positions and keeps the
    one that loses least. Plain 1-bit rendering doubles some stems ("1")."""
    from PIL import Image, ImageDraw
    scale, best, least = 8, None, None
    big = face.font_variant(size=face.size * scale)
    for step in range(-3, 5):
        fine = Image.new("L", (width * scale, 64 * scale))
        ImageDraw.Draw(fine).text((offset * scale + step, 0), char, font=big, fill=255)
        grey = fine.resize((width, 64), Image.Resampling.BOX)
        lost = sum(count * min(v, 255 - v) ** 2 for v, count in enumerate(grey.histogram()))
        if least is None or lost < least:
            best, least = grey, lost
    return best.point(lambda v: 255 if v > 130 else 0).convert("1")


def build_atlas(path):
    """1-bit glyphs stored as columns (bit 0 = top row)."""
    from PIL import Image, ImageDraw
    every = "".join(chr(c) for c in range(32, 127))
    fonts = ((font("Regular", 11), every), (font("SemiBold", 13.5), every),
             (font("SemiBold", 31), "0123456789: -"))
    blob = bytearray(b"OATL" + bytes((len(fonts),)))
    for face, chars in fonts:
        draw = ImageDraw.Draw(Image.new("1", (1, 1)))
        draw.fontmode = "1"
        # Trim every glyph of a font to the same rows, keeping the baseline.
        # Measured glyph by glyph: a whole string can round the g tail away.
        boxes = {}
        for char in "0123456789:" if len(chars) < 20 else "HAbdfhkl0123456789gjpqy":
            if chars is every:
                sample = _pixel_glyph(face, char, 24, 2)
            else:
                sample = Image.new("1", (96, 64))
                pen = ImageDraw.Draw(sample)
                pen.fontmode = "1"
                pen.text((2, 0), char, font=face, fill=1)
            boxes[char] = sample.getbbox()
        top = min(box[1] for box in boxes.values())
        bottom = max(box[3] for box in boxes.values())
        height = min(32, bottom - top)
        digits = max(int(draw.textlength(d, font=face) + .5) for d in "0123456789")
        arrow = face is fonts[0][0]
        blob += bytes((height, len(chars) + arrow))
        for char in chars:
            advance = max(1, int(draw.textlength(char, font=face) + .5))
            offset = 0
            if char.isdigit():       # tabular figures, so the timer stays still
                offset = (digits - advance) // 2
                advance = digits
            if chars is every:
                cell = _pixel_glyph(face, char, advance, offset)
            else:
                cell = Image.new("1", (advance, 64))
                pen = ImageDraw.Draw(cell)
                pen.fontmode = "1"
                pen.text((offset, 0), char, font=face, fill=1)
            pixels = cell.load()
            blob += bytes((ord(char), advance))
            for x in range(advance):
                bits = 0
                for y in range(height):
                    if pixels[x, top + y]:
                        bits |= 1 << y
                blob += struct.pack("<I", bits)
        if arrow:       # "dropped frames": a down arrow as tall as a capital
            cap, foot = boxes["H"][1] - top, boxes["H"][3] - top
            stem = sum(1 << y for y in range(cap, foot))
            wing, barb = 1 << (foot - 3), 3 << (foot - 3)
            columns = (wing, barb, stem, barb, wing, 0)
            blob += bytes((ord(deck_oled.DROP), len(columns)))
            blob += struct.pack(f"<{len(columns)}I", *columns)
    _write_atomic(path, bytes(blob))


# ---- OLED media -------------------------------------------------------------
_BAYER = ((0, 32, 8, 40, 2, 34, 10, 42), (48, 16, 56, 24, 50, 18, 58, 26),
          (12, 44, 4, 36, 14, 46, 6, 38), (60, 28, 52, 20, 62, 30, 54, 22),
          (3, 35, 11, 43, 1, 33, 9, 41), (51, 19, 59, 27, 49, 17, 57, 25),
          (15, 47, 7, 39, 13, 45, 5, 37), (63, 31, 55, 23, 61, 29, 53, 21))


def _fit_frame(image, fit):
    """RGBA source frame -> 128x64 greyscale; transparency becomes black."""
    from PIL import Image
    canvas = Image.new("RGBA", image.size, (0, 0, 0, 255))
    canvas.alpha_composite(image)
    grey = canvas.convert("L")
    pick = max if fit == "cover" else min
    scale = pick(OLED_W / grey.width, OLED_H / grey.height)
    size = (max(1, round(grey.width * scale)), max(1, round(grey.height * scale)))
    grey = grey.resize(size, Image.LANCZOS)
    out = Image.new("L", (OLED_W, OLED_H))
    out.paste(grey, ((OLED_W - size[0]) // 2, (OLED_H - size[1]) // 2))
    return out


def pages_from_bits(bits):
    """One byte per pixel (0/1, row major) -> 1024 bytes in SSD1306 page order."""
    out = bytearray(1024)
    for index, bit in enumerate(bits):
        if bit:
            y, x = divmod(index, OLED_W)
            out[(y >> 3) * OLED_W + x] |= 1 << (y & 7)
    return bytes(out)


def _dither(grey, method, invert):
    from PIL import Image
    if method == "floyd":
        bits = [1 if v else 0 for v in grey.convert("1").convert("L").tobytes()]
    else:
        bits = [1 if v > _BAYER[(i // OLED_W) & 7][i & 7] * 4 + 2 else 0
                for i, v in enumerate(grey.tobytes())]
    if invert:
        bits = [1 - b for b in bits]
    return pages_from_bits(bits)


def convert_media(source, target, settings):
    """GIF/PNG/JPG/WebP -> O1 file: u16 count, then (u16 delay_ms, 1024 bytes)."""
    from PIL import Image
    # GIF delays are whole centiseconds, so "15 fps" arrives as 60 ms: without
    # some slack such a clip would lose every other frame.
    min_ms = 1000 / settings["fps"] * .85
    with Image.open(source) as image:
        count = getattr(image, "n_frames", 1)
        animated = count > 1
        frames, delays, owed = [], [], 0.0
        for index in range(count):
            image.seek(index)
            delay = image.info.get("duration") or 100
            delay = 100 if delay <= 10 else delay     # what browsers do
            owed += delay
            # Faster than the cap: fold this frame into the next one's time.
            if animated and owed < min_ms and index + 1 < count:
                continue
            frames.append(_fit_frame(image.convert("RGBA"), settings["fit"]))
            delays.append(owed)
            owed = 0.0
    if len(frames) > MAX_MEDIA_FRAMES:
        step = len(frames) / MAX_MEDIA_FRAMES
        picks = [int(i * step) for i in range(MAX_MEDIA_FRAMES)] + [len(frames)]
        delays = [sum(delays[picks[i]:picks[i + 1]]) for i in range(MAX_MEDIA_FRAMES)]
        frames = [frames[i] for i in picks[:-1]]
    # One contrast curve for the whole clip, so frames do not pump.
    histogram = [sum(column) for column in zip(*(f.histogram() for f in frames))]
    total, run, low, high = sum(histogram), 0, 0, 255
    for value, amount in enumerate(histogram):
        run += amount
        if run <= total * .01:
            low = value
        if run >= total * .995:
            high = value
            break
    low, high = min(low, 96), max(high, 160)
    curve = [int(max(0, min(1, (v - low) / (high - low))) ** 1.35 * 255 + .5)
             for v in range(256)]
    # The ordered pattern peppers an almost flat white (or black) with stray
    # dots: snap both ends.
    curve = [255 if v >= 238 else 0 if v <= 10 else v for v in curve]
    method = settings["dither"]
    if method == "auto":
        method = "bayer" if animated else "floyd"   # error diffusion shimmers
    out = bytearray(b"O1" + struct.pack("<H", len(frames)))
    for frame_image, delay in zip(frames, delays):
        out += struct.pack("<H", min(65535, int(delay + .5)))
        out += _dither(frame_image.point(curve), method, settings["invert"])
    _write_atomic(target, bytes(out))
    return len(frames)


# ---- building ---------------------------------------------------------------
def build(config_path, cache_dir):
    """Bring the cache up to date with config.yaml; returns the number built."""
    loaded = read_app_list(config_path)
    if loaded is None:
        return 0
    apps, oled = loaded
    os.makedirs(cache_dir, exist_ok=True)
    built = 0
    keep = {FONT_FILE}

    theme = IconTheme(icon_theme_name())
    pages = [(app, index, len(apps)) for index, app in enumerate(apps)]
    for app, index, total in pages or [(NO_APPS, 0, 0)]:
        name = page_key(app, index, total) + ".d4"
        keep.add(name)
        path = os.path.join(cache_dir, name)
        old = load_page(path)
        if old and old["theme"] == theme.name:
            continue
        data, palette, _rows, accent, raw = render_icon(app, theme)
        subtitles = {text: subtitle_frames(text)
                     for text in subtitle_variants(app, index, total)}
        write_page(path, theme.name, proto.icon_frames(data, palette),
                   title_frames(app["name"]), subtitles, accent, raw)
        built += 1
    atlas = os.path.join(cache_dir, FONT_FILE)
    if not os.path.isfile(atlas):
        build_atlas(atlas)
        built += 1

    settings = oled_settings(oled)
    name = media_key(settings, os.path.dirname(os.path.abspath(config_path)))
    if name:
        keep.add(name)
        path = os.path.join(cache_dir, name)
        if not os.path.isfile(path):
            source = resolve_path(settings["file"],
                                  os.path.dirname(os.path.abspath(config_path)))
            try:
                convert_media(source, path, settings)
                built += 1
            except Exception as exc:
                print(f"deckd: media {source}: {exc}", file=sys.stderr)
    for entry in os.listdir(cache_dir):
        if entry not in keep and entry.endswith((".d4", ".o1", ".tmp")):
            try:
                os.remove(os.path.join(cache_dir, entry))
            except OSError:
                pass
    return built


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description="render deckd's screen assets")
    parser.add_argument("command", choices=("build",))
    parser.add_argument("--config", default=os.path.join(BASE_DIR, "config.yaml"))
    parser.add_argument("--cache", default=os.path.join(BASE_DIR, "cache"))
    args = parser.parse_args(argv)
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    if hasattr(os, "nice"):
        os.nice(5)               # never compete with whatever the user launched
    build(args.config, args.cache)


if __name__ == "__main__":
    main()
