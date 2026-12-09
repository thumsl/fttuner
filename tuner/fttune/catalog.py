"""What a FuelTech unit can tell us: its live channels and the tables of a map.

The lists are generated from what FT Manager 5.72 ships, by generators kept in a private lab, out of this
repository, which write the files in data/: channels and their scaling, tables and their scaling, the names FT
Manager shows, and how its menu groups the parameters of a tune. This module adds what FuelTech's files do not
carry in a usable form: units, which live channels run along the axes of the main tables, and a home for the few
tables FT Manager's own list leaves out.
"""
import json
import os
import re

from . import i18n
from .i18n import lang, tr

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")

# Device.ConfigBroadcast: the channels FT Manager always asks the unit to send, in its order
STANDARD_BROADCAST = [0, 1, 8, 24, 230, 54, 55, 231, 98, 99, 25, 26, 100, 128, 129, 123, 124, 125, 151, 152, 170, 130,
                      4, 5, 2, 3, 343, 344, 139, 140, 266, 226, 421, 422, 548, 550, 549, 551, 552, 554, 553, 555, 365,
                      366, 403, 988, 989]

RPM, MAP, TPS = 24, 1, 0
AIR_TEMP, ENGINE_TEMP, BATTERY = 2, 3, 8

# what stays in view whatever else is on screen, in this order (all are in the standard set above)
VITALS = ["RPMIndex", "MAPIndex", "TPSIndex", "LambdaMF_Index", "InjBankAIndex", "InjBankADutyIndex",
          "IgnAdvanceIndex", "EngineTempIndex", "AirTempIndex", "VBatIndex", "OilPressureIndex", "FuelPressureIndex"]

# key -> name, for the few channels FT Manager's own texts (data/names.json) have no name for
_CHANNEL_NAMES = {
    "RPMIndex": "Engine speed", "DisplayRPMIndex": "Engine speed (display)",
    "MAPIndex": "Manifold pressure", "TPSIndex": "Throttle", "DeltaTPS_Index": "Throttle change",
    "AirTempIndex": "Air temperature", "EngineTempIndex": "Engine temperature",
    "OilPressureIndex": "Oil pressure", "FuelPressureIndex": "Fuel pressure",
    "WaterPressureIndex": "Water pressure", "VBatIndex": "Battery",
    "Lambda1Index": "Lambda 1", "Lambda2Index": "Lambda 2",
    "LambdaMF_Index": "Lambda", "LambdaTargetIndex": "Lambda target",
    "LambdaCorrectionIndex": "Lambda correction", "Exhaust_O2Index": "Exhaust O2",
    "InjBankAIndex": "Injection time A", "InjBankBIndex": "Injection time B",
    "InjBankADutyIndex": "Injector duty A", "InjBankBDutyIndex": "Injector duty B",
    "IgnAdvanceIndex": "Ignition advance", "IgnDwellIndex": "Dwell",
    "IdleActuatorPosIndex": "Idle actuator", "ActualGearIndex": "Gear",
    "WheelSpeed_FrontIndex": "Front wheel speed", "WheelSpeed_RearIndex": "Rear wheel speed",
    "Fuel_Temperature_Index": "Fuel temperature", "Fuel_EthanolPerc_Index": "Ethanol",
    "CamSyncAngleIndex": "Cam sync angle",
}

# A channel FT Manager names, called otherwise here: key -> name. It abbreviates the engine's temperature and spells
# out the air's ("Engine temp." beside "Air temperature"; in Portuguese "Temp. Motor" beside "Temperatura do ar na
# admissão"), and the two stand side by side in the top row. The name here is one FT Manager has words for itself
# ("Engine temperature": "Temperatura do motor"). FT Manager's own name still finds the channel (Channel.names).
_OUR_NAMES = {"EngineTempIndex": "Engine temperature"}

# A channel's unit is the one FT Manager's own screens write beside it (data/measures.json, generated from its code);
# a channel it writes none beside has none here, whatever its name may suggest. Only FT Manager's spelling is mended:
# its text -> the usual one. The last is a text FT Manager itself fails to look up, on the ethanol percentage.
_UNIT_SPELLINGS = {"\u00baC": "\u00b0C", "RPM": "rpm", "uS": "\u00b5s", "us": "\u00b5s", "hz": "Hz", "Amp": "A",
                   "N.m": "Nm", "Inch": "in", "L/m": "L/min", "etanol_perc": "%"}

