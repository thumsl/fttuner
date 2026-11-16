"""Changing the tune an ECU runs: cells of its tables, while it is connected.

A change is made the way FT Manager's own screens make one while connected: the table goes to the
unit's working memory (Device.WriteRam), which the engine runs on, and not to its flash. Here it is
then read back and compared. The flash keeps what it had until the changes are kept (the request a
tune write uses, for each changed table), so switching the ignition off and on undoes whatever was
not kept.

Nothing but the bytes of the changed cells is altered: the table is read from the ECU as bytes,
those cells are replaced in them (tables.patch), and the bytes go back as they came. Before every
write the table is read again; if it is not what was last written here (changed on the ECU's own
screen, or the ignition was cycled), nothing is written over it.

Tables, and settings: a setting is a few bytes of one of the ECU's blocks of settings. Which bytes, and
what they become, is worked out by the layout of the ECU's map format (sending.setting_bytes); here they are put into the
block as the ECU holds it now, and the block goes back the way a table does. Only the map slot that was in
use when this was made.
"""
from . import catalog, edit, tables
from . import unit as units
from .i18n import english, said, tr


class LiveError(ValueError):
    """A change to the ECU's tune could not be made, and why."""


class Limits:
    """How far an agent may move a cell: in one change, and in all, counted from what the table held before the
    changes (or when they were last kept).

    Three levels: "careful", "normal" (the usual one) and "free", which holds nothing back. Within a level:
    cells in degrees (ignition) are limited in degrees. Cells of the main fuel tables are limited to a share of
    what the cell itself holds: those tables run from idle to full load, and a share of their largest value
    would be far too much at idle. Cells of every other table may move by that share of the table's largest
    value, whatever they hold themselves: such tables (a dead-time curve, a compensation) have small cells,
    cells at nought and cells below it, and a share of each cell would let nothing move.
    """

    LEVELS = {"careful": (5.0, 25.0, 1.0, 5.0), "normal": (15.0, 60.0, 3.0, 10.0)}

    def __init__(self, step=15.0, total=60.0, degrees=3.0, degrees_total=10.0, free=False):
        self.free = bool(free)
        if self.free:
            self.step = self.total = self.degrees = self.degrees_total = None
            return
        try:
            self.step, self.total = float(step), float(total)
            self.degrees, self.degrees_total = float(degrees), float(degrees_total)
        except (TypeError, ValueError):
            raise ValueError(tr("The limits for an agent are numbers: per cent and degrees."))
        if not (0 < self.step <= 50 and self.step <= self.total <= 300):
            raise ValueError(tr("An agent's limit for one change is between 0 and 50 per cent, the one for all changes "
                                "together between that and 300 per cent."))
        if not (0 < self.degrees <= 10 and self.degrees <= self.degrees_total <= 40):
            raise ValueError(tr("An agent's limit for one change of ignition is between 0 and 10 degrees, the one for all "
                                "changes together between that and 40 degrees."))

    @classmethod
    def of(cls, level):
        """The limits of a level by its name. ValueError for a name that is not a level."""
        if level == "free":
            return cls(free=True)
        if level not in cls.LEVELS:
            raise ValueError(tr("The levels are careful, normal and free."))
        return cls(*cls.LEVELS[level])

    @property
    def level(self):
        if self.free:
            return "free"
        numbers = (self.step, self.total, self.degrees, self.degrees_total)
        return next((name for name, level in self.LEVELS.items() if level == numbers), "custom")

    def describe(self):
        return {"level": self.level, "free": self.free, "step": self.step, "total": self.total,
                "degrees": self.degrees, "degrees_total": self.degrees_total}

    def check_setting(self, what, before, after, first):
        """LiveError unless an agent may take a setting from ``before`` to ``after`` at this level (``first``: what it
        was before any change made here). Switches are left alone at the careful level; a number moves by the
        level's percent of itself at a time, or by one step of its last digit if that is more."""
        if self.free:
            return
        if before in ("true", "false"):
            if self.level == "careful":
                raise LiveError("%s is a switch, and at the careful level an agent does not switch things on or off." % what)
            return
        if not edit._is_number(before):         # one of several named choices: like a switch
            if self.level == "careful":
                raise LiveError("%s is a choice between named things, and at the careful level an agent leaves those as "
                                "they are." % what)
            return
        places = len(before.partition(".")[2])
        one = 10.0 ** -places
        was, now, start = float(before), float(after), float(first)
        step, total = max(abs(was) * self.step / 100.0, one), max(abs(start) * self.total / 100.0, 4 * one)
        if abs(now - was) > step + one / 1000.0:
            raise LiveError("%s: %g is further from %g than an agent may move it at once at this level (%.*f). Go in steps."
                            % (what, now, was, places, step))
        if abs(now - start) > total + one / 1000.0:
            raise LiveError("%s: %g would be further from the %g it was before the changes than an agent may take it in all "
                            "at this level (%.*f)." % (what, now, start, places, total))

    def check(self, kind, table, base, new):
        """LiveError unless every new value is within the limits: ``table`` is the table as it is now, ``base`` as it
        was before the changes."""
        if self.free:
            return
        in_degrees = kind.value_unit == "\u00b0"
        by_itself = kind.parameter in catalog.MAIN_TABLES       # limited by what the cell holds, not by the table's largest
        largest = 0.0 if by_itself else max((abs(value) for line in base.cells for value in line), default=0.0)
        places = max(kind.decimals or 0, 1)

        def room(holds, share):
            """How far a cell that holds ``holds`` may be from it: a share of it or of the table's largest value, and
            never less than a few of the steps a cell can take (more of them in a table that holds nothing at all)."""
            reference = max(abs(holds), largest)
            return max(reference * share / 100.0, (2.0 if reference else 20.0) / kind.value_scale)

        for (row, column), value in new.items():
            now, first = table.cells[row][column], base.cells[row][column]
            where = "%s, cell at %g / %g" % (kind.title, table.rows[row], table.columns[column])
            if in_degrees:
                if abs(value - now) > self.degrees + 1e-9:
                    raise LiveError("%s: %g to %g is a change of %.1f \u00b0, and at this level an agent may change a cell "
                                    "by %g \u00b0 at a time." % (where, now, value, abs(value - now), self.degrees))
                if abs(value - first) > self.degrees_total + 1e-9:
                    raise LiveError("%s: %g would be %.1f \u00b0 from the %g the table held before the changes, and at this "
                                    "level an agent may take a cell %g \u00b0 from that in all."
                                    % (where, value, abs(value - first), first, self.degrees_total))
                continue
            of_what = "" if by_itself else " (%g %% of the table's largest value, %g)"
            if abs(value - now) > room(now, self.step) + 1e-9:
                if by_itself:
                    raise LiveError("%s: %g to %g is a change of %.1f %%, and at this level an agent may change a cell by "
                                    "%g %% at a time." % (where, now, value,
                                                          100.0 * abs(value - now) / abs(now) if now else float("inf"), self.step))
                raise LiveError(("%s: %g to %g is a change of %.*f, and at this level an agent may change a cell of this "
                                 "table by %.*f at a time" + of_what + ".")
                                % (where, now, value, places, abs(value - now), places, room(now, self.step), self.step, largest))
            if abs(value - first) > room(first, self.total) + 1e-9:
                if by_itself:
                    raise LiveError("%s: %g would be %.1f %% from the %g the table held before the changes, and at this "
                                    "level an agent may take a cell %g %% from that in all."
                                    % (where, value, 100.0 * abs(value - first) / abs(first) if first else float("inf"),
                                       first, self.total))
                raise LiveError(("%s: %g would be %.*f from the %g the table held before the changes, and at this level an "
                                 "agent may take a cell of this table %.*f from that in all" + of_what + ".")
                                % (where, value, places, abs(value - first), first, places, room(first, self.total),
                                   self.total, largest))


