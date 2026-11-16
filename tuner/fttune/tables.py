"""A table of a map: how the ECU sends it, and where on it the engine currently is.

The layout on the wire and the scaling follow FT Manager's map converters
(Converter_*.EcuTableSetData and BufferToMatriz); tests compare against them.
"""
import bisect
import math

from .i18n import tr


class Table:
    def __init__(self, kind, rows, columns, cells):
        self.kind = kind
        self.rows, self.columns = rows, columns         # axis values, already in their units
        self.cells = cells                              # cells[row][column]

    @property
    def empty(self):
        return not self.rows or not self.columns

    @staticmethod
    def _position(axis, value):
        """Fractional index of ``value`` along ``axis`` (breakpoints, ascending); sticks to the ends."""
        if len(axis) < 2 or value <= axis[0]:
            return 0.0
        if value >= axis[-1]:
            return float(len(axis) - 1)
        upper = bisect.bisect_right(axis, value)
        low, high = axis[upper - 1], axis[upper]
        return upper - 1 + ((value - low) / (high - low) if high != low else 0.0)

    def locate(self, row_value, column_value):
        """Where an operating point falls on the table, as (row, column) with fractions between cells."""
        return self._position(self.rows, row_value), self._position(self.columns, column_value)

    def at(self, row_value, column_value):
        """The table's value at an operating point, interpolated between the four cells around it."""
        r, c = self.locate(row_value, column_value)
        r0, c0 = int(r), int(c)
        r1, c1 = min(r0 + 1, len(self.rows) - 1), min(c0 + 1, len(self.columns) - 1)
        fr, fc = r - r0, c - c0
        top = self.cells[r0][c0] * (1 - fc) + self.cells[r0][c1] * fc
        bottom = self.cells[r1][c0] * (1 - fc) + self.cells[r1][c1] * fc
        return top * (1 - fr) + bottom * fr

    def describe(self):
        kind = self.kind
        return {"parameter": kind.parameter, "key": kind.key, "title": kind.title, "section": kind.section,
                "rows": self.rows, "columns": self.columns, "cells": self.cells, "decimals": kind.decimals,
                "row_unit": kind.row_unit, "column_unit": kind.column_unit, "value_unit": kind.value_unit,
                "row_name": getattr(kind, "row_name", ""), "column_name": getattr(kind, "column_name", ""),
                "value_name": getattr(kind, "value_name", ""),
                "row_channel": kind.row_channel, "column_channel": kind.column_channel}


def decode(kind, data):
    """Turn the answer to a "read parameter" request for a table into rows, columns and cells.

    Byte 0 is the number of rows n, byte 1 the number of columns m. Read as (n+1) x (m+1)
    big-endian signed 16-bit numbers from the very start, the first line holds the column
    values, the first number of each further line the row value, the rest the cells.
    An axis value that was seen before does not get a row or column of its own; like FT
    Manager, the cells are then taken from the first lines and columns of the matrix.
    """
    if data is None or len(data) < 2:
        return Table(kind, [], [], [])
    n, m = data[0], data[1]
    needed = (n + 1) * (m + 1) * 2
    if len(data) < needed:
        raise ValueError(tr("table %s: %d bytes received, %d needed for %d rows of %d") % (kind.key, len(data), needed, n, m))
    number = lambda i, j: int.from_bytes(data[(i * (m + 1) + j) * 2:(i * (m + 1) + j) * 2 + 2], "big", signed=True)
    columns, rows = [], []
    for j in range(1, m + 1):
        value = number(0, j) / kind.column_scale
        if value not in columns:
            columns.append(value)
    for i in range(1, n + 1):
        value = number(i, 0) / kind.row_scale
        if value not in rows:
            rows.append(value)
    cells = [[number(i + 1, j + 1) / kind.value_scale for j in range(len(columns))] for i in range(len(rows))]
    return Table(kind, rows, columns, cells)


def from_xml(kind, node):
    """A table from its place in a tune file (an element with Linhas, Colunas and Tabela) as FuelTech's converter
    takes it to write it: each cell looked up by its row's and column's values, and where a row or column is not
    found by its value, by the value cut to two decimals (FT Manager's own tunes have cells keyed -0.1 under a
    column of -0.103); a cell not found either way is 0."""
    if node is None:
        return Table(kind, [], [], [])
    numbers = lambda name: [float(d.text) for d in node.findall("%s/double" % name)]
    rows, columns = numbers("Linhas"), numbers("Colunas")
    by_row = {}
    for item in node.findall("Tabela/Item"):
        by_row[float(item.find("Key/double").text)] = {
            float(cell.find("Key/double").text): float(cell.find("Value/double").text)
            for cell in item.findall("Value/*/Item")}
    cut = lambda value: math.trunc(value * 100) / 100

    def cell(row, column):
        line = by_row.get(row)
        if line is None:
            line = by_row.get(cut(row))
        if line is None:
            return 0.0
        found = line.get(column)
        return line.get(cut(column), 0.0) if found is None else found

    return Table(kind, rows, columns, [[cell(row, column) for column in columns] for row in rows])


def encode(table):
    """The bytes an ECU would send for this table (used by the simulated ECU). A table with rows and no columns (or
    the other way round) is written all the same, as FuelTech's converter writes it."""
    if not table.rows and not table.columns:
        return bytes([0, 0])                # no rows, no columns: what FuelTech's converter sends for an empty table
    kind = table.kind
    short = lambda value: int(round(value)).to_bytes(2, "big", signed=True)
    out = bytearray([len(table.rows), len(table.columns)])
    for column in table.columns:
        out += short(column * kind.column_scale)
    for row, line in zip(table.rows, table.cells):
        out += short(row * kind.row_scale)
        for value in line:
            out += short(value * kind.value_scale)
    return bytes(out)


def patch(kind, data, values):
    """The bytes of a table as an ECU holds them, with some cells given new values: {(row, column): value}.

    Returns (the new bytes, {(row, column): the value each cell is kept at}); a value is kept at the nearest
    one a signed 16-bit number can stand for. Nothing but the two bytes of each of those cells is touched:
    axis values, the other cells and whatever follows the table stay byte for byte as they were. Rows and
    columns are counted as decode counts them.

    ValueError if the bytes are not a whole table, if the table repeats an axis value (its cells are then
    not read where its axis values say, so it is left alone), or if a value cannot be held. IndexError for a
    cell the table does not have. Either every cell is changed or none.
    """
    table = decode(kind, data)                                  # ValueError if cut short
    if table.empty:
        raise ValueError(tr("%s: there is no table in these bytes") % kind.key)
    n, m = data[0], data[1]
    if (len(table.rows), len(table.columns)) != (n, m):
        raise ValueError(tr("%s repeats an axis value, so it is not changed in place") % kind.title)
    out, kept = bytearray(data), {}
    for (row, column), value in values.items():
        if not (0 <= row < n and 0 <= column < m):
            raise IndexError(tr("%s has no cell %d, %d") % (kind.title, row, column))
        step = int(round(float(value) * kind.value_scale))
        if not -32768 <= step <= 32767:
            raise ValueError(tr("%s holds values from %g to %g") % (kind.title, -32768 / kind.value_scale,
                                                                    32767 / kind.value_scale))
        at = ((row + 1) * (m + 1) + column + 1) * 2
        out[at:at + 2] = step.to_bytes(2, "big", signed=True)
        kept[(row, column)] = step / kind.value_scale
    return bytes(out), kept
