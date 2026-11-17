"""fttune/layout.py: the settings of a tune in an ECU's parameters, and back.

Three kinds of test. The codecs on small layouts made by hand, which need nothing of FuelTech's. The layouts
tools/gen_layout.py generated (skipped where data/layout_<format>.json is not there). And comparisons with
FuelTech's own converter through the harness (skipped where it cannot be run), on FT Manager's sample tunes
and, where they are there, the tunes of the owner's logs (never copied here).
"""
import base64
import gzip
import importlib.util
import os
import random
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET

from fttune import edit, layout, mapfile

HERE = os.path.dirname(os.path.abspath(__file__))
TUNER = os.path.dirname(HERE)
ROOT = os.path.dirname(TUNER)
SAMPLES = os.path.join(ROOT, "installer-payload", "C:", "Fueltech", "Samples")
LOGS = os.environ.get("FTTUNE_LOGS") or os.path.join(TUNER, "logs")


def _harness():
    path = os.path.join(TUNER, "tools", "fueltech.py")
    spec = importlib.util.spec_from_file_location("fttune_fueltech_for_layout", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module if module.available() else None


HARNESS = _harness()


# ---- a layout made by hand ------------------------------------------------------------------------------------

TUNE = b"""<?xml version="1.0"?>
<Adjust><Versao_COMPAT>999</Versao_COMPAT><ProductID>550</ProductID><Name>x</Name>
<Config><MaxRPM>7000</MaxRPM><Dead>1.25</Dead><Flags><On>true</On><Mode>B</Mode></Flags><Steps>5</Steps>
<Kind>Two</Kind><Label>AB</Label><Unused>3</Unused><Scale>1</Scale><Flow>12.5</Flow></Config>
<Log><Count>2</Count><Items><Item><Id>Two</Id><Div>10</Div></Item><Item><Id>One</Id><Div>20</Div></Item></Items>
<Locks><Lock><Key>One</Key><On>false</On></Lock><Lock><Key>Two</Key><On>true</On></Lock></Locks></Log>
</Adjust>"""

KIND = "Test+KindEnum"


def _hand_layout(checked=True):
    template = base64.b64encode(gzip.compress(ET.tostring(ET.fromstring(TUNE)))).decode()
    codecs = [
        {"k": "number", "op": "none", "c": 1.0, "r": "even", "w": 2, "s": True, "e": "big",
         "d": {"op": "none", "c": 1.0}},                                                         # 0 MaxRPM
        {"k": "number", "op": "div", "c": 0.001, "r": "even", "w": 2, "s": True, "e": "big",
         "d": {"op": "mul", "c": 0.001}},                                                        # 1 Dead
        {"k": "bits", "enc": {"true": 1, "false": 0}, "dec": {"0": "false", "1": "true"}},     # 2 On
        {"k": "bits", "enc": {"A": 0, "B": 1, "C": 2}, "dec": {"0": "A", "1": "B", "2": "C"}, "unknown": "keep"},
        {"k": "nbits", "lo": -32768, "hi": 32767},                                               # 4 Steps
        {"k": "int", "w": 1, "s": False, "e": "big", "dec": {}, "unknown": "keep"},             # 5 Kind
        {"k": "text", "enc": "low", "pad": 0, "cut": "drop", "dec_enc": "latin-1"},              # 6 Label
        {"k": "case", "by": "Config/Scale", "cases": {
            "1": {"k": "number", "op": "mul", "c": 1.0, "r": "even", "w": 2, "s": True, "e": "big", "d": {"op": "div", "c": 1.0}},
            "2": {"k": "number", "op": "mul", "c": 10.0, "r": "even", "w": 2, "s": True, "e": "big", "d": {"op": "div", "c": 10.0}}}},
        {"k": "number", "op": "none", "c": 1.0, "r": "even", "w": 1, "s": False, "e": "big", "d": {"op": "none", "c": 1.0}},
    ]
    settings = {
        "Config/MaxRPM": {"type": "Int32", "fields": [[1, [0, 2], 0]]},
        "Config/Dead": {"type": "Double", "fields": [[1, [2, 2], 1], [2, [0, 2], 1]]},       # kept twice
        "Config/Flags/On": {"type": "Boolean", "fields": [[1, [[4, 7]], 2]]},
        "Config/Flags/Mode": {"type": "Test+ModeEnum", "fields": [[1, [[4, 0], [4, 1]], 3]]},
        "Config/Steps": {"type": "Int32", "fields": [[1, [[5, 2], [5, 3], [5, 4]], 4]]},
        "Config/Kind": {"type": KIND, "fields": [[1, [6, 1], 5]]},
        "Config/Label": {"type": "String", "fields": [[1, [7, 3], 6]]},
        "Config/Flow": {"type": "Double", "fields": [[1, [10, 2], 7]]},
        "Config/Scale": {"type": "Int32", "fields": [[1, [12, 1], 8]]},
        "Log/Count": {"type": "Int32", "fields": [[3, [0, 1], 8]]},
    }
    lists = [
        {"path": "Log/Items", "item": "Item", "block": 3, "start": 1, "stride": 2, "capacity": 3,
         "fill": {"kind": "fields", "fields": {"Id": [0, "ff"], "Div": [1, "14"]}}, "count": None, "count_setting": "Log/Count",
         "fields": {"Id": {"type": KIND, "fields": [[3, [0, 1], codecs[5]]], "doubt": None},
                    "Div": {"type": "Int32", "fields": [[3, [1, 1], codecs[8]]], "doubt": None}},
         "defaults": {"Id": "One", "Div": "20"}, "default_order": [["Id", "One"], ["Div", "20"]]},
        {"kind": "keyed", "path": "Log/Locks", "item": "Lock", "block": 4, "key": "Key", "flag": "On",
         "bits": {"One": [0, 0], "Two": [0, 1]}, "absent": 1, "on": {"true": 1, "false": 0}},
    ]
    return layout.Layout({
        "format": 999, "checked": checked, "parameters": [1, 2, 3, 4, 5], "read_order": [2, 1, 3, 4, 5],
        "pieces": {"1": [1, 0, 13], "2": [2, 0, 2], "3": [3, 0, 4], "4": [3, 4, 3], "5": [4, 0, 1]},
        "blocks": {"1": "00" * 13, "2": "0000", "3": "00" * 7, "4": "fc"}, "tables": [], "codecs": codecs,
        "types": {KIND: {"kind": "enum", "names": [["One", 1], ["Two", 2]]},
                  "Test+ModeEnum": {"kind": "enum", "names": [["A", 0], ["B", 1], ["C", 2]]}},
        "kinds": {}, "settings": settings, "not_held": ["Config/Unused"], "structure": [], "unreproduced": {},
        "lists": lists, "template": template, "fresh": template})


class HandMade(unittest.TestCase):
    def setUp(self):
        self.lay = _hand_layout()
        layout._layouts[999] = self.lay
        self.tune = mapfile.MapFile("t", text=TUNE)

    def tearDown(self):
        layout._layouts.pop(999, None)

    def test_encode(self):
        blocks = layout.blocks_of(self.tune, 999)
        one = blocks[1]
        self.assertEqual(one[0:2], (7000).to_bytes(2, "big"))
        self.assertEqual(one[2:4], (1250).to_bytes(2, "big"))
        self.assertEqual(blocks[2], (1250).to_bytes(2, "big"))
        self.assertEqual(one[4], 0b10000001)                    # On in bit 7, Mode B in bits 0 and 1
        self.assertEqual(one[5], 5 << 2)                        # 5 in bits 2 to 4
        self.assertEqual(one[6], 2)
        self.assertEqual(one[7:10], b"AB\x00")
        self.assertEqual(one[10:12], (12).to_bytes(2, "big", signed=True))     # 12.5 to the even 12, Scale 1
        # the list: two items, then the filler; its count is a setting of its own
        self.assertEqual(blocks[3], bytes([2, 2, 10, 1, 20, 0xff, 0x14]))
        # looked up by key: One off, Two on, what no item names stays as the block has it
        self.assertEqual(blocks[4], bytes([0xfc | 0b10]))

    def test_held_parameters_in_pieces(self):
        held = layout.encode(self.tune, 999)
        self.assertEqual(list(held), [1, 2, 3, 4, 5])
        self.assertEqual(held[3] + held[4], layout.blocks_of(self.tune, 999)[3])

    def test_rounding_and_range(self):
        for value, number in (("0.0005", 0), ("0.0015", 2), ("0.0025", 2), ("-0.0015", -2), ("32.767", 32767)):
            self.assertEqual(layout.number_to_int(self.lay.codecs[1], value, "Double"), number, value)
        with self.assertRaises(ValueError):
            layout.number_to_int(self.lay.codecs[1], "32.768", "Double")
        draft = edit.Draft(self.tune)
        draft.set_setting("Config/Steps", "8")
        with self.assertRaises(ValueError):                     # 3 bits hold 0 to 7: no imitation of a cast
            layout.blocks_of(draft.tune, 999)

    def test_a_number_is_read_as_ft_managers_loader_reads_it(self):
        # a whole number with a point or an exponent does not open in FT Manager: it is not encoded here either
        for text in ("7001", " 7001 ", "+7001", "-5"):
            layout.number_to_int(self.lay.codecs[0], text, "Int32")
        for text in ("7001.0", "7001.5", "7.001e3", "7_001", "0x10", "seven", ""):
            with self.assertRaises(ValueError, msg=text):
                layout.number_to_int(self.lay.codecs[0], text, "Int32")
        for text in ("1.25", "1", ".5", "5.", "1e-3", "-1E-3"):
            layout.number_to_int(self.lay.codecs[1], text, "Double")
        for text in ("1_0", "inf", "nan", "1,5", ""):
            with self.assertRaises(ValueError, msg=text):
                layout.number_to_int(self.lay.codecs[1], text, "Double")
        draft = edit.Draft(self.tune)
        draft.set_setting("Config/MaxRPM", "7000.5")            # the draft takes any number; the encoding names the setting
        with self.assertRaisesRegex(ValueError, "Config/MaxRPM"):
            layout.blocks_of(draft.tune, 999)
        draft = edit.Draft(self.tune)
        draft.set_setting("Config/Steps", "5.0")                # kept in bits: a whole number all the same
        with self.assertRaises(ValueError):
            layout.blocks_of(draft.tune, 999)

    def test_case(self):
        draft = edit.Draft(self.tune)
        draft.set_setting("Config/Scale", "2")
        self.assertEqual(layout.blocks_of(draft.tune, 999)[1][10:12], (125).to_bytes(2, "big"))
        draft.set_setting("Config/Scale", "3")
        with self.assertRaises(layout.Unknown):
            layout.blocks_of(draft.tune, 999)

    def test_decode_round_trip(self):
        held = layout.encode(self.tune, 999)
        back = layout.decode(999, held, {"product_id": 450})
        self.assertEqual(back.setting("Config/Flow"), "12")    # 12.5 was kept as 12, to the even one
        for path in ("Config/MaxRPM", "Config/Dead", "Config/Flags/On", "Config/Flags/Mode", "Config/Steps",
                     "Config/Kind", "Config/Label", "Log/Items/Item/Id", "Log/Items/Item[2]/Div"):
            self.assertEqual(float(back.setting(path)) if path == "Config/Dead" else back.setting(path),
                             1.25 if path == "Config/Dead" else self.tune.setting(path), path)
        self.assertEqual(back.compat, 999)
        self.assertEqual(back.product_id, 450)

    def test_decode_of_an_ecu_that_lacks_a_block_keeps_the_fresh_values_and_does_not_give_them_as_read(self):
        held = layout.encode(self.tune, 999)
        del held[4]                                             # the second piece of block 3: the block is not there
        back = layout.decode(999, held)
        self.assertEqual(back.setting("Config/MaxRPM"), "7000")
        self.assertIn("Log/Count", back.unread)
        self.assertTrue(any(path.startswith("Log/Items/") for path in back.unread), sorted(back.unread))
        self.assertNotIn("Config/MaxRPM", back.unread)

    def test_block_an_ecu_keeps_longer_is_read_as_far_as_the_format_goes_and_a_shorter_one_is_refused(self):
        held = layout.encode(self.tune, 999)
        plain = layout.decode(999, held, {"product_id": 450})
        back = layout.decode(999, {**held, 2: held[2] + b"\xa1\x40\x0f"}, {"product_id": 450})
        self.assertEqual(ET.tostring(back._root), ET.tostring(plain._root))
        self.assertEqual((back.longer, plain.longer), ({2: 3}, {}))
        with self.assertRaises(layout.Unknown):
            layout.decode(999, {**held, 2: held[2][:-1]})
        with self.assertRaises(layout.Unknown):                 # a block held in two parameters: which one grew?
            layout.decode(999, {**held, 3: held[3] + b"\x00"})
        self.assertEqual([layout.whole_block(999, parameter) for parameter in (1, 2, 3, 4)], [True, True, False, False])

    def test_decode_list_length_from_its_count(self):
        held = layout.encode(self.tune, 999)
        held[3] = bytes([3]) + held[3][1:]                      # three items: the third is the filler's
        back = layout.decode(999, held)
        self.assertEqual(back.setting("Log/Items/Item[3]/Div"), "20")
        self.assertEqual(back.setting("Log/Items/Item[3]/Id"), "One")       # 0xff names nothing: a new item's
        held[3] = bytes([4]) + held[3][1:]
        with self.assertRaises(ValueError):
            layout.decode(999, held)

    def test_unknown_choice_keeps_what_it_had(self):
        held = layout.encode(self.tune, 999)
        held[1] = held[1][:4] + bytes([held[1][4] | 0b11]) + held[1][5:]     # Mode 3: no such choice
        self.assertEqual(layout.decode(999, held).setting("Config/Flags/Mode"), "B")

    def test_text_drops_zero_bytes(self):
        held = layout.encode(self.tune, 999)
        held[1] = held[1][:7] + b"A\x00\xe9" + held[1][10:]
        self.assertEqual(layout.decode(999, held).setting("Config/Label"), "Aé")

    def test_setting_bytes(self):
        found = layout.setting_bytes(999, self.tune, {"Config/MaxRPM": "7001"})
        self.assertEqual(found, {1: ({1: 0x58}, {1: 0x59})})
        found = layout.setting_bytes(999, self.tune, {"Config/Dead": "1.5"})
        self.assertEqual(set(found), {1, 2})                    # kept in two blocks: both change
        self.assertEqual(layout.setting_bytes(999, self.tune, {"Config/Unused": "4"}), {})
        draft = edit.Draft(self.tune)
        draft.set_setting("Log/Items/Item[2]/Div", "21")
        self.assertEqual(layout.setting_bytes(999, edit.saved(self.tune), draft.save()), {3: ({4: 20}, {4: 21})})

    def test_questions(self):
        self.assertTrue(layout.known(999))
        self.assertFalse(layout.known(998))
        self.assertTrue(layout.held(999, "Config/MaxRPM"))
        self.assertFalse(layout.held(999, "Config/Unused"))
        self.assertTrue(layout.held(999, "Log/Items/Item[1]/Div"))
        self.assertEqual(layout.choices(999, "Config/Kind"), ["One", "Two"])
        self.assertIsNone(layout.choices(999, "Config/MaxRPM"))
        with self.assertRaises(layout.Unknown):
            layout.held(999, "Config/Nothing")
        self.assertEqual(layout.parameters(999), [1, 2, 3, 4, 5])
        self.assertEqual(layout.fresh(999).setting("Config/MaxRPM"), "7000")

    def test_unchecked_format_refuses(self):
        layout._layouts[999] = _hand_layout(checked=False)
        self.assertFalse(layout.known(999))
        with self.assertRaises(layout.Unknown):
            layout.encode(self.tune, 999)
        self.assertEqual(layout.fresh(999).compat, 999)          # the fresh tune is FuelTech's all the same

    def test_paths(self):
        self.assertEqual(layout.canonical("a/b[1]/c"), "a/b/c")
        self.assertEqual(layout.canonical("a/b[11]/c"), "a/b[11]/c")

    def test_numbers_as_dotnet_writes_them(self):
        for value, text in ((100.0, "100"), (0.1, "0.1"), (1e-05, "1E-05"), (-0.5, "-0.5"), (1e15, "1E+15"), (1e14, "100000000000000"), (0.0001, "0.0001"),
                            (1234.5e-10, "1.2345E-07"),
                            (0.30000000000000004, "0.30000000000000004"), (12345.678, "12345.678")):
            self.assertEqual(layout.xml_number(value, "Double"), text)


# ---- the generated layouts ------------------------------------------------------------------------------------

def _generated(compat):
    return os.path.exists(os.path.join(layout.DATA, "layout_%d.json" % compat))


def _sample(name="Sample FuelTech.ftm"):
    path = os.path.join(SAMPLES, name)
    return path if os.path.exists(path) else None


def _owners_tune():
    if not os.path.isdir(LOGS):
        return None
    from fttune import logfile
    for name in sorted(os.listdir(LOGS)):
        if name.endswith(".ftml"):
            try:
                tune = logfile.LogFile(os.path.join(LOGS, name)).tune
            except Exception:
                continue
            if tune is not None and tune.compat == 182:
                return tune
    return None


@unittest.skipUnless(_generated(182), "no generated layout for map format 182 (tools/gen_layout.py)")
class Generated182(unittest.TestCase):
    def setUp(self):
        layout.forget()

    def test_checked_and_says_so(self):
        self.assertTrue(layout.known(182))
        data = layout._load(182).data
        self.assertTrue(data["checked"])
        self.assertGreaterEqual(data["checks"]["encode"]["tunes"], 40)
        self.assertEqual(data["checks"]["encode"]["problems"], 0)
        self.assertGreaterEqual(data["checks"]["random"]["tried"], 2000)
        self.assertGreaterEqual(data["checks"]["setting_bytes"]["tried"], 300)

    def test_parameters(self):
        found = layout.parameters(182)
        self.assertEqual(found[:2], [283, 1350])
        self.assertIn(460, found)
        self.assertIn(1116, found)                              # FT Manager's channel settings, in two pieces
        self.assertEqual(sorted(found), sorted(layout.read_order(182)))

    def test_fresh_round_trip_and_speed(self):
        tune = layout.fresh(182)
        started = time.time()
        held = layout.encode(tune)
        encoded = time.time() - started
        started = time.time()
        back = layout.decode(182, held)
        decoded = time.time() - started
        self.assertLess(encoded, 1.0)
        self.assertLess(decoded, 1.0)
        self.assertEqual(layout.encode(back), held)

    def test_setting_bytes_is_quick(self):
        tune = layout.fresh(182)
        layout.setting_bytes(182, tune, {"Config/MaxRPM": "6500"})            # the tune's settings read once
        started = time.time()
        found = layout.setting_bytes(182, tune, {"Config/MaxRPM": "6600"})
        self.assertLess(time.time() - started, 0.05)
        self.assertIn(283, found)

    def test_questions(self):
        self.assertTrue(layout.held(182, "Config/IdlePID_KD"))
        self.assertIsNotNone(layout.choices(182, "Config/EngineFlags/WheelType"))
        self.assertFalse(layout.held(182, "SW_Version"))
        self.assertTrue(layout.held(182, "Datalogger/Channels/DataloggerChannelItem[40]/ChannelID"))

    @unittest.skipUnless(_owners_tune(), "the owner's logs are not here")
    def test_owners_tune_round_trip(self):
        tune = _owners_tune()
        held = layout.encode(tune)
        self.assertEqual(layout.encode(layout.decode(182, held)), held)


# ---- against FuelTech's code ----------------------------------------------------------------------------------

def _resaved(path, folder):
    target = os.path.join(folder, "current.ftm")
    answer = HARNESS.run([{"op": "resave_tune", "path": path, "save_to": target}])[0]
    if "exception" in answer or not answer["result"].get("saved"):
        raise unittest.SkipTest("FuelTech's loader cannot read %s here" % path)
    return target


def _aimed(path, compat, folder):
    tune = mapfile.MapFile(path)
    tune._root.find("Versao_COMPAT").text = str(compat)
    target = os.path.join(folder, "aimed-%d.ftm" % compat)
    with open(target, "wb") as fh:
        fh.write(gzip.compress(b'<?xml version="1.0"?>\n' + ET.tostring(tune._root)))
    return target


@unittest.skipUnless(HARNESS and _generated(182) and _sample(), "needs the harness, the 182 layout and FT Manager's samples")
class AgainstFuelTech(unittest.TestCase):
    def setUp(self):
        layout.forget()
        self.folder = tempfile.mkdtemp(prefix="fttune-layout-")

    def tunes(self):
        found = [_resaved(_sample(name), self.folder) for name in ("Sample FuelTech.ftm",)]
        owner = _owners_tune()
        if owner is not None:
            path = os.path.join(self.folder, "owner.ftm")
            with open(path, "wb") as fh:
                fh.write(edit.saved(owner))
            found.append(path)
        return found

    def test_encode_and_decode(self):
        for path in self.tunes():
            aimed = _aimed(path, 182, self.folder)
            theirs = HARNESS.run([{"op": "adjust_buffers_from_file", "path": aimed, "parameters": "all"}])[0]["result"]
            ours = layout.blocks_of(mapfile.MapFile(aimed), 182)
            for block, data in ours.items():
                self.assertEqual(data.hex(), theirs[str(block)], "block %d of %s" % (block, path))
            held = layout.encode(mapfile.MapFile(aimed))
            target = os.path.join(self.folder, "decoded.ftm")
            lay = layout._load(182)
            order = []
            for parameter in lay.read_order:
                if lay.pieces[parameter][0] not in order:
                    order.append(lay.pieces[parameter][0])
            HARNESS.run([{"op": "decode_buffers", "compat": 182, "order": order, "save_to": target,
                          "buffers": {str(b): ours[b].hex() for b in order}}])
            import sys
            sys.path.insert(0, os.path.join(TUNER, "tools"))
            import gen_layout
            differ = gen_layout.compare_tunes(layout.decode(182, held), mapfile.MapFile(target), lay.tables,
                                              layout.decode(182, held).unread | set(gen_layout.HEADER_TEXTS))
            self.assertEqual(differ, [], path)

    def test_setting_bytes_as_fuel_techs_converter_finds_them(self):
        import sys
        sys.path.insert(0, os.path.join(TUNER, "tools"))
        import yardstick
        path = _aimed(self.tunes()[-1], 182, self.folder)
        tune = mapfile.MapFile(path)
        rnd = random.Random(7)
        values = layout.leaves(tune._root)
        lay = layout._load(182)
        import sys
        sys.path.insert(0, os.path.join(TUNER, "tools"))
        import gen_layout
        tried = 0
        while tried < 12:
            setting = rnd.choice([p for p in values if p in lay.settings and lay.settings[p].get("exact", True)])
            value = gen_layout.random_value(lay, setting, values[setting], lay.settings[setting]["type"], rnd, values)
            if value is None or value == values[setting]:
                continue
            draft = edit.Draft(tune)
            draft.set_setting(setting, value, named=True)
            old, new = yardstick.buffers_of([edit.saved(tune), draft.save()])       # FuelTech's converter's blocks
            theirs = {}
            for block in sorted(set(old) | set(new)):
                x, y = old.get(block, b""), new.get(block, b"")
                at = [i for i in range(len(x)) if x[i] != y[i]] if len(x) == len(y) else None
                if at:
                    theirs[block] = ({i: x[i] for i in at}, {i: y[i] for i in at})
            self.assertEqual(layout.setting_bytes(182, edit.saved(tune), draft.save()), theirs, (setting, value))
            tried += 1


if __name__ == "__main__":
    unittest.main()


class TablesAsTheConverterWritesThem(unittest.TestCase):
    """tables.from_xml and tables.encode where FuelTech's converter differs from a plain reading of a tune file."""

    class Kind:
        key, row_scale, column_scale, value_scale = "t", 1, 1000, 1000

    def test_cell_found_by_value_cut_to_two_decimals(self):
        from fttune import tables
        node = ET.fromstring(
            "<T><Linhas><double>500</double></Linhas><Colunas><double>-0.103</double><double>0</double></Colunas>"
            "<Tabela><Item><Key><double>500</double></Key><Value><SerializableDictionaryOfDoubleDouble>"
            "<Item><Key><double>-0.1</double></Key><Value><double>0.03</double></Value></Item>"
            "<Item><Key><double>0</double></Key><Value><double>0.05</double></Value></Item>"
            "</SerializableDictionaryOfDoubleDouble></Value></Item></Tabela></T>")
        table = tables.from_xml(self.Kind, node)
        self.assertEqual(table.cells, [[0.03, 0.05]])

    def test_one_axis_only_is_written(self):
        from fttune import tables
        table = tables.Table(self.Kind, [1.0, 2.0], [], [[], []])
        self.assertEqual(tables.encode(table).hex(), "020000010002")
        self.assertEqual(tables.encode(tables.Table(self.Kind, [], [], [])), b"\x00\x00")
