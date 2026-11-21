"""Autotune: the main fuel table corrected from measured lambda against the lambda target, while the engine runs.

Only the controller is here. It is fed one live packet at a time (Tuner.feed), says which cells to give which
values (plan) and is told what the ECU then holds (wrote). It has no clock of its own and neither reads nor
writes anything: the session runs it against an ECU (session.py), the tests run it in simulated time.

How a reading becomes a correction:
- the lambda read now was burnt where the engine was a moment ago (the exhaust travels to the sensor, the sensor
  and the ECU take their time): engine speed, load, target and the ECU's own correction are taken from then;
- a reading counts only while the engine turns steadily, warm, inside the window set, with a lambda that can be
  believed and a target to compare it with;
- the four cells around where the engine was each gather it by their share. A cell with enough steady evidence
  is moved by a share (gain) of its mean error, at most step_max at a time and total_max in all, and then waits
  until the exhaust of its new mixture has reached the sensor. The table itself is the integrator: the gain is
  the I of a PID, and a P or a D would have nothing to act on, since every correction waits for the last one;
- only the part of a pulse above the injectors' dead time is scaled: the dead time flows no fuel (FT Manager's
  "Primary injectors deadtime", Config/InjDeadTime_A, in ms);
- cells around a measured one that have no evidence of their own follow it by a share, so the table keeps its
  shape.
"""
import collections
import math

from .i18n import tr
from .tables import Table

FUEL_TABLES = (42, 44)                  # the main fuel tables it works on: bank A by MAP, bank A by TPS
TARGETS = {42: 430, 44: 439}            # FT Manager's "O2 closed loop target table" that goes with each
DEAD_TIME = "Config/InjDeadTime_A"      # FT Manager's "Primary injectors deadtime" (ms)
CLOSED_LOOP = "Config/AuxOutFlags/LambdaClosedLoop_EN"      # FT Manager's tick "O2 closed loop"

LEVELS = {"gentle": {"gain": 0.3, "evidence_s": 2.0, "deadband": 2.0, "step_max": 3},
          "normal": {"gain": 0.5, "evidence_s": 1.0, "deadband": 1.5, "step_max": 6},
          "fast": {"gain": 0.8, "evidence_s": 0.5, "deadband": 1.0, "step_max": 10}}

# name, default, kind, and its range (low, high) or its choices. "limit": a number or None for no limit; "ecu": the
# word "ecu" (the ECU's own) or a number.
_SPEC = (
    ("level", "normal", "choice", ("gentle", "normal", "fast", "custom")),
    ("mode", "apply", "choice", ("apply", "propose")),
    ("rpm_min", 1200, "number", (0, 20000)),
    ("rpm_max", None, "limit", (0, 20000)),
    ("load_min", None, "limit", None),
    ("load_max", None, "limit", None),
    ("temp_min", 70, "number", (-40, 150)),
    ("lambda_min", 0.60, "number", (0.4, 1.0)),
    ("lambda_max", 1.30, "number", (1.0, 2.0)),
    ("tps_rate_max", 30, "number", (1, 1000)),
    ("settle_s", 1.0, "number", (0, 10)),
    ("blur_max", 0.5, "number", (0.1, 2)),
    ("delay_fixed_s", 0.10, "number", (0, 2)),
    ("delay_flow_s", 0.12, "number", (0, 5)),
    ("gain", 0.5, "number", (0.05, 1)),
    ("evidence_s", 1.0, "number", (0.2, 30)),
    ("deadband", 1.5, "number", (0, 20)),
    ("step_max", 6, "number", (0.5, 25)),
    ("total_max", 25, "number", (1, 100)),
    ("damping", True, "bool", None),
    ("write_every_s", 1.0, "number", (0.25, 30)),
    ("spread", 0.5, "number", (0, 1)),
    ("boost_above", 0.10, "limit", None),
    ("boost_rich_only", True, "bool", None),
    ("lean_guard", True, "bool", None),
    ("lean_trip", 8, "number", (2, 30)),
    ("target", "ecu", "ecu", (0.5, 1.5)),
    ("dead_time", "ecu", "ecu", (0, 5)),
)
DEFAULTS = {name: default for name, default, _, _ in _SPEC}
_KINDS = {name: (kind, extent) for name, _, kind, extent in _SPEC}
_PAIRS = (("rpm_min", "rpm_max"), ("load_min", "load_max"))         # the second has to be above the first

GATES = ("ok", "idle", "stopped", "starting", "lambda", "rpm", "load", "cold", "voltage", "cut", "throttle", "enrichment",
         "settling", "target", "moving")
# the flags of a cell, as the page is given them. STUCK: its own corrections are not moving its lambda (a misfire,
# a sensor that sticks, a fuel supply at its end read lean and do not answer to more fuel): it is left alone.
LIMIT, HELD, SCATTERED, SETTLING, STUCK = 1, 2, 4, 8, 16
STUCK_TRIES, STUCK_MOVED, STUCK_ANSWER = 2, math.log(1.03), 0.3   # after so many, so much, answering less than this
# ... and only while its readings come from the same place on the table (within this many cells, on average): read
# elsewhere, its error is mostly another cell's, and says nothing of whether its own corrections answered
STUCK_PLACE = 0.25
SCATTER_MAX = 0.10                      # readings of a cell spread out more than this (ln of lambda): not one mixture
HISTORY_S = 3.0                         # what is kept of where the engine was: more than 1.4 times the longest delay
TRACE_S, TRACE_POINTS, LOG_SIZE = 30.0, 300, 40


