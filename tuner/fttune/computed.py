"""Channels worked out from a log's own: FT Manager's math channels, fttune's estimate of the engine's power and
torque, what the tables of the log's own tune give where the engine was (TableChannel), and channels a person defines
by a formula ("[Fuel pressure] - [MAP]").

FT Manager's math channels are worked out as its code works them out (DataloggerFile.Create_*_MathChannel), and keep
its numbers and names: base fuel pressure (differential), the fuel flow of both banks, the mean exhaust temperature,
the difference of the wheel speeds and the distance. They are offered where a log has what they are made of.

The estimate of power (README, "The power estimate") is made of the fuel the injectors sent, the lambda it burnt at and
the ignition timing:

    fuel   = the ECU's fuel flow, less the share of each pulse that is injector dead time
    air    = fuel x stoichiometric ratio x lambda                      (what the engine took in)
    power  = fuel x (lambda / best lambda) / BSFC x mixture(lambda) x timing(best - ignition)

BSFC is the engine's at the best-power mixture and the best timing; fuel x lambda / best lambda is the fuel its air
takes at that mixture, so that fuel the air cannot burn makes no power. mixture() and timing() are what the mixture
and the timing cost against their best (1 at best). Without a BSFC of the owner's, it is worked out from the fuel and
the compression ratio: brake efficiency = 0.62 x (1 - CR^-0.3), the Otto cycle's at gamma 1.3 times what a real engine
at full load keeps of it.

A channel worked out here holds NaN where it says nothing (lambda not read, an input missing), which the page draws
as a gap and the series give as null.
"""
import ast
import json
import math
import re
import threading

from . import catalog, i18n
from .i18n import tr
from .logfile import Channel

NAN = float("nan")

# FT Manager's math channels (InSensor.MeasureTypeEnum), worked out here as its DataloggerFile does
DIFF_PRESSURE, FLOW_TOTAL, EGT_AVERAGE, SPEED_DIFFERENCE, DISTANCE = 65515, 65516, 65517, 65519, 65528
# fttune's own: the estimate of power, and how far lambda is from its target
CRANK_POWER, WHEEL_POWER, CRANK_TORQUE, BEST_POWER, AIR_FLOW, LAMBDA_ERROR, MIXTURE_LOSS, TIMING_LOSS, BEST_TIMING = range(70001, 70010)
FIRST_CUSTOM = 71001                    # a person's channels are numbered from here, each keeping its number
TABLE_FIRST = 72000                     # what a table of the log's own tune gives: this and the table's parameter number
_MOST, _NAME, _UNIT, _FORMULA = 40, 40, 12, 400       # a person's channels at most; letters of a name, a unit, a formula

# A fuel: stoichiometric air/fuel ratio, lower heating value (MJ/kg), the lambda of best power, the best timing at full
# load without boost (degrees), how much less it is per bar of boost, and its density (g/cm³, for a flow of fuel in
# litres). FT Manager's fuel types (Config/FuelType), E85 beside them. Per kilogram of air they all hold about 3 MJ:
# what the estimate rests on is the air.
FUELS = {
    "Gasoline": (14.7, 43.4, 0.88, 30.0, 6.0, 0.745),
    "GasolineVP": (14.6, 43.0, 0.88, 30.0, 6.0, 0.72),
    "E85": (9.8, 29.2, 0.84, 32.0, 6.0, 0.78),
    "Ethanol": (9.0, 26.8, 0.82, 32.0, 6.0, 0.789),
    "Methanol": (6.45, 19.9, 0.78, 34.0, 6.0, 0.792),
}

POWER_DEFAULTS = {"fuel": "tune", "compression": 9.5, "bsfc": None, "best_lambda": None, "best_timing": None,
                  "less_per_bar": None, "drivetrain_loss": 15.0}
_BOUNDS = {"compression": (6.0, 16.0), "bsfc": (0.25, 2.5), "best_lambda": (0.6, 1.0), "best_timing": (5.0, 60.0),
           "less_per_bar": (0.0, 20.0), "drivetrain_loss": (0.0, 50.0)}
_OPTIONAL = ("bsfc", "best_lambda", "best_timing", "less_per_bar")      # None: worked out from the fuel and the rest
HP = 0.74569987                 # kW in a mechanical horsepower: the estimate is worked out in hp, and kept in kW
# What the ECU's own screen shows each kind of value in: FT Manager's "Measurement units" (Interface/Unit*, kept in the
# tune), each choice by the number it is kept as. The page shows values in these unless a person chose others
# (prefs: units); the channels themselves stay in the units the ECU keeps (the first of each but flow's: lb/h).
DISPLAY = {
    "pressure": ("Interface/UnitPress", ["bar", "psi", "kPa"]),
    "temperature": ("Interface/UnitTemp", ["°C", "°F"]),
    "speed": ("Interface/UnitSpeed", ["km/h", "mph"]),
    "lambda": ("Interface/UnitLambda", ["λ", "AFR"]),
    "power": ("Interface/UnitPower", ["kW", "PS", "hp"]),
    "torque": ("Interface/UnitTorque", ["Nm", "kgf·m", "lb·ft"]),
    "fuel_flow": ("Interface/UnitFlow", ["L/min", "L/h", "GPM", "GPH", "cc/min", "lb/h"]),
    "air_flow": ("Interface/UnitMassAirFlow", ["g/s", "lb/min"]),
}
KEPT = {"pressure": "bar", "temperature": "°C", "speed": "km/h", "lambda": "λ", "power": "kW", "torque": "Nm",
        "fuel_flow": "lb/h", "air_flow": "g/s"}

