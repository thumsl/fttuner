"""What the app knows at any moment: which unit or map file it has, its tables, its live values.

The web UI and the agent tools both go through this one object, so they see the same thing.
Towards the unit everything here only reads, with two exceptions that write: send_tune and
activate_slot (a tune file into a spare map slot), and the edit_ methods when what is on show is
the unit's own tune (cells of its tables, in its working memory; edit_keep writes them to flash).
All of these are locked for a real unit unless the session was made with allow_writes.
rehearse_send does what send_tune does up to the first write and stops there; it is not locked.
"""
import json
import os
import shutil
import tempfile
import threading
import time

from . import catalog, demo, edit, features, mapfile, onunit, sending
from . import tables as tables_module
from . import unit as units
from .link import Link
from .unit import Protected, Unit
from ftflash import model                                           # noqa: E402  (link made it importable)
from ftflash.transport import TransportError                        # noqa: E402


def _product(product_id):
    return model.PRODUCT_NAMES.get(product_id, "product %d" % product_id)


BACKUPS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backups")
JOURNAL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "journal")
NOTES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "notes")
# what the engine was doing when a change was made, for the journal: its name there, the unit's name for the channel
ENGINE_AT_A_CHANGE = (("rpm", "RPMIndex"), ("map", "MAPIndex"), ("tps", "TPSIndex"), ("lambda", "LambdaMF_Index"),
                      ("engine_temp", "EngineTempIndex"))
OVER = ("done", "failed")               # the stages of a sending in which it no longer runs


def _slot_count(status):
    return 1 if status.product_var == 800 else 3 if status.compat > 170 else 4 if status.compat >= 158 else 5


