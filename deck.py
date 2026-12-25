#!/usr/bin/env python3
"""deckd - a tiny menu daemon for a 3-button Arduino Nano stream deck.

One event loop waits for serial bytes, OBS changes, the asset builder and the
next timer. Nothing spins: idle, it wakes about once a second.

The daemon keeps only pyserial and PyYAML in memory. Everything that needs
Pillow or Qt is rendered by deck_assets.py in a helper process.
"""

import atexit
import collections
import json
import os
import select
import shutil
import signal
import subprocess
import sys
import threading
import time

import serial
import yaml

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)
import deck_assets
import deck_oled
import deck_proto as proto
import obs_client

IS_WINDOWS = os.name == "nt"
DEFAULT_PORT = "auto" if IS_WINDOWS else "/dev/ttyUSB0"
TITLE_MAX = 12            # v3 firmware only; v4 gets the full title as pixels
SUBTITLE_MAX = 20
LAUNCH_SECONDS = 1.0
RETRY_SECONDS = 2.0
CONFIG_SECONDS = 1.0
MESSAGE_SECONDS = 2.0
BOOT_WAIT = 2.5           # for the CAP the Nano sends after its reset
HELLO_WAIT = 0.3
HELLO_TRIES = 3
STALL_SECONDS = 0.3       # no credit for this long: resend
NAK_PAUSE = 0.02
PROBE_SECONDS = 0.01      # quiet with bytes unanswered: ping, see _probe_due
OLED_PROBE_SECONDS = 0.15 # OLED pages only: playback must never ping
PING_SECONDS = 5.0        # the Nano goes back to its waiting screen without it
ICON_TIMEOUT = 2.0        # v3 RDY
V3_RETRY_PAUSE = 0.6
OLED_BACKLOG = 64         # keep the line short so UI frames can jump in
CONFIG_PATH = os.path.join(BASE_DIR, "config.yaml")
CACHE_DIR = os.path.join(BASE_DIR, "cache")
PID_PATH = os.path.join(BASE_DIR, "deckd.pid")
LOG_PATH = os.path.join(BASE_DIR, "deckd.log")
_SINGLETON_HANDLE = None


def log(message):
    line = f"deckd: {message}"
    if sys.stderr is not None:
        try:
            print(line, file=sys.stderr, flush=True)
        except (OSError, UnicodeError):
            pass
    if IS_WINDOWS:
        try:
            with open(LOG_PATH, "a", encoding="utf-8") as handle:
                handle.write(time.strftime("%Y-%m-%d %H:%M:%S ") + line + "\n")
        except OSError:
            pass


def acquire_single_instance():
    """Keep one daemon per Windows session (no-op on POSIX)."""
    global _SINGLETON_HANDLE
    if not IS_WINDOWS:
        return True
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL,
                                          wintypes.LPCWSTR]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        handle = kernel32.CreateMutexW(None, False,
                                       "Local\\deckd_daemon_singleton")
        if not handle:
            return True
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(handle)
            return False
        _SINGLETON_HANDLE = handle
    except Exception:
        pass
    return True


def write_pid_file():
    if not IS_WINDOWS:
        return
    try:
        with open(PID_PATH, "w", encoding="ascii") as handle:
            handle.write(str(os.getpid()))
    except OSError:
        pass


def remove_pid_file():
    if not IS_WINDOWS:
        return
    try:
        with open(PID_PATH, encoding="ascii") as handle:
            pid = handle.read().strip()
        if pid == str(os.getpid()):
            os.remove(PID_PATH)
    except OSError:
        pass


def resolve_port(port):
    """Expand 'auto' (or a POSIX path on Windows) to a real serial port."""
    port = str(port or "").strip()
    if IS_WINDOWS and (not port or port.lower() in ("auto", "detect")
                       or port.startswith("/dev/")):
        port = "auto"
    if port.lower() not in ("auto", "detect"):
        return port
    try:
        from serial.tools import list_ports
        candidates = list(list_ports.comports())
    except Exception as exc:
        log(f"serial scan failed: {exc}")
        return ""
    if not candidates:
        return ""

    known_ids = {
        (0x1A86, 0x7523), (0x1A86, 0x7522), (0x1A86, 0x55D3),
        (0x1A86, 0x55D4), (0x0403, 0x6001), (0x2341, 0x0043),
        (0x2A03, 0x0043), (0x10C4, 0xEA60),
    }

    def score(info):
        text = " ".join(str(value or "") for value in (
            info.description, info.manufacturer, info.product, info.hwid,
        )).lower()
        value = 0
        if (getattr(info, "vid", None), getattr(info, "pid", None)) in known_ids:
            value += 100
        for word in ("ch340", "ch341", "arduino", "usb serial", "usb-serial",
                     "ftdi", "cp210", "nano"):
            if word in text:
                value += 20
        if getattr(info, "vid", None) is not None:
            value += 5
        return value

    scored = [(score(info), info) for info in candidates]
    scored = [(value, info) for value, info in scored if value > 0]
    if not scored:
        log("auto-detect: no matching serial device found")
        return ""
    scored.sort(key=lambda item: item[0], reverse=True)
    best = scored[0][1]
    detail = f" ({best.description})" if best.description else ""
    log(f"auto-detected serial port {best.device}{detail}")
    return best.device


