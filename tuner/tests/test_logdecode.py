"""Logs out of an ECU's log memory made into log files by fttune itself (logdecode.py), and read back here. Their
comparison with what FuelTech's own log converter and DataloggerFile.Save make of the very same bytes, and with the
owner's logs as FuelTech's code made them into files, is kept in a private lab, out of this repository."""
import datetime
import math
import os
import time
import unittest
import zlib
import xml.etree.ElementTree as ET

from fttune import catalog, demo, demolog, logdecode, logfile, mapfile, nrbf

DATA = os.path.exists(os.path.join(catalog.DATA, "log_channels.json")) and os.path.exists(
    os.path.join(catalog.DATA, "measures.json"))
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
    """FT Manager's own words a log file holds, as FuelTech's code says them (data/log_channels.json)."""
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


@unittest.skipUnless(DATA, "the data read out of FT Manager (measures.json, log_channels.json) is not here")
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

if __name__ == "__main__":
    unittest.main()
