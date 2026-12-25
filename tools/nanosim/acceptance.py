#!/usr/bin/env python3
"""The acceptance list, run against the compiled hex in virtual time.

    python tools/nanosim/acceptance.py [--old-hex v3.hex] [--old-rev <git rev>]

Needs gcc (for the simulator), Pillow, PyQt5 and PyYAML. --old-hex adds "new
daemon + old firmware"; --old-rev names a revision whose deck.py speaks only v3
and adds "old daemon + new firmware". Nothing touches real hardware.
"""
import argparse
import os
import random
import subprocess
import sys
import tempfile
import types

sys.dont_write_bytecode = True
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import yaml                     # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

from rig import HEX, ROOT, FakeObs, Rig, deck, deck_assets  # noqa: E402
from nanosim import Nano        # noqa: E402
import deck_proto as proto      # noqa: E402

NAMES = ("Calculator", "Terminal", "Files", "Browser", "Editor")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(ok)
    print(f"{'ok  ' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""),
          flush=True)


def make_project(folder):
    """A config with plain launcher pages, plus one with a GIF on the OLED."""
    frames = []
    for i in range(24):
        frame = Image.new("L", (128, 64), 40)
        draw = ImageDraw.Draw(frame)
        draw.ellipse((i * 4, 12, i * 4 + 36, 48), fill=255)
        draw.rectangle((0, 56, i * 5, 63), fill=150)
        frames.append(frame)
    gif = os.path.join(folder, "ball.gif")
    frames[0].save(gif, save_all=True, append_images=frames[1:], duration=66, loop=0)
    apps = [{"name": n, "command": n.lower()} for n in NAMES]
    paths = {}
    for mode in ("obs", "media"):
        paths[mode] = os.path.join(folder, f"{mode}.yaml")
        with open(paths[mode], "w", encoding="utf-8") as handle:
            yaml.safe_dump({"port": "/dev/null", "apps": apps,
                            "oled": {"mode": mode, "file": gif}}, handle)
    return paths


class Run:
    """A Rig plus bookkeeping: link failures and where the screen should be."""

    def __init__(self, config, cache, hexfile=HEX):
        self.rig = Rig(config, cache, hexfile=hexfile,
                       state=os.path.join(cache, "state.json"))
        self.failures = []
        handle = self.rig.daemon.handle

        def counting(events):
            self.failures += [k for k, _ in events if k in ("fail", "rdy_timeout")]
            handle(events)
        self.rig.daemon.handle = counting
        self.rig.run(1200 if hexfile == HEX else 4800)

    @property
    def nano(self):
        return self.rig.nano

    def screen(self):
        return bytes(self.nano.tft().crop((0, 0, 320, 240)).tobytes())

    def references(self, settle=900):
        """The finished screen of every page, navigated slowly."""
        out = [self.screen()]
        for _ in NAMES[1:]:
            self.rig.press("R", after=settle)
            out.append(self.screen())
        self.rig.press("R", after=settle)
        self.failures.clear()
        return out

    def buttons_seen(self, since=0):
        # v3 firmware ends its lines with CRLF
        return [(at, line.strip()) for at, line in self.nano.text_lines()
                if at >= since and line.startswith("BTN:")]

    def presses(self, plan, hold, references, settle=1200):
        """plan: [(key, gap_ms)]. Returns what went wrong."""
        rig, start = self.rig, self.nano.ms
        index, latency = rig.daemon.index, []
        for key, gap in plan:
            before = self.nano.ms
            rig.press(key, hold=hold, after=max(0, gap - hold))
            seen = self.buttons_seen(before)
            latency.append(seen[0][0] - before if seen else float("inf"))
            index = (index + (1 if key == "R" else -1)) % len(NAMES)
        rig.run(settle)
        problems = []
        got = [line[4:] for _, line in self.buttons_seen(start)]
        if got != [k for k, _ in plan]:
            problems.append(f"saw {len(got)}/{len(plan)} presses")
        if rig.daemon.index != index:
            problems.append(f"daemon on page {rig.daemon.index}, expected {index}")
        if references and self.screen() != references[index]:
            problems.append(f"screen does not show page {index}")
        return problems, max(latency)