REAL_SHARE = 0.62               # of the Otto cycle's efficiency (gamma 1.3), what a real engine at full load keeps
GAMMA = 1.3
TIMING_COST = 0.0004            # of the torque, per degree squared of timing short of best (4 % at 10°, 16 % at 20°)
RICH_COST = 1.33                # of the power, per (lambda short of best) squared: 3 % at 0.15 richer than best
STOICH_COST = 0.035             # of the power at lambda 1 against the best-power mixture
LEAN_POWER = 0.85               # leaner than lambda 1 the power falls as lambda to this power, against lambda 1
LAMBDA_BELIEVED = (0.5, 1.6)    # a lambda reading outside this measures nothing (a sensor reads 9.99 or 0 then)
RUNNING_RPM = 400
_LB_HP_H = 2.20462262 * 745.69987 * 3600.0     # kg/J -> lb/(hp h)


def _number(text):
    try:
        value = float(str(text).strip().replace(",", "."))
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


# ---- the settings of the power estimate --------------------------------------------------------------------------

def clean_power(given, base=None, strict=False):
    """The power estimate's settings (POWER_DEFAULTS) with ``given`` over ``base``. What is not a setting, or not of
    its kind, is left as it was; ``strict``: it raises ValueError saying what is wrong instead."""
    values = dict(POWER_DEFAULTS)
    values.update({key: value for key, value in (base or {}).items() if key in POWER_DEFAULTS})

    def wrong(text):
        if strict:
            raise ValueError(text)

    for key, value in (given or {}).items():
        if key not in POWER_DEFAULTS:
            wrong(tr("The power estimate has no setting %s.") % key)
            continue
        if key == "fuel":
            if value == "tune" or value in FUELS:
                values[key] = value
            else:
                wrong(tr("%s is not a fuel the estimate knows.") % value)
        elif value is None or value == "":
            if key in _OPTIONAL:
                values[key] = None
            else:
                wrong(tr("This setting needs a number."))
        else:
            number = _number(value)
            low, high = _BOUNDS[key]
            if number is None:
                wrong(tr("%s is not a number.") % value)
            elif not low <= number <= high:
                wrong(tr("That is outside what the estimate takes: from %g to %g.") % (low, high))
            else:
                values[key] = number
    return values


def _tune_number(tune, path):
    return _number(tune.setting(path)) if tune is not None else None


def effective(log, settings):
    """What the estimate works with for this log: the settings, with what is not set worked out (the fuel from the
    log's tune, the BSFC from the fuel and the compression ratio, the best lambda and timing from the fuel), and
    where the fuel flow comes from. {"fuel", "fuel_from" ('tune', 'setting', 'guess'), "stoich", "heating",
    "best_lambda", "best_timing", "less_per_bar", "efficiency", "bsfc", "bsfc_from" ('setting', 'compression'),
    "drivetrain_loss", "dead_time_ms", "fuel_flow"}."""
    settings = clean_power(settings)
    tune = log.tune
    fuel, fuel_from = settings["fuel"], "setting"
    if fuel == "tune":
        told = tune.setting("Config/FuelType") if tune is not None else None
        fuel, fuel_from = (told, "tune") if told in FUELS else ("Gasoline", "guess")
    stoich, heating, best_lambda, best_timing, per_bar, _ = FUELS[fuel]
    best_lambda = settings["best_lambda"] if settings["best_lambda"] is not None else best_lambda
    efficiency = REAL_SHARE * (1.0 - settings["compression"] ** (1.0 - GAMMA))
    bsfc = settings["bsfc"]
    if bsfc is None:
        bsfc = _LB_HP_H / (efficiency * heating * 1e6 * min(1.0, best_lambda))
    dead = _tune_number(tune, "Config/InjDeadTime_A")
    flow = _fuel_sources(log)
    return {"fuel": fuel, "fuel_from": fuel_from, "stoich": stoich, "heating": heating, "best_lambda": best_lambda,
            "best_timing": settings["best_timing"] if settings["best_timing"] is not None else best_timing,
            "less_per_bar": settings["less_per_bar"] if settings["less_per_bar"] is not None else per_bar,
            "efficiency": efficiency, "bsfc": bsfc, "bsfc_from": "setting" if settings["bsfc"] is not None else "compression",
            "compression": settings["compression"], "drivetrain_loss": settings["drivetrain_loss"],
            "dead_time_ms": dead if dead and flow and flow[0][1] is not None else None,
            "fuel_flow": flow[0][3] if flow else None}


def display(tune):
    """What the page needs to show values in other units than the ECU keeps them in: {"ecu": {kind: unit}, the units
    the ECU's own screen is set to (DISPLAY; None for a kind its tune does not say), "fuel", "stoich" (for lambda as
    an air/fuel ratio), "density" (g/cm³, for a flow of fuel in litres: the tune's own where it is set to a density of
    its own, else the fuel's)}. With no tune (no ECU, or its settings not read yet), "ecu" and the fuel are None: what
    the ECU shows is not known, and the page shows values as the ECU keeps them."""
    if tune is None:
        return {"ecu": None, "fuel": None, "stoich": None, "density": None}
    ecu = {}
    for kind, (path, choices) in DISPLAY.items():
        number = _tune_number(tune, path)
        ecu[kind] = choices[int(number)] if number is not None and 0 <= int(number) < len(choices) else None
    fuel = tune.setting("Config/FuelType")
    if fuel not in FUELS:
        return {"ecu": ecu, "fuel": None, "stoich": None, "density": None}
    density = FUELS[fuel][5]
    if tune.setting("Config/AuxOutFlags7/FuelCalc_DensiCustom") == "true":
        density = _tune_number(tune, "Config/FuelCalc_Fuel_Density") or density
    return {"ecu": ecu, "fuel": fuel, "stoich": FUELS[fuel][0], "density": density}


