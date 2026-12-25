"""Tiny obs-websocket v5 client used by deckd and deck_gui.

Only the Python standard library is used, so OBS control works without
installing extra packages into the project virtualenv.
"""

import base64
import json
import os
import queue
import socket
import struct
import threading
import time

DEFAULT_SETTINGS = {"host": "127.0.0.1", "port": 4455, "password": ""}
POLL_SECONDS = 1.0

# The built-in hashes: hashlib would load OpenSSL, ~4 MB the daemon does not need.
try:
    from _sha1 import sha1
    try:
        from _sha2 import sha256          # Python 3.12+
    except ImportError:
        from _sha256 import sha256
except ImportError:
    from hashlib import sha1, sha256


# action id -> (label, description, theme icon candidates, category)
ACTIONS = {
    "obs.record.toggle": (
        "Record",
        "Start or stop recording",
        ("media-record", "camera-video"),
        "Recording",
    ),
    "obs.record.start": (
        "Start recording",
        "Begin a new recording",
        ("media-record", "camera-video"),
        "Recording",
    ),
    "obs.record.stop": (
        "Stop recording",
        "Stop the current recording",
        ("media-playback-stop",),
        "Recording",
    ),
    "obs.record.pause-toggle": (
        "Pause",
        "Pause or resume recording",
        ("media-playback-pause", "media-playback-start"),
        "Recording",
    ),
    "obs.record.pause": (
        "Pause recording",
        "Pause the current recording",
        ("media-playback-pause",),
        "Recording",
    ),
    "obs.record.resume": (
        "Resume recording",
        "Resume a paused recording",
        ("media-playback-start",),
        "Recording",
    ),
    "obs.stream.toggle": (
        "Stream",
        "Start or stop streaming",
        ("camera-video", "media-record"),
        "Streaming",
    ),
    "obs.stream.start": (
        "Start streaming",
        "Go live on the configured stream",
        ("camera-video",),
        "Streaming",
    ),
    "obs.stream.stop": (
        "Stop streaming",
        "End the current stream",
        ("media-playback-stop",),
        "Streaming",
    ),
    "obs.vcam.toggle": (
        "Webcam",
        "Toggle the OBS virtual camera",
        ("camera-web", "camera-video"),
        "Camera",
    ),
    "obs.vcam.start": (
        "Virtual cam on",
        "Start the OBS virtual camera",
        ("camera-web", "camera-video"),
        "Camera",
    ),
    "obs.vcam.stop": (
        "Virtual cam off",
        "Stop the OBS virtual camera",
        ("camera-web", "media-playback-stop"),
        "Camera",
    ),
    "obs.replay.save": (
        "Replay",
        "Save the replay buffer",
        ("document-save", "media-skip-forward"),
        "Replay",
    ),
    "obs.replay.start": (
        "Replay buffer on",
        "Start the replay buffer",
        ("document-save", "media-skip-forward"),
        "Replay",
    ),
    "obs.replay.stop": (
        "Replay buffer off",
        "Stop the replay buffer",
        ("media-playback-stop", "document-save"),
        "Replay",
    ),
    "obs.scene.next": (
        "Next scene",
        "Switch to the next OBS scene",
        ("media-skip-forward", "go-next"),
        "Scene",
    ),
    "obs.scene.previous": (
        "Previous scene",
        "Switch to the previous OBS scene",
        ("media-skip-backward", "go-previous"),
        "Scene",
    ),
    "obs.studio.toggle": (
        "Studio mode",
        "Toggle OBS studio mode",
        ("video-display", "view-dual"),
        "Scene",
    ),
}

ACTION_ORDER = list(ACTIONS)

SIMPLE_REQUESTS = {
    "obs.record.toggle": "ToggleRecord",
    "obs.record.start": "StartRecord",
    "obs.record.stop": "StopRecord",
    "obs.record.pause-toggle": "ToggleRecordPause",
    "obs.record.pause": "PauseRecord",
    "obs.record.resume": "ResumeRecord",
    "obs.stream.toggle": "ToggleStream",
    "obs.stream.start": "StartStream",
    "obs.stream.stop": "StopStream",
    "obs.vcam.toggle": "ToggleVirtualCam",
    "obs.vcam.start": "StartVirtualCam",
    "obs.vcam.stop": "StopVirtualCam",
    "obs.replay.save": "SaveReplayBuffer",
    "obs.replay.start": "StartReplayBuffer",
    "obs.replay.stop": "StopReplayBuffer",
    "obs.studio.toggle": "ToggleStudioMode",
}


class ObsError(Exception):
    """Base error for the OBS connection."""


class ObsConnectionError(ObsError):
    """The WebSocket could not be opened or was closed."""


class ObsAuthError(ObsError):
    """OBS rejected the WebSocket password."""


