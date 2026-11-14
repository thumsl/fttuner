"""Time source, replaceable so that rehearsals and tests do not have to wait in real time."""
import time


class Clock:
    def now(self):
        return time.monotonic()

    def sleep(self, seconds):
        if seconds > 0:
            time.sleep(seconds)


class VirtualClock:
    """Time that only moves when someone sleeps. Used by the simulator's fast mode."""

    def __init__(self):
        self._now = 0.0

    def now(self):
        return self._now

    def sleep(self, seconds):
        if seconds > 0:
            self._now += seconds