def clean_stats(nano):
    stats = nano.stats()
    return all(stats[k] == 0 for k in ("st_overrun", "st_wcol", "st_badop")), stats


def sweep(run, label, references, gaps):
    bad, worst = [], 0.0
    for gap in gaps:
        problems, latency = run.presses([("R", gap), ("R", gap)], min(40, gap - 10),
                                        references)
        worst = max(worst, latency)
        bad += [f"gap {gap}: {p}" for p in problems]
    check(f"{label}: double press, gaps {gaps[0]}-{gaps[-1]} ms", not bad,
          "; ".join(bad[:3]) or f"worst BTN {worst:.2f} ms")
    return worst


def timing(run, label, rounds=45):
    """BTN <= 1 ms, pill <= 10 ms, icon frame <= 16 ms, pressed at random times."""
    rng = random.Random(7)
    nano = run.nano
    first_mark = nano.counter("nmarks")
    btn, pill, middle = [], [], []
    for _ in range(rounds):
        key = rng.choice("LRE")
        at, mark = nano.ms, nano.counter("nmarks")
        run.rig.press(key, hold=40, after=rng.randint(60, 420))
        seen = run.buttons_seen(at)
        if key != "E":      # the middle button reports on release (or hold)
            btn.append(seen[0][0] - at if seen else float("inf"))
        want = 9 if key == "E" else 5      # which pill lit up
        lit = [ms for _, ms, value in nano.marks(mark) if value == want]
        (middle if key == "E" else pill).append(
            lit[0] - at if lit else float("inf"))
    run.rig.run(1500)
    run.rig.launched.clear()
    frames, starts, gaps = [], None, []
    last_end = None
    for _, ms, value in nano.marks(first_mark):
        if value == 7:
            starts = ms
            if last_end is not None and ms - last_end < 40:
                gaps.append(ms - last_end)
        elif value == 8 and starts is not None:
            frames.append(ms - starts)
            starts, last_end = None, ms
    check(f"{label}: BTN on the wire <= 1 ms", max(btn) <= 1, f"max {max(btn):.2f} ms")
    check(f"{label}: left/right pill lit <= 10 ms", max(pill) <= 10,
          f"max {max(pill):.2f} ms")
    check(f"{label}: middle pill lit <= 10 ms", max(middle) <= 10,
          f"max {max(middle):.2f} ms over {len(middle)} presses")
    check(f"{label}: icon frame <= 16 ms", bool(frames) and max(frames) <= 16,
          f"max {max(frames or [0]):.1f} ms over {len(frames)} frames")


def no_lost_presses(run, label, references, count=40):
    rng = random.Random(11)
    plan = [(rng.choice("LR"), rng.randint(130, 500)) for _ in range(count)]
    problems, latency = run.presses(plan, 90, references)
    check(f"{label}: {count} presses of 90 ms, none lost", not problems,
          "; ".join(problems) or f"worst BTN {latency:.2f} ms")


def icon_latency(run):
    """Press to new icon complete in the Nano's SRAM."""
    nano, times = run.nano, []
    for _ in range(len(NAMES)):
        at, mark = nano.ms, nano.counter("nmarks")
        run.rig.press("R", after=700)
        done = [ms for _, ms, value in nano.marks(mark) if value == 3]
        times.append(done[0] - at if done else float("inf"))
    print(f"      press to icon complete: {min(times):.0f}-{max(times):.0f} ms")


def frame_rate(run, seconds=4):
    """Complete GIF frames reaching the panel per second (the clip is 15 fps)."""
    media = run.rig.daemon.media
    frames = {media.frame(i): i for i in range(media.count)}
    last, changes = None, 0
    for _ in range(seconds * 200):
        run.rig.run(5)
        shown = frames.get(run.nano.oled_bytes())
        if shown is not None and shown != last:
            changes, last = changes + 1, shown
    return changes / seconds


