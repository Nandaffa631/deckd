"""Unit tests: python -m unittest discover -s tests

No hardware and no OBS. Tests that need Pillow or PyQt5 are skipped without them.
The firmware itself is tested by tools/nanosim/acceptance.py.
"""
import json
import os
import random
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import deck            # noqa: E402
import deck_assets     # noqa: E402
import deck_oled       # noqa: E402
import deck_proto as proto  # noqa: E402

try:
    from PIL import Image, ImageDraw
except ImportError:
    Image = None
try:
    import deck_gui
except ImportError:
    deck_gui = None


class Codecs(unittest.TestCase):
    def test_crc_and_frames(self):
        self.assertEqual(proto.crc8(b"123456789"), 0xF4)
        data = proto.status_frame(1) + proto.ping_frame(7)
        self.assertEqual(proto.split_frames(data),
                         [(proto.STATUS, b"\x01"), (proto.PING, b"\x07")])
        broken = bytearray(data)
        broken[2] ^= 1
        with self.assertRaises(ValueError):
            proto.split_frames(bytes(broken))
        with self.assertRaises(ValueError):
            proto.frame(proto.ICON_DATA, bytes(129))

    def test_icon_rle(self):
        rng = random.Random(1)
        rows = [[rng.choice((0, 0, 0, 3, 14)) for _ in range(64)] for _ in range(20)]
        rows += [rows[-1]] * 20 + [[0] * 64] * 24
        self.assertEqual(proto.rle4_decode(proto.rle4_encode(rows)), rows)

    def test_text_strips(self):
        rng = random.Random(2)
        rows = [[0] * 248 for _ in range(6)]
        rows += [[rng.randrange(4) for _ in range(248)] for _ in range(4)]
        rows += [[0] * 100 + [3] * 40 + [0] * 108 for _ in range(18)]
        data = proto.strip_frames(rows, 36, 118, proto.PAL_TITLE)
        x, y, palette, out = proto.strip_decode(data)
        self.assertEqual((x, y, palette), (36, 118, proto.PAL_TITLE))
        self.assertEqual(len(out), len(rows))
        self.assertEqual(out[:6], rows[:6])
        self.assertEqual(out[10:], rows[10:])
        # a press must never wait long for one frame to be drawn
        for _, payload in proto.split_frames(data):
            self.assertLessEqual(payload[3] * payload[4], 1024)

    def test_packbits(self):
        rng = random.Random(3)
        for data in (bytes(128), bytes(range(128)), b"ab" * 64,
                     bytes(rng.choice(b"\0\0\xff\x0f") for _ in range(128))):
            self.assertEqual(proto.unpackbits(proto.packbits(data)), data)
            packed = proto.split_frames(proto.oled_page_frame(2, data))[0][1]
            body = proto.unpackbits(packed[1:]) if packed[0] & 0x80 else packed[1:]
            self.assertEqual((packed[0] & 7, body), (2, data))


class Credits(unittest.TestCase):
    def link(self, state="v4"):
        self.sent = bytearray()
        return deck.Link(self.sent.extend, 0.0, state)

    def test_window_is_never_exceeded(self):
        link = self.link()
        chunk = proto.frame(proto.ICON_DATA, bytes(64))     # 67 bytes
        link.queue("icon", [chunk] * 8)
        link.pump(0.0)
        self.assertEqual(len(self.sent), 2 * len(chunk))
        self.assertLessEqual(link.in_flight, proto.WINDOW)
        link.receive(bytes((0x80 | 4,)), 0.01)              # 64 bytes consumed
        self.assertEqual(link.in_flight, 2 * len(chunk) - 64)
        link.pump(0.01)
        self.assertEqual(len(self.sent), 3 * len(chunk))

    def test_oled_waits_behind_the_ui(self):
        link = self.link()
        link.queue("icon", [proto.frame(proto.ICON_DATA, bytes(64))] * 3)
        link.queue_oled(0, proto.oled_page_frame(0, bytes(128)))
        link.pump(0.0)
        self.assertEqual(len(link.oled), 1)

    def test_stall_and_nak_resend(self):
        link = self.link()
        link.queue("icon", [proto.frame(proto.ICON_DATA, bytes(64))] * 2)
        link.pump(0.0)
        self.assertEqual(link.tick(deck.STALL_SECONDS + .01), [("fail", None)])
        self.assertEqual(link.in_flight, 0)
        self.assertEqual(link.receive(b"NAK\n", 1.0), [("fail", None)])

    def test_text_and_credit_bytes_mixed(self):
        link = self.link()
        link.in_flight = 100
        events = link.receive(b"BT\x82N:R\r\n", 0.0)
        self.assertEqual(events, [("button", "R")])
        self.assertEqual(link.in_flight, 68)


