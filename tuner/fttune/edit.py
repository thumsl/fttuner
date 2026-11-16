"""Changing a tune: flipping its switches, changing numbers and table cells, and saving the result as a tune file.

A draft is a copy of a tune; the tune it was made from is never touched. What can be changed is kept
narrow on purpose: an on/off setting takes on or off, a number takes a number, a table cell takes a
value the ECU can hold (it is kept at the nearest such value). Settings with named choices cannot
be changed yet, because the names a setting accepts are not known here.

Several cells of a table can be changed in one go (set, add, subtract, multiply, interpolate, smooth),
and the latest change can always be taken back.

A draft is saved in the gzip wrapping FT Manager has always read. Tests hand saved files to
FuelTech's own loader and compare, parameter by parameter, what it would send to an ECU.
Nothing here talks to an ECU.
"""
import gzip
import re
import xml.etree.ElementTree as ET

from . import catalog, mapfile
from .i18n import tr

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")      # one of a setting's named choices, as a tune file writes them

ET.register_namespace("xsi", "http://www.w3.org/2001/XMLSchema-instance")
ET.register_namespace("xsd", "http://www.w3.org/2001/XMLSchema")

_LOWEST, _HIGHEST = -32768, 32767               # a table cell travels as a signed 16-bit number


def _shown(path):
    return " › ".join(path.split("/")[1:] if path.startswith("Config/") else path.split("/"))


def _is_number(text):
    try:
        float(text)
        return True
    except ValueError:
        return False


def _between(axis, first, last, start, end, place):
    """The value at ``place`` on the straight line from ``start`` at ``first`` to ``end`` at ``last``, measured along ``axis``."""
    if first == last:
        return start
    return start + (end - start) * (axis[place] - axis[first]) / (axis[last] - axis[first])


def new_values(table, cells, operation, value=None, along=None):
    """What one operation on several cells of a table makes of them: {(row, column): new value}.

    ``cells`` are (row, column) pairs. ``operation``: "set", "add", "subtract", "multiply" (each with
    ``value``); "put", with ``value`` a list of one number for each cell, in the order the cells are given;
    "interpolate" (see _interpolated for ``along``); "smooth", which moves each chosen cell towards the cells
    above, below, left and right of it. IndexError for a cell the table does not have, ValueError for an
    operation that cannot be done. The table itself is not changed.
    """
    if operation == "put":
        return _put(table, cells, value)
    chosen = []
    for row, column in cells:
        cell = (int(row), int(column))
        if not (0 <= cell[0] < len(table.rows) and 0 <= cell[1] < len(table.columns)):
            raise IndexError(tr("%s has no cell %d, %d") % (table.kind.title, cell[0], cell[1]))
        if cell not in chosen:
            chosen.append(cell)
    now = table.cells
    if operation in ("set", "add", "subtract", "multiply"):
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError({"set": tr("To set, a number is needed"), "add": tr("To add, a number is needed"),
                              "subtract": tr("To subtract, a number is needed"),
                              "multiply": tr("To multiply, a number is needed")}[operation])
        how = {"set": lambda old: number, "add": lambda old: old + number, "subtract": lambda old: old - number,
               "multiply": lambda old: old * number}[operation]
        return {(r, c): how(now[r][c]) for r, c in chosen}
    if operation == "interpolate":
        return _interpolated(table, chosen, along)
    if operation == "smooth":
        new = {}
        for r, c in chosen:
            around = [now[i][j] for i, j in ((r - 1, c), (r + 1, c), (r, c - 1), (r, c + 1))
                      if 0 <= i < len(table.rows) and 0 <= j < len(table.columns)]
            new[(r, c)] = (2 * now[r][c] + sum(around)) / (2 + len(around))
        return new
    raise ValueError("There is no operation called %s" % operation)


