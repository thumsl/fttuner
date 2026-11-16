"""FT Manager's log files (.ftml)."""
import glob
import os
import shutil
import sys
import tempfile
import unittest

from fttune import logfile

TUNER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLES = os.path.join(os.path.dirname(TUNER), "installer-payload", "C:", "Fueltech", "Samples")
TURBO = os.path.join(SAMPLES, "660ft - Street LS E85 single turbo 5.037s.ftml")
sys.path.insert(0, os.path.join(TUNER, "tools"))
import fueltech                                                      # noqa: E402


@unittest.skipUnless(os.path.exists(TURBO), "FT Manager's sample logs are not here")
class SampleLogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.log = logfile.LogFile(TURBO)

    def test_says_what_recorded_it_and_when(self):
        log = self.log
        self.assertEqual((log.name, log.software_version, log.ecu), ("660ft - Street LS E85 single turbo 5.037s", "2.11",
                                                                     "FT500 SFI (2.11.00) map #2: 388 advanced"))
        self.assertEqual(log.recorded.strftime("%Y-%m-%d"), "2016-04-21")

    def test_engine_speed_channel_has_its_name_unit_and_readings(self):
        speed = self.log.channel(24)
        self.assertEqual((speed.label, speed.unit, speed.kind, speed.every_ms), ("RPM", "rpm", "analog", 10))
        self.assertEqual((len(speed.values), min(speed.values), max(speed.values)), (4084, 544.0, 7315.0))

    def test_time_runs_from_the_moment_ft_manager_calls_zero(self):
        log, speed = self.log, self.log.channel(24)
        self.assertAlmostEqual(log.zero_s, 30.51)
        self.assertAlmostEqual(speed.time(0, log.zero_s), 0.01 - 30.51)
        self.assertAlmostEqual(log.start_s, 0.01 - 30.51)
        self.assertAlmostEqual(log.end_s, 40.84 - 30.51)
        self.assertAlmostEqual(log.duration_s, 40.83)

    def test_the_run_is_the_stretch_ft_manager_shows_first(self):
        start, end = self.log.run
        self.assertAlmostEqual(start, -0.4616, places=3)
        self.assertAlmostEqual(end, 5.6230, places=3)

    def test_channels_say_what_kind_of_value_they_hold(self):
        kinds = {}
        for channel in self.log.channels:
            kinds[channel.kind] = kinds.get(channel.kind, 0) + 1
        self.assertEqual(kinds, {"analog": 28, "digital": 6, "cut": 13, "gear": 1})

    def test_the_tune_that_was_in_the_unit_comes_with_the_log(self):
        tune = self.log.tune
        self.assertEqual(tune.name, "388 advanced")
        self.assertFalse(tune.table(46).empty)

    def test_what_cut_the_engine_is_summed_up_by_cause(self):
        summary, = self.log.describe()["cuts"]               # the 2-step on the start line
        self.assertEqual((summary["cause"], summary["seconds"], summary["max"]), (7005, 0.62, 78.0))
        self.assertEqual(summary["name"], self.log.channel(7005).label)
        cuts, = self.log.series(["cuts"], points=100000)
        self.assertEqual(({run[2] for run in cuts["runs"]}, cuts["max"]), ({7005}, 78.0))
        self.assertAlmostEqual(sum(run[1] - run[0] for run in cuts["runs"]), 0.62, places=6)
        self.assertEqual(len(self.log.cuts(points=2)["runs"]), 1)        # thinned to one stretch: still there

    def test_a_log_in_which_nothing_cut_says_so(self):
        quiet = logfile.LogFile(os.path.join(SAMPLES, "Dyno - Naturally Aspirated Big Block Chevy 850ci.ftml"))
        self.assertEqual((quiet.describe()["cuts"], quiet.cuts()["runs"]), ([], []))

    def test_summary_lists_every_channel_with_its_extremes(self):
        summary = self.log.describe()
        self.assertEqual((summary["name"], summary["channels_count"]), (self.log.name, 48))
        speed = next(c for c in summary["channels"] if c["id"] == 24)
        self.assertEqual((speed["label"], speed["unit"], speed["samples"], speed["min"], speed["max"]),
                         ("RPM", "rpm", 4084, 544.0, 7315.0))
        self.assertTrue(speed["shown"])
        self.assertNotIn("values", speed)

    def test_unknown_channel_is_none(self):
        self.assertIsNone(self.log.channel(999999))


