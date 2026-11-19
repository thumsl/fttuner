"""FT Manager's log files (.ftml)."""
import glob
import os
import shutil
import sys
import tempfile
import unittest

from fttune import catalog, i18n, logfile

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
def a_log(channels):
    """A log that holds just these channels: {number: (kind, every ms, readings)}."""
    log = object.__new__(logfile.LogFile)
    known = catalog.channels(catalog.NEWEST)
    log.channels = [logfile.Channel(number, kind, every, [float(value) for value in values], True, known.get(number))
                    for number, (kind, every, values) in channels.items()]
    log._by_number = {channel.id: channel for channel in log.channels}
    log.zero_s, log._combined, log._why = 0.0, None, None
    return log


def readings(count, **at):
    """``count`` readings, 0 but where named: readings(8, _2=90, _3=90)."""
    return [at.get("_%d" % index, 0) for index in range(count)]


SAFE_MODE, REV_LIMITER, BURNOUT_LIMITER, TWO_STEP, EVENTS = 7001, 7002, 7004, 7005, 92
OVERBOOST, EGT_1_HIGH, CLOSED_LOOP_LIMITS, MISSED_TOOTH = 1271, 1235, 1278, 3


class CutsTest(unittest.TestCase):
    """What cut the engine, seen as one: what counts as a cut, and what a cut by the safe mode is told with."""

    def test_a_cut_that_is_the_first_reading_alone_is_no_cut(self):
        log = a_log({BURNOUT_LIMITER: ("cut", 10, readings(40, _0=2)), SAFE_MODE: ("cut", 10, readings(40))})
        self.assertEqual((log.cut_summary(), log.cuts()["runs"]), ([], []))
        self.assertEqual(log.channel(BURNOUT_LIMITER).values[0], 2.0)        # FT Manager's own channel is as it was

    def test_a_cut_that_goes_on_from_the_first_reading_is_one(self):
        log = a_log({TWO_STEP: ("cut", 10, readings(40, _0=60, _1=60, _2=55))})
        summary, = log.cut_summary()
        self.assertEqual((summary["cause"], summary["seconds"], summary["first_s"], summary["max"]), (TWO_STEP, 0.03, 0.01, 60.0))
        self.assertEqual(log.cuts()["runs"], [[0.01, 0.03, TWO_STEP, 60.0], [0.03, 0.04, TWO_STEP, 55.0]])

    def test_another_cause_right_after_the_first_reading_leaves_the_first_out(self):
        log = a_log({BURNOUT_LIMITER: ("cut", 10, readings(40, _0=3)), REV_LIMITER: ("cut", 10, readings(40, _1=50, _2=50))})
        self.assertEqual([cut["cause"] for cut in log.cut_summary()], [REV_LIMITER])

    def test_a_cut_by_the_safe_mode_is_told_with_the_events_noted_as_it_began(self):
        cut = readings(60, **{"_%d" % index: 90 for index in list(range(10, 16)) + list(range(30, 40))})
        noted = readings(60, _5=CLOSED_LOOP_LIMITS, _10=OVERBOOST, _11=CLOSED_LOOP_LIMITS, _30=EGT_1_HIGH, _35=MISSED_TOOTH)
        log = a_log({SAFE_MODE: ("cut", 10, cut), EVENTS: ("analog", 10, noted)})
        self.assertEqual(log.cuts()["why"], [
            {"s": 0.11, "cause": SAFE_MODE, "events": [OVERBOOST], "names": ["Overboost"]},
            {"s": 0.31, "cause": SAFE_MODE, "events": [EGT_1_HIGH], "names": ["EGT Cyl. #1 - High Temperature"]}])
        summary, = log.cut_summary()
        self.assertEqual((summary["seconds"], summary["why"]), (0.16, ["Overboost", "EGT Cyl. #1 - High Temperature"]))
        self.assertEqual([why["s"] for why in log.cuts(0.2, 0.5)["why"]], [0.31])         # of the stretch asked for
        self.assertEqual(log.series(["cuts"])[0]["why"], log.cuts()["why"])

    def test_the_names_of_the_events_are_ft_managers_in_the_language_asked_in(self):
        log = a_log({SAFE_MODE: ("cut", 10, readings(20, _5=90)), EVENTS: ("analog", 10, readings(20, _5=OVERBOOST))})
        i18n.use("pt")
        try:
            self.assertEqual(log.cut_summary()[0]["why"], ["Excesso de pressão de turbo"])
        finally:
            i18n.use("en")

    def test_a_cut_by_the_safe_mode_with_nothing_noted_then_says_no_reason(self):
        log = a_log({SAFE_MODE: ("cut", 10, readings(20, _5=90, _6=90)), EVENTS: ("analog", 10, readings(20, _3=OVERBOOST, _7=OVERBOOST))})
        self.assertEqual((log.cuts()["why"], log.cut_summary()[0]["why"]), ([], []))
        without = a_log({SAFE_MODE: ("cut", 10, readings(20, _5=90))})              # a log without the channel of events
        self.assertEqual((without.cuts()["why"], without.cut_summary()[0]["why"], without.events()), ([], [], []))

    def test_only_the_safe_mode_is_given_a_reason(self):
        log = a_log({REV_LIMITER: ("cut", 10, readings(20, _5=40)), SAFE_MODE: ("cut", 10, readings(20)),
                     EVENTS: ("analog", 10, readings(20, _5=MISSED_TOOTH))})
        self.assertEqual((log.cuts()["why"], log.cut_summary()[0]["why"]), ([], []))

    def test_events_sampled_less_often_than_the_cuts_are_matched_by_the_reading_that_holds_the_moment(self):
        # the cut begins at 0.07 s; the events' reading that holds that moment is the one at 0.08 s, not the one at 0.06 s
        log = a_log({SAFE_MODE: ("cut", 10, readings(20, _6=90, _7=90)), EVENTS: ("analog", 20, readings(10, _3=OVERBOOST))})
        self.assertEqual([why["events"] for why in log.cuts()["why"]], [[OVERBOOST]])
        before = a_log({SAFE_MODE: ("cut", 10, readings(20, _6=90, _7=90)), EVENTS: ("analog", 20, readings(10, _2=OVERBOOST))})
        self.assertEqual(before.cuts()["why"], [])

    def test_an_event_ft_manager_has_no_name_for_is_told_by_its_number(self):
        log = a_log({SAFE_MODE: ("cut", 10, readings(20, _5=90)), EVENTS: ("analog", 10, readings(20, _5=999))})
        self.assertEqual(log.cuts()["why"][0]["names"], ["Event 999"])

    def test_what_the_ecu_noted_is_listed_with_its_moments(self):
        log = a_log({EVENTS: ("analog", 10, readings(20, _3=CLOSED_LOOP_LIMITS, _5=OVERBOOST))})
        self.assertEqual(log.events(), [(0.04, CLOSED_LOOP_LIMITS), (0.06, OVERBOOST)])
        self.assertEqual(log.events(0.05, 0.2), [(0.06, OVERBOOST)])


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
        self.assertEqual(sum(cell["readings"] + cell["left_out"] for cell in self.found["cells"]),
                         len(self.log.channel(231).values))
        self.assertEqual(self.found["readings"], len(self.log.channel(231).values))
        self.assertEqual(self.found["left_out"], sum(cell["left_out"] for cell in self.found["cells"]))
        self.assertEqual(self.found["bounds"], {"low": 0.6, "high": 1.3, "from": "autotune"})

    def test_cell_says_what_the_table_holds_there_and_what_the_channel_read(self):
        tune_table = self.log.tune.table(46)
        for cell in self.found["cells"]:
            i, j = tune_table.rows.index(cell["row"]), tune_table.columns.index(cell["column"])
            self.assertEqual(cell["table_value"], tune_table.cells[i][j])
            if cell["readings"]:
                self.assertTrue(0.6 <= cell["min"] <= cell["mean"] <= cell["max"] <= 1.3)
            self.assertAlmostEqual(cell["seconds"], (cell["readings"] + cell["left_out"]) * 0.01)

    def test_a_cell_matches_counting_by_hand(self):
        log, table = self.log, self.log.tune.table(46)
        speed, pressure, lam = log.channel(24), log.channel(1), log.channel(231)
        busiest = max(self.found["cells"], key=lambda cell: cell["readings"])
        mine = []
        for index, value in enumerate(lam.values):          # all three are sampled every 10 ms, so index for index
            r, c = table.locate(speed.values[index], pressure.values[index])
            if (table.rows[int(round(r))], table.columns[int(round(c))]) == (busiest["row"], busiest["column"]) \
                    and 0.6 <= value <= 1.3:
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


