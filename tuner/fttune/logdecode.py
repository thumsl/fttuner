"""A log out of an ECU's log memory made into FT Manager's log file (.ftml) here, the way FT Manager's log dialog does
it with its log converter for the ECU's map format and DataloggerFile.Save, without FuelTech's code.

Two steps, kept apart: decode() turns a log's bytes into channels, as FT Manager's log object holds them after its
log dialog read the log (Log); write() makes the file of such a log. log_file() does both, for logmemory.py.

What a log's bytes are (see demolog.py for the layout, and what was seen on a real ECU): 16-bit words, high byte first,
0x5555 where a page of 256 bytes begins left out; a header, then the samples. The header's layout depends on the map
format (Layout); from it come the channels: for each group of switches one channel for each switch in use (FT
Manager's numbers 5000 and up), for the cut channel one channel for each cause of a cut (7001 and up, each the per cent
cut while its cause cuts, 0 otherwise), and for each further channel one of its own, each word scaled as FT Manager
scales that channel (catalog.py; a few by the tune, see _scaling). Three listed channels hold switches too and become
channels of their own (Layout.flags). FT Manager then works out some channels from others (_derived), puts the
channels in its order (its group, then its place in the group), sets the zero of time at the last launch (the
moment the two-step was last let go of: _zero), and shows each channel as the tune's list of datalogger channels
says, or as FT Manager's own table of channels says where the tune's list leaves it out (data/log_channels.json, made
by tools/gen_logdecode.py; _display).

Map formats before 134 lay the samples out another way (FT Manager's converters for 126 to 133): those logs are
refused here, with the reason, rather than read wrongly. Checked against FuelTech's own code: tests/test_logdecode.py.
"""
import array
import datetime
import json
import math
import os
import sys
import zlib
import xml.etree.ElementTree as ET

from . import catalog, nrbf
from .i18n import later, tr

FIRST, LAST = 134, 189                  # the map formats read here; FT Manager has converters for 126 to 189
LOG_MARK, PAGE_MARK, PAGE = 0xAAAA, 0x5555, 256
FILE_VERSION = 39                       # what FT Manager 5.72 writes as its log files' version
NONE = 0xFFFF                           # FT Manager's channel number for "none": a kind it does not know becomes this
TOP = 24                                # engine speed: the channel FT Manager ends a log's first view at
TWO_STEP_VALIDATED = 5037               # the switch FT Manager takes the launch from
CUT_KIND = 117                          # the kind the cut channel has in map formats before 146, whatever the header says
DRIVESHAFT = 123                        # the driveshaft speed: shown divided by the tune's driveshaft ratio
IDLE_ACTUATOR = 100                     # not in use where the idle actuator is the electronic throttle

# The switches. Bit j of a group, counted from the word's highest bit (bit j is the word's bit 15 - j), is a channel
# of its own, kept only where the same bit of the group's word in the header is set: for each group, the channel of
# each bit, None for none. Group 1's bits 10 to 13 are the gear (always kept), group 4's bits 0 to 2 the traction
# control's table and bits 3 to 5 the active map: numbers, kept where their last bit is set in the header.
GEAR, TRACTION_TABLE, ACTIVE_MAP = 5010, 5046, 5047
GROUPS = [
    list(range(5000, 5010)) + [GEAR, None, None, None, 5011, 5012],
    list(range(5013, 5029)), list(range(5029, 5045)),
    [TRACTION_TABLE, None, None, ACTIVE_MAP, None, None] + list(range(5048, 5057)) + [None],
    list(range(5057, 5073)), list(range(5089, 5105)), list(range(5121, 5137)), list(range(5137, 5153)),
    list(range(5153, 5169)), list(range(5169, 5185)),
]
GROUP_KINDS = [116, 153, 174, 482, 513, 557, 597, 631, 679, 776]        # the channel numbers FT Manager gives the groups
# Listed channels that hold switches: (the listed channel's number, the channels of its bits 0, 1, ...), all kept
FLAG_SPARK, FLAG_SPARK_B, FLAG_DIAGNOSIS = 518, 658, 559
FLAG_BITS = {FLAG_SPARK: [5073, 5074, 5075], FLAG_SPARK_B: [5073, 5074, 5075], FLAG_DIAGNOSIS: list(range(5105, 5110))}
# FT Manager's numbers for the causes of a cut, from 1, and the channel each goes to
CUT_CHANNELS = list(range(7001, 7019))
# the switch channels whose "in use" FT Manager does not take from the tune's list of channels: all the groups' but
# the mechanical injection's nitrous switch (5072), which its own list has the other nitrous switch (5022) in place of
_ENABLE_KEPT = (set(range(5000, 5185)) - {5045, 5072} - set(range(5073, 5089)) - set(range(5105, 5121))) | set(CUT_CHANNELS)

_KINDS = {"analog": 0, "digital": 1, "cut": 2, "gear": 3}
_defaults = None


class Layout:
    """How a map format's log converter reads a log (FuelTech's Converter_N for N from 134 on)."""

    def __init__(self, compat):
        if compat < FIRST:
            raise ValueError(later(lambda: tr("the ECU's map format is %d: before map format %d a log's samples are laid "
                                              "out another way, which fttune does not read") % (compat, FIRST)))
        if compat > LAST:
            raise ValueError(later(lambda: tr("the ECU's map format is %d, newer than any fttune reads logs of (the newest "
                                              "is %d)") % (compat, LAST)))
        self.compat = compat
        self.groups = next(count for last, count in ((145, 3), (149, 4), (155, 5), (157, 6), (162, 8), (170, 9), (LAST, 10))
                           if compat <= last)
        self.odometer = compat >= 149                   # eight words of odometer and hour meter after the fourth
        self.cut_kind_given = compat >= 146             # before, the cut channel is always CUT_KIND
        self.cuts = 14 if compat <= 144 else 16 if compat <= 162 else 18
        # from 146 to 149 FT Manager samples the fourth group at the third group's period (and gives its switches the
        # fourth group's own)
        self.fourth_at_third = 146 <= compat <= 149
        self.flags = [kind for kind, since in ((FLAG_SPARK, 152), (FLAG_SPARK_B, 161), (FLAG_DIAGNOSIS, 158))
                      if compat >= since]
        # the channels worked out from others: from 171 on only those the tune's list of channels has
        self.derived_when_listed = compat >= 171
        self.derived = ([] if compat < 139 else ["driveshaft ratio", "speed difference", "input shaft by driveshaft",
                                                  "input shaft by speed"]
                        + (["clutch slip", "EGT average"] if compat >= 143 else [])
                        + (["total fuel flow", "fuel pressure difference"] if compat >= 152 else [])
                        + (["input shaft compensated"] if compat >= 158 else [])
                        + (["distance", "boost per fuel flow", "fuel flow per rpm"] if compat >= 171 else []))
        self.satellite = compat >= 189                  # latitude, longitude and distance from two words each