@unittest.skipUnless(os.path.exists(TURBO), "FT Manager's sample logs are not here")
class SeriesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.log = logfile.LogFile(TURBO)

    def test_whole_channel_when_it_fits(self):
        series = self.log.series([24], start=0.0, end=1.0, points=1000)[0]
        self.assertEqual(series["id"], 24)
        self.assertEqual(len(series["seconds"]), len(series["values"]))
        self.assertEqual(len(series["values"]), 101)                   # every reading from 0.00 to 1.00 s
        self.assertAlmostEqual(series["seconds"][0], 0.0, places=6)
        self.assertAlmostEqual(series["seconds"][-1], 1.0, places=6)

    def test_long_stretch_is_thinned_without_losing_its_peaks(self):
        speed = self.log.channel(24)
        series = self.log.series([24], points=200)[0]
        self.assertLessEqual(len(series["values"]), 200)
        self.assertEqual((min(series["values"]), max(series["values"])), (min(speed.values), max(speed.values)))
        self.assertEqual(series["seconds"], sorted(series["seconds"]))

    def test_stretch_is_summed_up_too(self):
        series = self.log.series([24], start=0.0, end=1.0, points=10)[0]
        speed = self.log.channel(24)
        inside = [v for i, v in enumerate(speed.values) if -1e-9 <= speed.time(i, self.log.zero_s) <= 1.0 + 1e-9]
        self.assertEqual((series["samples"], series["min"], series["max"]), (len(inside), min(inside), max(inside)))
        self.assertAlmostEqual(series["mean"], sum(inside) / len(inside), places=6)

    def test_stretch_outside_the_log_is_empty(self):
        series = self.log.series([24], start=1000.0, end=1001.0)[0]
        self.assertEqual((series["samples"], series["values"]), (0, []))

    def test_channel_the_log_does_not_have_is_refused(self):
        with self.assertRaises(KeyError):
            self.log.series([999999])


@unittest.skipUnless(os.path.exists(TURBO), "FT Manager's sample logs are not here")
class OnTableTest(unittest.TestCase):
    """Where on a table of its tune the engine was during a log, and what a channel read there."""

    @classmethod
    def setUpClass(cls):
        cls.log = logfile.LogFile(TURBO)
        cls.found = cls.log.on_table(46, 231)               # lambda over the main ignition table (by MAP)

    def test_names_the_table_and_the_channel(self):
        found = self.found
        self.assertEqual((found["table"]["title"], found["table"]["value_unit"]), ("Main ignition table (by MAP)", "°"))
        self.assertEqual((found["channel"]["label"], found["channel"]["unit"]), ("O2 Closed Loop", "λ"))
        self.assertEqual((found["row_axis"]["label"], found["column_axis"]["label"]), ("RPM", "MAP"))

    def test_every_reading_lands_in_exactly_one_cell(self):
        self.assertEqual(sum(cell["readings"] for cell in self.found["cells"]), len(self.log.channel(231).values))
        self.assertEqual(self.found["readings"], len(self.log.channel(231).values))

    def test_cell_says_what_the_table_holds_there_and_what_the_channel_read(self):
        tune_table = self.log.tune.table(46)
        for cell in self.found["cells"]:
            i, j = tune_table.rows.index(cell["row"]), tune_table.columns.index(cell["column"])
            self.assertEqual(cell["table_value"], tune_table.cells[i][j])
            self.assertTrue(cell["min"] <= cell["mean"] <= cell["max"])
            self.assertAlmostEqual(cell["seconds"], cell["readings"] * 0.01)

    def test_a_cell_matches_counting_by_hand(self):
        log, table = self.log, self.log.tune.table(46)
        speed, pressure, lam = log.channel(24), log.channel(1), log.channel(231)
        busiest = max(self.found["cells"], key=lambda cell: cell["readings"])
        mine = []
        for index, value in enumerate(lam.values):          # all three are sampled every 10 ms, so index for index
            r, c = table.locate(speed.values[index], pressure.values[index])
            if (table.rows[int(round(r))], table.columns[int(round(c))]) == (busiest["row"], busiest["column"]):
                mine.append(value)
        self.assertEqual((busiest["readings"], busiest["min"], busiest["max"]), (len(mine), min(mine), max(mine)))
        self.assertAlmostEqual(busiest["mean"], sum(mine) / len(mine), places=9)

    def test_only_a_stretch_of_the_log_can_be_looked_at(self):
        run = self.log.on_table(46, 231, start=0.0, end=5.0)
        self.assertEqual(run["readings"], 501)
        self.assertLess(len(run["cells"]), len(self.found["cells"]) + 1)

    def test_table_without_known_axes_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            self.log.on_table(59, 231)
        self.assertIn("axes", str(caught.exception))

    def test_channel_or_table_the_log_does_not_have_is_refused(self):
        with self.assertRaises(KeyError):
            self.log.on_table(46, 999999)
        with self.assertRaises(KeyError):
            self.log.on_table(99999, 231)