class _Tune:
    """A log's tune with one table in it."""

    def __init__(self, table):
        self._table = table

    def table(self, parameter):
        return self._table if parameter == self._table.kind.parameter else None


def _made_up_log(readings):
    """A log of our own, sampled every 100 ms: engine speed, MAP and channels' readings ({number: [values]}), over
    a main fuel table (by MAP) of two by two cells: 1000 and 3000 rpm, 0 and 1 bar."""
    from fttune import tables
    known = catalog.channels(catalog.NEWEST)
    log = logfile.LogFile.__new__(logfile.LogFile)
    log.zero_s = 0.0
    log.channels = [logfile.Channel(number, "analog", 100, values, True, known.get(number))
                    for number, values in readings.items()]
    log._by_number = {channel.id: channel for channel in log.channels}
    log._tune = _Tune(tables.Table(catalog.tables(catalog.NEWEST)[42], [1000.0, 3000.0], [0.0, 1.0], [[1.0, 2.0], [3.0, 4.0]]))
    return log


class OnTableBoundsTest(unittest.TestCase):
    """What a lambda sensor reads while it measures nothing (up to 9.99) is left out of a log laid over a table."""

    def setUp(self):
        # the first three readings in the cell 1000 rpm, 0 bar; the last three in 3000 rpm, 1 bar
        self.log = _made_up_log({24: [1000.0, 1000.0, 1000.0, 3000.0, 3000.0, 3000.0], 1: [0.0, 0.0, 0.0, 1.0, 1.0, 1.0],
                                 231: [0.9, 1.1, 9.99, 9.99, 0.5, 9.99],          # lambda as the closed loop reads it
                                 204: [0.95, 9.99, 1.0, 1.4, 1.4, 1.4],           # the general O2 sensor
                                 151: [0.55, 0.55, 0.55, 0.9, 0.9, 0.9],          # the lambda target the ECU sets
                                 152: [-50.0, 5.0, 60.0, 0.0, 0.0, 0.0]})         # the correction (%)

    def cell(self, found, row, column):
        return next(cell for cell in found["cells"] if (cell["row"], cell["column"]) == (row, column))

    def test_readings_outside_autotunes_bounds_are_left_out_of_a_lambda_channels_means(self):
        found = self.log.on_table(42, 231)
        self.assertEqual((found["readings"], found["left_out"]), (6, 4))
        self.assertEqual(found["bounds"], {"low": 0.6, "high": 1.3, "from": "autotune"})
        first = self.cell(found, 1000.0, 0.0)
        self.assertEqual((first["readings"], first["left_out"], first["min"], first["max"]), (2, 1, 0.9, 1.1))
        self.assertAlmostEqual(first["mean"], 1.0)
        self.assertAlmostEqual(first["seconds"], 0.3)        # the engine was there all along

    def test_a_cell_with_nothing_kept_has_no_mean(self):
        last = self.cell(self.log.on_table(42, 231), 3000.0, 1.0)
        self.assertEqual((last["readings"], last["left_out"], last["min"], last["mean"], last["max"]), (0, 3, None, None, None))

    def test_the_owners_bounds_for_autotune_are_taken(self):
        found = self.log.on_table(42, 204, lambda_bounds=(0.6, 1.5))
        self.assertEqual((found["left_out"], found["bounds"]["high"]), (1, 1.5))
        self.assertAlmostEqual(self.cell(found, 3000.0, 1.0)["mean"], 1.4)

    def test_bounds_given_by_the_caller_are_kept_to(self):
        found = self.log.on_table(42, 231, bounds=(None, 1.0), lambda_bounds=(0.6, 1.5))
        self.assertEqual((found["bounds"], found["left_out"]), ({"low": None, "high": 1.0, "from": "given"}, 4))
        self.assertEqual(self.cell(found, 3000.0, 1.0)["mean"], 0.5)
        with self.assertRaises(ValueError):
            self.log.on_table(42, 231, bounds=(1.2, 0.8))

    def test_every_reading_can_be_asked_for(self):
        found = self.log.on_table(42, 231, bounds=logfile.EVERY)
        self.assertEqual((found["left_out"], found["bounds"]["from"]), (0, "every"))
        self.assertAlmostEqual(self.cell(found, 1000.0, 0.0)["mean"], (0.9 + 1.1 + 9.99) / 3)

    def test_a_channel_that_is_no_lambda_sensor_keeps_every_reading_unless_bounds_are_given(self):
        for number in (151, 152):                           # the target is set by the ECU, the correction is in %
            found = self.log.on_table(42, number)
            self.assertEqual((found["left_out"], found["bounds"]["from"]), (0, "every"), number)
        self.assertAlmostEqual(self.cell(self.log.on_table(42, 151), 1000.0, 0.0)["mean"], 0.55)
        found = self.log.on_table(42, 152, bounds=(-20, 20))
        self.assertEqual(found["left_out"], 2)
        self.assertEqual(self.cell(found, 1000.0, 0.0)["mean"], 5.0)

    def test_lambda_sensors_are_told_by_the_catalogs_unit_and_range_and_not_by_a_name(self):
        from fttune import session
        known = catalog.channels(catalog.NEWEST)
        reads = dict(session.AUTOTUNE_READS)
        by_key = {channel.key: channel for channel in known.values()}
        self.assertTrue(logfile.is_lambda_reading(by_key[reads["lam"]]))           # the one autotune corrects from
        self.assertFalse(logfile.is_lambda_reading(by_key[reads["target"]]))       # the one it compares with
        self.assertTrue(all(logfile.is_lambda_reading(known[n]) for n in (9, 10, 186, 202, 203, 204)))
        self.assertFalse(any(logfile.is_lambda_reading(known[n]) for n in (24, 152, 185, 225, 531)))
        self.assertFalse(logfile.is_lambda_reading(None))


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

    def test_a_log_is_called_by_its_file_without_the_mark_and_renamed_in_its_folder(self):
        folder = tempfile.mkdtemp(prefix="fttune-test-")
        self.addCleanup(shutil.rmtree, folder, True)
        for name in ("mine.ftml", "0054940983626021-log5-50484f23c9.ftml", "Log 6, 2026-11-18 21h40 [a2bee2ea7d].ftml"):
            shutil.copy(TURBO, os.path.join(folder, name))
        shelf = logfile.Shelf(None, ecu_folder=folder)
        names = {entry["file"]: entry["name"] for entry in shelf.list()}
        self.assertEqual(names["Log 6, 2026-11-18 21h40 [a2bee2ea7d].ftml"], "Log 6, 2026-11-18 21h40")
        self.assertRegex(names["0054940983626021-log5-50484f23c9.ftml"], r"^Log 5, \d{4}-\d\d-\d\d \d\dh\d\d$")
        self.assertEqual(names["mine.ftml"], "mine")
        entry = shelf.rename("0054940983626021-log5-50484f23c9.ftml", "  run #2   5.4s Interlagos.ftml ")
        self.assertEqual((entry["file"], entry["name"]), ("run #2 5.4s Interlagos [50484f23c9].ftml", "run #2 5.4s Interlagos"))
        self.assertEqual(logfile.mark_in(entry["file"]), "50484f23c9")
        self.assertEqual(shelf.open(entry["file"]).software_version, "2.11")
        self.assertFalse(shelf.has("0054940983626021-log5-50484f23c9.ftml"))
        self.assertEqual(shelf.rename("mine.ftml", "Mine")["file"], "Mine.ftml")         # only its case
        for wrong, said in (("", "needs a name"), ("a/b", "cannot hold"), ("con", "cannot be called"),
                            ("x" * 121, "at most"), ("RUN #2 5.4S INTERLAGOS", "already")):
            with self.assertRaises(ValueError, msg=wrong) as caught:
                shelf.rename("Mine.ftml", wrong)
            self.assertIn(said, str(caught.exception))
        with self.assertRaises(KeyError):
            shelf.rename("nothing.ftml", "anything")
        with open(TURBO, "rb") as fh:
            shelf.add("dropped.ftml", fh.read())
        self.assertEqual(shelf.rename("dropped.ftml", "run 3")["file"], "run 3.ftml")
        self.assertTrue(shelf.has("run 3.ftml"))
        self.assertFalse(shelf.has("dropped.ftml"))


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
