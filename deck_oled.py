"""The 128x64 OLED, composed on the PC: OBS stats and GIF/image playback.

Standard library only (the daemon imports it). Glyphs and media frames were
rendered ahead of time by deck_assets.py. A frame is 1024 bytes in SSD1306
page order: byte = 8 vertical pixels, bit 0 on top.
"""

import mmap
import struct

WIDTH, HEIGHT = 128, 64
SMALL, MEDIUM, BIG = 0, 1, 2
MARGIN = 2              # keep text off the edge of the glass
GAP = 6                 # least space between two numbers in the bottom row
DROP = "\x7f"           # "dropped frames" arrow, drawn by build_atlas


class Atlas:
    """1-bit glyphs stored as columns, so blitting is a shift and an OR."""

    def __init__(self, data):
        if data[:4] != b"OATL":
            raise ValueError("not a glyph atlas")
        self.fonts, pos = [], 5
        for _ in range(data[4]):
            height, count = data[pos], data[pos + 1]
            pos += 2
            glyphs = {}
            for _ in range(count):
                char, width = chr(data[pos]), data[pos + 1]
                glyphs[char] = struct.unpack_from(f"<{width}I", data, pos + 2)
                pos += 2 + width * 4
            self.fonts.append((height, glyphs))

    @classmethod
    def load(cls, path):
        try:
            with open(path, "rb") as handle:
                return cls(handle.read())
        except (OSError, ValueError, IndexError, struct.error):
            return None

    def height(self, font):
        return self.fonts[font][0]

    def columns(self, font, text):
        glyphs = self.fonts[font][1]
        out = []
        for char in text:
            out.extend(glyphs.get(char) or glyphs.get("?") or ())
        return out

    def width(self, font, text):
        return len(self.columns(font, text))

    def baseline(self, font):
        """Rows from the top of a line down to the foot of the digits."""
        bits = 0
        for column in self.columns(font, "0"):
            bits |= column
        return bits.bit_length()


