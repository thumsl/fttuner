"""Changing a tune (switches, table cells) and saving it as a tune file."""
import os
import sys
import tempfile
import unittest

from fttune import edit, mapfile, tables

TUNER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLE = os.path.join(os.path.dirname(TUNER), "installer-payload", "C:", "Fueltech", "_SAMPLE START MAPS",
                      "Import Drag Race", "FT550 VQ35DE 60-2 VVT.ftm")
sys.path.insert(0, os.path.join(TUNER, "tools"))
import fueltech                                                      # noqa: E402

TRACTION = "Config/TractionCtrlFlags/Enabled"
from tests import current                                           # noqa: E402


@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample maps are not here")
class DraftTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tune = mapfile.MapFile(SAMPLE)

    def setUp(self):
        self.draft = edit.Draft(self.tune)

    def test_switch_can_be_flipped_and_the_original_stays_as_it_was(self):
        self.draft.set_setting(TRACTION, "true")
        self.assertEqual(self.draft.tune.setting(TRACTION), "true")
        self.assertEqual(self.tune.setting(TRACTION), "false")
        self.assertEqual(self.draft.changes(), [{"kind": "setting", "what": "TractionCtrlFlags › Enabled",
                                                 "path": TRACTION, "before": "false", "after": "true"}])

    def test_putting_a_value_back_leaves_no_change(self):
        self.draft.set_setting(TRACTION, "true")
        self.draft.set_setting(TRACTION, "false")
        self.assertEqual(self.draft.changes(), [])

    def test_switch_only_takes_on_or_off(self):
        with self.assertRaises(ValueError):
            self.draft.set_setting(TRACTION, "maybe")

    def test_number_only_takes_a_number(self):
        self.draft.set_setting("Config/TractionCtrl_RPM_Min", "4800")
        self.assertEqual(self.draft.tune.setting("Config/TractionCtrl_RPM_Min"), "4800")
        with self.assertRaises(ValueError):
            self.draft.set_setting("Config/TractionCtrl_RPM_Min", "fast")

    def test_setting_with_named_choices_cannot_be_changed_yet(self):
        with self.assertRaises(ValueError) as caught:
            self.draft.set_setting("Config/EngineFlags/MainMap", "TPS")
        self.assertIn("choices", str(caught.exception))

    def test_setting_the_tune_does_not_have_is_refused(self):
        with self.assertRaises(KeyError):
            self.draft.set_setting("Config/NoSuch/Thing", "true")

    def test_table_cell_can_be_changed(self):
        kept = self.draft.set_cell(42, 0, 0, 3.0)
        self.assertEqual(kept, 3.0)
        self.assertEqual(self.draft.tune.table(42).cells[0][0], 3.0)
        self.assertEqual(self.draft.tune.table(42).cells[0][1], self.tune.table(42).cells[0][1])
        self.assertAlmostEqual(self.tune.table(42).cells[0][0], 2.517)
        change = self.draft.changes()[0]
        self.assertEqual((change["kind"], change["parameter"], change["row"], change["column"], change["after"]),
                         ("cell", 42, 0, 0, 3.0))
        self.assertAlmostEqual(change["before"], 2.517)

    def test_cell_is_kept_at_the_nearest_value_the_unit_can_hold(self):
        self.assertEqual(self.draft.set_cell(42, 0, 0, 3.00049), 3.0)       # this table is held in thousandths
        self.assertEqual(self.draft.set_cell(46, 0, 0, 20.26), 20.3)        # and this one in tenths

    def test_value_the_unit_cannot_hold_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            self.draft.set_cell(42, 0, 0, 40.0)                             # 40,000 thousandths do not fit
        self.assertIn("32.767", str(caught.exception))

    def test_cell_that_is_not_in_the_table_is_refused(self):
        with self.assertRaises(IndexError):
            self.draft.set_cell(42, 99, 0, 3.0)
        with self.assertRaises(KeyError):
            self.draft.set_cell(99999, 0, 0, 3.0)

    def test_saved_file_opens_again_with_the_changes_and_nothing_else(self):
        self.draft.set_setting(TRACTION, "true")
        self.draft.set_cell(42, 3, 5, 4.321)
        again = mapfile.MapFile("saved.ftm", data=self.draft.save())
        self.assertEqual(again.setting(TRACTION), "true")
        self.assertEqual(again.table(42).cells[3][5], 4.321)
        before, after = self.tune.table(46), again.table(46)
        self.assertEqual((after.rows, after.columns, after.cells), (before.rows, before.columns, before.cells))
        self.assertEqual((again.name, again.compat, again.product_id), (self.tune.name, self.tune.compat, self.tune.product_id))

    def test_everything_can_be_taken_back(self):
        self.draft.set_setting(TRACTION, "true")
        self.draft.set_cell(42, 0, 0, 3.0)
        self.draft.revert()
        self.assertEqual(self.draft.changes(), [])
        self.assertAlmostEqual(self.draft.tune.table(42).cells[0][0], 2.517)


