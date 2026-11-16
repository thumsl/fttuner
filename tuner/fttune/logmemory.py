"""The logs an ECU keeps in its own memory (its datalogger): listing them, reading one out, and having FuelTech's own
code make a log file of it.

fttune asks the ECU for the bytes itself, the way FT Manager's Device.ReadMemory asks (unit.Unit.read_memory), and
lists the logs the way Device.ReadDataloggerDir does: the first ten pages of that memory are a list of page numbers,
and a listed page counts when a log starts there (0xAAAA), when it is the erased page after the last log (0xFFFF
after a log; the first entry is taken as if a log came before it), or when it is the last entry and the end of the
memory. Log N runs from the Nth page that counts to the next one, and is called "Log N", as FT Manager calls it.

What a log's bytes mean is not worked out here. FuelTech's own converter for the ECU's map format reads them, with
the tune of the map slot the log names (read from the ECU by FuelTech's own Device.ReadAdjust, as for the ECU's
settings), and FuelTech's own DataloggerFile.Save writes the log file: a harness operation (log_from_memory) does
what FT Manager's log dialog does. A log holds no clock time; the file's time is when it was read out.

Reading the tune of the slot takes long (some 400 requests, and FuelTech's code to start). Where the session holds that
slot's tune already (the ECU's settings, read when it connected), the log file is made with it at once, so that it can
be looked at, and made again with the tune read fresh, which takes its place. That first file is only a convenience:
where it cannot be made, the log is read out without it.

Nothing here writes to the ECU: its log memory is never erased, and a recording is never started or stopped.

What is said here is kept for later (i18n.later): a fetch runs in a thread of its own and is told on the page later.
"""
import glob
import hashlib
import os
import tempfile
import threading
import time

from . import edit, logfile, sending
from .i18n import english, later, reason, said, tr
from .unit import Refused, Stopped

MEMORY = 5                              # Device.MemoryType.DataloggerFlash
PAGE, DIRECTORY = 256, 2560             # bytes in a page; the list of logs is the first ten pages
HEADER_PAGES = DIRECTORY // PAGE
LOG_MARK, END = 0xAAAA, 0xFFFF          # where a log starts; an erased page, and the end of the list
SOFTWARE = "fttune"                     # what a log file read out here says made it, where FT Manager writes its version
TEXTS = os.path.join(sending.ROOT, "installer-payload", "en", "FTManager.resources.dll")     # FT Manager's English texts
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
    """The map slot a log was recorded on, counted from 0: its third word (what every converter of FuelTech's takes)."""
    return int.from_bytes(raw[4:6], "big", signed=True) if len(raw) >= 6 else -1


def decode(raw, compat, tune, name, start, end):
    """A log file (.ftml, as bytes) made of a log's bytes by FuelTech's own code, and what that code said of it
    ({"slot", "channels", ...}). ``tune``: the bytes of the tune file of the slot it was recorded on. LogError with
    FuelTech's own words when its code does not take it."""
    tools = sending.harness()
    if tools is None:
        raise LogError(later(lambda: tr("FuelTech's own code cannot be run on this computer (it needs dotnet and the built "
                                        "harness), and it is what makes a log file of what the ECU holds")))
    with tempfile.TemporaryDirectory(prefix="fttune-log-") as folder:
        paths = {name_: os.path.join(folder, name_) for name_ in ("log.bin", "tune.ftm", "log.ftml")}
        with open(paths["log.bin"], "wb") as fh:
            fh.write(raw)
        with open(paths["tune.ftm"], "wb") as fh:
            fh.write(tune)
        call = {"op": "log_from_memory", "path": paths["log.bin"], "compat": int(compat), "tune": paths["tune.ftm"],
                "name": name, "start": int(start), "end": int(end), "save_to": paths["log.ftml"], "software": SOFTWARE,
                "texts": TEXTS}
        try:
            answer = tools.run([call])[0]
        except (RuntimeError, OSError, ValueError) as exc:
            raise LogError(later(lambda told=str(exc)[-300:]: tr("FuelTech's own code could not be run: %s") % told))
        told = answer.get("exception")
        if told and "unknown op" in told:
            raise LogError(later(lambda: tr("the harness that runs FuelTech's code is older than fttune: build it again (cd "
                                            "flasher/tools/oracle/Oracle && dotnet build -c Release -o ../build-tuner)")))
        result = answer.get("result") or {}
        if told or not result.get("saved"):
            told = told or result.get("save_error") or tr("no reason given")
            raise LogError(later(lambda told=told[:300]: tr("FuelTech's own code did not make a log file of it: %s") % told))
        with open(paths["log.ftml"], "rb") as fh:
            return fh.read(), result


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
        """Where a log with this mark was put when it was read out before, if it still is: a file of the ECU-logs
        folder for a real ECU, a log on the shelf for a simulated one."""
        if self.session.source != "usb":
            name = self._shelved.get(mark)
            shelf = self.session.shelf
            return name if name is not None and shelf is not None and shelf.has(name) else None
        found = sorted(glob.glob(os.path.join(glob.escape(self.folder), "%s-log*-%s.ftml" % (glob.escape(self._unit_name()), mark))))
        return os.path.basename(found[-1]) if found else None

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
            if sending.harness() is None:
                raise LogError(tr("FuelTech's own code cannot be run on this computer (it needs dotnet and the built harness), "
                                  "and it is what makes a log file of what the ECU holds. The ECU's list of logs can be "
                                  "read; a log cannot."))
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
        """Stop the reading out after the piece it is at; what was read of the log it is at is thrown away. The tune is
        read by FuelTech's code in one go: stopped during that, it ends when the tune is read."""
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

    def _held_tune(self, unit, slot):
        """The bytes of the tune file of this map slot as the session holds it already (the ECU's settings, read by
        FuelTech's code after it connected), or None."""
        session = self.session
        with session._lock:
            if session.unit is unit and session.unit_tune is not None and session._unit_tune_of == (unit, slot):
                tune = session.unit_tune
            else:
                return None
        return edit.saved(tune)

    @staticmethod
    def _made(raw, compat, tune, name, start, end, slot):
        """The log file FuelTech's code makes of a log with this tune; LogError where its converter names another slot."""
        data, told = decode(raw, compat, tune, name, start, end)
        if told.get("slot") != slot:                    # FuelTech's converter is the one that knows
            raise LogError(later(lambda slots=(told.get("slot", -1) + 1, slot + 1):
                                 tr("FuelTech's code says the log was recorded on map slot %d, not %d") % slots))
        return data

    def _tune(self, unit, status_payload, slot):
        """The bytes of the tune file of one map slot of the ECU, read by FuelTech's own code (see sending.read_tune)."""
        session = self.session
        simulated = session.demo
        if session.source == "demo" and simulated is not None and not simulated.whole:
            simulated.load(sending.buffers_of([edit.saved(session.tune)])[0])      # so that it has settings to read
        try:
            return sending.read_tune(unit, status_payload, slot)
        except sending.SendError as exc:
            raise LogError(later(lambda detail=reason(exc), slot=slot + 1: tr("the tune of map slot %d, which the log was "
                                                                              "recorded on, could not be read: %s")
                                 % (slot, said(detail).rstrip("."))))

    def _keep(self, number, mark, data):
        """Put a log file read out of the ECU where it is listed: a file for a real ECU, the shelf for a simulated one.
        Returns its file name."""
        session = self.session
        if session.source != "usb":
            name = "Simulated ECU, log %d.ftml" % number
            session.shelf.add(name, data, ecu=True)
            self._shelved[mark] = name
            return name
        name = "%s-log%d-%s.ftml" % (self._unit_name(), number, mark)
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