# parameter number -> (title, row channel, column channel, column unit, value unit)
_MAIN_TABLES = {
    42: ("Main fuel table A (by MAP)", RPM, MAP, "bar", "ms"),
    43: ("Main fuel table B (by MAP)", RPM, MAP, "bar", "ms"),
    44: ("Main fuel table A (by TPS)", RPM, TPS, "%", "ms"),
    45: ("Main fuel table B (by TPS)", RPM, TPS, "%", "ms"),
    46: ("Main ignition table (by MAP)", RPM, MAP, "bar", "°"),
    47: ("Main ignition table (by TPS)", RPM, TPS, "%", "°"),
}
MAIN_TABLES = sorted(_MAIN_TABLES)

# The measured value along an axis of one of FT Manager's kinds (data/screens.json, "axes"), for the three kinds its
# own main tables' axes are of: engine speed, MAP and TPS. A table with such an axis is followed along the live
# values and along a log as the main tables are. FT Manager's other kinds (a temperature, a voltage, a time) do not
# say which measured value they are of: "Temperature" is one kind for the tables by the engine's and by the air's.
AXIS_CHANNELS = {37: RPM, 17: MAP, 49: TPS}

# For those, what FT Manager's program says of single tables: the measured value along the columns of the one-row
# table an entry of its menu shows. Its main window puts the live mark on the table of the entry on show from the
# value it reads for that entry: the method its real-time handler calls has one case for each entry's name, which
# gives the table's grid 1.0 for the row and RealTimeValues.GetValueFromMeasure(InSensor.MeasureTypeEnum.X) for the
# column. Read there by hand, case by case (the entry's name, the measure's number). An entry it has no case for
# (the coil's dwell by voltage, the post-start enrichment, the idle's tables by temperature) is not here, whatever
# its name or FT Manager's help may say, and nothing is made of it.
ENTRY_CHANNELS = {
    "nodeInjEngineTemp": ENGINE_TEMP, "nodeIgnAuxEngineTemp": ENGINE_TEMP,      # the compensations by engine temperature
    "nodeInjEngineStart": ENGINE_TEMP, "nodeIgnStatupTemp": ENGINE_TEMP,        # the engine's start: fuel, timing
    "nodeInjFirstPulse": ENGINE_TEMP,                                           # the prime pulse
    "nodeInjAirTemp": AIR_TEMP, "nodeIgnAuxAirTemp": AIR_TEMP,                  # the compensations by air temperature
    "nodeInjDeadTimeA": BATTERY, "nodeInjDeadTimeB": BATTERY,                   # the injectors' by battery voltage
}

