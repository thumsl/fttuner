"""A log laid over its tune: where the engine was on a table, and what the log says the fuel table should hold.

The logs are made here, reading by reading, over a current tune of map format 182 (tests/current.py): an engine held
at one place of the main fuel table, then at another, with a lambda that is known to be off by so much."""
import math
import unittest

from fttune import autotune, catalog, computed, logfile, logtune

from tests import current

EVERY_MS = 20
FUEL, SPARK = 42, 46


def made(tune, stretches, **more):
    """A log of ``stretches``, each (seconds, {key of a channel: its reading there}), recorded on ``tune``. ``more``:
    channels by their key, as whole lists of readings (a cut, a switch)."""
    known = {channel.key: (number, channel) for number, channel in catalog.channels(catalog.NEWEST).items()}
    values = {key: [] for _, readings in stretches for key in readings}
    for seconds, readings in stretches:
        count = int(round(seconds * 1000 / EVERY_MS))
        for key, found in values.items():           # a channel a stretch says nothing of keeps what it read before
            found.extend([readings.get(key, found[-1] if found else 0.0)] * count)
    values.update(more)
    log = logfile.LogFile.__new__(logfile.LogFile)
    log.path, log.zero_s, log._tune, log._tune_text, log._combined, log._why = "made.ftml", 0.0, tune, None, None, None
    log.channels = []
    for key, found in values.items():
        number, described = known[key]
        kind = "cut" if key.startswith("CUT_") else "digital" if key.endswith("Digital_Index") else "analog"
        log.channels.append(logfile.Channel(number, kind, EVERY_MS, found, True, described))
    log._by_number = {channel.id: channel for channel in log.channels}
    log.start_s = EVERY_MS / 1000.0
    log.end_s = max(len(channel.values) for channel in log.channels) * EVERY_MS / 1000.0
    log.duration_s = log.end_s - log.start_s
    return log


