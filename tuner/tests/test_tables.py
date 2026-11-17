"""Tables: the format an ECU sends them in, and FuelTech's map files."""
import glob
import os
import unittest

from fttune import catalog, mapfile, tables

SAMPLES = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                       "installer-payload", "C:", "Fueltech", "_SAMPLE START MAPS")
SAMPLE = os.path.join(SAMPLES, "Import Drag Race", "FT550 VQ35DE 60-2 VVT.ftm")
FUEL = catalog.tables(189)[42]


def wire(rows, columns, cells):
    """A table as the ECU sends it: counts, then the column values, then each row value and its cells."""
    out = bytearray([len(rows), len(columns)])
    for c in columns:
        out += int(c).to_bytes(2, "big", signed=True)
    for r, line in zip(rows, cells):
        out += int(r).to_bytes(2, "big", signed=True)
        for value in line:
            out += int(value).to_bytes(2, "big", signed=True)
    return bytes(out)


class WireFormatTest(unittest.TestCase):
    def test_rows_columns_and_cells_come_out_scaled(self):
        table = tables.decode(FUEL, wire([1000, 2000], [-500, 0, 500], [[2000, 3000, 4000], [2500, 3500, 4500]]))
        self.assertEqual(table.rows, [1000.0, 2000.0])
        self.assertEqual(table.columns, [-0.5, 0.0, 0.5])
        self.assertEqual(table.cells, [[2.0, 3.0, 4.0], [2.5, 3.5, 4.5]])

    def test_cells_are_signed(self):
        spark = catalog.tables(189)[46]
        table = tables.decode(spark, wire([1000], [0], [[-55]]))
        self.assertEqual(table.cells, [[-5.5]])

    def test_answer_without_a_table_in_it_is_an_empty_table(self):
        self.assertTrue(tables.decode(FUEL, b"").empty)
        self.assertTrue(tables.decode(FUEL, b"\x00").empty)

    def test_answer_cut_short_is_an_error_not_a_smaller_table(self):
        whole = wire([1000, 2000], [0, 500], [[1, 2], [3, 4]])
        with self.assertRaises(ValueError):
            tables.decode(FUEL, whole[:-1])

    def test_repeated_axis_values_are_dropped_the_way_ft_managers_converter_drops_them(self):
        # FT Manager keys cells by axis value; a value seen before does not get a second column
        table = tables.decode(FUEL, wire([1000], [0, 500, 500], [[1000, 2000, 3000]]))
        self.assertEqual(table.columns, [0.0, 0.5])
        self.assertEqual(table.cells, [[1.0, 2.0]])

    def test_encoding_is_the_reverse_of_decoding(self):
        data = wire([400, 800, 1200], [-900, -500, 0], [[2517, 2638, 2763], [2542, 2675, 2799], [2615, 2755, 2878]])
        self.assertEqual(tables.encode(tables.decode(FUEL, data)), data)


class PatchTest(unittest.TestCase):
    """Changing cells in the bytes of a table as an ECU holds them: nothing but those cells' bytes may change."""

    DATA = wire([400, 800, 1200], [-900, -500, 0], [[2517, 2638, 2763], [2542, 2675, 2799], [2615, 2755, 2878]])

    def test_only_the_two_bytes_of_each_changed_cell_differ(self):
        changed, kept = tables.patch(FUEL, self.DATA, {(1, 2): 3.0, (0, 0): 2.6})
        differing = [i for i, (a, b) in enumerate(zip(self.DATA, changed)) if a != b]
        self.assertEqual(len(changed), len(self.DATA))
        # cell (row, column) lies at number (row + 1) * (columns + 1) + column + 1, two bytes each
        self.assertTrue(set(differing) <= {2 * 5, 2 * 5 + 1, 2 * 11, 2 * 11 + 1}, differing)
        self.assertEqual(kept, {(1, 2): 3.0, (0, 0): 2.6})

    def test_changed_bytes_read_as_the_new_values_and_everything_else_as_before(self):
        changed, _ = tables.patch(FUEL, self.DATA, {(1, 2): 3.0})
        before, after = tables.decode(FUEL, self.DATA), tables.decode(FUEL, changed)
        self.assertEqual((after.rows, after.columns), (before.rows, before.columns))
        self.assertEqual(after.cells[1][2], 3.0)
        after.cells[1][2] = before.cells[1][2]
        self.assertEqual(after.cells, before.cells)

    def test_value_is_kept_at_the_nearest_one_the_unit_can_hold(self):
        changed, kept = tables.patch(FUEL, self.DATA, {(0, 1): 2.63849})
        self.assertEqual(kept, {(0, 1): 2.638})
        self.assertEqual(changed, self.DATA)                            # that is the value it holds already

    def test_value_the_unit_cannot_hold_changes_nothing(self):
        with self.assertRaises(ValueError):
            tables.patch(FUEL, self.DATA, {(0, 0): 2.6, (1, 1): 40.0})   # a cell travels as a signed 16-bit number

    def test_cell_the_table_does_not_have_changes_nothing(self):
        for cell in ((3, 0), (0, 3), (-1, 0)):
            with self.assertRaises(IndexError):
                tables.patch(FUEL, self.DATA, {cell: 1.0})

    def test_table_that_repeats_an_axis_value_is_not_changed_in_place(self):
        # its cells are not read where its axis values say (see decode): better left alone
        with self.assertRaises(ValueError) as caught:
            tables.patch(FUEL, wire([1000], [0, 500, 500], [[1000, 2000, 3000]]), {(0, 0): 1.5})
        self.assertIn("repeats", str(caught.exception))

    def test_bytes_that_are_not_a_whole_table_are_not_changed(self):
        with self.assertRaises(ValueError):
            tables.patch(FUEL, self.DATA[:-1], {(0, 0): 1.5})
        with self.assertRaises(ValueError):
            tables.patch(FUEL, b"", {(0, 0): 1.5})

    def test_bytes_after_the_table_are_left_as_they_are(self):
        changed, _ = tables.patch(FUEL, self.DATA + b"\xab\xcd", {(2, 2): 1.0})
        self.assertEqual(changed[-2:], b"\xab\xcd")


