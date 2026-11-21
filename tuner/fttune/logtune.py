"""A log laid over the tune it was recorded on: where the engine was on a table at each moment, and what the log
says the main fuel table should hold.

A log file carries the tune of the map it was recorded on (logfile.LogFile.tune). A table of that tune whose axes
are measured values the log recorded (catalog.TableKind.row_channel, column_channel) can be followed along the log:
place() gives the path of the engine over it, how long it was in each cell, and beside it what the ECU recorded of
the same thing (the injection time beside the fuel table, the timing beside the ignition table, the lambda target
beside its table).

suggest() is Autotune after the drive: the log's readings are fed to Autotune's own controller (autotune.Tuner), with
Autotune's settings, and what it would give each cell of the main fuel table is what is suggested. Over a log the
controller is told two things more than live, which the ECU notes in a log itself: that something cut the engine,
and that fuel was added which the table does not hold (acceleration and post-start enrichment). Every reading is of
one and the same table, so a cell's evidence does not fade. Nothing is written by this module.

Two checks come with a suggestion. The sensor: a lambda that reads outside what can be believed for most of the log,
or the same value all through it, measures nothing. The tune: a log read out of an ECU carries the tune as it was
when the log was read out, not when it was recorded; where the recorded lambda target does not follow the tune's own
target table, the tune was changed in between, and what is suggested may not fit.
"""
import math

from . import autotune, catalog, features, screens
from .i18n import tr

FUEL, IGNITION = autotune.FUEL_TABLES, (46, 47)         # the main fuel and ignition tables, by MAP and by TPS
# what the ECU recorded of the thing a table holds: a table's parameter -> the channel's key (ours, not FT Manager's)
RECORDED = {42: "InjBankAIndex", 44: "InjBankAIndex", 46: "IgnAdvanceIndex", 47: "IgnAdvanceIndex",
            430: "LambdaTargetIndex", 439: "LambdaTargetIndex"}
# what a reading is made of, as autotune.Tuner.feed takes it: its name there, the channel's key (session.AUTOTUNE_READS)
READS = (("rpm", "RPMIndex"), ("map", "MAPIndex"), ("tps", "TPSIndex"), ("tps_rate", "DeltaTPS_Index"),
         ("lam", "LambdaMF_Index"), ("target", "LambdaTargetIndex"), ("correction", "LambdaCorrectionIndex"),
         ("temp", "EngineTempIndex"), ("pulse", "InjBankAIndex"))
# the ECU's own notes of fuel it adds that the table does not hold: switches, and the pulse it adds on acceleration
ENRICHING = ("FastInj_Digital_Index", "DecayInj_DigitalIndex", "PostStart_Digital_Index", "Inj_Fast_DecayIndex")
STEP_S = 0.04                           # the controller is fed a reading every so often, as it is from live packets
# The battery: its channel, and the table of the tune that holds a time by the battery's voltage for the primary
# injectors (FT Manager's "Battery voltage compensation - Primary"; that its columns are the battery's voltage is
# FT Manager's program's own word: catalog.ENTRY_CHANNELS). Outside the voltages that table covers the tune does not
# say what a pulse is made of.
BATTERY, DEAD_BY_VOLTAGE = "VBatIndex", "Inj_DeadTime_TableA"
# the sensor's check: the least share of the readings with the engine turning that has to be believable, and the
# least a working sensor moves (one that is not connected reads one value to the last digit; a working one never
# holds still that well, even on a steady engine)
BELIEVED_LEAST, MOVES_LEAST, TURNING_LEAST_S = 0.2, 0.005, 3.0
# the tune's check: the recorded target is off its table by more than this in more than that share of the readings
TARGET_OFF, TARGET_SHARE = 0.02, 0.15


def _at(channel, moment, zero_s):
    """That channel's reading nearest to a moment of the log."""
    index = int(round((moment + zero_s) * 1000.0 / channel.every_ms)) - 1
    return channel.values[min(len(channel.values) - 1, max(0, index))]


def _recorded(log, key):
    """The log's channel of this key, if it recorded any readings of it."""
    return next((channel for channel in log.channels if channel.key == key and len(channel.values)), None)