@unittest.skipUnless(os.path.exists(TURBO), "FT Manager's sample logs are not here")
class ShelfTest(unittest.TestCase):
    """The logs of one folder."""

    def setUp(self):
        self.shelf = logfile.Shelf(SAMPLES)

    def test_lists_the_log_files_of_the_folder_and_nothing_else(self):
        listed = self.shelf.list()
        self.assertEqual(sorted(entry["file"] for entry in listed), sorted(
            name for name in os.listdir(SAMPLES) if name.endswith(".ftml")))
        self.assertEqual(len(listed), 3)
        self.assertTrue(all(entry["bytes"] > 100000 for entry in listed))

    def test_opens_a_log_by_its_file_name(self):
        self.assertEqual(self.shelf.open(os.path.basename(TURBO)).software_version, "2.11")

    def test_opened_log_is_kept_for_the_next_question(self):
        name = os.path.basename(TURBO)
        self.assertIs(self.shelf.open(name), self.shelf.open(name))

    def test_names_that_point_outside_the_folder_are_refused(self):
        for name in ("../Samples/" + os.path.basename(TURBO), "/etc/passwd", "..", ""):
            with self.assertRaises(KeyError, msg=name):
                self.shelf.open(name)

    def test_file_that_is_not_there_is_refused(self):
        with self.assertRaises(KeyError):
            self.shelf.open("nothing.ftml")

    def test_log_handed_over_as_bytes_is_listed_first_and_can_be_opened(self):
        shelf = logfile.Shelf(SAMPLES)
        with open(TURBO, "rb") as fh:
            entry = shelf.add("my run.ftml", fh.read())
        self.assertEqual((entry["file"], entry["added"]), ("my run.ftml", True))
        self.assertEqual(shelf.list()[0]["file"], "my run.ftml")
        self.assertEqual(len(shelf.list()), 4)
        self.assertEqual(shelf.open("my run.ftml").software_version, "2.11")
        self.assertEqual(shelf.open("my run.ftml").name, "my run")

    def test_handing_over_works_without_a_folder(self):
        shelf = logfile.Shelf(None)
        with open(TURBO, "rb") as fh:
            shelf.add("one.ftml", fh.read())
        self.assertEqual([entry["file"] for entry in shelf.list()], ["one.ftml"])

    def test_only_the_file_name_of_what_is_handed_over_is_kept(self):
        shelf = logfile.Shelf(None)
        with open(TURBO, "rb") as fh:
            entry = shelf.add("C:\\Users\\someone\\logs/../run 7.ftml", fh.read())
        self.assertEqual(entry["file"], "run 7.ftml")

    def test_bytes_that_are_not_a_log_are_refused(self):
        shelf = logfile.Shelf(None)
        with self.assertRaises(ValueError) as caught:
            shelf.add("notes.ftml", b"just some text, not a log")
        self.assertIn("not an FT Manager log", str(caught.exception))
        self.assertEqual(shelf.list(), [])

    def test_only_the_last_few_handed_over_are_kept(self):
        shelf = logfile.Shelf(None, keep_added=2)
        with open(TURBO, "rb") as fh:
            data = fh.read()
        for name in ("a.ftml", "b.ftml", "c.ftml"):
            shelf.add(name, data)
        self.assertEqual(sorted(entry["file"] for entry in shelf.list()), ["b.ftml", "c.ftml"])

    def test_shelf_without_a_folder_is_empty(self):
        self.assertEqual(logfile.Shelf(None).list(), [])
        self.assertEqual(logfile.Shelf("/nonexistent/folder").list(), [])