def clean_units(given, base=None):
    """The units a person chose for each kind of value (DISPLAY), as kept: "ecu" for the ECU's own, or one of its
    choices; anything else is left as it was."""
    values = {kind: "ecu" for kind in DISPLAY}
    values.update({kind: unit for kind, unit in (base or {}).items() if kind in DISPLAY})
    for kind, unit in (given or {}).items():
        if kind in DISPLAY and (unit == "ecu" or unit in DISPLAY[kind][1]):
            values[kind] = unit
    return values


def mixture(lam, best):
    """The share of its best power an engine makes at lambda ``lam`` from the same air, its best being at ``best``:
    a little less richer (RICH_COST), STOICH_COST less at lambda 1, and leaner than that as lambda to LEAN_POWER."""
    best = min(1.0, best)
    if lam <= best:
        share = 1.0 - RICH_COST * (best - lam) ** 2
    elif lam <= 1.0:
        share = 1.0 - STOICH_COST * ((lam - best) / (1.0 - best)) ** 2
    else:
        share = (1.0 - (STOICH_COST if best < 1.0 else 0.0)) * lam ** -LEAN_POWER
    return max(0.1, share)


def timing(short):
    """The share of its torque an engine makes with its timing ``short`` degrees short of best. Timing past the best
    costs nothing here: the best is a setting, and past it is where knock is, not a loss the estimate can know."""
    return max(0.1, 1.0 - TIMING_COST * short * short) if short > 0 else 1.0


def best_timing(base, per_bar, boost, rpm):
    """The timing taken as best: ``base`` at full load, ``per_bar`` less for each bar of boost, and less below 4,000
    rpm (70 % of it at 1,000 rpm), as the burn takes fewer crank degrees there."""
    at = base - per_bar * max(0.0, boost)
    return at * (0.7 + 0.3 * min(1.0, max(0.0, (rpm - 1000.0) / 3000.0)))


# ---- channels worked out -----------------------------------------------------------------------------------------

