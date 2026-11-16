"""Logs out of an ECU's log memory made into log files by fttune itself (logdecode.py): read back here, and compared
with what FuelTech's own log converter and DataloggerFile.Save make of the very same bytes (harness operation
log_from_memory), and with what FuelTech's own loader says of both files (log_summary)."""
import datetime
import glob
import gzip
import math
import os
import shutil
import sys
import tempfile
import time
import unittest
import zlib
import xml.etree.ElementTree as ET

from fttune import catalog, demo, demolog, logdecode, logfile, mapfile, nrbf, sending

TUNER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TUNER)
SAMPLE = os.path.join(ROOT, "installer-payload", "C:", "Fueltech", "_SAMPLE START MAPS", "Import Drag Race",
                      "FT550 VQ35DE 60-2 VVT.ftm")
# the owner's logs, read out of the car's FT550 and made into files by FuelTech's code: in the main checkout, read there
OWNER_LOGS = os.path.join(ROOT.split(os.sep + os.path.join(".claude", "worktrees"))[0], "tuner", "logs")
OWNERS = sorted(glob.glob(os.path.join(OWNER_LOGS, "*.ftml")))
DATA = os.path.exists(os.path.join(catalog.DATA, "log_channels.json")) and os.path.exists(
    os.path.join(catalog.DATA, "measures.json"))


def _fueltech():
    """FuelTech's own code through the harness (tools/fueltech.py), where it can be run here; else None."""
    sys.path.insert(0, os.path.join(TUNER, "tools"))
    import yardstick
    return yardstick.harness()


HARNESS = DATA and os.path.exists(SAMPLE) and _fueltech() is not None
LAYOUTS = (134, 146, 149, 150, 156, 158, 163, 171, 182, 189)       # every header layout from map format 134 on


def a_tune(listed=(), **settings):
    """A small tune of our own: what a log needs of one (``settings``: {"Config/MaxRPM": "7000", ...}) and a list of
    datalogger channels ({FT Manager's name of the channel: {field: text}})."""
    root = ET.Element("Adjust")
    fields = {"Name": "Test map", "ProductID": "550", "ProductVar": "0", "Versao_GERAL": "53100", "Versao_COMPAT": "182",
              "Config/MaxRPM": "7000", "Config/MaxPress": "2.5"}
    fields.update(settings)
    for path, value in fields.items():
        node = root
        for part in path.split("/"):
            found = node.find(part)
            node = found if found is not None else ET.SubElement(node, part)
        node.text = value
    channels = ET.SubElement(ET.SubElement(root, "Datalogger"), "FTManagerChannels")
    for name, given in listed:
        item = ET.SubElement(channels, "FTManagerChannelConfig")
        ET.SubElement(item, "ChannelID").text = name
        for field, value in given.items():
            ET.SubElement(item, field).text = value
    return mapfile.MapFile("test.ftm", text=ET.tostring(root))


def _named():
    """FT Manager's own words a log file holds, as tools/gen_logdecode.py had FuelTech's code say them."""
    return logdecode._channel_defaults()


def _ecu(product, variation, version):
    named = _named()
    return "%s %s (%s)" % (named["products"].get(product, ""), named["variations"].get(variation, ""), version)


class _Words:
    """A log's words, put together by hand: the header of a map format and samples."""

    def __init__(self, compat, listed, masks=None, periods=None, cut=(demolog.CUT_KIND, 10), slot=0, version=6):
        self.groups = demolog.groups_of_switches(compat)
        self.listed = list(listed)                  # [(channel number, period)]
        self.masks = masks or [0xFFFF] * self.groups
        self.periods = periods or [10] * self.groups
        self.words = [demolog.LOG_MARK, version, slot, self.groups + 1 + len(self.listed)]
        if compat >= 149:
            self.words += [0, 1234, 0, 56, 0, 1419, 0, 1419]
        for mask, period in zip(self.masks, self.periods):
            self.words += [mask, period]
        self.words += list(cut)
        for number, period in self.listed:
            self.words += [number & 0xFFFF, period & 0xFFFF]

    def samples(self, count, word):
        """``count`` samples, sample k being word(k)."""
        self.words += [word(k) & 0xFFFF for k in range(count)]
        return demolog.laid_out(self.words)


def _random(seed):
    state = [seed]

    def next_word(_):
        state[0] = (state[0] * 1103515245 + 12345) & 0x7FFFFFFF
        return state[0] >> 8 & 0xFFFF
    return next_word


class _StubEngine(demo.Engine):
    def __init__(self):
        super().__init__(a_tune())


