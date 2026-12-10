"""The logs an ECU keeps in its own memory (its datalogger): listing them, reading one out, and making a log file of it.

fttune asks the ECU for the bytes itself, the way FT Manager's Device.ReadMemory asks (unit.Unit.read_memory), and
lists the logs the way Device.ReadDataloggerDir does: the first ten pages of that memory are a list of page numbers,
and a listed page counts when a log starts there (0xAAAA), when it is the erased page after the last log (0xFFFF
after a log; the first entry is taken as if a log came before it), or when it is the last entry and the end of the
memory. Log N runs from the Nth page that counts to the next one, and is called "Log N", as FT Manager calls it.

What a log's bytes mean, and how FT Manager's log file is written, is logdecode.py's: it makes the file the way FT
Manager's log dialog does, with the tune of the map slot the log names (read from the ECU as for the ECU's settings,
sending.read_tune). Map formats before 134 lay a log out another way; logdecode refuses those, and says so. A log
holds no clock time; the file's time is when it was read out.

Reading the tune of the slot takes long (some 400 requests). Where the session holds that slot's tune already (the
ECU's settings, read when it connected), the log file is made with it at once, so that it can be looked at, and made
again with the tune read fresh, which takes its place. That first file is only a convenience: where it cannot be
made, the log is read out without it.

Nothing here writes to the ECU: its log memory is never erased, and a recording is never started or stopped.

What is said here is kept for later (i18n.later): a fetch runs in a thread of its own and is told on the page later.
"""
import glob
import hashlib
import os
import threading
import time

from . import edit, logdecode, logfile, mapfile, sending
from .i18n import english, later, reason, said, tr
from .unit import Refused, Stopped

MEMORY = 5                              # Device.MemoryType.DataloggerFlash
PAGE, DIRECTORY = 256, 2560             # bytes in a page; the list of logs is the first ten pages
HEADER_PAGES = DIRECTORY // PAGE
LOG_MARK, END = 0xAAAA, 0xFFFF          # where a log starts; an erased page, and the end of the list
SOFTWARE = "fttune"                     # what a log file read out here says made it, where FT Manager writes its version
OVER = ("done", "failed", "stopped")
SENDING_OVER = ("done", "failed")      # the stages in which a sending of a tune no longer runs (session.OVER)


class LogError(Exception):
    """A log could not be listed, read out or made into a file; what it says is why."""


def memory_pages(status):
    """Pages in the ECU's log memory, its list included (StatusInfo.GetDataloggerMemoryPageSize(true))."""
    if status.memory_var == 1:
        return 64512 if status.product_id == 450 else 65534
    return 32768


def share(size, status):
    """How much of the log memory a log takes, in per cent, as FT Manager writes it: of the memory without its list
    (StatusInfo.GetDataloggerMemorySize()), two decimals at most."""
    whole = ((65534 if status.memory_var == 1 else 32768) - HEADER_PAGES) * PAGE
    return round(min(100.0, max(0.0, size * 100.0 / whole)), 2)


def directory(read, status):
    """The logs in the ECU's log memory: ([(number, start, end)], how many entries made no log). ``read(address,
    size)`` gives bytes of that memory. A log that would end before it starts is left out (FT Manager would take
    its size to be some four billion bytes)."""
    data = read(0, DIRECTORY)
    entries = []
    for at in range(0, len(data) - 1, 2):
        page = int.from_bytes(data[at:at + 2], "big")
        if page == END:
            break
        entries.append(page)
    # FT Manager starts as if a log came before the first entry: an erased first page counts too
    kept, before, last = [], LOG_MARK, memory_pages(status)
    for index, page in enumerate(entries):
        if page == last and index + 1 == len(entries):
            kept.append(page)
            continue
        word = int.from_bytes(read(page * PAGE, 2), "big")
        if word == LOG_MARK or (word == END and before == LOG_MARK):
            kept.append(page)
        before = word
    logs, unusable = [], 0
    for number in range(1, len(kept)):
        start, end = kept[number - 1] * PAGE, kept[number] * PAGE
        if end <= start:
            unusable += 1
            continue
        logs.append((number, start, end))
    return logs, unusable