def _put(table, cells, values):
    """Each cell its own value: {(row, column): value}. Every cell is named once and has a number of its own."""
    wrong = ValueError(tr("To put values, one number for each cell is needed"))
    cells = [(int(row), int(column)) for row, column in cells]
    if not isinstance(values, (list, tuple)) or len(values) != len(cells) or len(set(cells)) != len(cells):
        raise wrong
    new = {}
    for (row, column), value in zip(cells, values):
        if not (0 <= row < len(table.rows) and 0 <= column < len(table.columns)):
            raise IndexError(tr("%s has no cell %d, %d") % (table.kind.title, row, column))
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
            raise wrong
        new[(row, column)] = float(value)
    return new


def _interpolated(table, chosen, along):
    """New values for the chosen cells, on straight lines measured along the table's real axis values.

    ``along`` "rows": down each column, from its first to its last chosen cell. "columns": the
    same along each row. "both": over the region the chosen cells span, from the four cells at
    its corners (for a region that is one row or one column, the straight line between its ends).
    Only chosen cells get a value; the cells the lines start and end at keep theirs.
    """
    now, new = table.cells, {}
    if along in ("rows", "columns"):
        lines = {}
        for r, c in chosen:
            lines.setdefault(c if along == "rows" else r, []).append(r if along == "rows" else c)
        for line, places in lines.items():
            first, last = min(places), max(places)
            if first == last:
                continue
            for place in places:
                if along == "rows":
                    new[(place, line)] = _between(table.rows, first, last, now[first][line], now[last][line], place)
                else:
                    new[(line, place)] = _between(table.columns, first, last, now[line][first], now[line][last], place)
        if not new:
            raise ValueError(tr("Interpolating needs at least two chosen cells in a line"))
    elif along == "both":
        top, bottom = min(r for r, _ in chosen), max(r for r, _ in chosen)
        left, right = min(c for _, c in chosen), max(c for _, c in chosen)
        if top == bottom and left == right:
            raise ValueError(tr("Interpolating needs at least two chosen cells"))
        for r, c in chosen:
            upper = _between(table.columns, left, right, now[top][left], now[top][right], c)
            lower = _between(table.columns, left, right, now[bottom][left], now[bottom][right], c)
            new[(r, c)] = _between(table.rows, top, bottom, upper, lower, r)
    else:
        raise ValueError(tr("Interpolating goes along the rows, along the columns, or both ways over a region"))
    return new


def saved(tune):
    """A tune as the bytes of a tune file (.ftm) that FT Manager reads."""
    return gzip.compress(b'<?xml version="1.0"?>\n' + ET.tostring(tune._root), mtime=0)


