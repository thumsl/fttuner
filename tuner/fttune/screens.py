"""FT Manager's own screens, menu and rules, applied to the tune on show.

data/screens.json (made out of FT Manager itself by a generator kept in a private lab, out of this repository)
holds FT Manager's menu, the screen each entry opens with its blocks and fields, which setting each field shows,
FT Manager's rules for when a field can be used and when an entry is shown at all, and what the rows, columns and
cells of each table are. Here those rules are worked out for one tune:

  - what is listed, under headings of our own (FT Manager's "Other Functions" holds fifty things);
  - which entries, pages and tables are in use: an entry FT Manager would not show for this tune is
    "off". It switches a feature's pages on from its "Map options" screen, and so does the page here;
  - a page: its blocks and fields with their values, units and choices, and which of them can be used.

A rule that cannot be worked out (it reads something not known here) decides nothing: what it would
have hidden or disabled stays as it was.

The rules are worked out on FT Manager's English texts. A View speaks one language, the one of the request it
was made in (i18n): its list and pages say FT Manager's words and ours in it, changed last.
"""
import re
import json
import os

from . import catalog
from .i18n import tr

# ---- the headings of the list, and which of FT Manager's entries go under each ------------------------
# The headings and the sorting are ours. An entry not named here goes where its FT Manager menu goes.

HEADINGS = ["Main", "Fuel", "Ignition", "Idle", "Engine", "Boost", "Limits and alerts", "Cooling and pumps",
            "Camshaft", "Transmission", "Traction and launch", "Nitrous and water-methanol", "Outputs",
            "Sensors and inputs", "Display and logging", "Electric drive"]
BY_MENU = {"nodeInj": "Fuel", "nodeIgn": "Ignition", "nodeConfig": "Engine", "nodeSensors": "Sensors and inputs",
           "nodeInterface": "Display and logging", "nodeAlertas": "Limits and alerts", "nodeEletrification": "Electric drive",
           "nodeLaunchOptions": "Traction and launch", "nodeFunc": "Outputs"}
PLACED = {
    # the main tables, and the page that switches each feature on or off: what is off is not listed, so the way to
    # switch it on is the first place to look
    "Main": ["nodeInjMapTableA", "nodeInjMapTableB", "nodeInjTpsTableA", "nodeInjTpsTableB", "nodeInjMainMapLegacy",
             "nodeIgnMainMapTable", "nodeIgnMainTpsTable", "nodeIgnMainRpmLegacy", "nodeConfigMapOptions"],
    "Idle": ["nodeFuncIdle", "nodeConfigIdleActuator", "nodeInjTpsIdle"],
    "Fuel": ["nodeFuncFlexFuel"],
    "Boost": ["nodeFuncWastegateBoostControl", "nodeFuncWastegateBoostControl2", "nodeFuncEGateControl", "nodeFuncMapOut1",
              "nodeFuncMapOut2", "nodeFuncElecBlowOffCtrl", "nodeFuncALS", "nodeFuncAirCompressor"],
    "Limits and alerts": ["nodeFuncHardCut", "nodeFuncCutoff", "nodeFuncShiftLight", "nodeFuncPitLimit"],
    "Cooling and pumps": ["nodeFuncEletro_1", "nodeFuncEletro_2", "nodeFuncWaterPump_1", "nodeFuncAcOut", "nodeFuncFuelPump",
                          "nodeFuncAuxPump", "nodeFuncMainRelayCtrl", "nodeFuncStarterButton", "nodeFuncServoBrake",
                          "nodeFuncSignalization"],
    "Camshaft": ["nodeFuncVVTI", "nodeFuncVtec"],
    "Transmission": ["nodeFuncAutoGearbox", "nodeFuncLockup", "nodeFuncGearChangeAdvanced", "nodeFuncGearController",
                     "nodeFuncBlip", "nodeFuncExternalTCU"],
    "Traction and launch": ["nodeFuncTractionControl", "nodeFuncP2P"],
    "Nitrous and water-methanol": ["nodeFuncNitroConfig", "nodeFuncNitro2Config", "nodeFuncWMICtrl", "nodeLaunchOptionsProNitro"],
    "Display and logging": ["nodeFuncDatalogger", "nodeFuncAdjustChanger"],
}
# ---- pages that hold more than one thing ---------------------------------------------------------------------
# Ours, not FT Manager's, which opens every table on a screen of its own. A feature's settings and its tables are
# one page. Small features that are set up or tuned together are one page, in the order below, each part with FT
# Manager's own blocks under its own name. A page is kept short: what would make it too long keeps its own entry.
SMALL_TABLE = 100           # cells: a table up to this size is drawn on its page; a larger one keeps its own entry,
                            # unless it is the page's only table