def middle_button(run, config):
    rig = run.rig
    rig.press("E", after=200)
    check("middle: short press launches once", rig.launched == ["calculator"]
          or len(rig.launched) == 1, str(rig.launched))
    rig.run(1500)
    before = rig.daemon.oled_mode()
    rig.press("E", hold=900, after=300)
    check("middle: held 600 ms switches the OLED mode and launches nothing",
          rig.daemon.oled_mode() != before and len(rig.launched) == 1,
          f"{before} -> {rig.daemon.oled_mode()}")
    rig.press("E", hold=900, after=300)


def middle_during_slide(run, references):
    """A middle press abandons the icon frame in progress: nothing may be left."""
    rig, bad = run.rig, []
    for delay in range(20, 340, 7):
        rig.press("R", hold=40, after=delay)
        rig.press("E", hold=40, after=2600)
        if run.screen() != references[rig.daemon.index]:
            bad.append(delay)
    rig.launched.clear()
    check("middle pressed during the slide: screen ends up clean", not bad,
          f"wrong after {bad[:6]} ms" if bad else "")


def cut_byte(run, references, label, trials=40):
    """Lose one byte anywhere in a page change and time the recovery: from the
    loss to the new icon complete on the Nano (MARK 3), then check the screens.

    Credits say nothing here: the firmware also returns them for the junk it
    throws away. The aim is 100 ms. A loss that lands while the Nano is busy
    sliding can take a little longer, so 1 in 20 may, but none past 120 ms.
    """
    rig, nano = run.rig, run.nano
    link = rig.daemon.link
    real = link.write
    rng = random.Random(5)
    oled = None if rig.daemon.oled_mode() == "media" else nano.oled_bytes()
    times, bad = [], []
    for trial in range(trials):
        # the same page change, once to size its burst and once to damage it
        sent = len(rig.tx)
        rig.press("R", hold=40, after=80)
        length = sum(len(data) for _, data in rig.tx[sent:])
        rig.run(400)
        rig.press("L", hold=40, after=500)
        index = (rig.daemon.index + 1) % len(NAMES)
        # random places, plus the burst's first byte and its very last ones
        offset = {0: 0, 1: length - 1, 2: length - 3}.get(trial,
                                                          rng.randrange(length))
        cut, count, pinged = [], [0], []

        def lossy(data):
            here = offset - count[0]
            count[0] += len(data)
            if not cut and 0 <= here < len(data):
                # the moment that byte would have arrived (250000 baud)
                when = max(nano.ms + nano.usb_ms, nano.line_free) + here * 0.04
                cut.append((when, nano.counter("nmarks")))
                q = 0       # every write is whole frames: which one is hit?
                while q + data[q + 1] + 3 <= here:
                    q += data[q + 1] + 3
                pinged.append(data[q] == 0x80 | proto.PING)
                data = data[:here] + data[here + 1:]
            real(data)
        link.write = lossy
        rig.press("R", hold=40, after=1200)
        link.write = real
        if not cut:
            bad.append(f"byte {offset}/{length}: nothing was cut")
            continue
        at, mark = cut[0]
        nak = [t for t, line in nano.text_lines() if line == "NAK" and t >= at]
        done = [ms for _, ms, value in nano.marks(mark)
                if value == 3 and nak and ms > nak[0]]
        took = done[0] - at if done else float("inf")
        if pinged[0]:       # a damaged ping loses nothing that is on screen
            took = 0.0
        else:
            times.append(took)
        right = rig.daemon.index == index and run.screen() == references[index]
        if oled is not None:
            right = right and nano.oled_bytes() == oled
        if took > 120 or not right:
            bad.append(f"byte {offset}/{length}: {took:.0f} ms"
                       + ("" if right else ", screen wrong"))
    slow = sum(took > 100 for took in times)
    check(f"{label}: {trials} lost bytes, icon back in 100 ms (worst 120), "
          "screens right", not bad and slow <= len(times) // 20,
          "; ".join(bad[:4]) or f"{min(times):.0f}-{max(times):.0f} ms")
    print(f"      median {sorted(times)[len(times) // 2]:.0f} ms, "
          f"worst {max(times):.0f} ms, {slow}/{len(times)} over 100 ms")
    run.failures.clear()


