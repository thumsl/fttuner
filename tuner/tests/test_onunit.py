"""Changing the tune an ECU runs: cells of its tables, written to its working memory, read back, taken back, kept.

The ECU is always the simulated one. Whether a real ECU takes these requests the same way is not known.
"""
import os
import unittest

from fttune import catalog, demo, mapfile, onunit, tables, unit
from fttune.link import Link

SAMPLE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                      "installer-payload", "C:", "Fueltech", "_SAMPLE START MAPS", "Import Drag Race",
                      "FT550 VQ35DE 60-2 VVT.ftm")
FUEL, SPARK, PULSE = 42, 46, 48
RAM, FLASH = 513, 514


@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample maps are not here")
class ChangingTheUnitsTuneTest(unittest.TestCase):
    def setUp(self):
        self.tune = mapfile.MapFile(SAMPLE)
        self.device = demo.DemoUnit(self.tune, active_slot=0)
        self.link = Link(self.device, poll_ms=5).start()
        self.addCleanup(self.link.close)
        self.unit = unit.Unit(self.link)
        self.kinds = catalog.tables(self.tune.compat)
        self.noted = []
        self.changes = onunit.Changes(self.unit, 0, self.kinds, note=self.noted.append)

    def writes(self):
        return [command for command, _ in self.device.requests if command in (RAM, FLASH, 520, 521)]

    def held(self, parameter=FUEL):
        """The table as the ECU gives it right now."""
        return self.unit.read_table(self.kinds[parameter], slot=0)

    # ---- one change --------------------------------------------------------------------------------------

    def test_changed_cell_is_what_the_unit_then_holds(self):
        done = self.changes.apply(FUEL, [(0, 0)], "set", 3.0)
        self.assertEqual(done, {"cells": 1, "kept_at": {(0, 0): 3.0},
                                "changed": [{"row": 0, "column": 0, "before": 2.517, "after": 3.0}]})
        self.assertEqual(self.held().cells[0][0], 3.0)
        self.assertAlmostEqual(self.held().cells[0][1], self.tune.table(FUEL).cells[0][1])

    def test_change_goes_to_working_memory_and_not_to_flash(self):
        self.changes.apply(FUEL, [(0, 0)], "set", 3.0)
        self.assertEqual(self.writes(), [RAM])
        self.assertNotIn((0, FUEL), self.device.memory)                 # its flash is as it was
        self.device.restart()                                           # ignition off and on
        self.assertAlmostEqual(self.held().cells[0][0], 2.517)

    def test_nothing_but_the_changed_cells_bytes_differs_from_what_the_unit_gave(self):
        before = self.unit.read_parameter(FUEL, slot=0)
        self.changes.apply(FUEL, [(1, 2), (5, 5)], "add", 0.25)
        after = self.unit.read_parameter(FUEL, slot=0)
        columns = before[1]
        expected = set()
        for row, column in ((1, 2), (5, 5)):
            at = ((row + 1) * (columns + 1) + column + 1) * 2
            expected |= {at, at + 1}
        self.assertTrue({i for i, (a, b) in enumerate(zip(before, after)) if a != b} <= expected)
        self.assertEqual(len(before), len(after))

    def test_every_tool_for_several_cells_works_on_the_units_table(self):
        self.changes.apply(FUEL, [(0, 0), (0, 1)], "multiply", 1.1)
        self.assertAlmostEqual(self.held().cells[0][0], 2.769, places=3)
        self.changes.apply(FUEL, [(0, 0), (1, 0), (2, 0)], "interpolate", along="rows")
        middle = self.held().cells[1][0]
        self.assertTrue(self.held().cells[0][0] > middle > self.held().cells[2][0] or
                        self.held().cells[0][0] < middle < self.held().cells[2][0])
        self.changes.apply(FUEL, [(3, 3)], "smooth")
        self.assertEqual(self.writes(), [RAM, RAM, RAM])

    def test_change_that_changes_nothing_sends_nothing(self):
        done = self.changes.apply(FUEL, [(0, 0)], "set", 2.517)
        self.assertEqual(done["cells"], 0)
        self.assertEqual((self.writes(), self.changes.changes(), self.changes.undo_count), ([], [], 0))

    def test_value_the_unit_cannot_hold_and_cell_it_does_not_have_send_nothing(self):
        with self.assertRaises(ValueError):
            self.changes.apply(FUEL, [(0, 0)], "set", 99.0)
        with self.assertRaises(IndexError):
            self.changes.apply(FUEL, [(99, 0)], "set", 3.0)
        with self.assertRaises(KeyError):
            self.changes.apply(31999, [(0, 0)], "set", 3.0)
        self.assertEqual(self.writes(), [])

    # ---- what was changed, taking it back, keeping it --------------------------------------------------------

    def test_changes_are_listed_cell_by_cell_with_what_was_there(self):
        self.changes.apply(FUEL, [(0, 0)], "set", 3.0)
        self.changes.apply(SPARK, [(1, 1)], "add", 1.0)
        listed = self.changes.changes()
        self.assertEqual([(c["parameter"], c["row"], c["column"]) for c in listed], [(FUEL, 0, 0), (SPARK, 1, 1)])
        self.assertEqual((listed[0]["before"], listed[0]["after"], listed[0]["kind"]), (2.517, 3.0, "cell"))
        self.assertEqual(listed[0]["what"], self.kinds[FUEL].title)

    def test_latest_change_is_taken_back_on_the_unit(self):
        self.changes.apply(FUEL, [(0, 0)], "set", 3.0)
        self.changes.apply(FUEL, [(0, 0), (0, 1)], "add", 1.0)
        taken = self.changes.undo()
        self.assertEqual((taken["kind"], taken["parameter"], taken["cells"]), ("cells", FUEL, 2))
        self.assertEqual(self.held().cells[0][0], 3.0)
        self.changes.undo()
        self.assertAlmostEqual(self.held().cells[0][0], 2.517)
        self.assertIsNone(self.changes.undo())
        self.assertEqual((self.changes.changes(), self.writes()), ([], [RAM, RAM, RAM, RAM]))

    def test_everything_is_put_back_at_once(self):
        self.changes.apply(FUEL, [(0, 0)], "set", 3.0)
        self.changes.apply(SPARK, [(1, 1)], "add", 1.0)
        self.assertEqual(sorted(self.changes.revert()), sorted([self.kinds[FUEL].title, self.kinds[SPARK].title]))
        self.assertAlmostEqual(self.held().cells[0][0], 2.517)
        self.assertEqual(self.held(SPARK).cells[1][1], self.tune.table(SPARK).cells[1][1])
        self.assertEqual((self.changes.changes(), self.changes.undo_count), ([], 0))

    def test_keeping_writes_the_changed_tables_to_flash(self):
        self.changes.apply(FUEL, [(0, 0)], "set", 3.0)
        self.changes.apply(SPARK, [(1, 1)], "add", 1.0)
        self.assertEqual(sorted(self.changes.keep()), sorted([self.kinds[FUEL].title, self.kinds[SPARK].title]))
        self.assertEqual(self.writes(), [RAM, RAM, FLASH, FLASH])
        self.device.restart()                                           # ignition off and on: it is still there
        self.assertEqual(self.held().cells[0][0], 3.0)
        self.assertEqual((self.changes.changes(), self.changes.undo_count), ([], 0))    # what is kept is what there is now

    def test_keeping_with_nothing_changed_writes_nothing(self):
        self.assertEqual(self.changes.keep(), [])
        self.assertEqual(self.writes(), [])

    def test_after_keeping_putting_back_means_back_to_what_was_kept(self):
        self.changes.apply(FUEL, [(0, 0)], "set", 3.0)
        self.changes.keep()
        self.changes.apply(FUEL, [(0, 0)], "set", 4.0)
        self.changes.revert()
        self.assertEqual(self.held().cells[0][0], 3.0)

    # ---- when the unit does not go along ------------------------------------------------------------------------

    def test_change_the_unit_refuses_is_an_error_and_leaves_nothing_behind(self):
        self.device.refuse[FUEL] = 5
        with self.assertRaises(onunit.LiveError) as caught:
            self.changes.apply(FUEL, [(0, 0)], "set", 3.0)
        self.assertIn("refused", str(caught.exception))
        self.assertEqual((self.changes.changes(), self.changes.undo_count), ([], 0))
        self.assertAlmostEqual(self.held().cells[0][0], 2.517)

    def test_unit_that_stops_answering_is_an_error(self):
        self.device.deaf_after = 0
        with self.assertRaises(onunit.LiveError) as caught:
            self.changes.apply(FUEL, [(0, 0)], "set", 3.0)
        self.assertIn("did not answer", str(caught.exception))
        self.assertEqual(self.changes.changes(), [])

    def test_change_that_reads_back_differently_is_told_and_what_was_there_is_put_back(self):
        kept = self.unit.read_parameter(FUEL, slot=0)
        wrong, _ = tables.patch(self.kinds[FUEL], kept, {(0, 0): 9.0})
        self.device.keeps = {FUEL: wrong}                               # this "firmware" makes something else of it
        with self.assertRaises(onunit.LiveError) as caught:
            self.changes.apply(FUEL, [(0, 0)], "set", 3.0)
        self.assertIn("reads back", str(caught.exception))
        self.assertEqual(self.changes.changes(), [])
        self.assertEqual(self.writes(), [RAM, RAM])                     # the change, and the attempt to put it back

    def pulse_kept_as_a_factor(self):
        """Make the simulated ECU keep the acceleration pulse (table 48) the way a real FT550 seems to: the pulses
        of the warm engine, and one factor for the cold one, worked out from the first column."""
        kind = self.kinds[PULSE]

        def make(data):
            table = tables.decode(kind, data)
            factor = round(table.cells[0][0] / table.cells[1][0], 2)
            return tables.patch(kind, data, {(0, c): round(table.cells[1][c] * factor, 3) for c in range(2)})[0]

        self.device.makes[PULSE] = make
        return [[10.995, 6.0], [3.665, 2.0]]                            # what the sample tune holds

    def test_table_the_unit_rounds_in_its_own_way_is_changed_and_shown_as_the_unit_holds_it(self):
        self.pulse_kept_as_a_factor()
        done = self.changes.apply(PULSE, [(0, 0), (0, 1), (1, 0), (1, 1)], "multiply", 0.65)
        self.assertEqual(self.changes.table(PULSE).cells, [[7.146, 3.9], [2.382, 1.3]])     # 7.147 was sent
        self.assertEqual((done["cells"], done["kept_at"][(0, 0)]), (4, 7.146))
        self.assertEqual(self.writes(), [RAM])                          # nothing was put back
        self.changes.undo()
        self.assertEqual((self.changes.table(PULSE).cells, self.changes.changes()), ([[10.995, 6.0], [3.665, 2.0]], []))

    def test_cell_the_unit_moves_along_with_a_changed_one_is_told(self):
        self.pulse_kept_as_a_factor()
        done = self.changes.apply(PULSE, [(0, 0)], "set", 7.33)
        self.assertEqual(self.changes.table(PULSE).cells, [[7.33, 4.0], [3.665, 2.0]])
        self.assertEqual([(c["row"], c["column"], c["before"], c["after"], c.get("by_unit", False)) for c in done["changed"]],
                         [(0, 0, 10.995, 7.33, False), (0, 1, 6.0, 4.0, True)])
        self.assertEqual(len(self.changes.changes()), 2)
        self.changes.keep()
        self.assertEqual(self.writes(), [RAM, FLASH])

    def test_change_the_unit_does_not_take_is_put_back_and_says_what_the_unit_made_of_it(self):
        self.pulse_kept_as_a_factor()
        with self.assertRaises(onunit.LiveError) as caught:
            self.changes.apply(PULSE, [(0, 1)], "set", 5.0)             # the cold pulse at speed is not the unit's to keep
        self.assertIn("row 0 column 1: sent 5, holds 6", str(caught.exception))
        self.assertIn("Nothing was changed", str(caught.exception))
        self.assertEqual((self.changes.table(PULSE).cells, self.changes.changes()), ([[10.995, 6.0], [3.665, 2.0]], []))

    def test_setting_kept_in_two_blocks_is_listed_once_and_taken_back_whole(self):
        self.device.load({283: bytes(40), 1350: bytes(40)})
        setting = {"path": "Config/IdleIgnMin", "what": "IdleIgnMin", "before": "5", "after": "8"}
        self.changes.set_bytes(283, {7: 0}, {7: 80}, setting, group=1)
        self.changes.set_bytes(1350, {9: 0}, {9: 8}, setting, group=1)
        self.assertEqual((self.unit.read_parameter(283)[7], self.unit.read_parameter(1350)[9]), (80, 8))
        self.assertEqual([(c["path"], c["before"], c["after"]) for c in self.changes.changes()], [("Config/IdleIgnMin", "5", "8")])
        self.assertEqual(self.changes.undo()["path"], "Config/IdleIgnMin")
        self.assertEqual((self.unit.read_parameter(283), self.unit.read_parameter(1350)), (bytes(40), bytes(40)))
        self.assertEqual((self.changes.changes(), self.changes.undo_count), ([], 0))

    def test_table_changed_on_the_unit_meanwhile_is_not_written_over(self):
        self.changes.apply(FUEL, [(0, 0)], "set", 3.0)
        theirs, _ = tables.patch(self.kinds[FUEL], self.unit.read_parameter(FUEL, slot=0), {(4, 4): 8.0})
        self.device.working[(0, FUEL)] = theirs                         # as from the unit's own screen
        with self.assertRaises(onunit.LiveError) as caught:
            self.changes.apply(FUEL, [(1, 1)], "set", 4.0)
        self.assertIn("changed on the ECU", str(caught.exception))
        self.assertEqual(self.held().cells[4][4], 8.0)                  # their change stands
        self.assertEqual((self.changes.changes(), self.changes.undo_count), ([], 0))    # ours for that table are forgotten
        self.changes.apply(FUEL, [(1, 1)], "set", 4.0)                  # from what the unit holds now, it goes on
        self.assertEqual((self.held().cells[1][1], self.held().cells[4][4]), (4.0, 8.0))

    def test_changes_with_one_tag_are_one_step_of_undo(self):
        original = self.held().cells
        self.changes.apply(FUEL, [(0, 0)], "set", 3.0, tag="autotune")
        self.changes.apply(FUEL, [(0, 0), (1, 1)], "put", [3.1, 4.0], tag="autotune")
        self.changes.apply(FUEL, [(2, 2)], "add", 0.5, tag="autotune")
        self.assertEqual(self.changes.undo_count, 1)
        taken = self.changes.undo()
        self.assertEqual((taken["parameter"], taken["cells"]), (FUEL, 3))           # the cells of all three
        self.assertEqual(self.held().cells, original)
        self.assertEqual((self.changes.undo_count, self.changes.changes()), (0, []))

    def test_a_change_between_them_keeps_its_own_step(self):
        self.changes.apply(FUEL, [(0, 0)], "set", 3.0, tag="autotune")
        self.changes.apply(FUEL, [(1, 1)], "set", 4.0)
        self.changes.apply(FUEL, [(2, 2)], "set", 5.0, tag="autotune")
        self.assertEqual(self.changes.undo_count, 3)
        self.changes.undo()
        self.assertEqual((self.held().cells[0][0], self.held().cells[1][1]), (3.0, 4.0))
        self.changes.apply(SPARK, [(1, 1)], "add", 1.0, tag="autotune")             # another table: a step of its own
        self.changes.apply(FUEL, [(2, 2)], "set", 5.0, tag="autotune")
        self.assertEqual(self.changes.undo_count, 4)

    def test_ignition_cycled_meanwhile_is_noticed_the_same_way(self):
        self.changes.apply(FUEL, [(0, 0)], "set", 3.0)
        self.device.restart()
        with self.assertRaises(onunit.LiveError):
            self.changes.undo()
        self.assertEqual((self.changes.changes(), self.changes.undo_count), ([], 0))

    def test_table_the_unit_keeps_under_a_password_is_not_changed(self):
        class Locked:
            def read_kept(self, parameter, slot=0):
                return b"\x7f" * 40, True

            def acknowledged(self, raw, attempts=3):
                raise AssertionError("nothing may be written")

        changes = onunit.Changes(Locked(), 0, self.kinds)
        with self.assertRaises(onunit.LiveError) as caught:
            changes.apply(FUEL, [(0, 0)], "set", 3.0)
        self.assertIn("password", str(caught.exception))

    # ---- being watched, being held back ----------------------------------------------------------------------------

    def test_every_write_is_noted_with_what_was_there_and_what_is_there_now(self):
        self.changes.apply(FUEL, [(0, 0)], "set", 3.0)
        self.changes.undo()
        self.assertEqual([(n["what"], n["parameter"]) for n in self.noted], [("change", FUEL), ("undo", FUEL)])
        self.assertEqual(self.noted[0]["cells"], [{"row": 0, "column": 0, "before": 2.517, "after": 3.0}])
        self.assertEqual(self.noted[0]["table"], self.kinds[FUEL].title)

    def test_change_can_be_held_back_before_anything_is_sent(self):
        def no_more_than_a_tenth(kind, table, new):
            for (row, column), value in new.items():
                if abs(value - table.cells[row][column]) > 0.1:
                    raise onunit.LiveError("too much at once")

        with self.assertRaises(onunit.LiveError):
            self.changes.apply(FUEL, [(0, 0)], "add", 0.5, check=no_more_than_a_tenth)
        self.assertEqual(self.writes(), [])
        self.changes.apply(FUEL, [(0, 0)], "add", 0.05, check=no_more_than_a_tenth)
        self.assertEqual(self.writes(), [RAM])