MOST_TABLES = 6             # tables in use drawn on one page, at most; a feature with more keeps them as entries
MOST_FIELDS = 40            # fields of the parts in use of a page put together, at most; more, and they part again
TOGETHER = {
    "Fuel": [("Starting", ["nodeInjFirstPulse", "nodeInjEngineStart", "nodeInjEnrichPostStart"]),
             ("Temperature compensation", ["nodeInjEngineTemp", "nodeInjAirTemp"]),
             ("Battery voltage compensation", ["nodeInjDeadTimeA", "nodeInjDeadTimeB"]),
             ("RPM, MAP and TPS compensation", ["nodeInjAuxRpmLegacy", "nodeInjAuxMap", "nodeInjAuxTps"]),
             ("Individual cylinder trim", ["nodeInjCylinderTrimRpm", "nodeInjCylinderTrimMap"]),
             ("Gear compensation", ["nodeInjGearEnrichTable", "nodeInjGearChangeEnrichConfig"])],
    "Ignition": [("Overall trim and limits", ["nodeIgnOverAllTrim", "nodeIgnMinMaxLimits"]),
                 ("MAP and TPS compensation", ["nodeIgnAuxMapLegacy", "nodeIgnAuxTpsLegacy", "nodeIgnAuxMap", "nodeIgnAuxTps"]),
                 ("Temperature compensation", ["nodeIgnAuxEngineTemp", "nodeIgnAuxAirTemp"]),
                 ("Rotary timing split", ["nodeIgnRotaryTimeSplitMap", "nodeIgnRotaryTimeSplitTps"]),
                 ("Gear compensation", ["nodeIgnGearRetardTable", "nodeIgnGearChangeRetardConfig"])],
    "Idle": [("Idle speed control", ["nodeFuncIdle", "nodeInjTpsIdle"])],
    "Engine": [("RPM and cam sync signals", ["nodeConfigRpmSignal", "nodeConfigCamSyncSignal"]),
               ("Ignition coil dwell", ["nodeConfigDwellConfig", "nodeConfigDwell"])],
    "Boost": [("Boost activated outputs", ["nodeFuncMapOut1", "nodeFuncMapOut2"])],
    "Cooling and pumps": [("Fans and pumps", ["nodeFuncEletro_1", "nodeFuncEletro_2", "nodeFuncWaterPump_1", "nodeFuncAcOut",
                                              "nodeFuncFuelPump", "nodeFuncAuxPump"]),
                          ("Starter, relay and lights", ["nodeFuncStarterButton", "nodeFuncMainRelayCtrl", "nodeFuncSignalization",
                                                         "nodeFuncServoBrake"])],
    "Transmission": [("Gear change", ["nodeFuncGearController", "nodeFuncBlip"])],
    "Traction and launch": [("Launch", ["nodeLaunchOptionsTwoStep", "nodeLaunchOptionsTwoStepSpool", "nodeLaunchOptionsThreeStep",
                                        "nodeLaunchOptionsBurnout"]),
                            ("Time based cylinder trim", ["nodeIgnCylinderTrimTime", "nodeInjCylinderTrimTime"])],
    "Sensors and inputs": [("Wheel speed", ["nodeSensorsInTractionType", "nodeSensorsInSpeedFront", "nodeSensorsInSpeedRear"]),
                           ("Shaft and turbo speed", ["nodeSensorsInDriveShaft", "nodeSensorsInInputShaft", "nodeSensorsInIntermedInputShaft",
                                                      "nodeSensorsFlyWheelRpm", "nodeSensorsBoostRPM"]),
                           ("Gear detection and shifters", ["nodeSensorsInGearDetect", "nodeSensorsInShifterPosition", "nodeSensorsInPaddleShift"]),
                           ("Fuel flow and consumption", ["nodeSensorsInFuelFlow", "nodeSensorsFuelTankCapacity"])],
    "Display and logging": [("Dash, lights and sounds", ["nodeInterfaceDashBoard600", "nodeInterfaceStartupDash", "nodeInterfaceLighting",
                                                         "nodeInterfaceLeds", "nodeInterfaceSounds"])],
}
OURS = "our:"               # the key of a page put together here begins so; FT Manager's keys begin "node"
LEFT_OUT = ("nodeDiagnostic", "nodeConfigWiringDiagram")    # FT Manager's own panels and pictures: nothing of a tune
MAP_OPTIONS = "nodeConfigMapOptions"                        # FT Manager's screen with one switch for each feature
VALUES = ("check", "radio", "number", "choice", "text")
# the variants of the product each of FuelTech's "is it this locked model" asks for, where that is one plain list
_VARIANTS = {"Is_DTC_Model": ("300",), "Is_SPORTSMAN_Model": ("400", "401"), "Is_NMCA_Model": ("600", "601"),
             "Is_StockCar_Model": ("700",), "Is_VNT_Model": ("800",), "Is_FIA_PROMOD_Model": ("900",),
             "Is_MicroSprint_Model": ("1000",), "Is_NHRA_CENT_Model": ("103",), "Is_NHRA_MOTORCYCLE_Model": ("104",),
             "Is_NHRA_MM_PROSTOCK_Model": ("105",), "Is_PDRA_MM_PROSTOCK_Model": ("106",),
             "Is_NHRA_JR_DRAGSTER_Model": ("107",), "Is_IHRA_JR_DRAGSTER_Model": ("108",), "Is_PDRA_JR_DRAGSTER_Model": ("109",)}
_files = {}


_NUMBERED = re.compile(r"^(.*?)(\d+)(\D*)$")


def _in_number_order(things):
    """Fields that are numbered alike and follow each other ("O2 cyl #1", "O2 cyl #7", "O2 cyl #2": FT Manager has
    them in two columns, and they were read across) in the order of their numbers."""
    out, run, alike = [], [], None

    def close():
        out.extend(sorted(run, key=lambda pair: pair[0]) if len(run) > 2 else run)
        del run[:]

    for thing in things:
        found = _NUMBERED.match(thing.get("label") or "") if "rows" not in thing else None
        if found is None or (found.group(1), found.group(3)) != alike:
            close()
            alike = (found.group(1), found.group(3)) if found else None
        if found is None:
            out.append((0, thing))
        else:
            run.append((int(found.group(2)), thing))
    close()
    return [thing for _, thing in out]


def data():
    """What was read out of FT Manager into data/screens.json; None if that file is not on this computer."""
    if "screens" not in _files:
        path = os.path.join(catalog.DATA, "screens.json")
        found = None
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                found = json.load(fh)
            found["parent"] = {}
            found["top"] = {}
            found["children"] = {}

            def walk(entries, parent, top):
                for name, children in entries:
                    found["parent"][name] = parent
                    found["top"][name] = top or name
                    found["children"].setdefault(parent, []).append(name)
                    walk(children, name, top or name)

            walk(found["menu"], None, None)
            found["names"][MAP_OPTIONS] = "Features (Map options)"      # FT Manager's name says little of what it is for
            for screen in found["screens"].values():        # Windows writes an "&" that is to be shown as "&&"
                for control in screen["controls"]:
                    if "&&" in (control.get("text") or ""):
                        control["text"] = control["text"].replace("&&", "&")
            found["heading"] = {name: heading for heading, names in PLACED.items() for name in names}
            # Which table an entry shows. FT Manager's own function for it (data/table_names.json) says it
            # exactly; for the entries that function does not know, the first table the main window reads for them.
            places_of = {number: entry["path"] for number, entry in catalog._load("tables.json")["tables"].items()}
            shows = {}
            for number, named in catalog._load("table_names.json")["tables"].items():
                if number in places_of:
                    for entry in named["screens"]:
                        if entry in found["parent"]:        # (FT Manager has entries it puts nowhere in its menu)
                            shows.setdefault(entry, []).append(places_of[number])
            for entry, table in found["tables"].items():
                if entry not in shows and table.get("of") and entry in found["parent"]:
                    shows[entry] = table["of"][:1]
            found["shown_by"] = {}
            for entry, places in shows.items():
                for where in places:
                    found["shown_by"].setdefault(where, []).append(entry)
            # a table with no entry of its own, shown in a grid on some entry's screen, goes with that entry
            found["in_a_grid"] = set()
            for entry in found["parent"]:
                for table in (found["screens"].get(found["opens"].get(entry)) or {}).get("tables", []):
                    if table["s"] not in found["shown_by"]:
                        found["shown_by"][table["s"]] = [entry]
                        found["in_a_grid"].add(table["s"])
                        shows.setdefault(entry, []).append(table["s"])
            found["shows"] = shows
            found["settings_of"] = {}           # screen -> the settings its fields show, those of the screens set into it too

            def settings_of(key, seen=()):
                if key not in found["settings_of"]:
                    paths = []
                    for control in (found["screens"].get(key) or {"controls": []})["controls"]:
                        paths += [bound["s"] for bound in control.get("bind", [])]
                        if control["k"] == "screen" and control.get("screen") and control["screen"] not in seen:
                            paths += settings_of(control["screen"], seen + (key,))
                    found["settings_of"][key] = list(dict.fromkeys(paths))
                return found["settings_of"][key]

            for key in found["screens"]:
                settings_of(key)
        _files["screens"] = found
    return _files["screens"]


