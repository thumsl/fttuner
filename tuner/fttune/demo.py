"""A stand-in for the ECU, so that everything can be tried without one.

It speaks the same protocol over the same link interface as the real unit, holds the tables
of a map file, and "runs an engine": a made-up driving cycle whose live values are consistent
with those tables (injection time and ignition advance are looked up in them), so the live
view has something believable to show.

It is not FuelTech's firmware. What it sends unasked and how often is a guess; see the
flasher's docs/UPDATE-SEQUENCE.md, section 8, for what is and is not known about that.

It also takes writes, so that sending a tune can be rehearsed. ASSUMPTION, all of it: the real
firmware's side of a write has never been seen. This ECU answers the way FT Manager's code
(Device.WriteRamAndFlash, StartWriteAdjust) expects to be answered: one byte 6 for "done", 21 and
an error number for "refused" (3: no such parameter). It keeps what it is sent, per map slot, and
gives the same bytes back when asked; a real ECU may tidy up, limit or refuse what this one keeps.

It has a log memory too, holding a few drives of an engine of its own (demolog.py says what is assumed there).

Its real-time packet says what its inputs and outputs do (pins.py), laid out as FT Manager reads it, and it takes
the test of an output. ASSUMPTION, all of what it does with one: no real ECU's answer to a test has been seen.
"""
import collections
import hashlib
import math
import os
import re
import threading
import time

from . import autotune, catalog, layout, mapfile, pins, scope, tables, tidy
from .link import (ACK, BROADCAST, BROADCAST_CONFIG, ENABLE_BROADCAST, END_WRITE, EP_IN, ERROR_PARAMETER_NOT_FOUND,
                   NACK, READ_HASH, READ_MEMORY, READ_RAM, REALTIME, SEND_RAM, SEND_RAM_EEPROM, START_WRITE, STATUS)
from .unit import ACTIVE_SLOT, HASH_SIZE, SLOT_NAMES, encode_name
from . import demolog
from ftflash import model, packet                                   # noqa: E402
from ftflash.bootmap import ECU                                     # noqa: E402
from ftflash.transport import Transport, TransportError             # noqa: E402

# what it holds when it is given no map: fttune's own tune, its tables worked out for a made-up engine (a naturally
# aspirated six-cylinder, map format 182)
TUNE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "demo.ftm")
BROADCAST_HZ, REALTIME_HZ = 25.0, 4.0
REALTIME_LAYOUT = 14


def _frame(command, payload):
    """A packet as the ECU sends it (reply bit set)."""
    raw = bytearray(packet.build(ECU, command, payload))
    raw[3] |= 0x80
    body = bytes(raw[1:-2])
    crc = packet.crc_kermit(body)
    return bytes([packet.SYNC]) + body + bytes([crc & 0xFF, crc >> 8])


