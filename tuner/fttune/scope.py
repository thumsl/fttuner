"""The ECU's built-in oscilloscope: two of its inputs, sampled by the ECU itself and sent as they are.

FT Manager has this as a diagnostic screen. How it is asked for and what comes back is read from FuelTech's
code (FTManager_USB: Device.SetOsciloscopeMode, Device.ExtractOsciloscopeData, Model.Osciloscope.OsciloscopeData,
and the screen itself for what it asks):

  * command 273 with (on or off, samples a second, two words FT Manager always leaves at 0) switches the mode
    on and off, and the ECU acknowledges each;
  * while it is on the ECU sends no packets but blocks, all of one size: a first one (mark A000, number 0, a
    time stamp, the block size, how many blocks, the sample rate, a map of channels, then samples), further
    ones (mark A001, their number, a time stamp, samples) and one (mark A002) that ends the scan;
  * a sample is two 16-bit numbers, one for each channel, which FT Manager shows as (n / 16380 * 5 - 2.5) * 10
    (of an FT450: 14 bits of n, over 1023).

ASSUMPTIONS, none of them from the code: that the first channel is the crank trigger input and the second the
cam sync input (FT Manager asks for no channels, so the ECU chooses); that what FT Manager shows is volts at
the sensor; that the samples of one scan follow each other at the sample rate. What the time stamps count is
not known, so nothing here goes by them. None of this had been tried on a real ECU when it was written.
"""
import threading
import struct

from . import _paths                                                # noqa: F401  (makes ftflash importable)
from .i18n import later, tr
from ftflash import packet                                          # noqa: E402
from ftflash.bootmap import ECU                                     # noqa: E402

COMMAND = 273
RATES = (1000, 2500, 5000, 10000, 25000, 50000, 100000, 250000, 500000)      # what FT Manager's screen offers
FIRST, MORE, LAST = 0xA000, 0xA001, 0xA002
CHANNELS = ("crank trigger input", "cam sync input")                # see ASSUMPTIONS above


def request(on, rate=0):
    """The packet that switches the oscilloscope on, at ``rate`` samples a second, or off."""
    payload = (1 if on else 0).to_bytes(2, "big") + (int(rate) if on else 0).to_bytes(4, "big") + bytes(8)
    return packet.build(ECU, COMMAND, payload)


class Scan:
    """One run of samples as the ECU sent it."""

    def __init__(self, stamp, size, blocks, rate, channels):
        self.stamp, self.size, self.blocks, self.rate, self.channels = stamp, size, blocks, rate, channels
        self.parts = []                 # the samples of each block, as bytes
        self.next = 0                   # the number the next block has to carry

    def add(self, data):
        self.parts.append(bytes(data))
        self.next += 1

    def volts(self, fourteen_bits=False):
        """([the first channel], [the second]) as FT Manager shows the samples."""
        if fourteen_bits:               # an FT450
            scale = lambda n: ((n & 0x3FFF) / 1023.0 * 5.0 - 2.5) * 10.0
        else:
            scale = lambda n: (n / 16380.0 * 5.0 - 2.5) * 10.0
        first, second = [], []
        for part in self.parts:         # block by block, as FT Manager does: what is not a whole sample is left
            pairs = len(part) // 4
            numbers = struct.unpack(">%dH" % (pairs * 2), part[:pairs * 4])
            first += [scale(n) for n in numbers[0::2]]
            second += [scale(n) for n in numbers[1::2]]
        return first, second


