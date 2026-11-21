"""An ECU's tune kept on this computer while the ECU is away, and what sets two tunes apart.

While an ECU is connected, a change to its tune goes to the ECU as it is made (onunit.py). When the ECU goes away
(the cable, the ignition) its tune stays on show as fttune last knew it, and can be changed further. That copy, and
the changes made to it, are kept in a folder per ECU and map slot, so that closing fttune loses none of it. When the
ECU is back, what the copy holds and the ECU does not is sorted into three groups: changed here while it was away;
changed before that in the ECU's working memory and gone with it; changed on the ECU meanwhile.

Nothing here writes to an ECU: the session writes what a person chose, the way it writes any change (session.py).
"""
import json
import os
import time

from . import catalog, edit, layout, mapfile, tidy

GROUPS = ("mine", "lost", "theirs")     # changed here while away; lost with the working memory; changed on the ECU


def alike(a, b):
    """Whether two settings' texts say the same: the same text, or the same number written another way."""
    if a == b:
        return True
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return False


def same(kind, a, b):
    """Whether two values of a table's cell are one value to the ECU: less than half a step of its scale apart."""
    return abs(float(a) - float(b)) * kind.value_scale < 0.5


def _same_axis(a, b):
    return len(a) == len(b) and all(abs(x - y) < 1e-6 for x, y in zip(a, b))


def cells_apart(kind, ours, theirs):
    """The cells in which two versions of one table differ: {(row, column): (ours, theirs)}. None where their rows or
    columns are not the same: then a cell of one is not a cell of the other."""
    if not _same_axis(ours.rows, theirs.rows) or not _same_axis(ours.columns, theirs.columns):
        return None
    return {(r, c): (a, b) for r, (mine, other) in enumerate(zip(ours.cells, theirs.cells))
            for c, (a, b) in enumerate(zip(mine, other)) if not same(kind, a, b)}


def _held(lay, place):
    """Whether an ECU keeps this setting, in a way fttune reproduces exactly (only such a setting is compared)."""
    try:
        entry = lay.setting(place)[1]
    except layout.Unknown:
        return False
    return entry is not None and entry.get("exact", True) and not entry.get("doubt")


def apart(ours, theirs, their_table=None, skip=()):
    """What sets tune ``ours`` apart from tune ``theirs``, both of one map format: {"cells": {parameter: {(row,
    column): (ours, theirs)}}, "axes": [the parameters of tables whose rows or columns differ], "settings": {place:
    (ours, theirs)}}. Only what an ECU of that format keeps is compared, and of its settings those fttune
    reproduces exactly but for ``skip`` (places). ``their_table(kind)`` gives a table of theirs where it is known
    better than ``theirs`` has it (an ECU's, as it was last written), or None to take it from ``theirs``."""
    found = {"cells": {}, "axes": [], "settings": {}}
    for parameter, kind in catalog.tables(theirs.compat).items():
        mine = ours.table(parameter)
        other = their_table(kind) if their_table is not None else None
        if other is None:
            other = theirs.table(parameter)
        if mine is None or other is None or mine.empty or other.empty:
            continue                            # a table one of them does not have is nothing to change cell by cell
        cells = cells_apart(kind, mine, other)
        if cells is None:
            found["axes"].append(parameter)
        elif cells:
            found["cells"][parameter] = cells
    lay = layout._load(theirs.compat)
    here, there = layout._values(ours), layout._values(theirs)
    skip = {layout.canonical(place) for place in skip}
    for place, text in here.items():
        if place in there and place not in skip and not alike(text, there[place]) and _held(lay, place):
            found["settings"][place] = (text, there[place])
    return found


def with_cells(tune, cells):
    """A tune like ``tune`` but for these cells, each {"parameter", "row", "column", "after"} as a list of changes
    has them. ``tune`` itself is left as it is. A cell the tune has no place for is left out."""
    draft = edit.Draft(tune)
    put(draft, cells)
    return draft.tune


def put(draft, changes):
    """Make a list of changes (edit.Draft.changes, onunit.Changes.changes) to a draft: each setting and each table's
    cells get their "after". What the draft's tune has no place for, or does not take, is left out."""
    kinds, by_table = catalog.tables(draft.tune.compat), {}
    for change in changes:
        if change.get("kind") == "setting":
            try:
                draft.set_setting(change["path"], change["after"], named=True)
            except (KeyError, ValueError, SyntaxError):
                continue
        elif "parameter" in change:
            by_table.setdefault(int(change["parameter"]), {})[(int(change["row"]), int(change["column"]))] = change["after"]
    for parameter, values in by_table.items():
        kind, table = kinds.get(parameter), draft.tune.table(parameter)
        if kind is None or table is None:
            continue
        try:
            draft._write_cells(kind, table, values)
        except (IndexError, ValueError):
            continue


def unsaved_of(changes):
    """What a list of changes held before them, by what was changed: {("cell", parameter, row, column) or ("setting",
    place): the value before}."""
    found = {}
    for change in changes:
        if change.get("kind") == "setting":
            found[("setting", layout.canonical(change["path"]))] = change["before"]
        elif "parameter" in change:
            found[("cell", int(change["parameter"]), int(change["row"]), int(change["column"]))] = change["before"]
    return found