class Channel:
    """One channel of a log as FT Manager's log object holds it (DataloggerChannel)."""

    __slots__ = ("number", "kind", "period", "values", "enable", "visible", "min_auto", "max_auto", "colour", "smooth",
                 "group", "order", "maximum", "minimum", "fixed", "dividend", "divider", "offset", "raw")

    def __init__(self, number, period, kind="analog", values=None):
        self.number, self.period, self.kind = number, period, kind
        self.values = values if values is not None else []
        self.enable, self.visible, self.min_auto, self.max_auto = True, True, True, True
        self.colour, self.smooth, self.group, self.order = (0, 0, 0), 1, 0, 0
        self.maximum, self.minimum, self.fixed = 1.0, 0.0, False
        self.dividend = self.divider = 1.0
        self.offset = 0.0
        self.raw = None

    def time(self, index, zero):
        """FT Manager's time of reading ``index``, in seconds (DataloggerChannel.GetTime)."""
        step = self.period / 1000.0
        return step + step * index - zero

    def at(self, moment, zero):
        """The reading at a moment, between the two nearest as FT Manager works it out (InterpolateValue), or None."""
        step = self.period / 1000.0
        index = _round((moment - step + zero) / step)
        found = step + step * index - zero
        count = len(self.values)
        if found == moment:
            return self.values[index] if 0 <= index < count else None
        first, second = (index, index + 1) if found > moment else (index - 1, index)
        if first < 0 or second >= count:
            return None
        x0, x1 = self.time(first, zero), self.time(second, zero)
        y0, y1 = self.values[first], self.values[second]
        return y0 * (moment - x1) / (x0 - x1) + y1 * (moment - x0) / (x1 - x0)


class Log:
    """A log as FT Manager's log object holds it once its log dialog has read it (DataloggerFile)."""

    def __init__(self):
        self.version = self.slot = self.count = 0
        self.odometer = self.odometer_part = self.hours = self.hours_part = 0
        self.channels = []
        self.start, self.end, self.zero = 0.0, 10.0, 0.0
        self.words = 0


def _round(value):
    """A number to the nearest whole one, halves to the even one, as .NET's Convert.ToInt32 does."""
    return int(round(value))


def _divide(value, by):
    """value / by as .NET divides doubles: by 0 gives infinity, or NaN for 0 / 0."""
    if by:
        return value / by
    return math.nan if value == 0 or value != value else math.copysign(math.inf, value)