def _spelled(unit):
    unit = catalog._UNIT_SPELLINGS.get(unit, unit) if isinstance(unit, str) else ""
    return {"tmr": "", "cyl": "", "rot": ""}.get(unit, unit)


def table_facts(path):
    """What FT Manager says of a table, by the table's place in a tune file: {"name", "rows", "columns", "cells":
    {"name", "unit", "kind": its number for that kind of axis}, "turned": FT Manager shows it with rows and columns
    changed over}; {} if it says nothing."""
    found = data()
    if found is None:
        return {}
    facts = {}
    for entry in found["shown_by"].get(path, []):
        table = found["tables"].get(entry, {})
        facts.setdefault("entries", []).append(entry)
        alone = path not in found["in_a_grid"] or len((found["screens"].get(found["opens"].get(entry)) or {}).get("tables", [])) == 1
        if "name" not in facts and found["names"].get(entry) and alone:     # one of several grids of a screen is not called after it
            facts["name"] = found["names"][entry]
        for ours, theirs in (("rows", "row"), ("columns", "col"), ("cells", "val")):
            kind = found["axes"][theirs].get(str(table.get(theirs)))
            if kind and ours not in facts:
                facts[ours] = {"name": kind.get("name") or "", "unit": _spelled(kind.get("unit")),
                               "format": kind.get("format"), "min": kind.get("min"), "max": kind.get("max"),
                               "kind": table.get(theirs)}       # FT Manager's own number for this kind of axis
        if table.get("inv"):
            facts["turned"] = True
    return facts