class ComputedChannel(Channel):
    """A channel worked out from a log's channels, on the clock of one of them; NaN where it says nothing.
    ``source``: 'ftmanager' (FT Manager's math channels, called as it calls them), 'fttune', or 'custom' (a
    person's formula, called as that person called it)."""

    def __init__(self, number, values, every_ms, source, key, label=None, unit="", decimals=2, described=None,
                 about=None, formula=None):
        super().__init__(number, "analog", every_ms, values, False, described)
        self.source, self.key, self._own, self.about, self.formula = source, key, label, about, formula
        if described is None:
            self.unit, self.decimals = unit, decimals
        self.hidden = False

    @property
    def label(self):
        if self._described is not None:
            return self._described.label
        return tr(self._own) if self.source == "fttune" else self._own

    @property
    def names(self):
        if self._described is not None:
            return self._described.names
        if self.source != "fttune":
            return [self._own]
        return list(dict.fromkeys([self._own] + [i18n.words(code).get(self._own, self._own) for code in i18n.LANGUAGES if code != "en"]))

    def stretch(self, zero_s, start=None, end=None, points=600):
        """As Channel.stretch, NaN given as None (a gap) and left out of the lowest, highest and mean."""
        first, stop = self._between(zero_s, start, end)
        values = self.values[first:stop]
        answer = {"id": self.id, "label": self.label, "unit": self.unit, "kind": self.kind, "every_ms": self.every_ms,
                  "samples": len(values), "seconds": [], "values": []}
        finite = [value for value in values if value == value]
        if not finite:
            answer["samples"] = 0
            return answer
        answer.update(min=min(finite), max=max(finite))
        answer["mean"] = min(answer["max"], max(answer["min"], math.fsum(finite) / len(finite)))
        moment = lambda index: round(self.time(first + index, zero_s), 4)
        if len(values) <= max(2, points):
            answer["seconds"] = [moment(i) for i in range(len(values))]
            answer["values"] = [value if value == value else None for value in values]
            return answer
        buckets = max(1, points // 2)
        for bucket in range(buckets):           # per stretch of time: its lowest and highest, and a gap where it is mostly NaN
            a, b = bucket * len(values) // buckets, (bucket + 1) * len(values) // buckets
            low = high = gap = None
            missing = 0
            for index in range(a, b):
                value = values[index]
                if value != value:
                    missing += 1
                    gap = index if gap is None else gap
                    continue
                if low is None or value < values[low]:
                    low = index
                if high is None or value > values[high]:
                    high = index
            kept = {index for index in (low, high) if index is not None}
            if gap is not None and (low is None or missing * 2 >= b - a):
                kept.add(gap)
            for index in sorted(kept):
                answer["seconds"].append(moment(index))
                answer["values"].append(values[index] if values[index] == values[index] else None)
        return answer

    def describe(self):
        answer = super().describe()
        finite = [value for value in self.values if value == value]
        answer.pop("min", None)
        answer.pop("max", None)
        if finite:
            answer.update(min=min(finite), max=max(finite))
        else:
            answer["samples"] = 0
        answer.update(names=self.names, computed=self.source, about=tr(self.about) if self.about else None, formula=self.formula)
        return answer


class TableChannel(ComputedChannel):
    """What a table of the log's own tune gives where the engine was, at each reading of the measured value along its
    axes that was read most often: the table between its cells (tables.Table.at), and past either end of an axis what
    it holds at that end. It is the table's own value; what else the ECU does with it is not in it. So the tune's
    compensations can be looked at beside what was recorded: FT Manager's logs have no channel for what the engine's
    temperature, the air's or the battery's voltage did to a pulse or to the timing.

    Worked out when first asked for: a log is opened far more often than one of these is looked at, and a tune has
    many tables. ``told``: another table of the log is called the same, so this one says which it is."""

    def __init__(self, table, rows, columns, told=False):
        kind = table.kind
        self._table, self._rows, self._columns, self._told, self._worked = table, rows, columns, told, None
        self._clock = columns if rows is None or columns.every_ms <= rows.every_ms else rows
        super().__init__(TABLE_FIRST + kind.parameter, None, self._clock.every_ms, "tune", kind.key, None, kind.value_unit,
                         kind.decimals,
                         about="What this table of the log’s own tune gives where the engine was: the table read between "
                               "its cells, and past either end of an axis what it holds at that end. What else the ECU "
                               "does with it is not in it.")

    samples = property(lambda self: len(self._clock.values))

    @property
    def values(self):
        if self._worked is None:
            table, across = self._table, on_clock(self._clock, self._columns)
            down = on_clock(self._clock, self._rows) if self._rows is not None else None
            row, at = (table.rows[0] if table.rows else 0.0), table.at
            self._worked = [at(row if down is None else down[index], across[index]) for index in range(len(across))]
        return self._worked

    @values.setter
    def values(self, given):            # (a channel begins by being given its readings: this one has none yet)
        self._worked = given

    @property
    def label(self):
        kind = self._table.kind
        return tr("Tune: %s") % ("%s (%s)" % (kind.title, kind.section) if self._told else kind.title)

    names = property(lambda self: [self.label, self.key])

    def describe(self):
        answer = {"id": self.id, "label": self.label, "names": self.names, "key": self.key, "unit": self.unit, "kind": self.kind,
                  "every_ms": self.every_ms, "samples": self.samples, "decimals": self.decimals, "shown": False, "hidden": False,
                  "computed": self.source, "about": tr(self.about), "formula": None, "table": self._table.kind.parameter}
        if self._worked:                # (its lowest and highest are known once it was looked at)
            answer.update(min=min(self._worked), max=max(self._worked))
        return answer


def _count(channel):
    """How many readings a channel has, without working out one that is worked out when asked for."""
    return channel.samples if isinstance(channel, TableChannel) else len(channel.values)


def _tune_tables(log):
    """A channel for each table of the log's own tune the log can be followed on (logtune.tables: those in use, with
    the measured values along their axes recorded): what the table gives where the engine was. Two tables called the
    same (the compensation by engine temperature of the fuel and of the timing) say which they are."""
    from . import logtune                               # (it reads this module's channels in turn)
    tune = log.tune
    if tune is None or getattr(tune, "compat", None) is None:
        return []
    try:
        listed = logtune.tables(log)
    except ValueError:                                   # no tune the log can be followed on
        return []
    tables = [tune.table(entry["parameter"]) for entry in listed]
    titles = [table.kind.title for table in tables]
    return [TableChannel(table, *logtune._axes(log, table.kind, table), told=titles.count(table.kind.title) > 1)
            for table in tables]


def _sampled(log, *keys):
    """The first of these channels (by FT Manager's key) that the log recorded, not one worked out here; else None."""
    for key in keys:
        for channel in log.channels:
            if channel.key == key and len(channel.values) and not isinstance(channel, ComputedChannel):
                return channel
    return None


def on_clock(clock, channel):
    """The readings of ``channel`` at the moments of ``clock``'s: between two of its own, on the straight line from one
    to the other (FT Manager's DataloggerChannel.InterpolateValue); a switch or state holds its reading until the next.
    Beyond its first and last readings, those."""
    count, values = len(channel.values), channel.values
    if channel is clock:
        return list(values)
    if channel.every_ms == clock.every_ms:
        return [values[i] if i < count else values[-1] for i in range(len(clock.values))]
    ratio, steps = clock.every_ms / float(channel.every_ms), channel.kind != "analog"
    found = []
    for i in range(len(clock.values)):
        x = (i + 1) * ratio - 1.0               # where that moment lies among its readings (both begin with the log)
        if x <= 0:
            found.append(values[0])
        elif x >= count - 1:
            found.append(values[-1])
        else:
            j = int(x + 1e-9)
            share = x - j
            found.append(values[j] if steps or share < 1e-9 else values[j] + (values[j + 1] - values[j]) * share)
    return found


def _fastest(channels):
    return min(channels, key=lambda channel: (channel.every_ms, -len(channel.values)))


def _ftmanager(log):
    """FT Manager's math channels this log has what for, as its code works them out."""
    known, found = catalog.channels(catalog.NEWEST), []
    has = {channel.id for channel in log.channels if len(channel.values)}

    def made(number, clock, values, about):
        if number not in has and number in known:
            found.append(ComputedChannel(number, values, clock.every_ms, "ftmanager", known[number].key,
                                         described=known[number], about=about))

    pressure, fuel = _sampled(log, "MAPIndex"), _sampled(log, "FuelPressureIndex")
    if pressure is not None and fuel is not None:           # Create_FuelDiffPress_MathChannel, on MAP's clock
        made(DIFF_PRESSURE, pressure, [f - m for f, m in zip(on_clock(pressure, fuel), pressure.values)],
             "Fuel pressure less MAP, as FT Manager works it out: what the injectors push against.")
    bank_a, bank_b = _sampled(log, "FuelFlowBankAIndex"), _sampled(log, "FuelFlowBankBIndex")
    if bank_a is not None and bank_b is not None:           # Create_TotalFlow_MathChannel
        made(FLOW_TOTAL, bank_a, [a + b for a, b in zip(bank_a.values, on_clock(bank_a, bank_b))],
             "The fuel flow of both banks added up, as FT Manager works it out.")
    egts = [channel for channel in log.channels if len(channel.values) and not isinstance(channel, ComputedChannel)
            and re.match(r"^(Cylinder_\d+|Left_Bank|Right_Bank|Exhaust)_EGTIndex$", channel.key)]
    if len(egts) > 1:                                       # Create_EgtAverage_MathChannel: readings of 3276.7 and up left out
        rows = list(zip(*[on_clock(egts[0], channel) for channel in egts]))
        values = []
        for row in rows:
            kept = [value for value in row if value < 3276.7]
            values.append(sum(kept) / len(kept) if kept and sum(kept) else 0.0)
        made(EGT_AVERAGE, egts[0], values, "The mean of the exhaust temperatures, as FT Manager works it out.")
    traction = _sampled(log, "WheelSpeed_TractionHiResIndex", "WheelSpeed1Index")
    reference = _sampled(log, "WheelSpeed_DragHiResIndex", "WheelSpeed2Index")
    if traction is not None and reference is not None:      # Create_DiffSpeed_MathChannel
        made(SPEED_DIFFERENCE, traction, [t - r for t, r in zip(traction.values, on_clock(traction, reference))],
             "Traction wheel speed less reference wheel speed, as FT Manager works it out.")
    speed = reference or _sampled(log, "WheelSpeed_RLHiResIndex", "WheelSpeed_RRHiResIndex", "WheelSpeed_FLHiResIndex",
                                  "WheelSpeed_FRHiResIndex") or traction
    if speed is not None:                                   # Create_Distance_MathChannel: 0 at the log's zero
        step, total, values = speed.every_ms / 1000.0, 0.0, [0.0]
        for value in speed.values[1:]:
            total += value / 3.6 * step
            values.append(total)
        at_zero = int(round(log.zero_s / step)) - 1
        offset = values[min(len(values) - 1, max(0, at_zero))] if log.zero_s else 0.0
        made(DISTANCE, speed, [value - offset for value in values],
             "The distance covered, from the wheel speed, as FT Manager works it out: 0 at the log's zero.")
    return found


def _fuel_sources(log):
    """Where the fuel the injectors sent comes from, per bank: [(fuel flow channel or None, injection time channel or
    None, dead time in ms or None, 'ecu' or 'duty', total flow of the bank in lb/h for 'duty', duty channel)]. The ECU's
    own fuel flow (lb/h, the whole pulse) where the log has it; else the bank's total injector flow (a setting of the
    tune) times its duty cycle. [] where neither is there."""
    tune, found = log.tune, []
    for bank in ("A", "B"):
        flow = _sampled(log, "FuelFlowBank%sIndex" % bank, "FlowBank%s" % bank)
        pulse = _sampled(log, "InjBank%sIndex" % bank)
        dead = _tune_number(tune, "Config/InjDeadTime_%s" % bank)
        if flow is not None and any(flow.values):
            found.append((flow, pulse, dead, "ecu", None, None))
            continue
        total, duty = _tune_number(tune, "Config/InjBank%s_TotalFlow" % bank), _sampled(log, "InjBank%sDutyIndex" % bank)
        if total and duty is not None and any(duty.values):
            found.append((None, pulse, dead, "duty", total, duty))
    return found


def _estimate(log, settings):
    """fttune's channels: the estimate of power and torque, and how far lambda is from its target."""
    rpm = _sampled(log, "RPMIndex")
    lam = _sampled(log, "LambdaMF_Index", "Exhaust_O2Index")
    sources = _fuel_sources(log)
    target = _sampled(log, "LambdaTargetIndex")
    found = []
    if lam is not None and target is not None:
        values = [(l / t - 1.0) * 100.0 if t > 0.3 and LAMBDA_BELIEVED[0] <= l <= LAMBDA_BELIEVED[1] else NAN
                  for l, t in zip(lam.values, on_clock(lam, target))]
        found.append(ComputedChannel(LAMBDA_ERROR, values, lam.every_ms, "fttune", "LambdaError", "Lambda error", "%", 1,
                                     about="How far lambda is from its target, in per cent: above 0 is lean (fuel to add)."))
    if rpm is None or lam is None or not sources:
        return found
    wanted = [rpm, lam] + [source[0] or source[5] for source in sources]
    clock = _fastest(wanted)
    n = len(clock.values)
    use = effective(log, settings)
    speed, lambdas = on_clock(clock, rpm), on_clock(clock, lam)
    fuel = [0.0] * n                    # lb/h, the dead time left out
    for flow, pulse, dead, how, total, duty in sources:
        sent = on_clock(clock, flow) if how == "ecu" else [total * value / 100.0 for value in on_clock(clock, duty)]
        if pulse is not None and dead:
            sent = [s * max(0.0, p - dead) / p if p > 0 else 0.0 for s, p in zip(sent, on_clock(clock, pulse))]
        fuel = [a + max(0.0, b) for a, b in zip(fuel, sent)]
    advance, pressure = _sampled(log, "IgnAdvanceIndex"), _sampled(log, "MAPIndex")
    ignition = on_clock(clock, advance) if advance is not None else None
    boost = on_clock(clock, pressure) if pressure is not None else [0.0] * n
    best_lambda, stoich, bsfc = use["best_lambda"], use["stoich"], use["bsfc"]
    keep = 1.0 - use["drivetrain_loss"] / 100.0
    low, high = LAMBDA_BELIEVED
    crank, wheel, torque, tuned, air, rich, late, best = ([] for _ in range(8))
    for i in range(n):
        turning, sent, l = speed[i] >= RUNNING_RPM, fuel[i], lambdas[i]
        aimed = best_timing(use["best_timing"], use["less_per_bar"], boost[i], speed[i]) if turning else NAN
        best.append(aimed)
        if not turning or sent <= 0:            # stopped, or a fuel cut: no power, and the air is not known
            for line in (crank, wheel, torque, tuned):
                line.append(0.0)
            for line in (air, rich, late):
                line.append(NAN)
            continue
        if not low <= l <= high:
            for line in (crank, wheel, torque, tuned, air, rich, late):
                line.append(NAN)
            continue
        whole = sent * l / best_lambda / bsfc            # hp at the best mixture and timing, from this air
        m = mixture(l, best_lambda)
        s = timing(aimed - ignition[i]) if ignition is not None else 1.0
        hp = whole * m * s
        crank.append(hp * HP)
        wheel.append(hp * keep * HP)
        torque.append(hp * HP * 1000.0 / (speed[i] * math.pi / 30.0))
        tuned.append(whole * HP)
        air.append(sent * stoich * l * 453.59237 / 3600.0)      # lb/h to g/s
        rich.append((1.0 - m) * 100.0)
        late.append((1.0 - s) * 100.0)
    about_power = "Worked out from the fuel the injectors sent, the lambda it burnt at and the ignition timing, with the settings of the estimate."
    found += [
        ComputedChannel(CRANK_POWER, crank, clock.every_ms, "fttune", "EstimatedCrankPower", "Estimated crank power", "kW", 1,
                        about=about_power),
        ComputedChannel(WHEEL_POWER, wheel, clock.every_ms, "fttune", "EstimatedWheelPower", "Estimated wheel power", "kW", 1,
                        about="Crank power less the drivetrain's loss, a setting of the estimate."),
        ComputedChannel(CRANK_TORQUE, torque, clock.every_ms, "fttune", "EstimatedCrankTorque", "Estimated crank torque",
                        "Nm", 0, about="Crank power over engine speed."),
        ComputedChannel(BEST_POWER, tuned, clock.every_ms, "fttune", "PowerAtBestMixtureAndTiming",
                        "Crank power at best mixture and timing", "kW", 1,
                        about="What the same air would make at the best-power mixture and the best timing: the gap to crank power is what mixture and timing cost."),
        ComputedChannel(AIR_FLOW, air, clock.every_ms, "fttune", "EstimatedAirFlow", "Estimated air flow", "g/s", 1,
                        about="The air the engine took in: fuel sent, times the stoichiometric ratio, times lambda."),
        ComputedChannel(MIXTURE_LOSS, rich, clock.every_ms, "fttune", "PowerLostToMixture", "Power lost to mixture", "%", 1,
                        about="What the mixture costs against the best-power lambda."),
    ]
    if ignition is not None:
        found += [
            ComputedChannel(TIMING_LOSS, late, clock.every_ms, "fttune", "PowerLostToTiming", "Power lost to timing", "%", 1,
                            about="What the ignition timing costs against the best timing."),
            ComputedChannel(BEST_TIMING, best, clock.every_ms, "fttune", "BestTiming", "Best timing", "°", 1,
                            about="The timing the estimate takes as best: the setting at full load, less per bar of boost, and less at low engine speed."),
        ]
    return found


# ---- formulas --------------------------------------------------------------------------------------------------

_REFERENCE = re.compile(r"\[([^\[\]]*)\]")
_NODES = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.Call, ast.Name, ast.Constant, ast.Load,
          ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.Mod, ast.USub, ast.UAdd, ast.Not, ast.And, ast.Or,
          ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE)