# Units of the tables FT Manager's main table view never shows: parameter number -> (row unit, column unit, value
# unit). FT Manager keeps no list of these; each of its screens labels its own table, in the fields or the small grid
# it shows it in. Each entry says where on that screen it was read (the controls' own properties, as the generator of
# data/screens.json unpacks them, and the screen's code). Where a thing is a number without a unit (a stage, a
# colour code, a gain) the unit stays empty and _TABLE_NAMES says what it is.
_TABLE_UNITS = {
    # "Acceleration fuel enrichment and decay" shows each as four fields, "Inj. time [ms] for [RPM]". It shows no
    # rows: there are two, at 20 and 80, and the first is the one its "when engine is cold" percentage goes into
    48: ("\u00b0C", "rpm", "ms"), 49: ("\u00b0C", "rpm", "ms"),
    # "Main fuel injection table (basic)": its grids say ColName MAP, ColUnit bar, ValName "Fuel Injection time",
    # ValUnit ms; the two by TPS are over the throttle's percent
    63: ("", "bar", "ms"), 64: ("", "bar", "ms"), 65: ("", "%", "ms"), 66: ("", "%", "ms"),
    # the one table that came before the two "ETC slew rate" tables FT Manager has entries for: read as those are
    91: ("", "\u00b0C", "%/s"),
    # the entry is called "Post-start RPM"; FT Manager's own kind for its cells has no name and no unit
    96: ("", "s", "rpm"),
    # "Time based compensations": one grid for all of them, its key "Time"; what it calls the values of each
    # (RPM, Timing, Percentage) and the ranges its code gives them (0 to -30, 10 to 100, up to the rev limit, a speed)
    227: ("", "s", "rpm"), 378: ("", "s", "rpm"), 381: ("", "s", "rpm"), 382: ("", "s", "rpm"), 383: ("", "s", "rpm"),
    367: ("", "s", "\u00b0"), 377: ("", "s", "\u00b0"), 379: ("", "s", "\u00b0"), 380: ("", "s", "\u00b0"),
    368: ("", "s", "%"), 590: ("", "s", "%"), 591: ("", "s", "%"), 592: ("", "s", "%"), 920: ("", "s", "%"),
    417: ("", "s", "km/h"), 418: ("", "s", "km/h"), 419: ("", "s", "km/h"),
    # "O2 closed loop control limits" and "Aux by time based control limits": a grid of two rows, the least and the
    # most the closed loop may correct, over MAP (its code turns the columns into the pressure unit chosen), TPS or time
    440: ("", "bar", "%"), 452: ("", "%", "%"), 618: ("", "s", "%"),
    # "Nitrous stages fuel table", "Nitrous stages timing table", "MFI - Timers timing table": their grids say
    # RowName Stage (stg) or Timer (tmr), ColName RPM (rpm); the first holds injection time, the other two timing
    481: ("stg", "rpm", "ms"), 489: ("stg", "rpm", "\u00b0"), 1165: ("tmr", "rpm", "\u00b0"),
    # "Nitrous - Stages" and "Pro-Nitrous Timers and Delays" show these as one field for each stage, in seconds;
    # "Pro-Nitrous RPM activation window" the fourth
    490: ("", "stg", "s"), 560: ("", "stg", "s"), 561: ("", "stg", "s"), 509: ("", "stg", "rpm"),
    # "RPM LED Shift Light": a column for each LED; the colours are codes, the RPM one row for "Each gear"
    783: ("", "", ""), 784: ("", "", "rpm"),
    # "PWM by pressure table" of the line lock. FT Manager's grid names no unit and its code converts none: the
    # columns are taken to be psi from what they hold (0 to 1500), as the nitrous bottle pressure is
    895: ("", "psi", "%"),
    # "PWM table by temperature" of fan #1: its code turns the columns into the temperature unit chosen
    957: ("", "\u00b0C", "%"),
    # the eGates' flow tables: FT Manager calls the two sides "Opening percentage" and "Percentage flow" (%)
    1655: ("", "%", "%"), 1656: ("", "%", "%"),
    # the wastegate's gain tables: FT Manager's own kinds, whose cells are a gain it multiplies, with no unit
    1773: ("bar", "%", ""), 1774: ("bar", "%", ""),
    # AuxPumpTableCtrl converts the axis from Units.AppUnitsEnum.Temp_Celsius; FT Manager's help gives its cells
    # in seconds, by engine temperature
    863: ("", "\u00b0C", "s"),
}

# What the rows, columns and cells of those tables are: parameter number -> (rows, columns, cells), from the same
# places. An empty one is not known, or there is only one row.
_TABLE_NAMES = {
    48: ("Engine temperature", "RPM", "Injection time"), 49: ("Engine temperature", "RPM", "Injection time"),
    63: ("", "MAP", "Fuel injection time"), 64: ("", "MAP", "Fuel injection time"),
    65: ("", "TPS", "Fuel injection time"), 66: ("", "TPS", "Fuel injection time"),
    91: ("", "Temperature", "Slew rate"), 96: ("", "Time", "RPM"),
    227: ("", "Time", "RPM"), 378: ("", "Time", "RPM"), 381: ("", "Time", "RPM"), 382: ("", "Time", "RPM"), 383: ("", "Time", "RPM"),
    367: ("", "Time", "Timing"), 377: ("", "Time", "Timing"), 379: ("", "Time", "Timing"), 380: ("", "Time", "Timing"),
    368: ("", "Time", "Percentage"), 590: ("", "Time", "Cut"), 591: ("", "Time", "Cut"), 592: ("", "Time", "Cut"),
    920: ("", "Time", "Throttle opening"), 417: ("", "Time", "Speed"), 418: ("", "Time", "Speed"), 419: ("", "Time", "Speed"),
    440: ("Limit (1 least, 2 most)", "MAP", "Correction"), 452: ("Limit (1 least, 2 most)", "TPS", "Correction"),
    618: ("Limit (1 least, 2 most)", "Time", "Correction"),
    481: ("Stage", "RPM", "Fuel injection time"), 489: ("Stage", "RPM", "Timing"), 1165: ("Timer", "RPM", "Timing"),
    # their two rows, by the fields "Pro-Nitrous Timers and Delays" loads them into (txtStageON/OFF, txtInjSustain/Ramp,
    # txtIgnSustain/Ramp, as the screen's own code shows); the RPM window's by what they hold (8000 and 2500)
    490: ("1 on, 2 off", "Stage", "Time"), 560: ("1 sustain, 2 ramp", "Stage", "Time"), 561: ("1 sustain, 2 ramp", "Stage", "Time"),
    509: ("1 upper, 2 lower", "Stage", "RPM"),
    783: ("", "LED", "Colour code"), 784: ("Gear", "LED", "RPM"),
    895: ("", "Pressure", "PWM"), 957: ("", "Temperature", "PWM"),
    1655: ("", "Opening", "Flow"), 1656: ("", "Opening", "Flow"),
    1773: ("Boost target gap", "Average duty cycle", "P gain"), 1774: ("Boost target gap", "Average duty cycle", "I gain"),
    863: ("", "Temperature", "Pulse"),
}