class LimitsTest(unittest.TestCase):
    """How far an agent may move a cell. No ECU is needed for this."""

    FUEL_KIND, SPARK_KIND, DEAD_TIME_KIND = (catalog.tables(182)[p] for p in (42, 46, 85))

    def fuel(self):
        return tables.Table(self.FUEL_KIND, [1000.0, 2000.0], [-0.6, 1.0], [[2.5, 9.0], [3.0, 14.5]])

    def dead_time(self, cells=(0.675, 0.44, 0.1, 0.0, -0.06)):
        return tables.Table(self.DEAD_TIME_KIND, [0.0], [8.0, 10.0, 12.0, 14.0, 16.0], [list(cells)])

    def refused(self, limits, table, new, base=None):
        try:
            limits.check(table.kind, table, base or table, new)
        except onunit.LiveError as exc:
            return str(exc)
        return None

    def test_three_levels_and_the_one_in_between_is_the_usual(self):
        self.assertEqual(onunit.Limits().describe(), {"level": "normal", "free": False, "step": 15.0, "total": 60.0,
                                                      "degrees": 3.0, "degrees_total": 10.0})
        self.assertEqual(onunit.Limits.of("careful").describe(), {"level": "careful", "free": False, "step": 5.0,
                                                                 "total": 25.0, "degrees": 1.0, "degrees_total": 5.0})
        self.assertEqual((onunit.Limits.of("free").describe()["level"], onunit.Limits.of("free").describe()["free"]), ("free", True))
        with self.assertRaises(ValueError):
            onunit.Limits.of("reckless")

    def test_numbers_of_ones_own_make_a_level_without_a_name(self):
        self.assertEqual(onunit.Limits(step=8, total=30, degrees=2, degrees_total=6).describe()["level"], "custom")
        for wrong in ({"step": 0}, {"step": -1}, {"total": "much"}, {"degrees": 100}, {"step": 20, "total": 10}):
            with self.assertRaises(ValueError):
                onunit.Limits(**wrong)

    def test_cell_of_a_main_fuel_table_is_limited_by_what_it_holds_itself(self):
        limits = onunit.Limits.of("normal")
        self.assertIsNone(self.refused(limits, self.fuel(), {(0, 0): 2.5 * 1.15}))
        said = self.refused(limits, self.fuel(), {(0, 0): 3.1})             # 24 %: though the table goes up to 14.5
        self.assertIn("15 %", said)
        self.assertIsNone(self.refused(limits, self.fuel(), {(1, 1): 14.5 * 1.15}))

    def test_ignition_is_limited_in_degrees(self):
        spark = tables.Table(self.SPARK_KIND, [1000.0], [-0.6, 1.0], [[20.0, 12.0]])
        self.assertIsNone(self.refused(onunit.Limits.of("normal"), spark, {(0, 0): 23.0}))
        self.assertIn("3 \u00b0", self.refused(onunit.Limits.of("normal"), spark, {(0, 0): 23.5}))
        self.assertIn("1 \u00b0", self.refused(onunit.Limits.of("careful"), spark, {(0, 0): 21.5}))

    def test_cell_of_any_other_table_may_move_by_a_share_of_the_tables_largest_value(self):
        # a dead-time curve: its cells are small and one is nought; a share of each cell would let nothing move
        table = self.dead_time()
        self.assertIsNone(self.refused(onunit.Limits.of("normal"), table, {(0, 3): 0.1}))        # 15 % of 0.675
        self.assertIsNone(self.refused(onunit.Limits.of("careful"), table, {(0, 3): 0.03}))      # 5 % of 0.675
        said = self.refused(onunit.Limits.of("careful"), table, {(0, 3): 0.1})
        self.assertIn("0.034", said)
        self.assertIn("largest", said)
        self.assertIsNone(self.refused(onunit.Limits.of("normal"), table, {(0, 4): -0.16}))      # below nought as well

    def test_table_that_holds_nothing_at_all_can_still_be_moved_a_little(self):
        flat = self.dead_time((0.0, 0.0, 0.0, 0.0, 0.0))
        self.assertIsNone(self.refused(onunit.Limits.of("normal"), flat, {(0, 0): 0.02}))        # twenty of its steps
        self.assertIsNotNone(self.refused(onunit.Limits.of("normal"), flat, {(0, 0): 0.05}))

    def test_changes_together_are_limited_from_what_the_table_held_before_them(self):
        base, now = self.dead_time(), self.dead_time((0.675, 0.44, 0.1, 0.4, -0.06))
        said = self.refused(onunit.Limits.of("normal"), now, {(0, 3): 0.45}, base)                # 0.45 from 0: over 60 % of 0.675
        self.assertIn("60 %", said)
        self.assertIsNone(self.refused(onunit.Limits.of("normal"), now, {(0, 3): 0.4}, base))

    def test_free_level_holds_nothing_back(self):
        free = onunit.Limits.of("free")
        self.assertIsNone(self.refused(free, self.fuel(), {(0, 0): 9.0}))
        self.assertIsNone(self.refused(free, self.dead_time(), {(0, 3): 2.0}))


if __name__ == "__main__":
    unittest.main()