class Draft:
    def __init__(self, tune):
        self.original = tune
        self.revert()

    def revert(self):
        """Throw every change away."""
        self.tune = mapfile.MapFile(self.original.path, text=ET.tostring(self.original._root))
        self._settings, self._cells, self._touched = [], [], set()      # what was touched, in the order it was touched
        self._undo = []                                                 # how to take each change back, the latest last

    # ---- changing ----------------------------------------------------------------------------------

    def set_setting(self, path, value, named=False):
        """Change one stored setting. KeyError if the tune has no such setting, ValueError if it will not take the value.

        A setting with named choices is left alone unless ``named``: which names there are only FuelTech's own
        code knows, so the one who allows it has that code read the result (as is done for an ECU's tune).
        """
        node = self.tune._root.find(path)
        if node is None or len(node):
            raise KeyError(path)
        before, value = (node.text or "").strip(), str(value).strip()
        if before in ("true", "false"):
            if value not in ("true", "false"):
                raise ValueError(tr("%s is either on or off") % _shown(path))
        elif _is_number(before):
            if not _is_number(value):
                raise ValueError(tr("%s takes a number") % _shown(path))
        elif not named:
            raise ValueError(tr("%s has named choices, and which choices it accepts is not known to fttune yet") % _shown(path))
        elif not _NAME.fullmatch(before) or not _NAME.fullmatch(value) or value in ("true", "false"):
            raise ValueError(tr("%s takes one of its named choices (it holds \"%s\" now)") % (_shown(path), before))
        fresh = path not in self._settings
        self._undo.append(("setting", path, node.text, fresh))
        node.text = value
        self.tune._leaves = None                # what the tune remembers of its settings is read again
        self.tune.stamp += 1
        if fresh:
            self._settings.append(path)

    def _cell_nodes(self, kind):
        """{(row value, column value): the place in the file where that cell's number is written}"""
        found = {}
        table = self.tune._root.find(kind.path)
        for item in (table.findall("Tabela/Item") if table is not None else []):
            row_value = float(item.find("Key/double").text)
            for cell in item.findall("Value/*/Item"):
                found[(row_value, float(cell.find("Key/double").text))] = cell.find("Value/double")
        return found

    def _write_cells(self, kind, table, values):
        """Give several cells of one table new values: {(row, column): value}. All of them, or none.

        Returns the values they are kept at (the nearest ones the ECU can hold).
        """
        nodes, steps = self._cell_nodes(kind), {}
        for (row, column), value in values.items():
            if not (0 <= row < len(table.rows) and 0 <= column < len(table.columns)) or \
                    (table.rows[row], table.columns[column]) not in nodes:
                raise IndexError(tr("%s has no cell %d, %d") % (kind.title, row, column))
            step = int(round(float(value) * kind.value_scale))
            if not _LOWEST <= step <= _HIGHEST:
                raise ValueError(tr("%s holds values from %g to %g") % (kind.title, _LOWEST / kind.value_scale,
                                                                       _HIGHEST / kind.value_scale))
            steps[(row, column)] = step
        was, fresh = {}, []
        for (row, column), step in steps.items():
            node = nodes[(table.rows[row], table.columns[column])]
            if float(node.text) == step / kind.value_scale:
                continue                                    # it has that value already: the file is left as it is
            was[(row, column)] = node.text
            node.text = "%.10g" % (step / kind.value_scale)
            if (kind.parameter, row, column) not in self._touched:
                self._touched.add((kind.parameter, row, column))
                self._cells.append((kind.parameter, row, column))
                fresh.append((kind.parameter, row, column))
        if was:
            self.tune._tables.pop(kind.parameter, None)     # read again from the changed file
            self._undo.append(("cells", kind.parameter, was, fresh))
        return {cell: step / kind.value_scale for cell, step in steps.items()}

    def set_cell(self, parameter, row, column, value):
        """Change one cell of a table; returns the value it is kept at (the nearest one the ECU can hold).

        KeyError if the tune has no such table, IndexError if the table has no such cell, ValueError
        if the ECU cannot hold the value.
        """
        kind = catalog.tables(self.tune.compat)[parameter]
        table = self.tune.table(parameter)
        return self._write_cells(kind, table, {(int(row), int(column)): value})[(int(row), int(column))]

    def apply(self, parameter, cells, operation, value=None, along=None):
        """Do one thing to several cells of a table at once (see new_values); returns how many cells it was done to.

        Either every cell is changed or, if one result would not fit, none (ValueError). KeyError and
        IndexError as for set_cell. All of it is one change to take back.
        """
        kind = catalog.tables(self.tune.compat)[parameter]
        table = self.tune.table(parameter)
        new = new_values(table, cells, operation, value, along)
        self._write_cells(kind, table, new)
        return len(new)

    # ---- taking a change back ----------------------------------------------------------------------------

    @property
    def undo_count(self):
        """How many changes can be taken back."""
        return len(self._undo)

    def undo(self):
        """Take the latest change back, whole. Says what it was, or None if there was nothing to take back."""
        if not self._undo:
            return None
        entry = self._undo.pop()
        if entry[0] == "setting":
            _, path, was, fresh = entry
            self.tune._root.find(path).text = was
            self.tune._leaves = None
            self.tune.stamp += 1
            if fresh:
                self._settings.remove(path)
            return {"kind": "setting", "what": _shown(path), "path": path}
        _, parameter, was, fresh = entry
        kind = catalog.tables(self.tune.compat)[parameter]
        table, nodes = self.tune.table(parameter), self._cell_nodes(kind)
        for (row, column), written in was.items():
            nodes[(table.rows[row], table.columns[column])].text = written
        for cell in fresh:
            self._touched.discard(cell)
            self._cells.remove(cell)
        self.tune._tables.pop(parameter, None)
        return {"kind": "cells", "what": kind.title, "parameter": parameter, "cells": len(was)}

    # ---- what was changed, and saving it -----------------------------------------------------------------

    def changes(self):
        """Every difference from the tune the draft was made from, in the order it was made."""
        found = []
        for path in self._settings:
            before, after = self.original.setting(path), self.tune.setting(path)
            if before != after:
                found.append({"kind": "setting", "what": _shown(path), "path": path, "before": before, "after": after})
        for parameter, row, column in self._cells:
            before = self.original.table(parameter).cells[row][column]
            now = self.tune.table(parameter)
            after = now.cells[row][column]
            if before != after:
                found.append({"kind": "cell", "what": now.kind.title, "parameter": parameter, "row": row, "column": column,
                              "row_value": now.rows[row], "column_value": now.columns[column],
                              "before": before, "after": after})
        return found

    def save(self):
        """The draft as the bytes of a tune file (.ftm) that FT Manager reads."""
        return saved(self.tune)