class View:
    """One tune, seen the way FT Manager would show it."""

    def __init__(self, tune, compat, show_off=False):
        self.tune, self.compat, self.show_off = tune, compat, show_off
        self.found = data()
        self._settings, self._shown = {}, {}
        self._menus, self._together = {}, {}           # the list worked out, and the pages put together in it
        self.kinds = catalog.tables(compat) if compat is not None else {}
        self.by_path = {kind.path: kind for kind in self.kinds.values()}
        # A table FT Manager shows through no entry and no grid read here goes with the first entry of its menu that
        # belongs to the same item of a tune (the cold start pulse with "Cold start auxiliary").
        self.homeless, self.home = {}, {}
        if self.found is not None:
            first = {}
            for entry in self.found["parent"]:
                first.setdefault(self.found["items"].get(entry), entry)
            for kind in self.kinds.values():
                if kind.path not in self.found["shown_by"] and kind.bundle in first:
                    self.homeless.setdefault(first[kind.bundle], []).append(kind)
            self.home = {kind.path: entry for entry, kinds in self.homeless.items() for kind in kinds}

    # ---- working a rule out --------------------------------------------------------------------------

    def raw(self, path):
        """A setting as the tune writes it; None if the tune has none such."""
        if self.tune is None:
            return None
        if path not in self._settings:
            if "[" not in path:
                self._settings[path] = self.tune.setting(path)
            else:                               # one of a list of things, by its number: walked step by step
                node = self.tune._root
                for step in path.split("/"):
                    if node is None:
                        break
                    if step.startswith("["):
                        number = int(step[1:-1])
                        node = node[number] if number < len(node) else None
                    else:
                        node = next((child for child in node if child.tag == step), None)
                self._settings[path] = (node.text or "").strip() if node is not None and len(node) == 0 else None
        return self._settings[path]

    def _product_class(self):
        product = self.tune.product_id if self.tune is not None else 0
        return next((kind for low, high, kind in ((400, 500, 450), (500, 550, 500), (550, 600, 550), (600, 700, 600))
                     if low <= product < high), 0)

    def value(self, path, kind=None):
        """A setting as a number a rule can compare: yes and no as 1 and 0, a named choice as its number."""
        if self.tune is None:
            return None
        if path == "FT_CLASS":
            return self._product_class()
        if path in ("IsLiteModel", "SubProductID"):
            rest = self.tune.product_id - self._product_class()
            return int(rest > 0) if path == "IsLiteModel" else rest
        raw = self.raw(path)
        if raw is None:
            return None
        if raw in ("true", "false"):
            return int(raw == "true")
        names = self.found["choices"].get(kind) if kind else None
        if names is not None:
            return names.get(raw)
        try:
            return float(raw)
        except ValueError:
            return raw

    def fact(self, name):
        """What FuelTech's own code works out about a tune, for the few such things the rules ask."""
        modes = [self.raw("CanConfig/CanFlags/CAN_A_Mode"), self.raw("CanConfig/CanFlags/CAN_B_Mode")]
        if name == "IsCan20":
            return int(modes[0] == "CAN_2" or (self._product_class() in (550, 600) and modes[1] == "CAN_2")) if modes[0] else None
        if name in ("IsCanOEM", "IsCanEV"):
            return int({"IsCanOEM": "GMLAN", "IsCanEV": "CAN_EV"}[name] in modes) if modes[0] else None
        if name.startswith("Is_") and name.endswith("_Model"):
            # FuelTech sells some ECUs locked down for a racing class. Each of these asks whether the tune is for one
            # of them, by the variant of the product, which is 0 for the plain ECU: then none of them holds.
            variant = self.raw("ProductVar")
            if variant is None:
                return None
            if variant == "0":
                return 0
            return int(variant in _VARIANTS[name]) if name in _VARIANTS else None
        return None

    def worked(self, rule):
        """What a rule comes to for this tune; None if that cannot be told."""
        if rule is None:
            return 1
        if "k" in rule:
            return rule["k"]
        if "s" in rule:
            return self.value(rule["s"], rule.get("t"))
        if "f" in rule:
            return self.fact(rule["f"])
        if "o" not in rule:
            return None
        name, parts = rule["o"], rule["a"]
        if name in ("and", "or"):
            decides, unsure = name == "or", False
            for part in parts:
                value = self.worked(part)
                if value is None:
                    unsure = True
                elif bool(value) == decides:
                    return int(decides)
            return None if unsure else int(not decides)
        values = [self.worked(part) for part in parts]
        if name == "if":
            return None if values[0] is None else values[1] if values[0] else values[2]
        if any(value is None for value in values):
            return None
        if name == "not":
            return int(not values[0])
        first, second = values
        try:
            if name == "eq":
                return int(first == second)
            if name == "ne":
                return int(first != second)
            if isinstance(first, str) or isinstance(second, str):
                return None
            return {"gt": lambda: int(first > second), "ge": lambda: int(first >= second), "lt": lambda: int(first < second),
                    "le": lambda: int(first <= second), "add": lambda: first + second, "sub": lambda: first - second,
                    "mul": lambda: first * second, "div": lambda: first / second if second else None,
                    "and": lambda: None, "or": lambda: None}.get(name, lambda: None)()
        except TypeError:
            return None

    def settled(self, rules, start):
        """What a list of rules leaves something at: each rule that holds counts over those before it."""
        value = start
        for rule in rules or []:
            when = self.worked(rule["w"]) if "w" in rule else 1
            if when is None:
                if self.worked(rule["is"]) != value:
                    value = None                # it may hold or not: then it is not known
            elif when:
                value = self.worked(rule["is"])
        return value

    def _blamed(self, rule, wanted=True):
        """The settings a rule that came out the wrong way hangs on: [(setting, its value now)]."""
        if rule is None:
            return []
        if "o" in rule and rule["o"] == "not":
            return self._blamed(rule["a"][0], not wanted)
        if "o" in rule and rule["o"] in ("and", "or"):
            found = []
            for part in rule["a"]:
                value = self.worked(part)
                if value is not None and bool(value) != wanted:
                    found += self._blamed(part, wanted)
            return found
        return [(part["s"], self.raw(part["s"])) for part in _atoms(rule) if "s" in part and self.raw(part["s"]) is not None]

    # ---- what is in use --------------------------------------------------------------------------------

    def shown(self, entry):
        """Whether FT Manager would show an entry of its menu for this tune: True, False, or None if that is not known."""
        if entry not in self._shown:
            rules = self.found["shown"].get(entry)
            own = True if not rules else self.settled(rules, 1)
            own = None if own is None else bool(own)
            parent = self.found["parent"].get(entry)
            above = True if parent is None else self.shown(parent)
            self._shown[entry] = False if own is False or above is False else None if own is None or above is None else True
        return self._shown[entry]

    def why_not(self, entry):
        """In words, what keeps an entry from being shown: the settings its rules hang on, as they are now."""
        blamed, at = [], entry
        while at is not None and not blamed:
            for rule in self.found["shown"].get(at, []):
                if "w" in rule and self.worked(rule["is"]) != 0 and self.worked(rule["w"]) == 0:    # it would have shown it
                    blamed += self._blamed(rule["w"])
                elif "w" not in rule and self.worked(rule["is"]) == 0:
                    blamed += self._blamed(rule["is"])
            at = self.found["parent"].get(at)
        seen = []
        for path, value in blamed:
            if (path, value) not in seen and path != "Config/AuxOutFlags7/vehicleMode":
                seen.append((path, value))
        if not seen:
            return tr("FT Manager does not show this for this tune.")
        features = self._feature_names()
        return tr("Not in use with this tune: %s.") % ", ".join(
            tr("%s is %s") % (tr(features.get(path)) or self.label_of(path, short=True) or tr(_place(path)), self.value_said(path, value))
            for path, value in seen[:3])

    def table_use(self, kind):
        """{"in_use", "why"} for a table: in use unless every entry of FT Manager's menu that shows it is off."""
        entries = list(self.found["shown_by"].get(kind.path, [])) if self.found is not None else []
        if not entries and kind.path in self.home:
            entries = [self.home[kind.path]]
        if not entries:
            return {"in_use": None, "why": None}
        states = [self.shown(entry) for entry in entries]
        if any(state for state in states):
            return {"in_use": True, "why": None}
        if any(state is None for state in states):
            return {"in_use": None, "why": None}
        return {"in_use": False, "why": self.why_not(entries[0])}

    # ---- the list --------------------------------------------------------------------------------------

    def _heading(self, entry):
        found = self.found
        at = entry
        while at is not None:
            if at in found["heading"]:
                return found["heading"][at]
            at = found["parent"].get(at)
        return BY_MENU.get(found["top"].get(entry))

    def _tables_of(self, entry):
        return [self.by_path[where] for where in self.found["shows"].get(entry, []) if where in self.by_path] + \
            self.homeless.get(entry, [])

    def _has_page(self, entry):
        key = self.found["opens"].get(entry)
        if key is None or self.tune is None:
            return False
        return any(self.raw(path) is not None for path in self.found["settings_of"].get(key, []))

    def _cells(self, parameter):
        """How many cells a table has in this tune; 0 where that is not known."""
        if self.tune is None:
            return 0
        try:
            table = self.tune.table(parameter)
        except (KeyError, ValueError):
            return 0
        return len(table.rows) * len(table.columns) if table is not None else 0

    def page_tables(self, entry, table_state):
        """The tables of an entry's page: its own and those of the entries under it that have no page of their own,
        each {"parameter", "title", "off", "why", "on_page": it is on the page and not an entry of the list,
        "drawn": it is drawn there (it is on the page and in use)}. A page holds its small tables, and a large one
        when it is its only table; a feature with more than MOST_TABLES small tables in use keeps them all as entries."""
        found, seen = [], set()

        def walk(at):
            for kind in self._tables_of(at):
                if kind.parameter not in seen:
                    seen.add(kind.parameter)
                    state = table_state(kind)
                    off = self.shown(at) is False or state["in_use"] is False
                    found.append({"parameter": kind.parameter, "title": kind.title, "off": off,
                                  "why": (state["why"] or self.why_not(at)) if off else None})
            for child in self.found["children"].get(at, []):
                if not child.startswith(LEFT_OUT) and not self._has_page(child):
                    walk(child)

        walk(entry)
        small = [table for table in found if self._cells(table["parameter"]) <= SMALL_TABLE]
        fits = sum(1 for table in small if not table["off"]) <= MOST_TABLES
        for table in found:
            table["on_page"] = fits and (table in small or len(found) == 1)
            table["drawn"] = table["on_page"] and not table["off"]
        return found

    def _gathered(self, listed, table_state):
        """An entry of the list with a page: the tables its page holds are taken out of what is under it."""
        if listed.get("page"):
            on_page = {table["parameter"]: table for table in self.page_tables(listed["id"], table_state) if table["on_page"]}

            def tables_alone(item):
                """The tables an entry under the page stands for, if it is nothing but tables; else None."""
                if item.get("page") or not item.get("items"):
                    return [item["table"]] if item.get("table") is not None and not item.get("page") else None
                found = []
                for inner in item["items"]:
                    tables = tables_alone(inner)
                    if tables is None:
                        return None
                    found += tables
                return found

            kept = [inner for inner in listed.get("items", [])
                    if tables_alone(inner) is None or not set(tables_alone(inner)) <= set(on_page)]
            if on_page:
                listed["tables"] = [dict({"table": number, "name": table["title"], "off": table["off"]},
                                         **({"why": table["why"]} if table["off"] else {})) for number, table in on_page.items()]
            if kept:
                listed["items"] = kept
            else:
                listed.pop("items", None)
        for inner in listed.get("items", []):
            self._gathered(inner, table_state)
        return listed

    def _fields(self, entry, table_state):
        page = self.page(entry, table_state)

        def count(blocks):
            return sum(len(block["rows"]) + bool(block.get("switch")) + count(block.get("blocks", [])) for block in blocks)
        return count(page["blocks"]) if page else 0

    def _together_in(self, heading, items, table_state):
        """The entries of one heading, those that are set up together put on one page (TOGETHER) where that page
        stays short: no entry of theirs holds anything of its own, and what of them is in use has at most
        MOST_FIELDS fields and MOST_TABLES tables."""
        for name, members in TOGETHER.get(heading, []):
            by_id = {item["id"]: item for item in items}
            parts = [by_id[member] for member in members if member in by_id and not by_id[member].get("items")]
            if len(parts) < 2:
                continue
            tables = [table for part in parts for table in
                      ([{"table": part["table"], "name": part["name"], "off": part["off"]}] if part.get("table") is not None
                       else part.get("tables", []))]
            used = [part for part in parts if not part["off"]]
            if sum(self._fields(part["id"], table_state) for part in used if part.get("page")) > MOST_FIELDS or \
                    sum(1 for table in tables if not table["off"]) > MOST_TABLES:
                continue
            key = OURS + re.sub(r"[^a-z0-9]+", "-", ("%s %s" % (heading, name)).lower()).strip("-")
            together = {"id": key, "name": tr(name), "off": not used, "page": True, "tables": tables,
                        "parts": [{"id": part["id"], "name": part["name"], "off": part["off"]} for part in parts]}
            if not used:
                together["why"] = parts[0].get("why")
            self._together[key] = {"name": name, "heading": heading, "parts": [part["id"] for part in parts]}
            at = items.index(parts[0])
            items[at:at + 1] = [together]
            for part in parts[1:]:
                items.remove(part)
        return items

    def menu(self, table_state):
        """The list for the page: [{"name": heading, "items": [...]}]. An item is {"id", "name", "off", "why",
        "page": it has a page of settings, "table": the table it shows, "tables": those drawn on its page
        [{"table", "name", "off"}], "parts": the entries a page of ours puts together [{"id", "name", "off"}],
        "items": what is under it}. ``table_state(kind)`` says of a table {"in_use", "why"}."""
        if self.found is None:
            return []
        key = getattr(table_state, "__func__", table_state)
        if key not in self._menus:
            self._menus[key] = self._menu(table_state)
        return self._menus[key]

    def _menu(self, table_state):
        names, headings = self.found["names"], {heading: [] for heading in HEADINGS}

        def item(entry, children):
            if entry.startswith(LEFT_OUT):
                return None
            off = self.shown(entry) is False
            under = [found for found in (item(name, below) for name, below in children) if found is not None]
            tables = self._tables_of(entry)
            page = self._has_page(entry)
            listed = {"id": entry, "name": tr(names.get(entry, entry)), "off": off}
            if off:
                listed["why"] = self.why_not(entry)
            leaves = []
            for kind in tables:
                state = table_state(kind)
                leaf = {"id": "%s:%d" % (entry, kind.parameter), "name": kind.title, "table": kind.parameter,
                        "off": off or state["in_use"] is False}
                if leaf["off"]:
                    leaf["why"] = state["why"] or listed.get("why")
                leaves.append(leaf)
            if page:
                listed["page"] = True
            if len(leaves) == 1 and not page and not under:
                return dict(leaves[0], id=entry, name=listed["name"] if len(tables) == 1 and not _told_apart(leaves[0]["name"]) else leaves[0]["name"])
            if leaves or under:
                listed["items"] = leaves + under
            if not page and "items" not in listed:
                return None
            return listed

        for name, children in self.found["menu"]:
            if name.startswith(LEFT_OUT):
                continue
            for entry, below in children:
                heading = self._heading(entry)
                placed = [(entry, below)]
                if heading is None:
                    continue
                # what is under it may be sorted elsewhere (the idle table among the fuel tables)
                kept = [(child, deeper) for child, deeper in below if self._heading(child) == heading]
                moved = [(child, deeper) for child, deeper in below if self._heading(child) != heading]
                placed = [(entry, kept)] + moved
                for at, deeper in placed:
                    found = item(at, deeper)
                    if found is not None and self._heading(at) in headings:
                        headings[self._heading(at)].append(self._gathered(found, table_state))
        return [{"id": heading, "name": tr(heading), "items": self._together_in(heading, items, table_state)}
                for heading, items in headings.items() if items]

    # ---- a page ----------------------------------------------------------------------------------------

    def switch_of(self, entry):
        """The switch of FT Manager's "Map options" that a feature's pages hang on: {"path", "on"}; None if it has none."""
        switches = self._switches()
        at = entry
        while at is not None:
            named = {part["s"] for rule in self.found["shown"].get(at, []) for part in _atoms(rule.get("w")) + _atoms(rule["is"])
                     if "s" in part and part["s"] in switches}
            if len(named) == 1:
                path = named.pop()
                if self.raw(path) in ("true", "false"):
                    return {"path": path, "on": self.raw(path) == "true"}
            at = self.found["parent"].get(at)
        return None

    def _switches(self):
        """{setting: FT Manager's label} of the yes-or-no switches on its "Map options" screen."""
        if "switches" not in self.found:
            key = self.found["opens"].get(MAP_OPTIONS)
            self.found["switches"] = {bound["s"]: control.get("text", "") for control in (self.found["screens"].get(key) or {"controls": []})["controls"]
                                      if control["k"] == "check" for bound in control.get("bind", []) if "v" not in bound}
        return self.found["switches"]

    def _feature_names(self):
        """{switch of "Map options": the name of the entry of the menu it switches on}, where that is one entry."""
        if "feature_names" not in self.found:
            switches, named = self._switches(), {}
            depth = lambda entry: 0 if self.found["parent"].get(entry) is None else 1 + depth(self.found["parent"][entry])
            for entry, rules in self.found["shown"].items():
                if entry not in self.found["parent"]:
                    continue                    # an entry FT Manager has but puts nowhere in its menu
                for rule in rules:
                    for part in _atoms(rule.get("w")) + _atoms(rule["is"]):
                        if "s" in part and part["s"] in switches:
                            named.setdefault(part["s"], []).append(entry)
            self.found["feature_names"] = {
                path: self.found["names"].get(min(entries, key=depth)) for path, entries in named.items()
                if self.found["names"].get(min(entries, key=depth))}
        return self.found["feature_names"]

    def page(self, entry, table_state):
        """One entry's page: {"id", "name", "heading", "off", "why", "switch", "blocks", "tables"} (see page_tables);
        a page of ours that puts several entries together has their pages as "parts" and nothing of its own. None if
        there is no such page."""
        if self.found is not None and entry.startswith(OURS):
            self.menu(table_state)
            together = self._together.get(entry)
            parts = [found for found in (self.page(part, table_state) for part in together["parts"]) if found] if together else []
            if not parts:
                return None
            off = all(part["off"] for part in parts)
            return {"id": entry, "name": tr(together["name"]), "heading": tr(together["heading"]), "off": off,
                    "why": parts[0]["why"] if off else None, "switch": None, "blocks": [], "tables": [], "parts": parts}
        if self.found is None or entry not in self.found["names"] and entry not in self.found["opens"]:
            return None
        key = self.found["opens"].get(entry)
        blocks = self._said_blocks(key, entry == MAP_OPTIONS) if key else []
        tables = self.page_tables(entry, table_state)
        if not blocks and not tables:
            return None
        off = self.shown(entry) is False
        return {"id": entry, "name": tr(self.found["names"].get(entry, entry)), "heading": tr(self._heading(entry)),
                "off": off, "why": self.why_not(entry) if off else None, "switch": self.switch_of(entry),
                "blocks": blocks, "tables": tables}

    def value_said(self, path, value):
        """A setting's value as FT Manager's screens say it: the label of its choice, on and off for a switch."""
        self.label_of(path)
        return getattr(self, "_choices_said", {}).get((path, value)) or tr(_said(value))

    def label_of(self, path, short=False):
        """What a setting is called on FT Manager's screens: "Page \u203a block \u203a field" (``short``: without the
        page); None if no page here shows it."""
        if self.found is None:
            return None
        if not hasattr(self, "_labels"):
            self._labels, self._short_labels, self._choices_said = {}, {}, {}
            for entry in self.found["parent"]:
                key = self.found["opens"].get(entry)
                if key is None or not self._has_page(entry):
                    continue
                name = tr(self.found["names"].get(entry, entry))

                def walk(blocks, above):
                    for block in blocks:
                        title = block["title"] or above
                        for row in block["rows"] + ([dict(block["switch"], label="")] if block.get("switch") else []):
                            said = " \u203a ".join(part for part in (name, title, row["label"]) if part)
                            self._labels.setdefault(row["path"], said)
                            self._short_labels.setdefault(
                                row["path"], " \u203a ".join(part for part in (title, row["label"]) if part) or name)
                            for option in row.get("options", []):
                                self._choices_said.setdefault((row["path"], option["value"]), option["label"])
                            if row.get("gate"):
                                self._labels.setdefault(row["gate"]["path"], said + " \u203a " + tr("on"))
                        walk(block.get("blocks", []), title)

                walk(self._said_blocks(key, entry == MAP_OPTIONS), "")
        return (self._short_labels if short else self._labels).get(path)

    def _blocks(self, key, feature_names=False):
        screen = self.found["screens"].get(key)
        if screen is None:
            return []
        by_parent, by_name = {}, {}
        for control in screen["controls"]:
            by_parent.setdefault(control.get("in"), []).append(control)
            by_name[control["n"]] = control
        labels = {}                             # setting -> what its field is called here

        def called(control):                    # (said to a person, in a "why": in the language of the request)
            holder = by_name.get(control.get("in"), {})
            if control["k"] == "radio":         # one of several to choose from: the setting is called after their block
                return tr(holder.get("text")) or tr(control.get("text")) or control["n"]
            return " › ".join(tr(text) for text in (holder.get("text"), control.get("text")) if text) or control["n"]

        heard = {}
        for control in screen["controls"]:
            for bound in control.get("bind", []):
                labels.setdefault(bound["s"], called(control))
                if control["k"] == "radio" and "v" in bound and control.get("text") \
                        and len({other["s"] for other in control["bind"]}) == 1:
                    written = self._written(bound["v"], bound.get("t"), self.raw(bound["s"]))
                    heard.setdefault((bound["s"], written), set()).add(control["text"])
        # a value is called after its button only where one button alone stands for it
        said_as = {key: texts.pop() for key, texts in heard.items() if len(texts) == 1}
        # FT Manager lays a screen out in columns of blocks: they are read down each column, the fields of a block
        # line by line
        across = lambda control: (control.get("at", [0, 0])[1] // 24, control.get("at", [0, 0])[0])
        down = lambda control: (control.get("at", [0, 0])[0] // 200, control.get("at", [0, 0])[1])

        def why(rules):
            blamed = []
            for rule in rules:
                if "w" in rule and self.worked(rule["w"]) and self.worked(rule["is"]) == 0:
                    blamed += self._blamed(rule["w"], False) or self._blamed(rule["is"])
                elif self.worked(rule.get("w")) and self.worked(rule["is"]) == 0:
                    blamed += self._blamed(rule["is"])
            seen = []
            for path, value in blamed:
                if (path, value) not in seen:
                    seen.append((path, value))
            if not seen:
                return tr("FT Manager does not let this be changed with the tune as it is.")
            features = self._feature_names()        # a feature's own switch is called after the feature
            return tr("Not used while %s.") % ", ".join(
                tr("%s is %s") % (labels.get(path) or tr(features.get(path)) or self.label_of(path, short=True) or tr(_place(path)),
                                  tr(said_as.get((path, value))) or self.value_said(path, value))
                for path, value in seen[:2])

        def build(parent, disabled, reason):
            things = []                         # rows and blocks, in the order of the screen
            notes = []
            for control in sorted(by_parent.get(parent, []), key=down if parent is None else across):
                rules = control.get("rules", {})
                if self.settled(rules.get("visible"), 0 if control.get("hid") else 1) == 0:
                    continue
                usable = self.settled(rules.get("enabled"), 0 if control.get("off") else 1)
                off = disabled or usable == 0
                said = reason if disabled else why(rules.get("enabled", [])) if off else None
                kind = control["k"]
                if kind == "label":
                    flat = lambda said: " ".join(said.replace("\\n", " ").replace("\\r", " ").split())
                    text = flat(control.get("text", ""))
                    if control["n"] != "lblTitulo" and len(text) > 12:
                        notes.append(flat(tr(control.get("text", ""))))     # (FT Manager's own text is what is looked up)
                elif kind == "group":
                    inner, inner_notes = build(control["n"], off, said)
                    if control.get("text") and inner:
                        things.append(self._block(control["text"], inner, inner_notes, off, said))
                    else:
                        things += inner
                        notes += inner_notes
                elif kind == "screen" and control.get("screen"):
                    for block in self._blocks(control["screen"]):
                        if off:
                            block["disabled"], block["why"] = True, said
                        things.append(block)
                elif kind in VALUES:
                    row = self._row(control, off, said, rules, feature_names)
                    if row is not None:
                        things.append(row)
            return _in_number_order(_choices(things)), notes

        things, notes = build(None, False, None)
        loose = [thing for thing in things if "rows" not in thing]      # the fields that are in no block: together, first
        for row in loose:
            if not row["label"]:
                row["label"] = _place(row["path"])
        blocks = [thing for thing in things if "rows" in thing]
        if loose or (notes and not blocks):
            blocks.insert(0, {"title": "", "rows": loose, "notes": notes, "blocks": []})
        elif notes:
            blocks[0].setdefault("notes", []).extend(notes)
        return blocks

    def _said_blocks(self, key, feature_names=False):
        """A screen's blocks as _blocks works them out, then said in the language of the request: what is called after
        FT Manager's texts (or ours) changes last, after the rules that look at those texts in English."""
        return _localized(self._blocks(key, feature_names))

    @staticmethod
    def _block(title, things, notes, off, said):
        """A block of FT Manager's screen. One that only holds a switch or a choice is that field, called after the block."""
        rows = [thing for thing in things if "rows" not in thing]
        inner = [thing for thing in things if "rows" in thing]
        plain = lambda row: row["label"].lower() in ("", "enabled", "enable")
        if len(rows) == 1 and not inner and plain(rows[0]):
            row = dict(rows[0], label=title)    # a block around one switch or one choice: that field, called after the block
            if notes:
                row["hint"] = " ".join(notes)
            return row
        for row in rows[1:] if rows and rows[0]["kind"] == "switch" and plain(rows[0]) else rows:
            if not row["label"] and row["kind"] != "choice":        # a field FT Manager gives no label of its own
                row["label"] = _place(row["path"])                  # (a choice says what it is by its choices)
        block = {"title": title, "rows": rows, "notes": notes, "blocks": inner}
        if off:
            block["disabled"], block["why"] = True, said
        if rows and rows[0]["kind"] == "switch" and plain(rows[0]) and not rows[0].get("fixed"):
            block["switch"], block["rows"] = rows[0], rows[1:]
            if rows[0]["value"] != "true" and not off:
                block["idle"] = True            # switched off by its own switch: its fields wait for it
        return block

    def _row(self, control, off, said, rules, feature_names):
        """A field with its value in this tune: {"kind": switch | number | choice | text, "label", "path", "value", ...};
        None if the tune has no setting for it."""
        bound = [one for one in control.get("bind", []) if self.raw(one["s"]) is not None
                 and ("w" not in one or self.worked(one["w"]) != 0)]
        if not bound:
            return None
        label = control.get("text", "")
        row = {"name": control["n"], "label": label}
        if off:
            row["disabled"], row["why"] = True, said
        values = [one for one in bound if one["p"] != "Checked" or control["k"] != "number"]
        gate = next((one for one in bound if one["p"] == "Checked" and control["k"] == "number"), None)
        if not values:
            return None
        one = values[0]
        if len({other["s"] for other in values}) > 1:
            # FT Manager sets several settings from this one field. Which goes with which is not carried over, so
            # it is shown (by the first of them) and not changed from here.
            row["fixed"], row["several"] = True, True
        path, raw = one["s"], self.raw(one["s"])
        row["path"], row["value"] = path, raw
        names = self.found["choices"].get(one.get("t"))
        if control["k"] in ("check", "radio") and one["p"] == "Checked":
            if "v" not in one and raw in ("true", "false"):
                row["kind"] = "switch"
                if feature_names and self._feature_names().get(path):
                    row["label"] = self._feature_names()[path]
            else:
                stands_for = self._written(one.get("v", 1), one.get("t"), raw)
                if control["k"] == "radio":
                    row.update(kind="radio", stands_for=stands_for)
                else:                           # a tick that stands for one value of several: shown, not changed
                    row.update(kind="switch", value="true" if raw == stands_for else "false", fixed=True)
        elif control["k"] == "choice" and one["p"] == "SelectedIndex":
            items = control.get("items") or []
            numbers = sorted(names.items(), key=lambda pair: pair[1]) if names else []
            options = []
            for index in range(max(len(items), len(numbers))):
                written = numbers[index][0] if index < len(numbers) and names else str(index)
                options.append({"label": items[index] if index < len(items) else _said(written), "value": written})
            if not options:
                return None
            row.update(kind="choice", options=options)
        elif one["p"] in ("Value", "Text", "SelectedIndex", "SelectedItem", "SelectedValue"):
            number = raw not in ("true", "false") and _number(raw)
            row["kind"] = "number" if number and one["p"] == "Value" else "text"
            if control.get("unit"):
                row["unit"] = _spelled(control["unit"])
            for limit in ("minimum", "maximum", "decimalplaces"):
                found = self.settled(rules.get(limit), None)
                if isinstance(found, (int, float)):
                    row[{"minimum": "min", "maximum": "max", "decimalplaces": "decimals"}[limit]] = found
            if "x" in one or row["kind"] == "text":
                row["fixed"] = True             # FT Manager shows it worked out from the setting, or it is no number
        else:
            return None
        if gate is not None and self.raw(gate["s"]) in ("true", "false"):
            row["gate"] = {"path": gate["s"], "value": self.raw(gate["s"])}
        if "/" not in path:
            row["fixed"] = True                 # what the ECU is (its model): shown, never changed from here
        return row

    def _written(self, number, kind, like):
        """A value of a rule as a tune writes it: a named choice by its name, yes and no as true and false."""
        names = self.found["choices"].get(kind)
        if names is not None:
            return next((name for name, value in names.items() if value == number), str(number))
        if kind == "bool" or like in ("true", "false"):
            return "true" if number else "false"
        return str(number)


def _localized(blocks):
    """Blocks with the titles of blocks, the labels of fields and the labels of choices in the language of the request
    (notes and the reasons a field is greyed are said in it as they are made)."""
    for block in blocks:
        block["title"] = tr(block["title"])
        for row in block["rows"] + ([block["switch"]] if block.get("switch") else []):
            row["label"] = tr(row["label"])
            for option in row.get("options", []):
                option["label"] = tr(option["label"])
        _localized(block.get("blocks", []))
    return blocks


def _choices(things):
    """Buttons of which one is chosen, next to each other and for one setting, become one field with its choices."""
    out, groups = [], {}
    for thing in things:
        if thing.get("kind") != "radio":
            out.append(thing)
            continue
        if thing["path"] not in groups:
            groups[thing["path"]] = {"kind": "choice", "name": thing["name"], "label": "", "path": thing["path"],
                                     "value": thing["value"], "options": []}
            out.append(groups[thing["path"]])
        choice = groups[thing["path"]]
        if thing.get("fixed"):
            choice["fixed"] = True
        option = {"label": thing["label"] or _said(thing["stands_for"]), "value": thing["stands_for"]}
        if thing.get("disabled"):
            option["disabled"], option["why"] = True, thing.get("why")
        choice["options"].append(option)
    for choice in groups.values():
        if all(option.get("disabled") for option in choice["options"]):
            choice["disabled"], choice["why"] = True, choice["options"][0].get("why")
        values = [option["value"] for option in choice["options"]]
        if len(values) == 1:
            # one button alone: ticked when the setting has its value. What unticking it sets is not known here, so
            # it is shown as a switch that is not changed from here.
            choice.update(kind="switch", label=choice["options"][0]["label"], fixed=True,
                          value="true" if choice["value"] == values[0] else "false")
            del choice["options"]
        elif len(set(values)) != len(values) or choice["value"] not in values:
            choice["fixed"] = True              # two buttons for one value, or a value none stands for: no plain choice
    return out


def _atoms(rule):
    if rule is None:
        return []
    if "a" in rule:
        return [atom for part in rule["a"] for atom in _atoms(part)]
    return [rule]


# Names of ours for the few settings that decide what is in use and that no screen read here shows under a label
# (FT Manager sets them from its wizard and its toolbar), and for FuelTech's Portuguese words for their values.
_OUR_NAMES = {"Config/EngineFlags/MainMap": "Main map load", "Config/EditionModeFlags/InjTableMode": "Fuel table mode",
              "Config/EditionModeFlags/IgnTableMode": "Ignition table mode", "Config/EngineFlags/EngineType": "Engine type",
              "Config/EditionModeFlags/WestgateControlMode": "Wastegate control mode",
              "Config/EditionModeFlags/WestgateControl2Mode": "Wastegate control #2 mode",
              "Config/EditionModeFlags/EGate_ControlMode": "Electronic wastegate mode",
              "Config/EditionModeFlags/IdleEditionMode": "Idle settings mode",
              "Config/EngineFlags/FTSpark_EN": "FTSpark", "Config/ThrottleEtcFlags/PedalMode": "Pedal mode"}
_OUR_WORDS = {"true": "on", "false": "off", "Avancado": "advanced", "Simples": "simple", "Pistao": "piston",
              "Rotativo": "rotary", "Nenhum": "none"}


def _place(path):
    if path in _OUR_NAMES:
        return _OUR_NAMES[path]
    return " › ".join(path.split("/")[1:] if path.startswith("Config/") else path.split("/"))


def _said(value):
    return _OUR_WORDS.get(value, value)


def _number(text):
    try:
        float(text)
        return True
    except (TypeError, ValueError):
        return False


def _told_apart(title):
    return title.endswith(")")