def _sqrt(x):
    return math.sqrt(x) if x >= 0 else NAN


def _log(x):
    return math.log(x) if x > 0 else NAN


def _exp(x):
    return math.exp(min(x, 700.0))


def _round(x, digits=0):
    return round(x, int(digits))


def _if(condition, yes, no):
    return yes if condition else no


def _avg(*values):
    return math.fsum(values) / len(values)


# what a formula may call, with how many values each takes
CALLS = {"abs": (abs, 1, 1), "min": (min, 1, 99), "max": (max, 1, 99), "avg": (_avg, 1, 99), "sqrt": (_sqrt, 1, 1),
         "log": (_log, 1, 1), "exp": (_exp, 1, 1), "round": (_round, 1, 2), "_if": (_if, 3, 3)}
_cache = {}


def parse(formula):
    """(the formula as a function of its channels' readings, the names of its channels in the order it takes them).
    A channel is written between brackets, by its name in any language or its key: [Fuel pressure] - [MAP]. Then
    + - * / ^ ( ), numbers (a point before decimals), comparisons and and/or/not (1 or 0), and abs, min, max, avg,
    sqrt, log, exp, round and if(condition, then, else). ValueError saying what is wrong."""
    text = " ".join((formula or "").split()).replace("−", "-").replace("×", "*").replace("÷", "/")     # as typed on a phone
    if text in _cache:
        return _cache[text]
    if not text:
        raise ValueError(tr("The formula is empty."))
    if len(text) > _FORMULA:
        raise ValueError(tr("A formula is %d letters at most.") % _FORMULA)
    names, lowered = [], []

    def reference(match):
        name = " ".join(match.group(1).split())
        if not name:
            raise ValueError(tr("A channel's name goes between the brackets, as [MAP]."))
        if name.lower() not in lowered:
            names.append(name)
            lowered.append(name.lower())
        return " __ch%d " % lowered.index(name.lower())

    source = _REFERENCE.sub(reference, text)
    if "[" in source or "]" in source:
        raise ValueError(tr("A bracket is left open: a channel is written between [ and ]."))
    if not names:
        raise ValueError(tr("The formula uses no channel: name one between brackets, as [RPM]."))
    source = re.sub(r"\bif\s*\(", "_if(", source).replace("^", "**").strip()
    try:
        tree = ast.parse(source, mode="eval")
    except SyntaxError:
        raise ValueError(tr("The formula cannot be read: look at its brackets, signs and commas."))
    for node in ast.walk(tree):
        if not isinstance(node, _NODES):
            raise ValueError(tr("The formula holds something it cannot work out: only numbers, channels, signs and the functions listed."))
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
                raise ValueError(tr("The formula holds something it cannot work out: only numbers, channels, signs and the functions listed."))
            node.value = float(node.value)
        elif isinstance(node, ast.Call):
            called = node.func.id if isinstance(node.func, ast.Name) else None
            if called is None or called.startswith("__ch") or node.keywords:
                raise ValueError(tr("The formula cannot be read: look at its brackets, signs and commas."))
            if called not in CALLS:
                raise ValueError(tr("%s is not a function a formula can use.") % called)
            least, most = CALLS[called][1:]
            if not least <= len(node.args) <= most:
                raise ValueError(tr("%s takes another number of values.") % called.lstrip("_"))
        elif isinstance(node, ast.Name):
            if node.id not in CALLS and not re.match(r"^__ch\d+$", node.id):
                raise ValueError(tr("%s is not a channel: a channel is written between brackets, as [%s].") % (node.id, node.id))
    for node in ast.walk(tree):         # a function's name is only ever called
        if isinstance(node, ast.Name) and node.id in CALLS and not any(
                isinstance(parent, ast.Call) and parent.func is node for parent in ast.walk(tree)):
            raise ValueError(tr("%s is not a channel: a channel is written between brackets, as [%s].") % (node.id, node.id))
    arguments = ast.arguments(posonlyargs=[], args=[ast.arg(arg="__ch%d" % i) for i in range(len(names))], vararg=None,
                              kwonlyargs=[], kw_defaults=[], kwarg=None, defaults=[])
    made = ast.fix_missing_locations(ast.Expression(body=ast.Lambda(args=arguments, body=tree.body)))
    known = {name: call[0] for name, call in CALLS.items()}
    known["__builtins__"] = {}
    function = eval(compile(made, "<formula>", "eval"), known)         # (what it calls is looked up among its globals)
    _cache[text] = (function, names)
    return function, names


