"""Test doubles for time and for the USB link."""


class FakeClock:
    """Virtual time: sleeping is instant and recorded."""

    def __init__(self):
        self.t = 0.0
        self.sleeps = []

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.t += seconds


class ScriptedTransport:
    """Connects ftflash to a ScriptedDevice. A read that finds nothing uses up its timeout."""

    def __init__(self, device, clock):
        self.device = device
        self.clock = clock
        self.reopens = 0
        self.log = []                   # ("write", ep, bytes) / ("reopen",) in order, with clock times

    def write(self, endpoint, data, timeout_ms=1000):
        self.log.append(("write", endpoint, bytes(data), self.clock.now()))
        self.device.write(endpoint, data)

    def read(self, endpoint, timeout_ms):
        data = self.device.read(endpoint)
        if not data and timeout_ms > 0:
            self.clock.sleep(timeout_ms / 1000.0)
        return data

    def reopen(self):
        self.reopens += 1
        self.log.append(("reopen", self.clock.now()))

    def recover(self):
        self.recoveries = getattr(self, "recoveries", 0) + 1

    def reset_device(self):
        self.log.append(("reset", self.clock.now()))

    def close(self):
        pass
