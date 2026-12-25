"""deckd protocol v4: frames, codecs and the screen geometry both ends share.

Standard library only. The daemon imports this, so keep it small.

Frame:  0x80|type, len, payload, crc8 (poly 0x07, init 0, over type+len+payload)
A byte below 0x80 at a frame boundary starts an ASCII line (protocol v3).
"""

import re

BAUD = 250000
SLOT = 1152          # bytes of compressed icon the Nano can hold
WINDOW = 192         # unacknowledged bytes the PC may have in flight
MAX_PAYLOAD = 128
OLED_MAX_PAYLOAD = 129   # page byte + 128 raw bytes, when packbits does not help

PAGE, ICON_BEGIN, ICON_DATA, FILL, STRIP, OLED_PAGE, STATUS = 2, 3, 4, 5, 6, 7, 8
PING = 11
STATUS_IDLE, STATUS_LAUNCHING, STATUS_OK, STATUS_ERROR = 0, 1, 2, 3

# ---- screen geometry (TFT 320x240 landscape) --------------------------------
TFT_W, TFT_H = 320, 240
TILE_X, TILE_Y, TILE = 116, 20, 88
TILE_RADIUS = 18
ICON = 64
ICON_X, ICON_Y = TILE_X + 12, TILE_Y + 12
TITLE_X, TITLE_Y, TITLE_W, TITLE_H = 36, 118, 248, 28
SUB_X, SUB_Y, SUB_W, SUB_H = 36, 148, 248, 18
DOT_Y = 176
PILL_Y, PILL_W, PILL_H = 192, 88, 32
PILL_X = (16, 116, 216)

# ---- colours ----------------------------------------------------------------
BG = (10, 12, 16)
TILE_TOP = (30, 42, 54)
TILE_BOTTOM = (14, 21, 28)
PILL_FILL = (26, 30, 37)
PILL_INK = (204, 210, 218)
DOT_IDLE = (56, 62, 72)
DEFAULT_ACCENT = (150, 178, 255)
# text palettes selected by the STRIP frame
PAL_TITLE, PAL_SUB, PAL_WARN, PAL_LIVE = 0, 1, 2, 3
TEXT_COLORS = ((242, 244, 247), (136, 145, 158), (240, 178, 92), (255, 98, 89))


def rgb565(r, g, b):
    return (r >> 3) << 11 | (g >> 2) << 5 | (b >> 3)