def work_out(function, inputs):
    """The formula's value at each moment of its inputs' readings (lists of one length), NaN where it has none."""
    found = []
    for row in zip(*inputs):
        try:
            value = function(*row)
        except (ArithmeticError, ValueError, TypeError):
            value = NAN
        if isinstance(value, bool):
            value = float(value)
        found.append(float(value) if isinstance(value, (int, float)) and not isinstance(value, complex) else NAN)
    return found


def _finder(channels):
    """name -> channel: a channel is found by its key and by its name in any language, whatever their case and spaces;
    where two answer to one name, the one sampled most often."""
    found = {}
    for channel in sorted((c for c in channels if _count(c)), key=lambda c: (c.every_ms, -_count(c), c.id)):
        names = channel.names if isinstance(channel, ComputedChannel) else \
            channel._described.names if channel._described is not None else []
        for name in [channel.key] + list(names) + [channel.label]:
            found.setdefault(" ".join(str(name).split()).lower(), channel)
    return found


def check(log, formula, before=None):
    """What a formula gives over a log: {"samples", "min", "max"}, or {"missing": [names of channels the log does not
    have]}. ``before``: the number of a person's channel being changed, which may use only the channels listed before
    it. ValueError if the formula cannot be read."""
    function, names = parse(formula)
    channels = [channel for channel in log.channels if not (isinstance(channel, ComputedChannel) and channel.source == "custom"
                                                            and (before is None or channel.id >= before))]
    find = _finder(channels)
    used = [find.get(name.lower()) for name in names]
    missing = [name for name, channel in zip(names, used) if channel is None]
    if missing:
        return {"missing": missing}
    clock = _fastest(used)
    values = [value for value in work_out(function, [on_clock(clock, channel) for channel in used]) if value == value]
    answer = {"samples": len(values)}
    if values:
        answer.update(min=min(values), max=max(values))
    return answer