def _in_use(log):
    """A function saying whether a table of the log's own tune is in use, as the session says it of the tune on show:
    by FT Manager's rules for what it shows, then this project's (kept with the log)."""
    kept = getattr(log, "_tables_in_use", None)
    if kept is None:
        tune = log.tune
        view = screens.View(tune, tune.compat) if screens.data() is not None else None
        told = view is not None and view.found is not None

        def kept(kind):
            if told and view.table_use(kind)["in_use"] is False:
                return False
            ours = features.table_by_choice(tune, kind) if told else features.table(tune, kind)
            return not (ours is not None and ours["in_use"] is False)
        log._tables_in_use = kept
    return kept


def _axes(log, kind, table):
    """(the channel along the rows, or None for a table of one row; the channel along the columns); None where the
    log cannot be followed on this table."""
    rows = log.channel(kind.row_channel) if kind.row_channel is not None else None
    columns = log.channel(kind.column_channel) if kind.column_channel is not None else None
    if columns is None or not len(columns.values) or (len(table.rows) > 1 and (rows is None or not len(rows.values))):
        return None
    return (rows if len(table.rows) > 1 else None), columns


def _tune_of(log):
    if log.tune is None:
        raise ValueError(tr("this log does not carry a readable tune"))
    return log.tune


def main_tables(log):
    """{"fuel", "ignition", "target": the parameter of that main table of the log's tune, the one in use, or None}."""
    tune, in_use = _tune_of(log), _in_use(log)
    kinds = catalog.tables(tune.compat)

    def first(parameters):
        for parameter in parameters:
            kind, table = kinds.get(parameter), tune.table(parameter)
            if kind is not None and table is not None and not table.empty and in_use(kind):
                return parameter
        return None

    fuel = first(FUEL)
    return {"fuel": fuel, "ignition": first(IGNITION),
            "target": first((autotune.TARGETS[fuel],)) if fuel in autotune.TARGETS else None}


def tables(log):
    """The tables of the log's own tune it can be followed on: in use, and with the measured values along their axes
    recorded. [{"parameter", "title", "rows", "columns" (how many), "tab"}], the three main ones first ("tab":
    "fuel", "ignition" or "target"), then the others by name ("tab": None)."""
    tune, in_use = _tune_of(log), _in_use(log)
    tabs = {parameter: tab for tab, parameter in main_tables(log).items() if parameter is not None}
    found = []
    for parameter, kind in catalog.tables(tune.compat).items():
        table = tune.table(parameter)
        if table is None or table.empty or _axes(log, kind, table) is None:
            continue
        if parameter not in tabs and (parameter in catalog.MAIN_TABLES or not in_use(kind)):
            continue                            # a main table that is not the one in use, or a table that is off
        found.append({"parameter": parameter, "title": kind.title, "rows": len(table.rows), "columns": len(table.columns),
                      "tab": tabs.get(parameter)})
    order = {"fuel": 0, "ignition": 1, "target": 2}
    return sorted(found, key=lambda entry: (order.get(entry["tab"], 3), entry["title"].lower(), entry["parameter"]))


def _same_axis(a, b):
    return len(a) == len(b) and all(abs(x - y) < 1e-6 for x, y in zip(a, b))