# Titles of ours for the tables FT Manager shows in grids on a feature's screen, with no entry of their own in its
# menu to be called after: by the table's internal name. They say what the name says, no more.
_OUR_TITLES = {
    "Inj_Main_MAP_TableA_Legacy": "Main fuel table A (by MAP, simple mode)", "Inj_Main_MAP_TableB_Legacy": "Main fuel table B (by MAP, simple mode)",
    "Inj_Main_TPS_TableA_Legacy": "Main fuel table A (by TPS, simple mode)", "Inj_Main_TPS_TableB_Legacy": "Main fuel table B (by TPS, simple mode)",
    "Inj_FastInjectPulse_Table": "Acceleration enrichment pulse", "Inj_DecayInjectPulse_Table": "Deceleration fuel decay",
    "ETC_Slew_Control_Table": "Electronic throttle slew rate",
    "Time_Based_RevLimiter_Table": "Time based rev limiter", "Time_TimingRetard_Table": "Time based ignition retard",
    "Time_Enrichment_Table": "Time based fuel enrichment",
    "CrkShf_TmrRetValue_Tbl": "Time based engine RPM: retard", "CrkShf_TmrRetRPM_Tbl": "Time based engine RPM: target",
    "CrkShf_Time_RevLim_Cut": "Time based engine RPM: cut",
    "DrvShf_TmrRetValue_Sup_Tbl": "Time based driveshaft RPM: retard (upper)",
    "DrvShf_TmrRetValue_Inf_Tbl": "Time based driveshaft RPM: retard (lower)",
    "DrvShf_TmrRetRPM_Sup_Tbl": "Time based driveshaft RPM: target (upper)",
    "DrvShf_TmrRetRPM_Inf_Tbl": "Time based driveshaft RPM: target (lower)",
    "DrvShf_RevLimiterRPM_Tbl": "Time based driveshaft RPM: rev limiter", "DrvShf_Time_RevLim_Cut": "Time based driveshaft RPM: cut",
    "DrvShf_TmrRetSpeed_Sup_Tbl": "Time based wheel speed: target (upper)",
    "DrvShf_TmrRetSpeed_Inf_Tbl": "Time based wheel speed: target (lower)",
    "DrvShf_RevLimiterSpeed_Tbl": "Time based wheel speed: limiter", "DrvShf_Time_SpdLim_Cut": "Time based wheel speed: cut",
    "Inj_LambdaLimitsMap_Table": "O2 closed loop limits (by MAP)", "Inj_LambdaLimitsTps_Table": "O2 closed loop limits (by TPS)",
    "Inj_Lambda_Time_Limits_Tbl": "O2 closed loop limits by time",
    "Inj_ProN_TableA": "Pro-Nitrous stages fuel", "Ign_ProN_Tbl": "Pro-Nitrous stages timing",
    "ProN_Stages_Time_Tbl": "Pro-Nitrous stages by time", "ProN_Stages_RPM_Tbl": "Pro-Nitrous stages by RPM",
    "ProNitro_Inj_Off_Tbl": "Pro-Nitrous fuel switch-off", "ProNitro_Ign_Off_Tbl": "Pro-Nitrous timing switch-off",
    "LedBar_Color_Tbl": "Shift light LED colours", "LedBar_RPM_Tbl": "Shift light LED RPM",
    "AuxPump_Pulse_Time_Tbl": "Cold start pulse by engine temperature", "LineLock_PWM_Table": "Line lock pressure PWM",
    "MaxThrottlePos_Limit_Table": "Throttle limit by time", "Eletro1_PWM_Duty_EngTemp_Table": "Fan #1 PWM by engine temperature",
    "Ign_MechFuel_Stages_Table": "Mechanical injection stages timing", "EV_TorquePWMOut_Table": "EV torque PWM output",
}