def clean_custom(given):
    """A person's channels as kept: each {"id", "name", "unit", "formula", "decimals"}; one whose formula cannot be read,
    or of a number or name taken before it, is left out."""
    kept, numbers, names = [], set(), set()
    for entry in (given if isinstance(given, list) else [])[:_MOST]:
        if not isinstance(entry, dict):
            continue
        name = " ".join(str(entry.get("name", "")).split())[:_NAME]
        unit = " ".join(str(entry.get("unit", "")).split())[:_UNIT]
        formula = " ".join(str(entry.get("formula", "")).split())
        try:
            number, decimals = int(entry.get("id")), int(entry.get("decimals", 2))
            parse(formula)
        except (TypeError, ValueError):
            continue
        if not name or name.lower() in names or number in numbers or number < FIRST_CUSTOM:
            continue
        numbers.add(number)
        names.add(name.lower())
        kept.append({"id": number, "name": name, "unit": unit, "formula": formula, "decimals": max(0, min(4, decimals))})
    return kept


def _taken_names():
    """The names (in every language) and keys of the channels FT Manager knows and of those worked out here."""
    taken = set()
    for channel in catalog.channels(catalog.NEWEST).values():
        taken.update(name.lower() for name in [channel.key] + channel.names)
    for label in ("Lambda error", "Estimated crank power", "Estimated wheel power", "Estimated crank torque",
                  "Crank power at best mixture and timing", "Estimated air flow", "Power lost to mixture",
                  "Power lost to timing", "Best timing"):
        taken.update(name.lower() for name in [label] + [i18n.words(code).get(label, label) for code in i18n.LANGUAGES if code != "en"])
    return taken


