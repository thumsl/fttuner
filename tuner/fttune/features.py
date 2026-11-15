"""Which features of a tune are switched on, and which of its tables are in use.

FT Manager decides in its screens what to show for a tune; that code cannot be read. The
switches themselves are in every map file, under names that say what they are for. Each rule
below names one such setting and the feature (FT Manager's menu item) or the tables it governs.
Every answer carries the setting it rests on, so it can be checked against the ECU's screen.

The rules are ours, made from FuelTech's names; FuelTech's code was not consulted for them.
Only map files hold the settings so far: they are not read from an ECU yet.
"""
import re

from . import catalog
from .i18n import tr

# feature (menu item) -> the settings that switch it on; it is on if any of them is
SWITCHES = {
    "SEC_ITEM_ADJCMP_TRACTIONCTRL": ["Config/TractionCtrlFlags/Enabled"],
    "SEC_ITEM_ADJCMP_WASTEGATE": ["Config/WstgtFlags/Enabled"],
    "SEC_ITEM_ADJCMP_WASTEGATE2": ["Config/Wstgt2Flags/Enabled"],
    "SEC_ITEM_ADJCMP_EGATE": ["Config/EGateCtrl_Flags/Enabled"],
    "SEC_ITEM_ADJCMP_AUTOGEARBOX": ["Config/AutoGearboxFlags/Enabled"],
    "SEC_ITEM_ADJCMP_LOCKUP": ["Config/LockupFlags/Enabled"],
    # (Idle control has no such switch: IdleFlags/IdleEnabled is FT Manager's "idle by timing", one way of several.)
    "SEC_ITEM_MAPINJ_LAMBDACLOSEDLOOP": ["Config/AuxOutFlags/LambdaClosedLoop_EN"],
    "SEC_ITEM_ADJCMP_PRONITRO": ["Config/ProNitroFlags/Enabled"],
    "SEC_ITEM_ADJCMP_FLEXFUEL": ["Config/AuxOutFlags4/FlexFuel_En"],
    "SEC_ITEM_ADJCMP_MECHFUEL": ["Config/AuxOutFlags4/MechFuel_En"],
    "SEC_ITEM_ADJCMP_VVTI": ["Config/AuxOutFlags4/VVTI_En"],
    "SEC_ITEM_ADJCMP_MAF": ["Config/AuxOutFlags7/MAFCtrl_EN"],
    "SEC_ITEM_ADJCMP_HARDCUT": ["Config/EngineFlags/HardCut_Enabled"],
    "SEC_ITEM_ADJCMP_LINELOCK": ["Config/AuxOutFlags3/LineLock_EN"],
    "SEC_ITEM_ADJCMP_NOXCTRL": ["Config/AuxOutFlags/NITRO_Mode"],
    "SEC_ITEM_ADJCMP_PROGOUT": ["Config/AuxOutFlags/BOOST_Mode"],
    "SEC_ITEM_ADJCMP_TWOSTEP": ["Config/LaunchControlFlags/TwoStepEnabled"],
    "SEC_ITEM_ADJCMP_THREESTEP": ["Config/LaunchControlFlags/ThreeStepEnabled"],
    "SEC_ITEM_ADJCMP_BURNOUT": ["Config/LaunchControlFlags/BurnoutEnabled"],
    "SEC_ITEM_ADJCMP_TIMEBASEDOUT": ["Config/AuxOutFlags2/TimeBasedOutput_EN"],
    "SEC_ITEM_ADJCMP_TMRBASED": ["Config/AuxOutFlags/TimeBasedRetard_EN", "Config/AuxOutFlags/TimeBasedEnrich_EN",
                                 "Config/AuxOutFlags/CrankShaftTimeBasedRetard_EN",
                                 "Config/AuxOutFlags/DriveShaftTimeBasedRetard_EN",
                                 "Config/AuxOutFlags/DriveShaftTimeBasedRevLimiter_EN"],
    "SEC_ITEM_ADJCMP_WHEELIE": ["Config/AuxOutFlags2/Wheelie_RetardStage_EN", "Config/AuxOutFlags2/Wheelie_CutStage_EN"],
}

