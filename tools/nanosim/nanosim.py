"""Virtual-time harness around avrsim.c: ATmega328P + ST7789 + SSD1306.

It runs the real compiled .hex and counts cycles. Assumptions: USB adds 1 ms in
each direction, two SPDR writes must be 17 cycles apart, I2C never stretches.
The shared library is compiled on first use (needs gcc; nothing is committed).
"""
import ctypes as C
import hashlib
import os
import subprocess
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MHZ = 16


def library():
    source = os.path.join(HERE, "avrsim.c")
    with open(source, "rb") as handle:
        digest = hashlib.sha1(handle.read()).hexdigest()[:12]
    folder = os.environ.get("NANOSIM_BUILD") or os.path.join(
        tempfile.gettempdir(), "deckd-nanosim")
    path = os.path.join(folder, f"libnano-{digest}.so")
    if not os.path.isfile(path):
        os.makedirs(folder, exist_ok=True)
        subprocess.run(["gcc", "-O2", "-shared", "-fPIC", "-w", "-o", path, source],
                       check=True)
    return path


class Nano:
    """One simulated board. The simulator keeps global state: one at a time."""

    def __init__(self, hexfile, usb_ms=1.0):
        lib = self.lib = C.CDLL(library())
        lib.sim_cycles.restype = C.c_uint64
        lib.sim_run.argtypes = [C.c_uint64]
        lib.sim_uart_in.argtypes = [C.c_char_p, C.c_int, C.c_uint64]
        lib.sim_fb.restype = C.POINTER(C.c_uint16 * 76800)
        lib.sim_oled.restype = C.POINTER(C.c_uint8 * 1024)
        data, base = bytearray(b"\xff" * 32768), 0
        with open(hexfile) as handle:
            for text in handle:
                row = bytes.fromhex(text.strip()[1:])
                count, address, kind = row[0], row[1] << 8 | row[2], row[3]
                if kind == 0:
                    data[base + address:base + address + count] = row[4:4 + count]
                elif kind == 2:
                    base = (row[4] << 8 | row[5]) << 4
        lib.sim_load(bytes(data), 32768)
        self.rx = []                # (ms, byte) sent by the Nano
        self.usb_ms = usb_ms
        self.line_free = 0.0        # when the host's UART line is free again

    @property
    def ms(self):
        return self.lib.sim_cycles() / (MHZ * 1000)

    def run(self, ms):
        self.run_to(self.ms + ms)

    def run_to(self, ms):
        self.lib.sim_run(int(ms * MHZ * 1000))
        buf = (C.c_uint8 * 4096)()
        at = (C.c_uint64 * 4096)()
        while True:
            count = self.lib.sim_uart_out(buf, at, 4096)
            self.rx += [(at[i] / (MHZ * 1000), buf[i]) for i in range(count)]
            if count < 4096:
                break

    def send(self, data, delay=None):
        delay = self.usb_ms if delay is None else delay
        start = max(self.ms + delay, self.line_free)
        self.line_free = start + len(data) * 0.04          # 250000 baud
        self.lib.sim_uart_in(bytes(data), len(data), int(start * MHZ * 1000))

    def button(self, key, down):
        self.lib.sim_pin({"L": 2, "E": 3, "R": 4}[key], 0 if down else 1)

    def counter(self, name):
        return C.c_uint32.in_dll(self.lib, name).value

    def stats(self):
        return {name: self.counter(name) for name in
                ("st_overrun", "st_wcol", "st_badop", "st_badaddr")}

    def stack_low(self):
        return self.lib.sim_minsp()

    def marks(self, since=0):
        """(index, ms, value) of GPIOR0 writes made by the firmware."""
        at = (C.c_uint64 * 65536).in_dll(self.lib, "marks")
        value = (C.c_uint8 * 65536).in_dll(self.lib, "markv")
        return [(i, at[i % 65536] / (MHZ * 1000), value[i % 65536])
                for i in range(since, self.counter("nmarks"))]

    def pixel(self, x, y):
        return self.lib.sim_fb().contents[y * 320 + x]

    def text_lines(self):
        """ASCII lines from the Nano; credit bytes are not text."""
        out, current = [], b""
        for at, byte in self.rx:
            if byte >= 0x80:
                continue
            if byte == 10:
                out.append((at, current.decode("latin-1")))
                current = b""
            else:
                current += bytes((byte,))
        return out

    def tft(self, scale=1):
        from PIL import Image
        raw = bytearray()
        for value in self.lib.sim_fb().contents:
            raw += bytes(((value >> 11) * 255 // 31, ((value >> 5) & 63) * 255 // 63,
                          (value & 31) * 255 // 31))
        image = Image.frombytes("RGB", (320, 240), bytes(raw))
        return image.resize((320 * scale, 240 * scale), 0) if scale != 1 else image

    def oled_bytes(self):
        return bytes(self.lib.sim_oled().contents)

    def oled(self, scale=2):
        return oled_image(self.oled_bytes(), scale)


def oled_image(pages, scale=2):
    """1024 bytes in SSD1306 page order -> Pillow image (upright)."""
    from PIL import Image
    image = Image.new("L", (128, 64))
    pixels = image.load()
    for y in range(64):
        for x in range(128):
            pixels[x, y] = 255 if pages[(y >> 3) * 128 + x] >> (y & 7) & 1 else 0
    return image.resize((128 * scale, 64 * scale), 0)