class OperatingPointTest(unittest.TestCase):
    """Where on a table the engine is right now."""

    def setUp(self):
        self.table = tables.decode(FUEL, wire([1000, 2000, 3000], [-500, 0, 500], [[1, 2, 3], [4, 5, 6], [7, 8, 9]]))

    def test_point_between_breakpoints_is_given_as_fractional_row_and_column(self):
        self.assertEqual(self.table.locate(1500, -0.25), (0.5, 0.5))
        self.assertEqual(self.table.locate(3000, 0.5), (2.0, 2.0))

    def test_point_outside_the_table_sticks_to_its_edge(self):
        self.assertEqual(self.table.locate(500, -2.0), (0.0, 0.0))
        self.assertEqual(self.table.locate(9000, 3.0), (2.0, 2.0))

    def test_value_at_a_point_is_interpolated_between_the_four_cells_around_it(self):
        self.assertAlmostEqual(self.table.at(1500, -0.25), (0.001 + 0.002 + 0.004 + 0.005) / 4)
        self.assertAlmostEqual(self.table.at(2000, 0.0), 0.005)


@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample maps are not here")
class MapFileTest(unittest.TestCase):
    def test_map_file_says_what_it_is_for(self):
        tune = mapfile.MapFile(SAMPLE)
        self.assertEqual((tune.name, tune.product_id, tune.compat, tune.firmware_version), ("VQ35DE 60-2", 550, 172, 49100))

    def test_main_fuel_table_is_read_with_its_axes(self):
        fuel = mapfile.MapFile(SAMPLE).table(42)
        self.assertEqual((len(fuel.rows), len(fuel.columns)), (24, 11))
        self.assertEqual((fuel.rows[0], fuel.rows[-1], fuel.columns[0], fuel.columns[-1]), (400.0, 8000.0, -1.0, 0.0))
        self.assertAlmostEqual(fuel.cells[0][0], 2.517)

    def test_every_table_the_map_format_has_is_listed(self):
        tune = mapfile.MapFile(SAMPLE)
        self.assertEqual(len(tune.tables()), len(catalog.tables(172)))
        self.assertIn(46, {t.kind.parameter for t in tune.tables() if not t.empty})

    def test_map_saved_the_way_newer_ft_manager_versions_do_opens_like_any_other(self):
        def starts_like_gzip(path):
            with open(path, "rb") as fh:
                return fh.read(2) == b"\x1f\x8b"

        wrapped = [p for p in sorted(glob.glob(os.path.join(SAMPLES, "**", "*.ftm"), recursive=True))
                   if not starts_like_gzip(p)]
        self.assertGreater(len(wrapped), 5)
        for path in wrapped:
            tune = mapfile.MapFile(path)
            self.assertTrue(tune.product_id > 0 and tune.compat >= 126, path)
            self.assertTrue(any(not tune.table(p).empty for p in (42, 44, 46, 47) if tune.table(p)), path)

    def test_wrapped_maps_read_the_same_here_and_through_fueltechs_own_loader(self):
        import sys
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
        import fueltech
        from fttune import tables as wire
        if not fueltech.available():
            self.skipTest("needs the FuelTech-code harness")

        def starts_like_gzip(path):
            with open(path, "rb") as fh:
                return fh.read(2) == b"\x1f\x8b"

        def is_wrapped(path):                           # the newer wrapping, not a bare XML file
            with open(path, "rb") as fh:
                return fh.read()[-36:-20] == mapfile._WRAPPED_MARK

        wrapped = [p for p in sorted(glob.glob(os.path.join(SAMPLES, "**", "*.ftm"), recursive=True))
                   if not starts_like_gzip(p) and is_wrapped(p)][:4]
        self.assertGreater(len(wrapped), 1)
        answers = fueltech.run([{"op": "adjust_buffers_from_file", "path": p, "parameters": [42, 46]} for p in wrapped])
        if any("exception" in answer for answer in answers):
            # known gap: on this machine FuelTech's loader fails on its own wrapped files inside the harness
            # ("unsupported compression method"), so there is nothing to compare with
            self.skipTest("FuelTech's own loader does not open wrapped files in the harness")
        compared = 0
        for path, answer in zip(wrapped, answers):
            mine = mapfile.MapFile(path)
            self.assertEqual(mine.compat, answer["result"]["compat"], path)
            for parameter in (42, 46):
                sent = answer["result"].get(str(parameter))
                if not sent:
                    continue
                kind = catalog.tables(mine.compat)[parameter]
                theirs, ours = wire.decode(kind, bytes.fromhex(sent)), mine.table(parameter)
                self.assertEqual((ours.rows, ours.columns), (theirs.rows, theirs.columns), path)
                for line, their_line in zip(ours.cells, theirs.cells):
                    for value, their_value in zip(line, their_line):
                        self.assertAlmostEqual(value, their_value, delta=0.5 / kind.value_scale + 1e-9, msg=path)
                        compared += 1
        self.assertGreater(compared, 500)

    def test_file_that_is_not_a_map_is_rejected(self):
        with self.assertRaises(ValueError):
            mapfile.MapFile(__file__)