class Reader:
    """Takes what the ECU sends while its oscilloscope is on and makes scans of it, the way FT Manager does:
    a block that does not follow from the one before ends the scan in hand, unfinished, and whatever is not a
    block is stepped over."""

    def __init__(self):
        self.scans = []                 # the finished ones
        self.received = 0               # bytes taken in
        self.skipped = 0                # of them, bytes that belonged to no block
        self.start = b""                # the first bytes that came, for whoever has to make sense of a stream that is not this
        self._buffer = bytearray()
        self._scan = None

    def feed(self, data):
        if len(self.start) < 64:
            self.start += bytes(data[:64 - len(self.start)])
        self.received += len(data)
        buffer = self._buffer
        buffer += data
        at = 0
        while len(buffer) - at >= 8:
            mark, number = int.from_bytes(buffer[at:at + 2], "big"), int.from_bytes(buffer[at + 2:at + 4], "big")
            if self._scan is None:
                if mark != FIRST or number != 0:
                    found = buffer.find(b"\xa0\x00\x00\x00", at + 1)
                    step = (len(buffer) - 3 if found < 0 else found) - at
                    if step <= 0:
                        break
                    at, self.skipped = at + step, self.skipped + step
                    continue
                if len(buffer) - at < 28:
                    break
                word = lambda offset: int.from_bytes(buffer[at + offset:at + offset + 4], "big")
                size = word(8)
                if not 28 < size <= 0x10000:
                    at, self.skipped = at + 1, self.skipped + 1
                    continue
                if len(buffer) - at < size + 4:
                    break
                following = int.from_bytes(buffer[at + size:at + size + 2], "big"), buffer[at + size + 2:at + size + 4]
                if following[0] not in (MORE, LAST) or following[1] != b"\x00\x01":
                    at, self.skipped = at + 1, self.skipped + 1
                    continue
                self._scan = Scan(word(4), size, word(12), word(16), (word(20) << 32) | word(24))
                self._scan.add(buffer[at + 28:at + size])
                at += size
            elif mark in (MORE, LAST) and number == self._scan.next:
                size = self._scan.size
                if len(buffer) - at < size:
                    break
                if mark == MORE:
                    self._scan.add(buffer[at + 8:at + size])
                else:
                    self.scans.append(self._scan)
                    self._scan = None
                at += size
            else:
                self._scan = None       # something else came in between: the scan in hand is no good
        del buffer[:at]

    @property
    def unfinished(self):
        """Whether a scan was begun and not ended when the stream stopped."""
        return self._scan is not None