def clean(text, limit):
    """Remove protocol separators/newlines, then truncate."""
    text = str(text).replace("|", "").replace("\r", "").replace("\n", "")
    return text[:limit]


def load_config(path):
    """(port, baud, apps, obs, oled) or None when the file cannot be read."""
    try:
        with open(path, encoding="utf-8") as handle:
            raw = yaml.safe_load(handle) or {}
    except (OSError, yaml.YAMLError) as exc:
        log(f"config: {exc}")
        return None
    if not isinstance(raw, dict):
        log("config: top level must be a mapping")
        return None
    apps = []
    for app in raw.get("apps") or []:
        if not isinstance(app, dict) or not app.get("name"):
            continue
        action = str(app.get("action") or "")
        command = str(app.get("command") or "")
        if action:
            if action not in obs_client.ACTIONS:
                log(f"config: unknown OBS action {action!r}, skipping")
                continue
        elif not command:
            continue
        apps.append({key: str(app.get(key) or "") for key in
                     ("name", "command", "action", "icon", "theme_icon",
                      "icon_file")})
    try:
        baud = int(raw.get("baud", proto.BAUD))
    except (TypeError, ValueError):
        baud = proto.BAUD
    return (str(raw.get("port") or DEFAULT_PORT), baud, apps,
            obs_client.normalize_settings(raw.get("obs")),
            deck_assets.oled_settings(raw.get("oled")))


def config_mtime(path):
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        return None


# ---- device toggle state ----------------------------------------------------
def state_path():
    if IS_WINDOWS:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    else:
        base = (os.environ.get("XDG_STATE_HOME")
                or os.path.expanduser("~/.local/state"))
    return os.path.join(base, "deckd", "state.json")


def read_state(path):
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_state(path, data):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".tmp", "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        os.replace(path + ".tmp", path)
    except OSError as exc:
        log(f"state: {exc}")


# ---- launching --------------------------------------------------------------
_SCOPE = None
_CHILDREN = []
_SCOPE_LOCK = threading.Lock()


def _scope_prefix():
    """systemd-run puts an app in its own scope, so that stopping or restarting
    the deckd service does not kill what was opened from the deck."""
    global _SCOPE
    with _SCOPE_LOCK:      # main() probes in a thread; a press only waits for it
        if _SCOPE is not None:
            return _SCOPE
        found = []
        tool = shutil.which("systemd-run")
        if tool:
            prefix = [tool, "--user", "--scope", "--collect", "--quiet", "--"]
            try:
                if subprocess.run(prefix + ["true"], timeout=3,
                                  stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL).returncode == 0:
                    found = prefix
            except (OSError, subprocess.SubprocessError):
                pass
        _SCOPE = found
    return _SCOPE


def reap():
    _CHILDREN[:] = [child for child in _CHILDREN if child.poll() is None]