class CutKeyTest(unittest.TestCase):
    """A cell kept under a column cut to two decimals (FT Manager's Probike templates keep the column -0.103's cells
    under -0.1): the view of a tune file shows what the converter would send."""

    def test_a_made_tune_shows_the_cell_kept_under_the_cut_key(self):
        import xml.etree.ElementTree as ET
        kind = catalog.tables(189)[43]
        root = ET.Element("Adjust")
        for name, text in (("Versao_COMPAT", "189"), ("ProductID", "550")):
            ET.SubElement(root, name).text = text
        groups = ET.SubElement(root, kind.path.split("/")[0])
        groups.append(ET.fromstring(
            "<%s><Linhas><double>500</double></Linhas><Colunas><double>-0.103</double><double>0</double></Colunas>"
            "<Tabela><Item><Key><double>500</double></Key><Value><SerializableDictionaryOfDoubleDouble>"
            "<Item><Key><double>-0.1</double></Key><Value><double>1.25</double></Value></Item>"
            "<Item><Key><double>0</double></Key><Value><double>1.5</double></Value></Item>"
            "</SerializableDictionaryOfDoubleDouble></Value></Item></Tabela></%s>" % ((kind.path.split("/")[1],) * 2)))
        tune = mapfile.MapFile("made.ftm", text=ET.tostring(root))
        self.assertEqual(tune.table(43).cells, [[1.25, 1.5]])

    def test_the_probike_templates_read_as_the_converter_takes_them(self):
        found = glob.glob(os.path.join(os.path.dirname(SAMPLES), "**", "Probike*.ftm"), recursive=True)
        if not found:
            self.skipTest("FT Manager's Probike sample tunes are not here")
        for path in found:
            tune = mapfile.MapFile(path)
            fuel_b = tune.table(43)
            self.assertIn(-0.103, fuel_b.columns, path)
            for parameter, kind in catalog.tables(tune.compat).items():
                ours, converter = tune.table(parameter), tables.from_xml(kind, tune._root.find(kind.path))
                self.assertEqual((ours.rows, ours.columns, ours.cells), (converter.rows, converter.columns, converter.cells),
                                 (path, kind.key))


class EmptyTableOnTheWireTest(unittest.TestCase):
    def test_empty_table_is_sent_as_no_rows_and_no_columns(self):
        kind = catalog.tables(catalog.NEWEST)[42]
        empty = tables.decode(kind, bytes([0, 0]))
        self.assertTrue(empty.empty)
        self.assertEqual(tables.encode(empty), bytes([0, 0]))            # what FuelTech's converter sends for one


if __name__ == "__main__":
    unittest.main()