class Samples:
    """The samples of a capture, taken from the scans as they come, so that what there is of a capture can be
    looked at while it is still being taken.

    Scans that follow each other without a break are read as one run of samples. ASSUMPTION: a scan's time stamp
    counts samples; where it is one scan's stamp plus its samples that begins the next, there is no break.
    """

    def __init__(self, rate, seconds, fourteen_bits=False, points=1500):
        self.rate, self.fourteen_bits = rate, fourteen_bits
        self.whole = [[], []]           # every sample of each channel, one run after another
        self.begins = []                # where in them each run begins
        self.scans = []                 # what each scan said of itself
        self._next = None               # the time stamp of a scan that follows the last one without a break
        self._step = max(1, -(-int(rate * seconds) // points))      # samples in one place of the picture drawn meanwhile
        self._low, self._high, self._thinned = [[], []], [[], []], 0
        self._lock = threading.Lock()

    def take(self, scans):
        """``scans`` is all a Reader has finished so far; those not taken yet are."""
        with self._lock:
            for scan in scans[len(self.scans):]:
                first, second = scan.volts(self.fourteen_bits)
                if self._next is None or scan.stamp != self._next:
                    self.begins.append(len(self.whole[0]))
                    self._next = scan.stamp
                self._next = (self._next + len(first)) & 0xFFFFFFFF
                self.whole[0] += first
                self.whole[1] += second
                self.scans.append({"samples": len(first), "stamp": scan.stamp, "block_bytes": scan.size, "blocks": scan.blocks,
                                   "rate_the_unit_gives": scan.rate, "channel_map": scan.channels})
            step, total = self._step, len(self.whole[0])
            while self._thinned + step <= total:
                for channel in (0, 1):
                    part = self.whole[channel][self._thinned:self._thinned + step]
                    self._low[channel].append(min(part))
                    self._high[channel].append(max(part))
                self._thinned += step

    def runs(self, channel):
        """The samples of one channel as its runs: [[volts, ...], ...]."""
        ends = self.begins[1:] + [len(self.whole[channel])]
        return [self.whole[channel][begin:end] for begin, end in zip(self.begins, ends)]

    def so_far(self):
        """What came so far, thinned for drawing the way Session.scope_seen gives a stretch of a capture."""
        with self._lock:
            total, step = len(self.whole[0]), self._step
            window = {"start_ms": 0.0, "length_ms": round(total * 1000.0 / self.rate, 3),
                      "step_ms": round(step * 1000.0 / self.rate, 4), "channels": []}
            for channel, name in enumerate(CHANNELS):
                low, high = list(self._low[channel]), list(self._high[channel])
                rest = self.whole[channel][self._thinned:]
                if rest:
                    low.append(min(rest))
                    high.append(max(rest))
                window["channels"].append({"channel": name, "low": [round(v, 2) for v in low], "high": [round(v, 2) for v in high]}
                                          if step > 1 else {"channel": name, "values": [round(v, 2) for v in low]})
            return {"samples": total, "seconds": round(total / float(self.rate), 4), "window": window}


# ---- what there is in the samples ----------------------------------------------------------------------------

def _spread(values):
    ordered = sorted(values)
    return {"lowest": round(ordered[0], 2), "median": round(ordered[len(ordered) // 2], 2), "highest": round(ordered[-1], 2)}


def teeth(volts, rate):
    """The teeth of a toothed wheel in one unbroken run of samples: [{at: sample, peak, trough, period: samples to
    the next tooth or None}]. A tooth is counted wherever the signal rises through its own mean, having been
    below it by a little (3 % of its range, at least 0.1): little enough that a weak tooth still counts."""
    if len(volts) < 8:
        return []
    low, high = min(volts), max(volts)
    middle, give = sum(volts) / len(volts), max(0.1, 0.03 * (high - low))
    found, armed, begun = [], False, None
    peak = trough = None
    for at, value in enumerate(volts):
        if begun is not None:
            peak, trough = max(peak, value), min(trough, value)
        if value < middle - give:
            armed = True
        elif armed and value > middle + give:
            armed = False
            if begun is not None:
                found.append({"at": begun, "peak": peak, "trough": trough, "period": at - begun})
            begun, peak, trough = at, value, value
    if begun is not None:
        found.append({"at": begun, "peak": peak, "trough": trough, "period": None})
    return found


def describe(runs, rate):
    """What one channel shows, given its samples as unbroken runs (one for each scan): its range, and, if a
    toothed wheel shows in it, the teeth: how many, how far apart, how tall, where the wheel's gap comes by and
    how many teeth lie between two gaps. Times are in milliseconds, counted through the runs as if they followed
    each other. What it says in words is kept for later: a capture is looked at again in other requests."""
    count = sum(len(run) for run in runs)
    if not count:
        return {"samples": 0}
    low, high = min(min(run) for run in runs if run), max(max(run) for run in runs if run)
    found = {"samples": count, "lowest": round(low, 2), "highest": round(high, 2),
             "mean": round(sum(sum(run) for run in runs) / count, 2)}
    if high - low < 0.3:
        found["signal"] = later(lambda: tr("flat: nothing moves in it"))
        return found
    ms = 1000.0 / rate
    seen, between, turns, offset = [], [], [], 0
    for run in runs:
        here = teeth(run, rate)
        periods = [tooth["period"] for tooth in here if tooth["period"]]
        gaps = []
        for i, tooth in enumerate(here):
            near = sorted(periods[max(0, i - 4):i] + periods[i + 1:i + 5])
            usual = near[len(near) // 2] if near else None
            tooth["gap"] = bool(usual and tooth["period"] and tooth["period"] > 1.7 * usual)
            tooth["ms"] = round((offset + tooth["at"]) * ms, 3)
            if tooth["gap"]:
                gaps.append(i)
        for first, second in zip(gaps, gaps[1:]):
            between.append(second - first)
            took = (here[second]["at"] - here[first]["at"]) / float(rate)
            turns.append({"at_ms": here[first]["ms"], "teeth": second - first, "rpm": round(60.0 / took) if took else None})
        seen += here
        offset += len(run)
    found["teeth"] = len(seen)
    if len(seen) < 3:
        found["signal"] = later(lambda: tr("it moves, but fewer than three teeth were made out"))
        return found
    usual = [tooth for tooth in seen if tooth["period"] and not tooth["gap"]]
    if usual:
        found["tooth_period_ms"] = {name: round(value * ms, 3) for name, value in _spread([t["period"] for t in usual]).items()}
        found["tooth_peak"] = _spread([tooth["peak"] for tooth in usual])
        found["tooth_trough"] = _spread([tooth["trough"] for tooth in usual])
        weakest = sorted(usual, key=lambda tooth: tooth["peak"] - tooth["trough"])[:5]
        found["weakest_teeth"] = [{"at_ms": tooth["ms"], "peak": round(tooth["peak"], 2), "trough": round(tooth["trough"], 2)}
                                  for tooth in weakest]
    found["gaps"] = sum(1 for tooth in seen if tooth["gap"])
    found["teeth_between_gaps"] = between[:60]
    found["turns"] = turns[:60]
    return found


def envelope(values, points):
    """``values`` thinned to at most ``points`` places for drawing, without losing a peak: (the lowest of each
    stretch, the highest of each, how many samples a stretch is)."""
    step = max(1, -(-len(values) // max(1, int(points))))
    if step == 1:
        return list(values), list(values), 1
    lows = [min(values[i:i + step]) for i in range(0, len(values), step)]
    highs = [max(values[i:i + step]) for i in range(0, len(values), step)]
    return lows, highs, step