# tables whose use depends on a choice in the tune:
# (pattern on the table's internal name, the setting, values with which it is in use, values with which it is not)
TABLE_RULES = [
    (r"^Inj_Main_MAP_Table[AB]", "Config/EngineFlags/MainMap", ("MAP",), ("TPS",)),
    (r"^Inj_Main_TPS_Table[AB]", "Config/EngineFlags/MainMap", ("TPS",), ("MAP",)),
    (r"^Inj_Main_(MAP|TPS)_TableB", "Config/EngineFlags/BankB_Enabled", ("true",), ("false",)),
    (r"^Inj_Main_(MAP|TPS)_Table[AB]$", "Config/EditionModeFlags/InjTableMode", ("Avancado",), ("Simples",)),
    (r"^Inj_.*_Legacy$", "Config/EditionModeFlags/InjTableMode", ("Simples",), ("Avancado",)),
    (r"^Ign_.*_Legacy$", "Config/EditionModeFlags/IgnTableMode", ("Simples",), ("Avancado",)),
]

# feature -> which settings (children of Config, by the start of their name) belong on its page
SETTINGS_OF = {
    "SEC_ITEM_ADJCMP_TRACTIONCTRL": r"^TractionCtrl",
    "SEC_ITEM_ADJCMP_WASTEGATE": r"^Wstgt(Flags$|_)",
    "SEC_ITEM_ADJCMP_WASTEGATE2": r"^Wstgt2",
    "SEC_ITEM_ADJCMP_EGATE": r"^EGate",
    "SEC_ITEM_ADJCMP_AUTOGEARBOX": r"^AutoGearbox",
    "SEC_ITEM_ADJCMP_LOCKUP": r"^Lockup",
    "SEC_ITEM_ADJCMP_IDLECTRL": r"^(Idle|AuxOutIdle)",
    "SEC_ITEM_MAPINJ_LAMBDACLOSEDLOOP": r"^LambdaClosedLoop",
    "SEC_ITEM_ADJCMP_PRONITRO": r"^ProNitro",
    "SEC_ITEM_ADJCMP_TWOSTEP": r"^TwoStep",
    "SEC_ITEM_ADJCMP_THREESTEP": r"^ThreeStep",
    "SEC_ITEM_ADJCMP_BURNOUT": r"^Burnout",
    "SEC_ITEM_ADJCMP_WHEELIE": r"^Wheelie",
    "SEC_ITEM_ADJCMP_VVTI": r"^VVTI",
    "SEC_ITEM_ADJCMP_MECHFUEL": r"^MechFuel",
    "SEC_ITEM_ADJCMP_HARDCUT": r"^HardCut",
    "SEC_ITEM_ADJCMP_LINELOCK": r"^LineLock",
    "SEC_ITEM_ADJCMP_TIMEBASEDOUT": r"^TimeBasedOutput",
    "SEC_ITEM_ALERTS": r"^Alertas",
}

def _switch_labels():
    """Readable names for switches, where a feature has more than one, in the language of this request. They are
    ours: FuelTech's files do not say what FT Manager calls a setting on its screens. A feature's only switch is
    named after the feature itself."""
    return {
        "Config/AuxOutFlags/TimeBasedRetard_EN": tr("Time based timing retard enabled"),
        "Config/AuxOutFlags/TimeBasedEnrich_EN": tr("Time based enrichment enabled"),
        "Config/AuxOutFlags/CrankShaftTimeBasedRetard_EN": tr("Crankshaft time based retard enabled"),
        "Config/AuxOutFlags/DriveShaftTimeBasedRetard_EN": tr("Driveshaft time based retard enabled"),
        "Config/AuxOutFlags/DriveShaftTimeBasedRevLimiter_EN": tr("Driveshaft time based rev limiter enabled"),
        "Config/AuxOutFlags2/Wheelie_RetardStage_EN": tr("Wheelie retard stage enabled"),
        "Config/AuxOutFlags2/Wheelie_CutStage_EN": tr("Wheelie cut stage enabled"),
    }


_OFF = ("false", "disabled")


def _switch_label(item, path):
    labels = _switch_labels()
    if path in labels:
        return labels[path]
    name = catalog.fueltech_names()["menu_items"].get(item, "")         # FT Manager's own, which it says in other languages
    return (tr("%s mode") if path.endswith("_Mode") else tr("%s enabled")) % tr(name) if name else None


