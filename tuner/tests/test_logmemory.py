"""The logs an ECU keeps in its own memory: its list of them, reading one out, and FuelTech's own code making a log
file of it. The ECU is always the simulated one (demolog.py), also where the session is made to take it for a real
one; no log memory of a real ECU has been seen."""
import json
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

from fttune import catalog, demo, demolog, edit, logfile, logmemory, mapfile, sending
from fttune.link import Link, READ_MEMORY
from fttune.session import Session
from fttune.unit import Refused, Stopped, Unit
from ftflash import model

from tests.test_session import SAMPLE, wait_for

THERE = os.path.exists(SAMPLE)
HARNESS = THERE and sending.harness() is not None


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


@unittest.skipUnless(HARNESS, "FuelTech's code cannot be run here (dotnet and the built harness)")
class FetchOnTheSimulatedEcuTest(unittest.TestCase):
    """Reading logs out of the simulated ECU through the session: nothing written to disk, the log on the shelf."""

    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="fttune-test-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.session = Session(ecu_logs=self.folder)
        self.addCleanup(self.session.close)
        self.session.open_demo(SAMPLE)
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
            _recorded_matches(self, log, self.session.demo.log_memory.logs[number - 1]["recorded"], 172)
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


@unittest.skipUnless(THERE, "FT Manager's sample maps are not here")
class WithoutFueltechsCodeTest(unittest.TestCase):
    def test_the_list_is_read_and_a_log_is_not_and_it_says_why(self):
        session = Session(ecu_logs=tempfile.mkdtemp(prefix="fttune-test-"))
        self.addCleanup(session.close)
        session.open_demo(SAMPLE)
        session.demo.memory_delay_s = 0
        with mock.patch.object(sending, "harness", lambda: None):
            self.assertEqual(len(session.ecu_logs()["logs"]), 3)
            with self.assertRaises(ValueError) as caught:
                session.fetch_ecu_logs()
        self.assertIn("dotnet", str(caught.exception))

    def test_an_older_harness_is_said_to_need_building_again(self):
        class Old:
            @staticmethod
            def run(calls):
                return [{"op": calls[0]["op"], "exception": "unknown op log_from_memory"}]
        with mock.patch.object(sending, "harness", lambda: Old):
            with self.assertRaises(logmemory.LogError) as caught:
                logmemory.decode(b"\xaa\xaa" * 128, 182, b"", "Log 1", 2560, 2816)
        self.assertIn("build it again", str(caught.exception))


@unittest.skipUnless(HARNESS, "FuelTech's code cannot be run here (dotnet and the built harness)")
class FetchFromAnEcuTakenForARealOneTest(unittest.TestCase):
    """The simulated ECU reached the way a real one is: files in the ECU-logs folder, the journal, the engine."""

    def setUp(self):
        self.folder, self.journal = (tempfile.mkdtemp(prefix="fttune-test-") for _ in range(2))
        for folder in (self.folder, self.journal):
            self.addCleanup(shutil.rmtree, folder, True)
        tune = mapfile.MapFile(SAMPLE)
        self.device = demo.DemoUnit(tune)
        self.device.memory_delay_s = 0
        self.device.load(sending.buffers_of([edit.saved(tune)])[0])     # so that FuelTech's code can read its tune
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

    def test_a_log_goes_to_a_file_named_after_the_ecu_and_is_known_again(self):
        self.device.engine.stopped = True
        wait_for(lambda: self.session.frame()["values"].get(catalog.RPM) == 0)
        self.session.fetch_ecu_logs()
        done = self.wait()
        self.assertEqual(done["stage"], "done", done)
        file = done["file"]
        self.assertTrue(file.startswith("550DEMO00000SIM00-log3-") and file.endswith(".ftml"), file)
        self.assertEqual(os.listdir(self.folder), [file])
        listed = self.session.ecu_logs()["logs"]
        self.assertEqual([entry["file"] for entry in listed], [None, None, file])
        shelf = logfile.Shelf(None, ecu_folder=self.folder)
        _recorded_matches(self, shelf.open(file), self.device.log_memory.logs[2]["recorded"], 172)
        entry, = self.journaled()
        self.assertEqual((entry["log"], entry["bytes"], entry["who"]), (3, listed[2]["bytes"], "page"))
        self.assertIn(file, entry["outcome"])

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
        answers = sending.run_fueltech([{"op": "datalogger_dir", "filter": True},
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
        listed = sending.run_fueltech([{"op": "datalogger_dir", "filter": True}], spoilt())[0]["result"]
        ours = spoilt()
        link = Link(ours, poll_ms=5).start()
        self.addCleanup(link.close)
        unit = Unit(link)
        found = logmemory.directory(lambda a, s: unit.read_memory(5, a, s), model.StatusInfo.parse(ours._status()))[0]
        self.assertEqual(len(found), 2)                 # the erased page to the third log, and the third log
        self.assertEqual(listed, [{"name": "Log %d" % n, "start": start, "end": end} for n, start, end in found])

    def test_each_header_layout_from_format_134_on_reads_back_as_recorded(self):
        tools = sending.harness()
        with open(SAMPLE, "rb") as fh:
            tune = fh.read()
        folder = tempfile.mkdtemp(prefix="fttune-test-")
        self.addCleanup(shutil.rmtree, folder, True)
        with open(os.path.join(folder, "tune.ftm"), "wb") as fh:
            fh.write(tune)
        formats, calls, made = (134, 146, 149, 150, 156, 158, 163, 171, 182, 189), [], {}
        for compat in formats:
            words, recorded = demolog.log_words(demo.Engine(mapfile.MapFile(SAMPLE)), compat, 10, 9.5, 1, 1)
            made[compat] = recorded
            with open(os.path.join(folder, "%d.bin" % compat), "wb") as fh:
                fh.write(demolog.laid_out(words))
            calls.append({"op": "log_from_memory", "path": os.path.join(folder, "%d.bin" % compat), "compat": compat,
                          "tune": os.path.join(folder, "tune.ftm"), "name": "Log 1", "start": 2560, "end": 2560,
                          "save_to": os.path.join(folder, "%d.ftml" % compat), "software": "fttune"})
        for compat, answer in zip(formats, tools.run(calls)):
            self.assertNotIn("exception", answer, compat)
            self.assertEqual((answer["result"]["saved"], answer["result"]["slot"]), (True, 1), compat)
            _recorded_matches(self, logfile.LogFile(os.path.join(folder, "%d.ftml" % compat)), made[compat], compat)


if __name__ == "__main__":
    unittest.main()