class Block:
    """A part of the ECU's tune that is not a table: one of its blocks of settings."""

    def __init__(self, parameter):
        self.parameter = parameter

    @property
    def title(self):
        """What it is called, in the language of this request."""
        return tr("Settings (block %d)") % self.parameter


class Changes:
    """The changes made to the tables and settings of one map slot of an ECU, in its working memory."""

    def __init__(self, unit, slot, kinds, note=None):
        self.unit, self.slot, self.kinds = unit, slot, kinds
        self._blocks = {}       # parameter -> the block of settings it is, for those that were changed here
        self._settings = {}     # parameter -> {path of a setting: [what it is called, value before, value now]}
        self._note = note or (lambda entry: None)       # told of every write: for a journal
        self._first = {}        # parameter -> the bytes the unit gave before the first change here, or was last made to keep
        self._now = {}          # parameter -> the bytes its working memory holds after the changes made here
        self._order = []        # the changed parameters, in the order they were first changed
        self.settings_doubtful = False      # something went wrong with a block of settings: what the unit holds is to be read again
        self._undo = []         # (parameter, the bytes before that change, how many cells it changed, and for a
        #                         setting (its path, what was listed of the block before)), the latest last
        self._tag = None        # (tag, index in _undo) of the latest tagged change: one with the same tag joins it

    # ---- reading and writing one table -------------------------------------------------------------------

    def _kind(self, parameter):
        kind = self.kinds.get(parameter) or self._blocks.get(parameter)
        if kind is None:
            raise KeyError(parameter)
        return kind

    def _read(self, kind):
        """The table's bytes as the ECU holds them now."""
        try:
            kept = self.unit.read_kept(kind.parameter, slot=self.slot)
        except IOError as exc:
            raise LiveError(tr("%s could not be read from the ECU: %s") % (kind.title, said(exc)))
        if kept is None:
            raise LiveError(tr("The ECU has no %s.") % kind.title)
        if kept[1]:
            raise LiveError(tr("The ECU keeps %s under a password, so it is not changed.") % kind.title)
        return kept[0]

    def _current(self, kind):
        """The table's bytes now. LiveError, with what was remembered of it forgotten, if they are not what was
        last written here: then it was changed on the ECU meanwhile, and nothing is written over that."""
        data = self._read(kind)
        if kind.parameter in self._now and data != self._now[kind.parameter]:
            self._doubt(kind)
            self._forget(kind.parameter)
            raise LiveError(tr("%s has changed on the ECU since fttune last wrote it (on its own screen, or the ignition was "
                               "switched off and on). Nothing was written; what fttune remembered of its changes to that "
                               "table is dropped. Look at the table as it is now before changing it again.") % kind.title)
        return data

    def _doubt(self, kind):
        if isinstance(kind, Block):
            self.settings_doubtful = True

    def forget_settings(self):
        """Drop what was remembered of the changes to settings: they stay on the ECU as they are, and are no longer
        something to take back or put back here."""
        for parameter in [p for p in self._order if p in self._blocks]:
            self._forget(parameter)

    def settle_settings(self, tune=None):
        """After the ECU's settings were read again (``tune``: the tune as read, if it could be): the changes to
        settings made here that the ECU still holds stay remembered, steps to take back and all; the others are
        dropped, as a block is that is no longer as it was last written here."""
        for parameter in [p for p in self._order if p in self._blocks]:
            try:
                self._current(self._blocks[parameter])
            except LiveError:
                continue                        # dropped by that, unless it only could not be read
            listed = self._settings.get(parameter, {})
            if tune is not None and any(tune.setting(path) != entry[2] for path, entry in listed.items()):
                self._forget(parameter)

    def settings_listed(self):
        """The settings that differ from what the ECU held before, as {path: value now}."""
        return {path: entry[2] for listed in self._settings.values() for path, entry in listed.items()}

    def settings_before(self):
        """The same settings, as {path: the value before the changes}."""
        return {path: entry[1] for listed in self._settings.values() for path, entry in listed.items()}

    def _forget(self, parameter):
        self._tag = None
        self._first.pop(parameter, None)
        self._now.pop(parameter, None)
        self._settings.pop(parameter, None)
        self._order = [p for p in self._order if p != parameter]
        self._undo = [entry for entry in self._undo if entry[0] != parameter]

    @staticmethod
    def _taken(kind, sent, back, was):
        """Whether the ECU did what was asked, though it does not give back the bytes it was sent.

        Some tables the ECU keeps in another form and gives back what it makes of them (the acceleration pulse
        on an FT550: seemingly a pulse for each engine speed and one factor for a cold engine). A cell may then
        come back a count or two off, and a cell that was not changed may move with one that was. So: the table
        must still be the same table, and every cell the write was to change (those in which ``sent`` differs
        from ``was``; all of them when there is no ``was``) must hold what was sent, to within the ECU's rounding.
        """
        if isinstance(kind, Block) or len(back) != len(sent):
            return False
        try:
            asked, held = tables.decode(kind, sent), tables.decode(kind, back)
            before = tables.decode(kind, was) if was is not None else None
        except Exception:                       # not a table any more: certainly not what was asked
            return False
        if asked.rows != held.rows or asked.columns != held.columns:
            return False
        step = 1.0 / kind.value_scale
        for r in range(len(asked.rows)):
            for c in range(len(asked.columns)):
                a = asked.cells[r][c]
                if (before is None or before.cells[r][c] != a) and abs(a - held.cells[r][c]) > max(abs(a) * 0.005, 2 * step) + step / 1000.0:
                    return False
        return True

    def _send(self, kind, data, flash=False, was=None):
        """Write the table's bytes and read them back; returns what the ECU then holds. LiveError unless that is
        what was sent, or the ECU did what was asked in its own way (_taken; ``was``: the bytes before)."""
        request = units.write_request if flash else units.ram_write_request
        try:
            taken = self.unit.acknowledged(request(kind.parameter, data, self.slot))
        except units.Refused as exc:
            raise LiveError(tr("The ECU refused the change to %s (%s). Nothing was changed.") % (kind.title, said(exc)))
        except IOError as exc:
            self._doubt(kind)
            raise LiveError(tr("%s: %s. Whether the change was made is not known: read the table again.")
                            % (kind.title, said(exc)))
        if not taken:
            raise LiveError(tr("The ECU says it has no %s to write to.") % kind.title)
        back = self._read(kind)
        if back != data and not self._taken(kind, data, back, was):
            self._doubt(kind)
            raise _ReadsBackDifferently(tr("%s reads back from the ECU differently from what was sent%s.")
                                        % (kind.title, self._how_differently(kind, data, back)))
        return back

    @staticmethod
    def _how_differently(kind, sent, back):
        """In words, for a table: which cells the ECU holds differently from what was sent."""
        differing = sum(1 for a, b in zip(back, sent) if a != b) + abs(len(back) - len(sent))
        try:
            asked, held = tables.decode(kind, sent), tables.decode(kind, back)
            cells = [tr("row %d column %d: sent %g, holds %g") % (r, c, asked.cells[r][c], held.cells[r][c])
                     for r in range(len(asked.rows)) for c in range(len(asked.columns)) if asked.cells[r][c] != held.cells[r][c]]
        except Exception:
            cells = []
        if not cells:
            return tr(" (%d bytes)") % differing
        return (tr(" (%s%s). The ECU keeps some tables in another form and gives back what it makes of them: change the "
                   "cells of such a table together, in proportion") % ("; ".join(cells[:6]), "; \u2026" if len(cells) > 6 else ""))

    def _cells(self, kind, before, after):
        """The cells in which two versions of a table's bytes differ: [{row, column, before, after}]."""
        if isinstance(kind, Block):
            return []
        old, new = tables.decode(kind, before), tables.decode(kind, after)
        return [{"row": r, "column": c, "before": old.cells[r][c], "after": new.cells[r][c]}
                for r in range(len(old.rows)) for c in range(len(old.columns)) if old.cells[r][c] != new.cells[r][c]]

    # ---- changing ------------------------------------------------------------------------------------------

    def table(self, parameter):
        """The table as the ECU holds it now (read from it)."""
        kind = self._kind(parameter)
        return tables.decode(kind, self._read(kind))

    def held(self, parameter):
        """The table as it was last written here (and read back); None for a table that is as the ECU kept it."""
        return tables.decode(self.kinds[parameter], self._now[parameter]) if parameter in self._now and parameter in self.kinds else None

    def baseline(self, parameter):
        """The table as it was before the changes made here (or when they were last kept); None if it is unchanged."""
        return tables.decode(self._kind(parameter), self._first[parameter]) if parameter in self._first else None

    def apply(self, parameter, cells, operation, value=None, along=None, check=None, tag=None):
        """Do one thing to several cells of a table of the ECU (see edit.new_values) and read the result back.

        Returns {"cells": how many cells now hold something else, "kept_at": {(row, column): the value each
        chosen cell is kept at}, "changed": those cells as [{row, column, before, after}]}.
        ``check(kind, table, new)`` is called with the table as it is and the new
        values before anything is sent, and may refuse by raising LiveError. KeyError for a table this
        firmware does not have, IndexError for a cell the table does not have, ValueError for a value the
        unit cannot hold, LiveError when the ECU does not go along. Either every cell is changed or none.
        With a ``tag``, a change that follows directly on one with the same tag to the same table is one step of
        undo with it (autotune's many writes of a run are taken back as one).
        """
        kind = self._kind(parameter)
        before = self._current(kind)
        table = tables.decode(kind, before)
        new = edit.new_values(table, cells, operation, value, along)
        if check is not None:
            check(kind, table, new)
        after, kept_at = tables.patch(kind, before, new)
        if not self._cells(kind, before, after):
            return {"cells": 0, "kept_at": kept_at, "changed": []}
        asked = {(cell["row"], cell["column"]) for cell in self._cells(kind, before, after)}
        try:
            sent, after = after, self._send(kind, after, was=before)
        except _ReadsBackDifferently as exc:
            raise LiveError("%s %s" % (exc, self._put_back(kind, before)))
        if after != sent:                       # the unit keeps it in its own way: what it holds is what counts
            held = tables.decode(kind, after)
            kept_at = {cell: held.cells[cell[0]][cell[1]] for cell in kept_at}
        changed = self._cells(kind, before, after)
        for cell in changed:                    # a cell nobody asked to change, which the unit moved along with the others
            if (cell["row"], cell["column"]) not in asked:
                cell["by_unit"] = True
        if parameter not in self._first:
            self._first[parameter] = before
            self._order.append(parameter)
        self._now[parameter] = after
        last = self._undo[-1] if self._undo else None
        if tag is not None and self._tag == (tag, len(self._undo) - 1) and last[0] == parameter and last[3] is None:
            # the step keeps the bytes from before the first of them, and counts every cell they changed together
            self._undo[-1] = (parameter, last[1], len(self._cells(kind, last[1], after)), None)
        else:
            self._undo.append((parameter, before, len(changed), None))
            self._tag = (tag, len(self._undo) - 1) if tag is not None else None
        self._note({"what": "change", "parameter": parameter, "table": english(lambda: kind.title), "operation": operation,
                    "cells": changed})                  # the journal is kept in English, whatever the page is shown in
        return {"cells": len(changed), "kept_at": kept_at, "changed": changed}

    def set_bytes(self, parameter, expected, wanted, setting, group=None):
        """Change a setting: some bytes of a block of settings get other values, the rest stays as the ECU has it.
        A setting kept in several blocks is changed block by block under one ``group``: undo takes them back together.

        ``expected`` and ``wanted``: {position: byte} before and after, as the layout of the map format encodes the
        setting; ``setting``: {"path", "what", "before", "after"}, for the list of changes. LiveError when the
        unit does not hold the expected bytes there (the setting was changed on the ECU meanwhile), and when
        it does not go along. False if the ECU holds the wanted bytes already: nothing is written then. That is so
        for a setting's own parameter once the block was written, where the ECU keeps the setting under two
        names (an FT550's idle timing limits: parameter 301 is two bytes of block 283).
        """
        if parameter in self.kinds:
            raise LiveError(tr("This setting is kept in a table (%s): change the table.") % self.kinds[parameter].title)
        kind = self._blocks.get(parameter) or Block(parameter)
        before = self._current(kind)
        if not wanted or max(wanted) >= len(before) or set(wanted) != set(expected):
            raise LiveError(tr("%s is not laid out in the ECU the way the layout of its map format has it. Nothing was "
                               "changed.")
                            % setting["what"])
        if all(before[at] == byte for at, byte in wanted.items()):
            return False
        if any(before[at] != byte for at, byte in expected.items()):
            self.settings_doubtful = True
            places = sorted(expected)
            raise LiveError(tr("%s is not what fttune read from the ECU earlier: it was changed on the ECU meanwhile "
                               "(parameter %d holds %s where fttune expected %s). Nothing was changed; the ECU's settings "
                               "are being read again, so look the setting up again and then change it.")
                            % (setting["what"], parameter, bytes(before[at] for at in places).hex(),
                               bytes(expected[at] for at in places).hex()))
        after = bytearray(before)
        for at, byte in wanted.items():
            after[at] = byte
        after = bytes(after)
        self._blocks[parameter] = kind
        self._tag = None
        try:
            self._send(kind, after)
        except _ReadsBackDifferently as exc:
            raise LiveError(tr("%s %s Do not rely on the ECU's settings until they have been looked at.")
                            % (exc, self._put_back(kind, before)))
        listed = self._settings.setdefault(parameter, {})
        was = {path: list(entry) for path, entry in listed.items()}
        if parameter not in self._first:
            self._first[parameter] = before
            self._order.append(parameter)
        self._now[parameter] = after
        entry = listed.setdefault(setting["path"], [setting["what"], setting["before"], setting["after"]])
        entry[2] = setting["after"]
        if entry[1] == entry[2]:
            del listed[setting["path"]]
        self._undo.append((parameter, before, 1, (setting["path"], was, group, setting["before"], setting["after"])))
        self._note({"what": "change", "parameter": parameter, "setting": setting["path"], "before": setting["before"],
                    "after": setting["after"], "bytes": sorted(wanted)})
        return True

    @property
    def settings_changed(self):
        """Whether any setting is among what was changed here."""
        return bool(self._blocks)

    def _put_back(self, kind, data):
        """Try to give the table the bytes it had; says how that went. What was remembered of it is forgotten."""
        self._forget(kind.parameter)
        try:
            self._send(kind, data)
        except LiveError as exc:
            return tr("fttune tried to put back what the table held and could not (%s).") % str(exc).rstrip(".")
        return tr("Nothing was changed: fttune put back what the table held before.")

    # ---- taking back, keeping --------------------------------------------------------------------------------

    @property
    def undo_count(self):
        return len(self._undo)

    def undo(self):
        """Take the latest change back on the ECU. Says what it was, or None if there was nothing to take back."""
        if not self._undo:
            return None
        self._tag = None
        parameter, before, count, setting = self._undo[-1]
        kind = self._kind(parameter)
        now = self._current(kind)                       # LiveError, and forgotten, if it is not what was written last
        try:
            held = self._send(kind, before, was=now)
        except _ReadsBackDifferently as exc:
            self._forget(parameter)
            raise LiveError(tr("%s Look at that table on the ECU before going on.") % exc)
        self._undo.pop()
        self._now[parameter] = held
        if setting is not None:
            self._settings[parameter] = setting[1]
        if before == self._first[parameter] and not any(entry[0] == parameter for entry in self._undo):
            self._forget(parameter)
        noted = {"what": "undo", "parameter": parameter, "table": english(lambda: kind.title),
                 "cells": self._cells(kind, now, before)}
        if setting is not None:
            noted.update(setting=setting[0], before=setting[4], after=setting[3])
        self._note(noted)
        if setting is not None:
            if setting[2] is not None and self._undo and self._undo[-1][3] is not None and self._undo[-1][3][2] == setting[2]:
                return self.undo()              # the same setting's other blocks
            return {"kind": "setting", "what": " \u203a ".join(setting[0].split("/")[1:]), "path": setting[0], "parameter": parameter}
        return {"kind": "cells", "what": kind.title, "parameter": parameter, "cells": count}

    def revert(self):
        """Give every changed table what it held before the changes (or when they were last kept); returns their names.

        LiveError names the table it stopped at; the tables before it are put back, the ones after it are not.
        """
        done = []
        for parameter in list(self._order):
            kind = self._kind(parameter)
            now, first = self._current(kind), self._first[parameter]
            if now != first:
                try:
                    self._send(kind, first, was=now)
                except _ReadsBackDifferently as exc:
                    self._forget(parameter)
                    raise LiveError(tr("%s Look at that table on the ECU. Put back before it: %s.") % (exc, ", ".join(done))
                                    if done else tr("%s Look at that table on the ECU. Put back before it: none.") % exc)
                self._note({"what": "revert", "parameter": parameter, "table": english(lambda: kind.title),
                            "cells": self._cells(kind, now, first)})
            self._forget(parameter)
            done.append(kind.title)
        return done

    def keep(self):
        """Write every changed table to the ECU's flash, so that it outlasts the ignition; returns their names.

        What is kept is from then on what "put back" means. LiveError names the table it stopped at.
        """
        done = []
        for parameter in list(self._order):
            kind = self._kind(parameter)
            now, first = self._current(kind), self._first[parameter]
            if now != first:
                try:
                    now = self._send(kind, now, flash=True)
                except _ReadsBackDifferently as exc:
                    self._forget(parameter)
                    raise LiveError(tr("%s Look at that table on the ECU. Kept before it: %s.") % (exc, ", ".join(done))
                                    if done else tr("%s Look at that table on the ECU. Kept before it: none.") % exc)
                self._note({"what": "keep", "parameter": parameter, "table": english(lambda: kind.title),
                            "cells": self._cells(kind, first, now)})
                done.append(kind.title)
            self._forget(parameter)
        return done

    # ---- changes made earlier and never kept, as a journal has them -------------------------------------------
    # fttune was closed, or lost sight of the unit, while changes were only in the unit's working memory. Where the
    # unit still holds them they count again: to be saved, or put back. The unit is read for this; nothing is written.

    def adopt_cells(self, parameter, cells):
        """Count as changed here the cells of a table that were changed earlier and never kept:
        {(row, column): (the value before, the value written)}. Only the cells that still hold what was written
        count, and "before" is what putting back restores. Returns how many count; None for something that is
        not a table of this ECU or is among the changes already."""
        kind = self.kinds.get(parameter)
        if kind is None or parameter in self._order:
            return None
        now = self._read(kind)
        table = tables.decode(kind, now)
        same = lambda a, b: abs(float(a) - float(b)) * kind.value_scale < 0.5
        back = {(row, column): before for (row, column), (before, written) in cells.items()
                if row < len(table.rows) and column < len(table.columns)
                and same(table.cells[row][column], written) and not same(before, written)}
        if not back:
            return 0
        try:
            first = tables.patch(kind, now, back)[0]
        except (ValueError, IndexError):
            return 0
        self._first[parameter], self._now[parameter] = first, now
        self._order.append(parameter)
        return len(back)

    def adopt_settings(self, parameter, listed, before, now):
        """The same for settings of one block: ``listed`` is {path: [what it is called, the value before, the value
        now]}, ``before`` and ``now`` are {position: byte} of the block without those changes and with them, as
        the layout of the map format encodes the two. Counts only if the block holds the ``now`` bytes there: says whether."""
        if parameter in self.kinds or parameter in self._order or not listed or not now or set(before) != set(now):
            return False
        kind = Block(parameter)
        held = self._read(kind)
        if max(now) >= len(held) or any(held[at] != byte for at, byte in now.items()):
            return False
        first = bytearray(held)
        for at, byte in before.items():
            first[at] = byte
        self._blocks[parameter] = kind
        self._first[parameter], self._now[parameter] = bytes(first), held
        self._settings[parameter] = {path: list(entry) for path, entry in listed.items()}
        self._order.append(parameter)
        return True

    def recheck(self):
        """Ask the ECU whether each changed table is still as it was last written here; what is not (the ignition
        was cycled, or it was changed on the ECU) is forgotten. Returns the names of the tables forgotten."""
        dropped = []
        for parameter in list(self._order):
            kind = self._kind(parameter)
            try:
                self._current(kind)
            except LiveError:
                if parameter not in self._now:
                    dropped.append(kind.title)      # forgotten; if it only could not be read it stays remembered
        return dropped

    def changes(self):
        """Every cell that differs from what the ECU held before (or last kept), in the order the tables were
        first changed. Made from what was written here; the ECU is not asked."""
        found = []
        for parameter in self._order:
            kind = self._kind(parameter)
            if isinstance(kind, Block):
                found += [{"kind": "setting", "what": what, "path": path, "parameter": parameter, "before": before, "after": after}
                          for path, (what, before, after) in self._settings.get(parameter, {}).items()
                          if not any(f["kind"] == "setting" and f["path"] == path for f in found)]      # listed once, though in two blocks
                continue
            table = tables.decode(kind, self._now[parameter])
            for cell in self._cells(kind, self._first[parameter], self._now[parameter]):
                found.append({"kind": "cell", "what": kind.title, "parameter": parameter, "row": cell["row"],
                              "column": cell["column"], "row_value": table.rows[cell["row"]],
                              "column_value": table.columns[cell["column"]], "before": cell["before"], "after": cell["after"]})
        return found


class _ReadsBackDifferently(LiveError):
    """The ECU acknowledged a write and then gave other bytes for the table than were sent."""