class Copy:
    """One ECU's tune as fttune last knew it, and the changes made to it since the ECU went away."""

    def __init__(self, name, slot, base, unsaved=None, seen=None, facts=None):
        self.name, self.slot = name, slot           # the ECU as its journal is called (its serial number); its map slot, from 0
        self.base = base                            # its tune as last known: what "changed since" is counted from
        self.compat = base.compat
        # what was only in the ECU's working memory then, and what it held before that (unsaved_of): gone with the
        # ignition unless it was saved
        self.unsaved = dict(unsaved or {})
        self.seen = seen or time.time()             # when the ECU was last there
        self.facts = dict(facts or {})              # what is said of the ECU while it is away: its product, its firmware
        self.draft = edit.Draft(base)               # the tune on show while it is away, with the changes made to it
        self.met = False                            # whether it was held against the ECU since the ECU came back
        self.waiting = False                        # the ECU is back, and a person has yet to say what becomes of it
        self.asked = 0                              # how often that was asked: the page lays its sheet out once for each

    def changes(self):
        """What was changed since the ECU went away (edit.Draft.changes)."""
        return self.draft.changes()

    def sorted(self, ecu, their_table=None, skip=()):
        """What sets the copy, with its changes, apart from the ECU's tune as it is now (``ecu``; ``their_table`` and
        ``skip`` as for apart): ({group: {"cells": {parameter: {(row, column): (wanted, the ECU's, as last known)}},
        "settings": {place: (wanted, the ECU's, as last known)}}}, [the parameters of tables whose axes differ]).
        "mine": changed here since the ECU went away. "lost": changed before that in the ECU's working memory,
        which holds what it held before again. "theirs": anything else, changed on the ECU meanwhile."""
        found = apart(self.draft.tune, ecu, their_table, skip)
        groups = {group: {"cells": {}, "settings": {}} for group in GROUPS}
        kinds = catalog.tables(self.compat)
        for parameter, cells in found["cells"].items():
            kind, known = kinds[parameter], self.base.table(parameter)
            for (row, column), (wanted, theirs) in cells.items():
                was = known.cells[row][column] if known is not None and row < len(known.rows) and column < len(known.columns) else wanted
                before = self.unsaved.get(("cell", parameter, row, column))
                group = "mine" if not same(kind, wanted, was) else \
                    "lost" if before is not None and same(kind, theirs, before) else "theirs"
                groups[group]["cells"].setdefault(parameter, {})[(row, column)] = (wanted, theirs, was)
        known = layout._values(self.base)
        for place, (wanted, theirs) in found["settings"].items():
            was = known.get(place, wanted)
            before = self.unsaved.get(("setting", place))
            group = "mine" if not alike(wanted, was) else "lost" if before is not None and alike(theirs, before) else "theirs"
            groups[group]["settings"][place] = (wanted, theirs, was)
        return groups, found["axes"]


# ---- kept in a folder: <ECU>-map<N>.ftm, the tune as last known, and <ECU>-map<N>.json, what was changed since ----

def _stem(folder, name, slot):
    return os.path.join(folder, "%s-map%d" % (name, slot + 1))


def _write(path, data):
    with open(path + ".new", "wb") as fh:
        fh.write(data)
    os.replace(path + ".new", path)


def keep(folder, copy, whole=True):
    """Write a copy into the folder. Its tune only when ``whole``, or when it is not there yet: it does not change
    while the ECU is away, and the changes made meanwhile are small. Says whether it could be written."""
    stem = _stem(folder, copy.name, copy.slot)
    said = {"unit": copy.name, "slot": copy.slot + 1, "format": copy.compat, "seen": copy.seen, "facts": copy.facts,
            "unsaved": [list(key) + [before] for key, before in copy.unsaved.items()], "changes": copy.changes()}
    try:
        os.makedirs(folder, exist_ok=True)
        if whole or not os.path.exists(stem + ".ftm"):
            _write(stem + ".ftm", edit.saved(copy.base))
        _write(stem + ".json", json.dumps(said, indent=0).encode())
    except OSError:
        return False
    return True


def kept(folder, name=None, slot=None):
    """The copy kept in the folder for this ECU and map slot; with no ECU named, the one of the ECU seen last. None
    where there is none that can be read."""
    try:
        listed = [entry for entry in os.listdir(folder) if entry.endswith(".json")]
    except OSError:
        return None
    found = []
    for entry in listed:
        try:
            with open(os.path.join(folder, entry)) as fh:
                said = json.load(fh)
            which = (str(said["unit"]), int(said["slot"]) - 1, float(said["seen"]))
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if name is None or which[:2] == (name, slot):
            found.append((which[2], which, said))
    if not found:
        return None
    _, (name, slot, seen), said = max(found, key=lambda entry: entry[0])
    try:
        base = mapfile.MapFile(_stem(folder, name, slot) + ".ftm")
        base.as_loaded = tidy.leaves_as_is(base)        # as when it was read out of the ECU (sending.read_settings)
        unsaved = {tuple(entry[:-1]): entry[-1] for entry in said.get("unsaved") or []}
        copy = Copy(name, slot, base, unsaved, seen, said.get("facts"))
        put(copy.draft, said.get("changes") or [])
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return None
    return copy


def forget(folder, name, slot):
    """Take the copy kept for this ECU and map slot out of the folder."""
    for ending in (".json", ".ftm"):
        try:
            os.remove(_stem(folder, name, slot) + ending)
        except OSError:
            pass