def change_custom(kept, channel=None, drop=None):
    """A person's channels with one added or changed (``channel``: {"id" (none for a new one), "name", "unit",
    "formula", "decimals"}) or dropped (``drop``: its number). ValueError saying what is wrong."""
    kept = [dict(entry) for entry in clean_custom(kept)]
    if drop is not None:
        return [entry for entry in kept if entry["id"] != int(drop)]
    if not isinstance(channel, dict):
        raise ValueError(tr("Say what the channel is: its name, unit and formula."))
    name = " ".join(str(channel.get("name", "")).split())
    if not name:
        raise ValueError(tr("The channel needs a name."))
    if len(name) > _NAME:
        raise ValueError(tr("A channel's name is %d letters at most.") % _NAME)
    if name.lower() in _taken_names():
        raise ValueError(tr("FT Manager or fttune has a channel called “%s”: give yours another name.") % name)
    unit = " ".join(str(channel.get("unit", "")).split())
    if len(unit) > _UNIT:
        raise ValueError(tr("A unit is %d letters at most.") % _UNIT)
    formula = " ".join(str(channel.get("formula", "")).split())
    parse(formula)
    try:
        decimals = max(0, min(4, int(channel.get("decimals", 2))))
    except (TypeError, ValueError):
        raise ValueError(tr("Decimals are a whole number from 0 to 4."))
    number = channel.get("id")
    if number is None:
        if len(kept) >= _MOST:
            raise ValueError(tr("There are %d channels of your own already: drop one first.") % _MOST)
        number = max([FIRST_CUSTOM - 1] + [entry["id"] for entry in kept]) + 1
    number = int(number)
    if any(entry["name"].lower() == name.lower() and entry["id"] != number for entry in kept):
        raise ValueError(tr("There is a channel of yours called “%s” already.") % name)
    entry = {"id": number, "name": name, "unit": unit, "formula": formula, "decimals": decimals}
    if any(old["id"] == number for old in kept):
        return [entry if old["id"] == number else old for old in kept]
    return kept + [entry]


def _custom(log, kept):
    """A person's channels this log has what for, each worked out on the clock of its fastest channel; one may use the
    channels before it."""
    found = []
    for entry in kept:
        try:
            function, names = parse(entry["formula"])
        except ValueError:
            continue
        find = _finder(log.channels + found)
        used = [find.get(name.lower()) for name in names]
        if any(channel is None for channel in used):
            continue
        clock = _fastest(used)
        values = work_out(function, [on_clock(clock, channel) for channel in used])
        found.append(ComputedChannel(entry["id"], values, clock.every_ms, "custom", entry["formula"], entry["name"],
                                     entry["unit"], entry["decimals"], formula=entry["formula"]))
    return found


_lock = threading.Lock()


def attach(log, kept=None, settings=None):
    """Put the channels worked out here among the log's own (LogFile.channels), worked out again only when a person's
    channels or the estimate's settings changed since. Where the log recorded a channel of FT Manager's math, its own
    stays."""
    kept, settings = clean_custom(kept or []), clean_power(settings)
    signature = json.dumps([kept, settings], sort_keys=True)
    with _lock:
        if getattr(log, "_computed", None) == signature:
            return log
        recorded = [channel for channel in log.channels if not isinstance(channel, ComputedChannel)]
        log.channels = recorded
        made = _ftmanager(log) + _estimate(log, settings) + _tune_tables(log)
        log.channels = recorded + made
        log.channels = recorded + made + _custom(log, kept)
        log._by_number = {}
        for channel in log.channels:
            log._by_number.setdefault(channel.id, channel)
        log._computed = signature
    return log
