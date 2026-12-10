"""What the app knows at any moment: which ECU or map file it has, its tables, its live values.

The web UI and the agent tools both go through this one object, so they see the same thing.
Towards the ECU everything here only reads, with two exceptions that write: send_tune and
activate_slot (a tune file into a spare map slot), and the edit_ methods when what is on show is
the ECU's own tune (cells of its tables, in its working memory; edit_keep writes them to flash).
All of these are locked for a real ECU unless the session was made with allow_writes, and so is having it switch
an output on to try the wiring (bench, pins.py), which changes nothing of the tune.
rehearse_send does what send_tune does up to the first write and stops there; it is not locked.
"""
import json
import os
import shutil
import tempfile
import threading
import time
import urllib.parse

from . import autotune, catalog, computed, demo, edit, features, finding, i18n, layout, mapfile, offline, onunit, places, screens
from . import sending
from . import prefs as prefs_module
from . import scope as scope_module
from . import pins as pins_module
from . import tables as tables_module
from . import unit as units
from . import logfile, logmemory
from .i18n import english, later, reason, said, tr
from .link import Link
from .report import Failures, status_answer
from .unit import Protected, Unit
from ftflash import model                                           # noqa: E402  (link made it importable)
from ftflash.transport import TransportError                        # noqa: E402
from ftflash.usb import NotFound                                    # noqa: E402


def _product(product_id):
    return model.PRODUCT_NAMES[product_id] if product_id in model.PRODUCT_NAMES else tr("product %d") % product_id


BACKUPS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backups")
JOURNAL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "journal")
NOTES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "notes")
ECU_LOGS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "logs")     # logs read out of an ECU
# an ECU's tune as last known, kept while the ECU is away, with what was changed meanwhile (offline.py)
OFFLINE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "offline")
# what the engine was doing when a change was made, for the journal: its name there, the unit's name for the channel
ENGINE_AT_A_CHANGE = (("rpm", "RPMIndex"), ("map", "MAPIndex"), ("tps", "TPSIndex"), ("lambda", "LambdaMF_Index"),
                      ("engine_temp", "EngineTempIndex"))
OVER = ("done", "failed")               # the stages of a sending in which it no longer runs
# what autotune is fed of each live packet: its name there, the ECU's name for the channel
AUTOTUNE_READS = (("rpm", "RPMIndex"), ("map", "MAPIndex"), ("tps", "TPSIndex"), ("tps_rate", "DeltaTPS_Index"),
                  ("lam", "LambdaMF_Index"), ("target", "LambdaTargetIndex"), ("correction", "LambdaCorrectionIndex"),
                  ("temp", "EngineTempIndex"), ("pulse", "InjBankAIndex"))


def _slot_count(status):
    return 1 if status.product_var == 800 else 3 if status.compat > 170 else 4 if status.compat >= 158 else 5


def unsaved_in(folder, unit, slot):
    """What an ECU's journal says was changed in its working memory and never saved since (nor put back, nor found
    lost), for one map slot counted as the journal counts them, from 1:
    {parameter: {"cells": {(row, column): [value before, value written]}, "settings": {path: [before, now]}}}."""
    try:
        names = sorted(name for name in os.listdir(folder) if name.startswith(unit + "-") and name.endswith(".jsonl"))
    except OSError:
        return {}
    pending = {}
    for name in names:
        try:
            with open(os.path.join(folder, name)) as fh:
                lines = fh.readlines()
        except OSError:
            continue
        for line in lines:
            try:
                entry = json.loads(line)
                parameter, what = int(entry["parameter"]), entry["what"]
                cells = [((int(c["row"]), int(c["column"])), c["before"], c["after"]) for c in entry.get("cells") or []]
            except (ValueError, KeyError, TypeError):
                continue
            if entry.get("slot") != slot:
                continue
            if what in ("keep", "revert", "lost"):
                pending.pop(parameter, None)
            if what not in ("change", "undo"):
                continue
            held = pending.setdefault(parameter, {"cells": {}, "settings": []})
            if "setting" in entry:
                held["settings"].append((entry["setting"], entry.get("before"), entry.get("after")))
            elif what == "undo" and not cells and held["settings"]:
                held["settings"].pop()          # a setting taken back, from when the journal did not say which
            for at, before, after in cells:
                held["cells"].setdefault(at, [before, after])[1] = after
    found = {}
    for parameter, held in pending.items():
        settings = {}
        for path, before, after in held["settings"]:
            settings.setdefault(path, [before, after])[1] = after
        cells = {at: pair for at, pair in held["cells"].items() if pair[0] != pair[1]}
        settings = {path: pair for path, pair in settings.items() if pair[0] != pair[1]}
        if cells or settings:
            found[parameter] = {"cells": cells, "settings": settings}
    return found


def _in_the_app():
    """Said after "started with --allow-writes" in the installed app, where that switch is in the icon's menu."""
    return " " + tr("In the fttuner app, that is Allow writing to the ECU, in its icon's menu.") if places.installed() else ""


PAGE = 18                               # what the page needs of this program: it says so when it is given less


def _rows_of(blocks, title=""):
    """Every field of a page's blocks: (the field, the title of its block)."""
    for block in blocks:
        own = block["title"] or title
        for row in block["rows"] + ([dict(block["switch"], label=block["switch"]["label"] or tr("Enabled"))] if block.get("switch") else []):
            yield row, own
        yield from _rows_of(block.get("blocks", []), own)


def _labels_of(blocks):
    """The names on a page's blocks: of each block and each field."""
    for block in blocks:
        yield from filter(None, [block["title"]] + [row["label"] for row in block["rows"]])
        yield from _labels_of(block.get("blocks", []))


def _notes_of(blocks):
    """FT Manager's notes on a page's blocks and fields."""
    for block in blocks:
        yield from filter(None, list(block.get("notes") or []) + [row.get("hint") for row in block["rows"]])
        yield from _notes_of(block.get("blocks", []))


class _TuneMoved(Exception):
    """The ECU's tune was read again while a change to it was being worked out."""


def _choices(compat, path):
    """The names a setting with named choices takes in a map format, or None where that is not known."""
    try:
        return layout.choices(compat, path)
    except layout.Unknown:
        return None


class _Run:
    """One run of autotune: its controller, whose run it is, and the ECU, map slot and table it works on."""

    def __init__(self, number, who, unit, slot, kind, tuner, dead, target, channels, name):
        self.number, self.who, self.unit, self.slot, self.kind = number, who, unit, slot, kind
        self.parameter = kind.parameter
        self.tuner = tuner
        self.dead = dead                        # {"ms", "from"}: the injectors' dead time it works with
        self.target = target                    # the parameter of the ECU's lambda target table it uses, or None
        self.channels = channels                # {name in a reading: the channel}, those the ECU has
        self.name = name                        # the ECU's, as its journal is called: its record is kept by it
        self.state, self.said = "running", None     # said: why it stopped by itself, kept for later
        self.packets = 0                        # the live packets it has been fed, counted as unit.Live counts them
        self.stop = self.thread = None
        self.checked = self.targeted = 0.0      # when it was last handed the table, and the target table
        # whether it knows the table as the ECU holds it: not once the ECU was away, nor when taken up from disk,
        # until it has been read again (Session._autotune_meet)
        self.met = True
        self.lost_said = None                   # what it said of changes the ECU lost: unsaid once they are written

    def unsay_lost(self):
        """What the ECU lost is written again, or put back: what it said of that no longer holds."""
        if self.said is not None and self.said is self.lost_said:
            self.said = None