class Canvas:
    def __init__(self):
        self.data = bytearray(WIDTH * HEIGHT // 8)

    def column(self, x, y, bits):
        if not 0 <= x < WIDTH:
            return
        bits <<= y
        page = 0
        while bits and page < 8:
            self.data[page * WIDTH + x] |= bits & 255
            bits >>= 8
            page += 1

    def text(self, atlas, font, x, y, text):
        columns = atlas.columns(font, text)
        for offset, bits in enumerate(columns):
            self.column(x + offset, y, bits)
        return len(columns)

    def centre(self, atlas, font, y, text):
        self.text(atlas, font, max(0, (WIDTH - atlas.width(font, text)) // 2), y, text)

    def dot(self, x, y):
        for offset, bits in enumerate((0b011110, 0b111111, 0b111111, 0b111111,
                                       0b111111, 0b011110)):
            self.column(x + offset, y, bits)


def clock(seconds):
    seconds = max(0, int(seconds))
    hours, minutes, secs = seconds // 3600, seconds // 60 % 60, seconds % 60
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def message(atlas, title, detail=""):
    canvas = Canvas()
    canvas.centre(atlas, MEDIUM, 18 if detail else 26, title)
    if detail:
        canvas.centre(atlas, SMALL, 40, detail)
    return bytes(canvas.data)


def _count(number):
    """1234 -> 1.2k: four characters at most."""
    for size, unit in ((10 ** 9, "G"), (10 ** 6, "M"), (10 ** 3, "k")):
        if number >= size:
            tenths = number * 10 // size
            if tenths < 100:
                return f"{tenths // 10}.{tenths % 10}{unit}"
            return f"{number // size}{unit}"
    return str(number)


def _footer(atlas, status):
    """The bottom row, shortened until it fits with room between the numbers."""
    cpu = f"CPU {round(status.get('cpu', 0))}%"
    fps = f"{round(status.get('fps', 0))} fps"
    dropped = max(0, int(status.get("dropped", 0)))
    room = WIDTH - 2 * MARGIN
    for texts in ((cpu, fps, f"{dropped} drop"), (cpu, fps, f"{DROP}{dropped}"),
                  (cpu, fps, DROP + _count(dropped)),
                  (cpu, fps.replace(" ", ""), DROP + _count(dropped)),
                  (cpu, DROP + _count(dropped)), (DROP + _count(dropped),)):
        widths = [atlas.width(SMALL, text) for text in texts]
        if sum(widths) + GAP * (len(texts) - 1) <= room:
            break
    y = HEIGHT - atlas.height(SMALL)
    if len(texts) == 1:
        return [(WIDTH - MARGIN - widths[0], y, SMALL, texts[0])]
    spare, x, items = room - sum(widths), MARGIN, []
    for index, (text, width) in enumerate(zip(texts, widths)):
        items.append((x, y, SMALL, text))
        gaps = len(texts) - 1
        x += width + spare // gaps + (index < spare % gaps)
    return items


def _timer(atlas, seconds):
    """One large centred time; from 10 hours the seconds are set small."""
    seconds, y = max(0, int(seconds)), 19
    big, small = clock(seconds), ""
    if seconds >= 36000:
        big, small = f"{seconds // 3600}:{seconds // 60 % 60:02d}", f":{seconds % 60:02d}"
        if atlas.width(BIG, big) + atlas.width(SMALL, small) > WIDTH - 2 * MARGIN:
            small = ""
    width = atlas.width(BIG, big) + (atlas.width(SMALL, small) if small else 0)
    x = max(0, (WIDTH - width) // 2)
    items = [(x, y, BIG, big)]
    if small:
        items.append((x + atlas.width(BIG, big),
                      y + atlas.baseline(BIG) - atlas.baseline(SMALL), SMALL, small))
    return items


def layout(atlas, status, blink=True):
    """The connected dashboard as (x, y, font, text); font None is the REC dot."""
    recording = bool(status.get("recording"))
    streaming = bool(status.get("streaming"))
    paused = recording and bool(status.get("paused"))
    if paused:
        state = "Paused"
    elif recording:
        state = "REC"
    elif streaming:
        state = "LIVE"
    else:
        state = "Ready"

    items, x = [], MARGIN
    if (recording or streaming) and not paused:
        if blink:
            items.append((x, 5, None, ""))
        x += 10
    items.append((x, 0, MEDIUM, state))
    extras = []
    if recording and streaming:
        extras.append("LIVE")
    if status.get("virtual_cam"):
        extras.append("CAM")
    if extras:
        text = "  ".join(extras)
        items.append((WIDTH - MARGIN - atlas.width(SMALL, text), 2, SMALL, text))

    seconds = status.get("record_seconds") if recording else (
        status.get("stream_seconds") if streaming else 0)
    items += _timer(atlas, seconds or 0)
    if "cpu" in status:
        items += _footer(atlas, status)
    return items


def dashboard(atlas, status, blink=True):
    """OBS stats: the state, one large timer, three quiet numbers."""
    if not status.get("connected"):
        return message(atlas, "OBS offline", "Waiting for OBS")
    canvas = Canvas()
    for x, y, font, text in layout(atlas, status, blink):
        if font is None:
            canvas.dot(x, y)
        else:
            canvas.text(atlas, font, x, y, text)
    return bytes(canvas.data)


class Media:
    """An .o1 file, mapped: u16 count, then (u16 delay_ms, 1024 bytes) each."""

    STRIDE = 2 + 1024

    def __init__(self, path):
        with open(path, "rb") as handle:
            self.data = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
        if self.data[:2] != b"O1":
            raise ValueError("not an O1 file")
        self.count = struct.unpack_from("<H", self.data, 2)[0]
        if not self.count or len(self.data) != 4 + self.count * self.STRIDE:
            raise ValueError("truncated O1 file")
        self.ends, total = [], 0
        for index in range(self.count):
            total += max(1, struct.unpack_from("<H", self.data,
                                               4 + index * self.STRIDE)[0])
            self.ends.append(total)
        self.length = total / 1000

    def frame(self, index):
        start = 4 + index * self.STRIDE + 2
        return self.data[start:start + 1024]

    def at(self, elapsed):
        """(frame index, seconds until the next one) for a looping clip."""
        if self.count == 1:
            return 0, None
        position = int((elapsed % self.length) * 1000)
        low, high = 0, self.count - 1
        while low < high:
            middle = (low + high) // 2
            if self.ends[middle] > position:
                high = middle
            else:
                low = middle + 1
        return low, (self.ends[low] - position) / 1000

    def close(self):
        self.data.close()