@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample maps are not here")
class SelectionTest(unittest.TestCase):
    """Doing one thing to several cells of a table at once. Cells are (row, column) pairs."""

    @classmethod
    def setUpClass(cls):
        cls.tune = mapfile.MapFile(SAMPLE)

    def setUp(self):
        self.draft = edit.Draft(self.tune)
        self.before = [list(line) for line in self.tune.table(42).cells]

    def cells(self):
        return self.draft.tune.table(42).cells

    def test_set_gives_every_chosen_cell_the_value(self):
        self.assertEqual(self.draft.apply(42, [(0, 0), (0, 1), (5, 5)], "set", 3.0), 3)
        self.assertEqual((self.cells()[0][0], self.cells()[0][1], self.cells()[5][5]), (3.0, 3.0, 3.0))
        self.assertEqual(self.cells()[0][2], self.before[0][2])

    def test_add_subtract_and_multiply(self):
        self.draft.apply(42, [(0, 0)], "add", 0.5)
        self.assertAlmostEqual(self.cells()[0][0], self.before[0][0] + 0.5)
        self.draft.apply(42, [(0, 1)], "subtract", 0.25)
        self.assertAlmostEqual(self.cells()[0][1], self.before[0][1] - 0.25)
        self.draft.apply(42, [(0, 2)], "multiply", 1.1)
        self.assertAlmostEqual(self.cells()[0][2], round(self.before[0][2] * 1.1, 3))      # kept in thousandths

    def test_interpolating_down_a_column_draws_a_straight_line_between_its_ends_along_the_real_axis(self):
        table = self.tune.table(42)
        rows = [12, 13, 14, 15]                                         # 2,800 3,000 3,500 4,000 rpm: unevenly spaced
        self.assertEqual([table.rows[r] for r in rows], [2800.0, 3000.0, 3500.0, 4000.0])
        self.draft.apply(42, [(r, 2) for r in rows], "interpolate", along="rows")
        top, bottom = self.before[12][2], self.before[15][2]
        for r in rows:
            expected = top + (bottom - top) * (table.rows[r] - 2800.0) / 1200.0
            self.assertAlmostEqual(self.cells()[r][2], round(expected, 3), msg=r)
        self.assertNotAlmostEqual(self.cells()[13][2], round((top * 2 + bottom) / 3, 3))  # not just evenly by position
        self.assertEqual(self.cells()[13][3], self.before[13][3])           # the column beside it is left alone

    def test_interpolating_along_a_row_works_the_same_way_sideways(self):
        table = self.tune.table(42)
        self.draft.apply(42, [(4, c) for c in range(2, 7)], "interpolate", along="columns")
        left, right = self.before[4][2], self.before[4][6]
        for c in range(2, 7):
            expected = left + (right - left) * (table.columns[c] - table.columns[2]) / (table.columns[6] - table.columns[2])
            self.assertAlmostEqual(self.cells()[4][c], round(expected, 3), msg=c)

    def test_interpolating_several_columns_at_once_does_each_on_its_own(self):
        self.draft.apply(42, [(r, c) for r in (0, 1, 2) for c in (0, 1)], "interpolate", along="rows")
        for c in (0, 1):
            self.assertAlmostEqual(self.cells()[1][c], round((self.before[0][c] + self.before[2][c]) / 2, 3))

    def test_interpolating_a_region_fills_it_from_its_four_corners_along_both_real_axes(self):
        table = self.tune.table(42)
        rows, columns = [12, 13, 14, 15], [2, 3, 4, 5, 6]
        self.assertEqual(self.draft.apply(42, [(r, c) for r in rows for c in columns], "interpolate", along="both"), 20)
        b = self.before
        for r in rows:
            down = (table.rows[r] - table.rows[12]) / (table.rows[15] - table.rows[12])
            for c in columns:
                across = (table.columns[c] - table.columns[2]) / (table.columns[6] - table.columns[2])
                expected = (b[12][2] * (1 - down) * (1 - across) + b[12][6] * (1 - down) * across
                            + b[15][2] * down * (1 - across) + b[15][6] * down * across)
                self.assertAlmostEqual(self.cells()[r][c], expected, delta=0.0005 + 1e-9, msg=(r, c))   # kept in thousandths
        for r, c in ((12, 2), (12, 6), (15, 2), (15, 6)):
            self.assertEqual(self.cells()[r][c], b[r][c], (r, c))               # the corners stay as they were
        self.assertNotEqual(self.cells()[13][4], b[13][4])                      # and it did change what lies between
        self.assertEqual(self.cells()[11][4], b[11][4])                         # nothing outside the region

    def test_interpolating_a_region_that_is_one_row_or_one_column_is_the_straight_line(self):
        other = edit.Draft(self.tune)
        along_row, down_column = [(4, c) for c in range(2, 7)], [(r, 9) for r in (12, 13, 14, 15)]
        self.draft.apply(42, along_row, "interpolate", along="both")
        other.apply(42, along_row, "interpolate", along="columns")
        self.draft.apply(42, down_column, "interpolate", along="both")
        other.apply(42, down_column, "interpolate", along="rows")
        self.assertEqual(self.cells(), other.tune.table(42).cells)
        self.assertNotEqual(self.cells(), self.before)

    def test_interpolating_a_region_changes_only_the_chosen_cells_inside_it(self):
        table, b = self.tune.table(42), self.before
        self.draft.apply(42, [(12, 2), (15, 6), (13, 4)], "interpolate", along="both")     # they span rows 12-15, columns 2-6
        down = (table.rows[13] - table.rows[12]) / (table.rows[15] - table.rows[12])
        across = (table.columns[4] - table.columns[2]) / (table.columns[6] - table.columns[2])
        expected = (b[12][2] * (1 - down) * (1 - across) + b[12][6] * (1 - down) * across
                    + b[15][2] * down * (1 - across) + b[15][6] * down * across)
        self.assertAlmostEqual(self.cells()[13][4], expected, delta=0.0005 + 1e-9)
        changed = [(r, c) for r in range(24) for c in range(11) if self.cells()[r][c] != b[r][c]]
        self.assertEqual(changed, [(13, 4)])

    def test_interpolating_a_region_needs_more_than_one_cell(self):
        with self.assertRaises(ValueError) as caught:
            self.draft.apply(42, [(3, 3)], "interpolate", along="both")
        self.assertIn("two", str(caught.exception))

    def test_interpolating_needs_to_be_told_which_way(self):
        for along in (None, "diagonal"):
            with self.assertRaises(ValueError):
                self.draft.apply(42, [(0, 0), (1, 0)], "interpolate", along=along)
        self.assertEqual(self.draft.changes(), [])

    def test_interpolating_needs_two_cells_in_a_line(self):
        with self.assertRaises(ValueError) as caught:
            self.draft.apply(42, [(0, 0), (1, 1)], "interpolate", along="rows")
        self.assertIn("two", str(caught.exception))

    def test_smoothing_pulls_a_cell_towards_the_cells_around_it(self):
        self.draft.apply(42, [(5, 5)], "smooth")
        b = self.before
        expected = (2 * b[5][5] + b[4][5] + b[6][5] + b[5][4] + b[5][6]) / 6
        self.assertAlmostEqual(self.cells()[5][5], round(expected, 3))

    def test_smoothing_a_corner_only_uses_the_neighbours_it_has(self):
        self.draft.apply(42, [(0, 0)], "smooth")
        b = self.before
        self.assertAlmostEqual(self.cells()[0][0], round((2 * b[0][0] + b[1][0] + b[0][1]) / 4, 3))

    def test_smoothing_several_cells_starts_from_the_values_before_it(self):
        self.draft.apply(42, [(5, 5), (5, 6)], "smooth")
        b = self.before
        self.assertAlmostEqual(self.cells()[5][6], round((2 * b[5][6] + b[4][6] + b[6][6] + b[5][5] + b[5][7]) / 6, 3))

    def test_nothing_is_changed_when_one_result_would_not_fit(self):
        with self.assertRaises(ValueError):
            self.draft.apply(42, [(0, 0), (23, 10)], "multiply", 5)        # the second would pass 32.767 ms
        self.assertEqual(self.cells()[0][0], self.before[0][0])
        self.assertEqual(self.draft.changes(), [])

    def test_operation_needs_its_number_and_must_be_one_that_exists(self):
        with self.assertRaises(ValueError):
            self.draft.apply(42, [(0, 0)], "add")
        with self.assertRaises(ValueError):
            self.draft.apply(42, [(0, 0)], "explode", 1)

    def test_cell_outside_the_table_refuses_the_whole_operation(self):
        with self.assertRaises(IndexError):
            self.draft.apply(42, [(0, 0), (99, 0)], "set", 3.0)
        self.assertEqual(self.draft.changes(), [])

    def test_put_gives_each_cell_its_own_value(self):
        table = self.tune.table(42)
        self.assertEqual(edit.new_values(table, [(0, 0), (5, 5), (0, 1)], "put", [3.0, 4.5, 2.25]),
                         {(0, 0): 3.0, (5, 5): 4.5, (0, 1): 2.25})
        self.assertEqual(self.draft.apply(42, [(0, 0), (5, 5)], "put", [3.0, 4.5]), 2)
        self.assertEqual((self.cells()[0][0], self.cells()[5][5], self.cells()[0][1]), (3.0, 4.5, self.before[0][1]))

    def test_put_needs_a_number_for_each_cell(self):
        table = self.tune.table(42)
        for cells, values in (([(0, 0), (0, 1)], [3.0]), ([(0, 0)], [3.0, 4.0]), ([(0, 0), (0, 0)], [3.0, 4.0]),
                              ([(0, 0)], ["much"]), ([(0, 0)], 3.0), ([(0, 0)], None), ([(0, 0)], [True])):
            with self.assertRaises(ValueError) as caught:
                edit.new_values(table, cells, "put", values)
            self.assertIn("one number for each cell", str(caught.exception))
        self.assertEqual(self.draft.changes(), [])

    def test_every_changed_cell_is_listed_as_a_change(self):
        self.draft.apply(42, [(0, 0), (0, 1)], "add", 1)
        self.assertEqual([(c["row"], c["column"]) for c in self.draft.changes()], [(0, 0), (0, 1)])

    def test_whole_table_at_once_is_quick(self):
        import time
        started = time.monotonic()
        self.assertEqual(self.draft.apply(42, [(r, c) for r in range(24) for c in range(11)], "multiply", 1.02), 264)
        self.assertLess(time.monotonic() - started, 2.0)


