"""FT Manager's log files (.ftml): what the ECU's datalogger recorded, as FT Manager saves it.

A log file is FT Manager's log object written out by .NET's BinaryFormatter and compressed
(DataloggerFile.SaveToBinary). It holds one list of readings per channel, already in the
channel's unit, how often each channel was sampled, and the tune that was in the ECU.

Time follows FT Manager: reading number i of a channel sampled every n milliseconds is at
(i + 1) * n / 1000 seconds, minus the log's "zero" (for a drag run, the launch).
Tests compare all of this against FuelTech's own loader.

FT Manager keeps what cut the engine as one channel for each cause (the rev limiter, the safe mode, ...), each
holding the per cent cut while its cause cuts and 0 otherwise. Here they are also seen as one: the cuts, each
reading with what caused it (CUTS, LogFile.cuts).

A cut by the safe mode does not say what set the safe mode off. An alert does, one whose action is what FT Manager
calls "Safe mode" (AlertActionsFlagsType.AlertTypeEnum.LimitaRPM), and the ECU notes an alert as an event: the
channel StatusEventIndex holds an event's number in the reading it came in (RealTimeStatusEvents.StatusEventEnum),
which FT Manager's log window lists beside the log (InfoStatusEventsCtrl). So a cut by the safe mode is told with
the events noted in the reading it began in (LogFile.cuts, "why"): what is recorded, not a conclusion drawn here.
"""
import datetime
import json
import math
import os
import re
import threading
import time
import zlib

from . import autotune, catalog, mapfile, nrbf
from .i18n import tr

_KINDS = ("analog", "digital", "cut", "gear")           # DataloggerChannel.ChannelValueTypeEnum
_LOG_CLASS = "FTManager_Bll.FTDatalogger.DataloggerFile"
_NOTES = ("Driver", "CarInfo", "Weight", "Track", "TrackTemp", "Comments", "MapInfo", "Temp", "Humidity", "BarPress",
          "AltPress", "DensityAlt", "CorrFactor")
_fixups = None
CUTS = "cuts"                           # what the cut channels together are called where a channel's number goes
_EVENTS = "StatusEventIndex"            # the channel of what the ECU noted: an event's number in its reading, else 0
_SAFE_MODE = "CUT_SECURE_MODE_RPM_Index"        # the channel of the cut the safe mode makes


# The lambda target the ECU sets (what autotune reads as its "target", session.AUTOTUNE_READS): measured in lambda
# like a sensor, but no sensor reads it, and it is never 9.99 for want of a measurement.
_SET_NOT_MEASURED = ("LambdaTargetIndex",)
EVERY = "every"                         # where bounds go: every reading counts, none is left out


def is_lambda_reading(described):
    """Whether a channel (catalog.Channel) is a lambda sensor's reading, as the one autotune corrects from
    (LambdaMF_Index): FT Manager measures it in lambda, over a lambda's range (from above zero, which leaves out
    offsets such as the flex fuel compensation and the "undefined" O2 channel), and the ECU does not set it."""
    return (described is not None and described.unit == "λ" and (described.minimum or 0) > 0
            and described.key not in _SET_NOT_MEASURED)


def reading_bounds(described, bounds=None, lambda_bounds=None):
    """The bounds a channel's readings are kept within where they are summed up over a table, as
    {"low", "high", "from"}: ``bounds`` as given ((low, high), either None for no bound), EVERY for every reading,
    or None: for a lambda reading autotune's lambda_min and lambda_max (``lambda_bounds``: the owner's, else autotune's
    defaults), since a lambda sensor reads up to 9.99 while it measures nothing (engine stopped with the ignition on,
    just after a cut), and nothing left out for any other channel."""
    if bounds == EVERY:
        return {"low": None, "high": None, "from": "every"}
    if bounds is not None:
        low, high = bounds
        if low is not None and high is not None and float(low) > float(high):
            raise ValueError(tr("The lowest reading kept (%g) is above the highest (%g).") % (float(low), float(high)))
        return {"low": None if low is None else float(low), "high": None if high is None else float(high), "from": "given"}
    if is_lambda_reading(described):
        low, high = lambda_bounds or (autotune.DEFAULTS["lambda_min"], autotune.DEFAULTS["lambda_max"])
        return {"low": float(low), "high": float(high), "from": "autotune"}
    return {"low": None, "high": None, "from": "every"}