@unittest.skipUnless(DATA, "the generated data is not here (tools/gen_measures.py, tools/gen_logdecode.py)")
class WithoutFueltechsCodeTest(unittest.TestCase):
    """A log of the simulated ECU's log memory (demolog), made into a file here and read back by logfile.py."""

    def test_every_drive_in_the_memory_reads_back_as_it_was_recorded(self):
        tune = a_tune()
        memory = demolog.Memory(_StubEngine(), 182, 0)
        self.assertEqual(len(memory.logs), 3)
        for made in memory.logs:
            raw = bytes(memory.data[made["start"]:made["end"]])
            data, told = logdecode.log_file(raw, 182, tune, "Log %d" % made["number"], made["start"], made["end"])
            self.assertEqual((told["slot"], told["version"]), (0, demolog.VERSION))
            log = logfile.LogFile("log.ftml", data=data)
            self._recorded(log, made["recorded"], 182)
            self.assertTrue(log.from_ecu)
            self.assertEqual((log.software_version, log.ecu, log.notes["MapInfo"], log.tune.name),
                             ("fttune", _ecu(550, 0, "5.31.00"), "%s #1: Test map" % _named()["map_word"], "Test map"))

    def test_each_header_layout_reads_back_as_recorded(self):
        for compat in LAYOUTS:
            words, recorded = demolog.log_words(_StubEngine(), compat, 6, 9.5, 2, 1)
            data, told = logdecode.log_file(demolog.laid_out(words), compat, a_tune(), "Log 1", 2560, 2560)
            self.assertEqual(told["slot"], 2, compat)
            self._recorded(logfile.LogFile("log.ftml", data=data), recorded, compat)

    def _recorded(self, log, recorded, compat):
        known = catalog.channels(compat)
        for number, raws in recorded["raw"].items():
            found = log.channel(number)
            self.assertEqual((found.kind, found.every_ms, len(found.values)), ("analog", recorded["periods"][number], len(raws)))
            for value, raw in zip(found.values, raws):
                self.assertAlmostEqual(value, known[number].value(raw), delta=1e-9 * max(1.0, abs(value)))
        self.assertEqual(list(log.channel(5007).values), [1.0 if w & demolog.CUT_OFF else 0.0 for w in recorded["switches"]])
        limiter = log.channel(7000 + demolog.REV_LIMITER)
        self.assertEqual((limiter.kind, list(limiter.values)),
                         ("cut", [float(w & 0xFF) if w >> 8 == demolog.REV_LIMITER else 0.0 for w in recorded["cuts"]]))
        cut_for = sum(1 for word in recorded["cuts"][1:] if word)
        self.assertEqual(sum(round(cut["seconds"] / 0.02) for cut in log.cut_summary()), cut_for)

    def test_the_page_marks_are_left_out_and_nothing_else(self):
        words = list(range(1000, 1000 + 400))
        raw = demolog.laid_out(words)
        self.assertEqual(len(raw), 2 * 400 + 2 * 3)
        self.assertEqual(list(logdecode.words_of(raw)), words)
        # a word 0x5555 elsewhere than where a page begins is part of the log
        self.assertEqual(list(logdecode.words_of(b"\xaa\xaa\x55\x55\x00\x01")), [-21846, 0x5555, 1])

    def test_switches_are_kept_where_the_header_says_they_are_in_use_and_decoded_bit_by_bit(self):
        log = _Words(182, [(24, 10)], masks=[0x8000 | 0x0100, 0, 0, 0x2000 | 0x0400 | 0x0002] + [0] * 6)
        word = lambda k: [0x8000 | 0x0004 * 3, 0, 0, 0x2000 | 0x4000 | 0x0400 | 0x0002, 0, 0, 0, 0, 0, 0, 0, 1500][k % 12]
        found = logfile.LogFile("t", data=logdecode.log_file(log.samples(12 * 5, word), 182, a_tune(), "Log 1", 0, 0)[0])
        switches = {channel.id: (channel.kind, list(channel.values)) for channel in found.channels if 5000 <= channel.id < 5200}
        self.assertEqual(set(switches), {5000, 5007, 5010, TRACTION_TABLE, ACTIVE_MAP, 5056})
        self.assertEqual(switches[5000], ("digital", [1.0] * 5))                # bit 15 of group 1: the two-step
        self.assertEqual(switches[5010], ("gear", [3.0] * 5))                   # bits 2 to 5: the gear, kept always
        self.assertEqual(switches[TRACTION_TABLE], ("gear", [3.0] * 5))         # bits 13 to 15 of group 4
        self.assertEqual(switches[ACTIVE_MAP], ("gear", [2.0] * 5))             # bits 10 to 12, plus one
        self.assertEqual(switches[5056], ("digital", [1.0] * 5))                # bit 1 of group 4

    def test_a_gear_of_all_ones_is_neutral_minus_one(self):
        log = _Words(182, [(24, 10)], masks=[0] * 10)
        found = logfile.LogFile("t", data=logdecode.log_file(log.samples(12 * 2, lambda k: 0x3C if k % 12 == 0 else 0),
                                                              182, a_tune(), "Log 1", 0, 0)[0])
        self.assertEqual(list(found.channel(5010).values), [-1.0, -1.0])

    def test_the_cut_channel_becomes_a_channel_for_each_cause(self):
        causes = [0x0250, 0x0110, 0x1264, 0x8064, 0x0000]
        log = _Words(182, [(24, 10)], masks=[0] * 10)
        data = log.samples(12 * 5, lambda k: causes[k // 12] if k % 12 == 10 else 0)
        found = logfile.LogFile("t", data=logdecode.log_file(data, 182, a_tune(), "Log 1", 0, 0)[0])
        self.assertEqual([c.id for c in found.channels if c.kind == "cut"], sorted(range(7001, 7019), key=lambda n: (
            logdecode._default(n, logdecode._channel_defaults())["group"], logdecode._default(n, logdecode._channel_defaults())["order"])))
        self.assertEqual(list(found.channel(7002).values), [80.0, 0.0, 0.0, 0.0, 0.0])
        self.assertEqual(list(found.channel(7001).values), [0.0, 16.0, 0.0, 0.0, 0.0])
        self.assertEqual(list(found.channel(7018).values), [0.0, 0.0, 100.0, 0.0, 0.0])
        self.assertEqual(sum(sum(c.values) for c in found.channels if c.kind == "cut"), 196.0)     # 0x80.. is no cause

    def test_time_is_zero_where_the_two_step_was_last_let_go_of(self):
        log = _Words(182, [(24, 10)], masks=[0, 0, 0x0080] + [0] * 7)
        validated = [0, 1, 1, 0, 0, 1, 1, 1, 0]
        data = log.samples(12 * len(validated), lambda k: 0x0080 if k % 12 == 2 and validated[k // 12] else 0)
        found = logfile.LogFile("t", data=logdecode.log_file(data, 182, a_tune(), "Log 1", 0, 0)[0])
        self.assertAlmostEqual(found.zero_s, 0.06)
        self.assertEqual(found.run[0], -1.0)

    def test_the_tune_scales_custom_inputs_and_fuel_flows(self):
        tune = a_tune(**{"IOSensors/Config_In_2/SensorDivider": "100", "Config/AuxOutFlags2/Inj_BankA_FuelFlow_DecQtty": "2",
                         "Config/AuxOutFlags2/Inj_BankB_FuelFlow_DecQtty": "1"})
        log = _Words(182, [(106, 10), (351, 10), (352, 10), (353, 10), (105, 10)], masks=[0] * 10)
        data = log.samples(16 * 2, lambda k: 1234)
        found = logfile.LogFile("t", data=logdecode.log_file(data, 182, tune, "Log 1", 0, 0)[0])
        self.assertEqual([found.channel(n).values[0] for n in (106, 351, 352, 353)], [12.34, 12.34, 123.4, 1.234])
        self.assertEqual(found.channel(105).values[0], math.inf)            # a divider of 0, as .NET divides
        older = a_tune(Versao_COMPAT="136", **{"Config/AuxOutFlags2/Inj_BankA_FuelFlow_DecQtty": "2"})
        found = logfile.LogFile("t", data=logdecode.log_file(data, 182, older, "Log 1", 0, 0)[0])
        self.assertEqual(found.channel(351).values[0], 123.4)

    def test_channels_are_shown_as_the_tunes_list_says_and_else_as_ft_managers_table_does(self):
        tune = a_tune(listed=[("MAPIndex", {"Visible": "false", "Order": "3"}), ("TPSIndex", {"Visible": "true"})])
        log = _Words(182, [(24, 10), (1, 10), (0, 10), (2, 10)], masks=[0] * 10)
        found = logfile.LogFile("t", data=logdecode.log_file(log.samples(15, lambda k: 5), 182, tune, "Log 1", 0, 0)[0])
        defaults = logdecode._channel_defaults()["channels"]
        self.assertEqual([found.channel(n).shown for n in (1, 0, 24, 2)],
                         [False, True, defaults[24]["visible"], defaults[2]["visible"]])

    def test_a_kind_ft_manager_does_not_know_is_none_and_read_as_it_is(self):
        log = _Words(182, [(9999, 10), (-5, 10)], masks=[0] * 10)
        found = logfile.LogFile("t", data=logdecode.log_file(log.samples(13, lambda k: -7), 182, a_tune(), "Log 1", 0, 0)[0])
        self.assertEqual([(c.id, list(c.values)) for c in found.channels if c.id == logdecode.NONE], [(0xFFFF, [-7.0])] * 2)

    def test_the_file_says_what_the_ecu_and_the_map_were_and_when_it_was_read_out(self):
        when = datetime.datetime(2026, 11, 15, 22, 50, 7)
        raw = _Words(182, [(24, 10)], masks=[0] * 10, slot=3).samples(12, lambda k: 0)
        data, told = logdecode.log_file(raw, 182, a_tune(ProductID="600", ProductVar="200", Versao_GERAL="40210"),
                                        "Log 4", 2560, 5120, software="fttune", when=when)
        root = nrbf.load(zlib.decompress(data, -15))
        self.assertEqual((root["Times"]["EcuInfo"], root["Times"]["MapInfo"]),
                         (_ecu(600, 200, "4.02.10"), "%s #4: Test map" % _named()["map_word"]))
        self.assertTrue(_named()["products"].get(600) and _named()["variations"].get(200))     # both named, in the data
        nameless = logdecode.log_file(raw, 182, a_tune(ProductID="7", ProductVar="3", Versao_GERAL="40210"), "Log 4", 0, 0)[0]
        self.assertEqual(nrbf.load(zlib.decompress(nameless, -15))["Times"]["EcuInfo"], "  (4.02.10)")
        self.assertEqual((root["FileInfo"]["Nome"], root["FileInfo"]["StartAddress"], root["FileInfo"]["EndAddress"]),
                         ("Log 4", 2560, 5120))
        self.assertEqual(bytes(root["LogStream"]), raw)
        self.assertEqual(logfile.LogFile("t", data=data).recorded, when)
        self.assertEqual((told["slot"], root["AdjustID"]), (3, 3))

    def test_what_is_not_a_log_this_reads_is_refused_with_the_reason(self):
        raw = _Words(182, [(24, 10)]).samples(12, lambda k: 0)
        for given, compat, why in ((raw, 133, "another way"), (raw, 190, "newer"), (b"\x12\x34" * 300, 182, "begin"),
                                   (raw[:20], 182, "ends in its header"),
                                   (_Words(182, [(24, 0)]).samples(12, lambda k: 0), 182, "every 0 ms"),
                                   (_Words(182, [(24, 2000)], periods=[0] * 10, cut=(117, 0)).samples(5, lambda k: 0),
                                    182, "never end")):
            with self.assertRaises(ValueError, msg=why) as caught:
                logdecode.log_file(given, compat, a_tune(), "Log 1", 0, 0)
            self.assertIn(why, str(caught.exception))

    def test_a_long_log_takes_seconds_not_minutes(self):
        listed = [(n, 10 if n % 3 else 20) for n in [24, 0, 1, 2, 3, 4, 5, 6, 8, 25, 55, 98, 151, 152, 231] + list(range(204, 270))]
        raw = _Words(182, listed).samples(1497458 - 117, _random(7))
        began = time.monotonic()
        data, told = logdecode.log_file(raw, 182, a_tune(), "Log 8", 0, len(raw))
        took = time.monotonic() - began
        self.assertEqual(told["channels_count"], 92)
        self.assertLess(took, 10.0)


TRACTION_TABLE, ACTIVE_MAP = logdecode.TRACTION_TABLE, logdecode.ACTIVE_MAP

# ---- against FuelTech's own code ---------------------------------------------------------------------------------

_MEMBERS = ("ChannelValueType", "ChannelType", "SampleRate", "Enable", "Visible", "MinAuto", "MaxAuto", "Smooth", "Group",
            "Order", "MaxValue", "MinValue", "FixScale", "Dividend", "Divider", "ValOffset")
_TOP = ("SW_Version", "FileVersion", "Version", "OdometerTotal", "OdometerPartial", "HourmeterTotal", "HourmeterPartial",
        "ChannelsCount", "TopChannel", "StartTime", "EndTime", "OffSetTime", "AdjustID")


def _same(a, b):
    return a == b or (isinstance(a, float) and isinstance(b, float) and a != a and b != b)


def compare(test, mine, theirs, where):
    """Our file and FuelTech's, member by member: everything but the colours FT Manager makes up at random, the clock
    time it was saved at, the name of the file FuelTech's code saved to, and the tune as an object (see the report)."""
    ours = nrbf.load(zlib.decompress(mine, -15))
    their = nrbf.load(zlib.decompress(theirs, -15))
    for name in _TOP:
        test.assertTrue(_same(ours[name], their[name]), "%s: %s %r, FuelTech's %r" % (where, name, ours[name], their[name]))
    test.assertEqual(bytes(ours["LogStream"]), bytes(their["LogStream"]), where)
    test.assertEqual((ours["FileInfo"]["StartAddress"], ours["FileInfo"]["EndAddress"]),
                     (their["FileInfo"]["StartAddress"], their["FileInfo"]["EndAddress"]), where)
    for name, value in their["Times"].members.items():
        if name not in ("DateSession", "RunDrag", "RunCircuit", "RunDyno"):
            test.assertEqual(ours["Times"][name], value, "%s: %s" % (where, name))
    for name in ("RunDrag", "RunCircuit", "RunDyno"):
        test.assertEqual(ours["Times"][name].members, their["Times"][name].members, where)
    test.assertEqual([c["ChannelType"] for c in ours["Channels"]], [c["ChannelType"] for c in their["Channels"]], where)
    fixed = {number for number, entry in logdecode._channel_defaults()["channels"].items() if entry["colour"]}
    listed = set(logdecode._Tune(mapfile.MapFile("t", text=bytes(their["AdjustSream"]))).listed())
    for mine_channel, their_channel in zip(ours["Channels"], their["Channels"]):
        what = "%s, channel %d" % (where, their_channel["ChannelType"])
        for name in _MEMBERS:
            test.assertTrue(_same(mine_channel[name], their_channel[name]),
                            "%s: %s %r, FuelTech's %r" % (what, name, mine_channel[name], their_channel[name]))
        if their_channel["ChannelType"] in fixed | listed:
            test.assertEqual([mine_channel[c] for c in ("ColorR", "ColorG", "ColorB")],
                             [their_channel[c] for c in ("ColorR", "ColorG", "ColorB")], what)
        a, b = list(mine_channel["Values"]), list(their_channel["Values"])
        test.assertEqual(len(a), len(b), what)
        wrong = [i for i in range(len(a)) if not _same(a[i], b[i])]
        test.assertEqual(wrong[:5], [], "%s: %r, FuelTech's %r" % (what, [a[i] for i in wrong[:5]], [b[i] for i in wrong[:5]]))
    return ours, their


def _same_tune(test, mine, theirs, where):
    """The tune inside both files is the same tune: every setting, and every table's cells."""
    ours = mapfile.MapFile("t", text=bytes(nrbf.load(zlib.decompress(mine, -15))["AdjustSream"]))
    their = mapfile.MapFile("t", text=bytes(nrbf.load(zlib.decompress(theirs, -15))["AdjustSream"]))
    test.assertEqual(ours.every_setting(), their.every_setting(), where)
    test.assertEqual([(t.rows, t.columns, t.cells) for t in ours.tables()], [(t.rows, t.columns, t.cells) for t in their.tables()],
                     where)


def _summaries_agree(test, ours, theirs, where):
    """What FuelTech's loader says of our file and of its own (log_summary), but the clock time it was saved at."""
    for name, value in theirs.items():
        if name != "channels":
            test.assertEqual(ours[name], value, "%s: %s" % (where, name))
    test.assertEqual(len(ours["channels"]), len(theirs["channels"]), where)
    for mine, their in zip(ours["channels"], theirs["channels"]):
        test.assertEqual(mine, their, where)


def _with_settings(path, save_to, settings=None, listed=None):
    """A copy of a tune file with some settings changed (``settings``: {path: text}) and, if given, its list of datalogger
    channels made ``listed`` (names)."""
    tune = mapfile.MapFile(path)
    for where, value in (settings or {}).items():
        node = tune._root.find(where)
        if node is None:
            raise KeyError(where)
        if isinstance(value, list):
            for item, text in zip(node, value):
                item.text = text
        else:
            node.text = value
    if listed is not None:
        channels = tune._root.find("Datalogger/FTManagerChannels")
        model = channels[0]
        for item in list(channels):
            channels.remove(item)
        for name in listed:
            item = ET.fromstring(ET.tostring(model))
            item.find("ChannelID").text = name
            channels.append(item)
    with open(save_to, "wb") as fh:
        fh.write(gzip.compress(b'<?xml version="1.0"?>\n' + ET.tostring(tune._root), mtime=0))
    return save_to


def _made_up(compat, listed, count, seed, masks=None, cut=(demolog.CUT_KIND, 10)):
    words = _Words(compat, listed, masks=masks, cut=cut)
    word = _random(seed)
    groups = words.groups

    def sample(k):
        value = word(k)
        return value if value % 7 else value | 0x8000          # now and then a word with the top bit set
    return words.samples(count, sample)


# what the channels worked out from others need, by FT Manager's numbers (see logdecode._N)
_SOURCES = [(24, 10), (123, 10), (19, 20), (20, 10), (366, 10), (205, 10), (206, 20), (224, 10), (351, 10), (352, 20),
            (1, 10), (5, 20), (524, 20), (125, 50), (1082, 10), (1083, 10), (1084, 20), (1085, 20), (1096, 10), (1097, 10)]
_DERIVED = ["Rpm_Driveshaft_Math", "DiffSpeed_Math", "Rpm_InputshaftByDriveShaft_Math", "Rpm_InputshaftBySpeed_Math",
            "Clutch_Slip_Math", "EGT_Average_Math", "FuelFlowTotal_Math", "FuelDiffPress_Math", "Inputshaft_Compensed_Math",
            "Distance_Math", "Boost_FuelFlow_Math", "FuelFlow_RPM_Math"]
# a little of every kind: switches in groups and in listed channels, channels FT Manager reads as unsigned, scaled by
# the tune, by 10, 100 and 1000, times 10, kinds it does not know, odd periods
_EVERYTHING = [(24, 10), (0, 20), (1, 10), (518, 10), (658, 20), (559, 10), (365, 10), (105, 20), (106, 10), (295, 10),
               (307, 20), (351, 10), (352, 10), (353, 20), (1080, 10), (231, 50), (55, 7), (98, 30), (9999, 10), (-3, 10),
               (151, 1000), (2, 3), (64, 10), (100, 10), (123, 10), (281, 20), (171, 10)]


# FuelTech's loader is asked about every file but this one: the harness cannot write an infinity into its answer
NO_SUMMARY = ("divider of 0",)


@unittest.skipUnless(HARNESS, "FuelTech's code cannot be run here (dotnet, the built harness, FT Manager's sample tunes)")
class AgainstFueltechsCodeTest(unittest.TestCase):
    """The same bytes made into a file by FuelTech's code and here: the very same file but for what compare() leaves out."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.mkdtemp(prefix="fttune-logdecode-")
        tools = _fueltech()
        current = os.path.join(cls.folder, "current.ftm")           # the sample tune brought up to date by FT Manager
        answer = tools.run([{"op": "resave_tune", "path": SAMPLE, "save_to": current}])[0]
        if "exception" in answer:
            raise unittest.SkipTest("FuelTech's code could not bring the sample tune up to date: %s" % answer["exception"])
        tunes = {"plain": current,
                 "scaled": _with_settings(current, os.path.join(cls.folder, "scaled.ftm"), {
                     "Config/AuxOutFlags2/Inj_BankA_FuelFlow_DecQtty": "2", "Config/AuxOutFlags2/Inj_BankB_FuelFlow_DecQtty": "1",
                     "IOSensors/Config_In_1/SensorDivider": "1000", "IOSensors/Config_In_2/SensorDivider": "7",
                     "Config/IdleFlags/ActuatorType": "ETPS", "Config/WstgtFlags/SystemPressure": "CO2"}),
                 "divider of 0": _with_settings(current, os.path.join(cls.folder, "zero.ftm"), {
                     "IOSensors/Config_In_2/SensorDivider": "0"}),
                 "derived": _with_settings(current, os.path.join(cls.folder, "derived.ftm"), {
                     "Config/AuxOutFlags4/FlyWheel_En": "true", "Config/WheelFlags/TractionType": "RWD",
                     "Config/GearSpeedRatio_NEW": ["3.1", "2.2", "1.5", "1.1", "0.9", "0.8"]}, listed=_DERIVED),
                 "derived, front": _with_settings(current, os.path.join(cls.folder, "front.ftm"), {
                     "Config/WheelFlags/TractionType": "FWD", "Config/WheelFlags/FrontWheelType": "Slick"}, listed=_DERIVED)}
        cls.cases = {}
        for compat in LAYOUTS:                                      # the simulated ECU's logs, in every header layout
            words, _ = demolog.log_words(demo.Engine(mapfile.MapFile(SAMPLE)), compat, 10, 9.5, 1, 1)
            cls.cases["layout %d" % compat] = (demolog.laid_out(words), compat, "plain")
        memory = demolog.Memory(demo.Engine(mapfile.MapFile(SAMPLE)), 172, 0)      # as test_logmemory reads it out
        for made in memory.logs:
            cls.cases["simulated ECU, log %d" % made["number"]] = (bytes(memory.data[made["start"]:made["end"]]), 172, "plain")
        for compat in (134, 145, 146, 149, 152, 158, 161, 163, 171, 182, 189):
            cls.cases["everything at %d" % compat] = (_made_up(compat, _EVERYTHING, 4000 + compat, compat), compat, "scaled")
        cls.cases["cut kind given, scaled"] = (_made_up(182, _EVERYTHING, 3000, 5, cut=(1, 10)), 182, "scaled")
        cls.cases["divider of 0"] = (_made_up(182, _EVERYTHING, 3000, 6), 182, "divider of 0")
        for compat in (139, 143, 152, 158, 170):
            cls.cases["worked out at %d" % compat] = (_made_up(compat, _SOURCES, 5000, compat), compat, "derived")
            cls.cases["by speed at %d" % compat] = (_made_up(compat, [(24, 10), (365, 20), (124, 10)], 900, 3), compat, "derived")
            cls.cases["flywheel at %d" % compat] = (_made_up(compat, [(556, 10), (124, 20), (24, 10)], 900, 4), compat, "derived")
        for compat in (171, 182, 189):
            cls.cases["worked out at %d" % compat] = (_made_up(compat, _SOURCES, 5000, compat), compat, "derived")
            cls.cases["front wheels at %d" % compat] = (_made_up(compat, _SOURCES[:6] + [(370, 10), (520, 10), (521, 20)],
                                                                 3000, 9), compat, "derived, front")
        calls = []
        for name, (raw, compat, tune) in sorted(cls.cases.items()):
            path = os.path.join(cls.folder, "%s.bin" % name)
            with open(path, "wb") as fh:
                fh.write(raw)
            calls.append({"op": "log_from_memory", "path": path, "compat": compat, "tune": tunes[tune], "name": "Log 1",
                          "start": 2560, "end": 2560 + len(raw), "save_to": path[:-4] + ".ftml", "software": "fttune",
                          "texts": os.path.join(ROOT, "installer-payload", "en", "FTManager.resources.dll")})
        cls.answers = dict(zip(sorted(cls.cases), tools.run(calls)))
        cls.tunes = {name: mapfile.MapFile(path) for name, path in tunes.items()}
        cls.mine = {}
        for name, (raw, compat, tune) in cls.cases.items():
            theirs = os.path.join(cls.folder, "%s.ftml" % name)
            if os.path.exists(theirs):
                when = logfile.LogFile(theirs).recorded
                cls.mine[name] = logdecode.log_file(raw, compat, cls.tunes[tune], "Log 1", 2560, 2560 + len(raw), when=when)
        summaries = []
        for name in sorted(cls.mine):
            if name in NO_SUMMARY:
                continue
            mine_path = os.path.join(cls.folder, "%s.mine.ftml" % name)
            with open(mine_path, "wb") as fh:
                fh.write(cls.mine[name][0])
            summaries += [{"op": "log_summary", "path": mine_path},
                          {"op": "log_summary", "path": os.path.join(cls.folder, "%s.ftml" % name)}]
        answers = tools.run(summaries)
        cls.summaries = {name: (answers[2 * i], answers[2 * i + 1])
                         for i, name in enumerate(name for name in sorted(cls.mine) if name not in NO_SUMMARY)}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.folder, True)

    def theirs(self, name):
        answer = self.answers[name]
        self.assertNotIn("exception", answer, name)
        self.assertTrue(answer["result"]["saved"], name)
        with open(os.path.join(self.folder, "%s.ftml" % name), "rb") as fh:
            return answer["result"], fh.read()

    def test_every_log_makes_the_same_file(self):
        for name in sorted(self.cases):
            with self.subTest(name):
                told, theirs = self.theirs(name)
                data, mine = self.mine[name]
                compare(self, data, theirs, name)
                self.assertEqual((mine["slot"], mine["channels"], mine["version"], mine["channels_count"], mine["words"]),
                                 (told["slot"], told["channels"], told["version"], told["channels_count"], told["words"]))

    def test_fueltechs_loader_says_of_our_file_what_it_says_of_its_own(self):
        for name in sorted(self.summaries):
            with self.subTest(name):
                ours, theirs = self.summaries[name]
                self.assertNotIn("exception", ours, name)
                _summaries_agree(self, ours["result"], theirs["result"], name)

    def test_the_tune_inside_is_the_same_tune(self):
        for name in ("layout 182", "everything at 182", "worked out at 182"):
            _same_tune(self, self.mine[name][0], self.theirs(name)[1], name)

    def test_the_channels_worked_out_from_others_are_there(self):
        for name, wanted in (("worked out at 182", {65532, 65519, 65527, 65526, 65518, 65517, 65516, 65515, 65528, 65511,
                                                    65512}),
                             ("worked out at 189", {65507, 65508, 65509}), ("worked out at 170", {65532, 65519, 65517}),
                             ("by speed at 170", {65510}), ("front wheels at 182", {65512, 65528}),
                             ("flywheel at 170", {65510, 65513})):
            found = {c.id for c in logfile.LogFile("t", data=self.mine[name][0]).channels}
            self.assertEqual(wanted - found, set(), name)

    def test_a_log_fueltechs_code_refuses_is_refused_here(self):
        raw = _Words(182, [(24, 10), (0, 0)]).samples(24, lambda k: 0)
        path = os.path.join(self.folder, "zero.bin")
        with open(path, "wb") as fh:
            fh.write(raw)
        answer = _fueltech().run([{"op": "log_from_memory", "path": path, "compat": 182, "tune": SAMPLE, "name": "Log 1",
                                         "start": 0, "end": 0, "save_to": path + ".ftml", "software": "fttune"}])[0]
        self.assertIn("exception", answer)
        with self.assertRaises(ValueError):
            logdecode.log_file(raw, 182, self.tunes["plain"], "Log 1", 0, 0)


@unittest.skipUnless(DATA and OWNERS, "the owner's logs read out of the car's ECU are not here")
class TheOwnersLogsTest(unittest.TestCase):
    """The four logs read out of the owner's FT550 (map format 182) and made into files by FuelTech's code: each file
    carries the bytes the ECU gave (LogStream) and the tune it was made with. Made again here, they are the same file."""

    def test_each_makes_the_same_file_and_quickly(self):
        for path in OWNERS:
            with self.subTest(os.path.basename(path)):
                with open(path, "rb") as fh:
                    theirs = fh.read()
                root = nrbf.load(zlib.decompress(theirs, -15))
                raw = bytes(root["LogStream"])
                tune = mapfile.MapFile(path, text=bytes(root["AdjustSream"]))
                began = time.monotonic()
                mine, told = logdecode.log_file(raw, 182, tune, "Log", root["FileInfo"]["StartAddress"],
                                                root["FileInfo"]["EndAddress"], when=logfile.LogFile(path).recorded)
                self.assertLess(time.monotonic() - began, 10.0)
                compare(self, mine, theirs, os.path.basename(path))
                self.assertEqual(told["slot"], root["AdjustID"])
                ours, their = logfile.LogFile("ours", data=mine).describe(), logfile.LogFile(path).describe()
                for name in ("name", "file"):
                    ours.pop(name), their.pop(name)
                self.assertEqual(ours, their)

    @unittest.skipUnless(HARNESS, "FuelTech's code cannot be run here")
    def test_fueltechs_loader_says_of_ours_what_it_says_of_its_own(self):
        folder = tempfile.mkdtemp(prefix="fttune-logdecode-")
        self.addCleanup(shutil.rmtree, folder, True)
        calls = []
        for path in OWNERS:
            with open(path, "rb") as fh:
                root = nrbf.load(zlib.decompress(fh.read(), -15))
            mine, _ = logdecode.log_file(bytes(root["LogStream"]), 182, mapfile.MapFile(path, text=bytes(root["AdjustSream"])),
                                         "Log", root["FileInfo"]["StartAddress"], root["FileInfo"]["EndAddress"],
                                         when=logfile.LogFile(path).recorded)
            ours, theirs = os.path.join(folder, "ours-" + os.path.basename(path)), os.path.join(folder, os.path.basename(path))
            with open(ours, "wb") as fh:
                fh.write(mine)
            shutil.copy(path, theirs)                   # FuelTech's loader gets a copy, never the owner's file
            calls += [{"op": "log_summary", "path": ours}, {"op": "log_summary", "path": theirs}]
        answers = _fueltech().run(calls)
        for index, path in enumerate(OWNERS):
            ours, theirs = answers[2 * index], answers[2 * index + 1]
            self.assertNotIn("exception", ours, path)
            _summaries_agree(self, ours["result"], theirs["result"], os.path.basename(path))


if __name__ == "__main__":
    unittest.main()