@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample maps are not here")
class UndoTest(unittest.TestCase):
    """Taking the last change back."""

    @classmethod
    def setUpClass(cls):
        cls.tune = mapfile.MapFile(SAMPLE)

    def setUp(self):
        self.draft = edit.Draft(self.tune)
        self.before = [list(line) for line in self.tune.table(42).cells]

    def cells(self):
        return self.draft.tune.table(42).cells

    def test_operation_on_several_cells_is_taken_back_as_a_whole(self):
        self.draft.apply(42, [(0, 0), (0, 1), (5, 5)], "multiply", 1.1)
        undone = self.draft.undo()
        self.assertEqual(self.cells(), self.before)
        self.assertEqual(self.draft.changes(), [])
        self.assertEqual((undone["kind"], undone["parameter"], undone["cells"], undone["what"]),
                         ("cells", 42, 3, "Main fuel table A (by MAP)"))

    def test_changes_are_taken_back_one_at_a_time_the_latest_first(self):
        self.draft.set_cell(42, 0, 0, 3.0)
        self.draft.apply(42, [(0, 0), (0, 1)], "add", 1)
        self.assertEqual(self.draft.undo_count, 2)
        self.draft.undo()
        self.assertEqual((self.cells()[0][0], self.cells()[0][1]), (3.0, self.before[0][1]))
        self.assertEqual([(c["row"], c["column"]) for c in self.draft.changes()], [(0, 0)])
        self.draft.undo()
        self.assertEqual(self.cells(), self.before)
        self.assertEqual(self.draft.undo_count, 0)

    def test_setting_is_taken_back_too(self):
        self.draft.set_setting("Config/TractionCtrlFlags/Enabled", "true")
        undone = self.draft.undo()
        self.assertEqual(self.draft.tune.setting("Config/TractionCtrlFlags/Enabled"), "false")
        self.assertEqual((undone["kind"], undone["what"]), ("setting", "TractionCtrlFlags \u203a Enabled"))
        self.assertEqual(self.draft.changes(), [])

    def test_with_nothing_to_take_back_nothing_happens(self):
        self.assertIsNone(self.draft.undo())
        self.assertEqual(self.cells(), self.before)

    def test_refused_operation_leaves_nothing_to_take_back(self):
        with self.assertRaises(ValueError):
            self.draft.apply(42, [(0, 0), (23, 10)], "multiply", 5)
        with self.assertRaises(ValueError):
            self.draft.set_setting("Config/TractionCtrlFlags/Enabled", "maybe")
        self.assertEqual(self.draft.undo_count, 0)

    def test_tune_with_everything_taken_back_saves_exactly_like_the_untouched_one(self):
        untouched = edit.Draft(self.tune).save()
        self.draft.apply(42, [(r, c) for r in range(24) for c in range(11)], "smooth")
        self.draft.set_setting("Config/TractionCtrlFlags/Enabled", "true")
        self.assertNotEqual(self.draft.save(), untouched)
        self.draft.undo()
        self.draft.undo()
        self.assertEqual(self.draft.save(), untouched)

    def test_throwing_all_changes_away_leaves_nothing_to_take_back(self):
        self.draft.set_cell(42, 0, 0, 3.0)
        self.draft.revert()
        self.assertIsNone(self.draft.undo())


