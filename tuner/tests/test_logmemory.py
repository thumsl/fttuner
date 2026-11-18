"""The logs an ECU keeps in its own memory: its list of them, reading one out, and fttune making a log file of it
(logdecode.py). The ECU is always the simulated one (demolog.py), also where the session is made to take it for a real
one. Where FuelTech's code can be run, the list and the bytes are compared with what FuelTech's Device makes of the
same memory; the log files themselves are compared with FuelTech's in test_logdecode.py."""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from unittest import mock

from fttune import catalog, demo, demolog, edit, i18n, logdecode, logfile, logmemory, mapfile, sending
from fttune.link import Link, READ_MEMORY
from fttune.server import serve
from fttune.session import Session
from fttune.unit import Refused, Stopped, Unit
from ftflash import model

from tests.test_session import SAMPLE, wait_for

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import fueltech                                                      # noqa: E402
import yardstick                                                     # noqa: E402

THERE = os.path.exists(SAMPLE)
DATA = all(os.path.exists(os.path.join(catalog.DATA, name)) for name in ("log_channels.json", "measures.json"))
HARNESS = THERE and yardstick.harness() is not None
# A log is made with the tune of its slot, read from the ECU: the simulated ECU runs the sample tune as map format 182
# (the owner's FT550's), one whose settings fttune reads (a checked layout, fttune/layout.py)
FORMAT = 182
READY = THERE and DATA and sending.missing_layout(FORMAT) is None
NOT_READY = ("FT Manager's sample maps, the data the log decoder reads (tools/gen_logdecode.py) or a checked layout of "
             "map format %d (tools/gen_layout.py) are not here" % FORMAT)
_FOLDER = tempfile.mkdtemp(prefix="fttune-test-")


def tearDownModule():
    shutil.rmtree(_FOLDER, True)


def sample_tune():
    """The sample tune as one of map format FORMAT: the path of a file of this test run's own."""
    path = os.path.join(_FOLDER, "sample %d.ftm" % FORMAT)
    if not os.path.exists(path):
        tune = mapfile.MapFile(SAMPLE)
        tune._root.find("Versao_COMPAT").text = str(FORMAT)
        with open(path, "wb") as fh:
            fh.write(edit.saved(tune))
    return path


def a_tune():
    """A tune of a few settings: all a log needs of one here."""
    return mapfile.MapFile("test.ftm", text=b"<Adjust><Name>Test map</Name><ProductID>550</ProductID>"
                                           b"<Versao_COMPAT>182</Versao_COMPAT></Adjust>")


class _Status:
    def __init__(self, memory_var=0, product_id=550):
        self.memory_var, self.product_id = memory_var, product_id


def _memory(entries, marks, size=32768 * 256):
    """A log memory whose list holds ``entries`` and whose pages begin with ``marks`` ({page: word})."""
    data = bytearray(b"\xff" * (40 * 256))
    for at, page in enumerate(entries + [0xFFFF]):
        data[at * 2:at * 2 + 2] = page.to_bytes(2, "big")
    asked = []

    def read(address, count):
        asked.append((address, count))
        page = address // 256
        if page in marks and count == 2:
            return marks[page].to_bytes(2, "big")
        part = bytes(data[address:address + count])
        return part + b"\xff" * (count - len(part))
    return read, asked