def mark_of(first_page, size):
    """A short mark of a log's content (its first page and its size), so that a log read out once is known again."""
    return hashlib.sha1(bytes(first_page) + b":%d" % size).hexdigest()[:10]


def slot_of(raw):
    """The map slot a log was recorded on, counted from 0: its third word (as FT Manager reads it, and logdecode)."""
    return int.from_bytes(raw[4:6], "big", signed=True) if len(raw) >= 6 else -1


def decode(raw, compat, tune, name, start, end):
    """A log file (.ftml, as bytes) made of a log's bytes, and what was found in it ({"slot", "channels", ...}; see
    logdecode.log_file). ``tune``: the mapfile.MapFile of the slot it was recorded on. LogError with the reason when
    it is not a log fttune reads."""
    try:
        return logdecode.log_file(raw, compat, tune, name, start, end, software=SOFTWARE)
    except ValueError as exc:
        raise LogError(later(lambda detail=reason(exc): tr("fttune cannot make a log file of it: %s")
                             % said(detail).rstrip(".")))
    except Exception as exc:            # a failing of the decoder's own: the reading out keeps what the ECU gave
        raise LogError(later(lambda detail="%s: %s" % (type(exc).__name__, exc): tr("making a log file of it failed in "
                                                                                    "fttune's own code: %s") % detail))