class Recovery(unittest.TestCase):
    def test_nak_wakes_the_loop_after_the_pause(self):
        """The queues are empty after a NAK; the loop must still come back."""
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "config.yaml")
            with open(path, "w") as handle:
                handle.write("apps: [{name: Calc, command: calc}]\n")
            now = [100.0]
            obs = type("Obs", (), {"status": lambda self: {"connected": False},
                                   "configure": lambda self, settings: False})()
            daemon = deck.Daemon(config_path=path, cache_dir=folder, obs=obs,
                                 clock=lambda: now[0], build=None,
                                 state_file=os.path.join(folder, "state.json"))
            sent = bytearray()
            daemon.connect(sent.extend, state="v4")
            daemon.tick()
            now[0] += 0.05
            daemon.receive(b"NAK\n")
            self.assertTrue(daemon.link.idle)
            self.assertLessEqual(daemon.tick(), now[0] + deck.NAK_PAUSE)
            del sent[:]
            now[0] += deck.NAK_PAUSE
            daemon.tick()
            self.assertTrue(sent, "nothing was resent after the pause")

    def test_quiet_tail_draws_a_ping(self):
        sent = bytearray()
        link = deck.Link(sent.extend, 0.0, "v4")
        link.queue("icon", [proto.frame(proto.ICON_DATA, bytes(64))])
        link.pump(0.0)
        del sent[:]
        due = link.next_time(0.0)
        self.assertLessEqual(due, deck.PROBE_SECONDS)
        link.tick(due)
        self.assertEqual(proto.split_frames(bytes(sent))[0][0], proto.PING)
        link.receive(b"PONG\n", due + .001)
        del sent[:]
        link.tick(due + 1)
        self.assertEqual(sent, b"")


class Dashboard(unittest.TestCase):
    @unittest.skipIf(Image is None, "needs Pillow")
    def test_nothing_overlaps_or_leaves_the_panel(self):
        import itertools
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "atlas.bin")
            deck_assets.build_atlas(path)
            atlas = deck_oled.Atlas.load(path)
        for cpu, fps, dropped, seconds in itertools.product(
                (0, 12, 100), (30, 60, 144), (0, 23, 148, 12345, 99999),
                (0, 3723, 36000, 360000)):
            status = {"connected": True, "recording": True, "streaming": True,
                      "virtual_cam": True, "record_seconds": seconds,
                      "cpu": cpu, "fps": fps, "dropped": dropped}
            boxes = []
            for x, y, font, text in deck_oled.layout(atlas, status):
                width = 6 if font is None else atlas.width(font, text)
                height = 6 if font is None else atlas.height(font)
                self.assertTrue(0 <= x and x + width <= 128 and y + height <= 64,
                                (status, text, x, width))
                boxes.append((x, y, x + width, y + height, text))
            for a, b in itertools.combinations(boxes, 2):
                apart = (a[2] <= b[0] or b[2] <= a[0]
                         or a[3] <= b[1] or b[3] <= a[1])
                self.assertTrue(apart, (status, a, b))


class Versions(unittest.TestCase):
    def test_v4_handshake(self):
        sent = bytearray()
        link = deck.Link(sent.extend, 0.0)
        link.receive(b"CAP:4|1152|192|0\n", 0.1)
        self.assertIn(b"HELLO:4\n", sent)
        self.assertEqual(link.receive(b"CAP:4|1152|192|1\n", 0.2), [("ready", None)])
        self.assertEqual(link.state, "v4")

    def test_old_firmware_falls_back_to_v3(self):
        sent = bytearray()
        link = deck.Link(sent.extend, 0.0)
        now, events = 0.0, []
        while link.state != "v3" and now < 10:
            now += .1
            events += link.tick(now)
        self.assertEqual(link.state, "v3")
        self.assertEqual(sent.count(b"HELLO:4"), deck.HELLO_TRIES)
        self.assertLess(now, 4)