def words_of(raw):
    """A log's 16-bit words, high byte first, as signed numbers: the mark at the start of every page left out."""
    whole = len(raw) // 2 * 2
    words = array.array("h", raw[:whole])
    if sys.byteorder == "little":
        words.byteswap()
    marks = [at // 2 for at in range(0, whole, PAGE) if words[at // 2] == PAGE_MARK]
    if not marks:
        return words
    kept, last = array.array("h"), 0
    for mark in marks:
        kept.extend(words[last:mark])
        last = mark + 1
    kept.extend(words[last:])
    return kept


# ---- what the tune says ------------------------------------------------------------------------------------------

class _Tune:
    """The few settings of a tune the reading of a log depends on."""

    def __init__(self, tune):
        self.tune = tune

    def text(self, path, default=""):
        found = self.tune.setting(path)
        return default if found is None or found == "" else found

    def number(self, path, default=0.0):
        try:
            return float(self.text(path, default))
        except ValueError:
            return default

    def numbers(self, path):
        node = self.tune._root.find(path)
        return [float(item.text) for item in node] if node is not None else []

    def listed(self):
        """The tune's list of datalogger channels: {channel number: its settings}, the first of a number counting."""
        found, names = {}, {channel.key: number for number, channel in catalog.channels(catalog.NEWEST).items()}
        for item in self.tune._root.findall("Datalogger/FTManagerChannels/FTManagerChannelConfig"):
            fields = {child.tag: (child.text or "").strip() for child in item}
            number = names.get(fields.get("ChannelID"))
            if number is None or number in found:
                continue
            flag = lambda name, default: fields[name] == "true" if name in fields else default
            whole = lambda name, default: int(fields[name]) if name in fields else default
            real = lambda name, default: float(fields[name]) if name in fields else default
            found[number] = {"enable": flag("Enable", True), "visible": flag("Visible", True),
                             "min_auto": flag("MinAuto", True), "max_auto": flag("MaxAuto", True),
                             "colour": (whole("ColorR", 0), whole("ColorG", 0), whole("ColorB", 0)),
                             "smooth": whole("Smooth", 1), "group": whole("Group", 0), "order": whole("Order", 0),
                             "max": real("MaxValue", 1.0), "min": real("MinValue", 0.0), "fix_scale": flag("FixScale", False)}
        return found


# ---- scaling -----------------------------------------------------------------------------------------------------

# Channels FT Manager scales by the tune (MeasureValueUtils.GetMeasureValue with a tune): the inputs of custom
# sensors by their input's divider, and the fuel flows by how many decimals the tune gives them. By FT Manager's names.
_FLOWS = {      # (bank, divisors for 0, 1 and 2 decimals)
    "a": ("Config/AuxOutFlags2/Inj_BankA_FuelFlow_DecQtty", (1.0, 10.0, 100.0)),
    "b": ("Config/AuxOutFlags2/Inj_BankB_FuelFlow_DecQtty", (1.0, 10.0, 100.0)),
    "a+": ("Config/AuxOutFlags2/Inj_BankA_FuelFlow_DecQtty", (10.0, 100.0, 1000.0)),
    "b+": ("Config/AuxOutFlags2/Inj_BankB_FuelFlow_DecQtty", (10.0, 100.0, 1000.0)),
}
_FLOW_CHANNELS = dict(
    [("FuelFlowCil%dBankAIndex" % n, "a") for n in range(1, 13)] + [("FuelFlowCil%dBankBIndex" % n, "b") for n in range(1, 13)]
    + [("FuelFlowBankAIndex", "a"), ("FlowNitroEnrichByPWM_AIndex", "a"), ("FuelFlowTotal_Math", "a"), ("FlowBankA", "a"),
       ("FuelFlowBankBIndex", "b"), ("FlowNitroEnrichByPWM_BIndex", "b"), ("FlowBankB", "b"),
       ("FuelFlowProNitroIndex", "a+"), ("FlowProNitro", "a+"), ("FuelFlowProNitro_B_Index", "b+")])
_FLOWS_SINCE = 137                      # tunes of older map formats give every fuel flow one decimal


def _scaling(number, compat, tune):
    """How a raw word of a channel becomes its value: (divisor, multiplier, negatives as 0)."""
    known = catalog.channels(compat).get(number)
    if known is None:
        return 1.0, 1.0, False
    custom = known.key[len("CustomData"):-len("Index")] if known.key.startswith("CustomData") else None
    if custom and custom.isdigit():
        return tune.number("IOSensors/Config_In_%s/SensorDivider" % custom, 0.0), 1.0, False
    bank = _FLOW_CHANNELS.get(known.key)
    if bank is not None:
        if tune.number("Versao_COMPAT") < _FLOWS_SINCE:
            return 10.0, 1.0, False
        path, divisors = _FLOWS[bank]
        decimals = tune.number(path)
        return divisors[2] if decimals == 2 else divisors[1] if decimals == 1 else divisors[0], 1.0, False
    if known.factor < 1:
        return float(round(1 / known.factor)), 1.0, known.floor
    return 1.0, known.factor, known.floor


def _scaled(raw, scaling):
    by, times, floor = scaling
    # FT Manager reads these as unsigned: a negative word becomes 0 there, which is what the .NET the harness runs on
    # gives; what FT Manager on Windows gives there is not known (an older .NET may wrap it to 65536 less than it)
    if floor:
        if by != 1.0:
            return [0.0 if word < 0 else word / by for word in raw]
        return [0.0 if word < 0 else float(word) for word in raw]
    if by == 0.0:
        return [_divide(float(word), 0.0) for word in raw]
    if by != 1.0:
        return [word / by for word in raw]
    if times != 1.0:
        return [word * times for word in raw]
    return [float(word) for word in raw]


def _short(value):
    """A value back to the 16 bits it holds (.NET's Convert.ToInt16); ValueError where FuelTech's code fails."""
    if value != value or not -32768.5 <= value < 32767.5:
        raise ValueError(later(lambda: tr("a channel of switches in the log holds %r, which is no 16-bit word (FT Manager "
                                          "does not read such a log either)") % value))
    return _round(value) & 0xFFFF


# ---- decoding ----------------------------------------------------------------------------------------------------

def decode(raw, compat, tune):
    """The log in ``raw`` (its bytes as the memory holds them) as FT Manager's log dialog makes it with ``tune`` (a
    mapfile.MapFile) for an ECU of map format ``compat``. ValueError, with the reason, when it is not a log this reads."""
    layout = Layout(int(compat))
    facts = _Tune(tune)
    words = words_of(raw)
    if len(words) < 4 or words[0] != LOG_MARK - 0x10000:
        raise ValueError(later(lambda first=words[0] & 0xFFFF if words else 0: tr("the bytes do not begin as a log does "
                                                                                 "(0x%04X)") % first))
    log = Log()
    log.words = len(words)
    log.version, log.slot, log.count = words[1], words[2], words[3]
    at = 4
    need = lambda count: _need(words, at, count)
    if layout.odometer:
        need(8)
        pair = lambda index: ((words[index] & 0xFFFF) << 16) | (words[index + 1] & 0xFFFF)
        log.odometer, log.odometer_part, log.hours, log.hours_part = (pair(at + 2 * n) for n in range(4))
        at += 8
    need(2 * layout.groups + 2)
    groups = []                         # (header word of the switches in use, the group's own period, its channel)
    for index in range(layout.groups):
        mask, period = words[at + 2 * index] & 0xFFFF, words[at + 2 * index + 1]
        groups.append((mask, period, Channel(GROUP_KINDS[index], period)))
    if layout.fourth_at_third:
        groups[3][2].period = groups[2][1]
    at += 2 * layout.groups
    known = catalog.channels(layout.compat)
    kind_of = lambda word: word if 0 <= word < NONE and word in known else NONE
    cut = Channel(kind_of(words[at]) if layout.cut_kind_given else CUT_KIND, words[at + 1])
    at += 2
    listed = []
    for _ in range(layout.groups + 1, log.count):
        need(2)
        channel = Channel(kind_of(words[at]), words[at + 1])
        if channel.period == 0:
            raise ValueError(later(lambda number=len(listed) + 1: tr("channel %d of the log says it is sampled every 0 ms "
                                                                     "(FT Manager does not read such a log either)")
                                   % number))
        listed.append(channel)
        at += 2
    channels = [entry[2] for entry in groups] + [cut] + listed
    ordered = sorted(channels, key=lambda channel: channel.period)      # a stable sort, as FT Manager's
    _deal(ordered, words[at:])
    for channel in channels:
        channel.values = _scaled(channel.raw, _scaling(channel.number, layout.compat, facts))
    log.channels = ordered
    _end(log)
    log.channels += _cuts(cut, layout)
    for (mask, period, carrier), bits in zip(groups, GROUPS):
        log.channels += _switches(carrier, mask, period, bits)
    pseudo = {id(entry[2]) for entry in groups} | {id(cut)}
    log.channels = [channel for channel in log.channels if id(channel) not in pseudo]
    for kind in layout.flags:
        found = next((channel for channel in log.channels if channel.number == kind), None)
        if found is not None:
            log.channels += _switches(found, None, found.period, FLAG_BITS[kind])
            log.channels.remove(found)
    defaults = _channel_defaults()
    for channel in log.channels:
        default = _default(channel.number, defaults)
        channel.group, channel.order = default["group"], default["order"]
    listed_in_tune = facts.listed()
    log.channels += _derived(log, layout, facts, listed_in_tune, defaults)
    log.channels.sort(key=lambda channel: (channel.group, channel.order))
    _zero(log)
    _display(log, facts, listed_in_tune, defaults)
    for channel in log.channels:
        channel.raw = None
    return log


def _need(words, at, count):
    if at + count > len(words):
        raise ValueError(later(lambda count=len(words): tr("the log ends in its header (%d words of it are there)") % count))


def _deal(ordered, samples):
    """Hand the samples out: for each millisecond from 1 to 1000, again and again, one word to each channel whose
    period divides it, in the order of their periods."""
    schedule = [index for ms in range(1, 1001) for index, channel in enumerate(ordered)
                if channel.period and math.fmod(ms, channel.period) == 0]
    if not schedule:
        if len(samples):
            raise ValueError(later(lambda: tr("no channel of the log is sampled at a period of 1 to 1000 ms (FT Manager "
                                              "would never end reading it)")))
        for channel in ordered:
            channel.raw = []
        return
    places = [[] for _ in ordered]
    for place, index in enumerate(schedule):
        places[index].append(place)
    every = len(schedule)
    for channel, own in zip(ordered, places):
        columns = [samples[place::every] for place in own]
        if len(columns) == 1:
            channel.raw = columns[0]
            continue
        raw = [0] * sum(len(column) for column in columns)
        for offset, column in enumerate(columns):
            raw[offset::len(columns)] = column
        channel.raw = raw


def _end(log):
    """Where FT Manager ends a log's first view (LocateEndTime): at most 10 s, or where engine speed's readings end
    when counted as many as the first channel's."""
    top = next((channel for channel in log.channels if channel.number == TOP), None)
    if top is not None:
        end = top.time(len(log.channels[0].values) - 1, log.zero)
        if end < log.end:
            log.end = end


def _cuts(cut, layout):
    """The cut channel's words as one channel for each cause: the per cent while that cause cuts, 0 otherwise."""
    causes, percents = [], []
    for value in cut.values:
        if value > 65535.0 or value < 0.0:
            value = 0.0
        if value != value:
            raise ValueError(later(lambda: tr("the log's channel of cuts holds a value that is no 16-bit word (FT Manager "
                                              "does not read such a log either)")))
        word = _round(value)
        causes.append(word >> 8)
        percents.append(float(word & 0xFF))
    made = []
    defaults = _channel_defaults()
    for cause, number in enumerate(CUT_CHANNELS[:layout.cuts], 1):
        values = [percent if found == cause else 0.0 for found, percent in zip(causes, percents)]
        channel = Channel(number, cut.period, "cut", values)
        channel.enable = defaults["table"].get(number, {}).get("enabled", False) and any(value > 0 for value in values)
        made.append(channel)
    return made


def _switches(carrier, mask, period, bits):
    """The channels of a word of switches: for each bit that has a channel and is in use (all, without ``mask``)."""
    words = [_short(value) for value in carrier.values]
    made = []
    for bit, number in enumerate(bits):
        if number is None:
            continue
        if number == GEAR:
            values = [-1.0 if (word >> 2) & 15 == 15 else float((word >> 2) & 15) for word in words]
            kind, used = "gear", True
        elif number == TRACTION_TABLE:
            values, kind, used = [float((word >> 13) & 7) for word in words], "gear", mask >> 13 & 1
        elif number == ACTIVE_MAP:
            values, kind, used = [float(((word >> 10) & 7) + 1) for word in words], "gear", mask >> 10 & 1
        else:
            shift = 15 - bit
            values, kind = [float((word >> shift) & 1) for word in words], "digital"
            used = True if mask is None else mask >> shift & 1
        if used:
            made.append(Channel(number, period, kind, values))
    return made


def _zero(log):
    """FT Manager's zero of time (LocateStartTime): where the two-step was last validated, if the log has that switch."""
    launch = next((channel for channel in log.channels if channel.number == TWO_STEP_VALIDATED), None)
    if launch is None:
        return
    zero, on = 0.0, False
    for index, value in enumerate(launch.values):
        if value == 1.0 and not on:
            zero, on = launch.time(index, log.zero), True
        elif value == 0.0:
            on = False
    log.zero = zero
    if zero > 0.0:
        log.start = -1.0
    _end(log)


# ---- how each channel is shown -----------------------------------------------------------------------------------

def _channel_defaults():
    global _defaults
    if _defaults is None:
        path = os.path.join(catalog.DATA, "log_channels.json")
        try:
            with open(path) as fh:
                data = json.load(fh)
        except OSError:
            raise ValueError(later(lambda: tr("fttune/data/log_channels.json is missing: make it with "
                                              "tools/gen_logdecode.py (it needs FT Manager unpacked here, dotnet and the "
                                              "harness)")))
        _defaults = {"map_word": data["map_word"], "runs": data["runs"],
                     "products": {int(number): name for number, name in data["products"].items()},
                     "variations": {int(number): name for number, name in data["variations"].items()},
                     "channels": {int(number): entry for number, entry in data["channels"].items()},
                     "table": {entry["id"]: entry for entry in catalog._load("measures.json")["measures"]}}
    return _defaults


def _default(number, defaults):
    """What FT Manager's own table of channels says of one (MeasureTypeTableConfig), as its log dialog uses it."""
    found = defaults["channels"].get(number)
    if found is not None:
        return found
    table = defaults["table"].get(number, {})
    if "group" in table:                # one seen in no made-up log: its table entry, and the smoothing every channel has
        return {"visible": table["visible"], "enable": table["enabled"], "smooth": 1, "group": table["group"],
                "order": table["order"], "min": float(table["min"]), "max": float(table["max"]), "fix_scale": False,
                "min_auto": True, "max_auto": True, "colour": None}
    return {"visible": False, "enable": False, "smooth": 1, "group": 7, "order": 255, "min": -32768.0, "max": 32767.0,
            "fix_scale": False, "min_auto": True, "max_auto": True, "colour": None}


_RPM_TOPS = ("RPMIndex", "DriveShaftRPMIndex", "InputShaftRPMIndex", "RPM2Index", "DisplayRPMIndex", "CamSyncSensorRPMIndex",
             "FlywheelRPMIndex", "Intermed_InputShaftRPM_1_Index", "Intermed_InputShaftRPM_2_Index",
             "Rpm_InputshaftBySpeed_Math", "Rpm_InputshaftByDriveShaft_Math")
_PRESSURE_TOPS = ("MAPIndex", "EGate_MapTarget_Index")
_WASTEGATE_TOPS = {"WstgtCtrl_Pressure_InputIndex": "", "WstgtCtrl_TargetIndex": "",
                   "WstgtCtrl2_Pressure_InputIndex": "2", "WstgtCtrl2_TargetIndex": "2"}


def _top(number, default, facts):
    """The top of a channel's scale where FT Manager takes it from the tune (GetMeasureMaxValue)."""
    known = catalog.channels(catalog.NEWEST).get(number)
    key = known.key if known else ""
    if key in _RPM_TOPS:
        return facts.number("Config/MaxRPM")
    if key in _PRESSURE_TOPS:
        return facts.number("Config/MaxPress")
    if key in _WASTEGATE_TOPS:
        which = _WASTEGATE_TOPS[key]
        if facts.text("Config/Wstgt%sFlags/SystemPressure" % which) == "CO2":
            return facts.number("Config/Wstgt%s_Co2Bottle_Press" % which)
        return facts.number("Config/MaxPress")
    return default


def _colour(number):
    """A dark colour of a channel's own, where FT Manager makes one up at random each time."""
    seed = (number * 2654435761) & 0xFFFFFFFF
    while True:
        seed = (seed * 1103515245 + 12345) & 0x7FFFFFFF
        colour = (seed >> 3 & 0xFF, seed >> 11 & 0xFF, seed >> 19 & 0xFF)
        if max(colour) + min(colour) < 255:
            return colour


def _display(log, facts, listed, defaults):
    """How FT Manager shows each channel (DataloggerFile.LoadIdeSettings): as the tune's list says, else as its own
    table does. Whether a channel is in use stays as the log said it for the switches and the cuts."""
    etps = facts.text("Config/IdleFlags/ActuatorType") == "ETPS"
    ratio = facts.number("Config/DriveShaftRatio")
    for channel in log.channels:
        config = listed.get(channel.number)
        if config is None:
            default = _default(channel.number, defaults)
            config = dict(default, max=_top(channel.number, default["max"], facts),
                          colour=tuple(default["colour"]) if default["colour"] else _colour(channel.number))
            if channel.number == IDLE_ACTUATOR and etps:
                config["enable"] = False
        channel.visible, channel.colour, channel.smooth = config["visible"], tuple(config["colour"]), config["smooth"]
        channel.group, channel.order = config["group"], config["order"]
        channel.min_auto, channel.max_auto = config["min_auto"], config["max_auto"]
        channel.maximum, channel.minimum, channel.fixed = float(config["max"]), float(config["min"]), config["fix_scale"]
        if channel.number not in _ENABLE_KEPT:
            channel.enable = config["enable"]
        if channel.number == DRIVESHAFT:
            channel.dividend = channel.divider = ratio


# ---- channels worked out from others -----------------------------------------------------------------------------

_DERIVED_NUMBERS = {"driveshaft ratio": 65532, "speed difference": 65519, "input shaft by driveshaft": 65527,
                    "input shaft by speed": 65526, "clutch slip": (65518, 65513), "EGT average": 65517,
                    "total fuel flow": 65516, "fuel pressure difference": 65515, "input shaft compensated": 65510,
                    "distance": 65528, "boost per fuel flow": 65511, "fuel flow per rpm": 65512}
_EGTS = set(range(206, 225))            # every cylinder's EGT, both banks' and the exhaust's
_N = {"rpm": 24, "map": 1, "fuel pressure": 5, "driveshaft": 123, "input shaft": 124, "flywheel": 556, "gear": 125,
      "speed 1": 19, "speed 2": 20, "traction": 365, "drag": 366, "front left": 367, "front right": 368,
      "rear left": 369, "rear right": 370, "flow a": 351, "flow b": 352, "flow total": 524, "pump a": 520, "pump b": 521}
_SATELLITE = [(65509, 1082, 1083, 1000000.0), (65508, 1084, 1085, 1000000.0), (65507, 1096, 1097, 10.0)]


def _derived(log, layout, facts, listed, defaults):
    """The channels FT Manager works out from others (its log converter's InsertMathChannels), in its order."""
    made = []
    present = lambda number: next((channel for channel in log.channels + made if channel.number == number), None)

    def add(number, period, values, group=None, order=None):
        channel = Channel(number, period, "analog", values)
        default = _default(number, defaults)
        channel.group = default["group"] if group is None else group
        channel.order = default["order"] if order is None else order
        made.append(channel)

    if layout.satellite:
        for number, high, low, divider in _SATELLITE:
            hi, lo = present(high), present(low)
            if hi is not None and lo is not None:
                count = min(len(hi.values), len(lo.values))
                add(number, hi.period, [_satellite(hi.values[i], lo.values[i]) / divider for i in range(count)])
    for name in layout.derived:
        numbers = _DERIVED_NUMBERS[name]
        if layout.derived_when_listed and not any(number in listed for number in
                                                  (numbers if isinstance(numbers, tuple) else (numbers,))):
            continue
        if not layout.derived_when_listed:
            if name == "input shaft by driveshaft" and present(_N["input shaft"]):
                continue
            if name == "input shaft by speed" and (present(_N["input shaft"]) or present(65527)):
                continue
        try:
            _derive(name, log, facts, present, add)
        except _NotMade:
            continue
    return made


class _NotMade(Exception):
    """FT Manager's code for a worked-out channel failed or found what it needs missing: it leaves the channel out."""


def _satellite(high, low):
    high = max(-32768, min(32767, _round(high)))
    low = max(-32768, min(32767, _round(low))) & 0xFFFF
    value = (high << 16) | low
    return float(value)


def _gear_ratio(facts, gear):
    """The tune's ratio of a gear (1 to 10), 0 for any other; _NotMade where the tune has fewer gears listed."""
    if not 1 <= gear <= 10:
        return 0.0
    ratios = facts.numbers("Config/GearSpeedRatio_NEW")
    if gear > len(ratios):
        raise _NotMade()
    return ratios[gear - 1]


def _derive(name, log, facts, present, add):
    zero = log.zero
    if name == "driveshaft ratio":
        rpm, shaft = present(_N["rpm"]), present(_N["driveshaft"])
        if rpm is None or shaft is None:
            raise _NotMade()
        values = []
        for index, speed in enumerate(rpm.values):
            other = shaft.at(rpm.time(index, zero), zero)
            values.append(speed / other if other is not None and speed > 0.0 and other > 0.0 else 0.0)
        add(65532, rpm.period, values)
    elif name == "speed difference":
        first = present(_N["traction"]) or present(_N["speed 1"])
        second = present(_N["drag"]) or present(_N["speed 2"])
        if first is None or second is None:
            raise _NotMade()
        values = []
        for index, speed in enumerate(first.values):
            other = second.at(first.time(index, zero), zero)
            values.append(speed - other if other is not None else 0.0)
        add(65519, first.period, values)
    elif name == "input shaft by driveshaft":
        gear = present(GEAR) or present(_N["gear"])
        shaft = present(_N["driveshaft"])
        if gear is None or shaft is None:
            raise _NotMade()
        values = []
        for index, speed in enumerate(shaft.values):
            which = gear.at(shaft.time(index, zero), zero)
            ratio = _gear_ratio(facts, _round(which)) if which is not None else 0.0
            values.append(speed * ratio if ratio != 0.0 else 0.0)
        add(65527, shaft.period, values)
    elif name == "input shaft by speed":
        gear = present(GEAR) or present(_N["gear"])
        speed_channel = present(_N["traction"]) or present(_N["speed 1"])
        if gear is None or speed_channel is None:
            raise _NotMade()
        diameter = _wheel(facts)
        if diameter == 0.0:
            raise _NotMade()
        shaft_ratio = facts.number("Config/DriveShaftRatio")
        values = []
        for index, speed in enumerate(speed_channel.values):
            turns = speed / 3.6 / (diameter * math.pi) * 60.0
            which = gear.at(speed_channel.time(index, zero), zero)
            ratio = _gear_ratio(facts, _round(which)) if which is not None else 0.0
            values.append(turns * (shaft_ratio * ratio) if ratio != 0.0 else 0.0)
        add(65526, speed_channel.period, values)
    elif name == "clutch slip":
        engine = present(65514) or present(_N["flywheel"]) or present(_N["rpm"])
        shaft = present(_N["input shaft"]) or present(65527) or present(65526)
        if engine is None or shaft is None:
            raise _NotMade()
        values = []
        for index, speed in enumerate(engine.values):
            other = shaft.at(engine.time(index, zero), zero)
            values.append((speed - other) / speed * 100.0 if other is not None and speed > 0.0 and other > 0.0 else 0.0)
        add(65513 if engine.number in (65514, _N["flywheel"]) else 65518, engine.period, values)
    elif name == "EGT average":
        sources = [channel for channel in log.channels if channel.number in _EGTS]
        if not sources:
            raise _NotMade()
        values = []
        for index in range(len(sources[0].values)):
            moment = sources[0].time(index, zero)
            total = count = 0.0
            for source in sources:
                value = source.at(moment, zero)
                if value is not None and value < 3276.7:
                    total += value
                    count += 1
            values.append(0.0 if total == 0.0 or count == 0.0 else total / count)
        add(65517, sources[0].period, values)
    elif name == "total fuel flow":
        sources = [channel for channel in log.channels if channel.number in (_N["flow a"], _N["flow b"])]
        if not sources:
            raise _NotMade()
        values = []
        for index in range(len(sources[0].values)):
            moment = sources[0].time(index, zero)
            total = 0.0
            for source in sources:
                value = source.at(moment, zero)
                if value is not None:
                    total += value
            values.append(total)
        add(65516, sources[0].period, values)
    elif name == "fuel pressure difference":
        pressure, fuel = present(_N["map"]), present(_N["fuel pressure"])
        if pressure is None or fuel is None:
            raise _NotMade()
        values = []
        for index, value in enumerate(pressure.values):
            other = fuel.at(pressure.time(index, zero), zero)
            values.append((other if other is not None else 0.0) - value)
        add(65515, pressure.period, values)
    elif name == "input shaft compensated":
        shaft = present(_N["input shaft"])
        if shaft is None or facts.text("Config/AuxOutFlags4/FlyWheel_En") != "true":
            raise _NotMade()
        ratio = _divide(facts.number("Config/FlyWheelRPM_Eng_Teeth"), facts.number("Config/FlyWheelRPM_Main_Teeth"))
        add(65510, shaft.period, [_divide(value, ratio) for value in shaft.values], shaft.group, shaft.order + 1)
    elif name == "distance":
        source = present(_N["drag"]) or present(_N["speed 2"])
        if source is None:
            if facts.text("Config/WheelFlags/TractionType") == "RWD":
                source = present(_N["front left"]) or present(_N["front right"])
            else:
                source = present(_N["rear left"]) or present(_N["rear right"])
        source = source or present(_N["traction"]) or present(_N["speed 1"])
        if source is None or len(source.values) < 2:        # FT Manager fails on the least of no readings
            raise _NotMade()
        values, total = [], 0.0
        for index in range(1, len(source.values)):
            step = source.time(index, zero) - source.time(index - 1, zero)
            total += source.values[index] / 3.6 * step
            values.append(total)
        add(65528, source.period, values)
    elif name in ("boost per fuel flow", "fuel flow per rpm"):
        base = present(_N["map"] if name == "boost per fuel flow" else _N["rpm"])
        flow, second = present(_N["flow total"]), None
        if flow is None:
            flow, second = present(_N["pump a"]), present(_N["pump b"])
        if flow is None or base is None:
            raise _NotMade()
        values = []
        for index, value in enumerate(base.values):
            moment = base.time(index, zero)
            item, first = 0.0, flow.at(moment, zero)
            if first is not None:
                other = second.at(moment, zero) if second is not None else None
                total = first + (other if other is not None else 0.0)
                if value > 0.0 and total > 0.0:
                    item = value * 14.5038 / (total / 3.7854) if name == "boost per fuel flow" else total * 1000.0 / value
            values.append(item)
        add(65511 if name == "boost per fuel flow" else 65512, base.period, values)


def _wheel(facts):
    """The driven wheel's diameter in metres, as FT Manager works it out from the tune's wheels."""
    side = "Rear" if facts.text("Config/WheelFlags/TractionType") == "RWD" else "Front"
    if facts.text("Config/WheelFlags/%sWheelType" % side) == "Slick":
        return facts.number("Config/Wheel%sSlickHeight" % side) * 0.0254
    tyre = facts.number("Config/Wheel%sWidth" % side) * (facts.number("Config/Wheel%sHeight" % side) / 100.0) * 2.0 / 1000.0
    return facts.number("Config/Wheel%sRim" % side) * 0.0254 + tyre


# ---- writing -----------------------------------------------------------------------------------------------------

_LIBRARY = "FTManager_Bll, Version=1.0.0.0, Culture=neutral, PublicKeyToken=null"
_DOUBLES = ("System.Collections.Generic.List`1[[System.Double, mscorlib, Version=4.0.0.0, Culture=neutral, "
            "PublicKeyToken=b77a5c561934e089]]")
_LOG = "FTManager_Bll.FTDatalogger."


def _list_of(item):
    return "System.Collections.Generic.List`1[[%s, %s]]" % (item, _LIBRARY)


def _auto(name):
    return "<%s>k__BackingField" % name


def _members(*pairs):
    return [(_auto(name), kind) for name, kind in pairs]


_C, _ref = nrbf.Class, nrbf.Class.ref
_S, _B, _I, _U, _D = nrbf.STRING, nrbf.BOOLEAN, nrbf.INT32, nrbf.UINT32, nrbf.DOUBLE
# FT Manager 5.72's classes of a log file, as BinaryFormatter describes them: their names and members, in order
_MEASURE = _C.enum("FTManager_Bll.FTAdjust.IOSensors.IN.InSensor+MeasureTypeEnum", _LIBRARY)
_VALUE_KIND = _C.enum(_LOG + "DataloggerChannel+ChannelValueTypeEnum", _LIBRARY)
_SESSION = _C.enum(_LOG + "DataloggerFileTimes+SessionTypeEnum", _LIBRARY)
_RUN = _C.enum(_LOG + "DataloggerFileTimes+RunTypeEnum", _LIBRARY)
_VALUES = _C(_DOUBLES, [("_items", nrbf.Primitives.of(_D)), ("_size", _I), ("_version", _I)])
_CHANNEL = _C(_LOG + "DataloggerChannel", _members(
    ("ChannelValueType", _ref(_VALUE_KIND.name, _LIBRARY)), ("ChannelType", _ref(_MEASURE.name, _LIBRARY)),
    ("SampleRate", _I), ("Values", _ref(_DOUBLES)), ("Enable", _B), ("Visible", _B), ("MinAuto", _B), ("MaxAuto", _B),
    ("ColorR", _I), ("ColorG", _I), ("ColorB", _I), ("Smooth", _I), ("Group", _I), ("Order", _I), ("MaxValue", _D),
    ("MinValue", _D), ("FixScale", _B), ("Dividend", _D), ("Divider", _D), ("ValOffset", _D)), _LIBRARY)
_CHANNELS = _C(_list_of(_CHANNEL.name), [("_items", _ref(_CHANNEL.name + "[]", _LIBRARY)), ("_size", _I),
                                         ("_version", _I)])
_INFO = _C(_LOG + "DataloggerFileInfo", _members(("Nome", _S), ("StartAddress", _U), ("EndAddress", _U)), _LIBRARY)
_DRAG = _C(_LOG + "RunInfo.DragType", _members(
    ("RightLane", _B), ("CaptionCustomft", _S), ("ShowTime60ft", _B), ("ShowTime330ft", _B), ("ShowTime660ft", _B),
    ("ShowTime820ft", _B), ("ShowTime1000ft", _B), ("ShowTime1320ft", _B), ("ShowTimeCustomft", _B),
    ("TimeRollout", _D), ("TimeReaction", _D), ("Time60ft", _D), ("Time330ft", _D), ("Time660ft", _D),
    ("Time820ft", _D), ("Time1000ft", _D), ("Time1320ft", _D), ("TimeCustomft", _D), ("Speed660ft", _D),
    ("Speed1320ft", _D), ("SpeedCustomft", _D)), _LIBRARY)
_LAP, _DYNO_ITEM = _LOG + "RunInfo.CircuitTypeItem", _LOG + "RunInfo.DynoTypeItem"
_LAPS = _C(_list_of(_LAP), [("_items", _ref(_LAP + "[]", _LIBRARY)), ("_size", _I), ("_version", _I)])
_DYNO_ITEMS = _C(_list_of(_DYNO_ITEM), [("_items", _ref(_DYNO_ITEM + "[]", _LIBRARY)), ("_size", _I), ("_version", _I)])
_CIRCUIT = _C(_LOG + "RunInfo.CircuitType", _members(("TrackLenght", _D), ("LapTimes", _ref(_LAPS.name)))
              + [("_hasFinishLine", _B), ("_finishLat", _D), ("_finishLon", _D), ("_finishHeadingDeg", _D),
                 ("_finishHalfWidthM", _D)], _LIBRARY)
_DYNO = _C(_LOG + "RunInfo.DynoType", _members(("DynoItems", _ref(_DYNO_ITEMS.name))), _LIBRARY)
_NOTES = ("Temp", "Humidity", "BarPress", "AltPress", "CorrFactor", "VaporPressure", "GrainsWater", "AirDensity",
          "AdjustedAltitude", "DensityAlt", "TrackTemp", "WetBulbTemp", "DewPoint", "DryBar", "Driver", "CarInfo",
          "Weight", "Track", "EcuInfo", "MapInfo")
_TIMES = _C(_LOG + "DataloggerFileTimes", _members(
    ("IsEditedInfo", _B), *[(name, _S) for name in _NOTES], ("SessionSequence", _I),
    ("SessionType", _ref(_SESSION.name, _LIBRARY)), ("Comments", _S), ("DateSession", nrbf.DATETIME),
    ("RunType", _ref(_RUN.name, _LIBRARY)), ("RunDrag", _ref(_DRAG.name, _LIBRARY)),
    ("RunCircuit", _ref(_CIRCUIT.name, _LIBRARY)), ("RunDyno", _ref(_DYNO.name, _LIBRARY))), _LIBRARY)
_FILE = _C(_LOG + "DataloggerFile", _members(
    ("SW_Version", _S), ("FileVersion", _I), ("Version", _I), ("OdometerTotal", _U), ("OdometerPartial", _U),
    ("HourmeterTotal", _U), ("HourmeterPartial", _U), ("FileInfo", _ref(_INFO.name, _LIBRARY)),
    ("Times", _ref(_TIMES.name, _LIBRARY)), ("ChannelsCount", _I), ("Channels", _ref(_CHANNELS.name)),
    ("TopChannel", _ref(_MEASURE.name, _LIBRARY)), ("StartTime", _D), ("EndTime", _D), ("OffSetTime", _D),
    ("LogStream", nrbf.Primitives.of(nrbf.BYTE)), ("AdjustID", _I), ("AdjustSream", nrbf.Primitives.of(nrbf.BYTE)),
    ("AdjustText", _S), ("Adjust", _ref("FTManager_Bll.FTAdjust.Adjust", _LIBRARY)),
    ("AdjustCriptoSream", nrbf.Primitives.of(nrbf.BYTE)), ("AdjustCriptoText", _S),
    ("AdjustCripto", _ref(_list_of("FTManager_Bll.FTAdjust.Security.AdjustCriptoItem"))))
    + [("disposed", _B)], _LIBRARY)

def _version_text(number):
    """A firmware version as FT Manager writes it: 53100 -> 5.31.00."""
    digits, text = str(int(number) & 0xFFFF), ""
    for digit in reversed(digits):
        if len(text) in (2, 5):
            text = "." + text
        text = digit + text
    return text


def ecu_text(tune):
    """What FT Manager writes as a log's ECU: its name, its variation and the firmware the tune is for."""
    facts = _Tune(tune)
    named = _channel_defaults()                     # FT Manager's names of them (StatusInfo), from its own code
    return "%s %s (%s)" % (named["products"].get(int(facts.number("ProductID")), ""),
                           named["variations"].get(int(facts.number("ProductVar")), ""),
                           _version_text(facts.number("Versao_GERAL")))


def _ticks(when):
    """A local clock time as .NET keeps a DateTime of local kind: 100 ns steps since year 1, kind in the top bits."""
    since = when - datetime.datetime(1, 1, 1)
    ticks = (since.days * 86400 + since.seconds) * 10000000 + since.microseconds * 10
    return ticks - (1 << 63)            # bit 63 set: local time


def tune_text(tune):
    """A tune as the text FT Manager keeps inside a log file."""
    return b'<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(tune._root, encoding="unicode").encode("utf-8")


def write(log, raw, tune, name, start, end, software="fttune", when=None):
    """The bytes of FT Manager's log file of ``log`` (from decode): FT Manager's log object as BinaryFormatter writes
    it, deflated. ``raw``: the log's bytes as the memory held them, kept in the file as FT Manager keeps them."""
    when = when or datetime.datetime.now()
    channels = [nrbf.Instance(_CHANNEL, [
        nrbf.Instance(_VALUE_KIND, [_KINDS[channel.kind]]), nrbf.Instance(_MEASURE, [channel.number]), channel.period,
        nrbf.Instance(_VALUES, [nrbf.Primitives(_D, channel.values), len(channel.values), len(channel.values)]),
        bool(channel.enable), bool(channel.visible), bool(channel.min_auto), bool(channel.max_auto), channel.colour[0],
        channel.colour[1], channel.colour[2], channel.smooth, channel.group, channel.order, channel.maximum,
        channel.minimum, bool(channel.fixed), channel.dividend, channel.divider, channel.offset])
        for channel in log.channels]
    notes = {note: "" for note in _NOTES}
    notes["EcuInfo"] = ecu_text(tune)
    named = tune._root.find("Name")                 # as the tune has it, spaces and all
    notes["MapInfo"] = "%s #%d: %s" % (_channel_defaults()["map_word"], log.slot + 1, named.text or "" if named is not None
                                       else "")
    runs = _channel_defaults()["runs"]              # a new log's runs, as FT Manager leaves them (its own words in them)
    drag = nrbf.Instance(_DRAG, [runs["drag"][member[len("<"):-len(">k__BackingField")]] for member, _ in _DRAG.members])
    circuit = nrbf.Instance(_CIRCUIT, [
        nrbf.Instance(_LAPS, [nrbf.ArrayOf(_LAP, _LIBRARY, []), 0, 0]) if member == _auto("LapTimes")
        else runs["circuit"][member[1:-len(">k__BackingField")] if member.startswith("<") else member]
        for member, _ in _CIRCUIT.members])
    dyno = nrbf.Instance(_DYNO, [nrbf.Instance(_DYNO_ITEMS, [nrbf.ArrayOf(_DYNO_ITEM, _LIBRARY, []), 0, 0])])
    times = nrbf.Instance(_TIMES, [False] + [notes[note] for note in _NOTES] + [
        1, nrbf.Instance(_SESSION, [5]), "", _ticks(when), nrbf.Instance(_RUN, [0]), drag, circuit, dyno])
    root = nrbf.Instance(_FILE, [
        software, FILE_VERSION, log.version, log.odometer, log.odometer_part, log.hours, log.hours_part,
        nrbf.Instance(_INFO, [name, int(start) & 0xFFFFFFFF, int(end) & 0xFFFFFFFF]), times, log.count,
        nrbf.Instance(_CHANNELS, [nrbf.ArrayOf(_CHANNEL.name, _LIBRARY, channels), len(channels), len(channels)]),
        nrbf.Instance(_MEASURE, [TOP]), log.start, log.end, log.zero, nrbf.Primitives(nrbf.BYTE, bytes(raw)), log.slot,
        nrbf.Primitives(nrbf.BYTE, tune_text(tune)), None, None, None, None, None, False])
    packer = zlib.compressobj(6, zlib.DEFLATED, -15)
    return packer.compress(nrbf.dump(root)) + packer.flush()


def log_file(raw, compat, tune, name, start, end, software="fttune", when=None):
    """A log file (.ftml, as bytes) of a log's bytes as the ECU's memory holds them (from where it starts to where the
    next begins), and what was found: {"slot" (counted from 0, as the log names it), "channels" (in the file),
    "version" (the log's version word), "channels_count" (the header's), "words"}. ``tune``: the mapfile.MapFile of
    the map slot it was recorded on; ``start`` and ``end``: where it is in the memory. ValueError with the reason when
    the bytes are not a log this reads."""
    log = decode(raw, compat, tune)
    data = write(log, raw, tune, name, start, end, software, when)
    return data, {"slot": log.slot, "channels": len(log.channels), "version": log.version, "channels_count": log.count,
                  "words": log.words}
