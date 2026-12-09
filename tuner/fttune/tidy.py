"""What FT Manager itself does to a tune around its converters: before it sends a tune to an ECU, after it read one
from an ECU, and when it loads a tune file an older FT Manager saved.

These are rules of FT Manager, not of the ECU: what the ECU holds is the tune through the converter of its map
format, and these rules decide what that tune is. Before a write FT Manager tidies the tune up (it fits the cylinder
trim, gear and nitrous tables to the engine, sets the outputs of idle control, and so on), converts it for the
ECU's map format and, for the ECUs of some racing classes, switches off what the class does not allow. After a
read it converts what the converter gave for the ECU's map format and fills in what that format does not keep.
Nearly every conversion is for map formats below some number.

Each rule here is FT Manager's, written again from what its program does, with the formats it applies to. Where
FT Manager takes a step that is not done here, ``covers`` says so and the function raises NotCovered: such a
tune is not tidied up by guessing. Rules that look like mistakes of FT Manager's are done as FT Manager does them,
and say so.

A tune is the XML tree of a tune file (mapfile.MapFile). The tune handed in is never changed; each function gives
a changed copy. Tests compare what is done here with what FuelTech's own code does to the same tunes. Nothing here
has run against a real ECU.

What is said here is kept for later (i18n.later): it is shown on the page before a tune is sent.
"""
import contextlib
import copy
import json
import math
import os
import re
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

from . import mapfile
from .i18n import later, tr


class NotCovered(Exception):
    """A step FT Manager takes for this tune or this ECU is not done here; the reason says which."""


# ---- the tune as FT Manager's objects hold it ----------------------------------------------------------------------

def _net(value):
    """A value as FT Manager's tune files write it: true/false, whole numbers without a point, other numbers in
    the shortest form that reads back the same, with E for the exponent."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    value = float(value)
    if value == 0.0:
        return "-0" if math.copysign(1.0, value) < 0 else "0"
    if value == int(value) and abs(value) < 1e15:
        return str(int(value))
    return repr(value).replace("e", "E")


def _whole(value):
    """A number made whole as FT Manager makes it (to the nearest, halves to the even one)."""
    return int(round(value))


class _Ordered:
    """Keys and values in the order FT Manager's dictionaries keep them, which is the order its tune files write
    them in: the order they were added, except that one added after others were taken out takes the place of the
    latest one taken out."""

    def __init__(self):
        self._slots, self._free, self._at = [], [], {}

    def add(self, key, value):
        if key in self._at:
            raise NotCovered(later(lambda: tr("FT Manager's own code stops with an error on this tune (a table would get "
                                              "the same value twice on one axis)")))
        if self._free:
            place = self._free.pop()
            self._slots[place] = (key, value)
        else:
            place = len(self._slots)
            self._slots.append((key, value))
        self._at[key] = place

    def remove(self, key):
        place = self._at.pop(key, None)
        if place is not None:
            self._slots[place] = None
            self._free.append(place)

    def __contains__(self, key):
        return key in self._at

    def __getitem__(self, key):
        return self._slots[self._at[key]][1]

    def __setitem__(self, key, value):
        if key in self._at:
            self._slots[self._at[key]] = (key, value)
        else:
            self.add(key, value)

    def __len__(self):
        return len(self._at)

    def keys(self):
        return [slot[0] for slot in self._slots if slot is not None]

    def items(self):
        return [slot for slot in self._slots if slot is not None]


class _Table:
    """One of a tune's tables (FT Manager's EcuTable): the values of its rows and columns, each kept in a list in
    the order the file has them, and the cells by row and column."""

    def __init__(self, tree, node):
        self.tree, self.node, self.dirty = tree, node, False
        numbers = lambda name: [float(d.text) for d in node.findall("%s/double" % name)]
        self.rows, self.columns = numbers("Linhas"), numbers("Colunas")
        self.cells = _Ordered()
        for item in node.findall("Tabela/Item"):
            inner = _Ordered()
            for cell in item.findall("Value/*/Item"):
                inner.add(float(cell.find("Key/double").text), float(cell.find("Value/double").text))
            self.cells.add(float(item.find("Key/double").text), inner)

    def changed(self):
        self.dirty = True
        self.tree.changes += 1

    def axis(self, along):
        return self.rows if along == "rows" else self.columns

    def fit(self, along, steps, count, fill=0.0, keep_zero=False):
        """FT Manager's way of fitting an axis of steps (cylinders, gears, stages: 1, 2, 3 ...) to a count: when its
        highest value (made whole) is below the count, the steps up to the count it lacks are added at its end, their
        cells at ``fill``; when above, every value that is not a step up to the count is taken out (a value of 0 is
        kept where ``keep_zero``)."""
        axis = self.axis(along)
        top = _whole(max(axis)) if axis else 0
        if top < count:
            for step in [s for s in steps if s <= count and s not in axis]:
                self.add(along, step, fill)
        elif top > count:
            wanted = [s for s in steps if s <= count]
            for value in [v for v in axis if v not in wanted and not (keep_zero and v <= 0.0)]:
                self.remove(along, value)

    def add(self, along, value, fill=0.0):
        """A row or column added at the end of its axis, every cell of it at ``fill``."""
        if along == "rows":
            self.rows.append(value)
            inner = _Ordered()
            for column in self.columns:
                inner.add(column, fill)
            self.cells.add(value, inner)
        else:
            self.columns.append(value)
            for row in self.cells.keys():
                self.cells[row].add(value, fill)
        self.changed()

    def remove(self, along, value):
        """A row or column taken out (the first of its value on the axis, as FT Manager takes it out)."""
        axis = self.axis(along)
        if value in axis:
            axis.remove(value)
        if along == "rows":
            self.cells.remove(value)
        else:
            for row in self.cells.keys():
                self.cells[row].remove(value)
        self.changed()

    def make(self, rows, columns, values):
        """The table made anew with these rows and columns; ``values(row index, column index)`` gives each cell."""
        self.rows, self.columns = list(rows), list(columns)
        self.cells = _Ordered()
        for i, row in enumerate(self.rows):
            inner = _Ordered()
            for j, column in enumerate(self.columns):
                inner.add(column, values(i, j))
            self.cells.add(row, inner)
        self.changed()

    def copy_of(self, other):
        """Everything of another table, as FT Manager copies one (its cells in the order the other keeps them)."""
        self.rows, self.columns = list(other.rows), list(other.columns)
        self.cells = _Ordered()
        for row, inner in other.cells.items():
            mine = _Ordered()
            for column, value in inner.items():
                mine.add(column, value)
            self.cells.add(row, mine)
        self.changed()

    def write(self):
        """The table back into the tune's file."""
        def numbers(name, values):
            holder = self.node.find(name)
            if holder is None:
                holder = ET.SubElement(self.node, name)
            holder.clear()
            for value in values:
                ET.SubElement(holder, "double").text = _net(value)
        numbers("Linhas", self.rows)
        numbers("Colunas", self.columns)
        holder = self.node.find("Tabela")
        if holder is None:
            holder = ET.SubElement(self.node, "Tabela")
        holder.clear()
        for row, inner in self.cells.items():
            item = ET.SubElement(holder, "Item")
            ET.SubElement(ET.SubElement(item, "Key"), "double").text = _net(row)
            cells = ET.SubElement(ET.SubElement(item, "Value"), "SerializableDictionaryOfDoubleDouble")
            for column, value in inner.items():
                cell = ET.SubElement(cells, "Item")
                ET.SubElement(ET.SubElement(cell, "Key"), "double").text = _net(column)
                ET.SubElement(ET.SubElement(cell, "Value"), "double").text = _net(value)


# The ECU's inputs and outputs in the order FT Manager goes through them (InOutSensors' indices)
_INPUTS = ["IOSensors/Config_In_%d" % n for n in range(1, 21)]
_OUTPUTS = (["IOSensors/Config_A%d" % n for n in range(1, 9)] + ["IOSensors/Config_B%d" % n for n in range(1, 9)] +
            ["IOSensors/Config_C%d" % n for n in range(1, 5)] + ["IOSensors/Config_A%d" % n for n in range(9, 17)] +
            ["IOSensors/Config_C%d" % n for n in range(5, 9)])
_DASHES = ["Interface/DashItems", "Interface/DashItems_Secondary_1", "Interface/DashItems_Secondary_2",
           "Interface/DashItems_Secondary_3"]

# FT Manager's classes of ECU, by the first digits of the product number (as StatusInfo works them out)
_CLASSES = ((400, 500, "FT45_CLASS"), (500, 550, "FT5_CLASS"), (550, 600, "FT55_CLASS"), (600, 700, "FT6_CLASS"))


def _class_of(product_id):
    return next((name for low, high, name in _CLASSES if low <= product_id < high), None)


class _Tree:
    """A copy of a tune's XML, with what a rule needs: settings by their place, tables, and a count of changes."""

    def __init__(self, tune, root=None):
        if root is None:
            with mapfile.no_collection():
                root = copy.deepcopy(tune._root)
        self.root = root                    # ``root``: an XML tree that is the copy already
        self.path = tune.path
        self.changes = 0
        self.said = []
        self._tables = {}

    def at(self, path):
        node = self.root.find(path)
        if node is None:
            raise NotCovered(later(lambda: tr("the tune has no %s, which FT Manager's rules use") % path))
        return node

    def has(self, path):
        return self.root.find(path) is not None

    def text(self, path):
        return (self.at(path).text or "").strip()

    def number(self, path):
        return float(self.text(path))

    def whole(self, path):
        return int(float(self.text(path)))

    def on(self, path):
        return self.text(path) == "true"

    def put(self, path, value):
        """One setting given a value (a node or a place); counted as a change when its text changes."""
        node = path if isinstance(path, ET.Element) else self.at(path)
        text = value if isinstance(value, str) else _net(value)
        if (node.text or "").strip() != text:
            node.text = text
            self.changes += 1

    def items(self, path):
        """The elements of a list (an array or a list of FT Manager's objects)."""
        return list(self.at(path))

    def numbers(self, path):
        return [float((node.text or "0").strip()) for node in self.items(path)]

    def table(self, path):
        if path not in self._tables:
            self._tables[path] = _Table(self, self.at(path))
        return self._tables[path]

    def keyed(self, path, key):
        """The value of an entry of one of FT Manager's dictionaries kept by a whole number (gearbox tables)."""
        for item in self.items(path):
            if float(item.find("Key/*").text) == key:
                return item.find("Value")[0]
        raise NotCovered(later(lambda: tr("FT Manager's own code stops with an error on this tune (%s has no entry %d)")
                               % (path, key)))

    def input_measuring(self, measure):
        """The first input that measures this (as FT Manager looks for one), or None."""
        return next((self.at(p) for p in _INPUTS if self.has(p) and self.text(p + "/MeasureType") == measure), None)

    def output_doing(self, function):
        """The first output given this function (as FT Manager looks for one), or None."""
        return next((self.at(p) for p in _OUTPUTS if self.has(p) and self.text(p + "/OutputFunction") == function), None)

    @contextlib.contextmanager
    def step(self, words):
        """What a rule changed, said in ``words`` (made later) when it changed anything."""
        before = self.changes
        yield
        if self.changes > before:
            self.said.append(later(words))

    def tune(self):
        """The changed copy as a tune of its own (made of the tree itself: it is not written out and read again)."""
        for table in self._tables.values():
            if table.dirty:
                table.write()
        return mapfile.MapFile(self.path, root=self.root)


def _sub(node, path):
    found = node.find(path)
    if found is None:
        raise NotCovered(later(lambda: tr("the tune has no %s, which FT Manager's rules use") % path))
    return found


# ---- FT Manager's tidying-up before a write (Adjust.FixAllFunctions), for every map format --------------------------

_CYLINDERS = [float(n) for n in range(1, 13)]
_STAGES = [float(n) for n in range(1, 7)]
_GEARS = [float(n) for n in range(1, 11)]
_SHIFTS = [float(n) for n in range(1, 21)]      # an upshift and a downshift for each gear

_CYLINDER_TRIMS = ["InjTables/Inj_CylinderTrim_Rpm_Table", "InjTables/Inj_CylinderTrim_Map_Table",
                   "InjTables/Inj_CylinderTrim_Time_Table", "IgnTables/Ign_CylinderTrim_Table",
                   "IgnTables/Ign_CylinderTrim_Time_Table", "InjTables/Inj_ProNitroCylinder_Table"]
_NITROUS_STAGES = [("FuncTables/Func_ProNitroStagesTime_Table", "columns"), ("FuncTables/Func_ProNitroInjOff_Table", "columns"),
                   ("FuncTables/Func_ProNitroIgnOff_Table", "columns"), ("FuncTables/Func_ProNitroStagesRPM_Table", "columns"),
                   ("InjTables/Inj_ProNitroCylinder_Table", "rows"), ("IgnTables/Ign_ProNitro_Table", "rows"),
                   ("InjTables/Inj_ProNitroA_Table", "rows"), ("InjTables/Inj_LambdaRpmStage_Table", "columns"),
                   ("InjTables/Inj_LambdaTimeStage_Table", "columns")]