class Session:
    def __init__(self, check_every_s=1.0, stalled_after_s=2.0, allow_writes=False, backups=BACKUPS, journal=JOURNAL,
                 settings_from_unit=False, notes=NOTES, prefs=None, ecu_logs=ECU_LOGS, offline=None):
        self._lock = threading.RLock()
        self.prefs = prefs or prefs_module.Prefs(None)      # what a person chose once (kept in a file by the app)
        self._seen = {}                         # the tune on show as FT Manager would show it, kept until the tune changes:
        #                                         one for each language it is shown in
        self._found = {}                        # what the search looks through, for what is on show: (its key, finding.Index),
        #                                         one for each language
        self.notes_folder = notes               # where what was learned about a car is written down for the next session
        self._notes_here = []                   # the same for a simulated unit: kept only while fttune runs
        # The settings of the tune a unit runs: the whole tune is read out of the unit, in the background, once it is
        # connected (the app asks for this; it takes some seconds), and made a tune of by the layout of its map format.
        self.settings_from_unit = settings_from_unit
        self.unit_tune = None                   # the tune the unit runs, settings and all, as it is now
        self._unit_tune_base = None             # ... as it was read, or last saved to the unit: what changes are counted from
        self._unit_tune_of = None               # (the unit, the map slot) it was read from, also when that failed
        self._unit_tune_why = None              # why there is none
        self._unit_tune_unread = set()          # its settings fttune does not reproduce exactly: not read, not changed
        self._reading_tune = False
        self._setting_turn = threading.Lock()   # held while one setting is changed: they are taken one after another
        # The ECU's tune kept while the ECU is away (offline.Copy): on show then, and changed like a tune file. Once the
        # ECU is back it stays on show until a person said what becomes of its changes (differences, write_differences,
        # drop_copy). Kept on disk too, for a real ECU: in this folder (beside the journal's own where neither was
        # given; nowhere for a journal kept elsewhere, unless a folder is named).
        self.offline = offline if offline is not None else OFFLINE if journal == JOURNAL else None
        self.copy = None
        self._copy_looked = None                # (the unit, its name, the map slot) a copy was looked for on disk for
        self._last_status = None                # the ECU's latest answer to "who are you": what it is while it is away
        self._last_slot = None                  # ... and the map slot it had in use
        self._writing_differences = False       # differences are being written to the ECU: no other is begun meanwhile
        self._differences_written = 0           # how many times they were: each is a step of undo of its own for a table
        self._copy_snapshot = None              # the ECU's tune (as read or saved) that was last written to disk
        self._copy_pending = None               # (the folder, a copy) still to be written there: _copy_flush
        self.allow_writes = allow_writes        # a real unit may be written to: only when fttune was started so
        self.backups = backups                  # where what a slot held before a tune was sent to it is kept
        self.journal = journal                  # where every change made to the tune a real unit runs is written down
        self.live = None                        # the changes made to the tune the unit runs (onunit.Changes), once there are any
        self._picked_up = None                  # (the unit, the map slot) the journal's unsaved changes were looked for on
        self._scoping = False                   # the unit's oscilloscope is running: nothing else is asked of the unit
        self._scope_coming = None               # (the reader, its samples, the rate, the seconds) of a capture being taken
        self._scope = None                      # the latest capture taken with it
        self.bench = pins_module.Bench(self)    # the ECU's inputs and outputs, and the testing of an output
        self._who = "page"                      # who is making the change that is being written (for the journal)
        # an agent changes nothing of a unit's tune until a person switches that on, and it is off again at every start
        self._agent_on, self._agent_tables, self._agent_limits = False, None, onunit.Limits()
        self._revision = 0                      # goes up whenever the unit's tune was changed, or what an agent may do:
        #                                         it travels with the live values, so a page sees what it did not do itself
        self.sending = None                     # the latest sending of a tune: how far it is, then what came of it
        self._checked_slot = None               # the slot a tune was sent to and read back the same, in this session
        self.logbook = logmemory.Logbook(self, ecu_logs)    # the ECU's own log memory, and logs being read out of it
        self.shelf = logfile.Shelf(None, ecu_folder=ecu_logs)   # the logs on offer (the server's, once it serves)
        self._check_every_s, self._stalled_after_s = check_every_s, stalled_after_s
        self._stop = None               # set to end the thread that keeps the connection up
        self._keeper = None
        self._opener = None             # makes a new connection to the unit, when it can be reached again
        self.source = "none"            # none | file | demo | usb
        self.problem = None
        self.failures = Failures()      # what failed since fttune started, for a report (report.py): kept over close()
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
        self._autotune = None           # the latest run of autotune (_Run), running or stopped; None: there is none
        self._autotune_runs = 0         # how many were begun: each run is a step of undo of its own
        self._autotune_looked = None    # the connection for which a run kept on disk was looked for

    # ---- sources ---------------------------------------------------------------------------------

    def close(self):
        run = self._autotune
        if run is not None and run.stop is not None:
            run.stop.set()
            if run.thread is not None and run.thread is not threading.current_thread():
                run.thread.join(timeout=5.0)
        if self._stop is not None:
            self._stop.set()
            if self._keeper is not threading.current_thread():
                self._keeper.join(timeout=5.0)
        with self._lock:
            self._copy_at_close()
            self.bench.forget()                 # an output being tested stops by itself: the ECU is asked nothing more
            if self.link is not None:
                self.link.close()
            self.link = self.unit = self.demo = self.tune = self.opened = self.status = self.compat = None
            self.draft = self.copy = self._copy_looked = self._copy_snapshot = self._last_status = self._last_slot = None
            self.logbook.close()                # a log being read out of the ECU stops
            self._stop = self._keeper = self._opener = self.problem = None
            self.source, self._tables, self._extra = "none", {}, []
            self.sending = self._checked_slot = self.live = self._picked_up = self._scope = None
            self.unit_tune = self._unit_tune_base = self._unit_tune_of = self._unit_tune_why = None
            self._agent_on = False
            self._autotune = self._autotune_looked = None      # a real ECU's run is kept on disk: taken up when it is back

    def open_file(self, path):
        """A map file on its own: tables, no live values."""
        self.close()
        with self._lock:
            self.tune = mapfile.MapFile(path)
            self.compat = self.tune.compat
            self.source = "file"

    def open_tune(self, name, data):
        """Browse the tune in these bytes (a file picked on the page). ValueError if it is not a readable tune.

        With an ECU connected, or waited for, it is shown in place of the ECU's tune until close_tune(); live values
        go on, and an ECU that turns up meanwhile is taken up as ever. Otherwise it simply becomes what is open.
        """
        name = os.path.basename(name.replace("\\", "/")) or "tune.ftm"
        tune = mapfile.MapFile(name, data=data)
        if self.unit is None and self._opener is None:
            self.close()
            with self._lock:
                self.tune, self.compat, self.source = tune, tune.compat, "file"
        else:                                   # an ECU is there, or is waited for: it is picked up all the same
            with self._lock:
                self.opened, self.draft = tune, None
                self._revision += 1

    def close_tune(self):
        """Put the picked tune file away (and any changes made to it) and show the ECU's own tune again."""
        with self._lock:
            self.opened = self.draft = None
            self._revision += 1

    def _file_shown(self):
        """The tune being browsed and changed as a file is, if what is on show is not an ECU's own tune: a tune file
        picked on the page, else the copy kept of an ECU's tune (while the ECU is away, and until a person said what
        becomes of its changes), else the file fttune was started with."""
        if self.opened is not None:
            return self.opened
        if self.copy is not None:
            return self.copy.base
        return self.tune if self.unit is None else None

    def _copy_shown(self):
        """The copy kept of an ECU's tune, if it is what is on show."""
        return self.copy if self.copy is not None and self.opened is None else None

    def _draft_there(self):
        """The changes being made to what _file_shown() gives, if any were begun."""
        base = self._file_shown()
        if base is None:
            return None
        if self.copy is not None and base is self.copy.base:
            return self.copy.draft
        return self.draft if self.draft is not None and self.draft.original is base else None

    def _shown_tune(self):
        """The tune whose tables are on show: a picked file if there is one, else what came with the source.
        Changes being made to a file are part of what is shown."""
        draft = self._draft_there()
        if draft is not None:
            return draft.tune
        return self._file_shown() or self.unit_tune or self.tune

    def _view(self):
        """The tune on show, seen the way FT Manager would show it: its menu, its pages, what is in use."""
        tune, compat = self._shown_tune(), self._shown_compat()
        key = (id(tune), getattr(tune, "stamp", 0), compat)
        seen = self._seen.get(i18n.lang())
        if seen is None or seen[0] != key:
            # in the language of this request (the page's, or English for an agent), so that one does not throw the
            # other's away; those of another tune are gone with it
            seen = (key, screens.View(tune, compat), tune)              # the tune is held on to, so its place is not given to another
            self._seen = {lang: kept for lang, kept in self._seen.items() if kept[0] == key}
            self._seen[i18n.lang()] = seen
        return seen[1]

    def _table_state(self, kind):
        """{"in_use", "why"} for a table of the tune on show. FT Manager's own rules for what it shows say it; the
        choices of the tune they do not cover (bank B, simple mode) are added from this project's rules."""
        tune = self._shown_tune()
        if tune is None:
            return {"in_use": None, "why": None}
        view = self._view()
        said = view.table_use(kind) if view.found is not None else {"in_use": None, "why": None}
        if said["in_use"] is False:
            return said
        ours = features.table_by_choice(tune, kind) if view.found is not None else features.table(tune, kind)
        if ours is not None and ours["in_use"] is False:
            return ours
        return said if said["in_use"] is not None or ours is None else ours

    def _must_be_in_use(self, parameter):
        """ValueError for a table that is not in use in the tune on show, unless a person allowed changing such things."""
        if self.prefs.get("edit_off"):
            return
        compat = self._shown_compat()
        kind = catalog.tables(compat).get(int(parameter)) if compat is not None else None
        if kind is None:
            return
        state = self._table_state(kind)
        if state["in_use"] is False:
            raise ValueError(tr("%s is not in use in this tune, so changing it changes nothing the engine does. %s To change "
                                "it all the same, switch on \"%s\" in fttune's preferences.")
                             % (kind.title, state["why"] or "", tr("Change what is off")))

    def set_prefs(self, changes):
        """Take over what a person chose (see prefs.DEFAULTS); returns all the choices."""
        with self._lock:
            before = self.prefs.get("agent_level")
            values = self.prefs.update(changes)
            if values["agent_level"] != before:
                self._agent_limits = onunit.Limits.of(values["agent_level"])
            self._revision += 1
            return values

    # ---- changing the tune file that is being browsed ------------------------------------------------

    def _draft(self):
        base = self._file_shown()
        if base is None:
            raise ValueError(tr("There is no tune file open. Changes to the tune an ECU runs are made on the ECU, and "
                                "kept there from the menu; they are not a file to save or check."))
        if self.copy is not None and base is self.copy.base:
            return self.copy.draft
        if self.draft is None or self.draft.original is not base:
            self.draft = edit.Draft(base)
        return self.draft

    def _copy_kept(self):
        """After a change to the copy kept of an ECU's tune: keep it on disk (a real ECU's only, as its journal), and
        have it held against the ECU again if the ECU is there."""
        copy = self._copy_shown()
        if copy is None:
            return
        copy.met = False
        self._revision += 1
        if self._copy_folder() is not None:
            offline.keep(self._copy_folder(), copy, whole=False)

    def _copy_folder(self):
        """Where a copy is kept on disk: only a real ECU's, as its journal; None for none."""
        return self.offline if self.source == "usb" else None

    # What is on show decides what a change is made to: a tune file (a draft of it, nothing leaves this computer),
    # or, with no file open, the tune the unit runs (its working memory, there and then: onunit.Changes).

    def _live_state(self):
        """(whether tables of the tune the ECU runs can be changed, why not)."""
        if self.unit is None or self.status is None:
            return False, (tr("Only a tune file, or the tune of a connected unit, can be changed: open a file from the "
                              "menu beside the name (%s).") % tr("Open tune file\u2026"))
        if self.source == "usb" and not self.allow_writes:
            return False, tr("Changing the tune a real ECU runs is locked: it has never been tried on one. fttune has to "
                             "be started with --allow-writes for it. A tune file can be changed without that: open one "
                             "from the menu beside the name.") + _in_the_app()
        if self._slot_in_use() is None:
            return False, tr("The ECU has not said which of its map slots is in use.")
        return True, None

    def _live_changes(self):
        """The changes made to the ECU's tune, if they still belong to the ECU and the map in use; else none."""
        if self.live is not None and (self.live.unit is not self.unit or self.live.slot != self._slot_in_use()):
            self.live = None                    # another map was selected on the unit: what was remembered is of the other one
            self._revision += 1
        return self.live

    def _live(self):
        """The changes to the ECU's tune, to add to. ValueError, with the reason, if it may not be changed now."""
        can, why = self._live_state()
        if not can:
            raise ValueError(why)
        if self.sending is not None and self.sending["stage"] not in OVER:
            raise ValueError(tr("A tune is being sent, or a sending rehearsed: nothing else is written to the ECU meanwhile."))
        if self._live_changes() is None:
            self.live = onunit.Changes(self.unit, self._slot_in_use(), catalog.tables(self.compat), note=self._journal_entry)
        return self.live

    def _journal_entry(self, entry):
        """Write one change to a real ECU's tune into the journal: what, who, when, and what the engine was doing."""
        if self.source != "usb":
            return                              # the simulated unit: nothing real happened
        values = self.frame()["values"]
        numbers = {channel.key: number for number, channel in catalog.channels(self.compat).items()}
        engine = {name: values[numbers[key]] for name, key in ENGINE_AT_A_CHANGE if numbers.get(key) in values}
        line = dict(entry, time=time.strftime("%Y-%m-%d %H:%M:%S"), who=entry.get("who", self._who),
                    slot=entry["slot"] if "slot" in entry else None if self.live is None else self.live.slot + 1, engine=engine)
        try:
            os.makedirs(self.journal, exist_ok=True)
            with open(os.path.join(self.journal, "%s-%s.jsonl" % (self._unit_name(), time.strftime("%Y%m%d"))), "a") as fh:
                fh.write(json.dumps(line) + "\n")
        except OSError:
            pass                                # the change is on the unit already: a journal that cannot be written does not undo it

    def _unit_name(self):
        """What the ECU's journal is called after: its serial number."""
        return "".join(ch for ch in (self.status.serial if self.status is not None else "") if ch.isalnum()) or "unit"

    def _pick_up(self, unit):
        """Count again as changes what the journal says was changed in this ECU's tables and never saved (fttune
        was closed since, or lost sight of the ECU), where the ECU still holds it: so that it can be saved, or
        put back. What the ECU no longer holds is noted as lost. Its settings follow when they are read
        (_read_unit_tune). The ECU is read for this; nothing is written."""
        with self._lock:
            slot = self._slot_in_use()
            if self.unit is not unit or self.source != "usb" or self.status is None or slot is None \
                    or self._picked_up == (unit, slot) or not self._live_state()[0] \
                    or (self.sending is not None and self.sending["stage"] not in OVER):
                return
            self._picked_up = (unit, slot)
            pending = unsaved_in(self.journal, self._unit_name(), slot + 1)
            if not any(held["cells"] for held in pending.values()):
                return
            live = self._live()
            for parameter, held in sorted(pending.items()):
                if not held["cells"]:
                    continue
                try:
                    counted = live.adopt_cells(parameter, held["cells"])
                except onunit.LiveError:
                    continue                    # it could not be read now: the journal has it for the next time
                if counted == 0:
                    self._journal_entry({"what": "lost", "parameter": parameter,     # the journal is kept in English
                                         "table": english(lambda: live.kinds[parameter].title), "who": "fttune", "slot": slot + 1})
            self._revision += 1

    def _carried_settings(self, unit, slot, tune, tracked):
        """The settings the journal says were changed in this ECU's working memory and never saved, and which the
        tune as it was just read still has that way: {parameter: ({path: [name, before, now]}, {position: byte
        before}, {position: byte now})}, and the parameters of which nothing is left. ``tracked``: the parameters
        whose changes are remembered here anyway."""
        with self._lock:
            if tune is None or self.unit is not unit or self.source != "usb" or self.status is None:
                return {}, []
            name = self._unit_name()
        standing, gone = {}, []
        for parameter, held in unsaved_in(self.journal, name, slot + 1).items():
            if not held["settings"] or parameter in tracked:
                continue
            listed = {path: [edit._shown(path), before, now] for path, (before, now) in held["settings"].items()
                      if tune.setting(path) == now}
            if listed:
                standing[parameter] = listed
            elif not held["cells"]:
                gone.append(parameter)
        parts = {}
        if standing:
            try:
                draft = edit.Draft(tune)
                for listed in standing.values():
                    for path, entry in listed.items():
                        draft.set_setting(path, entry[1], named=True)
                parts = sending.setting_bytes(draft.tune, tune)
            except (sending.SendError, KeyError, ValueError):
                pass                            # then they cannot be told from the rest of the block: left in the journal
        return {parameter: (listed,) + tuple(parts[parameter]) for parameter, listed in standing.items() if parameter in parts}, gone

    def _changing(self, who, change):
        """Make a change to the ECU's tune (``change(the changes)``) and see to what goes with it."""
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
        """Make the ECU's tune as it is shown agree with the changes to settings that still stand."""
        if self._unit_tune_base is None:
            return
        draft = edit.Draft(self._unit_tune_base)
        for path, value in live.settings_listed().items():
            draft.set_setting(path, value, named=True)
        self.unit_tune = draft.tune

    def _want_unit_tune(self, unit):
        """Have the ECU's whole tune read, in the background, unless that was done for this ECU and the map in use."""
        with self._lock:
            slot = self._slot_in_use()
            if self.status is None or slot is None or self._reading_tune or self._unit_tune_of == (unit, slot):
                return
            self._reading_tune = True
            self.unit_tune = self._unit_tune_base = None
            self._unit_tune_why = later(lambda: tr("The ECU's settings are still being read (it takes some seconds after "
                                                   "connecting)."))
            self._revision += 1
        threading.Thread(target=self._read_unit_tune, args=(unit, slot), name="fttune-settings", daemon=True).start()

    def _read_unit_tune(self, unit, slot):
        tune = why = None
        unread = set()
        with self._lock:
            cache = self._tables                # the tables remembered now: dropped, it is a new dict (see _tables_read)
        answers = {}
        try:
            simulated = self.demo
            if self.source == "demo" and simulated is not None and not simulated.whole:
                try:
                    simulated.load(sending.buffers_of([self.tune])[0])      # so that it has settings to read
                except sending.SendError as exc:
                    raise sending.SendError(later(lambda detail=reason(exc): tr("the simulated ECU holds only the tables of "
                                                                                "its tune file: %s") % said(detail)))
            tune = sending.read_settings(unit, unit.status_payload, slot, kept=answers)
            unread = tune.unread
            tune.path = later(lambda: tr("the ECU's tune"))
        except Exception as exc:                # whatever it is, the tables do not depend on it
            why = later(lambda detail=reason(exc): tr("The ECU's settings could not be read: %s.") % said(detail).rstrip("."))
            self.failures.note("settings", why)
        self._tables_read(unit, slot, answers, cache)
        with self._lock:
            live = self._live_changes() if self.unit is unit else None
            if live is not None and live.slot == slot:
                live.settle_settings(tune)      # the changes to settings made here that the unit still holds stay
                live.settings_doubtful = False
            tracked = set(live._order) if live is not None and live.slot == slot else set()
        carried, gone = self._carried_settings(unit, slot, tune, tracked)
        with self._lock:
            self._reading_tune = False
            if self.unit is not unit:
                return
            self._unit_tune_of = (unit, slot)
            live = self._live_changes()
            if (carried or gone) and self._slot_in_use() == slot and self._live_state()[0] \
                    and not (self.sending is not None and self.sending["stage"] not in OVER):
                live = self._live()
                for parameter, (listed, before, now) in sorted(carried.items()):
                    try:
                        live.adopt_settings(parameter, listed, before, now)
                    except onunit.LiveError:
                        pass                    # the block could not be read now: the journal has it for the next time
                for parameter in gone:
                    self._journal_entry({"what": "lost", "parameter": parameter,
                                         "table": english(lambda: onunit.Block(parameter).title), "who": "fttune", "slot": slot + 1})
            self.unit_tune, self._unit_tune_base, self._unit_tune_why = tune, tune, why
            self._unit_tune_unread = unread
            before = live.settings_before() if live is not None and live.slot == slot else {}
            if tune is not None and before:     # changes that are not saved: counted from what the unit held before them
                try:
                    draft = edit.Draft(tune)
                    for path, value in before.items():
                        draft.set_setting(path, value, named=True)
                    self._unit_tune_base = draft.tune
                    self._settings_follow(live)
                except (KeyError, ValueError):
                    pass                        # then they are counted from the tune as it was read just now
            self._revision += 1
            # the tune kept while the ECU was away is held against it there and then: with nothing of it to write, the
            # ECU's own tune is on show from the moment it is read
            self._copy_meet(unit)
        self._copy_flush()

    def edit_setting(self, path, value, who="page", check=None, on_unit=False):
        """Change one setting: of the tune file on show, or else of the tune the ECU runs (in its working memory,
        there and then; ``on_unit``: of the ECU's whatever is on show). Returns {"before", "after"} as the tune
        stores them. ``check(what, before, after, first)`` may refuse a change to the ECU's tune by raising.
        KeyError for a setting the tune does not have, ValueError for a value it does not take and when the ECU's
        tune may not be changed."""
        # One setting at a time. Working one out takes a moment, and another asked for meanwhile (a second switch
        # flipped on the page) has to start from the tune as the first leaves it.
        with self._setting_turn:
            for attempt in range(3):
                try:
                    if on_unit:
                        return self._edit_unit_setting(path, value, who, check)
                    return self._edit_setting(path, value, who, check)
                except _TuneMoved as moved:     # the settings were read again meanwhile: once more, from what they are now
                    if attempt == 2:
                        raise ValueError(str(moved))

    def _edit_setting(self, path, value, who, check):
        with self._lock:
            if self._file_shown() is not None or self.unit is None:
                draft = self._draft()
                before = draft.tune.setting(path)
                # a named choice is taken when it is one of FuelTech's own names for a setting that holds another of them
                names = (screens.data() or {}).get("choices", {}).values()
                named = any(before in found and str(value) in found for found in names)
                if self._copy_shown() is not None:
                    # the ECU's own tune, kept while it is away: what it will not take when it is back is refused now
                    named = self._copy_takes(path, before, value) or named
                draft.set_setting(path, value, named=named)
                self._copy_kept()
                return {"before": before, "after": draft.tune.setting(path)}
        return self._edit_unit_setting(path, value, who, check)

    def _copy_takes(self, path, before, value):
        """For a setting of the copy kept of an ECU's tune: ValueError where the ECU would not take the change when
        it is back (as _edit_unit_setting refuses it); else whether the value is one of the setting's named choices."""
        compat, place = self.copy.compat, layout.canonical(path)
        try:
            exact = layout.exact(compat, place)
        except layout.Unknown:
            exact = False
        if not exact:
            raise ValueError(tr("%s is not something fttune changes in an ECU: it is not kept there, or in a way fttune does "
                                "not reproduce exactly. Nothing was changed.") % edit._shown(path))
        names = _choices(compat, path)
        if names and not isinstance(value, bool) and not edit._is_number(str(value)):
            if str(value) not in names:
                raise ValueError(tr("%s: the ECU's map format does not take \"%s\" for it (it holds \"%s\"). The names are "
                                    "FuelTech's own, as the tune writes them. Nothing was changed.")
                                 % (edit._shown(path), value, before))
            return True
        return False

    def _edit_unit_setting(self, path, value, who, check):
        """Change one setting of the tune the ECU runs, in its working memory (see edit_setting)."""
        with self._lock:
            self._live()
            tune, base = self.unit_tune, self._unit_tune_base
            if tune is None:
                raise ValueError(said(self._unit_tune_why) or tr("The settings of the tune an ECU runs are not read from it "
                                                                 "here: only its tables can be changed. A tune file's "
                                                                 "settings can be."))
            was = tune.setting(path)
            if layout.canonical(path) in self._unit_tune_unread:
                raise ValueError(tr("%s is kept in the ECU in a way fttune does not reproduce exactly, so it is neither "
                                    "read nor changed here. Nothing was changed.") % edit._shown(path))
            if isinstance(value, bool):
                value = "true" if value else "false"
            elif was is not None and edit._is_number(was) and "." not in was and edit._is_number(str(value)) \
                    and float(value) == int(float(value)):
                value = str(int(float(value)))          # a whole number stays written as one: 4, not 4.0
            draft = edit.Draft(tune)
            draft.set_setting(path, value, named=True)      # a named choice: the layout, below, says if there is such a name
            what, before, after = edit._shown(path), was, draft.tune.setting(path)
            if before == after:
                return {"before": before, "after": after}
            if check is not None:
                check(what, before, after, base.setting(path))
            files = tune, draft.tune        # neither is changed in place: a changed tune is a new one (_settings_follow)
        try:
            changed = sending.setting_bytes(*files)     # a moment: not while everything waits
        except sending.SendError as exc:
            if not edit._is_number(after) and after not in ("true", "false") \
                    and after not in (_choices(tune.compat, path) or (after,)):
                raise ValueError(tr("%s: the ECU's map format does not take \"%s\" for it (it holds \"%s\"). The names are "
                                    "FuelTech's own, as the tune writes them. Nothing was changed.") % (what, after, before))
            raise ValueError(tr("%s: what to change in the ECU could not be worked out (%s).") % (what, said(exc)))
        if not changed:
            raise ValueError(tr("%s is not something the ECU holds: changing it changes nothing in the ECU's memory.") % what)
        # Usually one block of settings. Some settings are kept in two parts: the block goes first, for on the units
        # seen the other part is the setting's own parameter, another name for the same bytes, which follows by itself.
        parts = sorted(changed.items(), key=lambda part: (-max(part[1][1]), part[0]))
        if len(parts) > 4 or sum(len(wanted) for _, (_, wanted) in parts) > 16:
            raise ValueError(tr("%s is kept in more of the ECU's memory than fttune changes for one setting (%d bytes in %d "
                                "parts). Nothing was changed.") % (what, sum(len(w) for _, (_, w) in parts), len(parts)))
        with self._lock:
            if self.unit_tune is not tune:
                raise _TuneMoved(tr("The ECU's tune changed while %s was being worked out. Nothing was changed; try again.")
                                 % what)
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
                            raise onunit.LiveError(tr("%s And the part of it already written could not be taken back: %s")
                                                   % (exc, more))
                    raise
                if not written:                 # the unit holds it that way already (set on its own screen, say):
                    live.settings_doubtful = True       # what fttune has of its settings is behind, and is read again
                return written

            if not self._changing(who, change):
                return {"before": after, "after": after}
            return {"before": before, "after": after}

    def reread_settings(self, wait_s=60.0):
        """Read the ECU's settings again, and wait for it: a setting changed on the ECU's own screen is not seen
        here otherwise. Changes made here and not saved stay counted. ValueError when it cannot be done, or
        takes longer than ``wait_s``."""
        with self._lock:
            unit = self.unit
            if unit is None or self.status is None or not self.settings_from_unit:
                raise ValueError(said(self._unit_tune_why) or tr("There is no ECU here whose settings could be read again."))
            self._unit_tune_of = None
        self._want_unit_tune(unit)
        until = time.monotonic() + wait_s
        while time.monotonic() < until:
            with self._lock:
                if self.unit is not unit or (not self._reading_tune and self._unit_tune_of is not None):
                    return
            time.sleep(0.05)
        raise ValueError(tr("The ECU's settings are still being read: ask again in a moment."))

    def find_settings(self, query, limit=80, fresh=False):
        """The settings of the tune on show (an ECU's, once read, or a file's) whose place contains every word of
        ``query``: {"settings": [{"setting", "path", "value"}], "more": how many more there are}. Every setting
        of the tune is looked at, also those no feature lists. ``fresh``: an ECU's are read from it again first."""
        if fresh and self._file_shown() is None and self.unit is not None:
            self.reread_settings()
        words = [word for word in str(query).lower().split() if word]
        with self._lock:
            tune = self._shown_tune()
            why = self._unit_tune_why
        if tune is None:
            raise ValueError(said(why) or tr("The settings of this tune are not known."))
        found = [{"setting": edit._shown(path), "path": path, "value": value}
                 for path, value in tune.every_setting() if all(word in path.lower() for word in words)]
        return {"settings": found[:limit], "more": max(0, len(found) - limit)}

    def edit_cell(self, parameter, row, column, value, who="page"):
        """Change one cell: of the tune file on show, or else of the tune the ECU runs. Returns the value it is kept at."""
        cell = (int(row), int(column))
        with self._lock:
            self._must_be_in_use(parameter)
            if self._file_shown() is not None:
                kept = self._draft().set_cell(int(parameter), cell[0], cell[1], value)
                self._copy_kept()
                return kept
            return self._changing(who, lambda live: live.apply(int(parameter), [cell], "set", value)["kept_at"][cell])

    def edit_apply(self, parameter, cells, operation, value=None, along=None, who="page", check=None):
        """One operation on several cells of a table (see edit.new_values); returns how many cells it was done to.

        ``check`` (for a change to an ECU's tune only, see onunit.Changes.apply) may refuse it before anything is sent.
        """
        if not isinstance(cells, (list, tuple)) or not all(isinstance(cell, (list, tuple)) and len(cell) == 2 for cell in cells):
            raise ValueError(tr("cells are given as [row, column] pairs"))
        chosen = [(int(row), int(column)) for row, column in cells]
        with self._lock:
            self._must_be_in_use(parameter)
            if self._file_shown() is not None:
                done = self._draft().apply(int(parameter), chosen, str(operation), value, along)
                self._copy_kept()
                return done
            return self._changing(who, lambda live: live.apply(int(parameter), chosen, str(operation), value, along,
                                                               check=check)["cells"])

    def edit_undo(self, who="page"):
        """Take the latest change back; says what it was, or None if there was nothing to take back."""
        with self._lock:
            if self._file_shown() is not None:
                draft = self._draft_there()
                undone = draft.undo() if draft is not None else None
                self._copy_kept()
                return undone
            if self._live_changes() is None:
                return None
            return self._changing(who, lambda live: live.undo())

    def edit_revert(self, who="page"):
        """Throw the changes away: those to the tune file on show, or else those to the ECU's tune, which are
        put back on the ECU (to what it held before them, or when they were last kept)."""
        with self._lock:
            if self._file_shown() is not None or self.unit is None:
                if self._copy_shown() is not None:
                    self.copy.draft.revert()            # the copy stays: the ECU's tune as it was last known
                    self._copy_kept()
                else:
                    self.draft = None
                return []
            if self._live_changes() is None:
                return []
            return self._changing(who, lambda live: live.revert())

    def edit_keep(self, who="page"):
        """Save the changes made to the ECU's tune: write them into its flash, so that they outlast the ignition;
        returns the names of what was saved. ValueError when what is on show is a file, and where writing is locked.
        Whether the engine runs is not asked (the owner's decision, 2026-11-14: a FuelTech saves while it runs)."""
        with self._lock:
            if self._copy_shown() is not None:
                raise ValueError(tr("These changes were made while the ECU was away and are not on it yet: write them to "
                                    "the ECU first, then save."))
            if self._file_shown() is not None:
                raise ValueError(tr("A tune file is saved as a file, not to an ECU: use %s in the menu.") % tr("Save tune file\u2026"))
            live = self._live()
            as_saved = self.unit_tune
            cells = [change for change in live.changes() if change["kind"] == "cell"]
            done = self._changing(who, lambda live: live.keep())
            if as_saved is not None and self._unit_tune_of is not None:
                # the settings saved are now what the ECU keeps, and so are the cells: its tune as fttune knows it is
                # the tune as read with every change made since (_unit_tune_now)
                self.unit_tune = self._unit_tune_base = offline.with_cells(as_saved, cells) if cells else as_saved
            return done

    def edit_save(self):
        """(file name, bytes) of the tune on show, with the changes made to it, as a tune file FT Manager reads: a
        tune file that is open, or else an ECU's tune (as it is now, or as it was last known while the ECU is away).
        ValueError where there is no tune, or an ECU's has not been read yet."""
        with self._lock:
            copy, shown = self._copy_shown(), self._file_shown()
            if shown is not None and copy is None:
                draft = self._draft_there()
                stem = os.path.splitext(os.path.basename(str(shown.path)))[0]
                if draft is None or not draft.changes():
                    return "%s.ftm" % stem, edit.saved(shown)
                return tr("%s (edited).ftm") % stem, draft.save()
            if copy is not None:
                tune = copy.draft.tune
            elif self.unit is not None and self.unit_tune is not None:
                tune = self._unit_tune_now()
            else:
                raise ValueError(said(self._unit_tune_why) or tr("There is no tune here to save as a file."))
            # called after the map as the ECU names it, and the day: an ECU's tune has no file to be named after
            stem = "".join(ch for ch in (tune.name or "").strip() if ch.isprintable() and ch not in '"/\\:*?<>|').strip()
            return "%s, %s.ftm" % (stem or tr("tune"), time.strftime("%Y-%m-%d %Hh%M")), edit.saved(tune)

    def _unit_tune_now(self):
        """The ECU's tune as fttune knows it now: as it was read (or last saved), with what was changed in its tables
        since. (Its settings are kept in step as they change: _settings_follow.)"""
        live = self.live if self.live is not None and self.live.unit is self.unit else None
        cells = [change for change in live.changes() if change["kind"] == "cell"] if live is not None else []
        return offline.with_cells(self.unit_tune, cells) if cells else self.unit_tune

    def edit_check(self):
        """What the tune with its changes becomes when it is encoded for an ECU (see edit.check)."""
        with self._lock:
            draft = self._draft()
        return edit.check(draft)

    # ---- the ECU's tune while the ECU is away (offline.py) --------------------------------------------------------
    # When the ECU goes away its tune stays on show, as it was last known, and is changed as a tune file is. When the
    # ECU is back that copy stays on show until a person said what becomes of what sets it apart from the ECU's:
    # written to the ECU (as any change is: into its working memory, read back, to be saved or put back), or given up.
    # A tune file that is open is held against the ECU's tune the same way, when a person asks for it.

    def _copy_of_now(self):
        """A copy of the ECU's tune as fttune knows it now (offline.Copy); None where that is not known."""
        status, slot = self._last_status, self.unit.live.snapshot()[3] if self.unit is not None else None
        if status is None or slot is None or self.unit_tune is None:
            return None
        live = self.live if self.live is not None and self.live.unit is self.unit and self.live.slot == slot else None
        name = "".join(ch for ch in status.serial if ch.isalnum()) or "unit"
        copy = offline.Copy(name, slot, self._unit_tune_now(), offline.unsaved_of(live.changes() if live is not None else []),
                            time.time(), {"product_id": status.product_id, "serial": status.serial,
                                          "firmware": model.version_text(status.version), "map_format": status.compat})
        return self._copy_named(copy)

    @staticmethod
    def _copy_named(copy):
        """A copy is called what an ECU's tune is called, wherever it was read from."""
        if copy is not None:
            copy.base.path = copy.draft.tune.path = later(lambda: tr("the ECU's tune"))
        return copy

    def _copy_make(self):
        """The ECU goes away: its tune as it was last known is kept, to be shown and changed meanwhile. Not where one
        is kept already: that one's changes still wait for the ECU. (Called with the lock held.)"""
        if self.copy is not None:
            self.copy.waiting = False           # asked again when the ECU is next back
            return
        if self.source not in ("usb", "demo"):
            return
        copy = self._copy_of_now()
        if copy is None:
            return
        self.copy = copy
        if self._copy_folder() is not None:
            offline.keep(self._copy_folder(), copy)
        self._revision += 1

    def _copy_at_close(self):
        """fttune closes: a real ECU's tune stays known on disk, for a start without the ECU. (With the lock held.)"""
        folder = self._copy_folder()
        if folder is None:
            return
        if self.copy is not None:
            offline.keep(folder, self.copy, whole=False)
        elif self.status is not None:
            copy = self._copy_of_now()
            if copy is not None:
                offline.keep(folder, copy)

    def _copy_done(self):
        """Nothing of the copy is left to decide: the ECU's own tune is on show again. (With the lock held.)"""
        self.copy = None
        self._copy_snapshot = None              # the ECU's tune as it is now takes the copy's place on disk (_copy_meet)
        self._revision += 1

    def _unit_table_known(self, kind):
        """A table of the ECU's as it was last written here (a Table); None where its tune as read has it."""
        live = self._live_changes()
        return live.held(kind.parameter) if live is not None else None

    def _copy_meet(self, unit):
        """Once the ECU is there and its tune is read: hold the tune kept for it against the ECU's. Where the copy has
        something to write (changed here while the ECU was away, or lost by the ECU with its working memory) it stays
        on show and a person is asked (state()["copy"]["waiting"]); else the ECU's own tune is on show again. A copy
        of another ECU, or of another of its maps, is set aside: it stays on disk for when its own is back. With no
        copy, a real ECU's tune is to be written to disk whenever it was read or saved, for a start without the ECU
        (_copy_flush writes it, outside the lock)."""
        fresh = None
        with self._lock:
            slot, folder = self._slot_in_use(), self._copy_folder()
            if self.unit is not unit or self.status is None or slot is None or self._writing_differences:
                return
            name, copy = self._unit_name(), self.copy
            if copy is None and folder is not None and self._copy_looked != (unit, name, slot):
                self._copy_looked = (unit, name, slot)
                found = self._copy_named(offline.kept(folder, name, slot))      # kept by an fttune closed since
                if found is not None and found.compat == self.status.compat and (found.changes() or found.unsaved):
                    copy = self.copy = found
                    self._revision += 1
            if copy is None:
                if folder is not None and self.unit_tune is not None and not self._reading_tune \
                        and self._copy_snapshot is not self._unit_tune_base:
                    self._copy_snapshot = self._unit_tune_base
                    fresh = self._copy_of_now()
            elif (copy.name, copy.slot, copy.compat) != (name, slot, self.status.compat):
                self.copy = None                # another ECU's, or of another of its maps: it stays kept on disk
                self._revision += 1
            elif not copy.met and (not self.settings_from_unit
                                   or not (self._reading_tune or self._unit_tune_of != (unit, slot))):
                copy.met = True
                if self.unit_tune is None:      # the ECU's tune could not be read: a person is told, and decides
                    write = True
                else:
                    groups, _ = copy.sorted(self.unit_tune, self._unit_table_known, self._unit_tune_unread)
                    write = any(groups[group]["cells"] or groups[group]["settings"] for group in ("mine", "lost"))
                if not write:
                    self._copy_done()
                elif not copy.waiting:
                    copy.waiting, copy.asked = True, copy.asked + 1
                self._revision += 1
            if fresh is not None:
                self._copy_pending = (folder, fresh)

    def _copy_flush(self):
        """Write to disk the ECU's tune that _copy_meet found due for it. (Not with the lock held: it takes a moment.)"""
        with self._lock:
            pending, self._copy_pending = self._copy_pending, None
        if pending is not None:
            offline.keep(*pending)

    def _copy_state(self):
        """What the page is told of the copy kept of an ECU's tune; None when there is none."""
        copy = self.copy
        if copy is None:
            return None
        facts = copy.facts
        return {"unit": {"product": _product(facts["product_id"]) if facts.get("product_id") is not None else None,
                         "serial": facts.get("serial"), "firmware": facts.get("firmware"),
                         "map_format": facts.get("map_format")},
                "slot": copy.slot, "seen": time.strftime("%Y-%m-%d %H:%M", time.localtime(copy.seen)),
                "changes": len(copy.changes()), "shown": self.opened is None, "away": not self.connected,
                "waiting": bool(copy.waiting and self.connected), "asked": copy.asked}

    def _differences_state(self):
        """(whether what is on show can be held against the ECU's tune now, why not)."""
        if self._file_shown() is None:
            return False, None
        if self.unit is None or self.status is None:
            return False, tr("No ECU is connected to compare this tune with.")
        if self._slot_in_use() is None:
            return False, tr("The ECU has not said which of its map slots is in use.")
        if self.unit_tune is None:
            return False, said(self._unit_tune_why) or tr("The ECU's settings are not read here, so its tune cannot be "
                                                          "compared with another.")
        return True, None

    def _differences(self):
        """(the copy or None, the tune on show, {group: {"cells", "settings"}} as offline.Copy.sorted gives them, the
        parameters of tables whose axes differ). ValueError, with the reason, where there is nothing to compare."""
        can, why = self._differences_state()
        if not can:
            raise ValueError(why or tr("What is on show is the ECU's own tune: there is nothing to compare it with."))
        copy, ecu = self._copy_shown(), self.unit_tune
        if copy is not None:
            if (copy.name, copy.slot, copy.compat) != (self._unit_name(), self._slot_in_use(), ecu.compat):
                raise ValueError(tr("The tune kept here is not of this ECU, or not of the map it has in use now."))
            groups, axes = copy.sorted(ecu, self._unit_table_known, self._unit_tune_unread)
            return copy, copy.draft.tune, groups, axes
        wanted = self._shown_tune()
        if wanted.compat != ecu.compat:
            raise ValueError(tr("This tune is of map format %d and the ECU's is %d. Only a tune of the ECU's own map "
                                "format is compared and written difference by difference; any other is sent whole, with "
                                "\"%s\".") % (wanted.compat, ecu.compat, tr("Send this tune to the ECU\u2026")))
        try:
            found = offline.apart(sending.loaded(wanted), ecu, self._unit_table_known, self._unit_tune_unread)
        except (sending.SendError, ValueError) as exc:
            raise ValueError(tr("This tune could not be compared with the ECU's: %s.") % said(reason(exc)).rstrip("."))
        groups = {"differs": {"cells": {parameter: {cell: pair + (None,) for cell, pair in cells.items()}
                                        for parameter, cells in found["cells"].items()},
                              "settings": {place: pair + (None,) for place, pair in found["settings"].items()}}}
        return None, wanted, groups, found["axes"]

    def differences(self):
        """What sets the tune on show apart from the tune the ECU holds, for a person to choose what is written to the
        ECU: {"of": "copy" (the tune kept while the ECU was away) or "file" (a tune file that is open), "groups":
        [{"id", "items"}], "axes": the names of tables whose rows or columns differ (they are not written cell by
        cell), "places": how many cells and settings differ, "can", "why": whether the ECU can be written to now}.
        A copy's groups are "mine" (changed here while the ECU was away), "lost" (changed before that in the ECU's
        working memory, and gone with it) and "theirs" (changed on the ECU meanwhile); a file's one group is
        "differs". An item is a table with its differing cells, each {"row", "column", "row_value", "column_value",
        "yours", "ecu", "was"}, or a setting with "yours", "ecu" and "was" ("was": as the ECU's tune was last known,
        None for a file). ValueError, with the reason, where there is nothing to compare."""
        with self._lock:
            copy, wanted, groups, axes = self._differences()
            kinds, view = catalog.tables(wanted.compat), self._view()
            listed, places = [], 0
            for group in (offline.GROUPS if copy is not None else ("differs",)):
                items = []
                for parameter, cells in sorted(groups[group]["cells"].items()):
                    kind, table = kinds[parameter], wanted.table(parameter)
                    items.append({"id": "%s:t%d" % (group, parameter), "kind": "table", "parameter": parameter,
                                  "title": kind.title, "row_unit": kind.row_unit, "column_unit": kind.column_unit,
                                  "value_unit": kind.value_unit, "decimals": kind.decimals, "one_row": len(table.rows) < 2,
                                  "cells": [{"row": r, "column": c, "row_value": table.rows[r] if r < len(table.rows) else None,
                                             "column_value": table.columns[c], "yours": yours, "ecu": theirs, "was": was}
                                            for (r, c), (yours, theirs, was) in sorted(cells.items())]})
                    places += len(cells)
                for place, (yours, theirs, was) in sorted(groups[group]["settings"].items()):
                    items.append({"id": "%s:s%s" % (group, place), "kind": "setting", "path": place,
                                  "what": edit._shown(place), "label": view.label_of(place), "yours": yours, "ecu": theirs,
                                  "was": was})
                    places += 1
                listed.append({"id": group, "items": items})
            can, why = self._live_state()
            state = self._copy_state() if copy is not None else None
            return {"of": "copy" if copy is not None else "file",
                    "file": os.path.basename(str(self.opened.path)) if copy is None and self.opened is not None else None,
                    "unit": {"product": _product(self.status.product_id), "serial": self.status.serial},
                    "slot": self._slot_in_use(), "seen": state["seen"] if state else None, "groups": listed,
                    "axes": [kinds[parameter].title for parameter in axes if parameter in kinds], "places": places,
                    "can": can, "why": why}

    def write_differences(self, chosen, who=None):
        """Write the chosen differences (their "id" in differences()) to the ECU, each as any change to its tune is
        made: a table's cells in one write to its working memory, read back; a setting as edit_setting changes one.
        They are then changes like the rest, to be taken back, put back or saved. Of the copy kept while the ECU
        was away, what was not chosen is given up (the ECU's stands), and when nothing of it is left to write the
        ECU's own tune is on show again; a tune file stays as it is. Returns {"written": [names], "failed":
        [{"what", "why"}], "left": how many places still differ}. ValueError where nothing can be written now."""
        with self._lock:
            can, why = self._live_state()
            if not can:
                raise ValueError(why)
            if self._writing_differences:
                raise ValueError(tr("Differences are being written to the ECU already."))
            copy, wanted, groups, _ = self._differences()
            kinds = catalog.tables(wanted.compat)
            chosen = {str(item) for item in (chosen or [])}
            tables, settings, given_up = [], [], []
            for group, found in groups.items():
                for parameter, cells in sorted(found["cells"].items()):
                    if "%s:t%d" % (group, parameter) in chosen:
                        tables.append((parameter, sorted(cells), [cells[cell][0] for cell in sorted(cells)]))
                    else:
                        given_up += [{"parameter": parameter, "row": r, "column": c, "after": theirs}
                                     for (r, c), (_, theirs, _) in cells.items()]
                for place, (yours, theirs, _) in sorted(found["settings"].items()):
                    if "%s:s%s" % (group, place) in chosen:
                        settings.append((place, yours))
                    else:
                        given_up.append({"kind": "setting", "path": place, "after": theirs})
            if not tables and not settings and copy is None:
                raise ValueError(tr("Nothing was chosen to write."))
            self._writing_differences = True
            self._differences_written = number = self._differences_written + 1
        who = who or ("page, from the tune kept while the ECU was away" if copy is not None else "page, from a tune file")
        written, failed = [], []
        try:
            for parameter, cells, values in tables:
                kind = kinds[parameter]
                try:
                    with self._lock:
                        self._changing(who, lambda live: live.apply(parameter, cells, "put", values,
                                                                    tag="differences-%d" % number))
                    written.append(kind.title)
                except (ValueError, IndexError, KeyError) as exc:
                    failed.append({"what": kind.title, "why": said(reason(exc))})
            for place, value in settings:
                try:
                    self.edit_setting(place, value, who=who, on_unit=True)
                    written.append(edit._shown(place))
                except (ValueError, KeyError) as exc:
                    failed.append({"what": edit._shown(place), "why": said(reason(exc))})
        finally:
            with self._lock:
                self._writing_differences = False
                left = 0
                if copy is not None and self.copy is copy:
                    if failed:                  # it stays, with what could not be written; the rest is settled
                        offline.put(copy.draft, given_up)
                        copy.met = False
                        if self._copy_folder() is not None:
                            offline.keep(self._copy_folder(), copy, whole=False)
                        left = len(failed)
                    else:
                        self._copy_done()
                self._revision += 1
        return {"written": written, "failed": failed, "left": left}

    def drop_copy(self):
        """Give up the tune kept while the ECU was away, with what was changed in it: the ECU's own tune is on show
        again. ValueError where there is none, or while the ECU is away (then "Discard all changes" gives up what
        was changed, and the ECU's tune as it was last known stays on show)."""
        with self._lock:
            if self.copy is None:
                raise ValueError(tr("No tune is kept here from while the ECU was away."))
            if not self.connected:
                raise ValueError(tr("The ECU is away: its tune as it was last known is all there is to show."))
            self._copy_done()

    # ---- the simulated ECU's cable and ignition: to rehearse what a real one's going away does ----------------------

    def demo_cable(self, plugged, cycled=False):
        """Pull the simulated ECU's cable, or plug it in again; ``cycled``: its ignition was off meanwhile, so what was
        only in its working memory is gone. ValueError for anything but a simulated ECU."""
        with self._lock:
            if self.source != "demo" or self.demo is None:
                raise ValueError(tr("Only a simulated ECU's cable can be pulled from here."))
            if cycled:
                self.demo.restart()
            self.demo.silent = not plugged
            self._revision += 1

    def demo_engine(self, running):
        """Stop the simulated ECU's engine (its ignition stays on), or start it again: an output is tested with the
        engine stopped. ValueError for anything but a simulated ECU."""
        with self._lock:
            if self.source != "demo" or self.demo is None:
                raise ValueError(tr("Only a simulated ECU's engine can be stopped from here."))
            self.demo.engine.stopped = not running
            self._revision += 1

    # ---- what an agent may change of the tune the unit runs ------------------------------------------------
    # Nothing, until a person switches it on (agent_allow). Then: cells of any table of the tune (or only of the
    # tables it was kept to, if some were named), each change within limits (onunit.Limits), in the unit's working
    # memory. It can take its changes back; it cannot keep them in the unit's flash, and it cannot change a tune file.

    def _agent_table_list(self):
        """The tables an agent is kept to, or None: any table of the tune."""
        return None if self._agent_tables is None else list(self._agent_tables)

    def agent_state(self):
        self._agent_as_chosen()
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
        """Switch changing the ECU's tables on or off for agents. Switching on may set the limits (see
        agent_limits) and keep the agent to some tables (their parameter numbers; "all" or an empty list lets it
        change any table again). What is not given stays as it was. Returns agent_state(). ValueError, with the
        reason, where the ECU's tune cannot be changed at all, or for limits and tables that make no sense."""
        with self._lock:
            self._revision += 1
            if not on:
                self._agent_on = False
                run = self._autotune
                if run is not None and run.state == "running" and run.who == "agent":
                    self._autotune_halt(run, later(lambda: tr("Agents were switched off, and this run was an "
                                                              "agent's.")))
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
                    raise ValueError(tr("Tables are named by their parameter numbers."))
                unknown = [parameter for parameter in chosen if parameter not in kinds]
                if unknown:
                    raise ValueError(tr("This ECU has no table %s.") % ", ".join(str(p) for p in unknown))
                self._agent_tables = chosen
            self._agent_limits, self._agent_on = limits, True
            return self.agent_state()

    def _agent_may(self, parameter=None):
        """ValueError, with the reason, unless an agent may change the ECU's tune now (and this table of it)."""
        can, why = self._live_state()
        if not can:
            raise ValueError(why)
        if not self._agent_on:
            raise ValueError("Changing the ECU's tables is not switched on for agents. A person switches it on in fttune's "
                             "menu (Let an agent change tables); until then the tune can only be read.")
        if self._copy_shown() is not None:
            raise ValueError("Changes made to the tune while the ECU was away are waiting on the page: what is on show (and "
                             "what read_table gives) is that tune and not the one the ECU runs. Someone has to write them to "
                             "the ECU on the page, or take the ECU's tune, first.")
        if self._file_shown() is not None:
            raise ValueError("A tune file is open on the page, so what is on show (and what read_table gives) is that file "
                             "and not the tune the ECU runs. Someone has to go back to the ECU's tune on the page first.")
        if parameter is None:
            return
        kinds, kept_to = catalog.tables(self.compat), self._agent_table_list()
        if parameter not in kinds:
            raise ValueError("This ECU has no table %d. list_tables gives the tables it has." % parameter)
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
        """An agent's change to cells of one table of the tune the ECU runs (see edit.new_values for the operations).

        The cells are named either as [row, column] pairs (``cells``), or by where they lie: ``rows`` and
        ``columns``, each a range [from, to] in the values of that axis, ends included. Returns {"cells", "table",
        the units of the axes and of the cells, "changed": [{row, column, row_value, column_value, before, after}],
        "engine": the main engine values at that moment}. ValueError, with the reason, when it may not, or when
        the change is beyond its limits.
        """
        parameter = int(parameter)
        with self._lock:
            self._agent_may(parameter)
            self._must_be_in_use(parameter)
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
                    raise ValueError("The ECU has no such table to change.")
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

    def lambda_bounds(self):
        """(lambda_min, lambda_max) of autotune's settings: the lambda readings it believes, which a lambda laid over a
        table is kept within too (logfile.reading_bounds)."""
        with self._lock:
            chosen = autotune.clean(self.prefs.get("autotune"))
        return chosen["lambda_min"], chosen["lambda_max"]

    def live_on_table(self, parameter, channels, seconds=30.0, bounds=None):
        """Where on one of the ECU's tables the engine was in the last ``seconds``, and what some live values read
        there. Nothing is waited for: it is worked out from the live values the app has kept (ten minutes at most).

        Per visited cell: its row and column values, what the table holds there, how many readings fell nearest to
        it and for how long, and each channel's lowest, mean and highest (None where none was kept) and how many of
        its readings were left out. A lambda reading (logfile.is_lambda_reading) is kept within ``bounds``, or
        autotune's (lambda_bounds) when none are given, or not thinned at all with logfile.EVERY; any other channel
        keeps every reading. KeyError for a table the ECU does not have; ValueError where it is not known which live
        values run along the table's axes, or without an ECU.
        """
        with self._lock:
            unit, compat = self.unit, self.compat
            if unit is None or compat is None or self.opened is not None:
                raise ValueError(tr("There is no ECU whose tune is on show to lay live values over."))
            shown = self.table(int(parameter))
        if shown is None:
            raise KeyError(parameter)
        if shown["row_channel"] is None or shown["column_channel"] is None or not shown["rows"] or not shown["columns"]:
            raise ValueError(tr("It is not known which live values run along the axes of %s, so nothing can be laid over "
                                "it. That is known for the six main tables.") % shown["title"])
        known = catalog.channels(compat)
        along = (known[shown["row_channel"]], known[shown["column_channel"]])
        wanted = [known[int(number)] for number in channels if int(number) in known]
        shaped = tables_module.Table(None, shown["rows"], shown["columns"], shown["cells"])
        lam = self.lambda_bounds()
        kept = {channel.id: logfile.reading_bounds(channel, bounds if logfile.is_lambda_reading(channel) else logfile.EVERY,
                                                   lam) for channel in wanted}
        frames = unit.live.history(float(seconds))
        cells, readings, left_out = {}, 0, {channel.label: 0 for channel in wanted}
        for _, raw in frames:
            if along[0].id not in raw or along[1].id not in raw:
                continue
            r, c = shaped.locate(along[0].value(raw[along[0].id]), along[1].value(raw[along[1].id]))
            seen = cells.setdefault((int(round(r)), int(round(c))), [0, {}])
            seen[0] += 1
            readings += 1
            for channel in wanted:
                if channel.id in raw:
                    value, within = channel.value(raw[channel.id]), kept[channel.id]
                    stats = seen[1].setdefault(channel.label, [0, 0.0, None, None, 0])
                    if (within["low"] is not None and not value >= within["low"]) or \
                            (within["high"] is not None and not value <= within["high"]):
                        stats[4] += 1
                        left_out[channel.label] += 1
                    elif not stats[0]:
                        stats[:4] = [1, value, value, value]
                    else:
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
                "bounds": {channel.label: kept[channel.id] for channel in wanted}, "left_out": left_out,
                "cells": [{"row": shown["rows"][i], "column": shown["columns"][j], "table_value": shown["cells"][i][j],
                           "readings": n, "seconds": round(n * each, 2),
                           "values": {label: {"min": None if not count else round(low, 4),
                                              "mean": None if not count else round(total / count, 4),
                                              "max": None if not count else round(high, 4), "left_out": out}
                                      for label, (count, total, low, high, out) in stats.items()}}
                          for (i, j), (n, stats) in sorted(cells.items())],
                "engine_now": now}

    def agent_setting(self, path, value):
        """An agent changes one setting of the tune the ECU runs, within its limits (onunit.Limits.check_setting).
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

    # ---- autotune: the main fuel table corrected from lambda while the engine runs (autotune.py) ---------------
    # A run is fed every live packet by a thread of the session's. In apply mode what it plans goes to the ECU's
    # working memory the way every change to its tune goes (read back, journal), and the whole run is one step of
    # undo; propose only reads, and so asks for no permission to write. It stops by itself when what it works on is
    # gone or no longer allowed, says why, and never starts again by itself.

    def _autotune_kind(self):
        """The fuel table autotune works on: the first of autotune.FUEL_TABLES the ECU has that is in use."""
        kinds = catalog.tables(self.compat) if self.compat is not None else {}
        for parameter in autotune.FUEL_TABLES:
            kind = kinds.get(parameter)
            if kind is not None and self._table_state(kind)["in_use"] is not False:
                return kind
        return None

    def _autotune_target(self, kind):
        """The parameter of the ECU's lambda target table that goes with the fuel table, if it has one in use."""
        kinds = catalog.tables(self.compat) if self.compat is not None and kind is not None else {}
        target = kinds.get(autotune.TARGETS.get(kind.parameter)) if kind is not None else None
        return target.parameter if target is not None and self._table_state(target)["in_use"] is not False else None

    def _autotune_dead(self, settings):
        """{"ms", "from"}: the injectors' dead time, a number set for autotune, else the ECU's own setting."""
        if settings["dead_time"] != "ecu":
            return {"ms": float(settings["dead_time"]), "from": "fixed"}
        tune = self.unit_tune or self.tune
        try:
            return {"ms": float(tune.setting(autotune.DEAD_TIME)), "from": "ecu"}
        except (AttributeError, TypeError, ValueError):
            return {"ms": 0.0, "from": "unknown"}

    def _autotune_settings_for(self, who):
        """The settings a run of ``who`` works with: those kept in the preferences; an agent's held to its level."""
        values = autotune.clean(self.prefs.get("autotune"))
        limits = self._agent_limits
        if who == "agent" and not limits.free:
            values = autotune.clean({"step_max": min(values["step_max"], limits.step),
                                     "total_max": min(values["total_max"], limits.total)}, values)
        return values

    def _autotune_can(self, mode):
        """(whether a run could be started now in this mode, why not)."""
        if self.unit is None or self.status is None:
            return False, tr("No ECU is connected: autotune works on the tune an ECU runs.")
        if self._copy_shown() is not None:
            return False, tr("Changes made while the ECU was away are waiting: autotune works on the tune the ECU runs. "
                             "Write them to the ECU, or take the ECU's tune, first.")
        if self._file_shown() is not None:
            return False, tr("A tune file is on show: autotune works on the tune the ECU runs. Go back to the ECU's "
                             "tune first.")
        if self.sending is not None and self.sending["stage"] not in OVER:
            return False, tr("A tune is being sent, or a sending rehearsed: autotune waits until that is over.")
        age = self.unit.live.snapshot()[1]
        if age is None or age > self._stalled_after_s:
            return False, tr("No live values are coming from the ECU, and autotune works from them.")
        if self._slot_in_use() is None:
            return False, tr("The ECU has not said which of its map slots is in use.")
        if self._autotune_kind() is None:
            return False, tr("The ECU's tune has no main fuel table in use for autotune to work on.")
        if self._reading_tune and self.unit_tune is None and self.tune is None \
                and autotune.clean(self.prefs.get("autotune"))["dead_time"] == "ecu":
            # a real ECU's settings come some seconds after it connects, and the injectors' dead time is one of them:
            # a run begun without it would scale the whole pulse, which at idle is nearly three times too much
            return False, "%s %s" % (said(self._unit_tune_why) or "",
                                     tr("Autotune takes the injectors' dead time from them: start it again in a moment, "
                                        "or give the dead time in autotune's settings."))
        if mode == "apply":
            can, why = self._live_state()
            if not can:
                return False, "%s %s" % (why, tr("\"Propose only\" changes nothing on the ECU and can run."))
        return True, None

    def _autotune_halt(self, run, why=None):
        """Stop a run; ``why``, kept for later, says why it stopped by itself."""
        run.state, run.said = "stopped", why
        if run.stop is not None:
            run.stop.set()
        self._autotune_keep(run)
        self._revision += 1

    def _autotune_reads(self):
        """{name in a reading: the channel} of what autotune is fed, those this ECU has."""
        channels = catalog.channels(self.compat)
        numbers = {channel.key: number for number, channel in channels.items()}
        return {name: channels[numbers[key]] for name, key in AUTOTUNE_READS if key in numbers}

    def _autotune_file(self, name):
        return os.path.join(self.journal, "%s-autotune.json" % name)

    def _autotune_keep(self, run):
        """Keep the run's record on disk, next to the ECU's journal: only a real ECU's, as the journal."""
        if self.source != "usb":
            return
        kept = {"parameter": run.parameter, "slot": run.slot, "number": run.number, "who": run.who, "dead": run.dead,
                "target": run.target, "saved": time.time(), "tuner": run.tuner.record(time.monotonic())}
        path = self._autotune_file(run.name)
        try:
            os.makedirs(self.journal, exist_ok=True)
            with open(path + ".new", "w") as fh:
                json.dump(kept, fh)
            os.replace(path + ".new", path)
        except OSError:
            pass                                # the run goes on: only fttune closed would lose its record

    def _autotune_taken_up(self):
        """The run kept on disk for the ECU connected, taken up again as stopped, or None."""
        name = self._unit_name()
        try:
            with open(self._autotune_file(name)) as fh:
                kept = json.load(fh)
            kind = catalog.tables(self.compat)[int(kept["parameter"])]
            tuner = autotune.Tuner.taken_up(kept["tuner"], self._autotune_settings_for(kept["who"]),
                                            time.monotonic() - max(0.0, time.time() - float(kept["saved"])))
            run = _Run(int(kept["number"]), kept["who"], None, int(kept["slot"]), kind, tuner, kept["dead"],
                       kept["target"], self._autotune_reads(), name)
        except (OSError, KeyError, TypeError, ValueError, IndexError):
            return None                         # none, or none that this fttune can read
        run.state, run.met = "stopped", False
        self._autotune, self._autotune_runs = run, max(self._autotune_runs, run.number)
        self._revision += 1
        return run

    def _autotune_meet(self, unit):
        """Once the ECU is back (it was away, or fttune was started again and has a run of it kept on disk), tell the
        run what the ECU's table holds now. What the ECU lost of the run's changes with its working memory is
        proposed again; nothing is written."""
        with self._lock:
            if self.unit is not unit or self.status is None or self._scoping \
                    or (self.sending is not None and self.sending["stage"] not in OVER):
                return
            run = self._autotune
            if run is None and self.source == "usb" and self._autotune_looked is not unit:
                self._autotune_looked = unit
                run = self._autotune_taken_up()
            if run is None or run.met or run.state == "running" or run.slot != self._slot_in_use() \
                    or run.name != self._unit_name():
                return
            try:
                described = self._unit_table(catalog.tables(self.compat)[run.parameter], fresh=True)
            except (IOError, KeyError):
                return                          # it could not be read now: the next check tries again
            if described is None or len(described["rows"]) != len(run.tuner.rows) \
                    or len(described["columns"]) != len(run.tuner.columns):
                return
            lost = run.tuner.came_back(described["cells"])
            run.unit, run.met = unit, True
            if lost:
                run.said = run.lost_said = later(lambda count=len(lost): tr(
                    "The ECU came back without this run's changes to %d cells: it was switched off, or restarted, "
                    "before they were saved. They are proposed again, and Apply proposals writes them.") % count)
            self._autotune_keep(run)
            self._revision += 1

    def autotune_start(self, settings=None, who="page"):
        """Take the settings given (as autotune_settings does), then start: the stopped run goes on if it is of the
        same ECU, map slot and table and was started by the same ``who``, else a new run begins. Returns
        autotune_state(). ValueError, with the reason, where it cannot start."""
        with self._lock:
            run = self._autotune
            if run is not None and run.state == "running":
                if run.who == who:
                    return self.autotune_state()
                raise ValueError(tr("Autotune is running already: stop it first."))
            self._autotune_meet(self.unit)      # a run that has not seen the ECU's table since it was back sees it
            run = self._autotune
            if settings:
                self.autotune_settings(settings, who)
            chosen = self._autotune_settings_for(who)
            can, why = self._autotune_can(chosen["mode"])
            if not can:
                raise ValueError(why)
            kind, slot = self._autotune_kind(), self._slot_in_use()
            try:
                described = self.table(kind.parameter, fresh=True)      # as the ECU holds it now
            except IOError as exc:
                raise ValueError(tr("%s could not be read from the ECU: %s") % (kind.title, said(exc)))
            if described is None or not described["rows"]:
                raise ValueError(tr("The ECU's tune has no main fuel table in use for autotune to work on."))
            now = time.monotonic()
            if run is not None and run.unit is self.unit and run.met and run.name == self._unit_name() \
                    and run.slot == slot and run.parameter == kind.parameter and run.who == who:
                run.tuner.settings = chosen
                run.tuner.table_is(now, described["cells"])             # what was changed meanwhile is the new start
                if run.target is not None and run.tuner.target_table is None:
                    try:                        # a run taken up from disk
                        run.tuner.target_table = self._autotune_shape(self.table(run.target))
                    except IOError:
                        pass                    # then the live target is all it has to go by
            else:
                self._autotune_runs += 1
                dead, target = self._autotune_dead(chosen), self._autotune_target(kind)
                try:
                    shown = self.table(target) if target is not None else None
                except IOError:
                    shown = None                # then the live target is all it has to go by
                tuner = autotune.Tuner(described["rows"], described["columns"], described["cells"], chosen,
                                       dead=dead["ms"], step=1.0 / kind.value_scale,
                                       target_table=self._autotune_shape(shown),
                                       load="map" if kind.column_channel == catalog.MAP else "tps")
                run = self._autotune = _Run(self._autotune_runs, who, self.unit, slot, kind, tuner, dead, target,
                                            self._autotune_reads(), self._unit_name())
            run.state, run.said, run.checked, run.targeted = "running", None, now, now
            run.packets = self.unit.live.since(self.unit.live.packets)[0]       # from now on
            run.stop = threading.Event()
            run.thread = threading.Thread(target=self._autotune_loop, args=(run, run.stop), name="fttune-autotune",
                                          daemon=True)
            run.thread.start()
            self._revision += 1
            return self.autotune_state()

    @staticmethod
    def _autotune_shape(described):
        return None if described is None or not described["rows"] else \
            tables_module.Table(None, described["rows"], described["columns"], described["cells"])

    def autotune_stop(self, who="page"):
        """Stop the run; its record stays (autotune_reset forgets it). Returns autotune_state()."""
        with self._lock:
            run = self._autotune
            if run is not None and run.state == "running":
                self._autotune_halt(run)
            return self.autotune_state()

    def autotune_reset(self):
        """Forget a stopped run, and its record on disk. ValueError while it runs."""
        with self._lock:
            run = self._autotune
            if run is not None and run.state == "running":
                raise ValueError(tr("Autotune is running: stop it before its run is forgotten."))
            if run is not None and self.source == "usb":
                try:
                    os.remove(self._autotune_file(run.name))
                except OSError:
                    pass                        # there was none
            self._autotune = None
            self._revision += 1
            return self.autotune_state()

    def autotune_settings(self, changes, who="page"):
        """Change some of autotune's settings, checked strictly (ValueError naming the setting): kept in the
        preferences, and taken by a run at once. Returns autotune_state()."""
        with self._lock:
            values = autotune.clean(changes, self.prefs.get("autotune"), strict=True)
            run = self._autotune
            if run is not None and run.state == "running" and values["mode"] == "apply" \
                    and run.tuner.settings["mode"] != "apply":
                can, why = self._live_state()
                if not can:
                    raise ValueError(why)
            self.prefs.update({"autotune": values})
            if run is not None:
                run.tuner.settings = self._autotune_settings_for(run.who)
            self._revision += 1
            return self.autotune_state()

    def _autotune_write(self, run, due):
        """Write cells the run worked out to the ECU's working memory and tell the run what the ECU holds then.
        A write that fails stops a running run, with the reason; the error is raised all the same."""
        cells = sorted(due)
        try:
            done = self._changing("autotune (agent)" if run.who == "agent" else "autotune",
                                  lambda live: live.apply(run.parameter, cells, "put", [due[cell] for cell in cells],
                                                          tag="autotune-%d" % run.number))
        except (ValueError, IndexError) as exc:
            if run.state == "running":
                self._autotune_halt(run, reason(exc))
            raise ValueError(reason(exc))
        run.tuner.wrote(time.monotonic(), done["kept_at"])
        self._autotune_keep(run)

    def _autotune_same(self, run):
        self._autotune_meet(self.unit)
        # (the connection stays the same object when the cable is plugged in again, whichever ECU is on it then)
        if run.unit is not self.unit or run.name != self._unit_name() or run.slot != self._slot_in_use():
            raise ValueError(tr("The ECU, or the map in use on it, is not the one this run of autotune worked on."))
        if not run.met:
            raise ValueError(tr("The ECU's table could not be read again since the ECU came back: try again in a "
                                "moment."))

    def autotune_apply(self, who="page"):
        """Write the run's proposals now, and what the ECU lost of its changes. ValueError where the ECU's tune may
        not be changed. Returns autotune_state()."""
        with self._lock:
            run = self._autotune
            if run is None:
                raise ValueError(tr("There is no run of autotune whose proposals could be written."))
            self._live()
            self._autotune_same(run)
            now = time.monotonic()
            described = self.table(run.parameter)       # a cell changed here since is not written over
            if described is not None:
                run.tuner.table_is(now, described["cells"])
            due = run.tuner.plan(now, force=True)
            if due:
                self._autotune_write(run, due)
                run.unsay_lost()                # a forced plan writes all that was lost
            return self.autotune_state()

    def autotune_put_back(self, who="page"):
        """Stop the run, and give every cell it changed what it held when the run began; what the ECU lost is no
        longer proposed. Returns autotune_state()."""
        with self._lock:
            run = self._autotune
            if run is None:
                raise ValueError(tr("There is no run of autotune to put back."))
            self._live()
            self._autotune_same(run)
            if run.state == "running":
                self._autotune_halt(run)
            back = run.tuner.restore()
            kept = {}
            if back:
                cells = sorted(back)
                values = [back[cell] for cell in cells]
                done = self._changing("autotune (agent)" if who == "agent" else "autotune",
                                      lambda live: live.apply(run.parameter, cells, "put", values))
                kept = done["kept_at"]
            run.tuner.wrote(time.monotonic(), kept, back=True)
            run.unsay_lost()
            self._autotune_keep(run)
            return self.autotune_state()

    def agent_autotune(self, action, body):
        """What an agent asks of autotune: "start", "stop", "settings", "apply" or "put_back", with the body the page
        would send. Everything but stopping needs agents switched on; an agent's run is held to its level; a run a
        person started and that is running an agent may only stop. Returns autotune_state()."""
        with self._lock:
            if action == "stop":
                return self.autotune_stop(who="agent")
            if action not in ("start", "settings", "apply", "put_back"):
                raise ValueError("Autotune has no action called %s." % action)
            kind = self._autotune_kind()
            self._agent_may(kind.parameter if kind is not None else None)
            run = self._autotune
            if run is not None and run.state == "running" and run.who != "agent":
                raise ValueError("A person started this run of autotune and it is running: an agent may stop it "
                                 "(autotune_stop), and nothing else.")
            body = body if isinstance(body, dict) else {}
            if action == "start":
                return self.autotune_start(body.get("settings"), who="agent")
            if action == "settings":
                return self.autotune_settings(body, who="agent")
            if action == "apply":
                return self.autotune_apply(who="agent")
            return self.autotune_put_back(who="agent")

    def _autotune_loop(self, run, stop):
        """The run's thread: twenty times a second, feed it what came, hand it the table, write what it plans."""
        while not stop.wait(0.05):
            with self._lock:
                if self._autotune is not run or run.state != "running":
                    return
                if self._scoping or (self.sending is not None and self.sending["stage"] not in OVER):
                    continue                    # a capture or a sending: nothing else is asked of the ECU meanwhile
                why = self._autotune_halts(run)
                if why is None:
                    try:
                        why = self._autotune_pass(run)
                    except ValueError:
                        pass                    # a write that failed has stopped the run, and said why
                    except (IOError, TransportError) as exc:
                        why = reason(exc)       # the table could not be read
                if why is not None:
                    self._autotune_halt(run, why)
                if run.state != "running":
                    return

    def _autotune_halts(self, run):
        """Why the run may not go on (kept for later), or None."""
        if self.unit is not run.unit or self.status is None:
            return later(lambda: tr("The ECU went away (ignition off, or the cable?)."))
        age = self.unit.live.snapshot()[1]
        if age is None or age > self._stalled_after_s:
            return later(lambda: tr("The ECU stopped sending live values."))
        if self._slot_in_use() != run.slot:
            return later(lambda: tr("Another map slot is in use on the ECU now."))
        if self._file_shown() is not None:
            return later(lambda: tr("A tune file was opened: autotune works on the tune the ECU runs."))
        if run.who == "agent" and not self._agent_on:
            return later(lambda: tr("Agents were switched off, and this run was an agent's."))
        if run.tuner.settings["mode"] == "apply":
            can, why = self._live_state()
            if not can:
                return why
        return None

    def _autotune_pass(self, run):
        """One turn of the run's thread; why it may not go on, or None."""
        tuner, now = run.tuner, time.monotonic()
        count, packets = self.unit.live.since(run.packets)
        run.packets = count
        for when, raw in packets:
            tuner.feed(when, {name: channel.value(raw[channel.id]) if channel.id in raw else None
                              for name, channel in run.channels.items()})
        if now - run.checked >= 0.5:
            run.checked = now
            tuner.settings = self._autotune_settings_for(run.who)
            if self._table_state(run.kind)["in_use"] is False:
                return later(lambda: tr("The fuel table autotune worked on is no longer in use in the ECU's tune."))
            described = self.table(run.parameter)       # as fttune remembers it: changes made here meanwhile
            if described is not None:
                tuner.table_is(now, described["cells"])
        if run.target is not None and now - run.targeted >= 2.0:
            run.targeted = now
            kept = self._tables.get((run.slot, run.target))     # what is remembered of it: it is not read for this
            if kept is not None:
                tuner.target_table = self._autotune_shape(kept)
        due = tuner.plan(now)                   # in propose mode: nothing, and the proposals are worked out
        if due:
            self._autotune_write(run, due)
        return None

    def _autotune_now(self, kind, rows, columns):
        """What the live values are, for when no run is fed them: the engine's place on the table, and no gate."""
        frame = self.frame()
        channels = catalog.channels(self.compat) if self.compat is not None else {}
        numbers = {channel.key: number for number, channel in channels.items()}
        value = lambda key: frame["values"].get(numbers.get(key))
        rpm, map_bar, tps = value("RPMIndex"), value("MAPIndex"), value("TPSIndex")
        load = map_bar if kind is None or kind.column_channel == catalog.MAP else tps
        at = None
        if rows and columns and rpm is not None and load is not None:
            at = [round(v, 3) for v in tables_module.Table(None, rows, columns, None).locate(rpm, load)]
        return {"rpm": rpm, "load": load, "map": map_bar, "tps": tps, "lam": value("LambdaMF_Index"),
                "target": value("LambdaTargetIndex"), "target_from": None, "correction": value("LambdaCorrectionIndex"),
                "error": None, "delay": None, "at": at, "sensed": None, "gate": "idle",
                "gates": dict.fromkeys(("engine", "rpm", "load", "temp", "lambda", "target", "steady", "follows"))}

    def autotune_state(self, brief=False):
        """What autotune is doing and has done (the contract between program and page, in the plan): its state,
        whether it can start, the table and target it works with, its settings, the engine now, and with a run its
        record. ``brief`` leaves out the cells, the trace and the log."""
        with self._lock:
            run = self._autotune
            settings = run.tuner.settings if run is not None else autotune.clean(self.prefs.get("autotune"))
            kind = run.kind if run is not None else self._autotune_kind()
            rows = columns = None
            if run is not None:
                rows, columns = run.tuner.rows, run.tuner.columns
            elif kind is not None:
                try:
                    described = self.table(kind.parameter)
                except IOError:
                    described = None
                if described is not None and described["rows"]:
                    rows, columns = described["rows"], described["columns"]
            table = None
            if kind is not None and rows:
                table = {"parameter": kind.parameter, "title": kind.title, "rows": rows, "columns": columns,
                         "row_unit": kind.row_unit, "column_unit": kind.column_unit, "value_unit": kind.value_unit,
                         "decimals": kind.decimals, "load": "map" if kind.column_channel == catalog.MAP else "tps"}
            target = run.target if run is not None else self._autotune_target(kind)
            kinds = catalog.tables(self.compat) if self.compat is not None else {}
            can, why = self._autotune_can(settings["mode"])
            can_write, why_write = self._live_state()
            found = {"state": run.state if run is not None else "idle", "can": can, "why": why,
                     "can_write": can_write, "why_write": why_write, "who": run.who if run is not None else None,
                     "said": said(run.said) if run is not None else None, "table": table,
                     "target": {"setting": settings["target"],
                                "table": {"parameter": target, "title": kinds[target].title} if target in kinds
                                else None},
                     "dead_time": run.dead if run is not None else self._autotune_dead(settings),
                     "settings": dict(settings), "levels": autotune.LEVELS}
            if run is None:
                found["now"] = self._autotune_now(kind, rows, columns)
            elif run.state == "running":
                found.update(run.tuner.snapshot(time.monotonic(), brief))
            else:
                found.update(run.tuner.snapshot(run.tuner.last_event or time.monotonic(), brief, now=time.monotonic()))
                found["now"] = self._autotune_now(kind, rows, columns)
            return found

    # ---- the unit's own oscilloscope (scope.py) ----------------------------------------------------------------
    # It switches the unit into another mode for the time of a capture: no live values come meanwhile, and
    # nothing else is asked of it. On a real unit the first capture is taken with the engine stopped, so that
    # going into the mode and coming out of it has been seen to work before an engine depends on it.

    def _rpm_now(self):
        frame = self.frame()
        if self.compat is None or frame["age"] is None or frame["age"] > self._stalled_after_s:
            return None
        numbers = {channel.key: number for number, channel in catalog.channels(self.compat).items()}
        return frame["values"].get(numbers.get("RPMIndex"))

    def _scope_tried(self):
        """Whether the journal has a capture on this ECU, engine stopped, from which the ECU came back."""
        try:
            names = sorted(n for n in os.listdir(self.journal) if n.startswith(self._unit_name() + "-") and n.endswith(".jsonl"))
        except OSError:
            return False
        for name in names:
            try:
                with open(os.path.join(self.journal, name)) as fh:
                    for line in fh:
                        if '"scope"' in line:
                            entry = json.loads(line)
                            if entry.get("what") == "scope" and entry.get("left") and entry.get("stopped") and entry.get("scans"):
                                return True
            except (OSError, ValueError):
                continue
        return False

    def scope(self, seconds=1.0, rate=50000, who="page"):
        """Take a capture with the ECU's own oscilloscope: ``seconds`` (0.05 to 5) at ``rate`` samples a second
        (one of scope.RATES). Returns what scope_seen gives of it, without samples. ValueError, with the reason,
        when it cannot be taken; a real ECU's first capture is one with the engine stopped."""
        seconds, rate = float(seconds), int(rate)
        if rate not in scope_module.RATES:
            raise ValueError(tr("The oscilloscope samples at one of these rates a second: %s.")
                             % ", ".join(map(str, scope_module.RATES)))
        if not 0.05 <= seconds <= 5.0:
            raise ValueError(tr("A capture takes from 0.05 to 5 seconds."))
        with self._lock:
            if self.unit is None or self.status is None:
                raise ValueError(tr("No ECU is connected to take a capture from."))
            if self.source == "usb" and not self.allow_writes:
                raise ValueError(tr("The oscilloscope switches a real ECU into another mode for the time of a capture. "
                                    "fttune does that only when it was started with --allow-writes.") + _in_the_app())
            if self._scoping or (self.sending is not None and self.sending["stage"] not in OVER) or self.logbook.busy():
                raise ValueError(tr("The ECU is busy with a capture, a tune being sent or a log being read out: try again "
                                    "when that is over."))
            unit, rpm = self.unit, self._rpm_now()
            stopped = rpm is not None and rpm < 50
            if self.source == "usb" and not stopped and not self._scope_tried():
                raise ValueError(tr("The oscilloscope has not been run on this ECU yet. Its first capture is taken with the "
                                    "engine stopped and the ignition on: that shows the ECU goes into the mode and comes "
                                    "out of it again, before a running engine depends on it. After that it can be used "
                                    "with the engine running."))
            reader = scope_module.Reader()
            samples = scope_module.Samples(rate, seconds, 400 <= self.status.product_id < 500)
            self._scoping = True
            self._scope_coming = (reader, samples, rate, seconds)       # what scope_coming shows meanwhile
        try:
            _, _, left = unit.scope(rate, seconds, reader)
        except (IOError, TransportError) as exc:
            raise ValueError(tr("The oscilloscope could not be run: %s.") % said(exc).rstrip("."))
        finally:
            with self._lock:
                self._scoping = False
                self._scope_coming = None
                if self.unit is unit:
                    self._rewatch()                     # the live values, which stopped for the capture
        samples.take(reader.scans)                      # whatever was not looked at while it came
        channels = [samples.runs(0), samples.runs(1)]
        capture = {
            "taken": time.strftime("%Y-%m-%d %H:%M:%S"), "rate": rate, "asked_seconds": seconds, "left": left,
            "engine_stopped": stopped, "bytes": reader.received, "bytes_not_understood": reader.skipped,
            "unfinished": reader.unfinished, "first_bytes": reader.start.hex(), "runs": len(samples.begins),
            "scans": samples.scans, "whole": samples.whole,
            "seen": [scope_module.describe(channel, rate) for channel in channels]}
        with self._lock:
            self._scope = capture
            self._journal_entry({"what": "scope", "rate": rate, "seconds": seconds, "scans": len(reader.scans),
                                 "bytes": reader.received, "left": left, "stopped": stopped, "who": who})
            if not left:
                self.problem = later(lambda: tr("The ECU did not confirm leaving its oscilloscope mode. If no live values "
                                                "come, switch the ignition off and on."))
                self.failures.note("scope", self.problem)
            self._revision += 1
        return self.scope_seen(points=0)

    def scope_coming(self):
        """A capture that is being taken right now: {"capturing": True, "rate", "asked_seconds", "samples" and
        "seconds" that came so far, "window": them thinned for drawing, as scope_seen gives a stretch}. None when
        none is being taken."""
        with self._lock:
            coming = self._scope_coming
        if coming is None:
            return None
        reader, samples, rate, seconds = coming
        samples.take(reader.scans)
        found = samples.so_far()
        found.update(capturing=True, rate=rate, asked_seconds=seconds)
        return found

    def scope_seen(self, start_ms=0.0, length_ms=None, points=1200):
        """The latest capture: what was asked for and what came, what each channel shows (scope.describe), and its
        samples from ``start_ms`` on for ``length_ms`` (to the end if None), thinned to at most ``points`` places
        a channel (as the lowest and the highest of each stretch, so that no peak is lost); none if ``points`` is 0.
        Times count through the scans as if they followed each other without a break, which is not known."""
        with self._lock:
            capture = self._scope
        if capture is None:
            raise ValueError(tr("No capture has been taken with the oscilloscope yet."))
        rate, total = capture["rate"], len(capture["whole"][0])
        found = {name: capture[name] for name in ("taken", "rate", "asked_seconds", "left", "engine_stopped", "bytes",
                                                  "bytes_not_understood", "unfinished")}
        found.update(samples=total, seconds=round(total / float(rate), 4), scans=len(capture["scans"]),
                     unbroken_runs=capture["runs"], first_scans=capture["scans"][:4],
                     channels=[{"channel": name, "seen": said(seen)}             # what it shows, in words of this request's language
                               for name, seen in zip(scope_module.CHANNELS, capture["seen"])])
        if not capture["scans"]:
            found["first_bytes"] = capture["first_bytes"]       # for whoever has to work out what the unit sent instead
        if int(points) > 0 and total:
            first = max(0, min(total, int(round(float(start_ms) * rate / 1000.0))))
            count = total - first if length_ms is None else max(0, min(total - first, int(round(float(length_ms) * rate / 1000.0))))
            window = {"start_ms": round(first * 1000.0 / rate, 3), "length_ms": round(count * 1000.0 / rate, 3), "channels": []}
            for name, values in zip(scope_module.CHANNELS, capture["whole"]):
                lows, highs, step = scope_module.envelope(values[first:first + count], int(points))
                window["step_ms"] = round(step * 1000.0 / rate, 4)
                window["channels"].append({"channel": name, "low": [round(v, 2) for v in lows], "high": [round(v, 2) for v in highs]}
                                          if step > 1 else {"channel": name, "values": [round(v, 2) for v in lows]})
            found["window"] = window
        return found

    def agent_scope(self, seconds=1.0, rate=50000):
        """An agent takes a capture with the ECU's oscilloscope: only once a person has switched agents on."""
        with self._lock:
            self._agent_may()
        return self.scope(seconds, rate, who="agent")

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

    # ---- the ECU's own log memory (logmemory.py): only read, never erased ----------------------------------------

    def ecu_logs(self):
        """The logs in the ECU's memory (logmemory.Logbook.listing). ValueError, with the reason, when not now."""
        try:
            return self.logbook.listing()
        except logmemory.LogError as exc:
            raise ValueError(reason(exc))

    def fetch_ecu_logs(self, numbers=None, who="page"):
        """Start reading out some of the ECU's logs (the newest when none are named); returns at once, and
        state()["ecu_logs"] says how it goes. On a real ECU only with the engine stopped. ValueError, with the reason."""
        try:
            return self.logbook.fetch(numbers, who)
        except logmemory.LogError as exc:
            raise ValueError(reason(exc))

    def stop_ecu_logs(self):
        """Stop reading out logs; what was read of the log it was at is not kept."""
        return self.logbook.stop()

    def agent_undo(self):
        """Take the latest change to the ECU's tune back (whoever made it); what it was, or None."""
        with self._lock:
            self._agent_may()
            return self.edit_undo(who="agent")

    def agent_revert(self):
        """Put every changed table of the ECU back as it was before the changes (or when last kept); their names."""
        with self._lock:
            self._agent_may()
            return self.edit_revert(who="agent")

    def _edit_state(self):
        """What can be changed right now. ``live``: changes go to the ECU as they are made. ``settings``: settings
        can be changed too, not only table cells. ``undo``: how many changes can be taken back."""
        if self._file_shown() is not None:
            draft = self._draft_there()
            return {"can": True, "why": None, "changes": self._named_changes(draft.changes() if draft else []),
                    "undo": draft.undo_count if draft else 0, "live": False, "settings": True}
        can, why = self._live_state()
        live = self._live_changes() if can else None
        return {"can": can, "why": why, "changes": self._named_changes(live.changes() if live else []),
                "undo": live.undo_count if live else 0, "live": can, "settings": can and self.unit_tune is not None}

    def _named_changes(self, changes):
        """The changes, each setting also by what FT Manager's screens call it ("label"), where a page shows it."""
        if any(change["kind"] == "setting" for change in changes) and self._shown_compat() is not None:
            view = self._view()
            for change in changes:
                if change["kind"] == "setting":
                    change["label"] = view.label_of(change["path"])
        return changes

    def _shown_compat(self):
        shown = self._file_shown()
        return shown.compat if shown is not None else self.compat

    # ---- sending the tune file that is open to a spare map slot of the unit ---------------------------
    # The agreed way: only to a slot that is not in use, what the slot held is kept in a file first, everything
    # written is read back and compared, and the unit is switched to the new tune only when asked afterwards.

    def _slot_in_use(self):
        return None if self.unit is None else self.unit.live.snapshot()[3]

    def _reach_state(self):
        """(whether there is a tune file open and an ECU with a spare map slot for it, why not): what a sending
        needs, and a rehearsal of one."""
        if self.unit is None or self.status is None:
            return False, tr("No ECU is connected to send a tune to.")
        if self.opened is None:
            return False, tr("Open the tune file to send first: what is shown now is the tune the ECU itself holds.")
        if self._slot_in_use() is None:
            return False, tr("The ECU has not said which of its map slots is in use.")
        if _slot_count(self.status) < 2:
            return False, tr("This ECU has one map slot only, so there is no spare one to send a tune to.")
        why = sending.cannot_send(self.status, self.opened)
        if why is not None:
            return False, said(why)
        return True, None

    def _send_state(self):
        """(whether the tune file that is open can be sent to the ECU, why not)."""
        can, why = self._reach_state()
        if can and self.source == "usb" and not self.allow_writes:
            return False, tr("Writing to a real ECU is locked: it has never been tried on one. Read \"Sending a tune to a "
                             "unit\" in the README first; fttune then has to be started with --allow-writes.") + _in_the_app()
        return can, why

    def _engine_must_be_stopped(self, unit, rule=None):
        """ValueError unless a real ECU's engine is known to stand still. (The simulated engine is not asked.)
        ``rule``: why it has to, in words; by default that a tune is only sent, and a map selected, with it stopped."""
        if self.source != "usb":
            return
        raw, age, _, _ = unit.live.snapshot()
        if age is None or age > self._stalled_after_s or catalog.RPM not in raw:
            raise ValueError(tr("fttune cannot see the engine speed right now, so it cannot tell that the engine is stopped."))
        if raw[catalog.RPM] != 0:
            raise ValueError(tr("The engine is running. %s")
                             % (rule or tr("A tune is only sent, and a map only selected, with the engine stopped.")))

    def _named(self, parameters):
        """Parameters by what they are called on the page: kept for later, as a sending names them in a thread of
        its own and the page asks for them in its language."""
        kinds = catalog.tables(self.compat) if self.compat is not None else {}
        return [later(lambda kind=kinds[n]: kind.title) if n in kinds else later(lambda n=n: tr("settings block %d") % n)
                for n in parameters]

    def unit_slots(self):
        """The map slots of the ECU: [{slot (counted from 0), name, in_use}]. ValueError without an ECU."""
        with self._lock:
            unit, status = self.unit, self.status
        if unit is None or status is None:
            raise ValueError(tr("No ECU is connected."))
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
                raise ValueError(tr("A tune is being sent already."))
            if self.logbook.busy():
                raise ValueError(tr("A log is being read out of the ECU: a tune is sent when that is over."))
            unit, active, slot = self.unit, self._slot_in_use(), int(slot)
            if not 0 <= slot < _slot_count(self.status):
                raise ValueError(tr("The ECU has no map slot %d.") % (slot + 1))
            if slot == active:
                raise ValueError(tr("Map slot %d is the one in use. A tune is only ever sent to another slot, so that the map "
                                    "the engine runs on stays as it is.") % (slot + 1))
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
        so a real ECU that is locked for writing can be rehearsed with.

        Returns at once; state()["sending"], with "rehearsal" true, tells how it goes and what came of it.
        ValueError, with the reason, if it cannot be made.
        """
        with self._lock:
            can, why = self._reach_state()
            if not can:
                raise ValueError(why)
            if self.sending is not None and self.sending["stage"] not in OVER:
                raise ValueError(tr("A tune is being sent, or a sending rehearsed, already."))
            if self.logbook.busy():
                raise ValueError(tr("A log is being read out of the ECU: a sending is rehearsed when that is over."))
            unit, active, slot = self.unit, self._slot_in_use(), int(slot)
            if not 0 <= slot < _slot_count(self.status):
                raise ValueError(tr("The ECU has no map slot %d.") % (slot + 1))
            if slot == active:
                raise ValueError(tr("Map slot %d is the one in use. A tune is only ever sent to another slot, so there is "
                                    "no sending to it to rehearse.") % (slot + 1))
            self._engine_must_be_stopped(unit, tr("A rehearsal asks the ECU for several hundred parameters in a few "
                                                  "seconds: it is made with the engine stopped."))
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
            problem = later(lambda detail=reason(exc): tr("The rehearsal could not be made: %s. Nothing was written.")
                            % said(detail).rstrip("."))
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        result = None
        if found is not None:
            compared = len([write for write in plan.writes if write.slot == plan.slot])
            result = {"slot": slot, "rehearsal": True, "total": len(plan.writes), "tune_format": plan.tune_format,
                      "tidied": list(getattr(plan, "said", [])),
                      "unit_format": plan.unit_format, "read": len(found.held), "unread": self._named(found.unread),
                      "lacks": len([kept for kept in found.held.values() if kept is None]),
                      "in_both": len(found.in_both), "alike": len(found.alike),
                      # from map format 182 on: what a sending would write by the slot's hashes, and leave out
                      "by_hash": plan.by_hash, "would_write": len(found.would_write), "held": self._named(found.already),
                      "blank": self._named(found.blank), "unhashed": found.unhashed,
                      "in_use": {"slot": active, "compared": compared, "same": len(found.same),
                                 "differing": self._named(entry["parameter"] for entry in found.differing),
                                 "absent": self._named(found.absent), "locked": self._named(found.locked),
                                 "unread": self._named(found.unread_in_use)}}
        with self._lock:
            if self.sending is None:
                return                                  # closed meanwhile
            self.sending.update(stage="done" if found is not None and found.problem is None else "failed",
                                problem=problem, result=result)
            if self.sending["stage"] == "failed":
                self.failures.note("rehearsal", problem)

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
            problem = later(lambda detail=reason(exc): tr("Nothing was written: %s.") % said(detail).rstrip("."))
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        result = None
        if outcome is not None:
            named = self._named
            result = {"slot": slot, "complete": outcome.complete, "verified": outcome.verified,
                      "written": len(outcome.written), "total": len(plan.writes), "unknown": named(outcome.unknown),
                      # from map format 182 on only what differs is written: how many it set out to write, and what
                      # it left out as the slot held it already (or hashed it as all zeros)
                      "by_hash": plan.by_hash, "to_write": len(outcome.to_write), "held": named(outcome.already),
                      "blank": named(outcome.blank), "unhashed": outcome.unhashed,
                      "not_taken": named(entry["parameter"] for entry in outcome.not_taken),
                      "differing": named(entry["parameter"] for entry in outcome.differing), "unread": named(outcome.unread),
                      "tune_format": plan.tune_format, "unit_format": plan.unit_format,
                      "tidied": list(getattr(plan, "said", [])),
                      "kept_in": self._keep_before(outcome, name) if outcome.before else None}
        with self._lock:
            if self.sending is None:
                return                                  # closed meanwhile
            self._checked_slot = slot if outcome is not None and outcome.verified else None
            self._tables = {key: value for key, value in self._tables.items() if key[0] != slot}     # that slot holds something else now
            self.sending.update(stage="done" if outcome is not None and outcome.complete else "failed", problem=problem,
                                result=result)
            if self.sending["stage"] == "failed":
                self.failures.note("sending", problem)

    def _keep_before(self, outcome, name):
        """Write what the slot held before the sending to a file; returns where."""
        os.makedirs(self.backups, exist_ok=True)
        slot = outcome.plan.slot
        # named after the unit it came from, so that what a simulated unit held is never taken for a real one's
        unit = "".join(ch for ch in (self.status.serial if self.status is not None else "") if ch.isalnum()) or "unit"
        path = os.path.join(self.backups, "%s-slot-%d-before-%s.json" % (unit, slot + 1, time.strftime("%Y%m%d-%H%M%S")))
        with open(path, "w") as fh:
            json.dump({"what": "what map slot %d of the ECU held before the tune file %s was sent to it: each parameter as "
                               "the ECU gave it (hex), null where the slot had none" % (slot + 1, name),
                       "unit": self.status.serial if self.status is not None else None, "slot": slot + 1,
                       "taken": time.strftime("%Y-%m-%d %H:%M:%S"), "tune_sent": name,
                       "parameters": {str(number): None if kept is None else kept.hex()
                                      for number, kept in outcome.before.items()}}, fh, indent=0)
        return path

    def activate_slot(self, slot):
        """Make the slot a tune was just sent to (and read back the same) the map in use; returns the slot in use after.

        ValueError, with the reason, for any other slot, with a real ECU's engine running, or where writing is locked.
        """
        with self._lock:
            can, why = self._send_state()
            if not can:
                raise ValueError(why)
            slot = int(slot)
            if slot != self._checked_slot:
                raise ValueError(tr("Only the slot a tune was just sent to, and read back the same, can be selected from "
                                    "here. Any slot can be selected on the ECU's own screen."))
            unit, active = self.unit, self._slot_in_use()
            self._engine_must_be_stopped(unit)
        try:
            if not unit.acknowledged(units.activate_request(slot, active)):
                raise ValueError(tr("The ECU says it has no setting for the map in use."))
        except IOError as exc:
            raise ValueError(tr("The ECU did not take the change: %s.") % said(exc))
        deadline = time.monotonic() + 3.0
        while unit.live.snapshot()[3] != slot and time.monotonic() < deadline:
            time.sleep(0.05)
        with self._lock:
            self._checked_slot = None
        return unit.live.snapshot()[3]

    def open_demo(self, path, active_slot=0):
        """A simulated ECU that holds the given map and runs a made-up engine. Where fttune has no checked layout of
        the map's format, the ECU is of the nearest format it has one of (demo.tune_for)."""
        self.close()
        tune = demo.tune_for(mapfile.MapFile(path))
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
                raise IOError(later(lambda problem=problem: tr("this ECU's USB interface is not what FT Manager expects: %s")
                                    % problem))
            return transport

        self.follow(plug, "usb")

    def follow(self, opener, source="usb"):
        """Use the ECU that ``opener()`` connects to; keep trying while there is none."""
        self.close()
        with self._lock:
            self._opener, self.source = opener, source
        self._check()
        with self._lock:
            if self.unit is None and self.copy is None and self._copy_folder() is not None:
                # no ECU yet: the tune of the one seen last is on show meanwhile, with what was changed in it since
                self.copy = self._copy_named(offline.kept(self._copy_folder()))
                self._revision += 1
        self._keep()

    def _attach(self, transport):
        link = Link(transport, poll_ms=20).start()
        unit = Unit(link)
        status = unit.status()
        with self._lock:
            self.link, self.unit = link, unit
            self._adopt(status, later(lambda: tr("The ECU's firmware does not answer (ignition on?).")))
            if self.status:
                self._rewatch()
            else:                               # found on USB, and not taken up: what a report is for
                self.failures.note("connection", self.problem)

    def _adopt(self, status, problem):
        """Take in the ECU's answer to "who are you", or the lack of one (``problem`` says what that means, kept for later)."""
        was_there = self.status is not None
        self.status = status if status is not None and status.product_id in model.VALID_PRODUCT_IDS else None
        if self.status:
            self.compat, self.problem = self.status.compat, None
            self._last_status = self.status
            if not was_there:                   # an ECU turned up: what a person chose for agents holds from here
                self._agent_limits = onunit.Limits.of(self.prefs.get("agent_level"))
                self._agent_wanted = bool(self.prefs.get("agent_at_start"))
                self._agent_as_chosen()
        else:
            if status is not None:              # it answered, as a product fttune does not know
                problem = later(lambda product=status.product_id: tr("The ECU answered as product %d, which fttune does "
                                                                     "not know.") % product)
            self.problem = problem
            self._agent_on = False              # the unit is away: an agent starts from "off" when it is back
            self._revision += 1

    def _agent_as_chosen(self):
        """Switch changing the tune on for agents where a person chose that for every start (the preferences), as soon
        as the ECU's tune can be changed at all: it has to have said which of its maps is in use first."""
        if getattr(self, "_agent_wanted", False) and self._live_state()[0]:
            self._agent_wanted = False
            self._agent_on, self._agent_tables = True, None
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
        """Look after the connection: find the ECU if there is none, ask again for live values if they stopped."""
        self.bench.tidy()                               # an output's test that was let go of without a word is closed
        with self._lock:
            unit, opener = self.unit, self._opener
        if unit is None:
            if opener is not None:
                try:
                    self._attach(opener())
                except (TransportError, IOError) as exc:
                    with self._lock:
                        self.problem = reason(exc)
                    if not isinstance(exc, NotFound):   # (none on the bus is waiting, not a failure)
                        self.failures.note("connection", exc)
            return
        if self._scoping or (self.sending is not None and self.sending["stage"] not in OVER):
            return                                      # a tune is being sent, or a capture taken: nothing else is asked of the unit
        with self._lock:
            self._agent_as_chosen()
        self._pick_up(unit)
        self._autotune_meet(unit)
        if self.settings_from_unit:
            self._want_unit_tune(unit)
        self._copy_meet(unit)
        self._copy_flush()
        age = unit.live.snapshot()[1]
        if self.status is not None and age is not None and age < self._stalled_after_s:
            return                                      # live values keep arriving: all is well
        status = unit.status(attempts=2)
        with self._lock:
            if self.unit is not unit:
                return                                  # closed meanwhile
            was_away = self.status is None
            if status is None and not was_away:
                self._copy_make()                       # it goes away: its tune stays on show, and can be changed
            self._adopt(status, later(lambda: tr("The ECU stopped answering (ignition off, or the cable?).")))
            if self.status:
                if was_away:
                    self._tables = {}                   # its map may have been changed while it was away
                    self._unit_tune_of = None           # and so may its settings: they are read again
                    if self._live_changes() is not None:
                        self.live.recheck()             # and what was only in its working memory may be gone
                        self._revision += 1
                    self._picked_up = None              # what it still holds of the changes is counted again
                    if self._autotune is not None:
                        self._autotune.met = False      # and autotune's run is told what its table holds
                    if self.copy is not None:
                        self.copy.met = False           # and the tune kept meanwhile is held against it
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
                "source": self.source, "connected": self.connected, "problem": said(self.problem),
                "unit": None, "map": None,
                "tables": [self._listed(k, tune) for k in ordered],
                # (None where data/screens.json, read out of FT Manager, is not on this computer:
                # the page then lists the tables alone)
                "menu": self._view().menu(self._table_state) if compat is not None and screens.data() is not None else None,
                "prefs": dict(self.prefs.values), "page": PAGE,
                "features": features.bundles(compat, tune) if compat is not None else [],
                "features_known": tune is not None,
                "viewing": {"file": os.path.basename(self.opened.path)} if self.opened is not None else None,
                # the ECU's tune kept while the ECU is away, and whether what is on show can be held against the ECU's
                "copy": self._copy_state(),
                "differences": dict(zip(("can", "why"), self._differences_state())),
                "demo": {"plugged": not self.demo.silent} if self.source == "demo" and self.demo is not None else None,
                "edit": self._edit_state(),
                "agent": self.agent_state(),
                "unit_settings": {"known": self.unit_tune is not None, "why": said(self._unit_tune_why)},
                "revision": self._revision,
                "send": dict(zip(("can", "why"), self._send_state()), rehearse=self._reach_state()[0],
                             by_hash=self.status is not None and sending.by_hash(self.status.compat)),
                "sending": said(dict(self.sending)) if self.sending is not None else None,     # made in its own thread
                "ecu_logs": self.logbook.state(),       # a reading out of the ECU's logs: how far, what came of it
                "watching": [channels[i].describe() for i in self._watched() if i in channels],
                "standard": sorted(i for i in catalog.STANDARD_BROADCAST if i in channels),
                "vitals": [by_key[key] for key in catalog.VITALS if key in by_key],
                "autotune": self._autotune_brief(),
                "io": self.bench.brief(),               # whether testing outputs is switched on, and the one being tested
                # the units the ECU's own screen shows its values in, and its fuel: what the page converts values with
                "display": computed.display(self.unit_tune or self.tune or tune),
                "failures": self.failures.brief(),      # how many since fttune started: the page offers a report for them
            }
            if self.status is not None:
                s = self.status
                state["unit"] = {"product": _product(s.product_id), "serial": s.serial,
                                 "firmware": model.version_text(s.version), "map_format": s.compat,
                                 "bootloaders": "%s / %s" % (model.version_text(s.boot_ecu),
                                                             model.version_text(s.boot_ui)),
                                 "map_slots": _slot_count(s)}
            if tune is not None:
                state["map"] = {"name": tune.name, "file": said(tune.path),
                                "product": _product(tune.product_id), "map_format": tune.compat,
                                "firmware": model.version_text(tune.firmware_version)}
            return state

    def report_facts(self):
        """What a report (report.py) says of the ECU, in English: where fttune looks for one, what is wrong, what the
        ECU said of itself (the latest while it is away; its answer to "who are you" in bytes too, but for its serial
        number), and why its settings are not known. With the texts a report leaves out: its serial number, as
        written and as its journal is called."""
        with self._lock:
            answer = getattr(self.unit, "status_answer", None)
            # (an answer as a product fttune does not know is not taken up as the ECU's status: read here all the same)
            status = self.status or (model.StatusInfo.parse(answer) if answer else None) or self._last_status
            facts = {"source": self.source, "connected": self.connected,
                     "problem": english(lambda: said(self.problem)) if self.problem is not None else None,
                     "status_answer": status_answer(answer),
                     "settings": english(lambda: said(self._unit_tune_why)) if self._unit_tune_why is not None else None,
                     "said": None}
            if status is not None:
                facts["said"] = {"product": status.product_id, "name": model.PRODUCT_NAMES.get(status.product_id),
                                 "product_var": status.product_var, "memory_var": status.memory_var,
                                 "firmware": model.version_text(status.version),
                                 "firmware_ecu": model.version_text(status.version_ecu),
                                 "firmware_display": model.version_text(status.version_ui), "map_format": status.compat,
                                 "bootloaders": [model.version_text(status.boot_ecu), model.version_text(status.boot_ui)],
                                 "hardware": [status.hardware_ecu, status.hardware_ui], "language": status.language}
            serial = status.serial if status is not None else ""
            return facts, [serial, "".join(ch for ch in serial if ch.isalnum())]

    def busy(self):
        """Why fttune should not stop now (to be updated): Autotune running, a tune being sent, a log being read out
        of the ECU, a capture being taken; None when nothing of the kind is going on."""
        with self._lock:
            if self._autotune is not None and self._autotune.state == "running":
                return tr("Autotune is running: stop it first.")
            if self.sending is not None and self.sending["stage"] not in OVER:
                return tr("A tune is being sent to the ECU: wait until that is over.")
            if self.logbook.busy():
                return tr("A log is being read out of the ECU: wait until that is over, or cancel it.")
            if self._scoping:
                return tr("A capture is being taken: wait until that is over.")
            if self._writing_differences:
                return tr("Changes are being written to the ECU: wait until that is over.")
            if self.bench.brief()["testing"] is not None:
                return tr("An output is being tested: let go of it first.")
        return None

    def ecu_taken(self):
        """Whether the ECU is busy with something that nothing else is asked of it during: a capture, a tune being
        sent, a log being read out, differences being written."""
        return bool(self._scoping or (self.sending is not None and self.sending["stage"] not in OVER)
                    or self.logbook.busy() or self._writing_differences)

    def _autotune_brief(self):
        run = self._autotune
        if run is None:
            return {"state": "idle", "parameter": None, "changed": 0, "who": None}
        return {"state": run.state, "parameter": run.parameter, "changed": len(run.tuner.restore()), "who": run.who}

    def _listed(self, kind, tune):
        use = self._table_state(kind) if tune is not None else None
        return {"parameter": kind.parameter, "title": kind.title, "section": kind.section, "key": kind.key,
                "main": kind.parameter in catalog.MAIN_TABLES, "bundle": kind.bundle, "feature": kind.bundle_name,
                "group": kind.group_name, "in_use": None if use is None else use["in_use"],
                "why": None if use is None else use["why"]}

    def search(self, query, limit=finding.LIMIT, logs=(), here=()):
        """Everything that has to do with some words, the best first (see finding): pages (the help text
        for them included), tables, settings of the tune, live values, and the log files named in ``logs``.
        {"results": [{"kind", "title", "detail", "go", "off", "score"}], "more": how many more were found than
        told, "off": how many were found among what is not in use, and left out}. What is not in use is found
        only when a person chose that in the preferences. ``here``: the kinds of thing shown where it is asked
        from, which come first."""
        with self._lock:
            index, off_too = self._findable(), bool(self.prefs.get("show_off"))
        shelf = self.shelf
        return index.rank(query, limit, off_too, more=[
            finding.Thing("log", shelf.title(name) if shelf is not None else name, tr("log file"), "#logs/" + urllib.parse.quote(name),
                          keys=[name]) for name in logs],
            here=here)

    def _findable(self):
        """What the search looks through (a finding.Index), made again when what is on show changes; one for each
        language it is said in, as the View it is made from."""
        compat = self._shown_compat()
        view = self._view() if compat is not None else None
        key = (self._seen[i18n.lang()][0] if view is not None else None, self.compat)
        kept = self._found.get(i18n.lang())
        if kept is not None and kept[0] == key:
            return kept[1]
        things = []
        if view is not None:
            kinds = catalog.tables(compat)
            items = view.found["items"] if view.found is not None else {}

            def table(name, number, detail, go, off, place, entry=None, page=None):
                kind = kinds[number]
                return finding.Thing("table", name, detail, go, off, keys=[entry, kind.key, kind.path, str(number)],
                                     place=list(place) + [kind.title, kind.bundle_name, kind.group_name],
                                     has=[kind.row_name, kind.column_name, kind.value_name], page=page)

            def walk(entries, heading, above=None, off_above=False):
                for entry in entries:
                    off = entry["off"] or off_above
                    where = heading if above is None else "%s \u203a %s" % (heading, above)
                    if entry.get("table") is not None:
                        things.append(table(entry["name"], entry["table"], where + (tr(", off") if off else ""), "#tables/%d" % entry["table"],
                                            off, (heading, above), entry=entry["id"]))
                    elif entry.get("page"):
                        page_of(entry, heading, above, where, off)
                    walk(entry.get("items", []), heading, entry["name"], off)

            def page_of(entry, heading, above, where, off):
                # a page is found by everything on it: the names of what it puts together, its tables, its
                # settings and the help for it. Of a page of ours that is in use, what of it is off is
                # found only when what is off is found too.
                go = "#page/" + entry["id"]
                page = view.page(entry["id"], self._table_state)
                parts = (page.get("parts") or [page]) if page else []
                together = bool(page and page.get("parts"))
                used = [part for part in parts if off or not together or not part["off"]]
                unused = [part for part in parts if part not in used]

                def found_by(of, tables):
                    return {finding.PART: [part["name"] for part in of if part["name"] != entry["name"]],
                            finding.KEY: [part["id"] for part in of if not part["id"].startswith(screens.OURS)],
                            finding.HAS: [table["name"] for table in tables] +
                                         [label for part in of for label in _labels_of(part["blocks"])],
                            finding.TEXT: [catalog.help_text(items.get(part["id"])) for part in of] +
                                          [note for part in of for note in _notes_of(part["blocks"])]}
                tables = entry.get("tables", [])
                mine = found_by(used, [table for table in tables if off or not table["off"]])
                spare = found_by(unused, [table for table in tables if table["off"] and not off])
                things.append(finding.Thing(
                    "page", entry["name"], where + (tr(", off") if off else ""), go, off,
                    parts=mine[finding.PART], keys=[entry["id"]] + mine[finding.KEY] if not entry["id"].startswith(screens.OURS)
                    else mine[finding.KEY], place=[heading, above], has=mine[finding.HAS], text=mine[finding.TEXT],
                    aside={field: texts for field, texts in spare.items() if texts}))
                for listed in tables:
                    things.append(table(listed["name"], listed["table"],
                                        "%s \u203a %s%s" % (where, entry["name"], tr(", off") if listed["off"] else ""),
                                        "#tables/%d" % listed["table"] if listed["off"] else "%s/%d" % (go, listed["table"]),
                                        off or listed["off"], (entry["name"], heading, above), page=go))
                for part in parts:
                    part_off = off or part["off"]
                    for row, block in _rows_of(part["blocks"]):
                        options = row.get("options", [])
                        chosen = next((option["label"] for option in options if option["value"] == row["value"]),
                                      {"true": tr("on"), "false": tr("off")}.get(row["value"], row["value"]))
                        things.append(finding.Thing(
                            "setting", " \u203a ".join(text for text in (block, row["label"]) if text),
                            "%s%s \u00b7 %s%s" % (chosen, " " + row["unit"] if row.get("unit") else "", part["name"],
                                                    tr(", off") if part_off else ""),
                            go, part_off, hidden=row.get("disabled"), keys=[row["path"]],
                            place=[part["name"], entry["name"], heading, above, chosen if options else None, row.get("unit")],
                            text=[row.get("hint")], page=go))

            for heading in view.menu(self._table_state):
                walk(heading["items"], heading["name"])
            if view.found is None:                      # nothing was read out of FT Manager here: the tables by their names
                for kind in kinds.values():
                    things.append(finding.Thing("table", kind.title, kind.group_name, "#tables/%d" % kind.parameter,
                                                keys=[kind.key, kind.path, str(kind.parameter)],
                                                place=[kind.bundle_name, kind.group_name],
                                                has=[kind.row_name, kind.column_name, kind.value_name]))
        for channel in catalog.channels(self.compat if self.compat is not None else catalog.NEWEST).values():
            things.append(finding.Thing("channel", channel.label,
                                        tr("live value") + (", " + channel.unit if channel.unit else "") + (tr(", extra") if channel.hidden else ""),
                                        "#live/%d" % channel.id, keys=[channel.key, str(channel.id)],
                                        names=[name for name in channel.names if name != channel.label],
                                        place=[channel.unit] + (["extra", tr("extra")] if channel.hidden else []),
                                        worth=-25 if channel.hidden else 0))
        self._found[i18n.lang()] = (key, finding.Index(things))
        return self._found[i18n.lang()][1]

    def page(self, entry):
        """One entry of the list as a page: its blocks of settings with their values, and its tables (see
        screens.View.page), with the help for it. None if it has no page."""
        with self._lock:
            if self._shown_compat() is None:
                return None
            view = self._view()
            page = view.page(entry, self._table_state)
            if page is None:
                return None
            for part in page.get("parts") or [page]:
                part["help"] = catalog.help_text(view.found["items"].get(part["id"])) if view.found["items"].get(part["id"]) else None
            return page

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
                    "help": catalog.help_text(item),
                    "tables": [self._listed(k, tune) for k in kinds]}

    def _tables_read(self, unit, slot, answers, cache):
        """Remember the tables that reading the ECU's settings read (``answers``: {parameter: what read_kept gave}), as
        if table() had read each: so that opening one does not ask the ECU for it again. Only tables not remembered
        yet, and only where nothing remembered was dropped while the settings were read (``cache``: the dict of
        remembered tables as it was when the reading began)."""
        with self._lock:
            compat = self.compat
            if self.unit is not unit or self._tables is not cache or compat is None:
                return
            wanted = [(parameter, kind) for parameter, kind in catalog.tables(compat).items()
                      if parameter in answers and (slot, parameter) not in self._tables]
        found = {}
        for parameter, kind in wanted:
            answer = answers[parameter]
            if answer is None or answer[1]:     # no such table; kept under a password (Protected): as table() has them
                found[parameter] = None
                continue
            try:
                described = tables_module.decode(kind, answer[0]).describe()
            except Exception:                   # table() would not keep it either: it is read when it is opened
                continue
            described["slot"], described["read_at"] = slot, time.time()
            found[parameter] = described
        with self._lock:
            if self.unit is not unit or self._tables is not cache:
                return
            for parameter, described in found.items():
                self._tables.setdefault((slot, parameter), described)

    def table(self, parameter, slot=None, fresh=False):
        """One table as plain data, or None if this ECU or file has no such table.

        A table read from an ECU is kept, so asking again costs nothing; ``fresh`` reads it again
        (the map can be changed on the ECU's own screen).
        """
        with self._lock:
            compat = self._shown_compat()
            if compat is None:
                return None
            kind = catalog.tables(compat).get(parameter)
            if kind is None:
                return None
            if self.unit is None or self._file_shown() is not None:
                tune = self._shown_tune()
                table = tune.table(parameter) if tune else None
                return table.describe() if table is not None else None
            return self._unit_table(kind, slot, fresh)

    def table_like(self, tune, parameter):
        """That table of the tune on show, as table() gives it, if the tune on show is of the map format of ``tune``
        (a log's own: logtune.place tells from the table's rows and columns whether it is the same table still); else
        None, as where it cannot be read now."""
        with self._lock:
            if self._shown_compat() != tune.compat:
                return None
        try:
            return self.table(int(parameter))
        except IOError:
            return None

    def _unit_table(self, kind, slot=None, fresh=False):
        """One table of the tune the ECU itself holds, whatever is on show, as table() gives it: read from the ECU, or
        as remembered. None if the ECU has none. IOError where it cannot be read."""
        with self._lock:
            parameter = kind.parameter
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
            kept = self._tables[(slot, parameter)]
            # kept as it was read; what the table and its axes are called is said in the language of this request
            return None if kept is None else dict(kept, title=kind.title, section=kind.section, row_name=kind.row_name,
                                                   column_name=kind.column_name, value_name=kind.value_name)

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