class Logbook:
    """The log memory of the ECU a session has: what it lists, and the reading out of logs, one at a time, in a
    thread of its own with how far it is. A real ECU's logs go to files in ``folder``, named after its serial number;
    a simulated ECU's are put on the session's shelf of logs, in memory only."""

    def __init__(self, session, folder):
        self.session, self.folder = session, folder
        self.fetching = None            # the latest reading out: how far it is, then what came of it
        self._stop = threading.Event()
        self._shelved = {}              # a simulated ECU's logs read out in this run: mark -> name on the shelf

    # ---- what there is --------------------------------------------------------------------------------------

    def busy(self):
        return self.fetching is not None and self.fetching["stage"] not in OVER

    def state(self):
        return said(dict(self.fetching)) if self.fetching is not None else None

    def _ecu(self):
        """(the unit, its status) to read from. LogError, with the reason, when there is none or it is busy."""
        session = self.session
        with session._lock:
            unit, status = session.unit, session.status
            if unit is None or status is None:
                raise LogError(tr("No ECU is connected."))
            if session._scoping or (session.sending is not None and session.sending["stage"] not in SENDING_OVER):
                raise LogError(tr("The ECU is busy with a capture or with a tune being sent: try again when that is over."))
        return unit, status

    def _unit_name(self):
        return self.session._unit_name()

    def _file_for(self, mark):
        """Where a log with this mark was put when it was read out before, if it still is, under whatever name a
        person gave it since (logfile: the mark is at the end of its file's name): a file of the ECU-logs folder for a
        real ECU, a log on the shelf for a simulated one."""
        if self.session.source != "usb":
            name = self._shelved.get(mark)
            shelf = self.session.shelf
            return name if name is not None and shelf is not None and shelf.has(name) else None
        folder = glob.escape(self.folder)
        found = (sorted(glob.glob(os.path.join(folder, "*" + glob.escape(" [%s].ftml" % mark)))) or
                 sorted(glob.glob(os.path.join(folder, "%s-log*-%s.ftml" % (glob.escape(self._unit_name()), mark)))))
        return os.path.basename(found[-1]) if found else None

    def renamed(self, old, new):
        """A log on the shelf was renamed (logfile.Shelf.rename): a simulated ECU's log read out under the old name is
        known by the new one."""
        for mark, name in list(self._shelved.items()):
            if name == old:
                self._shelved[mark] = new

    def listing(self):
        """The logs in the ECU's memory: {"logs": [{"log", "name", "bytes", "share" (per cent of the memory), "slot"
        (the map slot it was recorded on, from 1), "mark", "file" (where it was put when read out before, or
        None)}], "unusable": entries of its list that made no log, "memory": bytes the log memory holds}. The
        ECU is read for it (some kilobytes), at any time. LogError, with the reason, when it cannot be read."""
        unit, status = self._ecu()
        read = lambda address, size: unit.read_memory(MEMORY, address, size)
        try:
            found, unusable = directory(read, status)
            logs = []
            for number, start, end in found:
                first = read(start, min(PAGE, end - start))
                mark = mark_of(first, end - start)
                slot = slot_of(first)
                logs.append({"log": number, "name": "Log %d" % number, "bytes": end - start, "share": share(end - start, status),
                             "slot": slot + 1 if slot >= 0 else None, "mark": mark, "file": self._file_for(mark)})
        except (IOError, Stopped) as exc:
            raise LogError(later(lambda detail=reason(exc): tr("The ECU's list of logs could not be read: %s.")
                                 % said(detail).rstrip(".")))
        return {"logs": logs, "unusable": unusable, "memory": (memory_pages(status) - HEADER_PAGES) * PAGE}

    # ---- reading logs out -------------------------------------------------------------------------------------

    def fetch(self, numbers=None, who="page"):
        """Start reading out these logs (their numbers; the newest when none are named), one after another. Returns at
        once with the first state of it; state() says how it goes. LogError, with the reason, where it may not."""
        session = self.session
        unit, status = self._ecu()
        with session._lock:
            if self.busy():
                raise LogError(tr("Logs are being read out of the ECU already."))
            try:
                logdecode._channel_defaults()   # (data/log_channels.json, from FT Manager): better said now than
            except ValueError as exc:           # after the log has been read out
                raise LogError(later(lambda detail=reason(exc): tr("A log cannot be made into a file here: %s.")
                                     % said(detail).rstrip(".")))
            unknown = sending.missing_layout(status.compat)
            if unknown is not None:             # the tune of the slot is read from the ECU to make the file with
                raise LogError(later(lambda: tr("A log is made into a file with the tune of the map slot it was recorded "
                                                "on, read from the ECU, and that cannot be read here: %s.")
                                     % said(unknown).rstrip(".")))
            try:
                session._engine_must_be_stopped(unit, tr("A log is read out of the ECU with the engine stopped: that takes "
                                                         "thousands of requests, and while the engine runs the ECU may "
                                                         "still be writing its newest log."))
            except ValueError as exc:
                raise LogError(str(exc))
            try:
                wanted = None if not numbers else sorted({int(number) for number in numbers})
            except (TypeError, ValueError):
                raise LogError(tr("Logs are named by their numbers."))
            self._stop = threading.Event()
            # "file": the newest log file made; "early": it holds the tune read when the ECU connected and is being made
            # again with the tune read fresh; "tune": which of the two the file holds ("connected" or "fresh");
            # "stopping": it was told to stop, and does after what it is at (a piece of the log, or the whole tune)
            self.fetching = {"logs": wanted or [], "log": None, "name": None, "stage": "listing", "done": 0, "total": 0,
                             "problem": None, "files": [], "file": None, "early": False, "tune": None, "stopping": False,
                             "who": who, "simulated": session.source != "usb"}
            first = self.state()
        threading.Thread(target=self._run, args=(unit, status, unit.status_payload, wanted, who, self._stop),
                         name="fttune-logs", daemon=True).start()
        return first

    def stop(self):
        """Stop the reading out after the piece it is at; what was read of the log it is at is thrown away. The tune of
        the slot is read in one go: stopped during that, it ends when the tune is read."""
        self._stop.set()
        with self.session._lock:
            if self.busy():
                self.fetching["stopping"] = True
        return self.state()

    def close(self):
        """The session lets go of its ECU: a reading out stops, and what is known of it goes."""
        self._stop.set()
        self.fetching = None
        self._shelved = {}

    def _tell(self, stop, **changes):
        with self.session._lock:
            if self.fetching is not None and self._stop is stop:
                self.fetching.update(changes)

    def _run(self, unit, status, status_payload, wanted, who, stop):
        session = self.session

        def stopper():
            if stop.is_set():
                return later(lambda: tr("it was stopped"))
            with session._lock:
                if session.unit is not unit:
                    return later(lambda: tr("the ECU went away"))
                if session.status is None:
                    return later(lambda: tr("the ECU stopped answering (ignition off, or the cable?)"))
            return None

        read = lambda address, size: unit.read_memory(MEMORY, address, size, stop=stopper)
        compat, tunes, done, current = status.compat, {}, 0, None
        try:
            found = {number: (start, end) for number, start, end in directory(read, status)[0]}
            if not found:
                raise LogError(later(lambda: tr("The ECU holds no logs.")))
            numbers = wanted or [max(found)]
            missing = [number for number in numbers if number not in found]
            if missing:
                raise LogError(later(lambda told=(", ".join(map(str, missing)), len(found)):
                                     tr("The ECU has no log %s (it holds %d).") % told))
            total = sum(found[number][1] - found[number][0] for number in numbers)
            self._tell(stop, logs=numbers, total=total)
            for number in numbers:
                start, end = found[number]
                current = {"log": number, "bytes": end - start, "began": time.monotonic()}
                self._tell(stop, log=number, name="Log %d" % number, stage="reading the log", done=done)
                raw = unit.read_memory(MEMORY, start, end - start, stop=stopper,
                                       progress=lambda so_far, size, before=done: self._tell(stop, done=before + so_far))
                current["raw"] = raw
                slot = slot_of(raw)
                if not 0 <= slot < 5:
                    raise LogError(later(lambda slot=slot: tr("the log names map slot %d, which no ECU has") % (slot + 1)))
                mark, name = mark_of(raw[:PAGE], len(raw)), "Log %d" % number
                early = None
                if slot not in tunes:                   # a file to look at now, with the tune read when the ECU connected
                    try:
                        held = self._held_tune(unit, slot)
                        if held is not None:
                            self._tell(stop, stage="decoding", slot=slot + 1)
                            early = self._made(raw, compat, held, name, start, end, slot)
                    except Exception:                   # it is only there to be looked at sooner: whatever went wrong
                        early = None                    # with it, the log is read out as it is without one
                if stopper():                           # stopped before there was anything to look at: nothing is kept
                    raise Stopped(stopper())
                if early is not None:
                    current["early"] = self._keep(number, mark, early)
                    self._tell(stop, stage="reading the tune", file=current["early"], early=True, tune="connected")
                else:
                    self._tell(stop, stage="reading the tune", slot=slot + 1)
                if slot not in tunes:
                    tunes[slot] = self._tune(unit, status_payload, slot)
                    if stopper():
                        raise Stopped(stopper())
                self._tell(stop, stage="decoding")
                data = self._made(raw, compat, tunes[slot], name, start, end, slot)
                if stopper():
                    raise Stopped(stopper())
                file = self._keep(number, mark, data)   # in the early one's place, if there was one
                self._journal(who, number, current, "read out to %s" % file)
                done += end - start
                with session._lock:
                    if self.fetching is not None and self._stop is stop:
                        self.fetching["files"] = self.fetching["files"] + [file]
                        self.fetching.update(file=file, done=done, early=False, tune="fresh")
                current = None
            outcome, problem = "done", None
        except Stopped as exc:
            outcome = "stopped" if stop.is_set() else "failed"
            problem = None if stop.is_set() else later(lambda detail=reason(exc): tr("Reading the log stopped: %s.")
                                                       % said(detail).rstrip("."))
        except (LogError, sending.SendError, IOError, Refused) as exc:
            outcome, problem = "failed", later(lambda detail=reason(exc): said(detail).rstrip(".") + ".")
            if current is not None and current.get("raw") is not None and isinstance(exc, LogError) \
                    and not current.get("early"):
                kept = self._keep_raw(current["log"], current["raw"])      # never seen from a real ECU before: worth keeping
                if kept:
                    problem = later(lambda detail=reason(exc), kept=kept: tr("%s. What the ECU gave is kept in %s.")
                                    % (said(detail).rstrip("."), kept))
        except Exception as exc:                # anything else: it ends all the same, or it would stay "busy" for good
            outcome, problem = "failed", "%s: %s" % (type(exc).__name__, exc)
        if current is not None and current.get("early"):
            # the file made early stays, and says which tune it holds
            early, why = current["early"], problem
            problem = later(lambda why=why, early=early: tr("%s holds the tune as the ECU's settings were read when it "
                                                            "connected; reading it again %s") % (
                early, (tr("failed: %s") % said(why).rstrip(".") + ".") if why else tr("was stopped.")))
            with session._lock:
                if self.fetching is not None and self._stop is stop:
                    self.fetching["files"] = self.fetching["files"] + [early]
                    self.fetching.update(file=early, early=False, tune="connected")
        if current is not None:
            self._journal(who, current["log"], current, english(lambda: said(problem)) if problem else outcome)
        with session._lock:
            if self.fetching is not None and self._stop is stop:
                self.fetching.update(stage=outcome, problem=problem)
            session._revision += 1
        if outcome == "failed" and getattr(session, "failures", None) is not None:
            session.failures.note("ECU logs", problem)

    def _held_tune(self, unit, slot):
        """The tune of this map slot as the session holds it already (the ECU's settings, read after it connected), a
        mapfile.MapFile, or None. The session puts a new one in its place when it changes; it never changes this one."""
        session = self.session
        with session._lock:
            if session.unit is unit and session.unit_tune is not None and session._unit_tune_of == (unit, slot):
                return session.unit_tune
        return None

    @staticmethod
    def _made(raw, compat, tune, name, start, end, slot):
        """The log file of a log made with this tune; LogError where the log, decoded, names another slot than the one
        whose tune it is made with."""
        data, told = decode(raw, compat, tune, name, start, end)
        if told.get("slot") != slot:
            raise LogError(later(lambda slots=(told.get("slot", -1) + 1, slot + 1):
                                 tr("the log says it was recorded on map slot %d, not %d") % slots))
        return data

    def _tune(self, unit, status_payload, slot):
        """The tune of one map slot of the ECU, read from it (sending.read_tune), as a mapfile.MapFile. Its name is read
        through the slot in use, as FT Manager reads a slot's name (through the log's own slot where the ECU has not
        said which is in use)."""
        session = self.session
        simulated = session.demo
        if session.source == "demo" and simulated is not None and not simulated.whole:
            simulated.load(sending.buffers_of([edit.saved(session.tune)])[0])      # so that it has settings to read
        in_use = unit.live.snapshot()[3]
        try:
            return mapfile.MapFile(later(lambda: tr("the ECU's tune")),
                                   data=sending.read_tune(unit, status_payload, slot, active_slot=in_use))
        except (sending.SendError, ValueError) as exc:
            raise LogError(later(lambda detail=reason(exc), slot=slot + 1: tr("the tune of map slot %d, which the log was "
                                                                              "recorded on, could not be read: %s")
                                 % (slot, said(detail).rstrip("."))))

    def _keep(self, number, mark, data):
        """Put a log file read out of the ECU where it is listed: a file for a real ECU, the shelf for a simulated one.
        A log that has one already (read out before, or the file made early of this one) is put in its place, under
        the name it has. Returns its file name."""
        session = self.session
        if session.source != "usb":
            name = self._file_for(mark) or "Simulated ECU, log %d.ftml" % number
            session.shelf.add(name, data, ecu=True)
            self._shelved[mark] = name
            return name
        name = self._file_for(mark) or "%s [%s].ftml" % (logfile.ecu_title(number), mark)
        os.makedirs(self.folder, exist_ok=True)
        with open(os.path.join(self.folder, name + ".part"), "wb") as fh:
            fh.write(data)
        os.replace(os.path.join(self.folder, name + ".part"), os.path.join(self.folder, name))
        return name

    def _keep_raw(self, number, raw):
        """Keep the bytes of a real ECU's log that could not be made into a file; returns where, or None."""
        if self.session.source != "usb":
            return None
        try:
            os.makedirs(self.folder, exist_ok=True)
            path = os.path.join(self.folder, "%s-log%d-%s.bin" % (self._unit_name(), number, mark_of(raw[:PAGE], len(raw))))
            with open(path, "wb") as fh:
                fh.write(raw)
            return path
        except OSError:
            return None

    def _journal(self, who, number, current, outcome):
        """One line in a real ECU's journal for each log read out: which, how many bytes, how long, how it ended."""
        self.session._journal_entry({"what": "log", "log": number, "bytes": current["bytes"],
                                     "seconds": round(time.monotonic() - current["began"], 1), "outcome": str(outcome),
                                     "who": who, "slot": None})