def _words(key):
    """'Inj_Aux_EngineTemp_Table' -> 'Inj Aux Engine Temp'."""
    text = re.sub(r"_?(Index|Table|Math)$", "", key)
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text.replace("_", " "))
    return re.sub(r"\s+", " ", text).strip()


class Channel:
    """One live value the ECU can send."""

    def __init__(self, entry, scaling=None):
        self.id, self.key = entry["id"], entry["key"]
        scaling = scaling or entry
        self.factor, self.floor = scaling["factor"], bool(scaling.get("floor"))
        self.decimals = entry.get("decimals", 0 if self.factor >= 1 else len(("%g" % self.factor).partition(".")[2]))
        self.minimum, self.maximum = entry.get("min"), entry.get("max")
        self.group, self.order = entry.get("group", 99), entry.get("order", 9999)
        self.shown_by_default = bool(entry.get("visible"))
        self._theirs = fueltech_names()["channels"].get(self.key)         # FT Manager's own name for it, if it has one
        self._label = _OUR_NAMES.get(self.key) or self._theirs or _CHANNEL_NAMES.get(self.key) or _words(self.key)
        self.unit = _UNIT_SPELLINGS.get(entry.get("unit", ""), entry.get("unit", ""))
        # FT Manager's own list of what to display switches this channel off (or does not have it at all)
        self.hidden = not entry.get("enabled", False)

    @property
    def label(self):
        """What the channel is called, in the language of the request."""
        return tr(self._label)

    @property
    def names(self):
        """What the channel is called in each language the page is said in, as FT Manager's program calls it (and
        this project where it says nothing): not always alike, so that it is found by any of them. Where this project
        calls it otherwise than FT Manager, in English or in a translation, it is found by FT Manager's words too."""
        said = []
        for name in dict.fromkeys([self._label, self._theirs or self._label]):
            said.append(name)
            for code in i18n.LANGUAGES:
                if code != "en":
                    said += [i18n.words(code).get(name, name), i18n.fueltech(code).get(name, name)]
        return list(dict.fromkeys(said))

    def value(self, raw):
        """The raw 16-bit number from the ECU, in this channel's unit."""
        if self.floor and raw < 0:
            return 0.0
        return raw * self.factor

    def describe(self):
        return {"id": self.id, "key": self.key, "label": self.label, "names": self.names, "unit": self.unit,
                "decimals": self.decimals, "min": self.minimum, "max": self.maximum, "group": self.group, "order": self.order,
                "shown_by_default": self.shown_by_default, "hidden": self.hidden}