@unittest.skipUnless(current.there(), "the sample tune or the layout of map format 182 is not here")
class CheckTest(unittest.TestCase):
    """What a changed tune becomes when it is encoded for an ECU (edit.check), by fttune's own code."""

    def test_check_names_what_an_ecu_would_be_sent_differently(self):
        draft = edit.Draft(current.tune())
        draft.set_cell(42, 0, 0, 3.0)
        found = edit.check(draft)
        self.assertTrue(found["checked"], found)
        self.assertEqual((found["differs"], found["fix_up_would_alter"]), (["Main fuel table A (by MAP)"], []))
        self.assertIn("1 parameter differently", found["summary"])

    def test_check_of_an_untouched_draft_finds_no_difference(self):
        found = edit.check(edit.Draft(current.tune()))
        self.assertEqual((found["checked"], found["differs"], found["fix_up_would_alter"]), (True, [], []))

    def test_value_that_does_not_fit_is_named_and_nothing_checked(self):
        draft = edit.Draft(current.tune())
        draft.set_setting("Config/IdlePID_KP", "100000")
        found = edit.check(draft)
        self.assertFalse(found["checked"])
        self.assertIn("IdlePID_KP", found["summary"])

    def test_tune_of_a_map_format_without_a_layout_says_so(self):
        found = edit.check(edit.Draft(mapfile.MapFile(SAMPLE)))
        self.assertFalse(found["checked"])
        self.assertIn("map format 172", found["summary"])


