"""Wire the real daemon (deck.Daemon) to the simulated Nano, in virtual time."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path[:0] = [ROOT, HERE]

import deck          # noqa: E402
import deck_assets   # noqa: E402
import obs_client    # noqa: E402
from nanosim import Nano  # noqa: E402

HEX = os.path.join(ROOT, "firmware", "deckd_nano.hex")


class FakeObs:
    on_change = None

    def __init__(self):
        self.data = {"connected": True, "recording": False, "paused": False,
                     "record_seconds": 0, "streaming": False, "stream_seconds": 0,
                     "virtual_cam": False, "replay_buffer": False, "cpu": 3,
                     "fps": 60, "dropped": 0, "error": ""}
        self.actions = []
        self.record_since = None
        self.clock = lambda: 0.0

    def status(self):
        data = dict(self.data)
        if self.record_since is not None:
            data["recording"] = True
            data["record_seconds"] = int(self.clock() - self.record_since)
        return data

    def run(self, action):
        self.actions.append(action)
        return True

    def record(self, seconds_ago=0.0):
        """Start "recording", as if it began some seconds ago."""
        self.record_since = self.clock() - seconds_ago
        self.on_change()

    def configure(self, settings):
        return False

    def stop(self):
        pass


class Rig:
    def __init__(self, config, cache, hexfile=HEX, state=None, module=deck,
                 obs=None, build_cache=True, connect=True):
        self.nano = Nano(hexfile)
        self.obs = obs or FakeObs()
        self.obs.clock = self.clock
        self.obs.on_change = self.wake
        self.launched = []
        if build_cache:
            deck_assets.build(config, cache)
        self.daemon = module.Daemon(
            config_path=config, cache_dir=cache, obs=self.obs, clock=self.clock,
            run_app=self.launched.append, build=None,
            state_file=state or os.path.join(cache, "state.json"))
        self.read = 0               # bytes of nano.rx already delivered
        self.next = 0.0
        self.tx = []                # (ms, bytes) written by the daemon
        if connect:
            self.nano.run(20)
            self.daemon.connect(self.write)

    def wake(self):
        self.next = 0.0

    def clock(self):
        return self.nano.ms / 1000

    def write(self, data):
        self.tx.append((self.nano.ms, bytes(data)))
        self.nano.send(data)

    def run(self, ms, step=0.5):
        nano = self.nano
        end = nano.ms + ms
        while nano.ms < end:
            nano.run(step)
            data = bytearray()
            while (self.read < len(nano.rx)
                   and nano.rx[self.read][0] + nano.usb_ms <= nano.ms):
                data.append(nano.rx[self.read][1])
                self.read += 1
            if data:
                self.daemon.receive(bytes(data))
            if data or self.clock() >= self.next:
                self.next = self.daemon.tick()

    def press(self, key, hold=60, after=0):
        self.nano.button(key, True)
        self.run(hold)
        self.nano.button(key, False)
        if after:
            self.run(after)
