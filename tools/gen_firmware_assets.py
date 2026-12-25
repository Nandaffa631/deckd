#!/usr/bin/env python3
"""Writes firmware/deckd_nano/assets.h.

Everything the Nano keeps in flash comes from the same code the PC renders with
(deck_proto, deck_assets), so the two cannot drift apart. Re-run after changing
geometry, colours or icons/deckd.svg:

    python tools/gen_firmware_assets.py
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image, ImageDraw  # noqa: E402

import deck_assets  # noqa: E402
import deck_proto as proto  # noqa: E402

TARGET = os.path.join(ROOT, "firmware", "deckd_nano", "assets.h")

# Classic 5x7 column font, ASCII 32..126 (bit 0 = top row).
FONT5X7 = """
0000000000 00005F0000 0007000700 147F147F14 242A7F2A12 2313086462 3649552250
0005030000 001C224100 0041221C00 082A1C2A08 08083E0808 0050300000 0808080808
0060600000 2010080402 3E5149453E 00427F4000 4261514946 2141454B31 1814127F10
2745454539 3C4A494930 0171090503 3649494936 064949291E 0036360000 0056360000
0008142241 1414141414 4122140800 0201510906 324979413E 7E1111117E 7F49494936
3E41414122 7F4141221C 7F49494941 7F09090101 3E41415132 7F0808087F 00417F4100
2040413F01 7F08142241 7F40404040 7F0204027F 7F0408107F 3E4141413E 7F09090906
3E4151215E 7F09192946 4649494931 01017F0101 3F4040403F 1F2040201F 7F2018207F
6314081463 0304780403 6151494543 00007F4141 0204081020 41417F0000 0402010204
4040404040 0001020400 2054545478 7F48444438 3844444420 384444487F 3854545418
087E090102 081454543C 7F08040478 00447D4000 2040443D00 007F102844 00417F4000
7C04180478 7C08040478 3844444438 7C14141408 081414187C 7C08040408 4854545420
043F444020 3C4040207C 1C2040201C 3C4030403C 4428102844 0C5050503C 4464544C44
0008364100 00007F0000 0041360800 0201020402
""".split()


def coverage_corner(radius):
    """2-bit coverage of the top-left quarter of a rounded corner."""
    scale = 8
    big = Image.new("L", (radius * scale * 2,) * 2)
    ImageDraw.Draw(big).ellipse((0, 0, big.width - 1, big.height - 1), fill=255)
    small = big.resize((radius * 2,) * 2, Image.BOX)
    return [[(small.getpixel((x, y)) * 3 + 127) // 255 for x in range(radius)]
            for y in range(radius)]


def edge_spans(corner):
    """Per row: first covered column and first fully covered column."""
    out = []
    for row in corner:
        out.append(next((x for x, v in enumerate(row) if v), len(row)))
        out.append(next((x for x, v in enumerate(row) if v == 3), len(row)))
    return out


def pack2(rows):
    """Rows of 0..3 packed four per byte, first pixel in the high bits."""
    out = []
    for row in rows:
        row = list(row) + [0] * (-len(row) % 4)
        out += [row[i] << 6 | row[i + 1] << 4 | row[i + 2] << 2 | row[i + 3]
                for i in range(0, len(row), 4)]
    return out


def mono_levels(image):
    box = image.getbbox()
    image = image.crop(box)
    width = image.width + (-image.width % 4)
    wide = Image.new("L", (width, image.height))
    wide.paste(image, ((width - image.width) // 2, 0))
    data = wide.tobytes()
    return [[(v * 3 + 127) // 255 for v in data[y * width:(y + 1) * width]]
            for y in range(wide.height)]


def chevron(direction):
    scale = 8
    big = Image.new("L", (10 * scale, 16 * scale))
    draw = ImageDraw.Draw(big)
    points = [(7, 2.5), (2.6, 8), (7, 13.5)]
    if direction > 0:
        points = [(10 - x, y) for x, y in points]
    points = [(x * scale, y * scale) for x, y in points]
    width = int(2.3 * scale)
    draw.line(points, fill=255, width=width, joint="curve")
    for x, y in (points[0], points[-1]):
        r = width / 2
        draw.ellipse((x - r, y - r, x + r, y + r), fill=255)
    return mono_levels(big.resize((10, 16), Image.LANCZOS))


def open_label():
    image = Image.new("L", (64, 24))
    ImageDraw.Draw(image).text((32, 17), "Open", font=deck_assets.font("SemiBold", 14),
                               fill=255, anchor="ms")
    return mono_levels(image)


def strip_nibbles(text, weight, size, height, baseline):
    """A flash-resident strip in the STRIP nibble format."""
    rows = deck_assets.render_text_rows(text, deck_assets.font(weight, size),
                                        200, height, baseline)
    nibbles = []
    for row in rows:
        nibbles += proto._row_nibbles(row)
    nibbles += [0] * (len(nibbles) & 1)
    return [nibbles[i] << 4 | nibbles[i + 1] for i in range(0, len(nibbles), 2)]


def mark_icon():
    with open(os.path.join(ROOT, "icons", "deckd.svg"), encoding="utf-8") as handle:
        svg = "".join(line for line in handle if 'id="plate"' not in line)
    image = deck_assets.render_svg(svg.encode(), 512)
    pixels, coverage, _ = deck_assets.compose_icon(image, 60)
    data, palette, _rows = deck_assets.encode_icon(pixels, coverage)
    return data, palette


def blend(a, b, k):
    return tuple((a[i] * (3 - k) + b[i] * k + 1) // 3 for i in range(3))


def array(kind, name, values, per_line=12, form="0x%02X", dims="[]"):
    lines = [", ".join(form % v for v in values[i:i + per_line])
             for i in range(0, len(values), per_line)]
    return (f"static const {kind} {name}{dims} PROGMEM = {{\n  "
            + ",\n  ".join(lines) + "\n};\n")


def color(name, rgb):
    return f"#define {name} 0x{proto.rgb565(*rgb):04X}\n"


def main():
    out = ["// Generated by tools/gen_firmware_assets.py - do not edit.\n",
           "#pragma once\n#include <avr/pgmspace.h>\n\n"]
    for index, x in enumerate(proto.PILL_X):
        out.append(f"#define PILL_X{index} {x}\n")
    for name in ("TILE_X", "TILE_Y", "TILE", "TILE_RADIUS", "ICON", "ICON_X",
                 "ICON_Y", "TITLE_X", "TITLE_Y", "TITLE_W", "TITLE_H", "SUB_X",
                 "SUB_Y", "SUB_W", "SUB_H", "DOT_Y", "PILL_Y", "PILL_W", "PILL_H",
                 "SLOT", "WINDOW", "MAX_PAYLOAD", "OLED_MAX_PAYLOAD"):
        out.append(f"#define {name} {getattr(proto, name)}\n")
    out.append(f"#define PILL_RADIUS {proto.PILL_H // 2}\n\n")
    out += [color("C_BG", proto.BG), color("C_PILL", proto.PILL_FILL),
            color("C_INK", proto.PILL_INK), color("C_DOT", proto.DOT_IDLE),
            color("C_ACCENT", proto.DEFAULT_ACCENT), "\n"]

    out.append(array("uint16_t", "TILE_ROWS", proto.tile_rows(), 8, "0x%04X"))
    out.append(array("uint8_t", "TILE_CORNER",
                     pack2(coverage_corner(proto.TILE_RADIUS))))
    out.append(f"#define TILE_CORNER_STRIDE {(proto.TILE_RADIUS + 3) // 4}\n")
    out.append(array("uint8_t", "PILL_CORNER", pack2(coverage_corner(proto.PILL_H // 2))))
    out.append(f"#define PILL_CORNER_STRIDE {(proto.PILL_H // 2 + 3) // 4}\n")
    out.append(array("uint8_t", "TILE_SPAN", edge_spans(coverage_corner(proto.TILE_RADIUS)),
                     form="%d"))
    out.append(array("uint8_t", "PILL_SPAN", edge_spans(coverage_corner(proto.PILL_H // 2)),
                     form="%d"))
    out.append("\n")

    for name, rows in (("LEFT", chevron(-1)), ("RIGHT", chevron(1)),
                       ("OPEN", open_label())):
        out.append(f"#define LABEL_{name}_W {len(rows[0])}\n")
        out.append(f"#define LABEL_{name}_H {len(rows)}\n")
        out.append(array("uint8_t", f"LABEL_{name}", pack2(rows)))

    # text strip palettes: background, two antialias steps, full colour
    flat = [proto.rgb565(*blend(proto.BG, c, k)) for c in proto.TEXT_COLORS
            for k in range(4)]
    out.append("\n" + array("uint16_t", "TEXT_LEVELS", flat, 4, "0x%04X"))

    out.append(f"\n#define BOOT_W 200\n#define BOOT_X {(proto.TFT_W - 200) // 2}\n")
    out.append(array("uint8_t", "BOOT_TITLE", strip_nibbles(
        "DeckD", "SemiBold", 24, proto.TITLE_H, 21)))
    out.append(array("uint8_t", "BOOT_SUB", strip_nibbles(
        "Waiting for the PC", "Medium", 14, proto.SUB_H, 13)))
    data, palette = mark_icon()
    out.append(array("uint8_t", "MARK_RLE", list(data)))
    out.append(array("uint16_t", "MARK_PAL", palette, 8, "0x%04X"))

    glyphs = [int(g[i:i + 2], 16) for g in FONT5X7 for i in range(0, 10, 2)]
    assert len(glyphs) == 95 * 5, len(glyphs)
    out.append("\n" + array("uint8_t", "FONT5X7", glyphs, 10))

    os.makedirs(os.path.dirname(TARGET), exist_ok=True)
    with open(TARGET, "w", encoding="utf-8") as handle:
        handle.write("".join(out))
    print(f"wrote {TARGET}: mark {len(data)} B, {len(palette)} colours")


if __name__ == "__main__":
    main()