def _bank_outputs(tree):
    """Adjust.FixBankOutputNum: each bank of injectors drives as many outputs as its mode allows. Sequential: one per
    cylinder. Batch: one per cylinder, one per two, or a single one, else one per cylinder. Semi-sequential: one per
    cylinder or one per two, else one per cylinder."""
    cylinders = tree.whole("Config/NoCilindros")
    for bank in "AB":
        place, mode = "Config/Bank%sOutNum" % bank, tree.text("Config/EngineFlags/Bank%s_Mode" % bank)
        outputs = tree.whole(place)
        allowed = {"Sequencial": (cylinders,), "Batch": (cylinders, cylinders // 2, 1)}.get(mode, (cylinders, cylinders // 2))
        if outputs not in allowed:
            with tree.step(lambda bank=bank: tr("the number of injector outputs of bank %s was set to %d, one for each "
                                                "cylinder") % (bank, cylinders)):
                tree.put(place, cylinders)


def _cylinder_trims(tree):
    """Adjust.FixCylinderTrimTables: the cylinder trim tables (and nitrous's per cylinder) have a column for each
    cylinder, 1 to the number of cylinders; columns added are 0."""
    cylinders = tree.whole("Config/NoCilindros")
    with tree.step(lambda: (tr("the cylinder trim tables were made to fit 1 cylinder") if cylinders == 1 else
                            tr("the cylinder trim tables were made to fit %d cylinders") % cylinders)):
        for path in _CYLINDER_TRIMS:
            tree.table(path).fit("columns", _CYLINDERS, cylinders)


def _idle_outputs(tree):
    """Adjust.FixIdleConfigOutput. A stepper motor for idle control takes four outputs: C1 to C4 for a bipolar motor,
    A9 to A12 otherwise, and the other four lose the stepper's functions. A PWM idle valve: the first output given that
    function (else C1) is made a PWM output, inverted as idle control says, at idle control's frequency."""
    actuator = tree.text("Config/IdleFlags/ActuatorType")
    if actuator == "StepMotor":
        bipolar = tree.text("Config/AuxOutFlags7/StepMotorModel") == "Bipolar"
        used, freed = (("C1", "C2", "C3", "C4"), ("A9", "A10", "A11", "A12"))[::1 if bipolar else -1]
        with tree.step(lambda: tr("outputs %s to %s were given to the idle stepper motor") % (used[0], used[3])):
            for number, (out, other) in enumerate(zip(used, freed), 1):
                tree.put("IOSensors/Config_%s/OutputFunction" % out, "MPasso_%d" % number)
                tree.put("IOSensors/Config_%s/OutputMode" % out, "GPIO_Normal")
                if tree.text("IOSensors/Config_%s/OutputFunction" % other) == "MPasso_%d" % number:
                    tree.put("IOSensors/Config_%s/OutputFunction" % other, "Nenhum")
    elif actuator == "PWM":
        output = tree.output_doing("Lenta_PWM")
        with tree.step(lambda: tr("the idle valve's output was set to idle control's PWM mode and frequency")):
            if output is not None:
                inverted = tree.on("Config/IdleFlags/IdleActuatorInvertOutput")
                tree.put(_sub(output, "OutputMode"), "PWM_Invertido" if inverted else "PWM_Normal")
            else:
                output = tree.at("IOSensors/Config_C1")
                tree.put(_sub(output, "OutputFunction"), "Lenta_PWM")
                tree.put(_sub(output, "OutputMode"), "PWM_Normal")
            tree.put(_sub(output, "PWMTimeBase"), tree.text("Config/IdlePWMFrequency"))


def idle_takes(tune):
    """What _idle_outputs (FT Manager's rule, copied as it is) would take from a tune before a write: [(output, the
    function it had in the tune)] for each output it gives to the idle stepper motor or the idle valve that was assigned
    to something else. Empty where those outputs are free or the idle actuator's already. ``tune``: the tune as FT
    Manager's loader leaves it (before_write's rules come after its fields from the ECU, which leave outputs alone)."""
    setting = tune.setting
    actuator = setting("Config/IdleFlags/ActuatorType")
    if actuator == "StepMotor":
        bipolar = setting("Config/AuxOutFlags7/StepMotorModel") == "Bipolar"
        used = ("C1", "C2", "C3", "C4") if bipolar else ("A9", "A10", "A11", "A12")
        own = lambda function: function.startswith("MPasso_")
    elif actuator == "PWM" and not any(setting(path + "/OutputFunction") == "Lenta_PWM" for path in _OUTPUTS):
        used, own = ("C1",), lambda function: function == "Lenta_PWM"
    else:
        return []
    taken = []
    for output in used:
        function = setting("IOSensors/Config_%s/OutputFunction" % output)
        if function not in (None, "", "Nenhum") and not own(function):
            taken.append((output, function))
    return taken


def _gear_tables(tree):
    """Adjust.FixGearNumberTables: the tables by gear have a row for each gear (by gear change: one fewer; the
    automatic gearbox's shift table: an upshift and a downshift per gear change, its lock-up table two per gear);
    the rev limit by gear has a column for each, added at the engine's highest rpm."""
    gears = tree.whole("Config/GearQtde")
    with tree.step(lambda: (tr("the tables by gear were made to fit 1 gear") if gears == 1 else
                            tr("the tables by gear were made to fit %d gears") % gears)):
        tree.table("FuncTables/Func_GearChangeEnrichment_NEW_Table").fit("rows", _GEARS, gears - 1)
        tree.table("FuncTables/Gear_Change_Retard_NEW_Table").fit("rows", _GEARS, gears - 1)
        tree.table("FuncTables/Func_GearEnrich_NEW_Table").fit("rows", _GEARS, gears)
        tree.table("FuncTables/Func_GearRetard_NEW_Table").fit("rows", _GEARS, gears)
        tree.table("FuncTables/AutoGearbox_GearChange_Table").fit("rows", _SHIFTS, (gears - 1) * 2)
        tree.table("FuncTables/AutoGearbox_LinePress_Table").fit("rows", _GEARS, gears, keep_zero=True)
        tree.table("FuncTables/AutoGearbox_LinePress_ChangeTrim_Table").fit("rows", _GEARS, gears, keep_zero=True)
        tree.table("FuncTables/Lockup_Table").fit("rows", _SHIFTS, gears * 2)
        tree.table("FuncTables/ALS_Opening_Table").fit("rows", _GEARS, gears, keep_zero=True)
        tree.table("FuncTables/HardCut_Gear_Table").fit("columns", _GEARS, gears, fill=tree.whole("Config/MaxRPM"),
                                                        keep_zero=True)


def _gear_inputs(tree):
    """Adjust.FixGearConfigInput. Where the gear controller or the gear change manager reads a strain gauge, two
    inputs are set up for it (In 19 and 20 of an FT600, In 13 and 14 of an FT550): analog, a calibration of the two
    points 0 as 0 and 5 as 5 (written as these numbers, into a field the tune keeps in millivolts: its upper point is
    5 mV, where FT Manager's own tunes end an input at 5000 as 5000), 63 points averaged, no filter. What it tells names the inputs and, for each
    whose calibration ended elsewhere, the upper point it had. A gear change's ignition cut above 50 becomes 0."""
    strain = ((tree.on("Config/AuxOutFlags2/GearController_EN") and
               tree.text("Config/AuxOutFlags3/GearController_SensorType") == "StrainGage") or
              (tree.on("Config/Gearchgmngr_Flags/Enabled") and tree.text("Config/Gearchgmngr_Flags/Mode") == "StrainGauge"))
    inputs = {"FT6_CLASS": (19, 20), "FT55_CLASS": (13, 14)}.get(tree.text("FT_CLASS")) if strain else None
    if inputs:
        moved = []                              # (input, its calibration's upper point before) where that was not 5 as 5
        with tree.step(lambda: tr("inputs %d and %d were set up for the strain gauge of the gear change") % inputs):
            for number, measure in zip(inputs, ("StrainGaugePIndex", "StrainGaugeNIndex")):
                sensor = tree.at("IOSensors/Config_In_%d" % number)
                tree.put(_sub(sensor, "MeasureType"), measure)
                tree.put(_sub(sensor, "SensorType"), "StrainGauge")
                tree.put(_sub(sensor, "ChConfig/ChMode"), "Analog")
                upper = _upper_point(sensor)
                _straight_line(tree, sensor)
                if upper != ("5", "5"):
                    moved.append((number, upper))
                for name, value in (("LineaTableSize", 2), ("AvrgPoints", 63), ("DeltaPercentSamples", 25), ("OffSet", 0.0),
                                    ("ChConfig/DigitalFilter_EN", False), ("ChConfig/ChOffSet", "Disabled"),
                                    ("ChConfig/LineaTableEnabled", False), ("ChConfig/MaxMinEnabled", False),
                                    ("ChConfig/PuSel", True)):
                    tree.put(_sub(sensor, name), value)
        for number, upper in moved:
            tree.said.append(later(lambda number=number, upper=upper: (
                tr("the calibration of input %d now ends at 5 as 5, where it ended at %s as %s (FT Manager writes these "
                   "numbers into a field the tune keeps in millivolts)") % (number, upper[0], upper[1]) if upper else
                tr("the calibration of input %d now ends at 5 as 5, where it had no points (FT Manager writes these numbers "
                   "into a field the tune keeps in millivolts)") % number)))
    with tree.step(lambda: tr("ignition cuts of the gear change above 50 were set to 0")):
        for node in tree.items("Config/GearCtrl_Cut_Ign"):
            if float(node.text) > 50.0:
                tree.put(node, 0.0)


def _upper_point(sensor):
    """(Tension, Value) as the tune writes them of the last point an input's calibration uses (by its LineaTableSize;
    the last it has where it has fewer); None where it has no points."""
    points = sensor.findall("LineaTable/Tabela/InSensorLineaItem")
    if not points:
        return None
    try:
        size = int(float(sensor.findtext("LineaTableSize") or 0))
    except ValueError:
        size = 0
    point = points[min(size, len(points)) - 1] if size > 0 else points[-1]
    return (point.findtext("Tension") or "").strip(), (point.findtext("Value") or "").strip()


def _straight_line(tree, sensor):
    """An input's calibration made the two points 0 as 0 and 5 as 5, the numbers as FT Manager writes them (Tension
    and Value; the tune keeps Tension in millivolts)."""
    points = _sub(sensor, "LineaTable/Tabela")
    was = [(p.findtext("Tension"), p.findtext("Value")) for p in points]
    if was != [("0", "0"), ("5", "5")]:
        points.clear()
        for volts in ("0", "5"):
            point = ET.SubElement(points, "InSensorLineaItem")
            ET.SubElement(point, "Tension").text = volts
            ET.SubElement(point, "Value").text = volts
        tree.changes += 1


def _nitrous_tables(tree):
    """Adjust.FixProNitroTables: progressive nitrous's tables have a row or column for each stage, 1 to the number of
    stages (added at 0); then anything on those axes that is not a stage 1 to 6 is taken out."""
    stages = tree.whole("Config/ProNitro_Stages")
    with tree.step(lambda: (tr("the progressive nitrous tables were made to fit 1 stage") if stages == 1 else
                            tr("the progressive nitrous tables were made to fit %d stages") % stages)):
        for path, along in _NITROUS_STAGES:
            tree.table(path).fit(along, _STAGES, stages)
        for path, along in _NITROUS_STAGES:
            table = tree.table(path)
            for value in [v for v in table.axis(along) if v not in _STAGES]:
                table.remove(along, value)


def _nitrous_outputs(tree):
    """Adjust.FixProNitroOutputs: the first output of each nitrous stage is inverted or not as progressive nitrous's
    output mode says."""
    mode = "GPIO_Invertido" if tree.text("Config/ProNitroFlags/OutputMode") == "Invertida" else "GPIO_Normal"
    with tree.step(lambda: tr("the outputs of the nitrous stages were set to progressive nitrous's output mode")):
        for stage in range(1, 7):
            output = tree.output_doing("ProNitro_%d" % stage)
            if output is not None:
                tree.put(_sub(output, "OutputMode"), mode)


def _scales(tree):
    """Adjust.FixDataloggerAndDash: a log channel's or a dash item's range that is empty (its highest the same as its
    lowest) gets 1 more at the top, and so does a dash item's alarm range."""
    with tree.step(lambda: tr("ranges of log channels or dash items whose top equalled their bottom were made 1 wider")):
        for channel in tree.items("Datalogger/FTManagerChannels"):
            if float(_sub(channel, "MaxValue").text) == float(_sub(channel, "MinValue").text):
                tree.put(_sub(channel, "MaxValue"), float(channel.find("MaxValue").text) + 1.0)
        for dash in _DASHES:
            for item in tree.items(dash):
                for top, bottom in (("ExibMax", "ExibMin"), ("AlarmMax", "AlarmMin")):
                    if float(_sub(item, top).text) == float(_sub(item, bottom).text):
                        tree.put(_sub(item, top), float(item.find(top).text) + 1.0)


def _fix_all(tree):
    """Adjust.FixAllFunctions, in its order. (Its ninth part, FixOutputConfigs, does nothing in FT Manager 5.72.)"""
    _bank_outputs(tree)
    _cylinder_trims(tree)
    _idle_outputs(tree)
    _gear_tables(tree)
    _gear_inputs(tree)
    _nitrous_tables(tree)
    _nitrous_outputs(tree)
    _scales(tree)


def fix_ups(tune):
    """(a copy of the tune as FT Manager's tidying-up before a write leaves it, what that changed), for any map
    format: Adjust.FixAllFunctions alone, without the conversions for an ECU."""
    with mapfile.no_collection():
        tree = _Tree(tune)
        _fix_all(tree)
        return tree.tune(), tree.said


# ---- FT Manager's conversions before a write, by the ECU's map format (Adjust.ConvOnWriteECU) -----------------------

_FRESH_INPUT = (("SensorType", "Custom"), ("MeasureType", "Nenhum"), ("OffSet", 0.0), ("ChConfig/ChMode", "Disabled"),
                ("ChConfig/LineaTableEnabled", False), ("ChConfig/ChOffSet", "Disabled"), ("ChConfig/MaxMinEnabled", False),
                ("ChConfig/PercentMode", False), ("ChConfig/PuSel", False), ("ChConfig/DigitalInverted", False),
                ("ChConfig/DigitalFilter_EN", False), ("ChConfig/Calibrated", False), ("Maximum", 0.0), ("Minimum", 0.0),
                ("LineaTableSize", 32), ("AvrgPoints", 0), ("DeltaPercentSamples", 0), ("DigitalTriggerHi", 0.0),
                ("DigitalTriggerLo", 0.0), ("DigitalFrequency", 0.0), ("FreqMult", 1.0), ("FreqDiv", 1.0),
                ("DigitalConfig", "An_Level"), ("SensorUnit", ""), ("SensorDescription", ""), ("SensorShortDesc", ""),
                ("SensorDivider", 1), ("DigFilterFc", 50.0), ("DigFilterQ", 0.6), ("CalibrationConstant", 0.0), ("Vago_01", 0))
_BUTTONS = ("Button_ActiveHi_Index", "Button_ActiveHi_PU_Index", "Button_ActiveLo_Index", "Button_ActiveLo_PU_Index")

# (the setting format 158 and later keeps, the one older formats keep) of the gear settings FT Manager copies across
_GEAR_LISTS = (("Config/GearRPMDrop_NEW", "Config/GearRPMDrop"), ("Config/GearSpeedRatio_NEW", "Config/GearSpeedRatio"),
               ("Config/GearChangeOutRpm_NEW", "Config/ShiftAlertOutRpmGear"),
               ("Config/ShiftAlertRpmGear_NEW", "Config/ShiftAlertRpmGear"),
               ("Config/GearCtrl_Cut_Duration_NEW", "Config/GearCtrl_Cut_Duration"),
               ("Config/GearCtrl_Cut_Ign_NEW", "Config/GearCtrl_Cut_Ign"), ("Config/GearCtrl_Cut_Level_NEW", "Config/GearCtrl_Cut_Level"),
               ("Config/WSTGT_Target_Fast_Gear_NEW", "Config/WSTGT_Target_Fast_Gear"),
               ("Config/GearChangeOut_PowerRed_Dur_NEW", "Config/GearChangeOut_PowerRed_Dur"),
               ("Config/GearChangeOut_PowerRed_Ign_NEW", "Config/GearChangeOut_PowerRed_Ign"),
               ("Config/GearChangeOut_PowerRed_Cut_NEW", "Config/GearChangeOut_PowerRed_Cut"),
               ("Config/GearDetect_Delay_NEW", "Config/GearDetect_Delay"))
# (the table format 158 and later keeps, the one older formats keep, the highest gear the old one has rows for)
_GEAR_TABLES = (("FuncTables/Func_GearRetard_NEW_Table", "FuncTables/Func_GearRetard_Table", 6),
                ("FuncTables/Func_GearEnrich_NEW_Table", "FuncTables/Func_GearEnrich_Table", 6),
                ("FuncTables/Func_GearChangeEnrichment_NEW_Table", "FuncTables/Func_GearChangeEnrichment_Table", 5),
                ("FuncTables/Gear_Change_Retard_NEW_Table", "FuncTables/Gear_Change_Retard_Table", 5),
                ("FuncTables/LedBar_RPM_NEW_Table", "FuncTables/LedBar_RPM_Table", 6))
_SOLENOID_MAPS = ("Config/AutoGearboxOut_Interm_Map_Up", "Config/AutoGearboxOut_Interm_Map_Down",
                  "Config/AutoGearboxOut_Map_Up", "Config/AutoGearboxOut_Map_Down",
                  "Config/AutoGearboxOut_Interm_Map_Up_Full", "Config/AutoGearboxOut_Interm_Map_Dn_Full")
# the automatic gearbox's settings for each gear: (as format 186 and later keep them, as older formats keep them)
_GEARBOX_V2_TO_V1 = (("ON_Hold_LowLoad", "On_Hold_LowLoad"), ("ON_Hold_HighLoad", "On_Hold_HighLoad"),
                     ("Rise_Ramp", "Rise_Ramp_LowLoad"), ("Rise_Ramp", "Rise_Ramp_HighLoad"),
                     ("OFF_Hold_LowLoad", "Off_Hold_LowLoad"), ("OFF_Hold_HighLoad", "Off_Hold_HighLoad"),
                     ("Fall_Ramp", "Fall_Ramp_LowLoad"), ("Fall_Ramp", "Fall_Ramp_HighLoad"),
                     ("Up_Hold_ON_PWM", "On_Hold_PWM_LowLoad"), ("Up_Hold_ON_PWM", "On_Hold_PWM_HighLoad"),
                     ("Up_Final_PWM", "Final_PWM_LowLoad"), ("Up_Final_PWM", "Final_PWM_HighLoad"),
                     ("Up_Hold_OFF_PWM", "Off_Hold_PWM_LowLoad"), ("Up_Hold_OFF_PWM", "Off_Hold_PWM_HighLoad"))
_GEARBOX_V1 = "Config/AutoGearBox_Gear_Config_Table/Tbl"
_GEARBOX_V2 = "Config/AutoGearBox_V2_Gear_Config_Table/Tbl"


def _replace(tree, path, index, source):
    """An item of a list made a copy of another item (FT Manager's Clone of a gearbox solenoid map item)."""
    holder = tree.at(path)
    old = holder[index]
    if ET.tostring(old) != ET.tostring(source):
        holder[index] = copy.deepcopy(source)
        tree.changes += 1


def _copy_list(tree, to, source, shift=0):
    """Each item of the list at ``to`` given the value of the one ``shift`` places on in the list at ``source``."""
    values = tree.items(source)
    for i, node in enumerate(tree.items(to)):
        tree.put(node, (values[i + shift].text or "").strip())


def _fresh_input(tree, sensor):
    """An input as FT Manager makes a new one: not used, nothing calibrated."""
    for name, value in _FRESH_INPUT:
        tree.put(_sub(sensor, name), value)
    points = _sub(sensor, "LineaTable/Tabela")
    if len(points):
        points.clear()
        tree.changes += 1


def _for_ecu_before_write(tree, compat):
    """Adjust.ConvOnWriteECU for an ECU of map format ``compat``: the tune as FT Manager 5.72 keeps it, turned into
    what that format expects. Most steps are for formats below a number; the newest first here, as they are checked,
    but done in FT Manager's order (oldest first)."""
    if compat < 129:
        with tree.step(lambda: tr("the lambda inputs and dash items were renamed as map formats below 129 name them")):
            if tree.whole("Datalogger/ChannelCount") > 64:
                tree.put("Datalogger/ChannelCount", 64)
            for old, new in (("Exhaust_O2Index", "Lambda1Index"), ("Right_Bank_O2Index", "Lambda1Index"),
                             ("Left_Bank_O2Index", "Lambda2Index")):
                sensor = tree.input_measuring(old)
                if sensor is not None:
                    tree.put(_sub(sensor, "MeasureType"), new)
            items = [_sub(item, "DashItem") for item in tree.items("Interface/DashItems")]
            both = (any(i.text == "DASH_ITEM_O2_LEFT" for i in items) and any(i.text == "DASH_ITEM_O2_RIGHT" for i in items))
            for item in items:
                if both and item.text == "DASH_ITEM_O2_LEFT":
                    tree.put(item, "DASH_ITEM_LAMBDA1")
                if both and item.text == "DASH_ITEM_O2_RIGHT":
                    tree.put(item, "DASH_ITEM_LAMBDA2")
                if item.text in ("DASH_ITEM_O2_LEFT", "DASH_ITEM_O2_RIGHT", "DASH_ITEM_O2_EXAUST"):
                    tree.put(item, "DASH_ITEM_LAMBDA1")
    with tree.step(lambda: tr("the log's channels beyond its number of channels were left out")):
        channels, count = tree.at("Datalogger/Channels"), tree.whole("Datalogger/ChannelCount")
        while len(channels) > max(count, 0):
            channels.remove(channels[-1])
            tree.changes += 1
    if compat < 130:
        table = tree.table("FuncTables/Func_TimeBasedRevLimiter_Table")
        if len(table.columns) > 16:
            with tree.step(lambda: tr("the time-based rev limiter was cut to 16 points, as map formats below 130 hold")):
                # only the first row loses the cells of the columns taken out, as in FT Manager
                first = table.rows[0]
                for value in sorted(table.columns)[16:]:
                    table.columns.remove(value)
                    table.cells[first].remove(value)
                    table.changed()
    if compat < 137 and tree.text("FT_CLASS") != "FT6_CLASS":
        with tree.step(lambda: tr("inputs 12 to 20 were cleared: an ECU of a map format below 137 has none")):
            for number in range(12, 21):
                _fresh_input(tree, tree.at("IOSensors/Config_In_%d" % number))
    if compat <= 137:
        with tree.step(lambda: tr("ignition cuts of the gear change above 50 were set to 0")):
            for node in tree.items("Config/GearCtrl_Cut_Ign"):
                if float(node.text) > 50.0:
                    tree.put(node, 0.0)
    if compat < 138:
        with tree.step(lambda: tr("settings were converted as map formats below 138 keep them (TPS filter, rpm settings, "
                                  "nitrous stages)")):
            sensor = tree.input_measuring("TPSIndex")
            if sensor is not None:
                tree.put(_sub(sensor, "ChConfig/DigitalFilter_EN"), True)
                tree.put(_sub(sensor, "DigFilterFc"), 125.0)
            tree.put("Config/EditionModeFlags/RpmSettingsMode", "Avancado")
            switches, stages = tree.items("Config/ProNitro_Stages_EN"), tree.whole("Config/ProNitro_Stages")
            if stages > len(switches):
                raise NotCovered(later(lambda: tr("FT Manager's own code stops with an error on this tune (more nitrous "
                                                  "stages than it has switches for)")))
            for i, node in enumerate(switches):
                tree.put(node, i < stages)
            tree.put("Config/ProNitro_Stages", 6)
    if compat < 139:
        with tree.step(lambda: tr("the digital filter of button inputs was switched off, as map formats below 139 need")):
            for path in _INPUTS:
                if tree.text(path + "/SensorType") in _BUTTONS:
                    tree.put(path + "/ChConfig/DigitalFilter_EN", False)
    if compat < 140:
        with tree.step(lambda: tr("the ignition at start-up and the fuel pump were converted as map formats below 140 keep "
                                  "them")):
            table = tree.table("IgnTables/Ign_Startup_Temp_Table")
            if len(table.cells):
                try:
                    tree.put("Config/StartUpIgnition", table.cells[table.rows[0]][table.columns[0]])
                except (KeyError, IndexError):
                    raise NotCovered(later(lambda: tr("FT Manager's own code stops with an error on this tune (the "
                                                      "ignition at start-up table has no first cell)")))
            if not tree.on("Config/AuxOutFlags3/FuelPump_En"):
                tree.put("Config/AuxOutFlags/FuelPumpMode", "Disabled")
    if compat < 143:
        with tree.step(lambda: tr("the air conditioning's input was converted as map formats below 143 keep it")):
            tree.put("Config/AuxOutFlags/AC_Actuation",
                     "Negativo" if tree.on("Config/AuxOutFlags3/AC_InvertInput") else "Positivo")
    if compat < 147:
        with tree.step(lambda: tr("the inputs' ranges and the MAP sensor were converted as map formats below 147 keep "
                                  "them")):
            for path in _INPUTS:
                sensor = tree.at(path)
                values = [float(p.findtext("Value")) for p in _sub(sensor, "LineaTable/Tabela")]
                if values:
                    tree.put(_sub(sensor, "Minimum"), min(values))
                    tree.put(_sub(sensor, "Maximum"), max(values))
                if _sub(sensor, "MeasureType").text == "MAPIndex" and _sub(sensor, "SensorType").text != "MapOut":
                    tree.put("Config/AuxOutFlags4/MAP_ExternalSensor_En", True)
            if not tree.on("Config/AuxOutFlags2/Wheelie_CutStage_EN"):
                tree.put("Config/WheelieCutStageDuration", 0.0)
    if compat < 148 and tree.text("Config/IdleFlags/ActuatorType") == "ETPS":
        with tree.step(lambda: tr("the electronic throttle's idle positions were converted as map formats below 148 keep "
                                  "them")):
            tree.table("FuncTables/Func_IdleTargetPosition_Table").copy_of(
                tree.table("FuncTables/Func_IdleTargetPosition_ETC_Table"))
            tree.put("Config/IdlePositionReference", tree.text("Config/Idle_Start_Pos_Ref_Cold_ETC"))
            tree.put("Config/IdlePositionReferenceHot", tree.text("Config/Idle_Start_Pos_Ref_Hot_ETC"))
    if compat < 153:
        with tree.step(lambda: tr("the inputs' filters were converted as map formats below 153 keep them")):
            for path in _INPUTS:
                measure = tree.text(path + "/MeasureType")
                percent, samples = ((True, 2) if measure in ("TPSIndex", "Borb1AIndex", "Borb1BIndex", "Borb2AIndex",
                                                             "Borb2BIndex") else
                                    (True, 4) if measure == "MAPIndex" else (False, 10))
                tree.put(path + "/ChConfig/PercentMode", percent)
                tree.put(path + "/DeltaPercentSamples", samples)
    if compat < 156:
        with tree.step(lambda: tr("the gear change output's duration mode was converted as map formats below 156 keep it")):
            tree.put("Config/AuxOutFlags2/GearChangeOut_DurationMode", tree.text("Config/AuxOutFlags4/GearChangeOut_DurationMode"))
    if compat < 158:
        with tree.step(lambda: tr("the settings and tables by gear were converted as map formats below 158 keep them")):
            for new, old in _GEAR_LISTS:
                _copy_list(tree, old, new)
            _copy_list(tree, "Config/GearAnalogLevels", "Config/GearAnalogLevels_NEW", shift=1)
            for new, old, highest in _GEAR_TABLES:
                table = tree.table(old)
                table.copy_of(tree.table(new))
                # As FT Manager does it: where the table goes past its highest gear, it is gears 1 to 6 that are taken
                # out, not the ones past the highest (a mistake of FT Manager's, kept).
                if (_whole(max(table.rows)) if table.rows else 0) > highest:
                    for gear in range(1, 7):
                        table.remove("rows", float(gear))
            tree.put("Config/AuxOutFlags/GearDetectionMode", tree.text("Config/AuxOutFlags4/GearDetectionMode_New"))
            tree.put("Config/TwoStep_Lauch_Delay", tree.number("Config/TwoStep_Lauch_Delay") * 1000.0)
    if compat < 179:
        with tree.step(lambda: tr("the launch control's and the blip's inputs were converted as map formats below 179 keep "
                                  "them")):
            tree.put("Config/LaunchControlFlags/ThreeStepInputMode", tree.text("Config/AuxOutFlags8/ThreeStepInputMode"))
            tree.put("Config/Gearchgmngr_Flags/Downshift_ETC_En", tree.text("Config/AuxOutFlags8/GCM_BlipEN"))
            tree.put("Config/AuxOutFlags6/BlipInputMode", tree.text("Config/AuxOutFlags8/Blip_InputMode") == "gearCut")
    if compat < 184:
        with tree.step(lambda: tr("the automatic gearbox's solenoid maps were converted as map formats below 184 keep "
                                  "them")):
            up_full = tree.items("Config/AutoGearboxOut_Interm_Map_Up_Full/Items")
            down_full = tree.items("Config/AutoGearboxOut_Interm_Map_Dn_Full/Items")
            if tree.on("Config/AuxOutFlags7/AutoGearBox_InterGears_EN"):
                for place, full in (("Config/AutoGearboxOut_Interm_Map_Down/Items", down_full),
                                    ("Config/AutoGearboxOut_Interm_Map_Up/Items", up_full)):
                    _replace(tree, place, 0, full[0])
                    _replace(tree, place, 1, full[2])
                for i in range(2, 23):
                    _replace(tree, "Config/AutoGearboxOut_Interm_Map_Up/Items", i, up_full[i + 2])
                for i in range(2, 23):
                    _replace(tree, "Config/AutoGearboxOut_Interm_Map_Down/Items", i, down_full[i + 2])
            else:
                for i in range(13):
                    _replace(tree, "Config/AutoGearboxOut_Map_Up/Items", i, up_full[i * 2])
                for i in range(13):
                    _replace(tree, "Config/AutoGearboxOut_Map_Down/Items", i, down_full[i * 2])
    if compat < 186:
        with tree.step(lambda: tr("the automatic gearbox's settings by gear were converted as map formats below 186 keep "
                                  "them")):
            new, old = tree.items(_GEARBOX_V2), tree.items(_GEARBOX_V1)
            for i in range(13):
                for source, target in _GEARBOX_V2_TO_V1:
                    tree.put(_sub(old[i], target), _sub(new[i], source).text.strip())


# ---- what FT Manager switches off for the ECUs of racing classes (Adjust.VARIATION_Lock_Funtions) ---------------------
# By the ECU's product variation. What each class may not use: the functions of outputs, and what inputs measure.

_NHRA_OUTPUTS = ("WheelieStg_1", "WheelieStg_2", "Wastegate_Boost_3Way", "Wastegate_Boost_Decrease", "Wastegate_Boost_Increase",
                 "BOOST2_CONTROL_INCREASE", "BOOST2_CONTROL_DECREASE", "BOOST2_CONTROL_3WAY", "DiffCtrl_Eng_1",
                 "DiffCtrl_Eng_2", "TracCtrl_Out", "BRACKET", "ALS_OUT", "AIR_COMPRESSOR", "EGATE1_MA", "EGATE1_MB",
                 "EGATE2_MA", "EGATE2_MB", "THROTTLESTOP_OUT")
_TRACTION_INPUTS = ("TractionCtrl_Act_BtnSw_Index", "TractionCtrl_Sel_AnalogSw_Index", "TractionCtrl_Sel_Table1_Index",
                    "TractionCtrl_Sel_Table2_Index", "TractionCtrl_Sel_Table3_Index", "TractionCtrl_Sel_Table4_Index",
                    "TractionCtrl_Sel_Table5_Index", "TractionCtrl_Sel_Table6_Index", "TractionCtrl_Sel_TableUp_Index",
                    "TractionCtrl_Sel_TableDown_Index")
_EXT_IGNITIONS = tuple("ExtIgn_Ign%d_Index" % n for n in range(1, 9))
_THROTTLE_STOP_BUTTONS = ("Bracket_PreStagingBtn_Index", "TStop_BumpDownBtn_Index", "TStop_BumpUpBtn_Index",
                          "TStop_SuperBumpBtn_Index")
_ADJUST_BUTTONS = ("AdjustChangerBtn_Index",) + tuple("Adjust_%d_Btn_Index" % n for n in range(1, 6))
_NHRA_INPUTS = (("WstgtCtrl_BoostP_InputIndex", "WstgtCtrl2_BoostP_InputIndex") +
                tuple("DiffCtrl_EngPosition_%dIndex" % n for n in range(1, 6)) +
                ("DiffCtrl_SelPosition_1Index", "DiffCtrl_SelPosition_2Index") + _TRACTION_INPUTS +
                ("DavisProfiler_RetSgnlIndex", "DavisProfiler_CutSgnlIndex", "MAPIndex", "WastedGatePressureIndex",
                 "Blip_SwichIndex", "Bracket_BumpDnBtn_Index", "Bracket_BumpUpBtn_Index", "Bracket_SuperBumpBtn_Index",
                 "P2P_SwitchIndex", "WstgtCtrl_Pressure_InputIndex", "WstgtCtrl2_Pressure_InputIndex", "ALS_Switch_Index",
                 "Interlock_Button_Index", "CompAir_Press_Index", "EGate_BoostP_InputIndex", "EGate1_Pos_Index",
                 "EGate2_Pos_Index", "EGate1_Temp_Index", "EGate2_Temp_Index") + _EXT_IGNITIONS + _THROTTLE_STOP_BUTTONS)
_DTC_OUTPUTS = ("WheelieStg_1", "WheelieStg_2", "TracCtrl_Out", "Wastegate_Boost_3Way", "Wastegate_Boost_Decrease",
                "Wastegate_Boost_Increase", "BOOST2_CONTROL_INCREASE", "BOOST2_CONTROL_DECREASE", "BOOST2_CONTROL_3WAY",
                "AC_out", "AUXPUMP", "Com_Var", "Dry_Nitro_1", "Dry_Nitro_2", "Wet_Nitro_1", "Wet_Nitro_2", "Boost",
                "Saida_MAP", "Saida_MAP_2", "RPMOUT", "DiffCtrl_Eng_1", "DiffCtrl_Eng_2") + \
               tuple("GenOut_%d" % n for n in range(1, 9)) + tuple("ProNitro_%d" % n for n in range(1, 7)) + \
               ("TimeBased_Out", "TransbreakPulse", "TransbreakPulse_Sec", "ETPS1_MA", "ETPS1_MB", "ETPS2_MA", "ETPS2_MB",
                "VVTI_Exaust_1", "VVTI_Exaust_2", "VVTI_Intake_1", "VVTI_Intake_2", "BRACKET", "GEARCHANGE_R",
                "GEARCHANGE_1") + tuple("MECHFUEL_%d" % n for n in range(1, 9)) + \
               ("ALS_OUT", "AIR_COMPRESSOR", "EGATE1_MA", "EGATE1_MB", "EGATE2_MA", "EGATE2_MB", "THROTTLESTOP_OUT")
_DTC_INPUTS = (("ACInputIndex", "TransbreakPulse_BtnIndex", "DavisProfiler_RetSgnlIndex", "DavisProfiler_CutSgnlIndex",
                "GearDetect_R_ButtonIndex", "GearDetect_D_ButtonIndex", "VVTI_Exaust_1_SensorIndex", "VVTI_Exaust_2_SensorIndex",
                "VVTI_Intake_1_SensorIndex", "VVTI_Intake_2_SensorIndex", "Blip_SwichIndex", "ETPS1MotorIndex",
                "ETPS2MotorIndex", "Pedal1Index", "Pedal2Index", "StrainGaugeNIndex", "StrainGaugePIndex", "Nitro_ButtonIndex",
                "Nitro2_ButtonIndex", "PitLimit_SwitchIndex", "BoostInputIndex", "ProNitroButtonIndex") +
               tuple("Generic%dIndex" % n for n in range(1, 9)) +
               ("WstgtCtrl_BoostP_InputIndex", "WstgtCtrl2_BoostP_InputIndex") +
               tuple("DiffCtrl_EngPosition_%dIndex" % n for n in range(1, 6)) +
               ("DiffCtrl_SelPosition_1Index", "DiffCtrl_SelPosition_2Index") + _TRACTION_INPUTS +
               ("MechFuel_SwitchIndex", "P2P_SwitchIndex", "WstgtCtrl2_Pressure_InputIndex", "ALS_Switch_Index",
                "CompAir_Press_Index", "EGate_BoostP_InputIndex", "EGate1_Pos_Index", "EGate2_Pos_Index", "EGate1_Temp_Index",
                "EGate2_Temp_Index") + _EXT_IGNITIONS + _THROTTLE_STOP_BUTTONS + ("Lockup_OnBtn_Index", "Lockup_OffBtn_Index"))
_PROMOD_OUTPUTS = _NHRA_OUTPUTS + ("GEARCHANGE_RESET", "GearChange") + tuple("GEARCHANGE_%d" % n for n in range(1, 11)) + \
    ("GEARCHANGE_R",) + tuple("AUTOGBOX_SOLEN_%d" % n for n in range(1, 9)) + \
    ("AUTOGBOX_PRESSURE", "AUTOGBOX_ACCUMULATOR", "TimeBased_Out")
_PROMOD_INPUTS = _NHRA_INPUTS + tuple("AutoGearBox_PWM_%dIndex" % n for n in range(1, 9)) + \
    ("AutoGearBox_PWM_AccIndex", "AutoGearBox_PWM_LnPIndex", "AutoGearBox_GearRatio_FilteredIndex",
     "AutoGearBox_GearRatio_TargetIndex", "AutoGearBox_KissPointDetectedIndex", "AutoGearBox_Out_StateOffIndex")
_VNT_INPUTS = _ADJUST_BUTTONS + _TRACTION_INPUTS
_SPRINT_OUTPUTS = ("TracCtrl_Out", "WheelieStg_1", "WheelieStg_2", "THROTTLESTOP_OUT", "BRACKET")
_SPRINT_INPUTS = (_ADJUST_BUTTONS + _EXT_IGNITIONS + _TRACTION_INPUTS +
                  ("DavisProfiler_RetSgnlIndex", "DavisProfiler_CutSgnlIndex", "MAPIndex", "Bracket_BumpDnBtn_Index",
                   "Bracket_BumpUpBtn_Index", "Bracket_SuperBumpBtn_Index") + _THROTTLE_STOP_BUTTONS)

_NHRA = (100, 103, 104, 105, 106, 107, 108, 109)         # 103: centrifugal; 104: motorcycle; 105, 106: Pro Stock; 107-109: Jr Dragster
_JUNIOR = (107, 108, 109)
_OFF = False


def _forbid(tree, outputs, inputs):
    """Outputs given a function the class does not allow lose it, and so do inputs that measure what it does not allow."""
    for path in _OUTPUTS:
        node = tree.at(path + "/OutputFunction")
        if node.text in outputs:
            tree.put(node, "Nenhum")
    for path in _INPUTS:
        node = tree.at(path + "/MeasureType")
        if node.text in inputs:
            tree.put(node, "Nenhum")


def _settings(tree, pairs):
    for path, value in pairs:
        tree.put("Config/" + path, value)


def _no_gps(tree):
    _settings(tree, (("AuxOutFlags4/GPS_En", _OFF),))
    for side in ("FrontDataSource", "RearDataSource"):
        if tree.text("Config/WheelFlags/" + side) == "GPS":
            tree.put("Config/WheelFlags/" + side, "WhiteWire")


_DRAG_OFF = ("TractionCtrlFlags/Enabled", "AuxOutFlags/LaunchRevLimiter_EN", "AuxOutFlags/CrankShaftTimeBasedRetard_EN",
             "AuxOutFlags/DriveShaftTimeBasedRevLimiter_EN", "AuxOutFlags/DriveShaftTimeBasedRetard_EN",
             "AuxOutFlags2/Wheelie_RetardStage_EN", "AuxOutFlags2/Wheelie_CutStage_EN")
_JUNIOR_TABLES = ("InjTables/Inj_AuxEngTemp_Table", "InjTables/Inj_AuxAirTemp_Table", "IgnTables/Ign_AuxEngTemp_Table",
                  "IgnTables/Ign_AuxAirTemp_Table", "FuncTables/Func_IdleTargetPosition_Table",
                  "FuncTables/Func_IdlePostStartPosition_Table", "FuncTables/Func_IdleTargetRPM_Table",
                  "FuncTables/Func_IdlePostStartRPM_Table", "FuncTables/Func_IdleTargetPosition_ETC_Table",
                  "InjTables/Inj_TpsIdle_Table", "FuncTables/Func_TimeEnrichment_Table", "FuncTables/Func_SpeedEnrichment_Table",
                  "FuncTables/Func_TimeTimingRetard_Table", "FuncTables/Func_SpeedTimingRetard_Table",
                  "FuncTables/Func_CrankShaftTimeRetardValue_Table", "FuncTables/Func_CrankShaftTimeRetardRPM_Table",
                  "FuncTables/Func_DriveShaftTimeRetardValueSup_Table", "FuncTables/Func_DriveShaftTimeRetardValueInf_Table",
                  "FuncTables/Func_DriveShaftTimeRetardRPMSup_Table", "FuncTables/Func_DriveShaftTimeRetardRPMInf_Table")


def _zeroed(tree, path):
    """A table with every cell 0, its rows and columns kept (FT Manager's CleanValues)."""
    table = tree.table(path)
    if any(value != 0.0 for _, inner in table.cells.items() for _, value in inner.items()) or \
            [k for k in table.cells.keys()] != table.rows:
        table.make(table.rows, table.columns, lambda i, j: 0.0)


def _nhra(tree, variation):
    """NHRA classes (variations 100 and 103 to 109): no GPS, traction control, launch rev limiter, time-based retards
    and limits, wheelie stages, boost control, external MAP sensor, launch delay, blip, push-to-pass, anti-lag, air
    compressor, electronic wastegates, external control, dial board (except Jr Dragster) or throttle stop. Centrifugal
    (103): an ignition cut at 11000 rpm and a minimum first-gear time of 0.6 s. Motorcycle, Pro Stock and Jr Dragster
    (104 to 109): no closed-loop lambda. Jr Dragster (107 to 109): fixed timing of 30 degrees, and no idle control,
    temperature corrections, time-based enrichment or retard, cut-off or cylinder trim by time."""
    _no_gps(tree)
    _settings(tree, [(p, _OFF) for p in _DRAG_OFF] + [
        ("WstgtFlags/Enabled", _OFF), ("Wstgt2Flags/Enabled", _OFF), ("AuxOutFlags4/MAP_ExternalSensor_En", _OFF),
        ("AuxOutFlags2/TwoStep_Launch_Delay_EN", _OFF), ("AuxOutFlags4/Blip_En", _OFF), ("AuxOutFlags5/P2P_En", _OFF),
        ("AuxOutFlags5/ALS_En", _OFF), ("AuxOutFlags6/AirCompressor_EN", _OFF), ("EGateCtrl_Flags/Enabled", _OFF),
        ("AuxOutFlags6/ExtCtrl_En", _OFF)])
    if variation != 107:
        _settings(tree, (("AuxOutFlags7/DialBoard_EN", _OFF),))
    _settings(tree, (("AuxOutFlags7/ThrottleStop_EN", _OFF),))
    _forbid(tree, _NHRA_OUTPUTS, _NHRA_INPUTS)
    if variation == 103:
        _settings(tree, (("IgnitionMaxCutLevel", 90.0), ("IgnitionMaxCutRange", 200.0), ("EngineFlags/HardCut_Enabled", True),
                         ("EngineFlags/HardCut_ValueMode", "Unico"), ("EngineFlags/HardCutMode", "Ignition"),
                         ("HardCutRPM", 11000), ("EngineFlags2/HardCut_RPMOption", "Automatic"),
                         ("EngineFlags2/HardCut_CustomIgnMode", "Disable"), ("AuxOutFlags/GearDetection_EN", True),
                         ("AuxOutFlags/GearChangeOutMode", "PorMarcha"), ("AuxOutFlags/GearChangeOutFirstChangeTime_EN", True)))
        if tree.number("Config/ShiftAlertOutFirstGearTime") < 0.6:
            tree.put("Config/ShiftAlertOutFirstGearTime", 0.6)
    if variation in (104, 105, 106) + _JUNIOR:
        _settings(tree, (("AuxOutFlags/LambdaClosedLoop_EN", _OFF),))
    if variation in _JUNIOR:
        _settings(tree, (("IgnMinTiming", 30.0), ("IgnMaxTiming", 30.0), ("EngineFlags/IgnitionMinTiming_Enabled", True),
                         ("EngineFlags/IgnitionMaxTiming_Enabled", True), ("IdleFlags/ActuatorType", "Nenhum"),
                         ("IdleFlags/IdleEnabled", _OFF), ("AuxOutFlags/TimeBasedEnrich_EN", _OFF),
                         ("AuxOutFlags/TimeBasedRetard_EN", _OFF), ("AuxOutFlags/CrankShaftTimeBasedRetard_EN", _OFF),
                         ("AuxOutFlags/DriveShaftTimeBasedRetard_EN", _OFF), ("AuxOutFlags8/BankAInjCylinderTrim_TIME_En", _OFF),
                         ("AuxOutFlags8/BankBInjCylinderTrim_TIME_En", _OFF), ("EngineFlags/CutOff_Enabled", _OFF)))
        for path in _JUNIOR_TABLES:
            _zeroed(tree, path)


def _dtc(tree, variation):
    """DTC (variation 300): batch injection, a double coil without wasted spark, and most functions off: GPS, auxiliary
    lambda, gear-based enrichment and retard, air conditioning, auxiliary pump, nitrous, boost control, MAP output,
    anti-lag, gear controller, rpm-based outputs, pit limiter, traction control, variable cam control, blip,
    push-to-pass, air compressor, generic outputs, time-based enrichment and outputs, progressive nitrous, wheelie
    stages, transbrake pulse, maximum throttle, shift light, mechanical fuel pump, the electronic throttle (a plain TPS
    instead) and electronic wastegates."""
    _no_gps(tree)
    _settings(tree, (("EngineFlags/WastedSpark", "Normal"), ("EngineFlags/Coil", "Double")))
    for bank in "AB":
        if tree.on("Config/EngineFlags/Bank%s_Enabled" % bank):
            tree.put("Config/EngineFlags/Bank%s_Mode" % bank, "Batch")
    _settings(tree, [(p, _OFF) for p in (
        "AuxOutFlags2/AuxLambdaEnabled", "AuxOutFlags/GearBasedEnrich_EN", "AuxOutFlags2/GearChangeEnrich_EN",
        "AuxOutFlags/GearBasedRetard_EN", "AuxOutFlags/GearChangeRetard_EN", "AuxOutFlags3/AC_EN", "AuxOutFlags3/AuxPump_En")] +
        [("AuxOutFlags/NITRO_Mode", "Disabled"), ("AuxOutFlags4/Nitro2_Mode_OLD", "Disabled"), ("AuxOutFlags/BOOST_Mode", "Disabled")] +
        [(p, _OFF) for p in (
            "AuxOutFlags/MapOut_EN", "WstgtFlags/Enabled", "Wstgt2Flags/Enabled", "AuxOutFlags5/ALS_En",
            "AuxOutFlags2/GearController_EN", "AuxOutFlags3/RPMBasedOut_En", "AuxOutFlags3/PitLimit_En",
            "TractionCtrlFlags/Enabled", "AuxOutFlags4/ComVar_En", "AuxOutFlags4/VVTI_En", "AuxOutFlags4/Blip_En",
            "AuxOutFlags5/P2P_En", "AuxOutFlags6/AirCompressor_EN") +
         tuple("GenericOutput_%d/Enabled" % n for n in range(1, 9)) + (
            "AuxOutFlags/TimeBasedEnrich_EN", "ProNitroFlags/Enabled", "AuxOutFlags2/TimeBasedOutput_EN",
            "AuxOutFlags2/Wheelie_RetardStage_EN", "AuxOutFlags2/Wheelie_CutStage_EN", "AuxOutFlags2/TransbreakPulse_En",
            "AuxOutFlags3/MaxThrottlePos_En", "AuxOutFlags/ShiftOutputEN", "AuxOutFlags4/MechFuel_En")])
    if tree.text("Config/ThrottleEtcFlags/TpsType") == "ETPS":
        tree.put("Config/ThrottleEtcFlags/TpsType", "TPS")
    if tree.text("Config/IdleFlags/ActuatorType") == "ETPS":
        tree.put("Config/IdleFlags/ActuatorType", "Nenhum")
    if tree.text("Config/AuxOutFlags/EletroMode_1") == "PWM":
        tree.put("Config/AuxOutFlags/EletroMode_1", "OnOff")
    _settings(tree, [(p, _OFF) for p in ("EGateCtrl_Flags/Enabled", "AuxOutFlags6/ExtCtrl_En",
                                         "AuxOutFlags6/TimeBased_Cil_RetardEN", "AuxOutFlags6/TimeBased_Cil_EnrichEN",
                                         "AuxOutFlags7/DialBoard_EN", "AuxOutFlags7/ThrottleStop_EN")])
    _forbid(tree, _DTC_OUTPUTS, _DTC_INPUTS)


def _sportsman(tree, variation):
    """Sportsman (variations 400 and 401): no GPS, traction control, launch rev limiter, time-based retards and limits,
    wheelie stages or differential control, nor its inputs or Davis profiler's; 401 also no launch delay and no
    bracket racing."""
    _no_gps(tree)
    _settings(tree, [(p, _OFF) for p in _DRAG_OFF])
    if variation == 401:
        _settings(tree, (("AuxOutFlags2/TwoStep_Launch_Delay_EN", _OFF),))
    outputs = ("WheelieStg_1", "WheelieStg_2", "DiffCtrl_Eng_1", "DiffCtrl_Eng_2", "TracCtrl_Out")
    inputs = (tuple("DiffCtrl_EngPosition_%dIndex" % n for n in range(1, 6)) +
              ("DiffCtrl_SelPosition_1Index", "DiffCtrl_SelPosition_2Index") + _TRACTION_INPUTS +
              ("DavisProfiler_RetSgnlIndex", "DavisProfiler_CutSgnlIndex"))
    if variation == 401:
        outputs += ("BRACKET",)
        inputs += ("Bracket_BumpDnBtn_Index", "Bracket_BumpUpBtn_Index", "Bracket_SuperBumpBtn_Index",
                   "Bracket_PreStagingBtn_Index")
    _forbid(tree, outputs, inputs)


def _nmca(tree, variation):
    """NMCA (variations 600 and 601): an ignition rev limit of one value, cutting 100 % over 200 rpm, at 10200 rpm
    (600) or 10700 rpm (601)."""
    _settings(tree, (("EngineFlags/HardCut_Enabled", True), ("EngineFlags/HardCut_ValueMode", "Unico"),
                     ("IgnitionMaxCutLevel", 100.0), ("IgnitionMaxCutRange", 200.0),
                     ("HardCutRPM", 10200 if variation == 600 else 10700)))


def _vnt(tree, variation):
    """VNT (variation 800): a rev limit of at most 7000 rpm, no traction control, no map-changing buttons."""
    if tree.whole("Config/HardCutRPM") > 7000:
        tree.put("Config/HardCutRPM", 7000)
    _settings(tree, (("TractionCtrlFlags/Enabled", _OFF),))
    _forbid(tree, ("TracCtrl_Out",), _VNT_INPUTS)


def _promod(tree, variation):
    """FIA Pro Mod (variation 900): what NHRA forbids, and the shift light, dial board, gear change manager,
    automatic gearbox and time-based outputs; gear detection on."""
    _no_gps(tree)
    _settings(tree, [(p, _OFF) for p in _DRAG_OFF] + [(p, _OFF) for p in (
        "WstgtFlags/Enabled", "Wstgt2Flags/Enabled", "AuxOutFlags4/MAP_ExternalSensor_En", "AuxOutFlags2/TwoStep_Launch_Delay_EN",
        "AuxOutFlags4/Blip_En", "AuxOutFlags5/P2P_En", "AuxOutFlags5/ALS_En", "AuxOutFlags6/AirCompressor_EN",
        "AuxOutFlags/ShiftOutputEN", "EGateCtrl_Flags/Enabled", "AuxOutFlags6/ExtCtrl_En", "AuxOutFlags7/DialBoard_EN",
        "AuxOutFlags7/ThrottleStop_EN")] + [("AuxOutFlags/GearDetection_EN", True)] + [(p, _OFF) for p in (
        "Gearchgmngr_Flags/Enabled", "AutoGearboxFlags/Enabled", "AuxOutFlags2/TimeBasedOutput_EN")])
    _forbid(tree, _PROMOD_OUTPUTS, _PROMOD_INPUTS)


def _sprint(tree, variation):
    """Micro Sprint (variation 1000): no traction control, external control, external MAP sensor, shift light, launch
    delay or jet ski direction control."""
    _settings(tree, [(p, _OFF) for p in ("TractionCtrlFlags/Enabled", "AuxOutFlags6/ExtCtrl_En",
                                         "AuxOutFlags4/MAP_ExternalSensor_En", "AuxOutFlags/ShiftOutputEN",
                                         "AuxOutFlags2/TwoStep_Launch_Delay_EN", "AuxOutFlags7/JetSkiDirCtrl_EN")])
    _forbid(tree, _SPRINT_OUTPUTS, _SPRINT_INPUTS)


# product variation -> (the class's name, what FT Manager switches off for it). Stock Car (700) is named by FT Manager
# but nothing is switched off for it.
_LOCKS = dict([(v, ("NHRA", _nhra)) for v in _NHRA] + [(300, ("DTC", _dtc)), (400, ("Sportsman", _sportsman)),
              (401, ("Sportsman", _sportsman)), (600, ("NMCA", _nmca)), (601, ("NMCA", _nmca)),
              (800, ("VNT", _vnt)), (900, ("FIA Pro Mod", _promod)), (1000, ("Micro Sprint", _sprint))])


def _locks(tree, variation):
    """Adjust.VARIATION_Lock_Funtions: what an ECU of a racing class's product variation may not use is switched off."""
    if variation in _LOCKS:
        name, lock = _LOCKS[variation]
        with tree.step(lambda: tr("what an ECU of the %s class may not use was switched off") % name):
            lock(tree, variation)


# ---- the ECU's own fields, as FT Manager sets them from what the ECU says about itself ---------------------------------

def _status(status):
    if isinstance(status, (bytes, bytearray)):
        from ftflash import model
        parsed = model.StatusInfo.parse(bytes(status))
        if parsed is None:
            raise ValueError(later(lambda: tr("the ECU's answer about itself could not be read")))
        return parsed
    return status


def _from_ecu(tree, status):
    """The tune's fields that say which ECU it is for, from the ECU's answer about itself (as Device.WriteAdjust and
    ReadAdjust set them). The serial number is left as it is: FT Manager writes it encrypted, with a key of its own."""
    for path, value in (("Versao_COMPAT", status.compat), ("Versao_GERAL", status.version), ("Versao_ECU", status.version_ecu),
                        ("Versao_UI", status.version_ui), ("Boot_ECU", status.boot_ecu), ("Boot_UI", status.boot_ui),
                        ("ProductID", status.product_id), ("ProductVar", status.product_var), ("Language", status.language),
                        ("Hard_Ver_ECU", status.hardware_ecu), ("Hard_Ver_UI", status.hardware_ui),
                        ("FW_VERSION_FIRST", status.fw_first), ("FW_VERSION_CONV", status.fw_conv),
                        ("FW_VERSION_BETA", status.fw_beta), ("FW_VERSION_FACTDEF", status.fw_factdef)):
        tree.put(path, int(value))


def before_write(tune, status):
    """(a copy of the tune as FT Manager leaves it before sending it to that ECU, what that changed in words).

    ``status`` is the ECU's answer about itself (a StatusInfo, or its bytes). In FT Manager's order (Device.WriteAdjust):
    the tune's fields are set from the ECU's answer, then its tidying-up (Adjust.FixAllFunctions), then the conversions
    for the ECU's map format (Adjust.ConvOnWriteECU), then what the ECU's racing class may not use is switched off
    (Adjust.VARIATION_Lock_Funtions). NotCovered where a step FT Manager takes is not done here (see covers)."""
    status = _status(status)
    if not covers("before_write", status.compat, status.product_id, status.product_var):
        raise NotCovered(_refusal("before_write", status.compat, status.product_id, status.product_var))
    if _class_of(tune.product_id) != _class_of(status.product_id):
        raise NotCovered(later(lambda: tr("FT Manager would rewrite this tune for another kind of ECU first, which fttune "
                                          "does not do")))
    with mapfile.no_collection():
        tree = _Tree(tune)
        _from_ecu(tree, status)
        tree.changes, tree.said = 0, []         # which ECU it is for is not a change to tell
        _fix_all(tree)
        _for_ecu_before_write(tree, status.compat)
        _locks(tree, status.product_var)
        return tree.tune(), tree.said


# ---- FT Manager's conversions after a read, by the ECU's map format (Adjust.ConvOnReadECU) ------------------------------

def _gearbox_v2_empty(items):
    """Whether the automatic gearbox's settings by gear as format 189 keeps them say nothing: every time and ramp 0,
    every PWM 0 or 100."""
    for item in items:
        number = lambda name: float(_sub(item, name).text)
        if any(number(n) != 0.0 for n in ("ON_Hold_LowLoad", "ON_Hold_HighLoad", "OFF_Hold_LowLoad", "OFF_Hold_HighLoad",
                                          "Rise_Ramp", "Fall_Ramp", "ON_PreCharge_LowLoad", "ON_PreCharge_HighLoad",
                                          "OFF_PreCharge_LowLoad", "OFF_PreCharge_HighLoad")):
            return False
        if any(number(n) not in (0.0, 100.0) for n in ("Up_Hold_ON_PWM", "Up_Final_PWM", "Up_Hold_OFF_PWM", "Dn_Hold_ON_PWM",
                                                        "Dn_Final_PWM", "Dn_Hold_OFF_PWM")):
            return False
    return True


def _gearbox_v1_to_v2(tree):
    """Below format 189 (Adjust.ConvertGearboxV1ToV2): where the gearbox's settings by gear as format 189 keeps them say
    nothing, they are made from those older formats keep (the light-load values; up- and downshift alike; precharge 0
    and its PWM 100), and the adaptive settings get FT Manager's starting values."""
    old, new = tree.items(_GEARBOX_V1)[:13], tree.items(_GEARBOX_V2)[:13]
    if not _gearbox_v2_empty(new):
        return
    for name, value in (("AutoGearBox_V2_Flags", 0), ("AutoGearBox_V2_Adaptive_Threshold", 0.05),
                        ("AutoGearBox_V2_Adaptive_Min_RPM", 500.0), ("AutoGearBox_V2_KissPoint_Debounce", 0.05),
                        ("AutoGearBox_V2_HoldRamp_ON_Rate", 7.0), ("AutoGearBox_V2_HoldRamp_OFF_Rate", 10.0),
                        ("AutoGearBox_V2_DriverLin_Min", 0.0), ("AutoGearBox_V2_DriverLin_Max", 100.0)):
        tree.put("Config/" + name, value)
    for source, target in zip(old, new):
        value = lambda name: _sub(source, name).text.strip()
        for name, given in (("ON_Hold_LowLoad", value("On_Hold_LowLoad")), ("ON_Hold_HighLoad", value("On_Hold_HighLoad")),
                            ("OFF_Hold_LowLoad", value("Off_Hold_LowLoad")), ("OFF_Hold_HighLoad", value("Off_Hold_HighLoad")),
                            ("Rise_Ramp", value("Rise_Ramp_LowLoad")), ("Fall_Ramp", value("Fall_Ramp_LowLoad")),
                            ("ON_PreCharge_LowLoad", 0.0), ("ON_PreCharge_HighLoad", 0.0), ("OFF_PreCharge_LowLoad", 0.0),
                            ("OFF_PreCharge_HighLoad", 0.0), ("Up_Hold_ON_PWM", value("On_Hold_PWM_LowLoad")),
                            ("Up_Final_PWM", value("Final_PWM_LowLoad")), ("Up_Hold_OFF_PWM", value("Off_Hold_PWM_LowLoad")),
                            ("Dn_Hold_ON_PWM", value("On_Hold_PWM_LowLoad")), ("Dn_Final_PWM", value("Final_PWM_LowLoad")),
                            ("Dn_Hold_OFF_PWM", value("Off_Hold_PWM_LowLoad")), ("Up_PreCharge_ON_PWM", 100.0),
                            ("Up_PreCharge_OFF_PWM", 100.0), ("Dn_PreCharge_ON_PWM", 100.0), ("Dn_PreCharge_OFF_PWM", 100.0)):
            tree.put(_sub(target, name), given)


_GEAR_CONFIG_FIELDS = ("On_Hold_LowLoad", "On_Hold_HighLoad", "Rise_Ramp_LowLoad", "Rise_Ramp_HighLoad", "Off_Hold_LowLoad",
                       "Off_Hold_HighLoad", "Fall_Ramp_LowLoad", "Fall_Ramp_HighLoad", "On_Hold_PWM_LowLoad",
                       "On_Hold_PWM_HighLoad", "Final_PWM_LowLoad", "Final_PWM_HighLoad", "Off_Hold_PWM_LowLoad",
                       "Off_Hold_PWM_HighLoad")


def _solenoids(item):
    return [_sub(item, "Solenoid_%d" % k).text.strip() == "true" for k in range(1, 9)]


def _gear_config_from_timers(tree):
    """Below format 184, the gearbox's settings by gear as format 184 keeps them are made again (AutoGearBox_Gear_Config
    _Table.GenerateDefaultValues_II): for each of the 13 gear positions, the first solenoid its map switches on gives
    the ramps and hold times (each the mean of the timer table's 2nd and 3rd throttle values of that solenoid's three
    timers) and the PWM (the PWM table's hold and full values of that solenoid at that position); a position with no
    solenoid on keeps FT Manager's starting values (times 0, PWM 100). With intermediate gears on, from the third
    position on the map is the downshift map's entry for the position or for twice the position less one (taken no
    further than entry 13, as FT Manager does), whichever has the solenoid on."""
    intermediate = tree.on("Config/AuxOutFlags7/AutoGearBox_InterGears_EN")
    down = tree.items("Config/AutoGearboxOut_Interm_Map_Down/Items")
    up = tree.items("Config/AutoGearboxOut_Interm_Map_Up/Items")
    plain = tree.items("Config/AutoGearboxOut_Map_Up/Items")
    timers, pwm = "Config/AutoGearBox_Timers_Table/Tbl", "Config/AutoGearBox_Pwm_Table/Table"
    _made_anew(tree, _GEARBOX_V1, 13, None, "AutoGearBox_Gear_Config_TableItem",
               list(zip(_GEAR_CONFIG_FIELDS, [0.0] * 8 + [100.0] * 6)))
    current = _solenoids(down[0])
    for j, item in enumerate(tree.items(_GEARBOX_V1)):
        if intermediate and j > 1:
            current = [a or b for a, b in zip(_solenoids(down[min(j * 2 - 1, 13)]), _solenoids(down[j]))]
        else:
            current = _solenoids(up[j] if intermediate else plain[j])
        values = [0.0] * 8 + [100.0] * 6
        for k, on in enumerate(current, 1):
            if on:
                first = (k - 1) * 3 + 1
                mean = lambda n: (float(_sub(tree.keyed(timers, n), "TPS_2").text) +
                                  float(_sub(tree.keyed(timers, n), "TPS_3").text)) / 2.0
                rise, fall, hold = mean(first), mean(first + 1), mean(first + 2)
                letter = "ABCDEFGH"[k - 1]
                held = float(_sub(tree.keyed(pwm, j), "PWM_HOLD_Sol" + letter).text)
                full = float(_sub(tree.keyed(pwm, j), "PWM_Sol" + letter).text)
                values = [hold, hold, rise, rise, 0.0, 0.0, fall, fall, held, held, full, full, full, full]
                break
        for name, value in zip(_GEAR_CONFIG_FIELDS, values):
            tree.put(_sub(item, name), value)


def _made_anew(tree, path, count, key, item, fields):
    """One of FT Manager's dictionaries of items made anew: ``count`` entries keyed 0, 1, 2 ... (as ``key``, "int" or
    "double"), each an ``item`` with ``fields`` [(name, value)]; or, without ``key``, a list of such items."""
    holder = tree.at(path)
    made = ET.Element(holder.tag)
    for number in range(count):
        if key:
            entry = ET.SubElement(made, "Item")
            ET.SubElement(ET.SubElement(entry, "Key"), key).text = str(number)
            thing = ET.SubElement(ET.SubElement(entry, "Value"), item)
        else:
            thing = ET.SubElement(made, item)
        for name, value in fields:
            ET.SubElement(thing, name).text = value if isinstance(value, str) else _net(value)
    if ET.tostring(made) != ET.tostring(holder):
        holder.clear()
        holder.extend(list(made))
        tree.changes += 1


_SHIFT_PWM = tuple("PWM_Sol" + letter for letter in "ABCDEFGH") + ("PWM_SolLP", "PWM_SolACC")
_SOLENOIDS = tuple("Solenoid_%d" % k for k in range(1, 9))


_STARTED = {}               # the tables FT Manager starts from, read once (data/tidy.json)


def _started(name):
    """One of the tables FT Manager starts from where a conversion makes a table anew, as FuelTech's own loader made it
    for a generator kept in a private lab, out of this repository (data/tidy.json): its entries, each the fields of one
    in order as (name, text). NotCovered where that data is not on this computer."""
    if not _STARTED:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "tidy.json")
        try:
            with open(path) as fh:
                _STARTED.update(json.load(fh)["tables"])
        except (OSError, ValueError, KeyError):
            raise NotCovered(later(lambda: tr("FT Manager's starting tables are not on this computer (fttune/data/"
                                              "tidy.json is missing), so the tune of an ECU of this map format is not "
                                              "read")))
    return [[tuple(field) for field in entry] for entry in _STARTED[name]]


_PWM_FIELDS = tuple("PWM_HOLD_Sol" + s for s in "ABCDEFGH") + ("PWM_HOLD_SolLP", "PWM_HOLD_SolACC") + \
    tuple("PWM_Sol" + s for s in "ABCDEFGH") + ("PWM_SolLP", "PWM_SolACC")
_BLIP_FIELDS = ("TPS_1", "TPS_2", "TPS_3", "TPS_4", "TIME_1", "TIME_2", "TIME_3", "TIME_4")


def _keyed_anew(tree, path, item, rows):
    """One of FT Manager's dictionaries kept by whole numbers made anew: entry i has the fields of ``rows[i]``."""
    holder = tree.at(path)
    made = ET.Element(holder.tag)
    for number, fields in enumerate(rows):
        entry = ET.SubElement(made, "Item")
        ET.SubElement(ET.SubElement(entry, "Key"), "int").text = str(number)
        thing = ET.SubElement(ET.SubElement(entry, "Value"), item)
        for name, value in fields:
            ET.SubElement(thing, name).text = value if isinstance(value, str) else _net(value)
    if ET.tostring(made) != ET.tostring(holder):
        holder.clear()
        holder.extend(list(made))
        tree.changes += 1


def _gearbox_timers(tree, from_solenoids):
    """The automatic gearbox's timer table as FT Manager starts it (AutoGearBox_Timer_Table.GenerateDefaultValues): 31
    entries of four throttle values, the first 10, 25, 50 and 100 %, the rest 0. ``from_solenoids``
    (GenerateDefaultValues_II): entries 1 to 24 are, for each of the 8 solenoids in turn, its ramp time, its fall time
    and its hold time as formats below 179 keep them, the same at every throttle."""
    rows = [[(name, value) for name, value in zip(("TPS_1", "TPS_2", "TPS_3", "TPS_4"), (10.0, 25.0, 50.0, 100.0))]]
    for number in range(1, 31):
        rows.append([(name, 0.0) for name in ("TPS_1", "TPS_2", "TPS_3", "TPS_4")])
    if from_solenoids:
        for k in range(1, 9):
            for offset, path in enumerate(("Config/AutoGearboxOut_Cfg_Sol_%d/RampTime" % k,
                                           "Config/AutoGearboxOut_Cfg_Time_Sol_%d/FallTime" % k,
                                           "Config/AutoGearboxOut_Cfg_Time_Sol_%d/HoldTime" % k)):
                value = tree.text(path)
                rows[(k - 1) * 3 + 1 + offset] = [(name, value) for name in ("TPS_1", "TPS_2", "TPS_3", "TPS_4")]
    _keyed_anew(tree, "Config/AutoGearBox_Timers_Table/Tbl", "AutoGearBox_Timer_TableItem", rows)


def _blip_tables(tree, opening, time):
    """The blip's throttle tables as FT Manager makes them (Blip_EtcClose/Open_Table.GenerateDefaultValues_II): 9 entries
    each; closing all 0; opening 0, 0, ``opening``, ``opening`` and four times ``time``."""
    _keyed_anew(tree, "Config/Blip_EtcClose_Table/Tbl", "Blip_EtcClose_TableItem", [[(n, 0.0) for n in _BLIP_FIELDS]] * 9)
    values = (0.0, 0.0, opening, opening, time, time, time, time)
    _keyed_anew(tree, "Config/Blip_EtcOpen_Table/Tbl", "Blip_EtcOpen_TableItem", [list(zip(_BLIP_FIELDS, values))] * 9)


def _for_ecu_after_read_old(tree, compat):
    """The steps of Adjust.ConvOnReadECU for formats 172 to 178, in FT Manager's order (lowest first)."""
    if compat < 175:
        # Below 175: the mass air flow sensor's curve and the gearbox's PWM table start from FT Manager's values.
        _keyed_anew(tree, "Config/MAFSetupTable/Table", "MAFSetupItem", _started("air flow curve"))
        _keyed_anew(tree, "Config/AutoGearBox_Pwm_Table/Table", "AutoGearBox_Pwm_TableItem",
                    [list(zip(_PWM_FIELDS, [0.0] * 10 + [100.0] * 10))] * 13)
    if compat < 177:
        # Below 177: the air conditioning follows the electric motor's rpm on an electric vehicle, else the engine's.
        electric = tree.text("Config/AuxOutFlags7/vehicleMode") == "Eletric"
        tree.put("Config/AuxOutFlags7/Ac_RPM_Source", "Eletric" if electric else "Combustion")
    if compat < 179:
        # Below 179: the gearbox's timers start from FT Manager's values (or, with the automatic gearbox on, from its
        # solenoids' times); the launch control's and the blip's inputs are copied to where format 179 keeps them; the
        # blip's throttle tables are made from its opening and timeout (or, where the gear change manager blips on
        # downshifts and the blip is off, the blip is switched on for it and made from the manager's opening and time).
        gearbox = tree.on("Config/AutoGearboxFlags/Enabled")
        _gearbox_timers(tree, False)
        tree.put("Config/AuxOutFlags8/ThreeStepInputMode", tree.text("Config/LaunchControlFlags/ThreeStepInputMode"))
        tree.put("Config/AuxOutFlags8/GCM_BlipEN", tree.text("Config/Gearchgmngr_Flags/Downshift_ETC_En"))
        tree.put("Config/AuxOutFlags8/Blip_InputMode", "gearCut" if tree.on("Config/AuxOutFlags6/BlipInputMode") else "button")
        for path, values in (("Config/Blip_EtcCloseHeader", (0.0, 25.0, 70.0, 100.0)),
                             ("Config/Blip_EtcOpenHeader", (1000.0, 3000.0, 5000.0, 8000.0))):
            nodes = tree.items(path)
            if len(nodes) < 4:
                raise NotCovered(later(lambda: tr("FT Manager's own code stops with an error on this tune (%s has fewer "
                                                  "than 4 values)") % path))
            for node, value in zip(nodes, values):
                tree.put(node, value)
        _blip_tables(tree, tree.number("Config/Blip_ETC_Opening"), tree.number("Config/Blip_Timeout") / 1000.0)
        if tree.on("Config/Gearchgmngr_Flags/Downshift_ETC_En") and not tree.on("Config/AuxOutFlags4/Blip_En"):
            tree.put("Config/AuxOutFlags4/Blip_En", True)
            tree.put("Config/AuxOutFlags8/Blip_InputMode", "GCM")
            _blip_tables(tree, tree.number("Config/Gearchgmngr_DN_ETC_Opening"), tree.number("Config/Gearchgmngr_DN_ETC_Timeout"))
        if gearbox:
            _gearbox_timers(tree, True)


def _for_ecu_after_read(tree, compat):
    """Adjust.ConvOnReadECU for an ECU of map format ``compat``: what the converter read, turned into the tune as FT
    Manager 5.72 keeps it. Done here from format 172 on; below that NotCovered."""
    if compat < 172:
        raise NotCovered(_refusal("after_read", compat))
    _for_ecu_after_read_old(tree, compat)
    if compat < 184:
        # Each starts from FT Manager's starting values: these settings are not kept by formats below 184.
        _gear_config_from_timers(tree)
        for side in ("Dn", "Up"):
            _made_anew(tree, "Config/AutoGearBox_GearShift_Config_%s_Table/Table" % side, 10, "int",
                       "AutoGearBox_GearShift_Config_TableItem", [(name, 0.0) for name in _SHIFT_PWM])
        delay = tree.text("Config/Blip_Act_Delay")
        _made_anew(tree, "Config/Blip_Delay_Table/Tbl", 9, "double", "Blip_Delay_TableItem",
                   (("UpShift_Delay", delay), ("DownShift_Delay", delay)))
        for name in ("AutoGearboxOut_Interm_Map_Up_Full", "AutoGearboxOut_Interm_Map_Dn_Full"):
            _made_anew(tree, "Config/%s/Items" % name, 25, None, "AutoGearboxOutMapItem", [(n, False) for n in _SOLENOIDS])
        if tree.on("Config/AuxOutFlags7/AutoGearBox_InterGears_EN"):
            for name, short in (("AutoGearboxOut_Interm_Map_Dn_Full", "AutoGearboxOut_Interm_Map_Down"),
                                ("AutoGearboxOut_Interm_Map_Up_Full", "AutoGearboxOut_Interm_Map_Up")):
                source = tree.items("Config/%s/Items" % short)
                place = "Config/%s/Items" % name
                _replace(tree, place, 0, source[0])
                _replace(tree, place, 2, source[1])
                for i in range(2, 23):
                    _replace(tree, place, i + 2, source[i])
        else:
            for name, short in (("AutoGearboxOut_Interm_Map_Up_Full", "AutoGearboxOut_Map_Up"),
                                ("AutoGearboxOut_Interm_Map_Dn_Full", "AutoGearboxOut_Map_Down")):
                source = tree.items("Config/%s/Items" % short)
                for i in range(13):
                    _replace(tree, "Config/%s/Items" % name, i * 2, source[i])
    if compat < 189:
        _gearbox_v1_to_v2(tree)


_NOT_SCALED = ("IgnCutIndex", "DigitalChannelIndex") + tuple("DigitalChannel%dIndex" % n for n in range(2, 11)) + \
    ("ExtIgn_FlagsIndex", "ExtIgnB_FlagsIndex", "AdvancedDiagChannelIndex", "StatusEventIndex")


class _Says:
    """What the log decoder asks of a tune (logdecode._Tune), answered from a rule's tree."""

    def __init__(self, tree):
        self.tree = tree

    def text(self, path, default=""):
        node = self.tree.root.find(path)
        return ((node.text or "").strip() if node is not None else "") or default

    def number(self, path, default=0.0):
        try:
            return float(self.text(path, default))
        except ValueError:
            return default


_LOG_SETTINGS = ("ChannelID", "Enable", "Visible", "MinAuto", "MaxAuto", "TimeBased", "ColorR", "ColorG", "ColorB", "Smooth",
                 "Group", "Order", "MaxValue", "MinValue", "FixScale", "DecimalPlaces")


def _log_settings_of(tree, measure, like):
    """FT Manager's settings for showing a channel that has none in the tune (Adjust.CreateDataloggerFTManagerChannelConfig):
    what its own table says of the channel, with the top of the scale from the tune where it takes it from there, and
    not shown where the channel is the idle actuator of an engine with an electronic throttle. They are the ones its
    log dialog gives a channel the tune's list leaves out, which logdecode has. Where FT Manager has no colour of its
    own for a channel it makes one up at random each time; here it is the same one each time. ``like``: an item of
    the tune's list to be laid out as, or None. NotCovered for a channel FT Manager's table is not known of."""
    from . import catalog, layout, logdecode
    number = next((n for n, channel in catalog.channels(catalog.NEWEST).items() if channel.key == measure), None)
    try:
        defaults = logdecode._channel_defaults()
    except ValueError as exc:
        raise NotCovered(str(exc))
    if number is None or (number not in defaults["channels"] and "group" not in defaults["table"].get(number, {})):
        raise NotCovered(later(lambda: tr("FT Manager would make the log settings of channel %s, which fttune does not "
                                          "do") % measure))
    default = logdecode._default(number, defaults)
    says = _Says(tree)
    colour = tuple(default["colour"]) if default["colour"] else logdecode._colour(number)
    shown = default["enable"] and not (number == logdecode.IDLE_ACTUATOR and says.text("Config/IdleFlags/ActuatorType") == "ETPS")
    flag = lambda on: "true" if on else "false"
    real = lambda value: layout.xml_number(float(value), "Double")
    values = {"ChannelID": measure, "Enable": flag(shown), "Visible": flag(default["visible"]),
              "MinAuto": flag(default["min_auto"]), "MaxAuto": flag(default["max_auto"]), "TimeBased": "false",
              "ColorR": str(colour[0]), "ColorG": str(colour[1]), "ColorB": str(colour[2]),
              "Smooth": str(default["smooth"]), "Group": str(default["group"]), "Order": str(default["order"]),
              "MaxValue": real(logdecode._top(number, default["max"], says)), "MinValue": real(default["min"]),
              "FixScale": flag(default["fix_scale"]), "DecimalPlaces": "0"}
    if like is not None and [child.tag for child in like] == list(_LOG_SETTINGS):
        item = copy.deepcopy(like)                      # laid out as its neighbours are
        for child in item:
            child.text = values[child.tag]
        return item
    item = ET.Element("FTManagerChannelConfig")
    for name in _LOG_SETTINGS:
        ET.SubElement(item, name).text = values[name]
    return item


def _log_channels(tree):
    """Adjust.FixDataloggerSettings: each channel the ECU logs has FT Manager's settings for showing it (colour, scale,
    group), and one that has none is given FT Manager's own for that channel (_log_settings_of). Then the settings are
    kept once per channel: those just made first, then the others, each lot with the channels shown first. Mending
    settings that are out of range takes more of FT Manager's tables than fttune has: NotCovered."""
    shown = tree.at("Datalogger/FTManagerChannels")
    settings = list(shown)
    named = {}
    for item in settings:
        named.setdefault(_sub(item, "ChannelID").text.strip(), item)
    made = {}
    for channel in tree.items("Datalogger/Channels"):
        measure = _sub(channel, "ChannelID").text.strip()
        if measure in _NOT_SCALED:
            continue
        item = named.get(measure)
        if item is None:
            if measure not in made:
                made[measure] = _log_settings_of(tree, measure, settings[0] if settings else None)
            continue
        group, smooth = int(_sub(item, "Group").text), int(_sub(item, "Smooth").text)
        if not (0 <= group < 8 and 0 <= smooth <= 9):
            raise NotCovered(later(lambda: tr("FT Manager would mend the log settings of channel %s, which fttune does not "
                                              "do") % measure))
    kept, seen = [], set()
    for item in settings:
        measure = _sub(item, "ChannelID").text.strip()
        if measure not in seen:
            seen.add(measure)
            kept.append(item)
    first = lambda item: _sub(item, "Enable").text.strip() != "true"                 # stable: shown ones first
    kept = sorted(made.values(), key=first) + sorted(kept, key=first)
    if kept != settings:
        for item in settings:
            shown.remove(item)
        shown.extend(kept)
        tree.changes += 1


def after_read(tune, status):
    """A copy of the tune as FT Manager makes it of what its converter read from that ECU.

    ``tune`` is what the converter alone gives for what the ECU holds (layout.decode, or FuelTech's own decode_buffers);
    ``status`` the ECU's answer about itself (a StatusInfo, or its bytes). In FT Manager's order (Device.ReadAdjust):
    the tune's fields are set from the ECU's answer, then the conversions for the ECU's map format (Adjust.ConvOnReadECU),
    then the log channels' settings (Adjust.FixDataloggerSettings). Its last step (Adjust.FixSecurityConfig) does
    something only below format 140. The tune's name and map slot are the caller's to set; its serial number is left
    as it is (FT Manager writes the ECU's, encrypted). NotCovered where a step FT Manager takes is not done here."""
    status = _status(status)
    if not covers("after_read", status.compat, status.product_id, status.product_var):
        raise NotCovered(_refusal("after_read", status.compat, status.product_id, status.product_var))
    with mapfile.no_collection():
        tree = _Tree(tune)
        _from_ecu(tree, status)
        _for_ecu_after_read(tree, status.compat)
        _log_channels(tree)
        return tree.tune()


# ---- a tune file an older FT Manager saved (Adjust.LoadFromXML and SwVersionConverterAdjust) ---------------------------

FILE_VERSION = 137          # the file version FT Manager 5.72 saves
_OLDEST_LOADED = 123        # the oldest file version on_load brings up to date

# What FT Manager's loader replaces in a tune file's text before reading it (Adjust.CorrigeEditedEnums), whatever the
# file's version: names of choices and places that were renamed or merged, in its order. (Where a file still wraps its
# tables in one element, that is undone first: _UNWRAPPED.)
_RENAMED = (
    ("<IdleMap>MAP</IdleMap>", "<TpsIdleMap>Disabled</TpsIdleMap>"), ("<IdleMap>TPS</IdleMap>", "<TpsIdleMap>Enabled</TpsIdleMap>"),
    ("<WheelSensor>Indutivo</WheelSensor>", "<WheelSensor>IndutivoRefInterna</WheelSensor>"),
    ("<ChOffSet>Sum</ChOffSet>", "<ChOffSet>SumAfter</ChOffSet>"),
    ("<SensorType>SondaWide</SensorType>", "<SensorType>SondaWide_110</SensorType>")) + tuple(
    ("<OutputFunction>%s_%d</OutputFunction>" % (kind, n), "<OutputFunction>%s_12</OutputFunction>" % kind)
    for kind in ("Inj_A_Cil", "Inj_B_Cil", "Ign_Cil") for n in range(13, 17)) + (
    ("<DigitalConfig>An_Level_Hi</DigitalConfig>", "<DigitalConfig>An_Level</DigitalConfig>"),
    ("<DigitalConfig>An_Level_Lo</DigitalConfig>", "<DigitalConfig>An_Level_Hi_Lo</DigitalConfig>")) + tuple(
    ("<Saida>Saida_%s</Saida>" % n, "<Saida>Saida_12</Saida>") for n in ("13", "14", "15", "16")) + tuple(
    ("<Saida>Saida_%s</Saida>" % n, "<Saida>Saida_L</Saida>") for n in "MNOP") + (
    ("<WheelType>Nenhum</WheelType>", "<WheelType>Sem_Dente_Faltando</WheelType>"),
    ("<WheelType>Dente_Faltando</WheelType>", "<WheelType>Com_Dente_Faltando</WheelType>"),
    ("<WheelType>Dente_Sobrando</WheelType>", "<WheelType>Com_Dente_Adicional</WheelType>"),
    ("<ThrottleSpeed>Lento</ThrottleSpeed>", "<ThrottleSpeed>Suave</ThrottleSpeed>"),
    ("<PedalType>Normal</PedalType>", "<PedalType>TwoReferences</PedalType>"),
    ("<PedalType>Tps1Tps2</PedalType>", "<PedalType>TwoReferences</PedalType>"),
    ("<GearDetectionMode>Desligado</GearDetectionMode>", "<GearDetectionMode>RPM</GearDetectionMode>"),
    ("<DigitalConfig>Rising_Edge</DigitalConfig>", "<DigitalConfig>Rising</DigitalConfig>"),
    ("<DigitalConfig>Falling_Edge</DigitalConfig>", "<DigitalConfig>Falling</DigitalConfig>"),
    ("<DigitalConfig>RisingPeriod</DigitalConfig>", "<DigitalConfig />"),
    ("<DigitalConfig>FallingPeriod</DigitalConfig>", "<DigitalConfig />"),
    ("<ChannelID>Boost_RetardIndex</ChannelID>", "<ChannelID>Nenhum</ChannelID>"),
    ("<ChannelID>Boost_EnrichIndex</ChannelID>", "<ChannelID>Nenhum</ChannelID>"),
    ("<ChannelID>Engine_Off_Digital_Index</ChannelID>", "<ChannelID>Nenhum</ChannelID>"),
    ("DASH_ITEM_GLOBALDATA_", "DASH_ITEM_"),       # (FT Manager first renames six of these one by one, to the same)
    ("COMPONENT_SIMPLE", "COMPONENT_1x1"), ("COMPONENT_VERTBAR", "COMPONENT_2x1_VERTBAR"),
    ("COMPONENT_HORZBAR", "COMPONENT_1x2_HORZBAR"), ("COMPONENT_MAXMIN", "COMPONENT_2x2"),
    ("COMPONENT_BUTTON", "COMPONENT_2x1_BUTTON"),
    ("FuelLevel_Index", "FuelCalc_FuelLevel_Index"), ("FuelCalc_FuelCalc_FuelLevel_Index", "FuelCalc_FuelLevel_Index"),
    ("<CanOperationMode>", "<CanFlags><CAN_A_Mode>"), ("</CanOperationMode>", "</CAN_A_Mode></CanFlags>"),
    ("<Can_A_OperationMode>", "<CanFlags><CAN_A_Mode>"), ("</Can_A_OperationMode>", "</CAN_A_Mode></CanFlags>"),
    ("<TwoStepInputMode>Automatico</TwoStepInputMode>", "<TwoStepInputMode>Velocidade</TwoStepInputMode>"),
    # an empty row of a table is read as a row with one cell, 0 at 0
    ("<SerializableDictionaryOfDoubleDouble />", "<SerializableDictionaryOfDoubleDouble><Item><Key><double>0</double></Key>"
     "<Value><double>0</double></Value></Item></SerializableDictionaryOfDoubleDouble>"),
    ("<ValveSpeed>Rapida</ValveSpeed>", "<ValveSpeed>InjRapido</ValveSpeed>"),
    ("<SecurityItem>SEC_ITEM_SENSOR_LEFTTURNSGN</SecurityItem>", "<SecurityItem>SEC_ITEM_SENSOR_TURNSIGNALS</SecurityItem>"),
    ("<SecurityItem>SEC_ITEM_SENSOR_RIGHTTURNSGN</SecurityItem>", "<SecurityItem>SEC_ITEM_NENHUM</SecurityItem>"),
    ("<SecurityItem>SEC_ITEM_SENSOR_LOWBEAM</SecurityItem>", "<SecurityItem>SEC_ITEM_SENSOR_BEAMS</SecurityItem>"),
    ("<SecurityItem>SEC_ITEM_SENSOR_HIGHBEAM</SecurityItem>", "<SecurityItem>SEC_ITEM_NENHUM</SecurityItem>"),
    ("<SecurityItem>SEC_ITEM_SENSOR_CAMS</SecurityItem>", "<SecurityItem>SEC_ITEM_NENHUM</SecurityItem>"),
    ("<CanKeyPadChannels>", "<CanKeyPad_8_Channels>"), ("</CanKeyPadChannels>", "</CanKeyPad_8_Channels>")) + tuple(
    ("<ChannelID>DigitalChannel5_Vago_%d</ChannelID>" % n, "<ChannelID>Nenhum</ChannelID>") for n in range(7, 16)) + (
    ("<HardCut_CustomIgnMode>MainIgnMap</HardCut_CustomIgnMode>", "<HardCut_CustomIgnMode>Disable</HardCut_CustomIgnMode>"),) + \
    tuple(("<EV_%s>DesligaMotor</EV_%s>" % (n, n), "<EV_%s>DesligaTorque</EV_%s>" % (n, n)) for n in (
        "InverterOverTemp", "InverterEncoderFault", "InverterUnderVoltage", "InverterOverVoltage", "InverterOverCurrent",
        "InverterGeneralFault", "BMS_PackTooHot", "BMS_ChargeInterlock", "BMS_HighVoltageIsolation", "KeepBreakPressed",
        "InterlockState", "CreepingOverRun", "ChangedMotorDirection")) + (
    ("<ChannelID>vago_02</ChannelID>", "<ChannelID>HydroVacuumIndex</ChannelID>"),) + tuple(
    ("<CAN_A_Mode>CAN_2_%sKB</CAN_A_Mode>" % n, "<CAN_A_Mode>CAN_EV</CAN_A_Mode>") for n in ("125", "250", "500"))


# A file whose tables are all in one element (as very old FT Manager saved them) has them put into its three groups
_UNWRAPPED = (("<Tables>", ""), ("</Tables>", ""), ("<Inj_FastAdjust_A>", "<InjTables> <Inj_FastAdjust_A>"),
              ("</Inj_AuxGeneric_Table>", "</Inj_AuxGeneric_Table> </InjTables>"), ("<Ign_FastAdjust>", "<IgnTables> <Ign_FastAdjust>"),
              ("</Ign_RotaryTimeSplitTps_Table>", "</Ign_RotaryTimeSplitTps_Table> </IgnTables>"),
              ("<Func_TimeBasedRevLimiter_Table>", "<FuncTables> <Func_TimeBasedRevLimiter_Table>"),
              ("</Func_TwoStepSpool_Table>", "</Func_TwoStepSpool_Table> </FuncTables>"))
_FRESH = []                 # FT Manager's fresh tune, made once


def _fresh():
    """The XML of a tune as FT Manager makes a new one: every setting and table at its starting value. Taken from the
    layout data of whichever map format has it: the starting values are the same for every format (only the map
    format's own field differs, and the file's own takes its place)."""
    if not _FRESH:
        from . import layout
        # the starting values do not depend on the map format: any format's layout data has them
        names = os.listdir(layout.DATA) if os.path.isdir(layout.DATA) else []
        found = (re.match(r"layout_(\d+)\.json$", name) for name in names)
        for compat in sorted((int(match.group(1)) for match in found if match), reverse=True):
            try:
                _FRESH.append(layout.fresh(compat)._root)
                break
            except Exception:
                continue
        else:
            raise NotCovered(later(lambda: tr("FT Manager's starting values are not on this computer (no layout data), "
                                              "so an older tune file is not brought up to date")))
    with mapfile.no_collection():
        return copy.deepcopy(_FRESH[0])


def _laid_over(fresh, given):
    """What FT Manager's reader makes of a file's element: it starts from a new object (``fresh``, every property at
    its starting value) and takes each property the file has. A list (of numbers, of items, a table's entries) is
    taken whole from the file; a property the file has and FT Manager does not know is dropped. (Of the properties a
    tune file of FT Manager 5.72 has, only the tune's name and serial number are missing from a fresh tune.)"""
    mine, theirs = list(fresh), list(given)
    tags = lambda nodes: [n.tag for n in nodes]
    listed = (not mine or not theirs or len(set(tags(mine))) < len(mine) or len(set(tags(theirs))) < len(theirs))
    if listed:
        fresh.clear()
        fresh.text = given.text
        fresh.extend(theirs)                        # the file's own parse: its elements are moved, not copied
        return
    places = {n.tag: n for n in mine}
    given_tags = set(tags(theirs))
    for node in mine:
        if node.tag not in given_tags and [n.tag for n in node] == ["Linhas", "Colunas", "Tabela"]:
            for part in node:
                part.clear()                        # a table the file lacks is empty, as its class makes it
    for node in theirs:
        if node.tag in places:
            _laid_over(places[node.tag], node)
        elif fresh.tag == "Adjust" and node.tag in ("Name", "SERIAL"):
            fresh.append(node)                      # the two FT Manager knows that a fresh tune does not have


def _brought_up_to_date(tree, version):
    """Adjust.SwVersionConverterAdjust for a file of ``version`` (123 to 136): the conversions of the file versions after
    it, in FT Manager's order."""
    if version < 124:
        # Below 124: the air conditioning follows the electric motor's rpm on an electric vehicle, else the engine's.
        electric = tree.text("Config/AuxOutFlags7/vehicleMode") == "Eletric"
        tree.put("Config/AuxOutFlags7/Ac_RPM_Source", "Eletric" if electric else "Combustion")
    if version < 130:
        # Below 130: as below map format 179 after a read, except that the blip is switched on for the gear change
        # manager only where that manager is on.
        gearbox = tree.on("Config/AutoGearboxFlags/Enabled")
        _gearbox_timers(tree, False)
        tree.put("Config/AuxOutFlags8/ThreeStepInputMode", tree.text("Config/LaunchControlFlags/ThreeStepInputMode"))
        tree.put("Config/AuxOutFlags8/GCM_BlipEN", tree.text("Config/Gearchgmngr_Flags/Downshift_ETC_En"))
        tree.put("Config/AuxOutFlags8/Blip_InputMode", "gearCut" if tree.on("Config/AuxOutFlags6/BlipInputMode") else "button")
        for path, values in (("Config/Blip_EtcCloseHeader", (0.0, 25.0, 70.0, 100.0)),
                             ("Config/Blip_EtcOpenHeader", (1000.0, 3000.0, 5000.0, 8000.0))):
            nodes = tree.items(path)
            if len(nodes) < 4:
                raise NotCovered(later(lambda: tr("FT Manager's own code stops with an error on this tune (%s has fewer "
                                                  "than 4 values)") % path))
            for node, value in zip(nodes, values):
                tree.put(node, value)
        _blip_tables(tree, tree.number("Config/Blip_ETC_Opening"), tree.number("Config/Blip_Timeout") / 1000.0)
        if (tree.on("Config/Gearchgmngr_Flags/Enabled") and tree.on("Config/Gearchgmngr_Flags/Downshift_ETC_En") and
                not tree.on("Config/AuxOutFlags4/Blip_En")):
            tree.put("Config/AuxOutFlags4/Blip_En", True)
            tree.put("Config/AuxOutFlags8/Blip_InputMode", "GCM")
            _blip_tables(tree, tree.number("Config/Gearchgmngr_DN_ETC_Opening"), tree.number("Config/Gearchgmngr_DN_ETC_Timeout"))
        if gearbox:
            _gearbox_timers(tree, True)
    if version < 132:
        # Below 132: the gearbox's hold corrections start from FT Manager's values (the first entry's throttle points
        # 10, 25, 50 and 100 %, everything else 0).
        rows = [list(zip(("TPS_1", "TPS_2", "TPS_3", "TPS_4", "DownShift"), (10.0, 25.0, 50.0, 100.0, 0.0)))]
        rows += [[(n, 0.0) for n in ("TPS_1", "TPS_2", "TPS_3", "TPS_4", "DownShift")]] * 13
        _keyed_anew(tree, "Config/AutoGearBox_Hold_Corr_Table/Tbl", "AutoGearBox_Hold_Corr_TableItem", rows)
    if version < 133:
        # Below 133: as below map format 184 after a read, with the virtual clutch's and handbrake's PWM tables made
        # anew (one row, 0 at each throttle from 0 to 100 %), and without intermediate gears the old solenoid maps
        # are emptied once they are copied.
        _gear_config_from_timers(tree)
        for side in ("Dn", "Up"):
            _made_anew(tree, "Config/AutoGearBox_GearShift_Config_%s_Table/Table" % side, 10, "int",
                       "AutoGearBox_GearShift_Config_TableItem", [(name, 0.0) for name in _SHIFT_PWM])
        delay = tree.text("Config/Blip_Act_Delay")
        _made_anew(tree, "Config/Blip_Delay_Table/Tbl", 9, "double", "Blip_Delay_TableItem",
                   (("UpShift_Delay", delay), ("DownShift_Delay", delay)))
        for name in ("AutoGearboxOut_Interm_Map_Dn_Full", "AutoGearboxOut_Interm_Map_Up_Full"):
            _made_anew(tree, "Config/%s/Items" % name, 25, None, "AutoGearboxOutMapItem", [(n, False) for n in _SOLENOIDS])
        for name in ("AutoGearBox_Virtual_Clutch_PWM_Table", "AutoGearBox_Virtual_Handbrake_PWM_Table"):
            table = tree.table("FuncTables/" + name)
            if (table.rows, table.columns, [list(i.items()) for _, i in table.cells.items()]) != \
                    ([1.0], _THROTTLE_8, [[(c, 0.0) for c in _THROTTLE_8]]):
                table.make([1.0], _THROTTLE_8, lambda i, j: 0.0)
        if tree.on("Config/AuxOutFlags7/AutoGearBox_InterGears_EN"):
            for name, short in (("AutoGearboxOut_Interm_Map_Dn_Full", "AutoGearboxOut_Interm_Map_Down"),
                                ("AutoGearboxOut_Interm_Map_Up_Full", "AutoGearboxOut_Interm_Map_Up")):
                source, place = tree.items("Config/%s/Items" % short), "Config/%s/Items" % name
                _replace(tree, place, 0, source[0])
                _replace(tree, place, 2, source[1])
                for i in range(2, 23):
                    _replace(tree, place, i + 2, source[i])
        else:
            for name, short in (("AutoGearboxOut_Interm_Map_Up_Full", "AutoGearboxOut_Map_Up"),
                                ("AutoGearboxOut_Interm_Map_Dn_Full", "AutoGearboxOut_Map_Down")):
                source = tree.items("Config/%s/Items" % short)
                for i in range(13):
                    _replace(tree, "Config/%s/Items" % name, i * 2, source[i])
                for item in source[:13]:
                    for k in _SOLENOIDS:
                        tree.put(_sub(item, k), False)
    if version < 136:
        _gearbox_v1_to_v2(tree)
    if version < 135:
        # Below 135: the FT-Spark's spark duration by rpm and MAP is 20 everywhere where the file has none, and its
        # duration settings are the standard ones.
        table = tree.table("IgnTables/Ign_Duration_Rpm_Map_Table")
        if not (table.rows and table.columns and len(table.cells)):
            table.make(_RPM_8, _MAP_8, lambda i, j: 20.0)
        tree.put("Config/EngineFlags/FTSparkDurationMode", "Padrao")
        tree.put("Config/EngineFlags/FTSpark_HighLoadDuration", "Curta")
        tree.put("Config/EngineFlags2/FTSpark_LowLoadDuration", "Curta")


_THROTTLE_8 = [0.0, 15.0, 30.0, 45.0, 60.0, 75.0, 90.0, 100.0]
_RPM_8 = [1000.0, 3000.0, 5000.0, 7000.0, 9000.0, 11000.0, 13000.0, 15000.0]
_MAP_8 = [-1.0, -0.7, -0.3, 0.0, 1.0, 2.0, 3.5, 6.0]


def on_load(tune):
    """A copy of a tune file as FT Manager 5.72's loader leaves it (Adjust.LoadFromXML): names it reads otherwise are
    replaced (see _RENAMED); a file older than the current version is read over a tune at FT Manager's starting values
    (what it lacks gets those) and gets the conversions of the file versions after it; the nitrous stages' injector
    banks are made six (all on bank A below version 137). Done here for file versions 123 to 137; an older file
    NotCovered (see covers). The copy says it is of the current file version."""
    version = int(tune.fields.get("AdjustVersion") or 0)
    if not covers("on_load", tune.compat, tune.product_id, file_version=version):
        raise NotCovered(_refusal("on_load", tune.compat, tune.product_id, file_version=version))
    unreadable = _unreadable_choices(tune)
    if unreadable:
        raise NotCovered(later(lambda told=(", ".join("%s (%s)" % found for found in unreadable[:4]),):
                               tr("FT Manager's own loader cannot read this tune file: it empties a digital input set to "
                                  "RisingPeriod or FallingPeriod and then stops on it (%s)") % told))
    with mapfile.no_collection():
        # The names are replaced in the file's text. Where every one of them the tune holds is a whole element, as a
        # rule, they are replaced in a copy of the tree instead, element by element (_by_element): the same tree, in
        # a tenth of the time. Where they leave the text as it is, the tree is copied rather than read again.
        root = copy.deepcopy(tune._root)
        found = _by_element(root)
        if found is not None:
            renames = _rename_elements(found)
        else:
            text = ET.tostring(tune._root, encoding="unicode")
            renamed = _renamed(text)
            renames = renamed != text
            root = copy.deepcopy(tune._root) if not renames else ET.fromstring(renamed)
        as_it_was = not renames and version == FILE_VERSION     # so far, on_load has changed nothing
        if version < FILE_VERSION:
            fresh = _fresh()
            _laid_over(fresh, root)
            root = fresh
        tree = _Tree(tune, root)
        if version < FILE_VERSION:
            _brought_up_to_date(tree, version)
        flags = tree.at("Config/ProNitroFlags")
        banks = flags.find("StageInjBank")
        as_it_was = as_it_was and banks is not None and len(banks) >= 6
        if banks is None:
            banks = ET.Element("StageInjBank")
            mode = flags.find("OutputMode")
            flags.insert(list(flags).index(mode) + 1 if mode is not None else len(flags), banks)
        while len(banks) < 6:
            ET.SubElement(banks, "ProNitroStageInjBankEnum").text = "BankA"
        if version < 137:
            for node in banks[:6]:
                tree.put(node, "BankA")
        tree.put("AdjustVersion", FILE_VERSION)
        loaded = tree.tune()
    loaded.as_loaded = True
    loaded.left_as_it_was = as_it_was and tree.changes == 0    # leaves_as_is
    return loaded


_UNREADABLE = ("RisingPeriod", "FallingPeriod")      # DigitalConfig values the loader replaces by an empty one, and fails on


def _unreadable_choices(tune):
    """[(place, value)] of every DigitalConfig the tune sets to a choice FT Manager's loader cannot read (_UNREADABLE)."""
    if not any((node.text or "").strip() in _UNREADABLE for node in tune._root.iter("DigitalConfig")):
        return []                               # as a rule: looked for in one go, the places are only made for a refusal
    found, stack = [], [(child, child.tag) for child in tune._root]
    while stack:
        node, place = stack.pop()
        if len(node):
            stack.extend((child, place + "/" + child.tag) for child in node)
        elif node.tag == "DigitalConfig" and (node.text or "").strip() in _UNREADABLE:
            found.append((place, node.text.strip()))
    return sorted(found)


def _renamed(text):
    """A tune file's text with the names FT Manager's loader reads otherwise replaced (_UNWRAPPED, _RENAMED); the
    text itself where it has none of them (looked for in one go before anything is replaced)."""
    if "<Tables>" not in text and not any(old in text for old, _ in _RENAMED):
        return text
    if "<Tables>" in text:
        for old, new in _UNWRAPPED:
            text = text.replace(old, new)
    for old, new in _RENAMED:
        text = text.replace(old, new)
    return text


def leaves_as_is(tune):
    """Whether on_load would give this tune back as it is, refusing nothing (an ECU's tune as tidy.after_read leaves
    it, as a rule): such a tune can be marked as loaded (MapFile.as_loaded)."""
    if tune.as_loaded:
        return True
    try:
        return on_load(tune).left_as_it_was
    except (NotCovered, ValueError):
        return False


# The names the loader replaces that are a whole element, "<Tag>Value</Tag>" (to "<Tag>Value</Tag>" or "<Tag />"):
# {index in _RENAMED: (tag, value, new tag, new value or None)}. One of them is replaced element by element only where
# what it becomes holds none of the names replaced after it that are not whole elements.
_ELEMENT = re.compile(r"<([A-Za-z_][A-Za-z0-9_.-]*)>([^<>&\s][^<>&]*)</\1>")
_EMPTY = re.compile(r"<([A-Za-z_][A-Za-z0-9_.-]*) />")


def _element_renames():
    whole = {}
    for at, (old, new) in enumerate(_RENAMED):
        was, now, empty = _ELEMENT.fullmatch(old), _ELEMENT.fullmatch(new), _EMPTY.fullmatch(new)
        if was and was.group(2) == was.group(2).strip() and (now or empty):
            whole[at] = (was.group(1), was.group(2)) + ((now.group(1), now.group(2)) if now else (empty.group(1), None))
    dropped = True
    while dropped:                  # what one becomes may hold a name that is then no whole element either
        dropped = [at for at in whole if any(old in _RENAMED[at][1] for later, (old, _) in enumerate(_RENAMED)
                                             if later > at and later not in whole)]
        for at in dropped:
            del whole[at]
    return whole


_WHOLE = _element_renames()
_WHOLE_TAGS = {tag for tag, _, _, _ in _WHOLE.values()} | {tag for _, _, tag, _ in _WHOLE.values()}
_SHORT = {_EMPTY.fullmatch(old).group(1) for old, _ in _RENAMED if _EMPTY.fullmatch(old)}     # "<Tag />" replaced


def _could_occur(old, tags, empty, chars):
    """Whether a name the loader replaces that is no whole element could be in the text of a tree: its tags (a set),
    the tags of _SHORT it has an empty element of, its texts (``chars``: every text and tail, apart). Said yes where in
    doubt."""
    short = _EMPTY.fullmatch(old)
    if short:                                       # "<Tag />": an element of that name with nothing in it
        return short.group(1) in empty
    tag = re.fullmatch(r"</?([A-Za-z_][A-Za-z0-9_.-]*)>", old)
    if tag:                                         # "<Tag>", "</Tag>": an element of that name
        return tag.group(1) in tags
    element = _ELEMENT.fullmatch(old)
    if element:
        return element.group(1) in tags and element.group(2) in chars
    if re.fullmatch(r"[A-Za-z0-9_]+", old):        # a word: in a text, or in the name of an element
        return old in chars or any(old in name for name in tags)
    return True


def _by_element(root):
    """{tag: [its elements]} of the tags of _WHOLE, where every name the loader replaces that the tree could hold is a
    whole element (see _WHOLE), so that replacing them element by element is replacing them in the text; else None.
    (A tree with attributes or comments is left to the text.)"""
    tags, empty, found = set(), set(), {}
    for node in root.iter():
        tag = node.tag
        if tag.__class__ is not str or node.keys():         # a comment, or attributes: left to the text
            return None
        tags.add(tag)
        if tag in _WHOLE_TAGS:
            found.setdefault(tag, []).append(node)
        if tag in _SHORT and not node.text and not len(node):
            empty.add(tag)
    chars = "\x00".join(root.itertext())
    if "Tables" in tags:
        return None
    for at, (old, _) in enumerate(_RENAMED):
        if at not in _WHOLE and _could_occur(old, tags, empty, chars):
            return None
    return found


def _rename_elements(found):
    """The names of _WHOLE replaced in a tree (``found``: _by_element of it), in the loader's order, element by element;
    how many were (an element whose text is the old value exactly, with nothing inside it, as "<Tag>Value</Tag>" is in
    the text)."""
    count = 0
    for at in sorted(_WHOLE):
        tag, value, new_tag, new_value = _WHOLE[at]
        hit = [node for node in found.get(tag, ()) if node.tag == tag and node.text == value and len(node) == 0]
        for node in hit:
            node.tag, node.text = new_tag, new_value
            found.setdefault(new_tag, []).append(node)
        count += len(hit)
    return count


def keeps_loaded(path, text):
    """Whether a tune that on_load leaves as it is still is one after the setting at ``path`` was given ``text``:
    the setting is not the file's version, and none of the names the loader replaces is in it, as the file writes it.
    (Where this says no, the tune is simply loaded again.)"""
    if "AdjustVersion" in path:
        return False
    tag = path.split("/")[-1].split("[")[0]
    written = "<%s>%s</%s>" % (tag, escape(text), tag) if text else "<%s />" % tag
    return "<Tables>" not in written and not any(old in written for old, _ in _RENAMED)


# ---- what is done here ------------------------------------------------------------------------------------------------

_FORMATS = (126, 189)       # the map formats FT Manager 5.72 has converters for


def covers(what, compat, product_id=None, product_var=None, file_version=None):
    """Whether every step FT Manager takes there is done here: "before_write" or "after_read" for an ECU of map
    format ``compat`` (and of that product and product variation), "on_load" for a tune file of ``file_version``.

    Even where this says yes, a step can depend on the tune itself: the function then raises NotCovered for that tune
    (a tune for another kind of ECU than the one it is sent to; log channels without FT Manager's settings for them)."""
    return _refusal(what, compat, product_id, product_var, file_version) is None


def _refusal(what, compat, product_id=None, product_var=None, file_version=None):
    """Why ``covers`` says no, or None."""
    if what == "on_load":
        if file_version is None or not _OLDEST_LOADED <= file_version <= FILE_VERSION:
            return later(lambda: tr("tune files saved by an older FT Manager (file version %s) are not brought up to date "
                                    "by fttune") % file_version)
        return None
    if what not in ("before_write", "after_read"):
        return later(lambda: tr("there is no step called %s") % what)
    if compat is None or not _FORMATS[0] <= compat <= _FORMATS[1]:
        return later(lambda: tr("FT Manager 5.72 has no converter for map format %s") % compat)
    if what == "after_read" and compat < 172:
        return later(lambda: tr("what FT Manager makes of a tune read from an ECU of map format %d is not done by fttune") % compat)
    return None