def new_pair(paths, work):
    gaps = list(range(50, 1001, 50))
    for mode, label in (("obs", "idle"), ("obs", "recording"), ("media", "GIF on OLED")):
        run = Run(paths[mode], os.path.join(work, label.split()[0]))
        check(f"{label}: daemon and Nano agree on v4", run.rig.daemon.link.state == "v4")
        if label == "recording":
            run.rig.obs.record(3720)
            run.rig.run(600)
        references = run.references()
        sweep(run, label, references, gaps)
        no_lost_presses(run, label, references)
        timing(run, label)
        if label == "idle":
            icon_latency(run)
            cut_byte(run, references, label)
            middle_during_slide(run, references)
            middle_button(run, paths[mode])
        if label == "GIF on OLED":
            cut_byte(run, references, label)
            fps = frame_rate(run)
            check("GIF on OLED: >= 12 fps while idle", fps >= 12, f"{fps:.1f} fps")
        check(f"{label}: no NAK, stall or timeout", not run.failures,
              f"{len(run.failures)} events" if run.failures else "")
        ok, stats = clean_stats(run.nano)
        check(f"{label}: no overrun, SPI collision or bad opcode", ok,
              "" if ok else str(stats))
        print(f"      deepest stack: {0x8FF - run.nano.stack_low()} B")


def new_daemon_old_firmware(paths, work, old_hex):
    run = Run(paths["obs"], os.path.join(work, "v3fw"), hexfile=old_hex)
    check("v3 firmware: daemon falls back", run.rig.daemon.link.state == "v3")
    run.references(settle=1500)     # the old dots differ before the first round
    references = run.references(settle=1500)
    check("v3 firmware: every page is drawn", len(set(references)) == len(NAMES))
    problems, _ = run.presses([("R", 1500), ("L", 1500), ("R", 1500)], 400,
                              references, settle=2500)
    check("v3 firmware: slow presses reach the right page", not problems,
          "; ".join(problems))
    # The old firmware drops bytes if pressed during an icon; the daemon must
    # recover rather than stay wrong.
    rig = run.rig
    for gap in (400, 500, 600):
        rig.press("R", hold=300, after=gap)
    rig.run(9000)
    check("v3 firmware: screen is right again after presses mid-icon",
          run.screen() == references[rig.daemon.index],
          f"page {rig.daemon.index}, {len(run.failures)} RDY timeouts")


class _Stop(BaseException):
    pass