def current_channel_number(number, file_version):
    """The number a channel has today, given the number an older log file used for it."""
    global _fixups
    if _fixups is None:
        with open(os.path.join(catalog.DATA, "log_fixups.json")) as fh:
            _fixups = json.load(fh)
    step = "before_31" if file_version < 31 else "before_34" if file_version < 34 else None
    return _fixups[step].get(str(number), number) if step else number


def _clock_time(raw):
    """A .NET date as BinaryFormatter writes it: 100 ns steps since year 1, the top two bits say which clock."""
    if not isinstance(raw, int):
        return None
    ticks = raw & 0x3FFFFFFFFFFFFFFF
    try:
        return datetime.datetime(1, 1, 1) + datetime.timedelta(microseconds=ticks // 10)
    except OverflowError:
        return None


class Channel:
    """One recorded channel: what it is, how often it was sampled, and its readings."""

    source = None                       # what worked it out (computed.py), for a channel the ECU did not record

    def __init__(self, number, kind, every_ms, values, shown, described):
        self.id, self.kind, self.every_ms, self.values, self.shown = number, kind, every_ms, values, shown
        self._described = described     # what is known of the channel (catalog.Channel), or None
        self.key = described.key if described else "Channel%d" % number
        self.unit = described.unit if described else ""
        self.decimals = described.decimals if described else 2
        self.hidden = bool(described.hidden) if described else False       # FT Manager's display list leaves it out

    @property
    def label(self):
        """What the channel is called, in the language of this request: a log is opened once and asked in many."""
        return self._described.label if self._described else tr("Channel %d") % self.id

    def time(self, index, zero_s):
        return (index + 1) * self.every_ms / 1000.0 - zero_s

    def _between(self, zero_s, start, end):
        """First and one-past-last reading between two moments."""
        step, count = self.every_ms / 1000.0, len(self.values)
        first = 0 if start is None else max(0, int(math.ceil((start + zero_s) / step - 1 - 1e-6)))
        last = count - 1 if end is None else min(count - 1, int(math.floor((end + zero_s) / step - 1 + 1e-6)))
        return first, max(first, last + 1)

    def stretch(self, zero_s, start=None, end=None, points=600):
        """The readings between two moments, thinned to at most ``points`` without losing peaks, and summed up."""
        first, stop = self._between(zero_s, start, end)
        values = self.values[first:stop]
        answer = {"id": self.id, "label": self.label, "unit": self.unit, "kind": self.kind, "every_ms": self.every_ms,
                  "samples": len(values), "seconds": [], "values": []}
        if not len(values):
            return answer
        total = 0.0
        for value in values:
            total += value
        answer.update(min=min(values), max=max(values))
        answer["mean"] = min(answer["max"], max(answer["min"], total / len(values)))     # adding up can overshoot by a hair
        moment = lambda index: round(self.time(first + index, zero_s), 4)
        if len(values) <= max(2, points):
            answer["seconds"] = [moment(i) for i in range(len(values))]
            answer["values"] = list(values)
            return answer
        buckets = max(1, points // 2)
        for bucket in range(buckets):                   # per stretch of time: its lowest and its highest, in order
            a, b = bucket * len(values) // buckets, (bucket + 1) * len(values) // buckets
            if a >= b:
                continue
            low = high = a
            for index in range(a, b):
                if values[index] < values[low]:
                    low = index
                if values[index] > values[high]:
                    high = index
            for index in sorted({low, high}):
                answer["seconds"].append(moment(index))
                answer["values"].append(values[index])
        return answer

    def describe(self):
        values = self.values
        answer = {"id": self.id, "label": self.label, "names": self._described.names if self._described else [self.label],
                  "key": self.key, "unit": self.unit, "kind": self.kind, "every_ms": self.every_ms, "samples": len(values),
                  "decimals": self.decimals, "shown": self.shown, "hidden": self.hidden}
        if len(values):
            answer.update(min=min(values), max=max(values))
        return answer


class LogFile:
    def __init__(self, path, data=None):
        """The log in the file at ``path``; or, given ``data``, the log in those bytes (``path`` then only names it)."""
        raw = data
        if raw is None:
            with open(path, "rb") as fh:
                raw = fh.read()
        try:
            root = nrbf.load(zlib.decompress(raw, -15))
        except (zlib.error, ValueError):
            raise ValueError(tr("%s is not an FT Manager log file (.ftml)") % path)
        if not isinstance(root, nrbf.Obj) or root.class_name != _LOG_CLASS:
            raise ValueError(tr("%s is not an FT Manager log file (.ftml)") % path)
        self.path = path
        # read out of an ECU's log memory (logmemory.py): a file fttune made says so where FT Manager writes its version,
        # and the Shelf knows it of the logs it keeps for that
        self.from_ecu = root.get("SW_Version") == "fttune"
        self.name = os.path.splitext(os.path.basename(path))[0]
        self.file_version = root.get("FileVersion") or 0
        self.software_version = root.get("SW_Version")
        self.zero_s = float(root.get("OffSetTime") or 0.0)
        self.run = (float(root.get("StartTime") or 0.0), float(root.get("EndTime") or 0.0))
        times = root.get("Times")
        self.ecu = times.get("EcuInfo") if times is not None else None
        self.recorded = _clock_time(times.get("DateSession")) if times is not None else None
        self.notes = {name: times.get(name) for name in _NOTES
                      if times is not None and isinstance(times.get(name), str) and times.get(name).strip()}
        known = catalog.channels(catalog.NEWEST)
        self.channels = []
        for entry in root.get("Channels") or []:
            number = current_channel_number(entry["ChannelType"], self.file_version)
            kind = _KINDS[entry["ChannelValueType"]] if 0 <= entry["ChannelValueType"] < len(_KINDS) else "analog"
            self.channels.append(Channel(number, kind, max(1, entry["SampleRate"]), entry["Values"] or [],
                                         bool(entry.get("Visible")), known.get(number)))
        self._by_number = {}
        for channel in self.channels:
            self._by_number.setdefault(channel.id, channel)
        text = root.get("AdjustSream") or (root.get("AdjustText") or "").encode("utf-8")
        self._tune_text, self._tune = text or None, None
        sampled = [c for c in self.channels if len(c.values)]
        self.start_s = min((c.time(0, self.zero_s) for c in sampled), default=0.0)
        self.end_s = max((c.time(len(c.values) - 1, self.zero_s) for c in sampled), default=0.0)
        self.duration_s = self.end_s - self.start_s
        self._combined = self._why = None

    @property
    def tune(self):
        """The map that was in the ECU when this was recorded, or None if the file does not carry a readable one."""
        if self._tune is None and self._tune_text:
            text, self._tune_text = self._tune_text, None
            for attempt in (text, re.sub(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]", b"", text)):
                try:
                    self._tune = mapfile.MapFile(self.path, text=attempt)
                    break
                except ValueError:
                    continue
        return self._tune

    def channel(self, number):
        return self._by_number.get(number)

    def _cut_readings(self):
        """The cut channels as one: (the channel they are timed by, or None when the log has none; for each of its
        readings (per cent, cause), the cause being the number of the cut channel that cut the most then, 0 for none).

        A cut that is the log's first reading and no more is left out. A log that begins with the engine running holds
        a cut word there that the next reading does not go on with (README, "Cuts"): no cut of the engine."""
        if self._combined is None:
            cut = [channel for channel in self.channels if channel.kind == "cut" and len(channel.values)]
            if not cut:
                self._combined = (None, [])
            else:
                clock = min(cut, key=lambda channel: (channel.every_ms, -len(channel.values)))
                readings = [(0.0, 0)] * len(clock.values)
                for channel in cut:
                    same = channel.every_ms == clock.every_ms
                    for index in range(len(clock.values)):
                        at = index if same else int(round((index + 1) * clock.every_ms / channel.every_ms)) - 1
                        value = channel.values[at] if 0 <= at < len(channel.values) else 0.0
                        if value > readings[index][0]:
                            readings[index] = (value, channel.id)
                if readings[0][1] and (len(readings) < 2 or readings[1][1] != readings[0][1]):
                    readings[0] = (0.0, 0)
                self._combined = (clock, readings)
        return self._combined

    def events(self, start=None, end=None):
        """What the ECU noted between two moments: [(seconds, the event's number)] for every reading of its event channel
        that holds one, as FT Manager's log window lists them. [] for a log without that channel."""
        noted = next((channel for channel in self.channels if channel.key == _EVENTS and len(channel.values)), None)
        if noted is None:
            return []
        first, stop = noted._between(self.zero_s, start, end)
        return [(round(noted.time(index, self.zero_s), 4), int(round(noted.values[index])))
                for index in range(first, stop) if noted.values[index]]

    def _reasons(self):
        """For every stretch the safe mode cut without a break: (seconds it began at, [numbers of the events noted in the
        reading it began in]); a stretch with no event there is left out. Where the two channels are not sampled alike,
        "the reading it began in" is every reading of the events that overlaps that reading of the cuts."""
        if self._why is None:
            clock, readings = self._cut_readings()
            noted = next((channel for channel in self.channels if channel.key == _EVENTS and len(channel.values)), None)
            safe = next((channel.id for channel in self.channels if channel.key == _SAFE_MODE), None)
            found = []
            if clock is not None and noted is not None and safe is not None:
                for index, (_, cause) in enumerate(readings):
                    if cause != safe or (index and readings[index - 1][1] == safe):
                        continue
                    at = (index + 1) * clock.every_ms                               # ms since the log began
                    low, high = (at - clock.every_ms) // noted.every_ms + 1, -(-(at + noted.every_ms) // noted.every_ms) - 1
                    numbers = []
                    for reading in range(max(1, low), min(len(noted.values), high) + 1):
                        number = int(round(noted.values[reading - 1]))
                        if number and number not in numbers:
                            numbers.append(number)
                    if numbers:
                        found.append((round(clock.time(index, self.zero_s), 4), numbers))
            self._why = found
        return self._why

    def cuts(self, start=None, end=None, points=600):
        """What cut the engine between two moments, as one series: {"id": "cuts", "label", "unit": "%", "kind": "cuts",
        "every_ms", "samples", "min", "max", "runs": [[from s, to s, cause, per cent]], "why": [{"s", "cause",
        "events", "names"}]}. A run is readings in a row of one cause and one per cent, from the moment of its first
        to one period after its last. When there are more runs than ``points`` they are thinned by stretches of time,
        each giving its highest per cent and the cause of it, from its first cut to its last: no cut is lost, however
        short. "why": for each cut by the safe mode that began there with events noted in that reading, the moment,
        the events' numbers and FT Manager's names for them."""
        clock, readings = self._cut_readings()
        answer = {"id": CUTS, "label": tr("Cuts"), "unit": "%", "kind": CUTS, "every_ms": clock.every_ms if clock else 0,
                  "samples": 0, "min": 0.0, "max": 0.0, "runs": [], "why": []}
        if clock is None:
            return answer
        first, stop = clock._between(self.zero_s, start, end)
        step = clock.every_ms / 1000.0
        runs = []
        for index in range(first, stop):
            percent, cause = readings[index]
            if not percent:
                continue
            begins = clock.time(index, self.zero_s)
            if runs and runs[-1][2] == cause and runs[-1][3] == percent and abs(runs[-1][1] - begins) < step / 2:
                runs[-1][1] = begins + step
            else:
                runs.append([begins, begins + step, cause, percent])
        slices = max(1, int(points) // 2)
        if len(runs) > slices:
            low, high = runs[0][0], runs[-1][1]
            width = (high - low) / slices or step
            merged = {}
            for run in runs:
                place = min(slices - 1, int((run[0] - low) / width))
                kept = merged.get(place)
                if kept is None:
                    merged[place] = list(run)
                else:
                    kept[1] = max(kept[1], run[1])
                    if run[3] > kept[3]:
                        kept[2], kept[3] = run[2], run[3]
            runs = [merged[place] for place in sorted(merged)]
        low = clock.time(first, self.zero_s) - 1e-6 if stop > first else 0.0
        high = clock.time(stop - 1, self.zero_s) + 1e-6 if stop > first else -1.0
        safe = next((channel.id for channel in self.channels if channel.key == _SAFE_MODE), None)
        answer.update(samples=stop - first, max=max((run[3] for run in runs), default=0.0),
                      runs=[[round(run[0], 4), round(run[1], 4), run[2], run[3]] for run in runs],
                      why=[{"s": moment, "cause": safe, "events": numbers, "names": [catalog.event_name(n) for n in numbers]}
                           for moment, numbers in self._reasons() if low <= moment <= high])
        return answer

    def cut_summary(self):
        """For each cause that cut the engine: {"cause" (its cut channel's number), "name" (FT Manager's), "seconds" it
        cut in all, "first_s" and "last_s" (when it first and last cut), "max" per cent, "why"}. "why": for the safe
        mode, FT Manager's names of the events the ECU noted as it began to cut, each once, in the order they first
        came; [] where it noted none, and for every other cause. Empty when nothing cut."""
        clock, readings = self._cut_readings()
        found = {}
        for index, (percent, cause) in enumerate(readings):
            if not percent:
                continue
            cut = found.get(cause)
            if cut is None:
                cut = found[cause] = {"cause": cause, "name": self.channel(cause).label, "readings": 0, "first": index,
                                      "max": percent, "why": []}
            cut["readings"] += 1
            cut["last"] = index
            cut["max"] = max(cut["max"], percent)
        safe = next((channel.id for channel in self.channels if channel.key == _SAFE_MODE), None)
        if safe in found:
            for _, numbers in self._reasons():
                for number in numbers:
                    name = catalog.event_name(number)
                    if name not in found[safe]["why"]:
                        found[safe]["why"].append(name)
        answer = [{"cause": cut["cause"], "name": cut["name"], "seconds": round(cut["readings"] * clock.every_ms / 1000.0, 3),
                   "first_s": round(clock.time(cut["first"], self.zero_s), 4),
                   "last_s": round(clock.time(cut["last"], self.zero_s), 4), "max": cut["max"], "why": cut["why"]}
                  for cut in found.values()]
        return sorted(answer, key=lambda cut: (cut["first_s"], cut["cause"]))

    def series(self, numbers, start=None, end=None, points=600):
        """For each channel number: its readings between two moments (seconds on the log's clock), thinned and summed up.
        "cuts" in place of a number: the cut channels as one (see cuts)."""
        answer = []
        for number in numbers:
            if number == CUTS:
                answer.append(self.cuts(start, end, points))
                continue
            channel = self.channel(number)
            if channel is None:
                raise KeyError(number)
            answer.append(channel.stretch(self.zero_s, start, end, points))
        return answer

    def on_table(self, parameter, number, start=None, end=None, bounds=None, lambda_bounds=None):
        """Where on one table of the log's own tune the engine was, and what a channel read there.

        For every reading of channel ``number`` (between two moments, if given): the values along the
        table's two axes at that moment, the cell nearest to them, and per visited cell how long the engine
        was there, how many readings within the bounds fell there and their lowest, mean and highest (None
        where none did), and how many were left out. The bounds are those of reading_bounds (``bounds``,
        ``lambda_bounds``); "bounds" and "left_out" in the answer say which and how many. KeyError if the log
        has no such table or channel; ValueError if this cannot be worked out for the table.
        """
        tune = self.tune
        if tune is None:
            raise ValueError(tr("this log does not carry a readable tune"))
        table = tune.table(parameter)
        if table is None:
            raise KeyError(parameter)
        kind = table.kind
        if table.empty or kind.row_channel is None or kind.column_channel is None:
            raise ValueError(tr("it is not known which measured values run along the axes of %s") % kind.title)
        what = self.channel(number)
        if what is None:
            raise KeyError(number)
        along = [self.channel(kind.row_channel), self.channel(kind.column_channel)]
        if along[0] is None or along[1] is None or not len(along[0].values) or not len(along[1].values):
            raise ValueError(tr("the log did not record what runs along the axes of %s") % kind.title)

        def at(channel, moment):                        # that channel's reading nearest to a moment
            index = int(round((moment + self.zero_s) * 1000.0 / channel.every_ms)) - 1
            return channel.values[min(len(channel.values) - 1, max(0, index))]

        kept = reading_bounds(what._described, bounds, lambda_bounds)
        below = float("-inf") if kept["low"] is None else kept["low"]
        above = float("inf") if kept["high"] is None else kept["high"]
        first, stop = what._between(self.zero_s, start, end)
        cells, left_out = {}, 0
        for index in range(first, stop):
            moment, value = what.time(index, self.zero_s), what.values[index]
            r, c = table.locate(at(along[0], moment), at(along[1], moment))
            seen = cells.setdefault((int(round(r)), int(round(c))), [0, 0.0, None, None, 0])
            if not below <= value <= above:
                seen[4] += 1
                left_out += 1
            elif not seen[0]:
                seen[:4] = [1, value, value, value]
            else:
                seen[0] += 1
                seen[1] += value
                seen[2] = min(seen[2], value)
                seen[3] = max(seen[3], value)
        axis = lambda channel, unit: {"id": channel.id, "label": channel.label, "unit": unit or channel.unit}
        return {
            "table": {"parameter": kind.parameter, "title": kind.title, "value_unit": kind.value_unit},
            "channel": {"id": what.id, "label": what.label, "unit": what.unit},
            "row_axis": axis(along[0], kind.row_unit), "column_axis": axis(along[1], kind.column_unit),
            "readings": stop - first, "bounds": kept, "left_out": left_out,
            "cells": [{"row": table.rows[i], "column": table.columns[j], "table_value": table.cells[i][j],
                       "readings": n, "left_out": out, "seconds": round((n + out) * what.every_ms / 1000.0, 3),
                       "min": low, "max": high,
                       "mean": min(high, max(low, total / n)) if n else None}      # adding up can overshoot by a hair
                      for (i, j), (n, total, low, high, out) in sorted(cells.items())],
        }

    def describe(self):
        tune = self.tune
        return {
            "name": self.name, "file": os.path.basename(self.path),
            "recorded": self.recorded.strftime("%Y-%m-%d %H:%M:%S") if self.recorded else None,
            "unit": self.ecu, "firmware": self.software_version,
            "start_s": round(self.start_s, 4), "end_s": round(self.end_s, 4), "duration_s": round(self.duration_s, 4),
            "run": [round(self.run[0], 4), round(self.run[1], 4)],
            "tune": tune.name if tune is not None else None,
            "notes": self.notes, "from_ecu": self.from_ecu, "cuts": self.cut_summary(),
            "channels_count": sum(1 for channel in self.channels if channel.source is None),      # those recorded
            "channels": [channel.describe() for channel in self.channels],
        }


# A log read out of an ECU is in a file called as ecu_title says, with its mark (logmemory.mark_of: what the log is
# known again by in the ECU's list) in brackets at the end, where the page does not show it: "Log 5, 2026-11-18 21h40
# [50484f23c9].ftml". Renamed, it keeps the mark. Those read out before 2026-11-18 are "<serial>-log5-<mark>.ftml".
_MARKED = re.compile(r"^(.*) \[([0-9a-f]{10})\]$")
_OLD_ECU = re.compile(r"^[0-9A-Za-z]+-log(\d+)-([0-9a-f]{10})$")
_NOT_IN_NAMES = '<>:"/\\|?*'                    # what no file name may hold on one of the systems fttune runs on
_KEPT_NAMES = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)$", re.IGNORECASE)     # names Windows keeps for itself
LONGEST_NAME = 120


def ecu_title(number, when=None):
    """What a log read out of an ECU is called until a person renames it: its number in the ECU, as FT Manager calls
    it, and when it was read out (a log holds no clock time of its own)."""
    return "Log %d, %s" % (number, time.strftime("%Y-%m-%d %Hh%M", time.localtime(when)))


def mark_in(file):
    """The mark of a log read out of an ECU that its file name carries, or None."""
    stem = file[:-5] if file.lower().endswith(".ftml") else file
    found = _MARKED.match(stem) or _OLD_ECU.match(stem)
    return found.group(2) if found else None


def title_of(file, modified=None):
    """What a log is called on the page: its file's name without ".ftml", and without the mark of a log read out of an
    ECU; one named the old way is called as a new one would be, by when its file was written (``modified``)."""
    stem = file[:-5] if file.lower().endswith(".ftml") else file
    old = _OLD_ECU.match(stem)
    if old:
        return ecu_title(int(old.group(1)), modified)
    marked = _MARKED.match(stem)
    return marked.group(1) if marked else stem


def fit_title(title):
    """A name a person gave a log, as its file can be called on every system fttune runs on: words with one space
    between them, no ".ftml" at the end. ValueError, with the reason, where it will not do."""
    title = " ".join((title or "").split())
    if title.lower().endswith(".ftml"):
        title = title[:-5].rstrip()
    if not title:
        raise ValueError(tr("A log needs a name."))
    if any(ch in _NOT_IN_NAMES or not ch.isprintable() for ch in title):
        raise ValueError(tr("A log's name cannot hold any of these: %s") % " ".join(_NOT_IN_NAMES))
    if title.startswith(".") or title.endswith(".") or _KEPT_NAMES.match(title):
        raise ValueError(tr("A log cannot be called “%s”.") % title)
    if len(title) > LONGEST_NAME:
        raise ValueError(tr("A log's name is %d letters at most.") % LONGEST_NAME)
    return title


class Shelf:
    """The log files of one folder, opened when asked for; beside them those read out of an ECU's own log memory
    (logmemory.py), which are in a folder of their own, and those handed over on the page."""

    def __init__(self, folder, keep=3, keep_added=8, ecu_folder=None):
        self.folder = os.path.abspath(folder) if folder else None
        self.ecu_folder = os.path.abspath(ecu_folder) if ecu_folder else None
        self._keep, self._open, self._lock = keep, [], threading.Lock()      # [(path, when changed, LogFile)]
        # [(file name, when, size, LogFile, from an ECU, the bytes it came as)]
        self._keep_added, self._added = keep_added, []

    def add(self, name, data, ecu=False):
        """Take in a log handed over as bytes (a file picked on the page, or a log read out of a simulated ECU, ``ecu``).
        ValueError if it is not a log.

        It is kept in memory under its file name, for as long as the app runs; only the last few are kept.
        """
        name = re.split(r"[\\/]", name or "")[-1].strip() or "log.ftml"
        if not name.lower().endswith(".ftml"):
            name += ".ftml"
        log = LogFile(name, data=data)
        log.from_ecu = log.from_ecu or bool(ecu)
        entry = (name, time.time(), len(data), log, bool(ecu), bytes(data))
        with self._lock:
            self._added = ([e for e in self._added if e[0] != name] + [entry])[-self._keep_added:]
        return {"file": name, "name": title_of(name), "bytes": len(data), "modified": entry[1], "added": True, "ecu": bool(ecu)}

    def title(self, name):
        """What the log with this file name is called on the page (title_of)."""
        try:
            log, path = self._where(name)
        except KeyError:
            return title_of(name)
        return title_of(name, os.path.getmtime(path) if path else None)

    def rename(self, name, title):
        """Call the log with this file name something else (fit_title): its file is renamed in its folder, keeping the
        mark of a log read out of an ECU at the end of the name; a log handed over is called so while fttune runs.
        Returns its entry as list() has it. KeyError if there is no such log; ValueError, with the reason, where the
        name will not do or the file cannot be renamed."""
        title = fit_title(title)
        log, path = self._where(name)
        if any(entry["name"].lower() == title.lower() and entry["file"] != name for entry in self.list()):
            raise ValueError(tr("There is a log called “%s” already.") % title)
        mark = mark_in(name)
        new = "%s%s.ftml" % (title, " [%s]" % mark if mark else "")
        if path is None:
            with self._lock:
                self._added = [(new,) + entry[1:] if entry[0] == name else entry for entry in self._added]
        else:
            target = os.path.join(os.path.dirname(path), new)
            try:
                if os.path.exists(target) and not os.path.samefile(target, path):
                    raise ValueError(tr("There is a log called “%s” already.") % title)
                os.rename(path, target)
            except OSError as exc:
                raise ValueError(tr("The log could not be renamed: %s") % (exc.strerror or exc))
            with self._lock:
                self._open = [entry for entry in self._open if entry[0] != path]
        return next(entry for entry in self.list() if entry["file"] == new)

    def has(self, name):
        """Whether there is a log with this file name."""
        try:
            self._where(name)
            return True
        except KeyError:
            return False

    def _found_in(self, folder, ecu, taken):
        found = []
        if folder and os.path.isdir(folder):
            for name in os.listdir(folder):
                path = os.path.join(folder, name)
                if name.lower().endswith(".ftml") and os.path.isfile(path) and name not in taken:
                    modified = os.path.getmtime(path)
                    found.append({"file": name, "name": title_of(name, modified), "bytes": os.path.getsize(path),
                                  "modified": modified, "added": False, "ecu": ecu})
        return found

    def list(self):
        """The log files on offer, newest first: file name, what the log is called on the page (title_of), size, when
        last changed, whether it was handed over, and whether it was read out of an ECU.

        Logs handed over come first; after them those read out of an ECU and the folder's own, newest first.
        """
        with self._lock:
            added = [{"file": entry[0], "name": title_of(entry[0]), "bytes": entry[2], "modified": entry[1], "added": True,
                      "ecu": entry[4]} for entry in reversed(self._added)]
        taken = {entry["file"] for entry in added}
        found = self._found_in(self.ecu_folder, True, taken)
        found += self._found_in(self.folder, False, taken | {entry["file"] for entry in found})
        return added + sorted(found, key=lambda entry: (-entry["modified"], entry["file"]))

    def data(self, name):
        """The bytes of the log with this file name, as they are: the file's, or those it was handed over as. KeyError
        if there is no such log."""
        entry, path = self._where(name, whole=True)
        if entry is not None:
            return entry[5]
        try:
            with open(path, "rb") as fh:
                return fh.read()
        except OSError:
            raise KeyError(name)

    def _where(self, name, whole=False):
        """(the log handed over with this name, or None; else the path of its file). KeyError if there is none.
        ``whole``: the shelf's whole entry for a log handed over, in place of the log."""
        with self._lock:
            for entry in self._added:
                if entry[0] == name:
                    return (entry if whole else entry[3]), None
        if not name or os.path.basename(name) != name or not name.lower().endswith(".ftml"):
            raise KeyError(name)
        for folder in (self.ecu_folder, self.folder):
            if folder and os.path.isfile(os.path.join(folder, name)):
                return None, os.path.join(folder, name)
        raise KeyError(name)

    def open(self, name):
        """The log with this file name. KeyError if there is no such log; ValueError if it is not a log."""
        log, path = self._where(name)
        if log is not None:
            return log
        changed = os.path.getmtime(path)
        with self._lock:
            for entry in self._open:
                if entry[0] == path and entry[1] == changed:
                    self._open.remove(entry)
                    self._open.append(entry)
                    return entry[2]
            log = LogFile(path)
            log.from_ecu = log.from_ecu or os.path.dirname(path) == self.ecu_folder
            self._open = [entry for entry in self._open if entry[0] != path][-(self._keep - 1):] + [(path, changed, log)]
            return log