def _harness():
    """FuelTech's own code, if it can be run on this computer (the flasher's harness and dotnet); else None."""
    import importlib.util
    import os
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools", "fueltech.py")
    if not os.path.exists(path):
        return None
    spec = importlib.util.spec_from_file_location("fttune_fueltech_harness", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module if module.available() else None


def check_with_fueltech(draft):
    """Have FuelTech's own loader read the draft as a saved file, and say what comes of it.

    ``differs``: what an ECU would be sent differently from the original tune (it should be just what
    was changed). ``fix_up_would_alter``: what FT Manager's own tidying-up before a write
    (Adjust.FixAllFunctions) would change in the edited tune and did not change in the original; a
    sign that the edit left something FT Manager considers inconsistent.
    ``checked`` is False, with the reason, where FuelTech's code cannot be run or cannot read the original.
    """
    import os
    import shutil
    import tempfile
    harness = _harness()
    if harness is None:
        return {"checked": False, "summary": tr("FuelTech's own code cannot be run on this computer, so only fttune's "
                                                "own checks were made."), "differs": [], "fix_up_would_alter": []}
    folder = tempfile.mkdtemp(prefix="fttune-check-")
    try:
        saved, original = os.path.join(folder, "edited.ftm"), os.path.join(folder, "original.ftm")
        with open(saved, "wb") as fh:
            fh.write(draft.save())
        with open(original, "wb") as fh:
            fh.write(Draft(draft.original).save())
        ask = lambda path, fix: {"op": "adjust_buffers_from_file", "path": path, "parameters": "all", "fix": fix}
        answers = harness.run([ask(original, False), ask(saved, False), ask(original, True), ask(saved, True)])
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    if any("exception" in answer for answer in answers):
        return {"checked": False, "summary": tr("FuelTech's own loader could not read the file: %s")
                                             % next(a["exception"] for a in answers if "exception" in a)[:160],
                "differs": [], "fix_up_would_alter": []}
    before, after, before_fixed, after_fixed = (answer["result"] for answer in answers)
    kinds = catalog.tables(draft.tune.compat)

    def named(keys):
        return [kinds[int(key)].title if int(key) in kinds else tr("settings block %d") % int(key) for key in sorted(keys, key=int)]

    differs = [key for key in before if key != "compat" and before[key] != after.get(key)]
    altered = [key for key in after if key != "compat" and after[key] != after_fixed.get(key)
               and before.get(key) == before_fixed.get(key)]
    summary = (tr("FuelTech's own loader reads the saved file; an ECU would be sent %d parameter differently from the "
                  "original") if len(differs) == 1 else
               tr("FuelTech's own loader reads the saved file; an ECU would be sent %d parameters differently from the "
                  "original")) % len(differs)
    summary += tr(". FT Manager's own tidying-up before a write would change %d more.") % len(altered) if altered else \
        tr(", and FT Manager's own tidying-up before a write would change nothing more.")
    return {"checked": True, "summary": summary, "differs": named(differs), "fix_up_would_alter": named(altered)}