class TableKind:
    """One table of a map: its parameter number on the wire, its place in a map file, its scaling."""

    def __init__(self, parameter, entry):
        self.parameter, self.key, self.path = parameter, entry["key"], entry["path"]
        self.row_scale, self.column_scale, self.value_scale = entry["rows"], entry["columns"], entry["values"]
        main = _MAIN_TABLES.get(parameter)
        # The six main tables have plain titles of our own. Any other table is called what FT Manager calls the entry
        # of its menu that shows it (data/table_names.json and data/screens.json, generated from its code); one that
        # FT Manager shows through no entry of its own by a name of ours; failing all that by its internal name.
        from . import screens                               # it needs this module in turn
        screen = _load("table_names.json")["tables"].get(str(parameter))
        said = screens.table_facts(self.path)
        self._title = main[0] if main else screen["name"] if screen else said.get("name") or _OUR_TITLES.get(self.key) \
            or _words(self.path.split("/")[-1])
        self._told = []                     # what tells it apart from tables of its feature called the same (_tell_apart)
        self.row_channel, self.column_channel = (main[1], main[2]) if main else (None, None)
        self.row_unit = "rpm" if main else ""
        self.column_unit, self.value_unit = (main[3], main[4]) if main else ("", "")
        # what its rows, columns and cells are, in FT Manager's words (a one-row table has no rows to name)
        self._names = tuple(said.get(axis, {}).get("name", "") for axis in ("rows", "columns", "cells"))
        if not main and said:
            self.row_unit, self.column_unit, self.value_unit = (said.get(axis, {}).get("unit", "") for axis in ("rows", "columns", "cells"))
            self.row_channel, self.column_channel = (AXIS_CHANNELS.get(said.get(axis, {}).get("kind"))
                                                     for axis in ("rows", "columns"))
            if self.column_channel is None:         # (a kind of axis that does not tell: by the entry that shows it)
                self.column_channel = next((ENTRY_CHANNELS[entry] for entry in said.get("entries", [])
                                            if entry in ENTRY_CHANNELS), None)
        if parameter in _TABLE_UNITS:
            self.row_unit, self.column_unit, self.value_unit = _TABLE_UNITS[parameter]
        if parameter in _TABLE_NAMES:
            self._names = _TABLE_NAMES[parameter]
        self._section = {"InjTables": "Fuel", "IgnTables": "Ignition", "FuncTables": "Functions"}.get(
            self.path.split("/")[0], "Other")
        self.decimals = len(str(self.value_scale)) - 1
        # where FT Manager's menu puts it: the item (a feature, such as traction control) and that item's menu
        names = fueltech_names()
        item = names["parameters"].get(str(parameter))
        self.placed_by_name = False
        if item is None or item not in _groups():
            item = next((home for pattern, home in PLACED_BY_NAME if re.search(pattern, self.key)), None)
            self.placed_by_name = item is not None
        self.bundle = item
        self._bundle_name = names["menu_items"][item] if item else "Not grouped"
        self._group_name = _groups()[item] if item else "Other"

    # What is said of it is kept in English (FT Manager's words and ours) and said in the language of the request.
    title = property(lambda self: tr(self._title) + (" (%s)" % ", ".join(tr(part) for part in self._told) if self._told else ""))
    row_name = property(lambda self: tr(self._names[0]))
    column_name = property(lambda self: tr(self._names[1]))
    value_name = property(lambda self: tr(self._names[2]))
    section = property(lambda self: tr(self._section))
    bundle_name = property(lambda self: tr(self._bundle_name))
    group_name = property(lambda self: tr(self._group_name))


# FT Manager's own list gives these tables no menu item; they are put with the feature their name says they
# belong to. (pattern on the table's internal name, menu item)
PLACED_BY_NAME = [
    (r"^Inj_(Fast|Decay)InjectPulse", "SEC_ITEM_MAPINJ_FASTINJDECAY"),
    (r"^Inj_Main_(MAP|TPS)_Table[AB]_Legacy$", "SEC_ITEM_MAPINJ_MAIN"),
    (r"^Inj_(Tps_Lambda|LambdaLimits|Lambda_)", "SEC_ITEM_MAPINJ_LAMBDACLOSEDLOOP"),
    (r"^Gear_Change_Enrichment", "SEC_ITEM_MAPINJ_GEARCHANGE"),
    (r"^Gear_Change_Retard", "SEC_ITEM_MAPIGN_GEARCHANGE"),
    (r"^(Inj_ProN|Ign_ProN|ProN_|ProNitro_)", "SEC_ITEM_ADJCMP_PRONITRO"),
    (r"^Nitro_PWMBased", "SEC_ITEM_ADJCMP_NOXCTRL"),
    (r"^Nitro2_PWMBased", "SEC_ITEM_ADJCMP_NOXCTRL2"),
    (r"^(Time_|CrkShf_|DrvShf_)", "SEC_ITEM_ADJCMP_TMRBASED"),
    (r"^Two_Step_", "SEC_ITEM_ADJCMP_TWOSTEP"),
    (r"^Wheelie_", "SEC_ITEM_ADJCMP_WHEELIE"),
    (r"^LineLock_", "SEC_ITEM_ADJCMP_LINELOCK"),
    (r"^Ign_MechFuel", "SEC_ITEM_ADJCMP_MECHFUEL"),
    (r"^(ETC_Slew_Control|MaxThrottlePos)", "SEC_ITEM_CFGENG_ETP"),
    (r"^EGate[12]Ctrl_", "SEC_ITEM_ADJCMP_EGATE"),
    (r"^ALS_", "SEC_ITEM_ADJCMP_ALS"),
    (r"^AuxPump_", "SEC_ITEM_ADJCMP_AUXPUMP"),
    (r"^Eletro1_", "SEC_ITEM_ADJCMP_FAN1"),
    (r"^LedBar_", "SEC_ITEM_INTERF_LEDS"),
    (r"^EV_TorquePWMOut", "SEC_ITEM_ELETRIFICATION_POWERTRAIN"),
]