class NotALogTest(unittest.TestCase):
    def test_file_that_is_not_a_log_is_refused_in_plain_words(self):
        with self.assertRaises(ValueError) as caught:
            logfile.LogFile(__file__)
        self.assertIn("not an FT Manager log", str(caught.exception))

    def test_old_channel_numbers_are_brought_up_to_date(self):
        self.assertEqual(logfile.current_channel_number(500, file_version=28), 5000)
        self.assertEqual(logfile.current_channel_number(500, file_version=33), 500)
        self.assertEqual(logfile.current_channel_number(24, file_version=28), 24)


@unittest.skipUnless(fueltech.available() and os.path.exists(TURBO), "needs the FuelTech-code harness and the sample logs")
class AgainstFuelTechTest(unittest.TestCase):
    """Every sample log, read here and by FuelTech's own loader."""

    def test_every_channel_of_every_sample_log_reads_the_same(self):
        folder = tempfile.mkdtemp()                                # FuelTech's loader gets copies, never the originals
        self.addCleanup(shutil.rmtree, folder)
        paths = sorted(glob.glob(os.path.join(SAMPLES, "*.ftml")))
        copies = [shutil.copy(path, folder) for path in paths]
        answers = fueltech.run([{"op": "log_summary", "path": copy} for copy in copies])
        compared = 0
        for path, answer in zip(paths, answers):
            self.assertNotIn("exception", answer, path)
            theirs, mine = answer["result"], logfile.LogFile(path)
            self.assertEqual((mine.software_version, mine.ecu), (theirs["sw_version"], theirs["ecu_info"]), path)
            self.assertEqual(mine.recorded.strftime("%Y-%m-%d %H:%M:%S"), theirs["date_session"], path)
            self.assertEqual(mine.tune.name, theirs["map_name"], path)
            self.assertAlmostEqual(mine.zero_s, theirs["offset_time"])
            self.assertEqual(len(mine.channels), len(theirs["channels"]), path)
            for ours, their in zip(mine.channels, theirs["channels"]):
                where = "%s, channel %d" % (os.path.basename(path), their["type"])
                self.assertEqual((ours.id, ours.every_ms, len(ours.values), ours.shown),
                                 (their["type"], their["sample_rate"], their["count"], their["visible"]), where)
                self.assertEqual(ours.kind, ["analog", "digital", "cut", "gear"][their["kind"]], where)
                if their["count"]:
                    self.assertEqual((min(ours.values), max(ours.values), ours.values[0], ours.values[-1]),
                                     (their["min"], their["max"], their["first"], their["last"]), where)
                    total = 0.0
                    for value in ours.values:
                        total += value
                    self.assertEqual(total, their["sum"], where)
                    self.assertAlmostEqual(ours.time(0, mine.zero_s), their["time_first"], places=9, msg=where)
                    self.assertAlmostEqual(ours.time(len(ours.values) - 1, mine.zero_s), their["time_last"], places=9,
                                           msg=where)
                compared += 1
        self.assertEqual(compared, 141)


if __name__ == "__main__":
    unittest.main()