@unittest.skipUnless(fueltech.available() and current.there(), "needs the FuelTech-code harness and the sample maps")
class AgainstFuelTechTest(unittest.TestCase):
    """A saved file, read by FuelTech's own loader: what it would send to an ECU, parameter by parameter."""

    def wire(self, *paths):
        answers = fueltech.run([{"op": "adjust_buffers_from_file", "path": path, "parameters": "all"} for path in paths])
        for answer in answers:
            self.assertNotIn("exception", answer)
        return [answer["result"] for answer in answers]

    def saved(self, draft):
        folder = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, folder)
        path = os.path.join(folder, "saved.ftm")
        with open(path, "wb") as fh:
            fh.write(draft.save())
        return path

    def test_file_saved_without_changes_reads_exactly_like_the_original(self):
        original, saved = self.wire(SAMPLE, self.saved(edit.Draft(mapfile.MapFile(SAMPLE))))
        self.assertGreater(len([k for k, v in original.items() if v]), 300)
        self.assertEqual(saved, original)

    def test_check_says_what_fueltechs_own_check_says(self):
        import yardstick
        draft = edit.Draft(current.tune())
        draft.set_cell(42, 0, 0, 3.0)
        draft.set_setting(TRACTION, "true")
        for one in (draft, edit.Draft(current.tune())):
            ours, theirs = edit.check(one), yardstick.check_with_fueltech(one)
            self.assertTrue(ours["checked"] and theirs["checked"], ours)
            self.assertEqual((ours["differs"], ours["fix_up_would_alter"]), (theirs["differs"], theirs["fix_up_would_alter"]))
        self.assertEqual(len(edit.check(draft)["differs"]), 2)

    def test_only_what_was_edited_differs_and_it_holds_the_new_values(self):
        tune = mapfile.MapFile(SAMPLE)
        draft = edit.Draft(tune)
        draft.set_cell(42, 0, 0, 3.0)
        draft.set_setting(TRACTION, "true")
        original, saved = self.wire(SAMPLE, self.saved(draft))
        differing = sorted(key for key in original if original[key] != saved[key])
        self.assertIn("42", differing)
        self.assertEqual(len(differing), 2, differing)                  # the table, and the block that holds the switch
        from fttune import catalog
        sent = tables.decode(catalog.tables(tune.compat)[42], bytes.fromhex(saved["42"]))
        self.assertEqual(sent.cells[0][0], 3.0)
        self.assertEqual(sent.cells[0][1:], tune.table(42).cells[0][1:])


if __name__ == "__main__":
    unittest.main()