class Config(unittest.TestCase):
    RAW = """\
port: /dev/ttyUSB0
baud: 250000
my_key: kept
obs: {host: 127.0.0.1, port: 4455, password: "", extra: 1}
oled: {mode: media, file: a.gif, later: 2}
apps:
- {name: Calc, command: gnome-calculator, icon_file: x.png, note: hi}
- {name: Rec, action: obs.record.toggle}
"""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.folder.name, "config.yaml")
        with open(self.path, "w") as handle:
            handle.write(self.RAW)

    def tearDown(self):
        self.folder.cleanup()

    def test_daemon_reads_it(self):
        _port, baud, apps, _obs, oled = deck.load_config(self.path)
        self.assertEqual((baud, len(apps), oled["mode"]), (250000, 2, "media"))

    @unittest.skipIf(deck_gui is None, "needs PyQt5")
    def test_gui_save_keeps_unknown_keys_and_is_private(self):
        import yaml
        old, deck_gui.CONFIG_PATH = deck_gui.CONFIG_PATH, self.path
        try:
            port, baud, apps, obs = deck_gui.read_config()
            oled = deck_gui.read_oled()
            oled["invert"] = True
            deck_gui.write_config(port, baud, apps, obs, oled)
            with open(self.path) as handle:
                raw = yaml.safe_load(handle)
        finally:
            deck_gui.CONFIG_PATH = old
        self.assertEqual(raw["my_key"], "kept")
        self.assertEqual(raw["obs"]["extra"], 1)
        self.assertEqual((raw["oled"]["later"], raw["oled"]["invert"]), (2, True))
        self.assertEqual((raw["apps"][0]["icon_file"], raw["apps"][0]["note"]),
                         ("x.png", "hi"))
        self.assertFalse(os.path.exists(self.path + ".tmp"))
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)


@unittest.skipIf(Image is None, "needs Pillow")
class Media(unittest.TestCase):
    def test_animated_gif_to_o1(self):
        with tempfile.TemporaryDirectory() as folder:
            frames = []
            for i in range(10):
                frame = Image.new("L", (64, 32), 0)
                ImageDraw.Draw(frame).rectangle((i * 6, 4, i * 6 + 12, 28), fill=255)
                frames.append(frame)
            source = os.path.join(folder, "a.gif")
            frames[0].save(source, save_all=True, append_images=frames[1:],
                           duration=60, loop=0)
            target = os.path.join(folder, "a.o1")
            settings = deck_assets.oled_settings({"file": source, "fps": 15})
            # 60 ms is within reach of a 15 fps cap: no frame may be dropped
            self.assertEqual(deck_assets.convert_media(source, target, settings), 10)
            media = deck_oled.Media(target)
            self.assertAlmostEqual(media.length, .6)
            self.assertEqual(media.at(0.0)[0], 0)
            self.assertEqual(media.at(0.61)[0], 0)
            self.assertEqual(media.at(0.07)[0], 1)
            self.assertEqual(len(media.frame(3)), 1024)
            self.assertNotEqual(media.frame(0), media.frame(5))
            media.close()

    def test_still_image_and_invert(self):
        with tempfile.TemporaryDirectory() as folder:
            source = os.path.join(folder, "b.png")
            Image.new("L", (128, 64), 0).save(source)
            target = os.path.join(folder, "b.o1")
            for invert, byte in ((False, 0), (True, 255)):
                settings = deck_assets.oled_settings({"invert": invert})
                deck_assets.convert_media(source, target, settings)
                media = deck_oled.Media(target)
                self.assertEqual(media.at(5.0), (0, None))
                self.assertEqual(media.frame(0), bytes((byte,)) * 1024)
                media.close()

    def test_truncated_file_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "c.o1")
            with open(path, "wb") as handle:
                handle.write(b"O1\x02\x00" + bytes(1026))
            with self.assertRaises(ValueError):
                deck_oled.Media(path)