def _number(value):
    """A finite number from what was given (a number, or text that reads as one); None if it is none."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        try:
            value = float(value.strip())
        except ValueError:
            return None
    if not isinstance(value, (int, float)) or value != value or value in (float("inf"), float("-inf")):
        return None
    return value


def _checked(name, value):
    """(True, the value as it is kept) or (False, why not, in words)."""
    kind, extent = _KINDS[name]
    if kind == "choice":
        if value in extent:
            return True, value
        return False, tr("%s is one of %s.") % (name, ", ".join(extent))
    if kind == "bool":
        if isinstance(value, bool):
            return True, value
        return False, tr("%s is true or false.") % name
    if kind == "ecu":
        if value == "ecu":
            return True, value
        number = _number(value)
        if number is not None and extent[0] <= number <= extent[1]:
            return True, number
        return False, tr("%s is \"ecu\" (the ECU's own) or a number from %g to %g.") % (name, extent[0], extent[1])
    if kind == "limit" and (value is None or value == ""):
        return True, None
    number = _number(value)
    if number is not None and (extent is None or extent[0] <= number <= extent[1]):
        return True, number
    if kind == "limit":
        if extent is None:
            return False, tr("%s is a number, or nothing for no limit.") % name
        return False, tr("%s is a number from %g to %g, or nothing for no limit.") % (name, extent[0], extent[1])
    return False, tr("%s is a number from %g to %g.") % (name, extent[0], extent[1])


def _take(values, changes, strict):
    """Put the valid ones of ``changes`` into ``values``; an invalid one is left out, or with ``strict`` raises."""
    if not isinstance(changes, dict):
        if strict:
            raise ValueError(tr("Autotune's settings are given as names with their values."))
        return
    given = {}
    for name, value in changes.items():
        if name not in _KINDS:
            if strict:
                raise ValueError(tr("Autotune has no setting called %s.") % name)
            continue
        ok, kept = _checked(name, value)
        if not ok:
            if strict:
                raise ValueError(kept)
            continue
        given[name] = kept
    if given.get("level") in LEVELS:            # a preset gives its four numbers; numbers given with it count over them
        values.update(LEVELS[given["level"]])
    before = dict(values)
    values.update(given)
    for low, high in _PAIRS:
        if values[low] is not None and values[high] is not None and values[high] <= values[low]:
            if strict:
                raise ValueError(tr("%s has to be above %s.") % (high, low))
            values[low], values[high] = before[low], before[high]
    level = values["level"]
    if level in LEVELS and any(values[name] != number for name, number in LEVELS[level].items()):
        values["level"] = "custom"              # one of its numbers was changed by hand


def clean(changes, base=None, strict=False):
    """Every setting of autotune: the defaults, then ``base``, then the valid ones of ``changes``. An invalid one is
    left out, or with ``strict`` raises ValueError naming the setting and what it takes. Setting "level" to a
    preset takes the preset's four numbers; changing one of those by hand makes the level "custom"."""
    values = dict(DEFAULTS)
    if base:
        _take(values, base, False)
    if changes:
        _take(values, changes, strict)
    return values


def delay(settings, rpm, map_bar):
    """Seconds from a mixture burning to the lambda sensor reading it: the sensor's and the ECU's own time, and the
    exhaust's travel, which is quicker the more gas flows (engine speed times absolute pressure). At most 2 s."""
    flow = max(0.05, (rpm or 0.0) / 1000.0 * ((map_bar or 0.0) + 1.0))
    return min(2.0, settings["delay_fixed_s"] + settings["delay_flow_s"] / flow)


def _clamp(value, low, high):
    return low if value < low else high if value > high else value


class _Cell:
    """What autotune knows of one cell of the table."""

    __slots__ = ("base", "now", "dead", "w", "s", "q", "p", "seen", "err", "first", "hold", "scale", "turn", "kind",
                 "flags", "changed", "proposed", "again", "tries", "mark", "moved", "place", "pr", "pc", "outside")

    def __init__(self, value, dead):
        self.start(value, dead)

    def start(self, value, dead):
        """From this value on, as at the start of a run: what it holds now is what it is counted from."""
        self.base = self.now = value
        # the dead time flows no fuel: only what is above it is scaled. Never all of a small pulse.
        self.dead = min(dead, 0.8 * value) if value > 0 else 0.0
        # evidence: its weight, the sums of the errors, of their squares and of MAP; and seconds of readings in all
        self.w = self.s = self.q = self.p = self.seen = 0.0
        self.pr = self.pc = 0.0                 # the sums of where its readings were (rows, columns), by their weight
        # the error it reads now (None until it is read after a change); the mean error it had when it first had enough
        self.err = self.first = None
        self.hold = 0.0                         # it takes no readings before this: its new mixture is on its way
        self.scale, self.turn = 1.0, 0          # damping: share of the gain left, the way it moved last
        self.streak()
        self.kind = 0                           # 0 untouched, 1 changed from its own readings, 2 carried from others
        self.flags = 0
        self.changed = self.proposed = None
        # the value the run had given it that the ECU lost (switched off, or restarted, before a save): proposed
        # again until it is written, or the cell is given another
        self.again = None
        # it holds something else than its readings were taken on, changed by someone else (Tuner.holds_now)
        self.outside = False

    def streak(self, tries=0, mark=0.0, moved=0.0, place=None):
        """Its present run of own corrections one way: how many, the mean error (ln) it had when the first was
        planned, the sum of them as written (ln of the fuel above the dead time), and where its readings were then."""
        self.tries, self.mark, self.moved, self.place = tries, mark, moved, place

    def where(self):
        """Where on the table its readings were, on average, as (row, column); None without readings."""
        return (self.pr / self.w, self.pc / self.w) if self.w > 0 else None

    def near(self, place):
        here = self.where()
        return here is not None and place is not None and max(abs(here[0] - place[0]), abs(here[1] - place[1])) \
            <= STUCK_PLACE

    def forget(self):
        self.w = self.s = self.q = self.p = self.pr = self.pc = 0.0