def place(log, parameter, shown=None, start=None, end=None, points=600):
    """Where the engine was on one table along the log, between two moments (the whole log by default).

    ``shown``: that table of the tune on show, as the session gives it (session.table), or None. Where it has the
    rows and columns of the log's own, it is the table given, as it is now ("of": "now"), with the cells that held
    something else in the log's tune ("then": [[row, column, value]]); else the log's own is ("of": "log").
    {"table": the table as plain data, "of", "then", "recorded": {"id", "label", "unit"} of the channel the ECU
    recorded the same thing in, or None, "t", "row", "column": the path, up to ``points`` moments with the place on
    the table at each as fractions between cells, "value": that channel's reading at each (None without one),
    "cells": [[row, column, seconds]] for every cell the engine was nearest to}. KeyError for a table the log's
    tune does not have, ValueError where the log cannot be followed on it."""
    tune = _tune_of(log)
    table = tune.table(parameter)
    if table is None:
        raise KeyError(parameter)
    kind = table.kind
    axes = _axes(log, kind, table) if not table.empty else None
    if axes is None:
        raise ValueError(tr("the log did not record what runs along the axes of %s") % kind.title)
    rows, columns = axes
    clock = columns if rows is None or columns.every_ms <= rows.every_ms else rows
    first, stop = clock._between(log.zero_s, start, end)
    said = _recorded(log, RECORDED.get(parameter, ""))
    every = max(1, int(math.ceil((stop - first) / float(max(2, points)))))
    path, seconds, step = {"t": [], "row": [], "column": [], "value": [] if said is not None else None}, {}, clock.every_ms / 1000.0
    for index in range(first, stop):
        moment = clock.time(index, log.zero_s)
        r, c = table.locate(_at(rows, moment, log.zero_s) if rows is not None else table.rows[0], _at(columns, moment, log.zero_s))
        cell = (int(round(r)), int(round(c)))
        seconds[cell] = seconds.get(cell, 0.0) + step
        if (index - first) % every == 0:
            path["t"].append(round(moment, 4))
            path["row"].append(round(r, 3))
            path["column"].append(round(c, 3))
            if said is not None:
                path["value"].append(_at(said, moment, log.zero_s))
    described, of, then = table.describe(), "log", []
    if shown is not None and shown.get("key") == kind.key and _same_axis(shown["rows"], table.rows) \
            and _same_axis(shown["columns"], table.columns):
        of = "now"
        then = [[r, c, value] for r, line in enumerate(table.cells) for c, value in enumerate(line)
                if abs(shown["cells"][r][c] - value) * kind.value_scale >= 0.5]
        described = dict(described, cells=shown["cells"])
    return dict(path, table=described, of=of, then=then,
                recorded={"id": said.id, "label": said.label, "unit": said.unit} if said is not None else None,
                cells=[[r, c, round(spent, 3)] for (r, c), spent in sorted(seconds.items())])


def _sensor(log, lam, rpm, settings, start, end):
    """Whether the lambda the log recorded can be believed at all: {"ok", "low", "high" (of the believable readings),
    "believed": their share of the readings with the engine turning, "said": why not}."""
    first, stop = lam._between(log.zero_s, start, end)
    low, high, turning, believed = None, None, 0, 0
    for index in range(first, stop):
        moment, value = lam.time(index, log.zero_s), lam.values[index]
        if rpm is not None and _at(rpm, moment, log.zero_s) < 300:
            continue
        turning += 1
        if settings["lambda_min"] <= value <= settings["lambda_max"]:
            believed += 1
            low, high = (value if low is None else min(low, value)), (value if high is None else max(high, value))
    share = believed / float(turning) if turning else 0.0
    found = {"ok": True, "low": low, "high": high, "believed": round(share, 3), "said": None}
    if turning * lam.every_ms / 1000.0 < TURNING_LEAST_S:
        found.update(ok=False, said=tr("The engine hardly runs in this part of the log: there is nothing to read the "
                                       "mixture from."))
    elif share < BELIEVED_LEAST:
        found.update(ok=False, said=tr("The lambda recorded is outside what can be believed (%g to %g) for most of the "
                                       "log: the sensor is not connected, not warm, or not working.")
                     % (settings["lambda_min"], settings["lambda_max"]))
    elif high - low < MOVES_LEAST:
        found.update(ok=False, said=tr("The lambda recorded stays at %.2f all through the log: a sensor that works "
                                       "moves with the mixture.") % low)
    return found


def _battery(log, tune):
    """(the log's channel of the battery's voltage, the tune's table of what is added to a pulse for it), each None
    where there is none."""
    kind = next((kind for kind in catalog.tables(tune.compat).values() if kind.key == DEAD_BY_VOLTAGE), None)
    table = tune.table(kind.parameter) if kind is not None else None
    return _recorded(log, BATTERY), table if table is not None and not table.empty and len(table.columns) > 1 else None