def _shown(path):
    """'Config/IdleFlags/IdleEnabled' the way it is shown: 'IdleFlags › IdleEnabled'."""
    return " › ".join(path.split("/")[1:] if path.startswith("Config/") else path.split("/"))


def every_setting_named():
    """Every place in a map file that a rule above reads."""
    return sorted({path for paths in SWITCHES.values() for path in paths} | {rule[1] for rule in TABLE_RULES})


def feature(tune, item):
    """Whether a feature is switched on in this tune: {"on", "settings": [...]}; None if that is not known."""
    read = [(path, tune.setting(path)) for path in SWITCHES.get(item, [])]
    read = [(path, value) for path, value in read if value is not None]
    if not read:
        return None
    return {"on": any(value.lower() not in _OFF for _, value in read),
            "settings": [{"setting": _shown(path), "value": value} for path, value in read]}


def table(tune, kind):
    """Whether a table is in use in this tune: {"in_use", "why"}; None if no rule says anything about it."""
    known = False
    state = feature(tune, kind.bundle) if kind.bundle else None
    if state is not None:
        if not state["on"]:
            rests_on = ", ".join(tr("%s is %s") % (s["setting"], s["value"]) for s in state["settings"][:2])
            more = tr(" and %d more") % (len(state["settings"]) - 2) if len(state["settings"]) > 2 else ""
            return {"in_use": False,
                    "why": tr("%s is switched off in this tune (%s%s).") % (kind.bundle_name, rests_on, more)}
        known = True
    for pattern, path, used_with, unused_with in TABLE_RULES:
        if not re.search(pattern, kind.key):
            continue
        value = tune.setting(path)
        if value in unused_with:
            return {"in_use": False, "why": tr("Not used by this tune: %s is %s.") % (_shown(path), value)}
        known = known or value in used_with
    return {"in_use": True, "why": None} if known else None


def table_by_choice(tune, kind):
    """The same for the tables that hang on a choice of the tune only (by MAP or by TPS, bank B, simple or advanced):
    {"in_use", "why"}; None if no such choice says anything about the table."""
    known = False
    for pattern, path, used_with, unused_with in TABLE_RULES:
        if not re.search(pattern, kind.key):
            continue
        value = tune.setting(path)
        if value in unused_with:
            return {"in_use": False, "why": tr("Not used by this tune: %s is %s.") % (_shown(path), value)}
        known = known or value in used_with
    return {"in_use": True, "why": None} if known else None


def settings(tune, item):
    """The settings that belong to a feature, as [{"setting", "value"}]: its switches first, then the rest."""
    listed, seen = [], set()
    for path in SWITCHES.get(item, []):
        value = tune.setting(path)
        if value is not None:
            entry = {"setting": _shown(path), "value": value, "path": path}
            if _switch_label(item, path):
                entry["label"] = _switch_label(item, path)
            listed.append(entry)
            seen.add(_shown(path))
    wanted = SETTINGS_OF.get(item)
    if wanted:
        for place, value in tune.settings_under("Config", lambda name: re.search(wanted, name) is not None):
            shown = _shown(place)
            if shown not in seen:
                listed.append({"setting": shown, "value": value, "path": "Config/" + place})
                seen.add(shown)
    return listed


def bundles(compat, tune=None):
    """Every feature that has tables in this map format: key, name, menu, how many tables, and whether it is on."""
    found = {}
    for kind in catalog.tables(compat).values():
        entry = found.setdefault(kind.bundle or "", {"key": kind.bundle, "name": kind.bundle_name,
                                                     "group": kind.group_name, "tables": 0})
        entry["tables"] += 1
    order = {name: index for index, name in enumerate(catalog.group_order())}
    for entry in found.values():
        state = feature(tune, entry["key"]) if tune is not None and entry["key"] else None
        entry["on"] = None if state is None else state["on"]
        entry["settings"] = tune is not None and (entry["key"] in SWITCHES or entry["key"] in SETTINGS_OF)
        entry["help"] = bool(entry["key"]) and catalog.fueltech_help(entry["key"]) is not None
    # menu by menu as FT Manager orders them; within a menu by name, what is switched off last
    return sorted(found.values(), key=lambda entry: (order.get(entry["group"], len(order)), entry["on"] is False,
                                                     entry["name"]))