def launch(command):
    """Start detached so the app survives this daemon."""
    quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    try:
        if IS_WINDOWS:
            flags = (getattr(subprocess, "DETACHED_PROCESS", 0)
                     | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
            child = subprocess.Popen(command, shell=True, creationflags=flags,
                                     **quiet)
        elif _scope_prefix():
            child = subprocess.Popen(_scope_prefix() + ["sh", "-c", command],
                                     start_new_session=True, **quiet)
        else:
            child = subprocess.Popen(command, shell=True,
                                     start_new_session=True, **quiet)
        reap()
        _CHILDREN.append(child)
    except OSError as exc:
        log(f"launch failed: {exc}")


# ---- link: one open port ----------------------------------------------------
class Link:
    """Protocol state for one connection: version, credits and send queues.

    v4 sends binary frames against a 192 byte credit window, UI before OLED.
    v3 (old firmware) sends ASCII lines and raw icons after RDY.
    """

    def __init__(self, write, now, state="boot"):
        self.write = write
        self.state = state                 # boot, hello, v4 or v3
        self.deadline = now + BOOT_WAIT
        self.tries = 0
        self.ui = collections.deque()      # (element, bytes)
        self.oled = collections.deque()    # (page, bytes)
        self.incoming = bytearray()
        self.in_flight = 0
        self.progress_at = self.sent_at = now
        self.paused_until = 0.0
        self.pings = 0
        self.probe_after = None             # quiet to allow before a probe
        self.probes, self.probed_at = 0, None
        self.image = None                  # v3: [data, offset, ready, at]

    # -- receiving --------------------------------------------------------
    def receive(self, data, now):
        events = []
        for byte in data:
            if byte >= 0x80:               # credit: n * 16 bytes consumed
                self.in_flight = max(0, self.in_flight - (byte & 0x7F) * 16)
                self.progress_at = now
            elif byte == 10:
                line = self.incoming.decode("ascii", "ignore").strip()
                self.incoming.clear()
                events += self._line(line, now)
            elif len(self.incoming) < 200:
                self.incoming.append(byte)
        return events

    def _line(self, line, now):
        if line.startswith("CAP:4"):
            if line.endswith("|1"):
                if self.state != "hello":
                    return []
                self.state = "v4"
                self.in_flight = 0
                self.progress_at = now
                return [("ready", None)]
            was = self.state               # it booted, or fell back to waiting
            self._hello(now, restart=True)
            return [("reset", None)] if was in ("v4", "v3") else []
        if line.startswith("BTN:"):
            return [("button", line[4:])]
        if line == "PONG" and self.sent_at == self.probed_at:
            self.probe_after = None        # the probe got through: all is well
        if line == "NAK" and self.state == "v4":
            self.recover(now)
            return [("fail", None)]
        if line == "RDY" and self.image and not self.image[2]:
            self.image[2], self.image[3] = True, now
        return []

    def _hello(self, now, restart=False):
        self.tries = 1 if restart else self.tries + 1
        self.state = "hello"
        self.deadline = now + HELLO_WAIT
        self.ui.clear()
        self.oled.clear()
        self.image = None
        self.in_flight = 0
        self.write(b"\nHELLO:4\n")         # old firmware ignores unknown lines

    # -- sending ----------------------------------------------------------
    def queue(self, element, chunks):
        self.ui.extend((element, chunk) for chunk in chunks)

    def queue_oled(self, page, chunk):
        self.drop_oled(page)
        self.oled.append((page, chunk))

    def drop_oled(self, page):
        if any(item[0] == page for item in self.oled):
            self.oled = collections.deque(i for i in self.oled if i[0] != page)

    def drop(self, element=None):
        """Forget unsent UI frames; returns the elements that lost frames."""
        lost = {name for name, _ in self.ui if element in (None, name)}
        if lost:
            self.ui = collections.deque(i for i in self.ui if i[0] not in lost)
        return lost

    def _probe_due(self):
        """When to ping behind the last bytes sent, or None.

        A lost byte near the end of what could be sent leaves the Nano waiting
        for the rest of a frame, with nothing to NAK until its own 60 ms quiet
        timer, or nothing at all if the frame header was what got lost. A ping
        completes the frame, or lands behind the debris, and draws the NAK.
        """
        if self.state != "v4" or not self.in_flight or self.probe_after is None:
            return None
        delay = PROBE_SECONDS if self.in_flight >= 32 else self.probe_after
        return max(self.sent_at, self.progress_at) + delay

    def _probe(self, now):
        # Written past the queues and the window: they may be what is stuck,
        # and the Nano's 256 byte ring has room for these few over 192.
        self.probes += 1
        if self.probes == 2:       # the second covers a lost or damaged first
            self.probe_after = None
        self.pings += 1
        frame = proto.ping_frame(self.pings)
        self.in_flight += len(frame)
        self.sent_at = self.probed_at = now
        self.write(frame)

    def recover(self, now):
        self.probe_after = None
        self.paused_until = now + NAK_PAUSE
        self.in_flight = 0
        self.progress_at = now
        self.ui.clear()
        self.oled.clear()

    def _stall_possible(self):
        # Fewer than 32 consumed bytes are never reported, so a small remainder
        # with nothing waiting behind it is normal.
        return self.state == "v4" and self.in_flight and (
            self.in_flight >= 32 or self.ui or self.oled)

    def tick(self, now):
        events = []
        if self.state == "boot" and now >= self.deadline:
            self._hello(now, restart=True)
        elif self.state == "hello" and now >= self.deadline:
            if self.tries < HELLO_TRIES:
                self._hello(now)
            else:
                self.state = "v3"
                events.append(("ready", None))
        elif self.state == "v4":
            if self._stall_possible() and now - self.progress_at > STALL_SECONDS:
                self.recover(now)
                events.append(("fail", None))
            elif self._probe_due() and now >= self._probe_due():
                self._probe(now)
            elif now - self.sent_at >= PING_SECONDS and not (self.ui or self.oled):
                self.pings += 1
                self.queue("ping", [proto.ping_frame(self.pings)])
        elif self.image:
            events += self._stream_image(now)
        return events

    def _stream_image(self, now):
        data, offset, ready, at = self.image
        if not ready:
            if now < at:
                return []
            self.image = None
            return [("rdy_timeout", None)]
        if now < at:
            return []
        self.write(data[offset:offset + 128])  # paced like the line itself
        if offset + 128 >= len(data):
            self.image = None
            return [("image_sent", None)]
        self.image = [data, offset + 128, True, now + 0.005]
        return []

    def pump(self, now):
        if now < self.paused_until:
            return
        if self.state == "v4":
            out = bytearray()
            for queue, backlog in ((self.ui, proto.WINDOW),
                                   (self.oled, OLED_BACKLOG)):
                while (queue and self.in_flight <= backlog
                       and self.in_flight + len(queue[0][1]) <= proto.WINDOW):
                    if self.in_flight < 32:    # no credit was owed until now
                        self.progress_at = now
                    element, chunk = queue.popleft()
                    self.probes = 0
                    if queue is self.oled:
                        self.probe_after = self.probe_after or OLED_PROBE_SECONDS
                    elif element != "ping":
                        self.probe_after = PROBE_SECONDS
                    out += chunk
                    self.in_flight += len(chunk)
                if self.ui:
                    break                  # never let OLED overtake the UI
            if out:
                self.sent_at = now
                self.write(bytes(out))
        elif self.state == "v3":
            while self.ui and not self.image:
                element, data = self.ui.popleft()
                if element == "image":
                    self.write(b"IMG:64\n")
                    self.image = [data, 0, False, now + ICON_TIMEOUT]
                else:
                    self.write(data)

    def next_time(self, now):
        times = []
        if self.state in ("boot", "hello"):
            times.append(self.deadline)
        elif self.state == "v4":
            times.append(self.sent_at + PING_SECONDS)
            if self._probe_due():
                times.append(self._probe_due())
            if self._stall_possible():
                times.append(self.progress_at + STALL_SECONDS + 0.001)
        elif self.image:
            times.append(self.image[3])
        # Always: recover() empties the queues, and the resend is only built
        # once the loop wakes after the pause.
        if self.paused_until > now:
            times.append(self.paused_until)
        return min(times) if times else None

    @property
    def idle(self):
        return not (self.ui or self.oled or self.image)


# ---- the daemon -------------------------------------------------------------
class Daemon:
    """What should be on the screens, and what has been sent of it.

    No I/O of its own: bytes come in through receive(), go out through the
    write callback given to connect(), and time comes from `clock`, so the
    simulator in tools/nanosim can drive it in virtual time.
    """

    def __init__(self, config_path=CONFIG_PATH, cache_dir=CACHE_DIR, obs=None,
                 clock=time.monotonic, run_app=launch, build=None,
                 state_file=None):
        self.config_path, self.cache_dir = config_path, cache_dir
        self.clock, self.run_app, self.build = clock, run_app, build
        self.state_file = state_file or state_path()
        self.link = None
        self.sent = {}                     # element -> key of what was queued
        self.sent_oled = [None] * 8
        self.index, self.direction = 0, 0
        self.override, self.restore_at = None, 0.0
        self.status_pending = None
        self.assets = {}                   # page key -> loaded cache file
        self.atlas = None
        self.media, self.media_name, self.media_wanted = None, "", ""
        self.media_start = 0.0
        self.media_logged = ""
        self.message_until = 0.0
        self.retried = False
        self.reopen = False
        loaded = load_config(config_path)
        if loaded is None:
            loaded = (DEFAULT_PORT, proto.BAUD, [],
                      dict(obs_client.DEFAULT_SETTINGS),
                      deck_assets.oled_settings(None))
        self.port, self.baud, self.apps, obs_settings, self.oled = loaded
        self.obs = obs if obs is not None else obs_client.ObsWorker(obs_settings)
        self.mtime = config_mtime(config_path)
        self.check_at = self.clock() + CONFIG_SECONDS
        self.saved = read_state(self.state_file)
        self.reload_assets()
        self.request_build()

    # -- assets -----------------------------------------------------------
    def request_build(self):
        if self.build is not None:
            self.build()

    def reload_assets(self):
        """Called when the builder finished: pick up new cache files."""
        self.assets.clear()
        self.atlas = deck_oled.Atlas.load(
            os.path.join(self.cache_dir, deck_assets.FONT_FILE))
        self.load_media()

    def load_media(self):
        base = os.path.dirname(os.path.abspath(self.config_path))
        self.media_wanted = deck_assets.media_key(self.oled, base)
        if self.media_wanted == self.media_name and self.media:
            return
        if self.media:
            self.media.close()
        self.media, self.media_name = None, ""
        if not self.media_wanted:
            return
        try:
            self.media = deck_oled.Media(
                os.path.join(self.cache_dir, self.media_wanted))
        except (OSError, ValueError):
            return
        self.media_name = self.media_wanted
        self.media_start = self.clock()

    def page_asset(self, app):
        name = deck_assets.page_key(app, self.index if self.apps else 0,
                                    len(self.apps)) + ".d4"
        if name not in self.assets:
            path = os.path.join(self.cache_dir, name)
            page = deck_assets.load_page(path)
            if page is None:
                return None
            page["key"] = (name, config_mtime(path))
            self.assets[name] = page
        return self.assets[name]

    # -- connection -------------------------------------------------------
    def connect(self, write, state="boot"):
        self.link = Link(write, self.clock(), state)
        self.forget()

    def disconnect(self):
        self.link = None
        self.forget()

    def forget(self):
        """Nothing on the device can be trusted any more."""
        self.sent.clear()
        self.sent_oled = [None] * 8

    def receive(self, data):
        if self.link:
            self.handle(self.link.receive(data, self.clock()))

    def handle(self, events):
        for kind, value in events:
            if kind == "button":
                self.press(value)
            elif kind in ("ready", "reset", "fail"):
                self.forget()
                if kind == "ready":
                    log(f"nano speaks protocol {self.link.state}")
            elif kind == "image_sent":
                self.retried = False
            elif kind == "rdy_timeout":
                log("icon: RDY timeout")
                if not self.retried:       # wait, then resend everything once
                    self.retried = True
                    self.link.paused_until = self.clock() + V3_RETRY_PAUSE
                    self.forget()

    # -- input ------------------------------------------------------------
    def press(self, key):
        if key == "H":
            self.toggle_oled()
            return
        if not self.apps:
            return
        if key in ("L", "R"):
            self.direction = -1 if key == "L" else 1
            self.index = (self.index + self.direction) % len(self.apps)
            self.override, self.restore_at = None, 0.0
            self.status_pending = None
            if self.link and self.link.state == "v4":
                for element in self.link.drop():
                    self.sent.pop(element, None)
                # The Nano wiped its icon, moved its own dot and may have cut a
                # text strip short: everything of the page is stale.
                for element in ("page", "icon", "title", "sub", "text"):
                    self.sent.pop(element, None)
        elif key == "E":
            app = self.apps[self.index]
            action = app.get("action")
            if action:
                accepted = self.obs.run(action)
                connected = bool(self.obs.status().get("connected"))
                self.override = deck_assets.event_subtitle(action, accepted,
                                                           connected)
                self.status_pending = (proto.STATUS_OK if accepted and connected
                                       else proto.STATUS_ERROR)
            else:
                self.override = deck_assets.LAUNCHING
                self.status_pending = proto.STATUS_LAUNCHING
                self.run_app(app["command"])
            self.restore_at = self.clock() + LAUNCH_SECONDS

    # -- OLED -------------------------------------------------------------
    def oled_mode(self):
        """The button choice holds until the oled: block in the config changes."""
        if (self.saved.get("oled_config") == self.oled
                and self.saved.get("oled_mode") in ("obs", "media")):
            return self.saved["oled_mode"]
        return self.oled["mode"]

    def toggle_oled(self):
        mode = "media" if self.oled_mode() == "obs" else "obs"
        if mode == "media" and not self.media:
            self.message_until = self.clock() + MESSAGE_SECONDS
            return
        self.saved = {"oled_mode": mode, "oled_config": dict(self.oled)}
        write_state(self.state_file, self.saved)
        self.media_start = self.clock()

    def oled_frame(self, now):
        """(1024 bytes or None, when it changes next or None)."""
        if now < self.message_until and self.atlas:
            return (deck_oled.message(self.atlas, "Choose an image", "in deckd"),
                    self.message_until)
        if self.oled_mode() == "media":
            if self.media:
                index, wait = self.media.at(now - self.media_start)
                return (self.media.frame(index),
                        None if wait is None else now + max(0.001, wait))
            missing = self.oled["file"] or "(no file)"
            if missing != self.media_logged:
                self.media_logged = missing
                log(f"oled media not ready: {missing}; showing OBS stats")
        if not self.atlas:
            return None, None
        status = self.obs.status()
        live = status.get("connected") and (
            (status.get("recording") and not status.get("paused"))
            or status.get("streaming"))
        blink = not live or int(now * 2) % 2 == 0
        return (deck_oled.dashboard(self.atlas, status, blink),
                (int(now * 2) + 1) / 2 if live else None)

    # -- output -----------------------------------------------------------
    def put(self, element, key, chunks, forget=()):
        if self.sent.get(element) == key:
            return False
        self.link.drop(element)
        self.link.queue(element, chunks() if callable(chunks) else chunks)
        self.sent[element] = key
        for other in forget:
            self.sent.pop(other, None)
        return True

    def view(self):
        """(app, page number, total, wire subtitle) of the current page."""
        total = len(self.apps)
        if not total:
            return deck_assets.NO_APPS, 0, 0, "0/0"
        app = self.apps[self.index]
        if self.override is not None:
            raw = self.override
        elif app.get("action"):
            raw = deck_assets.status_subtitle(app["action"], self.obs.status())
        else:
            raw = f"{self.index + 1}/{total}"
        return app, self.index + 1, total, raw

    def sync_v4(self):
        app, page, total, raw = self.view()
        asset = self.page_asset(app)
        accent = asset["accent"] if asset else proto.DEFAULT_ACCENT
        if self.put("page", (page, total, accent),
                    [proto.page_frame(page, total, self.direction, accent)]):
            self.direction = 0
        if asset:
            stamp = asset["key"]
            self.put("icon", stamp, lambda: proto.iter_frames(asset["icon"]),
                     forget=("text",))
            self.put("title", stamp, lambda: proto.iter_frames(asset["title"]),
                     forget=("text",))
        sub = asset["sub"].get(raw) if asset else None
        if sub is not None:
            self.put("sub", (asset["key"], raw), lambda: proto.iter_frames(sub),
                     forget=("text",))
        else:                              # not rendered (yet): the 5x7 font
            line = (f"TFT:{clean(app['name'], TITLE_MAX)}|"
                    f"{clean(deck_assets.display_subtitle(raw), SUBTITLE_MAX)}\n")
            self.put("text", line, [line.encode("ascii", "replace")],
                     forget=("title", "sub"))
        if self.status_pending is not None:
            self.link.queue("status", [proto.status_frame(self.status_pending)])
            self.status_pending = None
        if self.link.oled:
            return None                    # send what is queued first
        frame, when = self.oled_frame(self.clock())
        if frame is None:
            self.send_obs_line()
            return when
        self.sent.pop("obs", None)
        for number in range(8):
            data = frame[number * 128:number * 128 + 128]
            if data != self.sent_oled[number]:
                self.sent_oled[number] = data
                self.link.queue_oled(number, proto.oled_page_frame(number, data))
        return when

    def send_obs_line(self):
        line = obs_client.status_line(self.obs.status())
        self.put("obs", line, [(line + "\n").encode("ascii")])

    def sync_v3(self):
        app, page, total, raw = self.view()
        self.put("page", (page, total), [f"PAGE:{page}|{total}\n".encode()])
        line = (f"TFT:{clean(app['name'], TITLE_MAX)}|"
                f"{clean(raw, SUBTITLE_MAX)}\n")
        # v3 firmware clears the icon on every TFT: line, so it follows each.
        self.put("tft", line, [line.encode("ascii", "replace")],
                 forget=("icon",))
        asset = self.page_asset(app)
        if asset and self.apps and "tft" in self.sent:
            self.put("icon", asset["key"], [asset["raw565"]])
            self.link.ui = collections.deque(
                ("image" if name == "icon" else name, data)
                for name, data in self.link.ui)
        self.send_obs_line()
        self.status_pending = None
        self.direction = 0

    def tick(self):
        """Run timers, bring the device up to date; returns the next deadline."""
        now = self.clock()
        times = []
        if now >= self.check_at:
            self.check_config()
            self.check_at = now + CONFIG_SECONDS
        times.append(self.check_at)
        if self.restore_at and now >= self.restore_at:
            if self.override == deck_assets.LAUNCHING:
                self.status_pending = proto.STATUS_OK
            self.override, self.restore_at = None, 0.0
        if self.restore_at:
            times.append(self.restore_at)
        link = self.link
        if link:
            self.handle(link.tick(now))
            if now >= link.paused_until:
                if link.state == "v4":
                    when = self.sync_v4()
                    if when:
                        times.append(when)
                elif link.state == "v3" and not link.image:
                    self.sync_v3()
            link.pump(now)
            when = link.next_time(now)
            if when:
                times.append(when)
        return min(times)

    def check_config(self):
        reap()
        mtime = config_mtime(self.config_path)
        if mtime != self.mtime:
            self.mtime = mtime
            loaded = load_config(self.config_path)
            if loaded is not None:
                port, baud, apps, obs_settings, oled = loaded
                if (port, baud) != (self.port, self.baud):
                    self.port, self.baud, self.reopen = port, baud, True
                    log(f"config: using {port} at {baud} baud")
                self.apps, self.oled = apps, oled
                self.index = min(self.index, len(apps) - 1) if apps else 0
                self.saved = read_state(self.state_file)
                self.obs.configure(obs_settings)
                self.assets.clear()
                self.forget()
                self.load_media()
                self.request_build()
            return
        base = os.path.dirname(os.path.abspath(self.config_path))
        if deck_assets.media_key(self.oled, base) != self.media_wanted:
            self.load_media()              # the image file itself changed
            self.request_build()


# ---- the loop ---------------------------------------------------------------
class Waiter:
    """Sleep until serial data, a wake() from another thread, or a timeout.

    POSIX selects on the descriptors. Windows cannot select a serial port, so a
    reader thread fills a queue there.
    """

    def __init__(self):
        self.port = None
        if IS_WINDOWS:
            self.event = threading.Event()
            self.inbox = collections.deque()
        else:
            self.read_end, self.write_end = os.pipe()
            os.set_blocking(self.read_end, False)
            os.set_blocking(self.write_end, False)

    def wake(self):
        if IS_WINDOWS:
            self.event.set()
            return
        try:
            os.write(self.write_end, b"\0")
        except OSError:
            pass                           # already full: it will wake

    def attach(self, port):
        self.port = port
        if IS_WINDOWS and port is not None:
            self.inbox.clear()
            threading.Thread(target=self._read, args=(port,), daemon=True).start()

    def _read(self, port):
        try:
            while self.port is port:
                data = port.read(1)        # blocks up to port.timeout
                if data:
                    self.inbox.append(data + port.read(port.in_waiting))
                    self.event.set()
        except Exception as exc:
            if self.port is port:
                self.inbox.append(exc)
                self.event.set()

    def wait(self, timeout, extra=()):
        """Returns (serial bytes, extra descriptors that are readable)."""
        timeout = max(0.0, timeout)
        if IS_WINDOWS:
            self.event.wait(timeout)
            self.event.clear()
            data = bytearray()
            while self.inbox:
                item = self.inbox.popleft()
                if isinstance(item, Exception):
                    raise OSError(str(item))
                data += item
            return bytes(data), []
        fds = [self.read_end, *extra]
        if self.port is not None:
            fds.append(self.port.fileno())
        ready = select.select(fds, [], [], timeout)[0]
        data = b""
        if self.read_end in ready:
            try:
                os.read(self.read_end, 4096)
            except BlockingIOError:
                pass
        if self.port is not None and self.port.fileno() in ready:
            data = self.port.read(self.port.in_waiting or 1)
            if not data:
                raise OSError("device disconnected")
        return data, [fd for fd in extra if fd in ready]


class Builder:
    """Runs deck_assets.py in its own process and wakes the loop when done."""

    def __init__(self, config_path, cache_dir, wake):
        self.command = [sys.executable, os.path.join(BASE_DIR, "deck_assets.py"),
                        "build", "--config", config_path, "--cache", cache_dir]
        self.wake = wake
        self.process = None
        self.again = False

    def __call__(self):
        if self.process is not None:
            self.again = True
            return
        options = {}
        if IS_WINDOWS:
            options["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            process = subprocess.Popen(self.command, stdout=subprocess.DEVNULL,
                                       **options)
        except OSError as exc:
            log(f"assets: {exc}")
            return
        self.process = process
        threading.Thread(target=lambda: (process.wait(), self.wake()),
                         daemon=True).start()

    def finished(self):
        if self.process is None or self.process.poll() is None:
            return False
        if self.process.returncode:
            log(f"assets: builder exited with {self.process.returncode}; "
                "is Pillow/PyQt5 installed?")
        self.process = None
        if self.again:
            self.again = False
            self()
        return True

    def wait(self):
        while self.process is not None:
            self.process.wait()
            self.finished()


class SimPort:
    """--sim: print what an old (v3) Nano would be sent."""

    def __init__(self):
        self.pending = 0                   # raw icon bytes still expected
        self.size = 0
        self.replies = b""

    def write(self, data):
        if self.pending:
            self.pending -= len(data)
            self.size += len(data)
            if self.pending <= 0:
                print(f"IMG:64 ({self.size} bytes)", flush=True)
        elif data == b"IMG:64\n":
            self.pending, self.size = 8192, 0
            self.replies += b"RDY\n"
        elif data.strip():
            sys.stdout.write(data.decode("ascii", "replace"))
            sys.stdout.flush()


def run_sim(daemon, waiter):
    port = SimPort()
    daemon.connect(port.write, state="v3")
    lines = collections.deque()
    closed = threading.Event()
    if IS_WINDOWS:
        def read():
            try:
                for text in sys.stdin:
                    lines.append(text)
                    waiter.wake()
            finally:
                closed.set()
                waiter.wake()
        threading.Thread(target=read, daemon=True).start()
    pending, ended = b"", False
    stdin = [] if IS_WINDOWS else [sys.stdin.fileno()]
    while True:
        deadline = daemon.tick()
        if port.replies:
            data, port.replies = port.replies, b""
            daemon.receive(data)
            continue
        if lines and daemon.link.idle:     # one key, then show its effect
            key = lines.popleft().strip().upper()
            if key in ("L", "E", "R", "H"):
                daemon.press(key)
            continue
        if ended and not lines and daemon.link.idle:
            log("stdin closed")
            return
        _, ready = waiter.wait(deadline - time.monotonic(),
                               [] if ended else stdin)
        if ready:
            chunk = os.read(stdin[0], 1024)   # bypass buffered stdin
            ended = not chunk
            pending += chunk
            *whole, pending = pending.split(b"\n")
            lines.extend(w.decode("ascii", "ignore") for w in whole)
        ended = ended or closed.is_set()


def run_serial(daemon, waiter, builder, stop):
    port = None
    next_retry = 0.0

    def drop(reason):
        nonlocal port, next_retry
        if port is not None:
            waiter.attach(None)
            try:
                port.close()
            except Exception:
                pass
            port = None
        daemon.disconnect()
        if reason:
            log(f"serial lost: {reason} (retrying)")
        next_retry = time.monotonic() + RETRY_SECONDS

    while not stop.is_set():
        if daemon.reopen:
            daemon.reopen = False
            drop("")
            next_retry = 0.0
        if port is None and time.monotonic() >= next_retry:
            name = resolve_port(daemon.port)
            next_retry = time.monotonic() + RETRY_SECONDS
            if not name:
                log(f"no serial port found for {daemon.port!r} (retrying)")
            else:
                try:
                    port = serial.Serial(port=name, baudrate=daemon.baud,
                                         timeout=0.5 if IS_WINDOWS else 0,
                                         write_timeout=1)
                    log(f"opened {name} at {daemon.baud} baud")
                    waiter.attach(port)
                    daemon.connect(port.write)
                except (serial.SerialException, OSError) as exc:
                    log(f"cannot open {name}: {exc} (retrying)")
        try:
            if builder.finished():
                daemon.reload_assets()
            deadline = daemon.tick()
            if port is None:
                deadline = min(deadline, next_retry)
            data, _ = waiter.wait(deadline - time.monotonic())
            if data:
                daemon.receive(data)
        except (serial.SerialException, OSError) as exc:
            drop(exc)

    if port is not None:                   # let the Nano show "waiting" at once
        try:
            if daemon.link and daemon.link.state == "v4":
                port.write(b"\nBYE\n")
                port.flush()
            port.close()
        except (serial.SerialException, OSError):
            pass


def main():
    if any(a in ("-h", "--help") for a in sys.argv[1:]):
        print("usage: deck.py [--sim]\n  --sim  no hardware: l/e/r/h on stdin")
        return
    sim = "--sim" in sys.argv[1:]
    if not sim:
        if not acquire_single_instance():
            log("another deckd instance is already running")
            return
        write_pid_file()
        atexit.register(remove_pid_file)

    waiter = Waiter()
    stop = threading.Event()

    def quit_now(*_):
        stop.set()
        waiter.wake()
    if not sim:
        signal.signal(signal.SIGTERM, quit_now)

    loaded = load_config(CONFIG_PATH)
    obs = obs_client.ObsWorker(loaded[3] if loaded else None,
                               on_change=waiter.wake)
    atexit.register(obs.stop)
    builder = Builder(CONFIG_PATH, CACHE_DIR, waiter.wake)
    if not IS_WINDOWS:     # so the first press does not pay for the probe
        threading.Thread(target=_scope_prefix, daemon=True).start()
    daemon = Daemon(obs=obs, build=builder)
    if sim:
        builder.wait()                     # deterministic output
        daemon.reload_assets()
        run_sim(daemon, waiter)
    else:
        run_serial(daemon, waiter, builder, stop)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