@unittest.skipUnless(current.there(), "the sample tune or the layout of map format 182 is not here")
class LogTuneTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tune = current.tune()
        cls.table = cls.tune.table(FUEL)
        cls.dead = float(cls.tune.setting(autotune.DEAD_TIME))
        cls.settings = {"level": "custom", "gain": 0.5, "step_max": 25, "total_max": 50, "deadband": 0.5, "evidence_s": 1.0,
                        "spread": 0, "rpm_min": 500, "temp_min": 70, "boost_rich_only": False, "lean_guard": False,
                        "target": 0.9}

    def at(self, row, column, **readings):
        """What an engine held at one cell of the fuel table records: warm, the throttle still, lambda on its target."""
        said = {"RPMIndex": self.table.rows[row], "MAPIndex": self.table.columns[column], "TPSIndex": 20.0,
                "DeltaTPS_Index": 0.0, "LambdaMF_Index": 0.9, "LambdaTargetIndex": 0.9, "LambdaCorrectionIndex": 0.0,
                "EngineTempIndex": 85.0, "InjBankAIndex": 3.0, "IgnAdvanceIndex": 20.0}
        said.update(readings)
        return said

    def cell(self, answer, row, column):
        return next((cell for cell in answer["cells"] if (cell["row"], cell["column"]) == (row, column)), None)

    def expected(self, row, column, error, gain=0.5):
        """What a cell is given for readings off by ``error`` (lambda over target): the part of its pulse above the
        injectors' dead time scaled by the gain's share of it, as Autotune moves a cell."""
        then = self.table.cells[row][column]
        dead = min(self.dead, 0.8 * then)
        return dead + (then - dead) * math.exp(gain * math.log(error))

    # ---- the tables a log can be followed on ----------------------------------------------------------------------

    def test_main_tables_come_first_and_a_table_is_listed_only_with_its_axes_recorded(self):
        log = made(self.tune, [(5, self.at(8, 8))])
        listed = logtune.tables(log)
        self.assertEqual([(entry["tab"], entry["parameter"]) for entry in listed[:2]], [("fuel", FUEL), ("ignition", SPARK)])
        self.assertTrue(all(entry["rows"] and entry["columns"] for entry in listed))
        without_map = made(self.tune, [(5, {"RPMIndex": 3000.0, "TPSIndex": 20.0})])
        self.assertNotIn(FUEL, [entry["parameter"] for entry in logtune.tables(without_map)])

    def test_axis_of_engine_speed_map_or_tps_ties_a_table_to_what_is_measured(self):
        kinds = catalog.tables(182)
        self.assertEqual((kinds[FUEL].row_channel, kinds[FUEL].column_channel), (catalog.RPM, catalog.MAP))
        followed = [kind for kind in kinds.values() if kind.parameter not in catalog.MAIN_TABLES and kind.column_channel is not None]
        self.assertTrue(followed)                                       # more than the six main tables
        by_kind = (catalog.RPM, catalog.MAP, catalog.TPS)
        self.assertTrue(any(kind.column_channel in by_kind for kind in followed))
        # A temperature or a voltage is one kind of axis for many tables, and does not say which measured value it is
        # of. Only the tables FT Manager's own program reads a measured value for, to put its live mark on them, are
        # tied to one: nine of them, each a table of one row.
        said = {kind.key: kind.column_channel for kind in followed if kind.column_channel not in by_kind}
        self.assertEqual(said, {
            "Inj_Aux_EngineTemp_Table": catalog.ENGINE_TEMP, "Ign_Aux_EngineTemp_Table": catalog.ENGINE_TEMP,
            "Inj_EngineStart_Table": catalog.ENGINE_TEMP, "Ign_Startup_Table": catalog.ENGINE_TEMP,
            "Inj_FirstPulse_Table": catalog.ENGINE_TEMP,
            "Inj_Aux_AirTemp_Table": catalog.AIR_TEMP, "Ign_Aux_AirTemp_Table": catalog.AIR_TEMP,
            "Inj_DeadTime_TableA": catalog.BATTERY, "Inj_DeadTime_TableB": catalog.BATTERY})
        self.assertTrue(all(kinds[kind.parameter].row_channel is None for kind in followed if kind.key in said))
        dwell = next(kind for kind in kinds.values() if kind.key == "Ign_Dwell_Table")
        self.assertEqual((dwell.column_unit, dwell.column_channel), ("V", None))     # by a voltage too: FT Manager reads none for it

    # ---- what the tune's tables give, as channels ---------------------------------------------------------------------

    def test_table_of_the_tune_is_a_channel_of_what_it_gives_where_the_engine_was(self):
        log = made(self.tune, [(2, self.at(8, 8)), (2, self.at(12, 6))])
        computed.attach(log)
        channel = log.channel(computed.TABLE_FIRST + FUEL)
        said = channel.describe()
        self.assertEqual((said["computed"], said["unit"], said["table"], said["samples"]), ("tune", "ms", FUEL, 4000 // EVERY_MS))
        self.assertEqual(said["label"], "Tune: " + self.table.kind.title)
        self.assertNotIn("min", said)
        self.assertIsNone(channel._worked)                              # listed, and not worked out until it is looked at
        self.assertAlmostEqual(channel.values[0], self.table.cells[8][8], places=6)
        self.assertAlmostEqual(channel.values[-1], self.table.cells[12][6], places=6)
        self.assertEqual(len(channel.values), 4000 // EVERY_MS)
        low, high = sorted((self.table.cells[8][8], self.table.cells[12][6]))
        self.assertEqual((channel.describe()["min"], channel.describe()["max"]), (low, high))
        series = channel.stretch(log.zero_s)
        self.assertEqual((series["min"], series["max"]), (low, high))

    def test_table_by_the_batterys_voltage_is_one_too_and_holds_its_end_past_its_last_voltage(self):
        kind = next(kind for kind in catalog.tables(self.tune.compat).values() if kind.key == "Inj_DeadTime_TableA")
        table = self.tune.table(kind.parameter)
        log = made(self.tune, [(2, self.at(8, 8, VBatIndex=14.0)), (2, self.at(8, 8, VBatIndex=table.columns[-1] + 4.0))])
        computed.attach(log)
        channel = log.channel(computed.TABLE_FIRST + kind.parameter)
        if channel is None:
            self.skipTest("the table of the battery's compensation is not in use in this tune")
        self.assertEqual((channel.unit, channel.source), ("ms", "tune"))
        self.assertAlmostEqual(channel.values[0], table.at(table.rows[0], 14.0), places=6)
        self.assertAlmostEqual(channel.values[-1], table.cells[0][-1], places=6)
        # two tables of one name (the fuel's and the timing's compensation by engine temperature) say which they are
        labels = [one.label for one in log.channels if isinstance(one, computed.TableChannel)]
        self.assertEqual(len(labels), len(set(labels)))
        # without the battery's voltage in the log, there is no such channel
        bare = made(self.tune, [(2, self.at(8, 8))])
        computed.attach(bare)
        self.assertIsNone(bare.channel(computed.TABLE_FIRST + kind.parameter))

    def test_formula_may_use_a_table_of_the_tune_and_others_are_not_worked_out_for_it(self):
        log = made(self.tune, [(2, self.at(8, 8)), (2, self.at(12, 6))])
        computed.attach(log)
        fuel = "Tune: " + self.table.kind.title
        found = computed.check(log, "[Primary injection time] - [%s]" % fuel)
        self.assertEqual(found["samples"], 4000 // EVERY_MS)
        self.assertAlmostEqual(found["max"], 3.0 - min(self.table.cells[8][8], self.table.cells[12][6]), places=6)
        others = [one for one in log.channels if isinstance(one, computed.TableChannel) and one.id != computed.TABLE_FIRST + FUEL]
        self.assertTrue(others)
        self.assertTrue(all(one._worked is None for one in others))

    # ---- where the engine was ---------------------------------------------------------------------------------------

    def test_place_is_the_engines_path_over_the_table_with_the_seconds_in_each_cell(self):
        log = made(self.tune, [(4, self.at(8, 8)), (6, self.at(10, 6))])
        found = logtune.place(log, FUEL)
        self.assertEqual((found["of"], found["then"], found["table"]["parameter"]), ("log", [], FUEL))
        self.assertEqual((found["row"][0], found["column"][0], found["row"][-1], found["column"][-1]), (8.0, 8.0, 10.0, 6.0))
        seconds = {(row, column): spent for row, column, spent in found["cells"]}
        self.assertAlmostEqual(seconds[(8, 8)], 4.0, delta=0.1)
        self.assertAlmostEqual(seconds[(10, 6)], 6.0, delta=0.1)
        self.assertEqual((found["recorded"]["label"], found["value"][0]), (log.channel(found["recorded"]["id"]).label, 3.0))
        part = logtune.place(log, FUEL, start=5.0, end=9.0)
        self.assertEqual([(row, column) for row, column, _ in part["cells"]], [(10, 6)])

    def test_table_on_show_is_the_one_given_where_it_is_the_same_table_with_what_it_held_then(self):
        log = made(self.tune, [(4, self.at(8, 8))])
        shown = self.table.describe()
        shown["cells"] = [list(line) for line in shown["cells"]]
        shown["cells"][8][8] += 0.5
        found = logtune.place(log, FUEL, shown)
        self.assertEqual((found["of"], found["then"]), ("now", [[8, 8, self.table.cells[8][8]]]))
        self.assertEqual(found["table"]["cells"][8][8], self.table.cells[8][8] + 0.5)
        other = dict(shown, rows=[value + 100 for value in shown["rows"]])
        self.assertEqual(logtune.place(log, FUEL, other)["of"], "log")      # other rows: not the same table

    # ---- what the log says the fuel table should hold ---------------------------------------------------------------

    def test_cell_read_lean_is_given_more_fuel_and_one_read_rich_less_by_the_gains_share(self):
        log = made(self.tune, [(10, self.at(8, 8, LambdaMF_Index=0.945)), (10, self.at(12, 6, LambdaMF_Index=0.864))])
        answer = logtune.suggest(log, self.settings)
        self.assertTrue(answer["sensor"]["ok"])
        self.assertEqual((answer["table"]["parameter"], answer["load"], answer["dead"]["from"]), (FUEL, "map", "tune"))
        lean, rich = self.cell(answer, 8, 8), self.cell(answer, 12, 6)
        # (a made-up lambda changes the instant the engine moves, so the first cell takes a moment of the second's)
        self.assertAlmostEqual(lean["error"], 5.0, delta=0.3)
        self.assertAlmostEqual(rich["error"], -4.0, delta=0.3)
        self.assertEqual((lean["how"], rich["how"]), ("measured", "measured"))
        self.assertAlmostEqual(lean["to"], self.expected(8, 8, 1 + lean["error"] / 100), delta=0.002)
        self.assertAlmostEqual(rich["to"], self.expected(12, 6, 1 + rich["error"] / 100), delta=0.002)
        self.assertAlmostEqual(lean["to"], self.expected(8, 8, 1.05), delta=0.02)
        self.assertGreater(lean["to"], lean["then"])
        self.assertLess(rich["to"], rich["then"])
        self.assertGreater(answer["used"], 0.5)

    def test_ecus_own_correction_counts_as_error_of_the_table(self):
        # lambda sits on its target only because the ECU adds 5 % itself: the table is 5 % short all the same
        log = made(self.tune, [(10, self.at(8, 8, LambdaCorrectionIndex=5.0, LambdaTargetIndex=0.9)),
                               (10, self.at(12, 6, LambdaMF_Index=0.864, LambdaTargetIndex=0.9))])
        settings = dict(self.settings, target="ecu")
        lean = self.cell(logtune.suggest(log, settings), 8, 8)
        self.assertAlmostEqual(lean["error"], 5.0, delta=0.3)
        self.assertAlmostEqual(lean["to"], self.expected(8, 8, 1.05), delta=0.02)

    def test_readings_the_ecu_flags_as_enriched_or_cut_are_left_out(self):
        count = int(10 * 1000 / EVERY_MS)
        steady = [(10, self.at(8, 8, LambdaMF_Index=0.945)), (10, self.at(12, 6, LambdaMF_Index=0.864))]
        enriched = made(self.tune, steady, FastInj_Digital_Index=[1.0] * count + [0.0] * count)
        answer = logtune.suggest(enriched, self.settings)
        self.assertIsNone(self.cell(answer, 8, 8))
        self.assertIsNotNone(self.cell(answer, 12, 6)["to"])
        self.assertGreater(answer["left_out"]["enrichment"], 0.4)
        cut = made(self.tune, steady, CUT_HARD_CUT_RPM_Index=[0.0] * count + [50.0] * count)
        answer = logtune.suggest(cut, self.settings)
        self.assertIsNotNone(self.cell(answer, 8, 8)["to"])
        self.assertIsNone(self.cell(answer, 12, 6))
        self.assertGreater(answer["left_out"]["cut"], 0.4)

    def test_cold_engine_and_a_window_keep_cells_out(self):
        log = made(self.tune, [(10, self.at(8, 8, LambdaMF_Index=0.945, EngineTempIndex=40.0)),
                               (10, self.at(12, 6, LambdaMF_Index=0.864))])
        answer = logtune.suggest(log, self.settings)
        self.assertIsNone((self.cell(answer, 8, 8) or {"to": None})["to"])
        self.assertGreater(answer["left_out"]["cold"], 0.4)
        above = dict(self.settings, load_min=-0.3)                      # the first cell lies at −0.2 bar, the other at −0.4
        answer = logtune.suggest(made(self.tune, [(10, self.at(8, 8, LambdaMF_Index=0.945)),
                                                  (10, self.at(12, 6, LambdaMF_Index=0.864))]), above)
        self.assertIsNotNone(self.cell(answer, 8, 8)["to"])
        self.assertIsNone(self.cell(answer, 12, 6))

    def shown_with(self, cells):
        """The fuel table of the tune on show, as the session gives it, holding these values in some cells."""
        shown = self.table.describe()
        shown["cells"] = [list(line) for line in shown["cells"]]
        for (row, column), value in cells.items():
            shown["cells"][row][column] = value
        return shown

    def test_correction_already_in_the_table_on_show_is_not_suggested_again(self):
        log = made(self.tune, [(10, self.at(8, 8, LambdaMF_Index=0.945)), (10, self.at(12, 6, LambdaMF_Index=0.864))])
        first = logtune.suggest(log, self.settings)
        given = {(cell["row"], cell["column"]): cell["to"] for cell in first["cells"] if cell["to"] is not None}
        self.assertEqual(sorted(given), [(8, 8), (12, 6)])
        again = logtune.suggest(log, self.settings, shown=self.shown_with(given))
        lean = self.cell(again, 8, 8)
        self.assertEqual((lean["then"], lean["now"]), (self.table.cells[8][8], given[(8, 8)]))
        self.assertAlmostEqual(lean["error"], 5.0, delta=0.3)           # as the log read it
        self.assertAlmostEqual(lean["error_now"], 2.5, delta=0.3)       # and as it would read with half of it put in
        # the gain's share of what the log read is in the table: the same readings ask for no more of it
        self.assertEqual([cell["to"] for cell in again["cells"]], [None, None])
        # half of that share only: the other half of it is what is suggested, to the same value as at first
        half = {cell: (self.table.cells[cell[0]][cell[1]] + value) / 2 for cell, value in given.items()}
        rest = logtune.suggest(log, self.settings, shown=self.shown_with(half))
        self.assertAlmostEqual(self.cell(rest, 8, 8)["to"], given[(8, 8)], delta=0.002)
        self.assertAlmostEqual(self.cell(rest, 12, 6)["to"], given[(12, 6)], delta=0.002)
        # a larger gain asks for the difference
        more = logtune.suggest(log, dict(self.settings, gain=0.9), shown=self.shown_with(given))
        self.assertAlmostEqual(self.cell(more, 8, 8)["to"], self.expected(8, 8, 1.05, gain=0.9), delta=0.02)

    def test_smaller_gain_does_not_take_back_what_a_larger_one_put_in(self):
        log = made(self.tune, [(10, self.at(8, 8, LambdaMF_Index=0.945)), (10, self.at(12, 6, LambdaMF_Index=0.864))])
        bold = logtune.suggest(log, dict(self.settings, gain=0.9))
        given = {(cell["row"], cell["column"]): cell["to"] for cell in bold["cells"] if cell["to"] is not None}
        meek = logtune.suggest(log, dict(self.settings, gain=0.3, deadband=0.1), shown=self.shown_with(given))
        self.assertEqual([cell["to"] for cell in meek["cells"]], [None, None])      # more than its share is in: left as it is
        over = logtune.suggest(log, self.settings, shown=self.shown_with({(8, 8): self.expected(8, 8, 1.12, gain=1.0)}))
        self.assertLess(self.cell(over, 8, 8)["to"], self.expected(8, 8, 1.12, gain=1.0))   # put in too much: some comes off

    def test_table_on_show_with_other_rows_is_not_this_logs_and_changes_nothing(self):
        log = made(self.tune, [(10, self.at(8, 8, LambdaMF_Index=0.945)), (10, self.at(12, 6, LambdaMF_Index=0.864))])
        other = dict(self.shown_with({(8, 8): 20.0}), rows=[value + 100 for value in self.table.rows])
        answer = logtune.suggest(log, self.settings, shown=other)
        self.assertNotIn("now", self.cell(answer, 8, 8))
        self.assertAlmostEqual(self.cell(answer, 8, 8)["to"], self.expected(8, 8, 1 + self.cell(answer, 8, 8)["error"] / 100), delta=0.002)

    def test_readings_at_a_voltage_the_tunes_battery_compensation_does_not_cover_are_left_out_unless_counted(self):
        battery, by_voltage = logtune._battery(made(self.tune, [(1, self.at(8, 8, VBatIndex=14.0))]), self.tune)
        if by_voltage is None:
            self.skipTest("this tune has no table of the battery's compensation")
        top = by_voltage.columns[-1]
        log = made(self.tune, [(10, self.at(8, 8, LambdaMF_Index=0.945, VBatIndex=top + 1.0)),
                               (10, self.at(12, 6, LambdaMF_Index=0.864, VBatIndex=14.0))])
        answer = logtune.suggest(log, self.settings)
        self.assertIsNone((self.cell(answer, 8, 8) or {"to": None})["to"])          # read above what the table covers
        self.assertIsNotNone(self.cell(answer, 12, 6)["to"])
        self.assertGreater(answer["left_out"]["voltage"], 0.4)
        said = answer["voltage"]
        self.assertEqual((said["covered"], said["high"], said["counted"]), ([by_voltage.columns[0], top], top + 1.0, False))
        self.assertAlmostEqual(said["outside"], 0.5, delta=0.02)
        self.assertEqual(said["edge"], round(by_voltage.cells[0][-1], 3))            # what the table puts on a pulse at that end
        counted = logtune.suggest(log, self.settings, volts="all")
        self.assertIsNotNone(self.cell(counted, 8, 8)["to"])
        self.assertNotIn("voltage", counted["left_out"])
        self.assertTrue(counted["voltage"]["counted"])

    def test_part_of_the_log_is_all_that_is_read_when_one_is_given(self):
        count = int(10 * 1000 / EVERY_MS)                               # (a sensor that works never holds quite still)
        lam = [0.945] * count + [0.860 + 0.008 * (index % 2) for index in range(count)] + [0.945] * count
        log = made(self.tune, [(10, self.at(8, 8)), (10, self.at(12, 6)), (10, self.at(8, 8))], LambdaMF_Index=lam)
        answer = logtune.suggest(log, self.settings, start=10.5, end=19.5)
        self.assertEqual([(cell["row"], cell["column"]) for cell in answer["cells"]], [(12, 6)])

    def test_sensor_that_reads_nothing_or_one_value_all_through_is_not_believed(self):
        dead = logtune.suggest(made(self.tune, [(20, self.at(8, 8, LambdaMF_Index=0.0))]), self.settings)
        self.assertEqual((dead["sensor"]["ok"], dead["cells"]), (False, []))
        self.assertIn("believed", dead["sensor"]["said"])
        stuck = logtune.suggest(made(self.tune, [(10, self.at(8, 8, LambdaMF_Index=0.98)),
                                                 (10, self.at(12, 6, LambdaMF_Index=0.98))]), self.settings)
        self.assertEqual((stuck["sensor"]["ok"], stuck["cells"]), (False, []))
        self.assertIn("0.98", stuck["sensor"]["said"])

    def test_recorded_target_that_is_not_the_tunes_own_says_the_tune_was_changed_since(self):
        uses = logtune.main_tables(made(self.tune, [(1, self.at(8, 8))]))
        if uses["target"] is None:
            self.skipTest("this tune has no lambda target table in use")
        target = self.tune.table(uses["target"])
        own = lambda row, column: target.at(self.table.rows[row], self.table.columns[column])
        settings = dict(self.settings, target="ecu")
        same = made(self.tune, [(10, self.at(8, 8, LambdaTargetIndex=own(8, 8), LambdaMF_Index=own(8, 8) * 1.05)),
                                (10, self.at(12, 6, LambdaTargetIndex=own(12, 6), LambdaMF_Index=own(12, 6) * 0.96))])
        answer = logtune.suggest(same, settings)
        self.assertEqual((answer["tune"]["ok"], answer["tune"]["said"]), (True, None))
        self.assertLess(answer["tune"]["target_off"], 0.005)
        moved = made(self.tune, [(10, self.at(8, 8, LambdaTargetIndex=own(8, 8) + 0.06, LambdaMF_Index=own(8, 8) * 1.05)),
                                 (10, self.at(12, 6, LambdaTargetIndex=own(12, 6) + 0.06, LambdaMF_Index=own(12, 6)))])
        answer = logtune.suggest(moved, settings)
        self.assertFalse(answer["tune"]["ok"])
        self.assertIn("changed after", answer["tune"]["said"])

    def test_log_without_what_the_rules_need_says_what_is_missing(self):
        with self.assertRaises(ValueError) as caught:
            logtune.suggest(made(self.tune, [(5, {"RPMIndex": 3000.0, "MAPIndex": 0.0})]), self.settings)
        self.assertIn("lambda", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
