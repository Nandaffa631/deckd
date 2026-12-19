#!/usr/bin/env python3
"""deckd - a tiny menu daemon for a 3-button Arduino Nano stream deck."""

import argparse
import atexit
import os
import queue
import select
import subprocess
import sys
import threading
import time

import serial
import yaml

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)
import obs_client

IS_WINDOWS = os.name == "nt"
DEFAULT_PORT = "auto" if IS_WINDOWS else "/dev/ttyUSB0"
TITLE_MAX = 12
SUBTITLE_MAX = 20
ICON_SIZE = 64
ICON_CHUNK = 64
ICON_TIMEOUT = 2.0
OLED_SECONDS = 1.0
LAUNCH_SECONDS = 1.0
RETRY_SECONDS = 2.0
BOOT_SECONDS = 2.0
POLL_SECONDS = 0.05
CONFIG_PATH = os.path.join(BASE_DIR, "config.yaml")
PID_PATH = os.path.join(BASE_DIR, "deckd.pid")
LOG_PATH = os.path.join(BASE_DIR, "deckd.log")
ICON_CACHE = {}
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
        apps.append({
            "name": str(app["name"]),
            "command": command,
            "action": action,
            "icon": str(app.get("icon") or ""),
        })
    try:
        baud = int(raw.get("baud", 250000))
    except (TypeError, ValueError):
        baud = 250000
    obs = obs_client.normalize_settings(raw.get("obs"))
    return str(raw.get("port") or DEFAULT_PORT), baud, apps, obs


def config_mtime():
    try:
        return os.stat(CONFIG_PATH).st_mtime_ns
    except OSError:
        return None


def rgb565_bytes(image):
    """Encode a Pillow image as big-endian RGB565 bytes."""
    rgb = image.convert("RGB").tobytes()
    data = bytearray()
    for pos in range(0, len(rgb), 3):
        value = ((rgb[pos] & 0xF8) << 8) | ((rgb[pos + 1] & 0xFC) << 3) | (rgb[pos + 2] >> 3)
        data.append(value >> 8)
        data.append(value & 0xFF)
    return bytes(data)