class DirectoryTest(unittest.TestCase):
    """Device.ReadDataloggerDir's rules, with the list FT Manager's log dialog asks for (filterInvalid)."""

    def test_each_log_runs_from_one_listed_page_to_the_next(self):
        read, asked = _memory([10, 20, 35, 40], {10: 0xAAAA, 20: 0xAAAA, 35: 0xAAAA, 40: 0xFFFF})
        self.assertEqual(logmemory.directory(read, _Status()), ([(1, 2560, 5120), (2, 5120, 8960), (3, 8960, 10240)], 0))
        self.assertEqual(asked, [(0, 2560), (2560, 2), (5120, 2), (8960, 2), (10240, 2)])     # what FT Manager asks too

    def test_a_page_that_starts_no_log_is_not_counted(self):
        read, _ = _memory([10, 20, 30, 40], {10: 0xAAAA, 20: 0x1234, 30: 0xAAAA, 40: 0xFFFF})
        self.assertEqual(logmemory.directory(read, _Status())[0], [(1, 2560, 7680), (2, 7680, 10240)])

    def test_the_erased_page_after_the_last_log_is_its_end_and_only_then(self):
        read, _ = _memory([10, 20, 30], {10: 0xAAAA, 20: 0xFFFF, 30: 0xFFFF})
        self.assertEqual(logmemory.directory(read, _Status())[0], [(1, 2560, 5120)])

    def test_the_last_entry_at_the_end_of_the_memory_ends_the_last_log_without_being_read(self):
        read, asked = _memory([10, 32768], {10: 0xAAAA})
        self.assertEqual(logmemory.directory(read, _Status())[0], [(1, 2560, 32768 * 256)])
        self.assertNotIn((32768 * 256, 2), asked)
        read, _ = _memory([10, 65534], {10: 0xAAAA})
        self.assertEqual(logmemory.directory(read, _Status(memory_var=1))[0], [(1, 2560, 65534 * 256)])
        read, _ = _memory([10, 64512], {10: 0xAAAA})       # an FT450's is smaller
        self.assertEqual(logmemory.directory(read, _Status(memory_var=1, product_id=450))[0], [(1, 2560, 64512 * 256)])

    def test_an_empty_memory_holds_no_logs(self):
        read, _ = _memory([], {})
        self.assertEqual(logmemory.directory(read, _Status()), ([], 0))
        read, _ = _memory([10], {10: 0xFFFF})               # where the first log will start, and nothing there yet
        self.assertEqual(logmemory.directory(read, _Status()), ([], 0))

    def test_an_erased_first_page_counts_as_ft_manager_counts_it(self):
        # FT Manager starts as if a log came before the first entry, so it lists a log from an erased first page
        read, _ = _memory([10, 20, 30], {10: 0xFFFF, 20: 0xAAAA, 30: 0xFFFF})
        self.assertEqual(logmemory.directory(read, _Status())[0], [(1, 2560, 5120), (2, 5120, 7680)])

    def test_a_log_that_would_end_before_it_starts_is_left_out(self):
        read, _ = _memory([30, 10, 40], {30: 0xAAAA, 10: 0xAAAA, 40: 0xFFFF})
        self.assertEqual(logmemory.directory(read, _Status()), ([(2, 2560, 10240)], 1))

    def test_a_logs_share_of_the_memory_is_written_as_ft_manager_writes_it(self):
        self.assertEqual(logmemory.share(32758 * 256 // 4, _Status()), 25.0)
        self.assertEqual(logmemory.share(1000, _Status(memory_var=1)), 0.01)
        self.assertEqual(logmemory.share(10 ** 12, _Status()), 100.0)


@unittest.skipUnless(THERE, "FT Manager's sample maps are not here")
class ReadMemoryTest(unittest.TestCase):
    """Unit.read_memory against the simulated ECU: Device.ReadMemory's pieces, and what it does when they go wrong."""

    def setUp(self):
        self.device = demo.DemoUnit(mapfile.MapFile(SAMPLE))
        self.device.memory_delay_s = 0
        self.link = Link(self.device, poll_ms=5).start()
        self.addCleanup(self.link.close)
        self.unit = Unit(self.link)

    def asked(self):
        return [(int.from_bytes(p[1:5], "big"), int.from_bytes(p[5:7], "big")) for c, p in self.device.requests if c == READ_MEMORY]

    def test_it_reads_in_pieces_of_2048_bytes_and_gives_what_the_memory_holds(self):
        seen = []
        data = self.unit.read_memory(5, 2560, 5000, progress=lambda done, size: seen.append(done))
        self.assertEqual(self.asked(), [(2560, 2048), (4608, 2048), (6656, 904)])
        self.assertEqual(data, self.device.log_memory.read(2560, 5000))
        self.assertEqual(seen, [2048, 4096, 5000])
        self.assertEqual(data[:2], b"\xaa\xaa")

    def test_a_refusal_stops_it_at_once(self):
        self.device.memory_refused = 6
        with self.assertRaises(Refused) as caught:
            self.unit.read_memory(5, 0, 4096)
        self.assertEqual(caught.exception.code, 6)
        self.assertIn("invalid memory", str(caught.exception))
        self.assertEqual(len(self.asked()), 1)

    def test_silence_ends_it_after_so_many_tries(self):
        self.device.memory_deaf_after = 1
        with self.assertRaises(IOError) as caught:
            self.unit.read_memory(5, 0, 8192, tries=3)
        self.assertIn("3 tries", str(caught.exception))

    def test_an_answer_for_another_address_is_asked_again(self):
        self.unit.read_memory(5, 0, 2048)
        self.device.memory_stale_once = True
        data = self.unit.read_memory(5, 2560, 4096)
        self.assertEqual(data, self.device.log_memory.read(2560, 4096))
        self.assertEqual(self.asked()[1:], [(2560, 2048), (2560, 2048), (4608, 2048)])

    def test_it_stops_when_told_to(self):
        with self.assertRaises(Stopped):
            self.unit.read_memory(5, 0, 8192, stop=lambda: "enough" if len(self.asked()) >= 2 else None)
        self.assertEqual(len(self.asked()), 2)

    def test_the_simulated_memory_lists_its_drives_the_newest_short(self):
        status = model.StatusInfo.parse(self.device._status())
        found, unusable = logmemory.directory(lambda a, s: self.unit.read_memory(5, a, s), status)
        made = self.device.log_memory.logs
        self.assertEqual(found, [(log["number"], log["start"], log["end"]) for log in made])
        self.assertEqual((len(found), unusable), (3, 0))
        self.assertTrue(all((end - start) % 256 == 0 for _, start, end in found))
        self.assertLess(found[2][2] - found[2][1], found[0][2] - found[0][1])


@unittest.skipUnless(THERE, "FT Manager's sample maps are not here")
class ShelfTest(unittest.TestCase):
    """The shelf of logs lists and opens those read out of an ECU beside the folder's own."""

    def test_the_ecu_folder_and_the_logs_put_on_it_are_listed_as_from_an_ecu(self):
        folders = [tempfile.mkdtemp(prefix="fttune-test-") for _ in range(2)]
        for folder in folders:
            self.addCleanup(shutil.rmtree, folder, True)
        sample = os.path.join(os.path.dirname(SAMPLE), "..", "..", "Samples")
        names = sorted(name for name in os.listdir(sample) if name.endswith(".ftml"))
        shutil.copy(os.path.join(sample, names[0]), os.path.join(folders[0], "mine.ftml"))
        shutil.copy(os.path.join(sample, names[1]), os.path.join(folders[1], "550X-log1-abc.ftml"))
        shelf = logfile.Shelf(folders[0], ecu_folder=folders[1])
        with open(os.path.join(sample, names[2]), "rb") as fh:
            shelf.add("Simulated ECU, log 3.ftml", fh.read(), ecu=True)
        listed = {entry["file"]: entry["ecu"] for entry in shelf.list()}
        self.assertEqual(listed, {"mine.ftml": False, "550X-log1-abc.ftml": True, "Simulated ECU, log 3.ftml": True})
        self.assertTrue(shelf.open("550X-log1-abc.ftml").describe()["from_ecu"])
        self.assertFalse(shelf.open("mine.ftml").describe()["from_ecu"])
        self.assertTrue(shelf.has("Simulated ECU, log 3.ftml"))
        self.assertFalse(shelf.has("../mine.ftml"))


def _recorded_matches(test, log, recorded, compat):
    """A log file reads as what the simulated ECU recorded: channels, periods, counts, values, the switch."""
    known = catalog.channels(compat)
    for channel, raws in recorded["raw"].items():
        found = log.channel(channel)
        test.assertIsNotNone(found, channel)
        test.assertEqual((found.every_ms, len(found.values)), (recorded["periods"][channel], len(raws)), channel)
        worst = max(abs(value - raw * known[channel].factor) for value, raw in zip(found.values, raws))
        test.assertLess(worst, known[channel].factor / 2 + 1e-9, channel)
    cut = log.channel(5007)                             # the fuel cut on the overrun, of the first group of switches
    test.assertEqual(cut.kind, "digital")
    test.assertEqual(list(cut.values), [1.0 if word & demolog.CUT_OFF else 0.0 for word in recorded["switches"]])
    test.assertGreater(sum(cut.values), 0)
    # the rev limiter: the cut channel's word is the cause in its high byte and the per cent in its low byte
    limiter = log.channel(7000 + demolog.REV_LIMITER)
    expected = [float(word & 0xFF) if word >> 8 == demolog.REV_LIMITER else 0.0 for word in recorded["cuts"]]
    test.assertEqual((limiter.kind, list(limiter.values)), ("cut", expected))
    test.assertEqual([cut["cause"] for cut in log.cut_summary()], [limiter.id] if any(expected) else [])


@unittest.skipUnless(READY, NOT_READY)
class FetchOnTheSimulatedEcuTest(unittest.TestCase):
    """Reading logs out of the simulated ECU through the session: nothing written to disk, the log on the shelf."""

    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="fttune-test-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.session = Session(ecu_logs=self.folder)
        self.addCleanup(self.session.close)
        self.session.open_demo(sample_tune())
        self.session.demo.memory_delay_s = 0
        wait_for(lambda: self.session.frame()["slot"] is not None)

    def wait(self, seconds=180.0):
        deadline = time.monotonic() + seconds
        while self.session.logbook.busy() and time.monotonic() < deadline:
            time.sleep(0.05)
        return self.session.state()["ecu_logs"]

    def test_every_log_reads_out_as_what_the_ecu_recorded(self):
        before = self.session._revision
        self.session.fetch_ecu_logs([1, 2, 3])
        done = self.wait()
        self.assertEqual((done["stage"], done["problem"], len(done["files"])), ("done", None, 3), done)
        self.assertEqual(done["done"], done["total"])
        self.assertGreater(self.session._revision, before)
        self.assertEqual(os.listdir(self.folder), [])           # a simulated ECU's logs are not files
        for number, file in zip((1, 2, 3), done["files"]):
            log = self.session.shelf.open(file)
            _recorded_matches(self, log, self.session.demo.log_memory.logs[number - 1]["recorded"], FORMAT)
            summary = log.describe()
            self.assertTrue(summary["from_ecu"])
            self.assertEqual((summary["firmware"], summary["tune"]), ("fttune", "VQ35DE 60-2"))
            self.assertEqual(summary["notes"]["MapInfo"], "Map #1: VQ35DE 60-2")     # FT Manager's own English for "Ajuste"
        listed = self.session.ecu_logs()["logs"]
        self.assertEqual([entry["file"] for entry in listed], done["files"])     # "already read", and where

    def test_the_newest_is_read_when_none_is_named(self):
        listed = self.session.ecu_logs()
        self.assertEqual([entry["log"] for entry in listed["logs"]], [1, 2, 3])
        self.assertEqual({entry["slot"] for entry in listed["logs"]}, {1})
        self.assertTrue(all(entry["file"] is None and 0 < entry["share"] < 5 for entry in listed["logs"]))
        self.session.fetch_ecu_logs()
        self.assertEqual(self.wait()["files"], ["Simulated ECU, log 3.ftml"])

    def test_a_reading_out_can_be_stopped_and_keeps_nothing(self):
        self.session.demo.memory_delay_s = 0.01
        self.session.fetch_ecu_logs([2])
        wait_for(lambda: self.session.state()["ecu_logs"]["done"] > 20000, 20)
        self.session.stop_ecu_logs()
        stopped = self.wait()
        self.assertEqual((stopped["stage"], stopped["files"]), ("stopped", []))
        self.assertIsNone(self.session.ecu_logs()["logs"][1]["file"])

    def test_nothing_else_is_sent_and_no_capture_is_taken_meanwhile(self):
        self.session.demo.memory_delay_s = 0.01
        self.session.fetch_ecu_logs([2])
        with self.assertRaises(ValueError):
            self.session.scope(0.1, 50000)
        with self.assertRaises(ValueError):
            self.session.fetch_ecu_logs([1])
        self.assertIsNotNone(self.session.table(42))     # tables are read on in between
        self.session.stop_ecu_logs()
        self.wait()


@unittest.skipUnless(DATA, "the data the log decoder reads (tools/gen_logdecode.py) is not here")
class RefusalsTest(unittest.TestCase):
    """What the decoder does not take reaches the person, in the page's language."""

    def test_a_map_format_before_134_is_refused_with_the_reason(self):
        with self.assertRaises(logmemory.LogError) as caught:
            logmemory.decode(b"\xaa\xaa" * 128, 133, a_tune(), "Log 1", 2560, 2816)
        told = i18n.reason(caught.exception)
        self.assertIn("map format is 133", told)
        self.assertIn("another way", told)
        i18n.use("pt")
        try:
            portuguese = i18n.said(told)
        finally:
            i18n.use("en")
        self.assertIn("formato de mapa da ECU é 133", portuguese)
        self.assertNotIn("another way", portuguese)

    @unittest.skipUnless(THERE, "FT Manager's sample maps are not here")
    def test_a_log_decoded_on_another_slot_than_its_tunes_is_refused(self):
        words, _ = demolog.log_words(demo.Engine(mapfile.MapFile(SAMPLE)), 182, 2, 9.5, 0, 1)
        raw = demolog.laid_out(words)
        self.assertTrue(logmemory.Logbook._made(raw, 182, a_tune(), "Log 1", 2560, 2560 + len(raw), 0))
        with self.assertRaises(logmemory.LogError) as caught:
            logmemory.Logbook._made(raw, 182, a_tune(), "Log 1", 2560, 2560 + len(raw), 1)
        self.assertIn("recorded on map slot 1, not 2", str(caught.exception))

    @unittest.skipUnless(THERE, "FT Manager's sample maps are not here")
    def test_without_the_decoders_data_the_list_is_read_and_a_log_is_not_and_it_says_why(self):
        session = Session(ecu_logs=tempfile.mkdtemp(prefix="fttune-test-"))
        self.addCleanup(session.close)
        session.open_demo(SAMPLE)
        session.demo.memory_delay_s = 0
        missing = ValueError(i18n.later(lambda: "fttune/data/log_channels.json is missing"))
        with mock.patch.object(logdecode, "_channel_defaults", side_effect=missing):
            self.assertEqual(len(session.ecu_logs()["logs"]), 3)
            with self.assertRaises(ValueError) as caught:
                session.fetch_ecu_logs()
        self.assertIn("log_channels.json is missing", str(caught.exception))
        self.assertIsNone(session.state()["ecu_logs"])

    @unittest.skipUnless(THERE, "FT Manager's sample maps are not here")
    def test_where_the_slots_tune_cannot_be_read_the_list_is_read_and_a_log_is_not_and_it_says_why(self):
        session = Session(ecu_logs=tempfile.mkdtemp(prefix="fttune-test-"))
        self.addCleanup(session.close)
        session.open_demo(SAMPLE)
        session.demo.memory_delay_s = 0
        unknown = i18n.later(lambda: "fttune has no layout of map format 172 yet")
        with mock.patch.object(sending, "missing_layout", lambda compat: unknown):
            self.assertEqual(len(session.ecu_logs()["logs"]), 3)
            with self.assertRaises(ValueError) as caught:
                session.fetch_ecu_logs()
        self.assertIn("tune of the map slot it was recorded on", str(caught.exception))
        self.assertIn("no layout of map format 172", str(caught.exception))
        self.assertIsNone(session.state()["ecu_logs"])


@unittest.skipUnless(READY, NOT_READY)
class FetchFromAnEcuTakenForARealOneTest(unittest.TestCase):
    """The simulated ECU reached the way a real one is: files in the ECU-logs folder, the journal, the engine."""

    def setUp(self):
        self.folder, self.journal = (tempfile.mkdtemp(prefix="fttune-test-") for _ in range(2))
        for folder in (self.folder, self.journal):
            self.addCleanup(shutil.rmtree, folder, True)
        tune = mapfile.MapFile(sample_tune())
        self.device = demo.DemoUnit(tune)
        self.device.memory_delay_s = 0
        self.device.load(sending.buffers_of([edit.saved(tune)])[0])     # so that it has settings to read
        self.session = Session(ecu_logs=self.folder, journal=self.journal)
        self.addCleanup(self.session.close)
        self.session.follow(lambda: self.device, "usb")
        wait_for(lambda: self.session.frame()["age"] is not None and self.session.frame()["slot"] is not None)

    def wait(self, seconds=120.0):
        deadline = time.monotonic() + seconds
        while self.session.logbook.busy() and time.monotonic() < deadline:
            time.sleep(0.05)
        return self.session.state()["ecu_logs"]

    def journaled(self):
        lines = []
        for name in os.listdir(self.journal):
            with open(os.path.join(self.journal, name)) as fh:
                lines += [json.loads(line) for line in fh]
        return [line for line in lines if line["what"] == "log"]

    def test_with_the_engine_running_a_log_is_not_read_out_but_the_list_is(self):
        self.assertEqual(len(self.session.ecu_logs()["logs"]), 3)
        with self.assertRaises(ValueError) as caught:
            self.session.fetch_ecu_logs()
        self.assertIn("engine stopped", str(caught.exception))

    def test_a_log_goes_to_a_file_named_by_its_number_and_when_and_is_known_again_also_renamed(self):
        self.device.engine.stopped = True
        wait_for(lambda: self.session.frame()["values"].get(catalog.RPM) == 0)
        self.session.fetch_ecu_logs()
        done = self.wait()
        self.assertEqual(done["stage"], "done", done)
        file = done["file"]
        self.assertRegex(file, r"^Log 3, \d{4}-\d\d-\d\d \d\dh\d\d \[[0-9a-f]{10}\]\.ftml$")
        self.assertEqual(os.listdir(self.folder), [file])
        listed = self.session.ecu_logs()["logs"]
        self.assertEqual([entry["file"] for entry in listed], [None, None, file])
        shelf = logfile.Shelf(None, ecu_folder=self.folder)
        _recorded_matches(self, shelf.open(file), self.device.log_memory.logs[2]["recorded"], FORMAT)
        self.assertEqual(shelf.list()[0]["name"], file[:-len(" [%s].ftml" % listed[2]["mark"])])
        entry, = self.journaled()
        self.assertEqual((entry["log"], entry["bytes"], entry["who"]), (3, listed[2]["bytes"], "page"))
        self.assertIn(file, entry["outcome"])
        # renamed, its file keeps the mark it is known again by, and reading it out again goes to that file
        renamed = shelf.rename(file, "run #2 5.4s Interlagos")
        self.assertEqual(renamed, dict(renamed, file="run #2 5.4s Interlagos [%s].ftml" % listed[2]["mark"],
                                       name="run #2 5.4s Interlagos"))
        self.assertEqual([entry["file"] for entry in self.session.ecu_logs()["logs"]], [None, None, renamed["file"]])
        self.session.fetch_ecu_logs([3])
        self.assertEqual(self.wait()["file"], renamed["file"])
        self.assertEqual(os.listdir(self.folder), [renamed["file"]])

    def test_an_ecu_that_goes_silent_midway_leaves_no_file_and_says_so(self):
        self.device.engine.stopped = True
        wait_for(lambda: self.session.frame()["values"].get(catalog.RPM) == 0)
        self.device.memory_deaf_after = 40               # the list, then a few pieces of the log
        self.session.fetch_ecu_logs([2])
        failed = self.wait(60)
        self.assertEqual(failed["stage"], "failed")
        self.assertIn("stopped answering", failed["problem"])
        self.assertEqual(os.listdir(self.folder), [])
        entry, = self.journaled()
        self.assertIn("stopped answering", entry["outcome"])


@unittest.skipUnless(READY, NOT_READY)
class ALogsTuneIsNamedThroughTheSlotInUseTest(unittest.TestCase):
    """A log recorded on another map than the one in use: its slot's tune is read, and the slot's name through the slot
    in use, as FT Manager reads a slot's name. The simulated ECU keeps the names with the slot in use."""

    def setUp(self):
        self.folder, self.journal = (tempfile.mkdtemp(prefix="fttune-test-") for _ in range(2))
        for folder in (self.folder, self.journal):
            self.addCleanup(shutil.rmtree, folder, True)
        self.tune = mapfile.MapFile(sample_tune())
        self.device = demo.DemoUnit(self.tune, active_slot=1)          # the tune and its name in map slot 2 ...
        self.device.load(sending.buffers_of([edit.saved(self.tune)])[0])
        self.device.active_slot = 0                                     # ... and map slot 1 in use since
        self.session = Session(ecu_logs=self.folder, journal=self.journal)
        self.addCleanup(self.session.close)
        self.session.follow(lambda: self.device, "usb")
        wait_for(lambda: self.session.frame()["age"] is not None and self.session.frame()["slot"] == 0)

    def test_the_tune_of_the_logs_slot_has_its_name(self):
        unit = self.session.unit
        self.assertEqual(unit.slot_name(1, active_slot=1), "")         # asked through its own slot: it has none
        read = self.session.logbook._tune(unit, unit.status_payload, 1)
        self.assertEqual(read.name.strip(), self.tune.name.strip())


@unittest.skipUnless(HARNESS, "FuelTech's code cannot be run here (dotnet and the built harness)")
class AgainstFueltechsCodeTest(unittest.TestCase):
    """What fttune does itself, against FuelTech's own Device and converters run through the harness."""

    def device(self):
        device = demo.DemoUnit(mapfile.MapFile(SAMPLE))
        device.memory_delay_s = 0
        return device

    def test_its_list_of_logs_and_its_bytes_are_fueltechs_and_asked_for_the_same_way(self):
        theirs = self.device()
        log = demolog.Memory(demo.Engine(theirs.tune), 172, 0).logs[2]
        answers = yardstick.run_fueltech([{"op": "datalogger_dir", "filter": True},
                                        {"op": "read_memory", "dev": 1, "mem": 5, "index": log["start"],
                                         "size": log["end"] - log["start"]}], theirs)
        listed, data = answers[0]["result"], bytes.fromhex(answers[1]["result"])
        ours = self.device()
        link = Link(ours, poll_ms=5).start()
        self.addCleanup(link.close)
        unit = Unit(link)
        status = model.StatusInfo.parse(ours._status())
        found = logmemory.directory(lambda a, s: unit.read_memory(5, a, s), status)[0]
        asked_by_us = [p for c, p in ours.requests if c == READ_MEMORY]
        self.assertEqual(listed, [{"name": "Log %d" % n, "start": start, "end": end} for n, start, end in found])
        self.assertEqual(data, unit.read_memory(5, log["start"], log["end"] - log["start"]))
        asked_by_them = [p for c, p in theirs.requests if c == READ_MEMORY]
        self.assertEqual(asked_by_them[:len(asked_by_us)], asked_by_us)          # the list: the very same requests

    def test_a_list_that_is_out_of_order_is_read_as_fueltechs_code_reads_it(self):
        def spoilt():                   # the first log's page erased, the second's holding something that is no log
            device = self.device()
            device.log_memory = demolog.Memory(demo.Engine(device.tune), device.tune.compat, 0)
            first, second = (log["start"] for log in device.log_memory.logs[:2])
            device.log_memory.data[first:first + 2] = b"\xff\xff"
            device.log_memory.data[second:second + 2] = b"\x12\x34"
            return device
        listed = yardstick.run_fueltech([{"op": "datalogger_dir", "filter": True}], spoilt())[0]["result"]
        ours = spoilt()
        link = Link(ours, poll_ms=5).start()
        self.addCleanup(link.close)
        unit = Unit(link)
        found = logmemory.directory(lambda a, s: unit.read_memory(5, a, s), model.StatusInfo.parse(ours._status()))[0]
        self.assertEqual(len(found), 2)                 # the erased page to the third log, and the third log
        self.assertEqual(listed, [{"name": "Log %d" % n, "start": start, "end": end} for n, start, end in found])


@unittest.skipUnless(READY, NOT_READY)
class CutsAndSavingTest(unittest.TestCase):
    """A log read out of the simulated ECU: what cut its engine, as one; saved as it is, and opened again."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.mkdtemp(prefix="fttune-test-")
        cls.session = Session(ecu_logs=cls.folder)
        cls.session.open_demo(sample_tune())
        cls.session.demo.memory_delay_s = 0
        cls.server = serve(cls.session, port=0)
        cls.base = "http://127.0.0.1:%d" % cls.server.server_address[1]
        wait_for(lambda: cls.session.frame()["slot"] is not None)
        cls.session.fetch_ecu_logs([1])
        deadline = time.monotonic() + 120
        while cls.session.logbook.busy() and time.monotonic() < deadline:
            time.sleep(0.05)
        cls.file = cls.session.state()["ecu_logs"]["file"]
        cls.recorded = cls.session.demo.log_memory.logs[0]["recorded"]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.session.close()
        shutil.rmtree(cls.folder, True)

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=30) as reply:
            return reply.read(), reply.headers

    def test_what_cut_is_summed_up_by_cause(self):
        log = self.session.shelf.open(self.file)
        cutting = [word & 0xFF for word in self.recorded["cuts"] if word]
        self.assertTrue(cutting)
        summary, = log.describe()["cuts"]
        self.assertEqual((summary["cause"], summary["name"]), (7002, "Ign Cut - Rev limiter"))
        self.assertAlmostEqual(summary["seconds"], len(cutting) * demolog.CUT_EVERY_MS / 1000.0)
        self.assertEqual(summary["max"], max(cutting))

    def test_the_cuts_come_as_one_series_and_thinning_loses_none(self):
        log = self.session.shelf.open(self.file)
        whole = log.cuts(points=100000)
        step = demolog.CUT_EVERY_MS / 1000.0
        cut_for = sum(run[1] - run[0] for run in whole["runs"])
        self.assertAlmostEqual(cut_for, sum(1 for word in self.recorded["cuts"] if word) * step, places=3)
        self.assertEqual({run[2] for run in whole["runs"]}, {7002})
        few = log.cuts(points=4)                        # two stretches: each keeps its highest and when it cut
        self.assertLessEqual(len(few["runs"]), 2)
        self.assertEqual(max(run[3] for run in few["runs"]), whole["max"])
        self.assertEqual((few["runs"][0][0], few["runs"][-1][1]), (whole["runs"][0][0], whole["runs"][-1][1]))
        body, _ = self.get("/api/log/series?file=%s&channels=cuts,24&points=50" % urllib.parse.quote(self.file))
        cuts, speed = json.loads(body)["series"]
        self.assertEqual((cuts["id"], cuts["kind"], speed["id"]), ("cuts", "cuts", 24))
        self.assertTrue(cuts["runs"])

    def test_a_log_is_saved_as_the_very_bytes_and_opens_again_as_the_same_log(self):
        body, headers = self.get("/api/log/file?file=%s" % urllib.parse.quote(self.file))
        self.assertEqual(body, self.session.shelf.data(self.file))
        self.assertIn("attachment", headers["Content-Disposition"])
        self.assertIn(urllib.parse.quote(self.file), headers["Content-Disposition"])
        again = logfile.Shelf(None)
        again.add("saved.ftml", body)
        first, second = self.session.shelf.open(self.file), again.open("saved.ftml")
        self.assertEqual([(c.id, c.every_ms, list(c.values)) for c in first.channels],
                         [(c.id, c.every_ms, list(c.values)) for c in second.channels])
        self.assertEqual(again.data("saved.ftml"), body)
        with self.assertRaises(urllib.error.HTTPError):
            self.get("/api/log/file?file=nothing.ftml")

    def test_a_file_of_the_folder_is_saved_as_it_is_there(self):
        folder = tempfile.mkdtemp(prefix="fttune-test-")
        self.addCleanup(shutil.rmtree, folder, True)
        data = self.session.shelf.data(self.file)
        with open(os.path.join(folder, "kept.ftml"), "wb") as fh:
            fh.write(data)
        self.assertEqual(logfile.Shelf(folder).data("kept.ftml"), data)

    @unittest.skipUnless(HARNESS, "FuelTech's code cannot be run here (dotnet and the built harness)")
    def test_fueltechs_own_loader_reads_the_file_as_fttune_does(self):
        folder = tempfile.mkdtemp(prefix="fttune-test-")
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, "ours.ftml")
        with open(path, "wb") as fh:
            fh.write(self.session.shelf.data(self.file))
        theirs = fueltech.run([{"op": "log_summary", "path": path}])[0]
        self.assertNotIn("exception", theirs)
        theirs, mine = theirs["result"], logfile.LogFile(path)
        self.assertEqual((mine.software_version, mine.ecu, mine.tune.name), (theirs["sw_version"], theirs["ecu_info"],
                                                                             theirs["map_name"]))
        self.assertEqual(mine.recorded.strftime("%Y-%m-%d %H:%M:%S"), theirs["date_session"])
        self.assertEqual(len(mine.channels), len(theirs["channels"]))
        for ours, their in zip(mine.channels, theirs["channels"]):
            self.assertEqual((ours.id, ours.every_ms, len(ours.values), ours.kind),
                             (their["type"], their["sample_rate"], their["count"],
                              ["analog", "digital", "cut", "gear"][their["kind"]]))
            if their["count"]:
                self.assertEqual((min(ours.values), max(ours.values), ours.values[0], ours.values[-1]),
                                 (their["min"], their["max"], their["first"], their["last"]))


@unittest.skipUnless(READY, NOT_READY)
class EarlyFileTest(unittest.TestCase):
    """Where the session holds the slot's tune already, the log file is there before the tune is read again."""

    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="fttune-test-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.session = Session(ecu_logs=self.folder, settings_from_unit=True)
        self.addCleanup(self.session.close)
        self.session.open_demo(sample_tune())
        self.session.demo.memory_delay_s = 0
        self.assertTrue(wait_for(lambda: self.session.unit_tune is not None, 60))
        self.gate, self.asked = threading.Event(), threading.Event()
        reading = self.session.logbook._tune

        def held_back(unit, payload, slot):              # the fresh reading of the tune waits for the test
            self.asked.set()
            self.gate.wait(60)
            return self.fresh(reading, unit, payload, slot)
        self.fresh = lambda reading, unit, payload, slot: reading(unit, payload, slot)
        self.session.logbook._tune = held_back

    def state(self):
        return self.session.state()["ecu_logs"]

    def wait(self):
        deadline = time.monotonic() + 120
        while self.session.logbook.busy() and time.monotonic() < deadline:
            time.sleep(0.05)
        return self.state()

    def early(self):
        self.session.fetch_ecu_logs([3])
        self.assertTrue(self.asked.wait(60))
        early = self.state()
        self.assertEqual((early["stage"], early["early"], early["tune"]), ("reading the tune", True, "connected"), early)
        self.assertTrue(self.session.shelf.has(early["file"]))
        return early

    def test_the_early_file_is_there_first_and_the_fresh_one_takes_its_place(self):
        early = self.early()
        before = self.session.shelf.data(early["file"])
        self.gate.set()
        done = self.wait()
        self.assertEqual((done["stage"], done["file"], done["early"], done["tune"]), ("done", early["file"], False, "fresh"))
        self.assertEqual(done["files"], [early["file"]])
        log = self.session.shelf.open(done["file"])
        _recorded_matches(self, log, self.session.demo.log_memory.logs[2]["recorded"], FORMAT)
        self.assertNotEqual(self.session.shelf.data(done["file"]), before)          # made again, later, by itself

    def test_a_fresh_tune_that_cannot_be_read_leaves_the_early_file_and_says_so(self):
        def fails(reading, unit, payload, slot):
            raise logmemory.LogError("the tune could not be read")
        self.fresh = fails
        early = self.early()
        self.gate.set()
        failed = self.wait()
        self.assertEqual((failed["stage"], failed["file"], failed["tune"]), ("failed", early["file"], "connected"))
        self.assertIn("read when it connected", failed["problem"])
        self.assertIn("the tune could not be read", failed["problem"])
        self.assertTrue(self.session.shelf.has(early["file"]))

    def test_a_fresh_tune_stopped_leaves_the_early_file_and_says_so(self):
        early = self.early()
        self.assertTrue(self.session.stop_ecu_logs()["stopping"])       # it says so until the tune is read: that is one go
        self.gate.set()
        stopped = self.wait()
        self.assertEqual((stopped["stage"], stopped["file"], stopped["tune"]), ("stopped", early["file"], "connected"))
        self.assertIn("was stopped", stopped["problem"])
        self.assertTrue(self.session.shelf.has(early["file"]))

    def test_an_early_file_that_cannot_be_made_does_not_keep_the_log_from_being_read_out(self):
        made, asked = self.session.logbook._made, []

        def fails_the_first_time(*given):               # the tune the session holds does not make a file
            asked.append(given)
            if len(asked) == 1:
                raise logmemory.LogError("fttune cannot make a log file of it")
            return made(*given)
        self.session.logbook._made = fails_the_first_time
        self.gate.set()
        self.session.fetch_ecu_logs([3])
        done = self.wait()
        self.assertEqual((done["stage"], done["tune"], done["early"], done["problem"]), ("done", "fresh", False, None))
        self.assertEqual((len(asked), done["files"]), (2, [done["file"]]))
        _recorded_matches(self, self.session.shelf.open(done["file"]), self.session.demo.log_memory.logs[2]["recorded"], FORMAT)

    def test_stopped_before_there_is_an_early_file_it_keeps_nothing_and_reads_no_tune(self):
        made = self.session.logbook._made

        def stopped_meanwhile(*given):                   # told to stop while the early file is made
            self.session.stop_ecu_logs()
            return made(*given)
        self.session.logbook._made = stopped_meanwhile
        self.session.fetch_ecu_logs([3])
        stopped = self.wait()
        self.assertEqual((stopped["stage"], stopped["file"], stopped["files"], stopped["problem"]), ("stopped", None, [], None))
        self.assertFalse(self.asked.is_set())
        self.assertIsNone(self.session.ecu_logs()["logs"][2]["file"])


if __name__ == "__main__":
    unittest.main()