class ObsTimeoutError(ObsError):
    """OBS did not answer in time."""


class ObsRequestError(ObsError):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


def normalize_settings(raw):
    raw = raw or {}
    try:
        port = int(raw.get("port", DEFAULT_SETTINGS["port"]))
    except (TypeError, ValueError):
        port = DEFAULT_SETTINGS["port"]
    return {
        "host": str(raw.get("host") or DEFAULT_SETTINGS["host"]),
        "port": port,
        "password": str(raw.get("password") or ""),
    }


def action_label(action):
    entry = ACTIONS.get(action)
    return entry[0] if entry else action


def action_description(action):
    entry = ACTIONS.get(action)
    return entry[1] if entry else "OBS action"


def action_icons(action):
    entry = ACTIONS.get(action)
    return entry[2] if entry else ()


def action_category(action):
    entry = ACTIONS.get(action)
    return entry[3] if entry else "OBS"


class ObsClient:
    """Synchronous obs-websocket v5 client with a minimal frame parser."""

    _GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

    def __init__(self, host="127.0.0.1", port=4455, password="", timeout=1.0):
        self.host = str(host or DEFAULT_SETTINGS["host"])
        self.port = int(port)
        self.password = str(password or "")
        self.timeout = float(timeout)
        self._sock = None
        self._buffer = bytearray()
        self._request_id = 0

    def __enter__(self):
        return self.connect()

    def __exit__(self, *_exc):
        self.close()

    def connect(self):
        self.close()
        try:
            sock = socket.create_connection(
                (self.host, self.port), timeout=self.timeout)
        except OSError as exc:
            raise ObsConnectionError(
                f"cannot reach OBS at {self.host}:{self.port}: {exc}") from exc
        sock.settimeout(self.timeout)
        self._sock = sock
        self._buffer = bytearray()
        try:
            self._handshake()
            self._identify()
        except Exception:
            self.close()
            raise
        return self

    def close(self):
        sock, self._sock = self._sock, None
        if sock is None:
            return
        try:
            self._send_frame(8, b"")
        except Exception:
            pass
        try:
            sock.close()
        except OSError:
            pass

    def request(self, request_type, request_data=None, timeout=None):
        if self._sock is None:
            self.connect()
        self._request_id += 1
        request_id = f"deckd-{self._request_id}"
        payload = {
            "op": 6,
            "d": {
                "requestType": request_type,
                "requestId": request_id,
            },
        }
        if request_data:
            payload["d"]["requestData"] = request_data
        old_timeout = self._sock.gettimeout()
        self._sock.settimeout(timeout or self.timeout)
        try:
            self._send_json(payload)
            while True:
                opcode, raw = self._read_message()
                if opcode != 1:
                    continue
                try:
                    message = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    continue
                if message.get("op") != 7:
                    continue
                data = message.get("d") or {}
                if data.get("requestId") != request_id:
                    continue
                status = data.get("requestStatus") or {}
                if not status.get("result"):
                    raise ObsRequestError(
                        status.get("comment") or f"{request_type} failed",
                        status.get("code"),
                    )
                return data.get("responseData") or {}
        except socket.timeout as exc:
            raise ObsTimeoutError(
                f"OBS did not answer {request_type} in time") from exc
        except OSError as exc:
            raise ObsConnectionError(f"OBS connection lost: {exc}") from exc
        finally:
            if self._sock is not None:
                try:
                    self._sock.settimeout(old_timeout)
                except OSError:
                    pass

    # -- handshake and frames -------------------------------------------------

    def _handshake(self):
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        request = (
            "GET / HTTP/1.1\r\n"
            f"Host: {self.host}:{self.port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "\r\n"
        )
        self._sock.sendall(request.encode("ascii"))
        raw = b""
        while b"\r\n\r\n" not in raw:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise ObsConnectionError("OBS closed during the WebSocket handshake")
            raw += chunk
            if len(raw) > 65536:
                raise ObsConnectionError("OBS sent an oversized handshake")
        head, _, rest = raw.partition(b"\r\n\r\n")
        lines = head.decode("latin-1", "replace").split("\r\n")
        parts = lines[0].split()
        if len(parts) < 2 or parts[1] != "101":
            raise ObsConnectionError(
                f"OBS WebSocket handshake failed: {lines[0]}")
        headers = {}
        for line in lines[1:]:
            if ":" in line:
                name, value = line.split(":", 1)
                headers[name.strip().lower()] = value.strip()
        expected = base64.b64encode(sha1(
            (key + self._GUID).encode("ascii")).digest()).decode("ascii")
        if headers.get("sec-websocket-accept") != expected:
            raise ObsConnectionError("OBS sent an invalid WebSocket accept key")
        self._buffer = bytearray(rest)

    def _identify(self):
        opcode, raw = self._read_message()
        if opcode != 1:
            raise ObsConnectionError("OBS did not send a Hello message")
        hello = json.loads(raw.decode("utf-8"))
        if hello.get("op") != 0:
            raise ObsConnectionError("OBS sent an unexpected greeting")
        data = hello.get("d") or {}
        identify = {"rpcVersion": 1, "eventSubscriptions": 0}
        authentication = data.get("authentication")
        if authentication:
            if not self.password:
                raise ObsAuthError(
                    "OBS requires a WebSocket password; set it in OBS settings")
            salt = str(authentication.get("salt") or "")
            challenge = str(authentication.get("challenge") or "")
            secret = base64.b64encode(sha256(
                (self.password + salt).encode("utf-8")).digest()).decode("ascii")
            response = base64.b64encode(sha256(
                (secret + challenge).encode("utf-8")).digest()).decode("ascii")
            identify["authentication"] = response
        self._send_json({"op": 1, "d": identify})
        while True:
            opcode, raw = self._read_message()
            if opcode == 8:
                raise ObsAuthError("OBS rejected the WebSocket password")
            if opcode != 1:
                continue
            message = json.loads(raw.decode("utf-8"))
            if message.get("op") == 2:
                return
            if message.get("op") == 8:
                raise ObsAuthError("OBS rejected the WebSocket password")

    def _send_json(self, payload):
        raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self._send_frame(1, raw)

    def _send_frame(self, opcode, payload):
        if self._sock is None:
            raise ObsConnectionError("OBS socket is closed")
        mask = os.urandom(4)
        header = bytearray([0x80 | (opcode & 0x0F)])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytes(byte ^ mask[index % 4]
                       for index, byte in enumerate(payload))
        self._sock.sendall(bytes(header) + masked)

    def _recv_exact(self, size):
        while len(self._buffer) < size:
            chunk = self._sock.recv(max(4096, size - len(self._buffer)))
            if not chunk:
                raise ObsConnectionError("OBS closed the connection")
            self._buffer.extend(chunk)
        data = bytes(self._buffer[:size])
        del self._buffer[:size]
        return data

    def _read_frame(self):
        header = self._recv_exact(2)
        opcode = header[0] & 0x0F
        masked = bool(header[1] & 0x80)
        length = header[1] & 0x7F
        if length == 126:
            length = struct.unpack("!H", self._recv_exact(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", self._recv_exact(8))[0]
        mask = self._recv_exact(4) if masked else None
        payload = self._recv_exact(length)
        if mask:
            payload = bytes(byte ^ mask[index % 4]
                            for index, byte in enumerate(payload))
        return bool(header[0] & 0x80), opcode, payload

    def _read_message(self):
        first_opcode = 1
        fragments = []
        while True:
            final, opcode, payload = self._read_frame()
            if opcode == 8:
                raise ObsConnectionError("OBS closed the WebSocket")
            if opcode == 9:
                self._send_frame(10, payload)
                continue
            if opcode == 10:
                continue
            if opcode == 0:
                fragments.append(payload)
            else:
                first_opcode = opcode
                fragments = [payload]
            if final:
                return first_opcode, b"".join(fragments)


class ObsWorker:
    """Background OBS status poller and action runner."""

    def __init__(self, settings=None, poll_seconds=POLL_SECONDS, on_change=None):
        """on_change() is called from the worker when the status changes, so
        nobody has to poll status()."""
        self._on_change = on_change
        self._settings = normalize_settings(settings)
        self._generation = 0
        self._settings_lock = threading.Lock()
        self._status_lock = threading.Lock()
        self._status = {
            "connected": False,
            "recording": False,
            "paused": False,
            "record_seconds": 0,
            "streaming": False,
            "stream_seconds": 0,
            "virtual_cam": False,
            "cpu": 0,
            "fps": 0,
            "dropped": 0,
            "error": "",
        }
        self._poll_seconds = max(0.25, float(poll_seconds))
        self._queue = queue.Queue()
        self._stop = threading.Event()
        self._frozen_record = None
        self._thread = threading.Thread(
            target=self._loop, name="deckd-obs", daemon=True)
        self._thread.start()

    def configure(self, settings):
        settings = normalize_settings(settings)
        with self._settings_lock:
            if settings == self._settings:
                return False
            self._settings = settings
            self._generation += 1
        with self._status_lock:
            self._status.update({
                "connected": False,
                "recording": False,
                "paused": False,
                "record_seconds": 0,
                "streaming": False,
                "stream_seconds": 0,
                "virtual_cam": False,
                "error": "",
            })
        self._frozen_record = None
        self._queue.put(None)          # wake the worker so it reconnects now
        return True

    def run(self, action):
        if action not in ACTIONS:
            return False
        self._queue.put(action)
        return True

    def status(self):
        with self._status_lock:
            return dict(self._status)

    def stop(self):
        self._stop.set()
        self._queue.put(None)
        self._thread.join(timeout=2.0)

    # -- worker ---------------------------------------------------------------

    def _set_status(self, **changes):
        with self._status_lock:
            changed = any(self._status.get(k) != v for k, v in changes.items())
            self._status.update(changes)
        if changed and self._on_change is not None:
            self._on_change()

    def _loop(self):
        backoff = 1.0
        while not self._stop.is_set():
            with self._settings_lock:
                settings = dict(self._settings)
                generation = self._generation
            client = None
            try:
                client = ObsClient(timeout=0.8, **settings).connect()
                self._set_status(connected=True, error="")
                backoff = 1.0
                self._frozen_record = None
                last_poll = 0.0
                while not self._stop.is_set():
                    with self._settings_lock:
                        if generation != self._generation:
                            break
                    # Sleep until the next poll is due or an action arrives.
                    action = None
                    try:
                        action = self._queue.get(timeout=max(
                            0.0, last_poll + self._poll_seconds - time.monotonic()))
                    except queue.Empty:
                        pass
                    if self._stop.is_set():
                        break
                    if action:
                        try:
                            self._execute(client, action)
                        except ObsError as exc:
                            self._set_status(error=str(exc))
                        last_poll = 0.0
                    now = time.monotonic()
                    if now - last_poll >= self._poll_seconds:
                        self._poll(client)
                        last_poll = now
            except ObsAuthError as exc:
                self._set_status(
                    connected=False, recording=False, paused=False,
                    record_seconds=0, streaming=False, stream_seconds=0,
                    virtual_cam=False, error=str(exc))
                backoff = 2.0
            except (ObsError, OSError) as exc:
                self._set_status(
                    connected=False, recording=False, paused=False,
                    record_seconds=0, streaming=False, stream_seconds=0,
                    virtual_cam=False, error=str(exc))
                backoff = min(5.0, backoff + 1.0)
            finally:
                if client is not None:
                    client.close()
            self._stop.wait(backoff)

    def _poll(self, client):
        record = client.request("GetRecordStatus")
        stream = client.request("GetStreamStatus")
        cam = client.request("GetVirtualCamStatus")
        paused = bool(record.get("outputPaused"))
        record_seconds = int(record.get("outputDuration") or 0) // 1000
        if paused and self._frozen_record is not None:
            record_seconds = self._frozen_record
        elif not paused:
            self._frozen_record = record_seconds
        try:
            stats = client.request("GetStats")
        except ObsRequestError:
            stats = {}
        # While streaming, "dropped" means frames the network could not take;
        # otherwise the frames the encoder had to skip.
        dropped = (stream if stream.get("outputActive") else stats).get(
            "outputSkippedFrames")
        self._set_status(
            connected=True,
            cpu=int(round(float(stats.get("cpuUsage") or 0))),
            fps=int(round(float(stats.get("activeFps") or 0))),
            dropped=int(dropped or 0),
            recording=bool(record.get("outputActive")),
            paused=paused,
            record_seconds=max(0, record_seconds),
            streaming=bool(stream.get("outputActive")),
            stream_seconds=max(0, int(stream.get("outputDuration") or 0) // 1000),
            virtual_cam=bool(cam.get("outputActive")),
            error="",
        )

    def _execute(self, client, action):
        request = SIMPLE_REQUESTS.get(action)
        if request:
            client.request(request)
        elif action in ("obs.scene.next", "obs.scene.previous"):
            data = client.request("GetSceneList")
            scenes = [str(scene.get("sceneName") or "")
                      for scene in data.get("scenes") or []]
            scenes = [scene for scene in scenes if scene]
            if not scenes:
                raise ObsRequestError("OBS has no scenes")
            current = str(data.get("currentProgramSceneName") or "")
            index = scenes.index(current) if current in scenes else -1
            step = 1 if action == "obs.scene.next" else -1
            target = scenes[(index + step) % len(scenes)]
            client.request("SetCurrentProgramScene", {"sceneName": target})
        else:
            raise ObsRequestError(f"unknown OBS action {action}")
        self._set_status(error="")


def status_line(status):
    """Compact OBS status packet for the Nano OLED."""
    status = status or {}
    return "OBS:{}|{}|{}|{}|{}|{}|{}".format(
        1 if status.get("connected") else 0,
        1 if status.get("recording") else 0,
        1 if status.get("paused") else 0,
        min(359999, max(0, int(status.get("record_seconds") or 0))),
        1 if status.get("streaming") else 0,
        min(359999, max(0, int(status.get("stream_seconds") or 0))),
        1 if status.get("virtual_cam") else 0,
    )