class Engine:
    """A driving cycle on a loop: idle, a pull through the revs, lifting off, a cruise.

    Its mixture follows its fuel table: every cell of the tune's table is somewhat wrong for this made-up engine
    (``need``, the fuel it would want above the dead time, between about 0.86 and 1.16 times what the tune has), so
    that lambda is off its target where the table is and comes to it where the table is put right. The lambda read
    lags behind the engine as a sensor's does, and the ECU's closed loop corrects it as FuelTech's is set to.
    """

    #         seconds, throttle %, what the revs head for
    CYCLE = [(6.0, 0.0, 900), (1.5, 18.0, 2600), (2.0, 4.0, 1500), (7.0, 100.0, 7600), (2.5, 0.0, 2800),
             (9.0, 24.0, 3400), (5.0, 55.0, 5200), (3.0, 0.0, 1200)]
    # each lap differs, and every third is the same: the part-load steps are driven with this much of their throttle
    # and head for this many rpm more, so that the engine wanders over more cells of its tables
    LAPS = ((0.6, -300.0), (1.0, 0.0), (1.5, 300.0))

    def __init__(self, tune, closed_loop=None):
        self.fuel = self._first(tune, (42, 44))
        self.spark = self._first(tune, (46, 47))
        self.boosted = bool(self.fuel and self.fuel.kind.column_channel == catalog.MAP and self.fuel.columns[-1] > 0.3)
        self.top_boost = self.fuel.columns[-1] if self.boosted else 0.0
        self.redline = (self.fuel.rows[-1] if self.fuel else 7500.0)
        self.rpm, self.tps, self.map, self.temp = 900.0, 0.0, -0.62, 74.0
        self.stopped = False                # True: the ignition is on and the engine is not running
        dead = tune.setting(autotune.DEAD_TIME)
        try:
            self.dead = float(dead)
        except (TypeError, ValueError):
            self.dead = 0.0
        self.need = None
        if self.fuel is not None:
            rows, columns = len(self.fuel.rows), len(self.fuel.columns)
            wrong = lambda r, c: self._wrong(r / max(1, rows - 1), c / max(1, columns - 1))
            self.need = tables.Table(None, self.fuel.rows, self.fuel.columns,
                                     [[(self.fuel.cells[r][c] - self.dead) * wrong(r, c) for c in range(columns)]
                                      for r in range(rows)])
        by_map = self.fuel is None or self.fuel.kind.column_channel == catalog.MAP
        target = tune.table(autotune.TARGETS[42] if by_map else autotune.TARGETS[44])
        self.targets = target if target is not None and not target.empty else None
        self.closed_loop = (tune.setting(autotune.CLOSED_LOOP) == "true") if closed_loop is None else bool(closed_loop)
        self.correction = 0.0               # the closed loop's, per cent
        self.lambda_target = 1.0            # what the ECU aims for right now
        self._exhaust = collections.deque()     # (when it reaches the sensor, lambda at the engine)
        self._arrived = self._sensed = 1.0

    @staticmethod
    def _wrong(x, y):
        """How wrong the tune is for this engine at a place on the table (0 to 1 along each axis): a smooth field
        between 0.86 and 1.16, the same at every start."""
        return 1.01 + 0.15 * math.sin(2.1 * x + 3.0 * y + 0.5) * math.cos(1.7 * x - 1.2 * y)

    @staticmethod
    def _first(tune, parameters):
        for parameter in parameters:
            table = tune.table(parameter)
            if table is not None and not table.empty:
                return table
        return None

    def _step_of(self, t):
        """(throttle %, the revs it heads for) of the driving cycle at time ``t``."""
        lap_length = sum(seconds for seconds, _, _ in self.CYCLE)
        share, more = self.LAPS[int(t // lap_length) % len(self.LAPS)]
        phase = t % lap_length
        for seconds, throttle, heading in self.CYCLE:
            if phase < seconds:
                break
            phase -= seconds
        if 0 < throttle < 100:
            throttle, heading = throttle * share, heading + more
        return throttle, heading

    def at(self, t, dt):
        """Advance to time ``t`` and return {channel number: value in its unit}."""
        throttle, heading = self._step_of(t)
        heading = min(heading, self.redline * 0.97)
        self.tps += (throttle - self.tps) * min(1.0, dt * 9.0)
        gain = 0.55 + 1.6 * self.tps / 100.0 if heading > self.rpm else 1.3
        self.rpm += (heading - self.rpm) * min(1.0, dt * gain)
        self.rpm += 14.0 * math.sin(t * 9.0) * (1.0 if self.rpm < 1400 else 0.3)
        load = self.tps / 100.0
        wide_open = -0.03 + self.top_boost * min(1.0, max(0.0, (self.rpm - 2400.0) / 2600.0)) * (load ** 2)
        target = -0.68 + load ** 0.6 * (wide_open + 0.68) if load > 0.02 else -0.66 - 0.08 * (self.rpm > 2000)
        self.map += (target - self.map) * min(1.0, dt * 7.0)
        self.temp += (88.0 - self.temp) * min(1.0, dt * 0.02)
        column = self.map if self.fuel is None or self.fuel.kind.column_channel == catalog.MAP else self.tps
        table = self.fuel.at(self.rpm, column) if self.fuel else 2.0 + 6.0 * load
        column = self.map if self.spark is None or self.spark.kind.column_channel == catalog.MAP else self.tps
        advance = self.spark.at(self.rpm, column) if self.spark else 28.0 - 14.0 * load
        column = self.map if self.fuel is None or self.fuel.kind.column_channel == catalog.MAP else self.tps
        if self.targets is not None:
            self.lambda_target = self.targets.at(self.rpm, column)
        else:
            self.lambda_target = 0.80 if self.map > 0.2 else 0.88 if load > 0.8 else 1.0
        overrun = self.tps < 1.0 and self.rpm > 1800
        looping = self.closed_loop and not overrun and self.rpm > 1500 and not self.stopped
        if not looping:
            self.correction = 0.0
        injection = 0.0 if overrun else self.dead + (table - self.dead) * (1.0 + self.correction / 100.0)
        if overrun:
            burnt = 1.45                                    # fuel cut on the overrun
        elif self.need is None or table - self.dead <= 0:
            burnt = 2.0
        else:
            burnt = self.lambda_target * self.need.at(self.rpm, column) / \
                ((table - self.dead) * (1.0 + self.correction / 100.0))
        burnt = max(0.5, min(2.0, burnt))
        # the exhaust reaches the sensor the quicker the more gas flows; the sensor follows with a lag of its own
        travel = max(0.08, min(1.2, 0.08 + 0.11 / max(0.01, self.rpm / 1000.0 * (self.map + 1.0))))
        self._exhaust.append((t + travel, burnt))
        while self._exhaust and self._exhaust[0][0] <= t:
            self._arrived = self._exhaust.popleft()[1]
        self._sensed += (self._arrived - self._sensed) * min(1.0, dt / 0.08)
        lam = self._sensed + 0.012 * math.sin(t * 5.3) + 0.006 * math.sin(t * 17.1)
        if looping:
            self.correction += (lam / self.lambda_target - 1.0) * 100.0 * dt * 1.2
            self.correction = max(-15.0, min(15.0, self.correction))
        if self.stopped:
            return {catalog.RPM: 0.0, catalog.MAP: 0.0, catalog.TPS: 0.0, 226: 0.0, 8: 12.4, 2: 24.0, 3: self.temp,
                    5: 3.0, 231: 1.0, 151: 0.0, 152: 0.0, 9: 1.0, 10: 1.0, 100: 0.0, 125: 3.0}
        return {
            catalog.RPM: self.rpm, catalog.MAP: self.map, catalog.TPS: self.tps, 226: self.rpm,
            230: (throttle - self.tps) * 0.6, 8: 13.9 + 0.08 * math.sin(t * 0.7), 2: 31.0 + 4.0 * load,
            3: self.temp, 4: 1.2 + 3.2 * min(1.0, self.rpm / 4000.0), 5: 3.0 + max(0.0, self.map),
            25: injection, 26: injection if self.boosted else 0.0,
            98: min(100.0, injection * self.rpm / 1200.0), 99: 0.0, 55: advance, 54: 3.0,
            231: lam, 151: self.lambda_target if looping else 0.0, 152: self.correction if looping else 0.0,
            9: lam, 10: lam + 0.01,
            100: 32.0 if self.rpm < 1100 else 12.0, 125: 3.0, 128: self.rpm * 0.021, 129: self.rpm * 0.0212,
        }


def _nearest_known(compat):
    """The map format nearest to ``compat`` that fttune has a checked layout of (the next above, else the next below);
    None where it has none."""
    names = os.listdir(layout.DATA) if os.path.isdir(layout.DATA) else []
    have = sorted(int(match.group(1)) for match in (re.match(r"layout_(\d+)\.json$", name) for name in names) if match)
    for candidate in [n for n in have if n > compat] + [n for n in reversed(have) if n < compat]:
        if layout.known(candidate):
            return candidate
    return None


def tune_for(tune):
    """The tune a simulated ECU is to hold for a tune file (a MapFile). A tune of a map format fttune has a checked
    layout of is held as it is. One of another format is held as FT Manager would send it to an ECU of the nearest
    format fttune has one of: read as FT Manager's loader reads it and converted as before a write (tidy.py). The
    simulated ECU is then of that format, and has settings to read, not only tables. Where there is no such format, or
    fttune's rules do not cover the tune, the tune is held as it is (tables only)."""
    if layout.known(tune.compat):
        return tune
    target = _nearest_known(tune.compat)
    if target is None:
        return tune
    try:
        current = tidy.on_load(tune)
        aimed = current.copy()
        aimed._root.find("Versao_COMPAT").text = str(target)
        ecu = DemoUnit(mapfile.MapFile(tune.path, root=aimed._root))      # what such an ECU says about itself
        sent = tidy.before_write(current, bytes(ecu._status()))[0]
    except (tidy.NotCovered, layout.Unknown, ValueError, AttributeError):
        return tune
    return mapfile.MapFile(tune.path, root=sent._root)


class DemoUnit(Transport):
    """The link interface of an ECU that holds one map and runs the engine above."""

    def __init__(self, tune, active_slot=0, clock=time.monotonic, sleep=time.sleep):
        self.tune, self.active_slot = tune, active_slot
        self.tune_slot = active_slot                # the slot the tune is in; the other slots start empty
        self._clock, self._sleep = clock, sleep
        self.channels = catalog.channels(tune.compat)
        self.engine = Engine(tune)
        self.requests = []                          # (command, payload) of everything it was asked
        self._lock = threading.Lock()
        self._incoming = bytearray()
        self._outgoing = bytearray()
        self._broadcast = None                      # (ident, [channel numbers]) once asked for
        self._broadcast_enabled = True
        self._started = self._last_broadcast = self._last_realtime = self._last_step = clock()
        self.serial = "550DEMO00000SIM00"
        self.silent = False                         # True: as if switched off; it neither answers nor sends
        self.failing_writes = False                 # True: as with a bad cable; what is sent to it gets lost
        # what was written to it: (map slot, parameter) -> bytes. The names of the slots are kept with the slot in use.
        self.memory = {(active_slot, SLOT_NAMES[i]): encode_name(tune.name if i == active_slot else "")
                       for i in range(len(SLOT_NAMES))}
        # what was written to its working memory alone: read in place of what it keeps, gone when the ignition is cycled
        self.working = {}
        self.whole = False                          # whether it holds its blocks of settings too (load)
        self.unknown = set()                        # parameters this "firmware" does not have: writes of them are refused
        self.refuse = {}                            # parameter -> error number to refuse a write of it with
        self.deaf_after = None                      # after this many more writes it stops answering (a pulled cable)
        self.keeps = {}                             # parameter -> what it keeps in place of what it is sent
        # parameter -> the bytes it keeps after those of FT Manager's converter: a real FT550 on firmware 5.31 keeps
        # four more of 296 and ten more of 856 than the converter of its map format writes. Set before load().
        self.tails = {}
        self.makes = {}                             # parameter -> function: what it makes of the bytes it is sent
        # parameter -> (block, position): a setting's own parameter that is another name for those bytes of a block
        # of settings, so that writing either changes both
        self.same = {}
        # its oscilloscope (see scope.py). ASSUMPTION, all of it: block size, how much a scan holds, and that it
        # answers nothing but the request to stop while the mode is on.
        self._scope = None                          # while it runs: {"rate", "since", "sent": samples so far}
        self.scope_refused = None                   # an error number: it turns the oscilloscope down with it
        self.scope_sticks = False                   # True: it never confirms leaving the mode
        # its log memory (demolog.py, where what is assumed of it is said), made the first time it is read
        self.log_memory = None
        self.memory_delay_s = 0.02                  # ASSUMPTION: how long it takes to answer for a piece of it
        self.memory_refused = None                  # an error number: it refuses every read of a memory with it
        self.memory_deaf_after = None               # after this many more pieces it answers nothing (a pulled cable)
        self.memory_stale_once = False              # True: the next piece is answered with the address of another
        self._last_piece = None
        # the hashes of its parameters (command 528), as a real FT550 on firmware 5.31 answers for them: the SHA-224 of
        # what a slot keeps. These switch that off: an error number to refuse every such request with (2: a firmware
        # that does not know the command), no answer at all, and the next answer sent after another, earlier one.
        self.hash_refused = None
        self.hash_silent = False
        self.hash_stale_once = False
        self._last_hashes = None
        self._due = []                              # answers that go out a little later: (when, the bytes)
        # its inputs and outputs (pins.py). ASSUMPTION, all of it: that it takes the test of an output only with its
        # engine stopped and the ignition on (FT Manager never asks otherwise), answers "busy" if not, switches the
        # output's pin on for the time asked, and says so in its real-time packet: the pin's bit, and the flag FT
        # Manager calls TestMode_Running.
        self.usb_power = False                      # True: as if powered from USB alone, the ignition off
        self.tested = {}                            # output number -> until when it is on
        self.test_refused = None                    # an error number: it turns every test down with it
        self.test_deaf = False                      # True: it answers no test at all
        self.faults = set()                         # the outputs whose driver reports a fault
        self._assigned = None                       # what the tune gives its inputs and outputs to: made when first asked
        self._values = {}                           # its engine's latest values, by channel number

    def note(self, text):
        """What FuelTech's code, when it is the one talking to this ECU in a test, wants remembered: nothing."""

    def _engine_runs_on(self):
        """Give the engine the fuel table as this ECU holds it for the map in use: what was written to its working
        memory, else what it keeps, else the tune's own. (Called with the lock held.)"""
        fuel = self.engine.fuel
        if fuel is None:
            return
        key = (self.active_slot, fuel.kind.parameter)
        data = self.working.get(key, self.memory.get(key))
        if data is None:
            table = self.tune.table(fuel.kind.parameter) if self.active_slot == self.tune_slot else None
        else:
            try:
                table = tables.decode(fuel.kind, data)
            except ValueError:
                table = None
        if table is not None and not table.empty:
            self.engine.fuel = table

    def restart(self):
        """As after the ignition was switched off and on: it no longer knows which live values were asked for."""
        with self._lock:
            self._broadcast = None
            self._outgoing = bytearray()
            self._due = []
            self.working = {}       # ASSUMPTION: what was only in working memory is lost; the unit starts from its flash
            self.tested = {}
            self._engine_runs_on()

    # ---- requests --------------------------------------------------------------------------------

    def write(self, endpoint, data, timeout_ms=1000):
        with self._lock:
            if self.failing_writes:
                raise TransportError("USB write to endpoint 0x01 failed (simulated)")
            if self.silent:
                return
            self._incoming += data
            for request in packet.extract(self._incoming):
                self.requests.append((request.command, request.payload))
                answer = self._answer(request)
                if answer is not None:
                    self._outgoing += _frame(request.command, answer)

    def load(self, held):
        """Hold these bytes for the parameters of the tune's slot ({parameter: bytes}): the whole tune as FuelTech's
        own code lays it out, blocks of settings included. Without this the simulated ECU holds only tables, and
        those as fttune encodes them."""
        with self._lock:
            for parameter, data in held.items():
                self.memory[(self.tune_slot, parameter)] = bytes(data) + self.tails.get(parameter, b"")
            self.whole = True
            self._engine_runs_on()

    def _made(self, parameter, data):
        data = self.keeps.get(parameter, bytes(data))
        return self.makes[parameter](data) if parameter in self.makes else data

    def _status(self):
        tune = self.tune
        version = tune.firmware_version
        two = lambda value: int(value).to_bytes(2, "big")
        return (two(tune.compat) + two(version) * 3 + two(198) * 2 + two(tune.product_id or 550) + two(1) +
                two(3) * 2 + self.serial.encode("ascii") + two(0) + two(1) + bytes(8) + bytes([0]) + two(version) * 2 +
                two(0) + two(version))

    SCOPE_BLOCK, SCOPE_BLOCKS = 1024, 8               # bytes in a block, and blocks of samples in a scan

    def _scope_volts(self, sample, rate):
        """What its two inputs read at one sample: a 60-2 wheel on an inductive sensor, which gives more the faster
        it turns, and a cam sensor that gives one square pulse every second turn."""
        if self.engine.stopped:
            return 0.0, 0.0
        turns = self.engine.rpm / 60.0 * sample / rate
        tooth = turns * 60.0 % 60.0
        crank = 0.0 if tooth >= 58.0 else min(24.0, 0.004 * self.engine.rpm) * math.sin(2.0 * math.pi * tooth)
        return crank, (5.0 if turns / 2.0 % 1.0 < 0.04 else 0.0)

    def _scope_scan(self):
        """The next scan of the oscilloscope as the bytes it sends."""
        state, size = self._scope, self.SCOPE_BLOCK
        rate, out = state["rate"], bytearray()
        number = lambda volts: max(0, min(0xFFFF, int(round((volts / 10.0 + 2.5) / 5.0 * 16380.0))))
        for block in range(self.SCOPE_BLOCKS):
            head = 28 if block == 0 else 8
            stamp = (state["sent"] & 0xFFFFFFFF).to_bytes(4, "big")
            if block == 0:
                out += (scope.FIRST.to_bytes(2, "big") + bytes(2) + stamp + size.to_bytes(4, "big") +
                        self.SCOPE_BLOCKS.to_bytes(4, "big") + rate.to_bytes(4, "big") + bytes(8))
            else:
                out += scope.MORE.to_bytes(2, "big") + block.to_bytes(2, "big") + stamp
            for _ in range((size - head) // 4):
                crank, cam = self._scope_volts(state["sent"], rate)
                out += number(crank).to_bytes(2, "big") + number(cam).to_bytes(2, "big")
                state["sent"] += 1
        return bytes(out + scope.LAST.to_bytes(2, "big") + self.SCOPE_BLOCKS.to_bytes(2, "big") + bytes(size - 4))

    def _answer(self, request):
        command, payload = request.command, request.payload
        if command == scope.COMMAND and len(payload) == 14:
            if payload[:2] == b"\x00\x00":
                if self.scope_sticks:
                    return None
                self._scope = None
                self._last_broadcast = self._last_realtime = self._clock()
                return bytes([ACK])
            if self.scope_refused is not None:
                return bytes([NACK, self.scope_refused])
            self._scope = {"rate": int.from_bytes(payload[2:6], "big"), "since": self._clock(), "sent": 0}
            return bytes([ACK])
        if self._scope is not None:
            return None
        if command == READ_MEMORY and len(payload) == 7:
            return self._memory(payload)
        if command == STATUS:
            return self._status()
        slot = (request.flags >> 3) & 0x0F
        if command == READ_RAM and len(payload) == 2:
            parameter = int.from_bytes(payload, "big")
            if parameter in SLOT_NAMES:
                # ASSUMPTION: the names are kept with the slot in use, as FT Manager reads them (through that slot);
                # asked through another slot, the ECU has no such parameter. They stay in one place when another map is
                # selected. What a real ECU answers through another slot is not known.
                if slot != self.active_slot:
                    return bytes([NACK, ERROR_PARAMETER_NOT_FOUND])
                slot = next((s for s, p in self.memory if p == parameter), slot)
            if parameter in self.same and (slot, parameter) in self.memory:
                block, at = self.same[parameter]
                whole = self.working.get((slot, block), self.memory.get((slot, block), b""))
                return bytes([ACK]) + payload + whole[at:at + len(self.memory[(slot, parameter)])]
            if (slot, parameter) in self.working:
                return bytes([ACK]) + payload + self.working[(slot, parameter)]
            if (slot, parameter) in self.memory:
                return bytes([ACK]) + payload + self.memory[(slot, parameter)]
            # ASSUMPTION: a unit keeps its map slots apart, and of a slot nothing was written to it says
            # "no such parameter". What a real unit answers for a slot that was never used is not known.
            table = self.tune.table(parameter) if slot == self.tune_slot else None
            if table is None or table.empty:
                return bytes([NACK, ERROR_PARAMETER_NOT_FOUND])
            return bytes([ACK]) + payload + tables.encode(table)
        if command == READ_HASH and payload and len(payload) % (2 + HASH_SIZE) == 0:
            return self._hashes(slot, payload)
        if command == START_WRITE and len(payload) == 2:
            return bytes([ACK])
        if command == END_WRITE:
            return None                                 # FT Manager does not wait for an answer to this
        if command == SEND_RAM and len(payload) == 8 and payload[:4] == pins.TEST_PARAMETER.to_bytes(2, "big") + bytes(2):
            if self.test_deaf:                          # the test of an output (Device.ManualOutTest)
                return None
            if self.test_refused is not None:
                return bytes([NACK, self.test_refused])
            if not self.engine.stopped or self.usb_power:
                return bytes([NACK, 7])
            number = int.from_bytes(payload[4:6], "big")
            if 400 <= (self.tune.product_id or 550) < 500 and number > 6:
                number += 2                             # an FT450 counts its outputs without two it does not have
            self.tested[number] = self._clock() + int.from_bytes(payload[6:8], "big") / 1000.0
            return bytes([ACK])
        # ASSUMPTION: a write to working memory alone (FT Manager's Device.WriteRam) is answered like a write to
        # flash, is what a read gives from then on, and is not kept through a restart. None of this is known of a real unit.
        if command in (SEND_RAM, SEND_RAM_EEPROM) and len(payload) >= 4 and payload[2:4] == b"\xff\xff":
            parameter = int.from_bytes(payload[:2], "big")
            if self.deaf_after is not None:
                if self.deaf_after <= 0:
                    self.silent = True
                    return None
                self.deaf_after -= 1
            if parameter in self.unknown:
                return bytes([NACK, ERROR_PARAMETER_NOT_FOUND])
            if parameter in self.refuse:
                return bytes([NACK, self.refuse[parameter]])
            if parameter in SLOT_NAMES:
                slot = next((s for s, p in self.memory if p == parameter), slot)
            data = self._made(parameter, payload[4:])
            if parameter in self.tails:
                # ASSUMPTION: a write shorter than what it keeps of such a block leaves the rest as it was. What a real
                # ECU does with the rest is not known; FT Manager writes these blocks short every time.
                kept = self.working.get((slot, parameter), self.memory.get((slot, parameter), b""))
                data = data + (kept[len(data):] if kept else self.tails[parameter])
            if parameter in self.same:                  # written under its other name: it is the block that changes
                parameter, at = self.same[parameter]
                whole = bytearray(self.working.get((slot, parameter), self.memory.get((slot, parameter), b"")))
                whole[at:at + len(data)] = data
                data = bytes(whole)
            if command == SEND_RAM:
                self.working[(slot, parameter)] = data
            else:
                self.working.pop((slot, parameter), None)
                self.memory[(slot, parameter)] = data
                if parameter == ACTIVE_SLOT and len(payload) >= 6:
                    self.active_slot = int.from_bytes(payload[4:6], "big")
            if slot == self.active_slot or parameter == ACTIVE_SLOT:
                self._engine_runs_on()          # the engine runs on what the map in use holds now
            return bytes([ACK])
        if command == BROADCAST_CONFIG and len(payload) > 2:
            wanted = [number for number in range((len(payload) - 2) * 8) if payload[2 + number // 8] >> (number % 8) & 1]
            self._broadcast = (int.from_bytes(payload[:2], "big"), wanted)
            return None                             # the broadcast itself is the answer
        if command == ENABLE_BROADCAST and len(payload) == 2:
            self._broadcast_enabled = payload != b"\x00\x00"
            return bytes([ACK])
        return bytes([NACK, 2])                     # command not found

    def _kept(self, slot, parameter):
        """What it keeps for one parameter of one map slot, as a read gives it but for what is only in working
        memory; None where it keeps nothing. (Called with the lock held.)"""
        if parameter in self.same and (slot, parameter) in self.memory:
            block, at = self.same[parameter]
            return self.memory.get((slot, block), b"")[at:at + len(self.memory[(slot, parameter)])]
        if (slot, parameter) in self.memory:
            return self.memory[(slot, parameter)]
        table = self.tune.table(parameter) if slot == self.tune_slot else None
        return None if table is None or table.empty else tables.encode(table)

    def _hashes(self, slot, payload):
        """The answer to a request for hashes (Device.ReadRamHash): an acknowledgement, the first parameter asked, then
        28 bytes for each parameter in the order asked. As a real FT550 on firmware 5.31 answered in the slots not in
        use: the SHA-224 of what the slot keeps, the bytes it keeps beyond FT Manager's converter included (``tails``).
        What is only in working memory is not in it. ASSUMPTION: in the slot in use a real one gave other hashes for
        three parameters, likely of the tune as stored where a read gives the working copy; this one hashes what it
        keeps there too. ASSUMPTION, nothing measured: for a parameter this "firmware" does not have (``unknown``) it
        gives 28 zero bytes, which FT Manager counts as "the same" and so does not write (as it would skip a write
        refused with "no such parameter"); for a parameter a slot keeps nothing of (a slot never written to) it gives
        the hash of no bytes, which no sending's bytes have, so a sending writes it."""
        count = len(payload) // (2 + HASH_SIZE)
        asked = [int.from_bytes(payload[2 * i:2 * i + 2], "big") for i in range(count)]
        if self.hash_silent:
            return None
        if self.hash_refused is not None:
            return bytes([NACK, self.hash_refused])
        found = b""
        for parameter in asked:
            kept = self._kept(slot, parameter)
            found += bytes(HASH_SIZE) if parameter in self.unknown else hashlib.sha224(kept or b"").digest()
        answer = bytes([ACK]) + payload[:2] + found
        if self.hash_stale_once:                    # as a late answer to an earlier request would come before it
            self.hash_stale_once = False
            stale = self._last_hashes
            if stale is None or stale[1:3] == answer[1:3]:
                stale = bytes([ACK]) + (asked[0] ^ 0x8000).to_bytes(2, "big") + bytes(HASH_SIZE * count)
            self._outgoing += _frame(READ_HASH, stale)
        self._last_hashes = answer
        return answer

    def _memory(self, payload):
        """A piece of one of its memories (Device.ReadMemoryPacket): of its log memory only. ASSUMPTION: what it
        answers for another memory (invalid memory) and past the end of this one (address not found)."""
        kind, address, size = payload[0], int.from_bytes(payload[1:5], "big"), int.from_bytes(payload[5:7], "big")
        if self.memory_deaf_after is not None:
            if self.memory_deaf_after <= 0:
                self.silent = True
                return None
            self.memory_deaf_after -= 1
        if self.memory_refused is not None:
            return bytes([NACK, self.memory_refused])
        if kind != demolog.DATALOGGER:
            return bytes([NACK, 6])
        if not size or address + size > model.StatusInfo.parse(self._status()).datalogger_size():
            return bytes([NACK, 4])
        if self.log_memory is None:
            self.log_memory = demolog.Memory(Engine(self.tune), self.tune.compat, self.tune_slot)    # an engine of its own
        told = address
        if self.memory_stale_once:                  # as a late answer to an earlier piece would come
            self.memory_stale_once = False
            told = self._last_piece if self._last_piece not in (None, address) else address + size
        self._last_piece = address
        answer = bytes([ACK, kind]) + told.to_bytes(4, "big") + self.log_memory.read(address, size)
        if self.memory_delay_s:
            self._due.append((self._clock() + self.memory_delay_s, _frame(READ_MEMORY, answer)))
            return None
        return answer

    # ---- what it sends on its own ------------------------------------------------------------------

    def _pins(self):
        """What the tune gives its inputs and outputs to: ({input number: channel number}, {output number: function
        number}), read from its settings as FuelTech's tune names them."""
        if self._assigned is None:
            by_key = {channel.key: number for number, channel in self.channels.items()}
            inputs, outputs = {}, {}
            for number in range(1, pins.INPUTS + 1):
                place = "IOSensors/Config_In_%d" % number
                measure = by_key.get(self.tune.setting(place + "/MeasureType"))
                if measure is not None and self.tune.setting(place + "/ChConfig/ChMode") not in (None, "Disabled"):
                    inputs[number] = measure
            for number in range(1, len(pins.OUTPUTS) + 1):
                function = pins.function_number(self.tune.setting("IOSensors/Config_%s/OutputFunction" % pins.pin(number)[0]))
                if function:
                    outputs[number] = function
            self._assigned = (inputs, outputs)
        return self._assigned

    def _input_volts(self, measure):
        """What an input reads, made up: half a volt to four and a half over the channel's range, as its engine's
        value for the channel lies in it; the middle where the engine gives none."""
        channel, value = self.channels.get(measure), self._values.get(measure)
        low, high = (channel.minimum, channel.maximum) if channel is not None else (None, None)
        if value is None or low is None or high is None or high <= low:
            return 2.5
        return 0.5 + 4.0 * max(0.0, min(1.0, (value - low) / (high - low)))

    def _realtime_packet(self):
        body = bytearray(600)
        body[0:2] = REALTIME_LAYOUT.to_bytes(2, "big")
        offset = model.ACTIVE_MAP_OFFSET[REALTIME_LAYOUT]
        body[offset:offset + 4] = self.active_slot.to_bytes(2, "big") + self.tune.compat.to_bytes(2, "big")
        # its flags, inputs and outputs, where FT Manager reads them in this layout (pins.LAYOUTS)
        _, inputs_at, input_count, output_count = pins.LAYOUTS[REALTIME_LAYOUT]
        outputs_at = inputs_at + pins.INPUT_BYTES * input_count
        now = self._clock()
        on = {number for number, until in self.tested.items() if until > now}
        self.tested = {number: until for number, until in self.tested.items() if until > now}
        inputs, outputs = self._pins()
        if not self.engine.stopped:                     # a running engine has its fuel pump on (what else it switches is not shown)
            on |= {number for number, function in outputs.items() if pins.function_key(function) == "Bomba"}

        def set_bit(at, n):
            body[at + n // 8] |= 0x80 >> n % 8

        for flag, held in ((pins.IGNITION_ON, not self.usb_power), (pins.USB_POWER, self.usb_power),
                           (pins.ENGINE_STARTED, not self.engine.stopped), (pins.TEST_RUNNING, bool(self.tested))):
            if held:
                set_bit(pins.FLAGS_AT, flag)
        for index in range(input_count):
            at, measure = inputs_at + pins.INPUT_BYTES * index, inputs.get(index + 1)
            if measure is None:
                body[at:at + 2] = pins.NO_MEASURE.to_bytes(2, "big")
                continue
            body[at:at + 2] = measure.to_bytes(2, "big")
            body[at + 2:at + 4] = int(round(self._input_volts(measure) * 1000.0)).to_bytes(2, "big", signed=True)
            body[at + 6] = pins.INPUT_OK
        for index in range(output_count):
            body[outputs_at + 2 * index:outputs_at + 2 * index + 2] = outputs.get(index + 1, pins.NO_FUNCTION).to_bytes(2, "big")
            if index + 1 in on:
                set_bit(outputs_at + 2 * output_count, index)
            if index + 1 in self.faults:
                set_bit(outputs_at + 2 * output_count + 4, index)
        return _frame(REALTIME, bytes(body))

    def _broadcast_packet(self, now):
        ident, wanted = self._broadcast
        values = self._values = self.engine.at(now - self._started, max(0.0, min(0.25, now - self._last_step)))
        self._last_step = now
        body = bytearray(ident.to_bytes(2, "big"))
        for number in wanted:
            channel = self.channels.get(number)
            raw = int(round(values.get(number, 0.0) / channel.factor)) if channel else 0
            body += max(-32768, min(32767, raw)).to_bytes(2, "big", signed=True)
        return _frame(BROADCAST, bytes(body))

    def _emit(self, now):
        while self._due and self._due[0][0] <= now:
            self._outgoing += self._due.pop(0)[1]
        if self._scope is not None:                     # the oscilloscope is on: scans as they fill, and nothing else
            per_scan = (self.SCOPE_BLOCK - 28) // 4 + (self.SCOPE_BLOCKS - 1) * ((self.SCOPE_BLOCK - 8) // 4)
            while (now - self._scope["since"]) * self._scope["rate"] >= self._scope["sent"] + per_scan:
                self._outgoing += self._scope_scan()
            return
        if not self._broadcast_enabled:
            self._last_broadcast = self._last_realtime = now
            return
        if now - self._last_realtime >= 1.0 / REALTIME_HZ:
            self._last_realtime = now
            self._outgoing += self._realtime_packet()
        if self._broadcast is not None and now - self._last_broadcast >= 1.0 / BROADCAST_HZ:
            self._last_broadcast = now
            self._outgoing += self._broadcast_packet(now)

    def read(self, endpoint, timeout_ms):
        if endpoint != EP_IN:
            self._sleep(timeout_ms / 1000.0)
            return b""
        deadline = self._clock() + timeout_ms / 1000.0
        while True:
            with self._lock:
                if not self.silent:
                    self._emit(self._clock())
                if self._outgoing and not self.silent:
                    data, self._outgoing = bytes(self._outgoing), bytearray()
                    return data
            if self._clock() >= deadline:
                return b""
            self._sleep(0.004)

    def reopen(self):
        pass

    def recover(self):
        pass

    def reset_device(self):
        pass

    def close(self):
        pass