def old_daemon(paths, work, rev):
    """Run that revision's blocking deck.py against the new firmware."""
    folder = os.path.join(work, "old")
    os.makedirs(folder, exist_ok=True)
    for name in ("deck.py", "obs_client.py"):
        source = subprocess.run(["git", "-C", ROOT, "show", f"{rev}:{name}"],
                                capture_output=True, check=True).stdout
        with open(os.path.join(folder, name), "wb") as handle:
            handle.write(source)
    with open(os.path.join(folder, "deck.py"), encoding="utf-8") as handle:
        source = handle.read()
    if "deck_proto" in source:
        print(f"skip  old daemon: {rev} already speaks v4")
        return
    nano = Nano(HEX)
    logs, presses, state = [], [(1500, "R"), (3500, "R"), (5500, "L")], {"read": 0}
    events = sorted([(at, key, True) for at, key in presses]
                    + [(at + 90, key, False) for at, key in presses])

    def advance(ms):
        target = nano.ms + ms
        while events and events[0][0] <= target:
            at, key, down = events.pop(0)
            if at > nano.ms:
                nano.run(at - nano.ms)
            nano.button(key, down)
        if target > nano.ms:
            nano.run(target - nano.ms)
        if nano.ms > 8000:
            raise _Stop

    def waiting():
        return [b for t, b in nano.rx[state["read"]:] if t + nano.usb_ms <= nano.ms]

    class Port:
        def __init__(self, *args, **options):
            self.timeout = options.get("timeout", .05)

        def write(self, data):
            nano.send(data)
            return len(data)

        def flush(self):
            advance(max(0, nano.line_free - nano.ms) + 0.05)

        @property
        def in_waiting(self):
            return len(waiting())

        def readline(self):
            end, out = nano.ms + self.timeout * 1000, b""
            while True:
                for byte in waiting():
                    state["read"] += 1
                    out += bytes((byte,))
                    if byte == 10:
                        return out
                if nano.ms >= end:
                    return out
                advance(0.5)

        def read(self, size=1):
            data = bytes(waiting()[:size])
            state["read"] += len(data)
            return data

        def close(self):
            pass

    worker = FakeObs()
    module = types.ModuleType("old_deck")
    module.__file__ = os.path.join(folder, "deck.py")
    saved = sys.modules.pop("obs_client")
    sys.path.insert(0, folder)
    try:
        exec(compile(source, module.__file__, "exec"), module.__dict__)
    finally:
        sys.path.remove(folder)
        sys.modules["obs_client"] = saved
    module.time = types.SimpleNamespace(
        monotonic=lambda: nano.ms / 1000, sleep=lambda s: advance(s * 1000),
        strftime=lambda f: "", time=lambda: nano.ms / 1000)
    module.serial = types.SimpleNamespace(Serial=Port, SerialException=OSError)
    module.obs_client.ObsWorker = lambda *a, **k: worker
    launched = []
    module.launch = launched.append
    module.log = logs.append
    module.CONFIG_PATH = paths["obs"]
    argv, sys.argv = sys.argv, ["deck.py"]
    try:
        module.main()
    except _Stop:
        pass
    finally:
        sys.argv = argv
    buttons = [line for _, line in nano.text_lines() if line.startswith("BTN:")]
    credits = sum(b >= 0x80 for _, b in nano.rx)
    check("old daemon: presses seen, no RDY timeout, no credit bytes",
          buttons == ["BTN:R", "BTN:R", "BTN:L"] and not credits
          and not any("timeout" in str(m).lower() for m in logs),
          f"{buttons}, {credits} credit bytes")
    ok, stats = clean_stats(nano)
    check("old daemon: no overrun or SPI collision", ok, "" if ok else str(stats))
    nano.tft().save(os.path.join(work, "old-daemon.png"))


def sizes(work):
    out = os.path.join(work, "build")
    sketch = os.path.join(ROOT, "firmware", "deckd_nano", "deckd_nano.ino")
    result = subprocess.run([os.path.join(ROOT, "tools", "build-firmware.sh"),
                             sketch, out], capture_output=True, text=True)
    if result.returncode == 3:
        print("skip  sizes: no Arduino AVR core here")
        return
    numbers = {line.split(":")[0]: int(line.split(":")[1].split()[0])
               for line in result.stdout.splitlines()
               if line.startswith(("flash:", "sram"))}
    flash, sram = numbers.get("flash", 10**6), numbers.get("sram (static)", 10**6)
    check("flash <= 20 kB", flash <= 20480, f"{flash} B")
    check("static SRAM <= 1720 B", sram <= 1720, f"{sram} B")
    with open(os.path.join(out, "deckd_nano.hex"), "rb") as built, \
            open(HEX, "rb") as committed:
        check("committed hex matches the sketch", built.read() == committed.read())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--old-hex", help="v3 firmware hex")
    parser.add_argument("--old-rev", help="git revision with the v3 deck.py")
    args = parser.parse_args()
    deck.log = lambda message: None
    with tempfile.TemporaryDirectory(prefix="deckd-accept-") as work:
        paths = make_project(work)
        sizes(work)
        new_pair(paths, work)
        if args.old_hex:
            new_daemon_old_firmware(paths, work, os.path.abspath(args.old_hex))
        else:
            print("skip  new daemon + v3 firmware: pass --old-hex")
        if args.old_rev:
            old_daemon(paths, work, args.old_rev)
        else:
            print("skip  old daemon + new firmware: pass --old-rev")
    print(f"{sum(RESULTS)}/{len(RESULTS)} checks passed")
    return 0 if all(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