def suggest(log, settings=None, start=None, end=None, shown=None, volts="covered"):
    """What the log says the main fuel table of its tune should hold, by Autotune's rules and settings (``settings``:
    as kept in the preferences), from the readings between two moments (the whole log by default).

    ``shown``: that table of the tune on show (session.table), or None. Where it is the same table still (the rows and
    columns of the log's own) and a cell of it holds something else than the log's tune, what is suggested is for
    what the cell holds now: the log's reading is taken as it would be with that much fuel (autotune.Tuner.holds_now),
    so a correction already in the table is not suggested again. Such a cell says "now" and "error_now".

    ``volts``: "covered" leaves out the readings taken with the battery at a voltage the tune's own compensation
    for it does not cover (below the first or above the last voltage of its table): what the ECU adds to a pulse or
    takes off it there is not the fuel table's doing, and the tune does not say what it should be. "all" counts
    them all the same. "voltage" in the answer: {"low", "high": the battery in the readings, "covered": [from, to]
    of the table, or None without one, "outside": the share of readings outside it, "edge": what the table adds
    to a pulse at its end that most of those lie beyond (ms; under 0: takes off), "counted": whether they were
    counted}. What the ECU does with a pulse beyond its table is not known here, and nothing says it.

    {"table": {"parameter", "title", "value_unit", "decimals"}, "load": "map" or "tps", "dead": {"ms", "from"},
    "sensor": see _sensor, "tune": {"ok", "said", "target_off"}: whether the log ran on this tune, as far as its
    recorded lambda target tells, "readings": how many the controller was fed, "used": the share of them it learnt
    from, "left_out": {gate: share} for what held the others back (autotune.GATES), "cells": [{"row", "column",
    "then": the cell in the log's tune, "seconds": of readings, "error": their mean error in per cent (above 0:
    lean), "to": the value suggested or None, "how": "measured", "guard" or "carried", "flags"}] for every cell
    with readings or a suggestion (and "now", "error_now" where the tune on show holds something else there),
    "error_before": the mean of the cells' errors, in per cent}.
    ValueError where the log has no tune, no main fuel table in use, or lacks a reading the rules cannot do without."""
    tune, uses = _tune_of(log), main_tables(log)
    if uses["fuel"] is None:
        raise ValueError(tr("the tune of this log has no main fuel table in use"))
    kinds = catalog.tables(tune.compat)
    kind, table = kinds[uses["fuel"]], tune.table(uses["fuel"])
    load = "map" if kind.column_channel == catalog.MAP else "tps"
    reads = {name: _recorded(log, key) for name, key in READS}
    for name, what in (("rpm", tr("engine speed")), (load, tr("MAP") if load == "map" else tr("TPS")), ("lam", tr("lambda"))):
        if reads[name] is None:
            raise ValueError(tr("the log did not record %s") % what)
    settings = autotune.clean({"mode": "propose"}, settings)
    if settings["dead_time"] != "ecu":
        dead = {"ms": float(settings["dead_time"]), "from": "fixed"}
    else:
        try:
            dead = {"ms": float(tune.setting(autotune.DEAD_TIME)), "from": "tune"}
        except (TypeError, ValueError):
            dead = {"ms": 0.0, "from": "unknown"}
    target = tune.table(uses["target"]) if uses["target"] is not None else None
    start = log.start_s if start is None else max(log.start_s, float(start))
    end = log.end_s if end is None else min(log.end_s, float(end))
    answer = {"table": {"parameter": kind.parameter, "title": kind.title, "value_unit": kind.value_unit,
                        "decimals": kind.decimals},
              "load": load, "dead": dead, "sensor": _sensor(log, reads["lam"], reads["rpm"], settings, start, end),
              "tune": {"ok": True, "said": None, "target_off": None}, "readings": 0, "used": 0.0, "left_out": {},
              "voltage": None, "cells": [], "error_before": None}
    if not answer["sensor"]["ok"]:
        return answer
    tuner = autotune.Tuner(table.rows, table.columns, table.cells, settings, dead=dead["ms"], step=1.0 / kind.value_scale,
                           target_table=target, load=load, fade=False)
    cut_clock, cuts = log._cut_readings()
    enriching = [channel for channel in (_recorded(log, key) for key in ENRICHING) if channel is not None]
    battery, by_voltage = _battery(log, tune)
    covered = (by_voltage.columns[0], by_voltage.columns[-1]) if battery is not None and by_voltage is not None else None
    seen_volts, outside = [], []
    zero, off, compared, fed, moment = log.zero_s, [], 0, 0, start
    while moment <= end + 1e-9:
        reading = {name: _at(channel, moment, zero) for name, channel in reads.items() if channel is not None}
        if battery is not None and reading["rpm"] >= 300:
            volt = _at(battery, moment, zero)
            seen_volts.append(volt)
            if covered is not None and not covered[0] - 1e-9 <= volt <= covered[1] + 1e-9:
                outside.append(volt)
                reading["voltage"] = volts != "all"
        if cut_clock is not None:
            index = int(round((moment + zero) * 1000.0 / cut_clock.every_ms)) - 1
            reading["cut"] = bool(cuts[min(len(cuts) - 1, max(0, index))][0])
        reading["enriching"] = any(_at(channel, moment, zero) > 0 for channel in enriching)
        tuner.feed(moment, reading)
        fed += 1
        # the tune's check, at the readings it learns from: the target the ECU recorded against the tune's own table
        said = reading.get("target")
        if target is not None and said is not None and 0.5 <= said <= 1.5 and tuner._now["gate"] == "ok":
            compared += 1
            off.append(abs(said - target.at(reading["rpm"], reading[load])))
        moment += STEP_S
    if seen_volts:
        above = sum(1 for volt in outside if covered is not None and volt > covered[1])
        answer["voltage"] = {"low": round(min(seen_volts), 2), "high": round(max(seen_volts), 2),
                             "covered": list(covered) if covered is not None else None,
                             "outside": round(len(outside) / float(len(seen_volts)), 4),
                             "edge": round(by_voltage.cells[0][-1 if 2 * above >= len(outside) else 0], 3) if outside else None,
                             "counted": volts == "all"}
    if compared >= 25:
        mean = sum(off) / len(off)
        answer["tune"]["target_off"] = round(mean, 4)
        if sum(1 for value in off if value > TARGET_OFF) > TARGET_SHARE * len(off):
            answer["tune"].update(ok=False, said=tr(
                "The lambda target recorded does not follow this tune's own target table (%.2f off on average). A log "
                "read out of an ECU carries the tune as it was when the log was read out: this one was changed after "
                "the log was recorded, and what is suggested here may not fit it.") % mean)
    percent = lambda error: round((math.exp(error) - 1.0) * 100.0, 2)
    # each cell's mean error as the log read it, before any of it is taken as read on what the table holds now
    read = {(r, c): percent(cell.s / cell.w) for r, line in enumerate(tuner._cells) for c, cell in enumerate(line) if cell.w > 0}
    if shown is not None and shown.get("key") == kind.key and _same_axis(shown["rows"], table.rows) \
            and _same_axis(shown["columns"], table.columns):
        tuner.holds_now(shown["cells"])
    due = tuner.proposals(moment + 60.0)
    errors = []
    for r, line in enumerate(tuner._cells):
        for c, cell in enumerate(line):
            suggested = due.get((r, c))
            if cell.seen <= 0 and suggested is None:
                continue
            error = read.get((r, c))
            if error is not None and cell.w >= settings["evidence_s"]:
                errors.append(abs(error))
            said = {"row": r, "column": c, "then": cell.base, "seconds": round(cell.seen, 2), "error": error,
                    "to": suggested[0] if suggested else None, "how": suggested[1] if suggested else None, "flags": cell.flags}
            if cell.outside:
                said.update(now=cell.now, error_now=percent(cell.s / cell.w) if cell.w > 0 else None)
            answer["cells"].append(said)
    answer.update(readings=fed, used=round(tuner._used / float(fed), 4) if fed else 0.0,
                  left_out={gate: round(count / float(fed), 4) for gate, count in sorted(tuner._rejected.items())},
                  error_before=round(sum(errors) / len(errors), 2) if errors else None)
    return answer