class Tuner:
    """The controller of one run, for one table. ``cells`` is the table as the ECU holds it at the start; ``dead`` the
    injectors' dead time (ms); ``step`` the smallest change a cell can take; ``target_table`` anything with
    .at(rpm, load) (the ECU's lambda target table) or None; ``load`` "map" or "tps", what the columns are. ``fade``:
    whether a cell's old evidence fades as new comes in, as it has to while the table changes under it; over a log
    (logtune.py), where every reading is of one and the same table, none does."""

    def __init__(self, rows, columns, cells, settings, dead=0.0, step=0.001, target_table=None, load="map", fade=True):
        self.rows, self.columns = list(rows), list(columns)
        self.settings, self.target_table, self.load = settings, target_table, load
        self.fade = fade
        self.dead, self.step = float(dead or 0.0), float(step)
        self._digits = max(0, int(round(-math.log10(self.step)))) if self.step < 1 else 0
        self._shape = Table(None, self.rows, self.columns, None)        # for where an operating point falls
        self._cells = [[_Cell(float(value), self.dead) for value in line] for line in cells]
        self._history = collections.deque()     # (when, rpm, load, map, live target, correction, row, column)
        self._last = None                       # (when, tps) of the latest reading
        self._disturbed = None                  # when the engine was last disturbed (throttle, fuel cut, a start)
        self._seconds = 0.0
        self._delay = 2.0                       # the delay of the latest reading
        self._trace = collections.deque()       # (when, lambda, target, correction, used)
        self._writes = collections.deque()      # when each write was made
        self._log = collections.deque(maxlen=LOG_SIZE)
        self._active = set()                    # the cells that have evidence
        self._planned = {}                      # (row, column) -> how it was worked out, for wrote
        self._last_write = self._last_scan = None
        self._used, self._writes_made, self._rejected = 0, 0, {}
        self._now = {"rpm": None, "load": None, "map": None, "tps": None, "lam": None, "target": None,
                     "target_from": None, "correction": None, "error": None, "delay": None, "at": None, "sensed": None,
                     "gate": "starting", "gates": dict.fromkeys(("engine", "rpm", "load", "temp", "lambda", "target",
                                                                  "steady", "follows"))}

    # ---- readings ----------------------------------------------------------------------------------------

    def _then(self, when):
        """The reading of where the engine was nearest to ``when``."""
        later = None
        for entry in reversed(self._history):
            if entry[0] <= when:
                return entry if later is None or when - entry[0] <= later[0] - when else later
            later = entry
        return later

    def _target(self, then):
        """(the lambda target for what burnt then, where it came from) or (None, None)."""
        setting = self.settings["target"]
        if setting != "ecu":
            return float(setting), "fixed"
        live = then[4]
        if live is not None and 0.5 <= live <= 1.5:     # a closed loop that is not running reports 0.000
            return live, "live"
        if self.target_table is not None and then[1] is not None and then[2] is not None:
            try:
                value = self.target_table.at(then[1], then[2])
            except (IndexError, TypeError, ValueError):
                value = None
            if value is not None and 0.5 <= value <= 1.5:
                return value, "table"
        return None, None

    def _window(self, rpm, load):
        s = self.settings
        rpm_ok = None if rpm is None else s["rpm_min"] <= rpm and (s["rpm_max"] is None or rpm <= s["rpm_max"])
        load_ok = None if load is None else ((s["load_min"] is None or load >= s["load_min"]) and
                                             (s["load_max"] is None or load <= s["load_max"]))
        return rpm_ok, load_ok

    def feed(self, t, reading):
        """One live packet, taken at ``t``: {"rpm", "map", "tps", "tps_rate", "lam", "target", "correction", "temp",
        "pulse"}, each None where the ECU does not send it. A reading out of a log may say two things more, which
        the ECU notes there itself: "cut" (something cut the engine: its fuel or its spark) and "enriching" (fuel is
        added that the table does not hold: on acceleration, after the start); and "voltage": the battery is at a
        voltage the tune's own compensation for it does not cover, so what the pulse is made of is not known."""
        s = self.settings
        get = reading.get
        rpm, map_bar, tps, rate = get("rpm"), get("map"), get("tps"), get("tps_rate")
        lam, live_target, correction = get("lam"), get("target"), get("correction")
        temp, pulse = get("temp"), get("pulse")
        load = map_bar if self.load == "map" else tps
        dt = 0.0
        if self._last is None:
            self._disturbed = t                 # a start: it settles first
        else:
            gap = t - self._last[0]
            if gap > 0.5:                       # readings went missing: what came before is not where the engine was
                self._history.clear()
                self._disturbed = t
            elif gap > 0:
                dt = gap
                self._seconds += gap
        turning = rpm is not None and rpm >= 300
        cut = (turning and pulse is not None and pulse < 0.1) or bool(get("cut"))
        enriching = bool(get("enriching"))
        moving = abs(rate) if rate is not None else 0.0
        if dt > 0 and tps is not None and self._last[1] is not None:
            moving = max(moving, abs(tps - self._last[1]) / dt)
        throttle = moving > s["tps_rate_max"]
        if not turning or cut or throttle or enriching:
            self._disturbed = t
        self._last = (t, tps)
        r = c = None
        if rpm is not None and load is not None:
            r, c = self._shape.locate(rpm, load)
        self._history.append((t, rpm, load, map_bar, live_target, correction, r, c))
        while self._history and self._history[0][0] < t - HISTORY_S:
            self._history.popleft()
        lag = self._delay = delay(s, rpm, map_bar)
        then = self._then(t - lag)

        rpm_ok, load_ok = self._window(then[1], then[2])
        target, source = self._target(then)
        corr = then[5] if source == "live" and then[5] is not None else 0.0
        error = None
        if lam is not None and lam > 0 and target and 1.0 + corr / 100.0 > 0:
            error = math.log((1.0 + corr / 100.0) * lam / target)
        reaches = self._history[0][0] <= t - 1.4 * lag + 1e-9
        settled = (t - lag) - self._disturbed >= s["settle_s"]
        rows, columns = [], []
        for entry in self._history:
            if t - 1.4 * lag - 1e-9 <= entry[0] <= t - 0.6 * lag + 1e-9 and entry[6] is not None:
                rows.append(entry[6])
                columns.append(entry[7])
        follows = not rows or (max(rows) - min(rows) <= s["blur_max"] and max(columns) - min(columns) <= s["blur_max"])
        lam_ok = lam is not None and s["lambda_min"] <= lam <= s["lambda_max"]
        if not lam_ok or cut:
            error = None                        # of a lambda that is not believed there is no error to tell
        warm = None if temp is None else temp >= s["temp_min"]
        gates = {"engine": turning, "rpm": rpm_ok, "load": load_ok, "temp": warm, "lambda": lam_ok,
                 "target": target is not None,
                 "steady": not cut and not throttle and not enriching and settled and reaches, "follows": follows}
        for gate, failed in (("stopped", not turning), ("starting", not reaches), ("lambda", not lam_ok),
                             ("rpm", not rpm_ok), ("load", not load_ok), ("cold", warm is False),
                             ("voltage", bool(get("voltage"))), ("cut", cut),
                             ("throttle", throttle), ("enrichment", enriching), ("settling", not settled),
                             ("target", target is None), ("moving", not follows)):
            if failed:
                break
        else:
            gate = "ok"
        used = gate == "ok" and error is not None and dt > 0       # a second reading at the same instant adds nothing
        if used:
            self._used += 1
            self._learn(t, then, error, min(dt, 0.2))
        elif gate != "ok":
            self._rejected[gate] = self._rejected.get(gate, 0) + 1
        self._trace.append((t, lam, target, then[5], used))
        while self._trace and self._trace[0][0] < t - TRACE_S:
            self._trace.popleft()
        self._now = {"rpm": rpm, "load": load, "map": map_bar, "tps": tps, "lam": lam, "target": target,
                     "target_from": source, "correction": then[5], "error": error, "delay": lag,
                     "at": None if r is None else [r, c], "sensed": None if then[6] is None else [then[6], then[7]],
                     "gate": gate, "gates": gates}

    def _learn(self, t, then, error, dt):
        """Give the four cells around where the engine was their share of a reading."""
        r, c = then[6], then[7]
        r0, c0 = int(r), int(c)
        r1, c1 = min(r0 + 1, len(self.rows) - 1), min(c0 + 1, len(self.columns) - 1)
        fr, fc = r - r0, c - c0
        evidence, map_bar = self.settings["evidence_s"], then[3] or 0.0
        for row, column, weight in ((r0, c0, (1 - fr) * (1 - fc)), (r0, c1, (1 - fr) * fc),
                                    (r1, c0, fr * (1 - fc)), (r1, c1, fr * fc)):
            cell = self._cells[row][column]
            if weight < 0.05 or t < cell.hold or cell.base <= 0:
                continue
            a = weight * dt
            cell.w += a
            cell.s += a * error
            cell.q += a * error * error
            cell.p += a * map_bar
            cell.pr += a * r
            cell.pc += a * c
            cell.seen += a
            cell.err = error if cell.err is None else cell.err + (error - cell.err) * min(1.0, a / 2.0)
            if self.fade and cell.w > 3 * evidence:     # old evidence fades
                fade = 3 * evidence / cell.w
                cell.w, cell.s, cell.q, cell.p = cell.w * fade, cell.s * fade, cell.q * fade, cell.p * fade
                cell.pr, cell.pc = cell.pr * fade, cell.pc * fade
            if cell.first is None and cell.w >= evidence:
                cell.first = cell.s / cell.w
            self._active.add((row, column))

    # ---- corrections -----------------------------------------------------------------------------------

    def _round(self, value):
        """A value as the table can hold it: a whole number of steps, from 0 to 32767 of them."""
        return round(_clamp(round(value / self.step), 0, 32767) * self.step, self._digits)

    def _step(self, cell):
        """The value a cell is to be given from its own readings, and how it was worked out; or None."""
        s = self.settings
        m = cell.s / cell.w
        boost = s["boost_above"] is not None and cell.p / cell.w > s["boost_above"]
        guard = s["lean_guard"] and boost and m > math.log(1 + s["lean_trip"] / 100.0)
        if cell.w < (s["evidence_s"] / 4.0 if guard else s["evidence_s"]):
            return None
        if math.sqrt(max(cell.q / cell.w - m * m, 0.0)) > SCATTER_MAX:
            cell.flags |= SCATTERED
            return None
        cell.flags &= ~SCATTERED
        if abs(m) < math.log(1 + s["deadband"] / 100.0):
            cell.flags &= ~(LIMIT | HELD | STUCK)
            return None
        # Corrections that together should have taken some 3 % off its error and took off less than three tenths of
        # that: more fuel is not what it lacks. Its evidence is all from after its last step (a step clears it), so
        # it is moved again once its readings do answer.
        if cell.tries >= STUCK_TRIES and abs(cell.moved) >= STUCK_MOVED and m * cell.moved > 0 \
                and cell.near(cell.place) and (cell.mark - m) / cell.moved < STUCK_ANSWER:
            cell.flags |= STUCK
            return None
        cell.flags &= ~STUCK
        share = 1.0 if guard else s["gain"] * (cell.scale if s["damping"] else 1.0)
        cap = math.log(1 + (2 if guard else 1) * s["step_max"] / 100.0)
        step = _clamp(share * m, -cap, cap)
        base = cell.base - cell.dead
        moved = math.log(max(cell.now - cell.dead, base * 0.01) / base)
        if cell.outside and moved * m > 0:
            # Some of this correction is in the table already (holds_now), and the readings are no newer for it: a
            # cell is given the gain's share of the error its readings told once, not again of what is left. So it
            # gets what is still missing of that share, and nothing where the share, or more, is in.
            step = _clamp(share * (m + moved), -cap, cap) - moved
            if step * m <= 0:
                cell.flags &= ~(LIMIT | HELD)
                return None
        if boost and s["boost_rich_only"] and step < 0:
            cell.flags |= HELD
            return None
        cell.flags &= ~HELD
        limit = math.log(1 + s["total_max"] / 100.0)
        wanted = moved + step
        total = _clamp(wanted, -limit, limit)
        exact = cell.dead + base * math.exp(total)
        value = self._round(exact)
        clamped = total != wanted or abs(value - exact) > self.step
        if abs(value - cell.now) < self.step / 2:
            cell.flags = cell.flags | LIMIT if clamped else cell.flags & ~LIMIT
            return None
        cell.flags = cell.flags | LIMIT if clamped else cell.flags & ~LIMIT
        return value, "guard" if guard else "measured", m

    def _carry(self, due):
        """Values for the cells around measured ones that have no evidence of their own: they follow the measured
        cells within two cells of them, by ``spread`` for each cell of distance to the nearest. A cell that was read
        and needs no change is measured too: it holds its neighbours where they are, and nothing is carried to it."""
        s = self.settings
        limit, spread, evidence = math.log(1 + s["total_max"] / 100.0), s["spread"], s["evidence_s"]
        rows, columns = len(self.rows), len(self.columns)
        measured = {}
        for r in range(rows):
            for c in range(columns):
                cell = self._cells[r][c]
                if cell.base > 0 and (cell.kind == 1 or (r, c) in due or cell.w >= evidence):
                    value = due[(r, c)][0] if (r, c) in due else cell.now if cell.again is None else cell.again
                    measured[(r, c)] = math.log(max(value - cell.dead, 1e-9) / (cell.base - cell.dead))
        found = {}
        for (mr, mc), total in measured.items():
            for r in range(max(0, mr - 2), min(rows, mr + 3)):
                for c in range(max(0, mc - 2), min(columns, mc + 3)):
                    d = max(abs(r - mr), abs(c - mc))
                    if d == 0 or (r, c) in measured:
                        continue
                    sums = found.setdefault((r, c), [0.0, 0.0, 3])
                    sums[0] += total / (d * d)
                    sums[1] += 1.0 / (d * d)
                    sums[2] = min(sums[2], d)
        carried = {}
        boost_table = self.load == "map" and s["boost_rich_only"] and s["boost_above"] is not None
        for (r, c), (weighted, weights, nearest) in found.items():
            cell = self._cells[r][c]
            rpm_ok, load_ok = self._window(self.rows[r], self.columns[c])
            if cell.base <= 0 or cell.w >= s["evidence_s"] or not (rpm_ok and load_ok):
                continue
            share = _clamp(weighted / weights * spread ** nearest, -limit, limit)
            if boost_table and self.columns[c] > s["boost_above"]:
                share = max(share, 0.0)
            value = self._round(cell.dead + (cell.base - cell.dead) * math.exp(share))
            if cell.outside and (value - cell.now) * share <= 0:
                continue                        # changed by someone since: only ever moved further the way they went
            if abs(value - cell.now) >= self.step / 2 and abs(value - cell.now) >= 0.003 * abs(cell.now):
                carried[(r, c)] = (value, "carried", None)
        return carried

    def _scan(self, t):
        """Every cell that is due a change now: {(row, column): (value, how)}. They are what is proposed, too."""
        for line in self._cells:
            for cell in line:
                cell.proposed = None
        due = {}
        for r, c in list(self._active):
            cell = self._cells[r][c]
            if cell.w <= 0:
                self._active.discard((r, c))
                continue
            if t < cell.hold:
                continue
            found = self._step(cell)
            if found is not None:
                due[(r, c)] = found
        if due and self.settings["spread"] > 0:
            due.update(self._carry(due))
        for (r, c), (value, _, _) in due.items():
            self._cells[r][c].proposed = value
        self._last_scan = t
        return due

    def holds_now(self, cells):
        """The table holds these values now, while every reading fed in was taken on the table as it was given (a
        log's, where the tune was changed since: logtune.py). A cell that holds something else reads its error as it
        would be with what it holds now: the fuel above the dead time scales the mixture, so that much more of it makes
        the same reading that much richer. What it is given is still counted from what it held then; and what is
        carried to it from the cells around it only ever moves it further the way they went, never back. So a
        correction that is in the table already is not made a second time (_step), one made with a larger gain is not
        taken back by a smaller, and a cell given more than its readings ask for has some of it taken off. Returns the
        cells that differ."""
        differing = []
        for r, line in enumerate(cells[:len(self._cells)]):
            for c, value in enumerate(line[:len(self._cells[r])]):
                cell, value = self._cells[r][c], float(value)
                if abs(value - cell.now) < self.step / 2 or cell.base <= 0 or value <= 0:
                    continue
                shift = math.log(max(value - cell.dead, 1e-9) / max(cell.now - cell.dead, 1e-9))
                cell.q += cell.w * shift * shift - 2.0 * shift * cell.s
                cell.s -= cell.w * shift
                cell.err = None if cell.err is None else cell.err - shift
                cell.first = None if cell.first is None else cell.first - shift
                cell.now, cell.outside = value, True
                differing.append((r, c))
        return differing

    def proposals(self, t):
        """What every cell with enough evidence would be given now, and the cells that follow them: {(row, column):
        (value, "measured", "guard" or "carried", the mean error (ln) of a cell's own readings or None)}. Nothing is
        written and nothing waits: what a log's readings say of the table they were all taken on (logtune.py)."""
        return self._scan(t)

    def plan(self, t, force=False):
        """{(row, column): value} to write now; {} if nothing is due. Unless ``force``: nothing within write_every_s
        of the last write, and nothing at all in propose mode (the proposals are worked out all the same). Only
        ``force`` writes again what the ECU lost (came_back)."""
        every = self.settings["write_every_s"]
        if not force:
            if self.settings["mode"] == "propose":
                if self._last_scan is None or t - self._last_scan >= every:
                    self._scan(t)
                return {}
            if self._last_write is not None and t - self._last_write < every:
                return {}
        self._planned = self._scan(t)
        if force:
            for r, line in enumerate(self._cells):
                for c, cell in enumerate(line):
                    if cell.again is not None and (r, c) not in self._planned:
                        self._planned[(r, c)] = (cell.again, "again", None)
        return {cell: value for cell, (value, _, _) in self._planned.items()}

    def wrote(self, t, kept, back=False):
        """The ECU holds these now: {(row, column): value}, the cells of the latest write. ``back``: they were given
        what they held at the start of the run."""
        s = self.settings
        if not kept and not back:
            return
        for (r, c), value in kept.items():
            cell = self._cells[r][c]
            before, cell.now, cell.proposed, cell.again = cell.now, value, None, None
            if value != before:
                cell.err = None                 # what it read was of the mixture before: it reads anew
            _, how, mark = (None, "back", None) if back else self._planned.get((r, c), (None, "measured", None))
            if back:
                cell.forget()
                cell.kind, cell.flags, cell.scale, cell.turn = 0, 0, 1.0, 0
                cell.streak()
            elif how == "again":                # the value it had: how it was moving stays as it was
                cell.forget()
                self._active.discard((r, c))
                cell.hold = t + 1.5 * self._delay + 0.2
            elif how in ("measured", "guard"):
                here = cell.where()
                cell.forget()                   # what it read was of the mixture before
                self._active.discard((r, c))
                cell.hold = t + 1.5 * self._delay + 0.2
                cell.flags &= ~(HELD | SCATTERED)
                turn = (value > before) - (value < before)
                if s["damping"] and turn:
                    reversed_ = cell.turn and turn != cell.turn
                    cell.scale = max(0.125, cell.scale / 2) if reversed_ else min(1.0, cell.scale * 1.5)
                cell.turn = turn or cell.turn
                if turn:
                    step = math.log(max(value - cell.dead, 1e-9) / max(before - cell.dead, 1e-9))
                    if cell.tries > 0 and step * cell.moved > 0 and here is not None and cell.place is not None \
                            and max(abs(here[0] - cell.place[0]), abs(here[1] - cell.place[1])) <= STUCK_PLACE:
                        cell.streak(cell.tries + 1, cell.mark, cell.moved + step, cell.place)
                    else:
                        cell.streak(1, mark if mark is not None else step, step, here)
                cell.kind = 1
            elif cell.kind != 1:
                cell.kind = 2
            cell.changed = t
            if value != before:
                self._log.appendleft((t, r, c, before, value, how, self._now["lam"], self._now["target"],
                                      self._now["correction"]))
        if back:
            # the run starts over from what the table held: what it had learnt was of mixtures that are gone again
            for r, line in enumerate(self._cells):
                for c, cell in enumerate(line):
                    cell.start(cell.now, self.dead)
                    cell.changed = t if (r, c) in kept else None
            self._active.clear()
        for line in self._cells:
            for cell in line:
                cell.proposed = None
        self._planned = {}
        if not kept:
            return                              # put back with nothing to write: the ECU held all of it already
        self._writes_made += 1
        self._writes.append(t)
        while self._writes and self._writes[0] < t - TRACE_S:
            self._writes.popleft()
        self._last_write = t

    def table_is(self, t, cells):
        """The table as the ECU holds it, when someone else may have changed it: a cell that differs takes the new
        value as what it holds and as what it is counted from, and what it had gathered is dropped. Returns the
        cells that differed."""
        differing = []
        for r, line in enumerate(cells[:len(self._cells)]):
            for c, value in enumerate(line[:len(self._cells[r])]):
                cell = self._cells[r][c]
                if abs(float(value) - cell.now) >= self.step / 2:
                    cell.start(float(value), self.dead)
                    self._active.discard((r, c))
                    differing.append((r, c))
        return differing

    def came_back(self, cells):
        """The table as the ECU holds it after it was away (switched off, restarted, or the cable). A cell the run
        changed that holds what it held at the start of the run again lost the change with the ECU's working memory:
        what the run gave it is proposed again, and plan(force=True) writes it. A cell that holds anything else was
        changed by someone else meanwhile, which is its new start (as in table_is). Returns the cells that lost it."""
        lost = []
        for r, line in enumerate(cells[:len(self._cells)]):
            for c, value in enumerate(line[:len(self._cells[r])]):
                cell, value = self._cells[r][c], float(value)
                if abs(value - cell.now) < self.step / 2:
                    continue
                self._active.discard((r, c))
                if abs(value - cell.base) < self.step / 2:
                    cell.again, cell.now, cell.err = cell.now, value, None
                    cell.forget()               # what it read was of the mixture it no longer has
                    lost.append((r, c))
                else:
                    cell.start(value, self.dead)
        return lost

    def restore(self):
        """{(row, column): what it held at the start} for every cell that differs from that now."""
        return {(r, c): cell.base for r, line in enumerate(self._cells) for c, cell in enumerate(line)
                if abs(cell.now - cell.base) >= self.step / 2}

    # ---- what it has done --------------------------------------------------------------------------------

    @property
    def last_reading(self):
        """When the latest reading was taken, or None."""
        return None if self._last is None else self._last[0]

    @property
    def last_event(self):
        """When it last took a reading or was told of a write, whichever is later; None if neither happened."""
        times = [when for when in (self.last_reading, self._last_write) if when is not None]
        return max(times) if times else None

    def snapshot(self, t, brief=False, now=None):
        """What it is doing and has done, for the page and for agents: "now", "seconds", "stats", and unless
        ``brief`` "cells", "trace" and "log" (see the contract in the plan). Numbers are rounded for the wire.
        ``t`` is the moment its record is told from (a stopped run's stands still at its last event); ``now``, if
        it is later, is what a cell's age since its last change is counted to, so that it goes on growing."""
        until = t if now is None else max(now, t)
        r2 = lambda value, places: None if value is None else round(value, places)
        percent = lambda e: None if e is None else round((math.exp(e) - 1.0) * 100.0, 2)
        now = dict(self._now)
        for name, places in (("rpm", 0), ("load", 3), ("map", 3), ("tps", 1), ("lam", 3), ("target", 3),
                             ("correction", 2), ("delay", 2)):
            now[name] = r2(now[name], places)
        now["error"] = percent(now["error"])
        now["at"] = None if now["at"] is None else [round(v, 3) for v in now["at"]]
        now["sensed"] = None if now["sensed"] is None else [round(v, 3) for v in now["sensed"]]
        now["gates"] = dict(now["gates"])
        changed = measured = carried = proposed = at_limit = stuck = 0
        before, after, largest = [], [], None
        for r, line in enumerate(self._cells):
            for c, cell in enumerate(line):
                if abs(cell.now - cell.base) >= self.step / 2:
                    changed += 1
                    moved = (cell.now - cell.base) / cell.base * 100.0 if cell.base else 0.0
                    if largest is None or abs(moved) > abs(largest["percent"]):
                        largest = {"r": r, "c": c, "row": self.rows[r], "column": self.columns[c],
                                   "percent": round(moved, 2)}
                    measured += cell.kind == 1          # the two parts of what is changed: not what the ECU lost
                    carried += cell.kind == 2
                proposed += cell.proposed is not None or cell.again is not None
                at_limit += bool(cell.flags & LIMIT)
                stuck += bool(cell.flags & STUCK)
                if cell.first is not None and cell.err is not None:
                    before.append(abs(math.exp(cell.first) - 1.0) * 100.0)
                    after.append(abs(math.exp(cell.err) - 1.0) * 100.0)
        found = {
            "now": now, "seconds": round(self._seconds, 2),
            "stats": {"writes": self._writes_made, "changed": changed, "measured": measured, "carried": carried,
                      "proposed": proposed, "at_limit": at_limit, "stuck": stuck, "used": self._used,
                      "rejected": dict(self._rejected),
                      "error_before": round(sum(before) / len(before), 2) if before else None,
                      "error_now": round(sum(after) / len(after), 2) if after else None, "largest": largest}}
        if brief:
            return found
        grid = lambda make: [[make(cell) for cell in line] for line in self._cells]
        found["cells"] = {
            "base": grid(lambda cell: cell.base), "now": grid(lambda cell: cell.now),
            "error": grid(lambda cell: percent(cell.err)), "seen": grid(lambda cell: round(cell.seen, 2)),
            "kind": grid(lambda cell: cell.kind),
            "proposed": grid(lambda cell: cell.proposed if cell.proposed is not None else cell.again),
            "flags": grid(lambda cell: cell.flags | (SETTLING if t < cell.hold else 0)),
            "age": grid(lambda cell: None if cell.changed is None else round(max(0.0, until - cell.changed), 2))}
        points = [point for point in self._trace if point[0] >= t - TRACE_S]
        every = max(1, int(math.ceil(len(points) / float(TRACE_POINTS))))
        points = points[::every]
        found["trace"] = {"ago": [round(t - p[0], 2) for p in points], "lam": [r2(p[1], 3) for p in points],
                          "target": [r2(p[2], 3) for p in points], "correction": [r2(p[3], 2) for p in points],
                          "used": [1 if p[4] else 0 for p in points],
                          "writes": [round(t - when, 2) for when in self._writes if when >= t - TRACE_S]}
        found["log"] = [{"ago": round(t - when, 2), "r": r, "c": c, "row": self.rows[r], "column": self.columns[c],
                         "before": was, "after": value,
                         "percent": round((value - was) / was * 100.0, 2) if was else None,
                         "kind": how, "lam": r2(lam, 3), "target": r2(target, 3), "correction": r2(correction, 2)}
                        for when, r, c, was, value, how, lam, target, correction in self._log]
        return found

    # ---- kept on disk ------------------------------------------------------------------------------------------
    # The session keeps a run's record next to the ECU's journal, so that fttune closed or restarted does not lose
    # what a run worked out. Its evidence and its trace are of the moment and are not kept: a run taken up again
    # gathers anew.

    KEPT = ("base", "now", "again", "kind", "flags", "seen", "err", "first", "scale", "turn", "tries", "mark", "moved",
            "place")

    def record(self, t):
        """What is kept of the run, as plain data; times as the seconds before ``t``."""
        ago = lambda when: None if when is None else t - when
        return {"rows": self.rows, "columns": self.columns, "dead": self.dead, "step": self.step, "load": self.load,
                "seconds": self._seconds, "used": self._used, "writes": self._writes_made,
                "rejected": dict(self._rejected),
                "cells": {name: [[getattr(cell, name) for cell in line] for line in self._cells] for name in self.KEPT},
                "changed": [[ago(cell.changed) for cell in line] for line in self._cells],
                "log": [[ago(entry[0])] + list(entry[1:]) for entry in self._log]}

    @classmethod
    def taken_up(cls, record, settings, t, target_table=None):
        """The run ``record`` kept, its times counted back from ``t``. KeyError, TypeError, ValueError or IndexError
        for a record that is not one."""
        cells = record["cells"]
        tuner = cls(record["rows"], record["columns"], cells["base"], settings, dead=record["dead"],
                    step=record["step"], target_table=target_table, load=record["load"])
        for name in cls.KEPT[1:]:
            for r, line in enumerate(cells.get(name) or []):
                for c, value in enumerate(line):
                    setattr(tuner._cells[r][c], name, tuple(value) if name == "place" and value is not None else value)
        for r, line in enumerate(record["changed"]):
            for c, ago in enumerate(line):
                tuner._cells[r][c].changed = None if ago is None else t - ago
        tuner._seconds, tuner._used = float(record["seconds"]), int(record["used"])
        tuner._writes_made, tuner._rejected = int(record["writes"]), dict(record["rejected"])
        for entry in reversed(record["log"]):
            tuner._log.appendleft(tuple([t - entry[0]] + list(entry[1:])))
        return tuner