def rgb888(value):
    r, g, b = value >> 11, (value >> 5) & 63, value & 31
    return (r * 255 // 31, g * 255 // 63, b * 255 // 31)


def tile_rows():
    """The tile's vertical gradient as one RGB565 value per row.

    RGB565 has only a handful of dark levels, so rows are dithered between
    neighbouring steps of the gradient. Neighbours differ in as few channels as
    possible, which avoids the hue striping of dithering each channel alone.
    Free at run time: it is a table.
    """
    def at(t):
        r, g, b = (TILE_TOP[i] + (TILE_BOTTOM[i] - TILE_TOP[i]) * t for i in range(3))
        return (int(r * 31 / 255 + .5) << 11 | int(g * 63 / 255 + .5) << 5
                | int(b * 31 / 255 + .5))

    ramp, centre = [], []
    for i in range(1001):
        value = at(i / 1000)
        if not ramp or ramp[-1] != value:
            ramp.append(value)
            centre.append([i / 1000, i / 1000])
        centre[-1][1] = i / 1000
    centre = [(a + b) / 2 for a, b in centre]
    rows, error = [], 0.0
    for y in range(TILE):
        t = y / (TILE - 1)
        step = 0
        while step + 1 < len(ramp) and centre[step + 1] <= t:
            step += 1
        if step + 1 < len(ramp):
            position = step + max(0.0, (t - centre[step]) / (centre[step + 1] - centre[step]))
        else:
            position = float(step)
        want = position + error
        pick = max(0, min(len(ramp) - 1, int(want + .5)))
        error = want - pick
        rows.append(ramp[pick])
    return rows


# ---- frames -----------------------------------------------------------------
def _crc_table():
    table = []
    for value in range(256):
        crc = value
        for _ in range(8):
            crc = ((crc << 1) ^ 7) & 255 if crc & 128 else (crc << 1) & 255
        table.append(crc)
    return bytes(table)


_CRC = _crc_table()


def crc8(data, crc=0):
    for byte in data:
        crc = _CRC[crc ^ byte]
    return crc


def frame(kind, payload):
    limit = OLED_MAX_PAYLOAD if kind == OLED_PAGE else MAX_PAYLOAD
    if not 1 <= len(payload) <= limit:
        raise ValueError(f"frame {kind}: bad payload length {len(payload)}")
    body = bytes((0x80 | kind, len(payload))) + bytes(payload)
    return body + bytes((crc8(body),))


def split_frames(data):
    """Split a byte string into (kind, payload) pairs; raises on a bad frame."""
    out, pos = [], 0
    while pos < len(data):
        kind, length = data[pos] & 0x7F, data[pos + 1]
        end = pos + 2 + length
        if not data[pos] & 0x80 or crc8(data[pos:end]) != data[end]:
            raise ValueError("bad frame")
        out.append((kind, bytes(data[pos + 2:end])))
        pos = end + 1
    return out


def iter_frames(data):
    """Raw frames (with header and CRC) of a concatenated frame string."""
    pos = 0
    while pos < len(data):
        end = pos + data[pos + 1] + 3
        yield bytes(data[pos:end])
        pos = end


def page_frame(page, total, direction, accent, flags=0):
    value = rgb565(*accent)
    return frame(PAGE, (page & 255, total & 255, direction & 255, flags,
                        value >> 8, value & 255))


def status_frame(status):
    return frame(STATUS, (status,))


def fill_frame(x, y, w, h, color):
    value = rgb565(*color)
    return frame(FILL, (x & 255, x >> 8, y, w & 255, w >> 8, h,
                        value >> 8, value & 255))


def ping_frame(sequence):
    return frame(PING, (sequence & 255,))


# ---- icon codec: RLE4 -------------------------------------------------------
# Byte = run<<4 | index (run 1..15). High nibble 0: the next byte is a run of
# 16..64. 0x0F as the first byte of a row repeats the previous row. Index 0 is
# "tile gradient of this row", 1..14 the palette, 15 reserved.
def runs(row):
    out = []
    for value in row:
        if out and out[-1][1] == value:
            out[-1][0] += 1
        else:
            out.append([1, value])
    return out


def rle4_encode(rows):
    out, previous = bytearray(), None
    for row in rows:
        row = list(row)
        if row == previous:
            out.append(0x0F)
            continue
        previous = row
        for length, value in runs(row):
            if length < 16:
                out.append(length << 4 | value)
            else:
                out += bytes((value, length))
    return bytes(out)


def rle4_decode(data, width=ICON, height=ICON):
    rows, pos = [], 0
    for _ in range(height):
        if data[pos] == 0x0F:
            rows.append(list(rows[-1]))
            pos += 1
            continue
        row = []
        while len(row) < width:
            byte = data[pos]
            pos += 1
            length = byte >> 4
            if not length:
                length = data[pos]
                pos += 1
            row += [byte & 15] * length
        if len(row) != width:
            raise ValueError("run crosses the end of a row")
        rows.append(row)
    if pos != len(data):
        raise ValueError("trailing icon bytes")
    return rows


def icon_frames(data, palette):
    """ICON_BEGIN (length + 1..14 RGB565 colours) followed by ICON_DATA."""
    if not 1 <= len(data) <= SLOT or len(palette) > 14:
        raise ValueError("icon does not fit the slot")
    head = [len(data) & 255, len(data) >> 8]
    for color in palette or (0,):
        head += [color >> 8, color & 255]
    out = [frame(ICON_BEGIN, head)]
    out += [frame(ICON_DATA, data[i:i + 64]) for i in range(0, len(data), 64)]
    return b"".join(out)


# ---- text strips ------------------------------------------------------------
# Nibble = level<<2 | k. Four grey levels carry antialiased text; the run length
# table differs per level because background runs are long and edges are short.
STRIP_RUNS = ((1, 3, 8, 24), (1, 2, 3, 5), (1, 2, 3, 5), (1, 2, 4, 9))
_STRIP_HEAD = 6
_STRIP_NIBBLES = (MAX_PAYLOAD - _STRIP_HEAD) * 2
# The Nano draws a frame in one go and a middle press waits for it: 512 px is
# about 1.5 ms.
_STRIP_PIXELS = 512


def _row_nibbles(row):
    out = []
    for length, level in runs(row):
        while length:
            for k in (3, 2, 1, 0):
                if STRIP_RUNS[level][k] <= length:
                    break
            out.append(level << 2 | k)
            length -= STRIP_RUNS[level][k]
    return out


def strip_frames(rows, x, y, palette):
    """Encode rows of levels 0..3 into STRIP frames made of whole rows."""
    width = len(rows[0])
    if not 1 <= width <= 255:
        raise ValueError("strip width")
    out, pending, first = [], [], 0

    def emit(upto):
        if upto == first:
            return
        nibbles = pending + [0] * (len(pending) & 1)
        packed = bytes(nibbles[i] << 4 | nibbles[i + 1]
                       for i in range(0, len(nibbles), 2))
        out.append(frame(STRIP, bytes((y + first, x & 255, x >> 8, width,
                                       upto - first, palette)) + packed))

    for index, row in enumerate(rows):
        nibbles = _row_nibbles(row)
        if len(nibbles) > _STRIP_NIBBLES:   # pathological: drop the grey edges
            nibbles = _row_nibbles([3 if v > 1 else 0 for v in row])
        if len(nibbles) > _STRIP_NIBBLES:
            nibbles = _row_nibbles([0] * width)
        if (len(pending) + len(nibbles) > _STRIP_NIBBLES
                or (index - first + 1) * width > _STRIP_PIXELS):
            emit(index)
            pending, first = [], index
        pending += nibbles
    emit(len(rows))
    return b"".join(out)


def strip_decode(data):
    """Inverse of strip_frames: returns (x, y, palette, rows)."""
    rows, origin = [], None
    for kind, payload in split_frames(data):
        assert kind == STRIP
        y, lo, hi, width, height, palette = payload[:_STRIP_HEAD]
        origin = origin or (lo | hi << 8, y, palette)
        pixels = []
        for byte in payload[_STRIP_HEAD:]:
            for nibble in (byte >> 4, byte & 15):
                level = nibble >> 2
                left = width * height - len(pixels)
                pixels += [level] * min(left, STRIP_RUNS[level][nibble & 3])
        rows += [pixels[i:i + width] for i in range(0, width * height, width)]
    return origin + (rows,)


# ---- OLED pages: packbits ---------------------------------------------------
_REPEAT = re.compile(rb"(.)\1{2,}", re.DOTALL)


def packbits(data):
    """0x80|(n-1), value  or  (n-1), n literal bytes."""
    out, pos = bytearray(), 0

    def literals(end):
        for start in range(pos, end, 128):
            chunk = data[start:min(end, start + 128)]
            out.append(len(chunk) - 1)
            out.extend(chunk)

    for match in _REPEAT.finditer(data):
        literals(match.start())
        pos = match.start()
        while match.end() - pos >= 3:
            count = min(128, match.end() - pos)
            out.append(0x80 | (count - 1))
            out.append(data[pos])
            pos += count
    literals(len(data))
    return bytes(out)


def unpackbits(data):
    out, pos = bytearray(), 0
    while pos < len(data):
        code = data[pos]
        count = (code & 0x7F) + 1
        if code & 0x80:
            out += data[pos + 1:pos + 2] * count
            pos += 2
        else:
            out += data[pos + 1:pos + 1 + count]
            pos += 1 + count
    return bytes(out)


def oled_page_frame(page, data):
    """One 128-byte SSD1306 page, packed only when that is smaller."""
    packed = packbits(data)
    if len(packed) < len(data):
        return frame(OLED_PAGE, bytes((0x80 | page,)) + packed)
    return frame(OLED_PAGE, bytes((page,)) + bytes(data))