@unittest.skipIf(deck_gui is None, "needs PyQt5")
class GuiSaving(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.folder.name, "config.yaml")
        self.old, deck_gui.CONFIG_PATH = deck_gui.CONFIG_PATH, self.path

    def tearDown(self):
        deck_gui.CONFIG_PATH = self.old
        self.folder.cleanup()

    def put(self, text, path=None):
        with open(path or self.path, "w") as handle:
            handle.write(text)

    def on_disk(self):
        with open(self.path) as handle:
            return handle.read()

    def round_trip(self):
        port, baud, apps, obs = deck_gui.read_config()
        deck_gui.write_config(port, baud, apps, obs, deck_gui.read_oled())
        return deck_gui.yaml.safe_load(self.on_disk())

    def test_a_broken_file_is_never_written_over(self):
        for text in ("obs: {password: s\napps: [", "- just\n- a list\n",
                     "apps: nope\n"):
            self.put(text)
            self.assertTrue(deck_gui.config_problem())
            port, baud, apps, obs = deck_gui.read_config()
            with self.assertRaises(OSError):
                deck_gui.write_config(port, baud, apps, obs)
            self.assertEqual(self.on_disk(), text)
        os.remove(self.path)           # no file yet is not a broken one
        self.assertEqual(deck_gui.config_problem(), "")
        self.assertEqual(self.round_trip()["apps"], [])

    def test_what_the_window_does_not_list_survives(self):
        raw = {"spare": None, "apps": [
            {"name": "Later", "action": "obs.from.the.future", "x": ""},
            {"name": "Calc", "command": "calc", "note": "", "extra": None},
            {"name": "Unfinished"},
            {"name": "Rec", "action": "obs.record.toggle", "command": "obs"},
            "stray"]}
        self.put(deck_gui.yaml.safe_dump(raw, sort_keys=False))
        self.assertEqual(len(deck_gui.read_config()[2]), 2)
        saved = self.round_trip()
        self.assertEqual(saved["apps"], raw["apps"])
        self.assertIn("spare", saved)

    def test_an_edit_changes_only_what_was_edited(self):
        self.put("apps:\n- {name: Calc, command: calc, icon_file: a.png, "
                 "icon: b.png, note: ''}\n")
        port, baud, apps, obs = deck_gui.read_config()
        new = dict(apps[0], name="Sums", icon="")
        del new["icon_file"]
        deck_gui.write_config(port, baud, [new], obs)
        self.assertEqual(deck_gui.yaml.safe_load(self.on_disk())["apps"],
                         [{"name": "Sums", "command": "calc", "note": ""}])

    @unittest.skipIf(os.name == "nt", "needs symlinks")
    def test_a_symlinked_config_stays_a_link(self):
        target = os.path.join(self.folder.name, "real.yaml")
        self.put("kept: 1\n", target)
        os.symlink(target, self.path)
        self.assertEqual(self.round_trip()["kept"], 1)
        self.assertTrue(os.path.islink(self.path))


class OledToggle(unittest.TestCase):
    def test_button_choice_holds_until_the_config_changes(self):
        with tempfile.TemporaryDirectory() as folder:
            config = os.path.join(folder, "config.yaml")
            state = os.path.join(folder, "state.json")
            with open(config, "w") as handle:
                handle.write("apps: []\noled: {mode: media}\n")

            class Obs:
                def status(self):
                    return {}

            daemon = deck.Daemon(config, folder, obs=Obs(), state_file=state)
            daemon.toggle_oled()
            self.assertEqual(daemon.oled_mode(), "obs")
            with open(state) as handle:
                self.assertEqual(json.load(handle)["oled_mode"], "obs")
            daemon.oled = dict(daemon.oled, invert=True)     # a newer edit wins
            self.assertEqual(daemon.oled_mode(), "media")


class Daemon(unittest.TestCase):
    def test_import_stays_light(self):
        import subprocess
        code = ("import sys, deck; bad = [m for m in ('PIL', 'PyQt5') "
                "if m in sys.modules]; sys.exit(1 if bad else 0)")
        self.assertEqual(subprocess.run(
            [sys.executable, "-c", code], cwd=deck.BASE_DIR).returncode, 0)


if __name__ == "__main__":
    unittest.main()