def icon_bytes(rel_path):
    """Convert a PNG to 64x64 RGB565 big-endian bytes, cached per path."""
    path = os.path.join(BASE_DIR, rel_path)
    if path in ICON_CACHE:
        return ICON_CACHE[path]
    try:
        from PIL import Image  # lazy: only needed when an icon is sent
        with Image.open(path) as source:
            image = source.convert("RGBA")
            scale = min(ICON_SIZE / image.width, ICON_SIZE / image.height)
            size = (max(1, round(image.width * scale)),
                    max(1, round(image.height * scale)))
            image = image.resize(size, Image.LANCZOS)
            canvas = Image.new("RGBA", (ICON_SIZE, ICON_SIZE), (0, 0, 0, 255))
            canvas.alpha_composite(image, ((ICON_SIZE - image.width) // 2,
                                           (ICON_SIZE - image.height) // 2))
        data = rgb565_bytes(canvas)
    except Exception as exc:
        log(f"icon {rel_path}: {exc}")
        ICON_CACHE[path] = None
        return None
    ICON_CACHE[path] = data
    return ICON_CACHE[path]


def launch(command):
    """Start detached so the app survives this daemon."""
    try:
        if IS_WINDOWS:
            flags = (getattr(subprocess, "DETACHED_PROCESS", 0)
                     | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
            subprocess.Popen(command, shell=True,
                             creationflags=flags,
                             stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        else:
            subprocess.Popen(command, shell=True, start_new_session=True,
                             stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
    except OSError as exc:
        log(f"launch failed: {exc}")


def action_subtitle(action, status):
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
        if status.get("streaming"):
            return "Streaming"
        return "Ready to stream"
    if action.startswith("obs.vcam."):
        return "CAM ON" if status.get("virtual_cam") else "CAM off"
    if action.startswith("obs.replay."):
        return "Replay buffer"
    return "OBS ready"


def main():
    parser = argparse.ArgumentParser(description="3-button stream deck daemon")
    parser.add_argument("--sim", action="store_true", help="no hardware: l/e/r on stdin")
    args = parser.parse_args()

    if not args.sim:
        if not acquire_single_instance():
            log("another deckd instance is already running")
            return
        write_pid_file()
        atexit.register(remove_pid_file)

    loaded = load_config(CONFIG_PATH)
    if loaded is None:
        port, baud, apps, obs_settings = (
            DEFAULT_PORT, 250000, [], dict(obs_client.DEFAULT_SETTINGS))
    else:
        port, baud, apps, obs_settings = loaded
    obs_worker = obs_client.ObsWorker(obs_settings)
    atexit.register(obs_worker.stop)

    index = 0
    ser = None
    pending = True
    pending_input = b""
    subtitle = None
    restore_at = 0.0
    next_retry = 0.0
    next_status = 0.0
    next_config = time.monotonic() + 1.0
    last_mtime = config_mtime()
    last_status = None
    last_sent_tft = None
    last_sent_page = None
    last_sent_icon = None  # current icon identity on device, or "" for no icon
    force_full = True
    io_lock = threading.Lock()

    def drop_serial(exc):
        nonlocal ser, next_retry, force_full, last_sent_tft, last_sent_page, last_sent_icon
        log(f"serial lost: {exc} (retrying)")
        try:
            ser.close()
        except Exception:
            pass
        ser = None
        last_sent_tft = None
        last_sent_page = None
        last_sent_icon = None
        force_full = True
        next_retry = time.monotonic() + RETRY_SECONDS

    def write_raw(data):
        ser.write(data)
        ser.flush()

    def send_line_locked(text):
        if args.sim:
            print(text, flush=True)
        else:
            write_raw((text + "\n").encode("ascii", "replace"))

    def current_page():
        if apps:
            app = apps[index]
            title = clean(app["name"], TITLE_MAX)
            if subtitle is not None:
                sub = subtitle
            elif app.get("action"):
                sub = action_subtitle(app["action"], obs_worker.status())
            else:
                sub = f"{index + 1}/{len(apps)}"
            page, total = index + 1, len(apps)
            icon = str(app.get("icon") or "")
        else:
            title, sub = "No apps", "0/0"
            page, total = 0, 0
            icon = ""
        page_line = f"PAGE:{page}|{total}"
        tft_line = f"TFT:{title}|{clean(sub, SUBTITLE_MAX)}"
        return page_line, tft_line, icon

    def press(key):
        nonlocal index, pending, subtitle, restore_at
        if not apps:
            return
        if key == "L":
            index = (index - 1) % len(apps)
            subtitle = None
            restore_at = 0.0
        elif key == "R":
            index = (index + 1) % len(apps)
            subtitle = None
            restore_at = 0.0
        elif key == "E":
            app = apps[index]
            action = app.get("action")
            if action:
                if not obs_worker.run(action):
                    subtitle = "OBS error"
                elif obs_worker.status().get("connected"):
                    subtitle = f"OBS {obs_client.action_label(action)}"
                else:
                    subtitle = "OBS offline"
            else:
                subtitle = "Launching..."
                launch(app["command"])
            restore_at = time.monotonic() + LAUNCH_SECONDS
        pending = True

    def handle_line(line):
        if line in ("BTN:L", "BTN:E", "BTN:R"):
            press(line[-1])

    def drain_input():
        """Coalesce presses that arrived during an icon transfer."""
        if args.sim:
            return
        while ser is not None and ser.in_waiting:
            raw = ser.readline()
            if raw:
                handle_line(raw.decode("ascii", "ignore").strip())

    def send_icon_locked(icon):
        if not icon:
            return False
        data = icon_bytes(icon)
        if not data:
            return False
        if args.sim:
            print(f"IMG:64 ({len(data)} bytes)", flush=True)
            return True
        write_raw(b"IMG:64\n")
        ready = False
        deadline = time.monotonic() + ICON_TIMEOUT
        while time.monotonic() < deadline:
            raw = ser.readline()
            if not raw:
                continue
            line = raw.decode("ascii", "ignore").strip()
            if line == "RDY":
                ready = True
                break
            handle_line(line)
        if not ready:
            log("icon: RDY timeout, skipped")
            drain_input()
            return False
        for start in range(0, len(data), ICON_CHUNK):
            write_raw(data[start:start + ICON_CHUNK])
        return True

    def render():
        nonlocal pending, last_sent_tft, last_sent_page, last_sent_icon, force_full
        pending = False
        with io_lock:
            page_line, tft_line, icon = current_page()
            if force_full or page_line != last_sent_page:
                send_line_locked(page_line)
                last_sent_page = page_line
            if force_full or tft_line != last_sent_tft:
                send_line_locked(tft_line)
                last_sent_tft = tft_line
            icon_ok = True
            if icon:
                if force_full or icon != last_sent_icon:
                    if send_icon_locked(icon):
                        last_sent_icon = icon
                        drain_input()
                    else:
                        # Leave last_sent_icon unchanged; keep force_full so the
                        # next render (on any future trigger) retries the icon.
                        icon_ok = False
            else:
                last_sent_icon = ""
            if icon_ok:
                force_full = False

    sim_queue = queue.Queue()
    sim_closed = False
    if args.sim and IS_WINDOWS:
        def read_sim():
            try:
                for line in sys.stdin:
                    sim_queue.put(line)
            except Exception:
                pass
            sim_queue.put(None)
        threading.Thread(target=read_sim, daemon=True).start()

    while True:
        if not args.sim and ser is None:
            if time.monotonic() < next_retry:
                time.sleep(POLL_SECONDS)
                continue
            active_port = resolve_port(port)
            if not active_port:
                log(f"no serial port found for {port!r} (retrying)")
                next_retry = time.monotonic() + RETRY_SECONDS
                continue
            try:
                ser = serial.Serial(port=active_port, baudrate=baud,
                                    timeout=POLL_SECONDS)
                log(f"opened {active_port} at {baud} baud")
            except (serial.SerialException, OSError) as exc:
                log(f"cannot open {active_port}: {exc} (retrying)")
                next_retry = time.monotonic() + RETRY_SECONDS
                continue
            time.sleep(BOOT_SECONDS)  # Nano resets when the port opens
            pending = True
            force_full = True
            last_sent_tft = None
            last_sent_page = None
            last_sent_icon = None
            next_status = 0.0
            last_status = None

        now = time.monotonic()
        if now >= next_config:
            next_config = now + 1.0
            mtime = config_mtime()
            if mtime != last_mtime:
                last_mtime = mtime
                loaded = load_config(CONFIG_PATH)
                if loaded is not None:
                    new_port, new_baud, new_apps, new_obs = loaded
                    port_changed = new_port != port or new_baud != baud
                    apps = new_apps
                    index = min(index, len(apps) - 1) if apps else 0
                    ICON_CACHE.clear()
                    obs_worker.configure(new_obs)
                    if port_changed:
                        port, baud = new_port, new_baud
                        log(f"config: using {port} at {baud} baud")
                        if ser is not None:
                            try:
                                ser.close()
                            except Exception:
                                pass
                            ser = None
                        next_retry = 0.0
                        next_status = 0.0
                        last_status = None
                    # Any config reload: force full resend (icons/bytes may have changed).
                    force_full = True
                    last_sent_tft = None
                    last_sent_page = None
                    last_sent_icon = None
                    pending = True

        now = time.monotonic()
        if restore_at and now >= restore_at:
            subtitle = None
            restore_at = 0.0
            pending = True

        while pending and (args.sim or ser is not None):
            try:
                render()
            except (serial.SerialException, OSError) as exc:
                drop_serial(exc)
                break

        if (args.sim or ser is not None) and time.monotonic() >= next_status:
            line = obs_client.status_line(obs_worker.status())
            if line != last_status:
                try:
                    with io_lock:
                        send_line_locked(line)
                    last_status = line
                except (serial.SerialException, OSError) as exc:
                    drop_serial(exc)
                    last_status = None
            next_status = time.monotonic() + OLED_SECONDS

        if args.sim:
            if IS_WINDOWS:
                while True:
                    try:
                        raw = sim_queue.get_nowait()
                    except queue.Empty:
                        break
                    if raw is None:
                        sim_closed = True
                        break
                    line = raw.strip()
                    if line.lower() in ("l", "e", "r"):
                        press(line.upper())
                # One more pass renders the last keypress before exit.
                if sim_closed and not pending:
                    log("stdin closed")
                    return
            else:
                ready, _, _ = select.select([sys.stdin], [], [], POLL_SECONDS)
                if ready:
                    chunk = os.read(sys.stdin.fileno(), 1024)  # bypass buffered stdin
                    if not chunk:
                        log("stdin closed")
                        return
                    pending_input += chunk
                    while b"\n" in pending_input:
                        raw, pending_input = pending_input.split(b"\n", 1)
                        line = raw.decode("ascii", "ignore").strip()
                        if line.lower() in ("l", "e", "r"):
                            press(line.upper())
        elif ser is not None:
            try:
                raw = ser.readline()
                if raw:
                    handle_line(raw.decode("ascii", "ignore").strip())
            except (serial.SerialException, OSError) as exc:
                drop_serial(exc)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