class Session:
    def __init__(self, check_every_s=1.0, stalled_after_s=2.0, allow_writes=False, backups=BACKUPS, journal=JOURNAL,
                 settings_from_unit=False, notes=NOTES):
        self._lock = threading.RLock()
        self.notes_folder = notes               # where what was learned about a car is written down for the next session
        self._notes_here = []                   # the same for a simulated unit: kept only while fttune runs
        # The settings of the tune a unit runs: FuelTech's own code reads the whole tune out of the unit, in the
        # background, once it is connected (the app asks for this; it takes that code and some seconds).
        self.settings_from_unit = settings_from_unit
        self.unit_tune = None                   # the tune the unit runs, settings and all, as it is now
        self._unit_tune_base = None             # ... as it was read, or last saved to the unit: what changes are counted from
        self._unit_tune_of = None               # (the unit, the map slot) it was read from, also when that failed
        self._unit_tune_why = None              # why there is none
        self._reading_tune = False
        self.allow_writes = allow_writes        # a real unit may be written to: only when fttune was started so
        self.backups = backups                  # where what a slot held before a tune was sent to it is kept
        self.journal = journal                  # where every change made to the tune a real unit runs is written down
        self.live = None                        # the changes made to the tune the unit runs (onunit.Changes), once there are any
        self._who = "page"                      # who is making the change that is being written (for the journal)
        # an agent changes nothing of a unit's tune until a person switches that on, and it is off again at every start
        self._agent_on, self._agent_tables, self._agent_limits = False, None, onunit.Limits()
        self._revision = 0                      # goes up whenever the unit's tune was changed, or what an agent may do:
        #                                         it travels with the live values, so a page sees what it did not do itself
        self.sending = None                     # the latest sending of a tune: how far it is, then what came of it
        self._checked_slot = None               # the slot a tune was sent to and read back the same, in this session
        self._harness = None                    # whether FuelTech's own code can be run here (looked up once)
        self._check_every_s, self._stalled_after_s = check_every_s, stalled_after_s
        self._stop = None               # set to end the thread that keeps the connection up
        self._keeper = None
        self._opener = None             # makes a new connection to the unit, when it can be reached again
        self.source = "none"            # none | file | demo | usb
        self.problem = None
        self.tune = None                # the map file, for "file" and "demo"
        self.opened = None              # a tune file picked on the page, browsed in place of the unit's tune
        self.draft = None               # the changes being made to the tune file that is being browsed
        self.demo = None
        self.link = None
        self.unit = None
        self.status = None
        self.compat = None
        self._tables = {}               # (slot, parameter) -> description, or None if the unit has no such table
        self._extra = []                # channels watched on top of FT Manager's standard set

    # ---- sources ---------------------------------------------------------------------------------

    def close(self):
        if self._stop is not None:
            self._stop.set()
            if self._keeper is not threading.current_thread():
                self._keeper.join(timeout=5.0)
        with self._lock:
            if self.link is not None:
                self.link.close()
            self.link = self.unit = self.demo = self.tune = self.opened = self.status = self.compat = None
            self.draft = None
            self._stop = self._keeper = self._opener = self.problem = None
            self.source, self._tables, self._extra = "none", {}, []
            self.sending = self._checked_slot = self.live = None
            self.unit_tune = self._unit_tune_base = self._unit_tune_of = self._unit_tune_why = None
            self._agent_on = False

    def open_file(self, path):
        """A map file on its own: tables, no live values."""
        self.close()
        with self._lock:
            self.tune = mapfile.MapFile(path)
            self.compat = self.tune.compat
            self.source = "file"

    def open_tune(self, name, data):
        """Browse the tune in these bytes (a file picked on the page). ValueError if it is not a readable tune.

        With a unit connected it is shown in place of the unit's tune until close_tune(); live values go on.
        Without one it simply becomes what is open.
        """
        name = os.path.basename(name.replace("\\", "/")) or "tune.ftm"
        tune = mapfile.MapFile(name, data=data)
        if self.unit is None:
            self.close()
            with self._lock:
                self.tune, self.compat, self.source = tune, tune.compat, "file"
        else:
            with self._lock:
                self.opened, self.draft = tune, None

    def close_tune(self):
        """Put the picked tune file away (and any changes made to it) and show the unit's own tune again."""
        with self._lock:
            self.opened = self.draft = None

    def _file_shown(self):
        """The tune file being browsed, if what is on show is a file and not a unit's tune."""
        return self.opened if self.opened is not None else self.tune if self.unit is None else None

    def _shown_tune(self):
        """The tune whose tables are on show: a picked file if there is one, else what came with the source.
        Changes being made to a file are part of what is shown."""
        if self.draft is not None and self.draft.original is self._file_shown():
            return self.draft.tune
        return self.opened or self.unit_tune or self.tune

    # ---- changing the tune file that is being browsed ------------------------------------------------

    def _draft(self):
        base = self._file_shown()
        if base is None:
            raise ValueError("There is no tune file open. Changes to the tune a unit runs are made on the unit, and "
                             "kept there from the menu; they are not a file to save or check.")
        if self.draft is None or self.draft.original is not base:
            self.draft = edit.Draft(base)
        return self.draft

    # What is on show decides what a change is made to: a tune file (a draft of it, nothing leaves this computer),
    # or, with no file open, the tune the unit runs (its working memory, there and then: onunit.Changes).

    def _live_state(self):
        """(whether tables of the tune the unit runs can be changed, why not)."""
        if self.unit is None or self.status is None:
            return False, ("Only a tune file, or the tune of a connected unit, can be changed: open a file from the menu "
                           "beside the name (Open tune file\u2026).")
        if self.source == "usb" and not self.allow_writes:
            return False, ("Changing the tune a real unit runs is locked: it has never been tried on one. fttune has to be "
                           "started with --allow-writes for it. A tune file can be changed without that: open one from "
                           "the menu beside the name.")
        if self._slot_in_use() is None:
            return False, "The unit has not said which of its map slots is in use."
        return True, None

    def _live_changes(self):
        """The changes made to the unit's tune, if they still belong to the unit and the map in use; else none."""
        if self.live is not None and (self.live.unit is not self.unit or self.live.slot != self._slot_in_use()):
            self.live = None                    # another map was selected on the unit: what was remembered is of the other one
            self._revision += 1
        return self.live

    def _live(self):
        """The changes to the unit's tune, to add to. ValueError, with the reason, if it may not be changed now."""
        can, why = self._live_state()
        if not can:
            raise ValueError(why)
        if self.sending is not None and self.sending["stage"] not in OVER:
            raise ValueError("A tune is being sent, or a sending rehearsed: nothing else is written to the unit meanwhile.")
        if self._live_changes() is None:
            self.live = onunit.Changes(self.unit, self._slot_in_use(), catalog.tables(self.compat), note=self._journal_entry)
        return self.live

    def _journal_entry(self, entry):
        """Write one change to a real unit's tune into the journal: what, who, when, and what the engine was doing."""
        if self.source != "usb":
            return                              # the simulated unit: nothing real happened
        values = self.frame()["values"]
        numbers = {channel.key: number for number, channel in catalog.channels(self.compat).items()}
        engine = {name: values[numbers[key]] for name, key in ENGINE_AT_A_CHANGE if numbers.get(key) in values}
        unit = "".join(ch for ch in (self.status.serial if self.status is not None else "") if ch.isalnum()) or "unit"
        line = dict(entry, time=time.strftime("%Y-%m-%d %H:%M:%S"), who=self._who,
                    slot=None if self.live is None else self.live.slot + 1, engine=engine)
        try:
            os.makedirs(self.journal, exist_ok=True)
            with open(os.path.join(self.journal, "%s-%s.jsonl" % (unit, time.strftime("%Y%m%d"))), "a") as fh:
                fh.write(json.dumps(line) + "\n")
        except OSError:
            pass                                # the change is on the unit already: a journal that cannot be written does not undo it

    def _changing(self, who, change):
        """Make a change to the unit's tune (``change(the changes)``) and see to what goes with it."""
        live = self._live()
        self._who = who
        settings = live.settings_listed()
        try:
            return change(live)
        finally:
            self._who = "page"
            self._revision += 1
            if live.settings_listed() != settings:
                self._settings_follow(live)
            if live.settings_doubtful:              # a block of settings is not what it was taken to be: read them again
                live.settings_doubtful, self._unit_tune_of = False, None
            # what is remembered of the slot's tables no longer holds; the changed ones are known from what was just
            # read back, so nobody has to ask the unit for them again
            self._tables = {key: value for key, value in self._tables.items() if key[0] != live.slot}
            for parameter in [p for p in live._now if p in live.kinds]:
                described = live.held(parameter).describe()
                described["slot"], described["read_at"] = live.slot, time.time()
                self._tables[(live.slot, parameter)] = described

    def _settings_follow(self, live):
        """Make the unit's tune as it is shown agree with the changes to settings that still stand."""
        if self._unit_tune_base is None:
            return
        draft = edit.Draft(self._unit_tune_base)
        for path, value in live.settings_listed().items():
            draft.set_setting(path, value)
        self.unit_tune = draft.tune

    def _want_unit_tune(self, unit):
        """Have the unit's whole tune read, in the background, unless that was done for this unit and the map in use."""
        with self._lock:
            slot = self._slot_in_use()
            if self.status is None or slot is None or self._reading_tune or self._unit_tune_of == (unit, slot):
                return
            self._reading_tune = True
            self.unit_tune = self._unit_tune_base = None
            self._unit_tune_why = "The unit's settings are still being read (it takes some seconds after connecting)."
            self._revision += 1
        threading.Thread(target=self._read_unit_tune, args=(unit, slot), name="fttune-settings", daemon=True).start()

    def _read_unit_tune(self, unit, slot):
        tune = why = None
        try:
            simulated = self.demo
            if self.source == "demo" and simulated is not None and not simulated.whole:
                simulated.load(sending.buffers_of([edit.saved(self.tune)])[0])      # so that it has settings to read
            tune = mapfile.MapFile("the unit's tune", data=sending.read_tune(unit, unit.status_payload, slot))
        except Exception as exc:                # whatever it is, the tables do not depend on it
            why = "The unit's settings could not be read: %s." % str(exc).rstrip(".")
        with self._lock:
            self._reading_tune = False
            if self.unit is not unit:
                return
            self._unit_tune_of = (unit, slot)
            self.unit_tune, self._unit_tune_base, self._unit_tune_why = tune, tune, why
            if self.live is not None:
                self.live.forget_settings()     # what is read now is what "before" means from here on
            self._revision += 1

    def edit_setting(self, path, value, who="page", check=None):
        """Change one setting: of the tune file on show, or else of the tune the unit runs (in its working memory,
        there and then). Returns {"before", "after"} as the tune stores them. ``check(what, before, after, first)``
        may refuse a change to the unit's tune by raising. KeyError for a setting the tune does not have,
        ValueError for a value it does not take and when the unit's tune may not be changed."""
        with self._lock:
            if self._file_shown() is not None or self.unit is None:
                draft = self._draft()
                before = draft.tune.setting(path)
                draft.set_setting(path, value)
                return {"before": before, "after": draft.tune.setting(path)}
            self._live()
            tune, base = self.unit_tune, self._unit_tune_base
            if tune is None:
                raise ValueError(self._unit_tune_why or "The settings of the tune a unit runs are not read from it here: "
                                                        "only its tables can be changed. A tune file's settings can be.")
            was = tune.setting(path)
            if isinstance(value, bool):
                value = "true" if value else "false"
            elif was is not None and edit._is_number(was) and "." not in was and edit._is_number(str(value)) \
                    and float(value) == int(float(value)):
                value = str(int(float(value)))          # a whole number stays written as one: 4, not 4.0
            draft = edit.Draft(tune)
            draft.set_setting(path, value)
            what, before, after = edit._shown(path), was, draft.tune.setting(path)
            if before == after:
                return {"before": before, "after": after}
            if check is not None:
                check(what, before, after, base.setting(path))
            files = edit.saved(tune), draft.save()
        try:
            changed = sending.setting_bytes(*files)     # FuelTech's own code, a second or two: not while everything waits
        except sending.SendError as exc:
            raise ValueError("%s: what to change in the unit could not be worked out (%s)." % (what, exc))
        if not changed:
            raise ValueError("%s is not something the unit holds: changing it changes nothing in the unit's memory." % what)
        parts = sorted(changed.items())            # usually one block of settings; some settings are kept in two
        if len(parts) > 4 or sum(len(wanted) for _, (_, wanted) in parts) > 16:
            raise ValueError("%s is kept in more of the unit's memory than fttune changes for one setting (%d bytes in %d "
                             "parts). Nothing was changed." % (what, sum(len(w) for _, (_, w) in parts), len(parts)))
        with self._lock:
            if self.unit_tune is not tune:
                raise ValueError("The unit's tune changed while %s was being worked out. Nothing was changed; try again." % what)
            setting = {"path": path, "what": what, "before": before, "after": after}
            self._setting_groups = group = getattr(self, "_setting_groups", 0) + 1

            def change(live):
                written = 0
                try:
                    for parameter, (expected, wanted) in parts:
                        written += bool(live.set_bytes(parameter, expected, wanted, setting, group if len(parts) > 1 else None))
                except onunit.LiveError as exc:
                    if written:                 # not half a setting: what was written of it is taken back
                        try:
                            live.undo()
                        except onunit.LiveError as more:
                            raise onunit.LiveError("%s And the part of it already written could not be taken back: %s" % (exc, more))
                    raise

            self._changing(who, change)
            return {"before": before, "after": after}

    def find_settings(self, query, limit=80):
        """The settings of the tune on show (a unit's, once read, or a file's) whose place contains every word of
        ``query``: {"settings": [{"setting", "path", "value"}], "more": how many more there are}. Every setting
        of the tune is looked at, also those no feature lists."""
        words = [word for word in str(query).lower().split() if word]
        with self._lock:
            tune = self._shown_tune()
            why = self._unit_tune_why
        if tune is None:
            raise ValueError(why or "The settings of this tune are not known.")
        found = [{"setting": edit._shown(path), "path": path, "value": value}
                 for path, value in tune.every_setting() if all(word in path.lower() for word in words)]
        return {"settings": found[:limit], "more": max(0, len(found) - limit)}

    def edit_cell(self, parameter, row, column, value, who="page"):
        """Change one cell: of the tune file on show, or else of the tune the unit runs. Returns the value it is kept at."""
        cell = (int(row), int(column))
        with self._lock:
            if self._file_shown() is not None:
                return self._draft().set_cell(int(parameter), cell[0], cell[1], value)
            return self._changing(who, lambda live: live.apply(int(parameter), [cell], "set", value)["kept_at"][cell])

    def edit_apply(self, parameter, cells, operation, value=None, along=None, who="page", check=None):
        """One operation on several cells of a table (see edit.new_values); returns how many cells it was done to.

        ``check`` (for a change to a unit's tune only, see onunit.Changes.apply) may refuse it before anything is sent.
        """
        if not isinstance(cells, (list, tuple)) or not all(isinstance(cell, (list, tuple)) and len(cell) == 2 for cell in cells):
            raise ValueError("cells are given as [row, column] pairs")
        chosen = [(int(row), int(column)) for row, column in cells]
        with self._lock:
            if self._file_shown() is not None:
                return self._draft().apply(int(parameter), chosen, str(operation), value, along)
            return self._changing(who, lambda live: live.apply(int(parameter), chosen, str(operation), value, along,
                                                               check=check)["cells"])

    def edit_undo(self, who="page"):
        """Take the latest change back; says what it was, or None if there was nothing to take back."""
        with self._lock:
            if self._file_shown() is not None:
                if self.draft is None or self.draft.original is not self._file_shown():
                    return None
                return self.draft.undo()
            if self._live_changes() is None:
                return None
            return self._changing(who, lambda live: live.undo())

    def edit_revert(self, who="page"):
        """Throw the changes away: those to the tune file on show, or else those to the unit's tune, which are
        put back on the unit (to what it held before them, or when they were last kept)."""
        with self._lock:
            if self._file_shown() is not None or self.unit is None:
                self.draft = None
                return []
            if self._live_changes() is None:
                return []
            return self._changing(who, lambda live: live.revert())

    def edit_keep(self, who="page"):
        """Save the changes made to the unit's tune: write them into its flash, so that they outlast the ignition;
        returns the names of what was saved. ValueError when what is on show is a file, and where writing is locked.
        Whether the engine runs is not asked (the owner's decision, 2026-11-14: a FuelTech saves while it runs)."""
        with self._lock:
            if self._file_shown() is not None:
                raise ValueError("A tune file is saved as a file, not to a unit: use Save tune file\u2026 in the menu.")
            self._live()
            as_saved = self.unit_tune
            done = self._changing(who, lambda live: live.keep())
            if as_saved is not None and self._unit_tune_of is not None:
                self.unit_tune = self._unit_tune_base = as_saved        # the settings saved are now what the unit keeps
            return done

    def edit_save(self):
        """(file name, bytes) of the tune with its changes, as a tune file FT Manager reads."""
        with self._lock:
            draft = self._draft()
            stem = os.path.splitext(os.path.basename(draft.original.path))[0]
            return "%s (edited).ftm" % stem, draft.save()

    def edit_check(self):
        """What FuelTech's own code makes of the tune with its changes (see edit.check_with_fueltech)."""
        with self._lock:
            draft = self._draft()
        return edit.check_with_fueltech(draft)

    # ---- what an agent may change of the tune the unit runs ------------------------------------------------
    # Nothing, until a person switches it on (agent_allow). Then: cells of any table of the tune (or only of the
    # tables it was kept to, if some were named), each change within limits (onunit.Limits), in the unit's working
    # memory. It can take its changes back; it cannot keep them in the unit's flash, and it cannot change a tune file.

    def _agent_table_list(self):
        """The tables an agent is kept to, or None: any table of the tune."""
        return None if self._agent_tables is None else list(self._agent_tables)

    def agent_state(self):
        can, why = self._live_state()
        return {"on": bool(self._agent_on and can), "can": can, "why": why, "tables": self._agent_table_list(),
                "limits": self._agent_limits.describe()}

    def _limits_from(self, level, step, total, degrees, degrees_total):
        """The limits these make: a level by name, or the present limits, with the numbers given put in their place."""
        limits = self._agent_limits if level is None else onunit.Limits.of(str(level))
        given = {"step": step, "total": total, "degrees": degrees, "degrees_total": degrees_total}
        if all(value is None for value in given.values()):
            return limits
        now = (onunit.Limits() if limits.free else limits).describe()      # numbers of one's own start from the usual ones
        return onunit.Limits(**{name: now[name] if value is None else value for name, value in given.items()})

    def agent_limits(self, level=None, step=None, total=None, degrees=None, degrees_total=None):
        """Set how far an agent may move a cell: a level ("careful", "normal", "free"), or numbers of one's own (per
        cent and degrees, for one change and for all together). Does not switch the agent on or off. Returns
        agent_state(). ValueError for a level or numbers that make no sense."""
        with self._lock:
            self._agent_limits = self._limits_from(level, step, total, degrees, degrees_total)
            self._revision += 1
            return self.agent_state()

    def agent_allow(self, on, tables=None, level=None, step=None, total=None, degrees=None, degrees_total=None):
        """Switch changing the unit's tables on or off for agents. Switching on may set the limits (see
        agent_limits) and keep the agent to some tables (their parameter numbers; "all" or an empty list lets it
        change any table again). What is not given stays as it was. Returns agent_state(). ValueError, with the
        reason, where the unit's tune cannot be changed at all, or for limits and tables that make no sense."""
        with self._lock:
            self._revision += 1
            if not on:
                self._agent_on = False
                return self.agent_state()
            can, why = self._live_state()
            if not can:
                raise ValueError(why)
            limits = self._limits_from(level, step, total, degrees, degrees_total)
            if tables == "all" or (isinstance(tables, (list, tuple)) and not tables):
                self._agent_tables = None
            elif tables is not None:
                kinds = catalog.tables(self.compat)
                try:
                    chosen = [int(parameter) for parameter in tables]
                except (TypeError, ValueError):
                    raise ValueError("Tables are named by their parameter numbers.")
                unknown = [parameter for parameter in chosen if parameter not in kinds]
                if unknown:
                    raise ValueError("This unit has no table %s." % ", ".join(str(p) for p in unknown))
                self._agent_tables = chosen
            self._agent_limits, self._agent_on = limits, True
            return self.agent_state()

    def _agent_may(self, parameter=None):
        """ValueError, with the reason, unless an agent may change the unit's tune now (and this table of it)."""
        can, why = self._live_state()
        if not can:
            raise ValueError(why)
        if not self._agent_on:
            raise ValueError("Changing the unit's tables is not switched on for agents. A person switches it on in fttune's "
                             "menu (Let an agent change tables); until then the tune can only be read.")
        if self._file_shown() is not None:
            raise ValueError("A tune file is open on the page, so what is on show (and what read_table gives) is that file "
                             "and not the tune the unit runs. Someone has to go back to the unit's tune on the page first.")
        if parameter is None:
            return
        kinds, kept_to = catalog.tables(self.compat), self._agent_table_list()
        if parameter not in kinds:
            raise ValueError("This unit has no table %d. list_tables gives the tables it has." % parameter)
        if kept_to is not None and parameter not in kept_to:
            raise ValueError("%s is not one of the tables an agent may change here. Those are: %s." % (
                kinds[parameter].title, ", ".join("%s (%d)" % (kinds[p].title, p) for p in kept_to if p in kinds)))

    def _vitals_now(self):
        """The main engine values right now, by name and unit; nothing if no live values are arriving."""
        frame = self.frame()
        if frame["age"] is None or frame["age"] > self._stalled_after_s:
            return {}
        channels = catalog.channels(self.compat)
        numbers = {channel.key: number for number, channel in channels.items()}
        found = {}
        for key in catalog.VITALS:
            number = numbers.get(key)
            if number in frame["values"]:
                channel = channels[number]
                found["%s (%s)" % (channel.label, channel.unit) if channel.unit else channel.label] = frame["values"][number]
        return found

    @staticmethod
    def _cells_between(table, rows, columns):
        """The cells of a table whose row and column values lie in two ranges (each [from, to], ends included)."""
        try:
            (row_from, row_to), (column_from, column_to) = sorted(float(v) for v in rows), sorted(float(v) for v in columns)
        except (TypeError, ValueError):
            raise ValueError("A range along an axis is given as [from, to], in the values of that axis.")
        chosen = [(r, c) for r, row in enumerate(table["rows"]) if row_from - 1e-9 <= row <= row_to + 1e-9
                  for c, column in enumerate(table["columns"]) if column_from - 1e-9 <= column <= column_to + 1e-9]
        if not chosen:
            raise ValueError("%s has no cell between %g and %g along its rows and %g and %g along its columns. Its rows "
                             "are at %s, its columns at %s." % (table["title"], row_from, row_to, column_from, column_to,
                                                               ", ".join("%g" % v for v in table["rows"]),
                                                               ", ".join("%g" % v for v in table["columns"])))
        return chosen

    def agent_apply(self, parameter, cells, operation, value=None, along=None, rows=None, columns=None):
        """An agent's change to cells of one table of the tune the unit runs (see edit.new_values for the operations).

        The cells are named either as [row, column] pairs (``cells``), or by where they lie: ``rows`` and
        ``columns``, each a range [from, to] in the values of that axis, ends included. Returns {"cells", "table",
        the units of the axes and of the cells, "changed": [{row, column, row_value, column_value, before, after}],
        "engine": the main engine values at that moment}. ValueError, with the reason, when it may not, or when
        the change is beyond its limits.
        """
        parameter = int(parameter)
        with self._lock:
            self._agent_may(parameter)
            limits = self._agent_limits

            def within_limits(kind, table, new):
                limits.check(kind, table, (self.live.baseline(kind.parameter) if self.live else None) or table, new)

            if cells is not None and (rows is not None or columns is not None):
                raise ValueError("Name the cells either as [row, column] pairs or by ranges along both axes, not both ways.")
            if cells is None:
                if rows is None or columns is None:
                    raise ValueError("Name the cells: as [row, column] pairs, or by a range along the rows and one along "
                                     "the columns.")
                shown = self.table(parameter)
                if shown is None:
                    raise ValueError("The unit has no such table to change.")
                chosen = self._cells_between(shown, rows, columns)
            else:
                if not isinstance(cells, (list, tuple)) or not all(isinstance(c, (list, tuple)) and len(c) == 2 for c in cells):
                    raise ValueError("cells are given as [row, column] pairs")
                chosen = [(int(row), int(column)) for row, column in cells]
            done = self._changing("agent", lambda live: live.apply(parameter, chosen, str(operation), value, along,
                                                                   check=within_limits))
            table = self.table(parameter)
            return {"cells": done["cells"], "table": table["title"], "row_unit": table["row_unit"],
                    "column_unit": table["column_unit"], "value_unit": table["value_unit"],
                    "changed": [dict({"row": c["row"], "column": c["column"], "row_value": table["rows"][c["row"]],
                                      "column_value": table["columns"][c["column"]], "before": c["before"], "after": c["after"]},
                                     **({"by_unit": True} if c.get("by_unit") else {}))
                                for c in done["changed"]],
                    "engine": self._vitals_now()}

    def live_on_table(self, parameter, channels, seconds=30.0):
        """Where on one of the unit's tables the engine was in the last ``seconds``, and what some live values read
        there. Nothing is waited for: it is worked out from the live values the app has kept (ten minutes at most).

        Per visited cell: its row and column values, what the table holds there, how many readings fell nearest to
        it and for how long, and each channel's lowest, mean and highest. KeyError for a table the unit does not
        have; ValueError where it is not known which live values run along the table's axes, or without a unit.
        """
        with self._lock:
            unit, compat = self.unit, self.compat
            if unit is None or compat is None or self.opened is not None:
                raise ValueError("There is no unit whose tune is on show to lay live values over.")
            shown = self.table(int(parameter))
        if shown is None:
            raise KeyError(parameter)
        if shown["row_channel"] is None or shown["column_channel"] is None or not shown["rows"] or not shown["columns"]:
            raise ValueError("It is not known which live values run along the axes of %s, so nothing can be laid over it. "
                             "That is known for the six main tables." % shown["title"])
        known = catalog.channels(compat)
        along = (known[shown["row_channel"]], known[shown["column_channel"]])
        wanted = [known[int(number)] for number in channels if int(number) in known]
        shaped = tables_module.Table(None, shown["rows"], shown["columns"], shown["cells"])
        frames = unit.live.history(float(seconds))
        cells, readings = {}, 0
        for _, raw in frames:
            if along[0].id not in raw or along[1].id not in raw:
                continue
            r, c = shaped.locate(along[0].value(raw[along[0].id]), along[1].value(raw[along[1].id]))
            seen = cells.setdefault((int(round(r)), int(round(c))), [0, {}])
            seen[0] += 1
            readings += 1
            for channel in wanted:
                if channel.id in raw:
                    value = channel.value(raw[channel.id])
                    stats = seen[1].setdefault(channel.label, [0, 0.0, value, value])
                    stats[0], stats[1], stats[2], stats[3] = stats[0] + 1, stats[1] + value, min(stats[2], value), max(stats[3], value)
        span = frames[0][0] - frames[-1][0] if len(frames) > 1 else 0.0
        each = span / (len(frames) - 1) if len(frames) > 1 else 0.0
        now = None
        if frames and along[0].id in frames[-1][1] and along[1].id in frames[-1][1]:
            row_value, column_value = (along[i].value(frames[-1][1][along[i].id]) for i in (0, 1))
            r, c = shaped.locate(row_value, column_value)
            now = {"row_value": round(row_value, 4), "column_value": round(column_value, 4),
                   "nearest_row": shown["rows"][int(round(r))], "nearest_column": shown["columns"][int(round(c))]}
        axis = lambda channel, unit: {"id": channel.id, "label": channel.label, "unit": unit or channel.unit}
        return {"table": {"parameter": shown["parameter"], "title": shown["title"], "value_unit": shown["value_unit"]},
                "row_axis": axis(along[0], shown["row_unit"]), "column_axis": axis(along[1], shown["column_unit"]),
                "seconds": round(span, 2), "readings": readings,
                "cells": [{"row": shown["rows"][i], "column": shown["columns"][j], "table_value": shown["cells"][i][j],
                           "readings": n, "seconds": round(n * each, 2),
                           "values": {label: {"min": round(low, 4), "mean": round(total / count, 4), "max": round(high, 4)}
                                      for label, (count, total, low, high) in stats.items()}}
                          for (i, j), (n, stats) in sorted(cells.items())],
                "engine_now": now}

    def agent_setting(self, path, value):
        """An agent changes one setting of the tune the unit runs, within its limits (onunit.Limits.check_setting).
        Returns {"before", "after", "engine": the main live values then}. ValueError, with the reason, when it may not."""
        with self._lock:
            self._agent_may()
            if self._agent_table_list() is not None:
                raise ValueError("An agent is kept to some tables here, and so changes no settings.")
            limits = self._agent_limits
        answer = self.edit_setting(path, value, who="agent", check=limits.check_setting)
        with self._lock:
            answer["engine"] = self._vitals_now()
        return answer

    # ---- notes about the car: what one session learned, for the next one -----------------------------------

    def _notes_file(self):
        if self.source != "usb" or self.status is None:
            return None
        unit = "".join(ch for ch in self.status.serial if ch.isalnum()) or "unit"
        return os.path.join(self.notes_folder, "%s.md" % unit)

    def notes(self):
        """What was written down about this car: {"notes": the text, "file": where it is kept, if in a file}."""
        with self._lock:
            path = self._notes_file()
            if path is None:
                return {"notes": "".join(self._notes_here), "file": None}
            try:
                with open(path, encoding="utf-8") as fh:
                    return {"notes": fh.read(), "file": path}
            except OSError:
                return {"notes": "", "file": path}

    def add_note(self, text, who="agent"):
        """Write one note down, with the date and who wrote it. ValueError for an empty or an overlong one."""
        text = " ".join(str(text).split())
        if not text or len(text) > 2000:
            raise ValueError("A note is some words, at most 2000 characters.")
        line = "- %s (%s): %s\n" % (time.strftime("%Y-%m-%d %H:%M"), who, text)
        with self._lock:
            path = self._notes_file()
            if path is None:
                self._notes_here.append(line)
            else:
                os.makedirs(self.notes_folder, exist_ok=True)
                with open(path, "a", encoding="utf-8") as fh:
                    fh.write(line)
        return self.notes()

    def agent_undo(self):
        """Take the latest change to the unit's tune back (whoever made it); what it was, or None."""
        with self._lock:
            self._agent_may()
            return self.edit_undo(who="agent")

    def agent_revert(self):
        """Put every changed table of the unit back as it was before the changes (or when last kept); their names."""
        with self._lock:
            self._agent_may()
            return self.edit_revert(who="agent")

    def _edit_state(self):
        """What can be changed right now. ``live``: changes go to the unit as they are made. ``settings``: settings
        can be changed too, not only table cells. ``undo``: how many changes can be taken back."""
        if self._file_shown() is not None:
            draft = self.draft if self.draft is not None and self.draft.original is self._file_shown() else None
            return {"can": True, "why": None, "changes": draft.changes() if draft else [],
                    "undo": draft.undo_count if draft else 0, "live": False, "settings": True}
        can, why = self._live_state()
        live = self._live_changes() if can else None
        return {"can": can, "why": why, "changes": live.changes() if live else [],
                "undo": live.undo_count if live else 0, "live": can, "settings": can and self.unit_tune is not None}

    def _shown_compat(self):
        return self.opened.compat if self.opened is not None else self.compat

    # ---- sending the tune file that is open to a spare map slot of the unit ---------------------------
    # The agreed way: only to a slot that is not in use, what the slot held is kept in a file first, everything
    # written is read back and compared, and the unit is switched to the new tune only when asked afterwards.

    def _slot_in_use(self):
        return None if self.unit is None else self.unit.live.snapshot()[3]

    def _reach_state(self):
        """(whether there is a tune file open and a unit with a spare map slot for it, why not): what a sending
        needs, and a rehearsal of one."""
        if self.unit is None or self.status is None:
            return False, "No unit is connected to send a tune to."
        if self.opened is None:
            return False, "Open the tune file to send first: what is shown now is the tune the unit itself holds."
        if self._slot_in_use() is None:
            return False, "The unit has not said which of its map slots is in use."
        if _slot_count(self.status) < 2:
            return False, "This unit has one map slot only, so there is no spare one to send a tune to."
        if self._harness is None:
            self._harness = sending.harness() is not None
        if not self._harness:
            return False, ("FuelTech's own code cannot be run on this computer (it needs dotnet and the built harness), "
                           "and without it fttune does not know what to send.")
        return True, None

    def _send_state(self):
        """(whether the tune file that is open can be sent to the unit, why not)."""
        can, why = self._reach_state()
        if can and self.source == "usb" and not self.allow_writes:
            return False, ("Writing to a real unit is locked: it has never been tried on one. Read \"Sending a tune to a "
                           "unit\" in the README first; fttune then has to be started with --allow-writes.")
        return can, why

    def _engine_must_be_stopped(self, unit, rule="A tune is only sent, and a map only selected, with the engine stopped."):
        """ValueError unless a real unit's engine is known to stand still. (The simulated engine is not asked.)"""
        if self.source != "usb":
            return
        raw, age, _, _ = unit.live.snapshot()
        if age is None or age > self._stalled_after_s or catalog.RPM not in raw:
            raise ValueError("fttune cannot see the engine speed right now, so it cannot tell that the engine is stopped.")
        if raw[catalog.RPM] != 0:
            raise ValueError("The engine is running. %s" % rule)

    def _named(self, parameters):
        """Parameters by what they are called on the page."""
        kinds = catalog.tables(self.compat) if self.compat is not None else {}
        return [kinds[n].title if n in kinds else "settings block %d" % n for n in parameters]

    def unit_slots(self):
        """The map slots of the unit: [{slot (counted from 0), name, in_use}]. ValueError without a unit."""
        with self._lock:
            unit, status = self.unit, self.status
        if unit is None or status is None:
            raise ValueError("No unit is connected.")
        active = unit.live.snapshot()[3]
        slots = []
        for index in range(_slot_count(status)):
            try:
                name = unit.slot_name(index, active_slot=active or 0)
            except IOError:
                name = None
            slots.append({"slot": index, "name": name, "in_use": index == active})
        return slots

    def send_tune(self, slot):
        """Start sending the tune file that is open (with its changes) into map slot ``slot``, counted from 0.

        Returns at once with the first state of the sending; state()["sending"] tells how it goes and what
        came of it. ValueError, with the reason, if it may not be sent.
        """
        with self._lock:
            can, why = self._send_state()
            if not can:
                raise ValueError(why)
            if self.sending is not None and self.sending["stage"] not in OVER:
                raise ValueError("A tune is being sent already.")
            unit, active, slot = self.unit, self._slot_in_use(), int(slot)
            if not 0 <= slot < _slot_count(self.status):
                raise ValueError("The unit has no map slot %d." % (slot + 1))
            if slot == active:
                raise ValueError("Map slot %d is the one in use. A tune is only ever sent to another slot, so that the map "
                                 "the engine runs on stays as it is." % (slot + 1))
            self._engine_must_be_stopped(unit)
            draft = self.draft if self.draft is not None and self.draft.original is self.opened else edit.Draft(self.opened)
            data, name = draft.save(), os.path.basename(self.opened.path)
            self._checked_slot = None
            self.sending = {"slot": slot, "file": name, "stage": "preparing", "done": 0, "total": 0, "problem": None,
                            "result": None, "rehearsal": False}
            first = dict(self.sending)
        threading.Thread(target=self._send, args=(unit, data, name, slot, active, unit.status_payload),
                         name="fttune-send", daemon=True).start()
        return first

    def rehearse_send(self, slot):
        """Start a rehearsal of sending the tune file that is open (with its changes) into map slot ``slot``,
        counted from 0: FT Manager's code prepares what would be sent, what that slot holds is read as a sending
        would read it, and the map in use is compared with the tune parameter by parameter. Nothing is written,
        so a real unit that is locked for writing can be rehearsed with.

        Returns at once; state()["sending"], with "rehearsal" true, tells how it goes and what came of it.
        ValueError, with the reason, if it cannot be made.
        """
        with self._lock:
            can, why = self._reach_state()
            if not can:
                raise ValueError(why)
            if self.sending is not None and self.sending["stage"] not in OVER:
                raise ValueError("A tune is being sent, or a sending rehearsed, already.")
            unit, active, slot = self.unit, self._slot_in_use(), int(slot)
            if not 0 <= slot < _slot_count(self.status):
                raise ValueError("The unit has no map slot %d." % (slot + 1))
            if slot == active:
                raise ValueError("Map slot %d is the one in use. A tune is only ever sent to another slot, so there is "
                                 "no sending to it to rehearse." % (slot + 1))
            self._engine_must_be_stopped(unit, "A rehearsal asks the unit for several hundred parameters in a few seconds: "
                                               "it is made with the engine stopped.")
            draft = self.draft if self.draft is not None and self.draft.original is self.opened else edit.Draft(self.opened)
            data, name = draft.save(), os.path.basename(self.opened.path)
            self.sending = {"slot": slot, "file": name, "stage": "preparing", "done": 0, "total": 0, "problem": None,
                            "result": None, "rehearsal": True}
            first = dict(self.sending)
        threading.Thread(target=self._rehearse, args=(unit, data, name, slot, active, unit.status_payload),
                         name="fttune-rehearse", daemon=True).start()
        return first

    def _rehearse(self, unit, data, name, slot, active, status_payload):
        def tell(stage, done, total):
            with self._lock:
                if self.sending is not None:
                    self.sending.update(stage=stage, done=done, total=total)

        folder = tempfile.mkdtemp(prefix="fttune-rehearse-")
        found = plan = None
        try:
            path = os.path.join(folder, "tune.ftm")
            with open(path, "wb") as fh:
                fh.write(data)
            plan = sending.plan_for(path, slot, status_payload, active)
            found = sending.rehearse(unit, plan, progress=tell)
            problem = found.problem
        except (sending.SendError, ValueError, IOError) as exc:
            problem = "The rehearsal could not be made: %s. Nothing was written." % str(exc).rstrip(".")
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        result = None
        if found is not None:
            compared = len([write for write in plan.writes if write.slot == plan.slot])
            result = {"slot": slot, "rehearsal": True, "total": len(plan.writes), "tune_format": plan.tune_format,
                      "unit_format": plan.unit_format, "read": len(found.held), "unread": self._named(found.unread),
                      "lacks": len([kept for kept in found.held.values() if kept is None]),
                      "in_both": len(found.in_both), "alike": len(found.alike),
                      "in_use": {"slot": active, "compared": compared, "same": len(found.same),
                                 "differing": self._named(entry["parameter"] for entry in found.differing),
                                 "absent": self._named(found.absent), "locked": self._named(found.locked),
                                 "unread": self._named(found.unread_in_use)}}
        with self._lock:
            if self.sending is None:
                return                                  # closed meanwhile
            self.sending.update(stage="done" if found is not None and found.problem is None else "failed",
                                problem=problem, result=result)

    def _send(self, unit, data, name, slot, active, status_payload):
        def tell(stage, done, total):
            with self._lock:
                if self.sending is not None:
                    self.sending.update(stage=stage, done=done, total=total)

        folder = tempfile.mkdtemp(prefix="fttune-send-")
        outcome = problem = None
        try:
            path = os.path.join(folder, "tune.ftm")
            with open(path, "wb") as fh:
                fh.write(data)
            plan = sending.plan_for(path, slot, status_payload, active)
            outcome = sending.carry_out(unit, plan, progress=tell,
                                        settle_s=0 if self.source == "demo" else sending.SETTLE_S)
            problem = outcome.problem
        except (sending.SendError, ValueError, IOError) as exc:
            problem = "Nothing was written: %s." % str(exc).rstrip(".")
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        result = None
        if outcome is not None:
            named = self._named
            result = {"slot": slot, "complete": outcome.complete, "verified": outcome.verified,
                      "written": len(outcome.written), "total": len(plan.writes), "unknown": named(outcome.unknown),
                      "differing": named(entry["parameter"] for entry in outcome.differing), "unread": named(outcome.unread),
                      "tune_format": plan.tune_format, "unit_format": plan.unit_format,
                      "kept_in": self._keep_before(outcome, name) if outcome.before else None}
        with self._lock:
            if self.sending is None:
                return                                  # closed meanwhile
            self._checked_slot = slot if outcome is not None and outcome.verified else None
            self._tables = {key: value for key, value in self._tables.items() if key[0] != slot}     # that slot holds something else now
            self.sending.update(stage="done" if outcome is not None and outcome.complete else "failed", problem=problem,
                                result=result)

    def _keep_before(self, outcome, name):
        """Write what the slot held before the sending to a file; returns where."""
        os.makedirs(self.backups, exist_ok=True)
        slot = outcome.plan.slot
        # named after the unit it came from, so that what a simulated unit held is never taken for a real one's
        unit = "".join(ch for ch in (self.status.serial if self.status is not None else "") if ch.isalnum()) or "unit"
        path = os.path.join(self.backups, "%s-slot-%d-before-%s.json" % (unit, slot + 1, time.strftime("%Y%m%d-%H%M%S")))
        with open(path, "w") as fh:
            json.dump({"what": "what map slot %d of the unit held before the tune file %s was sent to it: each parameter as "
                               "the unit gave it (hex), null where the slot had none" % (slot + 1, name),
                       "unit": self.status.serial if self.status is not None else None, "slot": slot + 1,
                       "taken": time.strftime("%Y-%m-%d %H:%M:%S"), "tune_sent": name,
                       "parameters": {str(number): None if kept is None else kept.hex()
                                      for number, kept in outcome.before.items()}}, fh, indent=0)
        return path

    def activate_slot(self, slot):
        """Make the slot a tune was just sent to (and read back the same) the map in use; returns the slot in use after.

        ValueError, with the reason, for any other slot, with a real unit's engine running, or where writing is locked.
        """
        with self._lock:
            can, why = self._send_state()
            if not can:
                raise ValueError(why)
            slot = int(slot)
            if slot != self._checked_slot:
                raise ValueError("Only the slot a tune was just sent to, and read back the same, can be selected from here. "
                                 "Any slot can be selected on the unit's own screen.")
            unit, active = self.unit, self._slot_in_use()
            self._engine_must_be_stopped(unit)
        try:
            if not unit.acknowledged(units.activate_request(slot, active)):
                raise ValueError("The unit says it has no setting for the map in use.")
        except IOError as exc:
            raise ValueError("The unit did not take the change: %s." % exc)
        deadline = time.monotonic() + 3.0
        while unit.live.snapshot()[3] != slot and time.monotonic() < deadline:
            time.sleep(0.05)
        with self._lock:
            self._checked_slot = None
        return unit.live.snapshot()[3]

    def open_demo(self, path, active_slot=0):
        """A simulated unit that holds the given map and runs a made-up engine."""
        self.close()
        tune = mapfile.MapFile(path)
        with self._lock:
            self.tune = tune
            self.demo = demo.DemoUnit(tune, active_slot=active_slot)
            self.source = "demo"
        self._attach(self.demo)
        self._keep()

    def open_usb(self):
        """The ECU on the USB cable, now or as soon as it turns up."""
        from ftflash import usb

        def plug():
            transport = usb.UsbTransport()
            problem = transport.layout_problem()
            if problem:
                transport.shutdown()
                raise IOError("this unit's USB interface is not what FT Manager expects: %s" % problem)
            return transport

        self.follow(plug, "usb")

    def follow(self, opener, source="usb"):
        """Use the unit that ``opener()`` connects to; keep trying while there is none."""
        self.close()
        with self._lock:
            self._opener, self.source = opener, source
        self._check()
        self._keep()

    def _attach(self, transport):
        link = Link(transport, poll_ms=20).start()
        unit = Unit(link)
        status = unit.status()
        with self._lock:
            self.link, self.unit = link, unit
            self._adopt(status, "The unit's firmware does not answer (ignition on?).")
            if self.status:
                self._rewatch()

    def _adopt(self, status, problem):
        """Take in the unit's answer to "who are you", or the lack of one."""
        self.status = status if status is not None and status.product_id in model.VALID_PRODUCT_IDS else None
        if self.status:
            self.compat, self.problem = self.status.compat, None
        else:
            self.problem = problem
            self._agent_on = False              # the unit is away: an agent starts from "off" when it is back
            self._revision += 1

    # ---- staying connected -------------------------------------------------------------------------

    def _keep(self):
        stop = self._stop = threading.Event()

        def run():
            while not stop.wait(self._check_every_s):
                self._check()

        self._keeper = threading.Thread(target=run, name="fttune-keeper", daemon=True)
        self._keeper.start()

    def _check(self):
        """Look after the connection: find the unit if there is none, ask again for live values if they stopped."""
        with self._lock:
            unit, opener = self.unit, self._opener
        if unit is None:
            if opener is not None:
                try:
                    self._attach(opener())
                except (TransportError, IOError) as exc:
                    with self._lock:
                        self.problem = str(exc)
            return
        if self.sending is not None and self.sending["stage"] not in OVER:
            return                                      # a tune is being sent: nothing else is asked of the unit
        if self.settings_from_unit:
            self._want_unit_tune(unit)
        age = unit.live.snapshot()[1]
        if self.status is not None and age is not None and age < self._stalled_after_s:
            return                                      # live values keep arriving: all is well
        status = unit.status(attempts=2)
        with self._lock:
            if self.unit is not unit:
                return                                  # closed meanwhile
            was_away = self.status is None
            self._adopt(status, "The unit stopped answering (ignition off, or the cable?).")
            if self.status:
                if was_away:
                    self._tables = {}                   # its map may have been changed while it was away
                    self._unit_tune_of = None           # and so may its settings: they are read again
                    if self._live_changes() is not None:
                        self.live.recheck()             # and what was only in its working memory may be gone
                        self._revision += 1
                self._rewatch()

    # ---- what there is ---------------------------------------------------------------------------

    @property
    def connected(self):
        return self.unit is not None and self.status is not None

    def _slot(self):
        if self.unit is None:
            return 0
        slot = self.unit.live.snapshot()[3]
        return 0 if slot is None else slot

    def state(self):
        with self._lock:
            compat, tune = self._shown_compat(), self._shown_tune()
            kinds = catalog.tables(compat) if compat is not None else {}
            ordered = [kinds[p] for p in catalog.MAIN_TABLES if p in kinds] + \
                      [k for p, k in kinds.items() if p not in catalog.MAIN_TABLES]
            channels = catalog.channels(self.compat) if self.compat is not None else {}
            by_key = {channel.key: number for number, channel in channels.items()}
            state = {
                "source": self.source, "connected": self.connected, "problem": self.problem,
                "unit": None, "map": None,
                "tables": [self._listed(k, tune) for k in ordered],
                "features": features.bundles(compat, tune) if compat is not None else [],
                "features_known": tune is not None,
                "viewing": {"file": os.path.basename(self.opened.path)} if self.opened is not None else None,
                "edit": self._edit_state(),
                "agent": self.agent_state(),
                "unit_settings": {"known": self.unit_tune is not None, "why": self._unit_tune_why},
                "revision": self._revision,
                "send": dict(zip(("can", "why"), self._send_state()), rehearse=self._reach_state()[0]),
                "sending": dict(self.sending) if self.sending is not None else None,
                "watching": [channels[i].describe() for i in self._watched() if i in channels],
                "standard": sorted(i for i in catalog.STANDARD_BROADCAST if i in channels),
                "vitals": [by_key[key] for key in catalog.VITALS if key in by_key],
            }
            if self.status is not None:
                s = self.status
                state["unit"] = {"product": _product(s.product_id), "serial": s.serial,
                                 "firmware": model.version_text(s.version), "map_format": s.compat,
                                 "bootloaders": "%s / %s" % (model.version_text(s.boot_ecu),
                                                             model.version_text(s.boot_ui)),
                                 "map_slots": _slot_count(s)}
            if tune is not None:
                state["map"] = {"name": tune.name, "file": tune.path,
                                "product": _product(tune.product_id), "map_format": tune.compat,
                                "firmware": model.version_text(tune.firmware_version)}
            return state

    @staticmethod
    def _listed(kind, tune):
        use = features.table(tune, kind) if tune is not None else None
        return {"parameter": kind.parameter, "title": kind.title, "section": kind.section, "key": kind.key,
                "main": kind.parameter in catalog.MAIN_TABLES, "bundle": kind.bundle, "feature": kind.bundle_name,
                "group": kind.group_name, "in_use": None if use is None else use["in_use"],
                "why": None if use is None else use["why"]}

    def search(self, query, limit=48):
        """Everything that has to do with some words: features (their FT Manager help text included), tables,
        settings of the tune and live values. Each result says what it is and where on the page it lives."""
        words = [word for word in query.lower().split() if word]
        if not words:
            return []

        def has(*texts):
            joined = " ".join(text.lower() for text in texts if text)
            return all(word in joined for word in words)

        def around(text):
            low = text.lower()
            at = min((low.find(word) for word in words if word in low), default=0)
            start = max(0, at - 60)
            return ("\u2026" if start else "") + text[start:at + 120].replace("\n", " ") + "\u2026"

        found = []                                      # (rank, result); a low rank comes first
        with self._lock:
            compat, tune = self._shown_compat(), self._shown_tune()
            if compat is not None:
                for entry in features.bundles(compat, tune):
                    key = entry["key"]
                    if not key:
                        continue
                    told = catalog.fueltech_help(key) or ""
                    state = ", switched off in this tune" if entry["on"] is False else ""
                    if has(entry["name"], entry["group"]):
                        found.append((0, {"kind": "feature", "title": entry["name"], "detail": entry["group"] + state,
                                          "go": "#feature/" + key}))
                    elif told and has(entry["name"], told):         # the words as written come before the words scattered
                        found.append((3 if " ".join(words) in told.lower() else 4,
                                      {"kind": "feature", "title": entry["name"], "detail": around(told),
                                          "go": "#feature/" + key}))
                    if entry["settings"]:
                        for setting in features.settings(tune, key):
                            if has(setting["setting"], setting["value"]):
                                found.append((2, {"kind": "setting", "title": setting["setting"],
                                                  "detail": "%s \u00b7 %s" % (setting["value"], entry["name"]),
                                                  "go": "#feature/" + key}))
                for kind in catalog.tables(compat).values():
                    use = features.table(tune, kind) if tune is not None else None
                    if has(kind.title, kind.key, kind.bundle_name, "off" if use and not use["in_use"] else ""):
                        found.append((1, {"kind": "table", "title": kind.title,
                                          "detail": "%s \u203a %s" % (kind.group_name, kind.bundle_name),
                                          "go": "#tables/%d" % kind.parameter}))
            channels = catalog.channels(self.compat if self.compat is not None else catalog.NEWEST)
        for channel in channels.values():
            if has(channel.label, channel.key, "extra" if channel.hidden else ""):
                detail = "live value" + (", " + channel.unit if channel.unit else "") + (", extra" if channel.hidden else "")
                found.append((2, {"kind": "channel", "title": channel.label, "detail": detail,
                                  "go": "#live/%d" % channel.id}))
        found.sort(key=lambda pair: (pair[0], pair[1]["title"].lower()))
        results, taken = [], {}
        for _, result in found:                         # a few of each kind, so that one kind does not crowd out the rest
            if taken.get(result["kind"], 0) < 12 and len(results) < limit:
                taken[result["kind"]] = taken.get(result["kind"], 0) + 1
                results.append(result)
        return results

    def feature(self, item):
        """One feature of the tune on show: whether it is on, its settings and its tables. None if it has none."""
        with self._lock:
            compat, tune = self._shown_compat(), self._shown_tune()
            kinds = [k for k in catalog.tables(compat).values() if k.bundle == item] if compat is not None else []
            if not kinds:
                return None
            state = features.feature(tune, item) if tune is not None else None
            return {"key": item, "name": kinds[0].bundle_name, "group": kinds[0].group_name,
                    "on": None if state is None else state["on"],
                    "switches": [] if state is None else state["settings"],
                    "settings": features.settings(tune, item) if tune is not None else [],
                    "settings_known": tune is not None,
                    "help": catalog.fueltech_help(item),
                    "tables": [self._listed(k, tune) for k in kinds]}

    def table(self, parameter, slot=None, fresh=False):
        """One table as plain data, or None if this unit or file has no such table.

        A table read from a unit is kept, so asking again costs nothing; ``fresh`` reads it again
        (the map can be changed on the unit's own screen).
        """
        with self._lock:
            compat = self._shown_compat()
            if compat is None:
                return None
            kind = catalog.tables(compat).get(parameter)
            if kind is None:
                return None
            if self.unit is None or self.opened is not None:
                tune = self._shown_tune()
                table = tune.table(parameter) if tune else None
                return table.describe() if table is not None else None
            slot = self._slot() if slot is None else slot
            if fresh or (slot, parameter) not in self._tables:
                try:
                    table = self.unit.read_table(kind, slot)
                except Protected:
                    table = None
                described = table.describe() if table is not None else None
                if described is not None:
                    described["slot"], described["read_at"] = slot, time.time()
                self._tables[(slot, parameter)] = described
            return self._tables[(slot, parameter)]

    # ---- live values -------------------------------------------------------------------------------

    def _watched(self):
        return sorted(set(catalog.STANDARD_BROADCAST) | set(self._extra))

    def _rewatch(self):
        if self.unit is not None:
            try:
                self.unit.watch(self._watched(), wait_s=0.5)
            except TransportError:
                pass            # no live values will arrive; the connection check notices and asks again

    def watch(self, channel_ids):
        """Watch these channels in addition to the ones FT Manager always asks for."""
        with self._lock:
            known = catalog.channels(self.compat) if self.compat is not None else {}
            self._extra = sorted({int(i) for i in channel_ids if int(i) in known})
            self._rewatch()

    def frame(self):
        """The newest live values, scaled: {values: {channel number: value}, slot, rate, age}."""
        unit, compat = self.unit, self.compat
        if unit is None or compat is None:
            return {"values": {}, "slot": None, "rate": 0.0, "age": None, "revision": self._revision}
        raw, age, rate, slot = unit.live.snapshot()
        channels = catalog.channels(compat)
        values = {number: round(channels[number].value(value), 4) for number, value in raw.items() if number in channels}
        return {"values": values, "slot": slot, "rate": round(rate, 1), "age": None if age is None else round(age, 3),
                "revision": self._revision}