_files = {}
NEWEST = 189                            # the newest map format FT Manager 5.72 knows (the generated files say the same)


def _load(name):
    if name not in _files:
        with open(os.path.join(DATA, name), encoding="utf-8") as fh:
            _files[name] = json.load(fh)
    return _files[name]


def fueltech_names():
    """FT Manager's names for channels and menu items, its menu groups, and the menu item of each parameter."""
    return _load("names.json")


def event_name(number):
    """What FT Manager calls an event an ECU noted in a log (the text its log window lists it by), in the language of
    the request; "Event N" for a number it has no name for, or where its names were made before they held the events."""
    name = fueltech_names().get("events", {}).get(str(int(number)))
    return tr(name) if name else tr("Event %d") % int(number)


def fueltech_help(item):
    """FT Manager's own help page for a feature of its menu, as plain text, in the language of the request (FT Manager
    has every page in English, Spanish and Portuguese; the English one where the other was not made here); None if
    it has none.

    FuelTech's words, unchecked: show them as such.
    """
    found = None
    if lang() != "en" and os.path.exists(os.path.join(DATA, "help_%s.json" % lang())):
        found = _load("help_%s.json" % lang())["features"].get(item)
    found = found or _load("help_en.json")["features"].get(item)
    return found["text"] if found else None


def _group_title(name):
    return re.sub(r"\s+menu$", "", name, flags=re.IGNORECASE)


def _groups():
    """{menu item: the name of the menu it is in}"""
    if "groups" not in _cache:
        _cache["groups"] = {item: _group_title(group["name"]) for group in fueltech_names()["groups"]
                            for item in group["items"]}
    return _cache["groups"]


def group_order():
    """The menus in the order FT Manager lists them, by their names in the language of the request."""
    return [tr(_group_title(group["name"])) for group in fueltech_names()["groups"]] + [tr("Other")]


_cache = {}


def channels(compat):
    """{number: Channel} for an ECU or map of the given map format (compatibility version)."""
    data = _load("measures.json")
    # "older_formats" lists only the formats that scale some channel differently from the newest one (126 to 128,
    # which send lambda in hundredths). A format that is not listed scales like the newest. A format older than any
    # FT Manager has rules for gets the oldest rules there are.
    older = data["older_formats"]
    known = data["newest_format"]
    if str(compat) in older:
        known = compat
    elif older and compat < min(int(number) for number in older):
        known = min(int(number) for number in older)
    if ("channels", known) not in _cache:
        different = older.get(str(known), {})
        _cache[("channels", known)] = {m["id"]: Channel(m, different.get(str(m["id"]))) for m in data["measures"]}
    return _cache[("channels", known)]


def tables(compat):
    """{parameter number: TableKind} for the given map format."""
    data = _load("tables.json")
    newest = data["newest_format"]
    known = newest if compat >= newest else max(int(min(data["older_formats"])), compat)
    if ("tables", known) not in _cache:
        entries = {int(number): entry for number, entry in data["tables"].items()}
        older = data["older_formats"].get(str(known), {})
        for number in older.get("absent", []):
            entries.pop(number, None)
        for number, entry in older.get("different", {}).items():
            entries[int(number)] = entry
        kinds = {number: TableKind(number, entry) for number, entry in sorted(entries.items())}
        _tell_apart(kinds.values())
        _cache[("tables", known)] = kinds
    return _cache[("tables", known)]


# what a part of a table's internal name says about it, where two tables of one feature are shown by the same screen
_TELLS = {"map": "by MAP", "tps": "by TPS", "legacy": "simple mode", "etc": "electronic throttle"}


def _tell_apart(kinds):
    """Where FT Manager shows several tables of one feature on the same screen (the table by MAP or by TPS, the
    simple or the advanced one), they have the same name; each then says in brackets what its own name has
    that the others' do not."""
    shared = {}
    for kind in kinds:
        shared.setdefault((kind.bundle, kind._title), []).append(kind)
    for alike in shared.values():
        if len(alike) < 2:
            continue
        parts = {kind.parameter: [part.lower() for part in kind.key.split("_")] for kind in alike}
        for kind in alike:
            others = [parts[other.parameter] for other in alike if other is not kind]
            own = [part for part in parts[kind.parameter] if not all(part in theirs for theirs in others)]
            if own:
                kind._told = [_TELLS.get(part, part) for part in own]
