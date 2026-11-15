"""Sending a tune to an ECU.

What is sent is not worked out here. FT Manager's own code (Device.WriteAdjust, run through the
harness in ../flasher/tools/oracle) writes the tune to a stand-in for the ECU: something that says
about itself what the ECU says, acknowledges everything and keeps every request. Those requests,
in that order, are the plan. So the conversion of a tune into bytes, the fix-ups FT Manager makes
before a write, and the order of the parameters are FuelTech's, not ours.

Carrying a plan out adds what FT Manager does not do: what the slot held is read first and kept,
and afterwards every parameter is read back and compared with what was sent.

A plan can also be rehearsed: everything carrying it out would read is read, the map in use is
compared with what the tune would send, and nothing is written.

A plan only ever writes to one map slot, never the one in use (plus that slot's name, which the
unit keeps with the slot in use). Whether a real ECU may be written to at all is decided by the
session, not here. Nothing here has ever been tried on a real ECU.

What is said here is kept for later (i18n.later): it is made in a thread of the session's own, and told
on the page afterwards in the page's language.
"""
import collections
import importlib.util
import os
import tempfile
import threading
import time

from . import demo, mapfile
from . import unit as units
from .i18n import later, reason, said, tr
from .link import ACK, END_WRITE, EP_IN, NACK, READ_RAM, SEND_RAM_EEPROM, START_WRITE, STATUS
from ftflash import model, packet                                   # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SETTLE_S = 2.0                          # FT Manager waits this long after a write before it reads anything (an FT550)

Write = collections.namedtuple("Write", "parameter slot data raw")


class SendError(Exception):
    """A tune cannot be sent, and why."""


class Plan:
    """The requests that write one tune into one map slot, in FT Manager's order."""

    def __init__(self, slot, active_slot, start, writes, end, tune_format=None, unit_format=None):
        self.slot, self.active_slot = slot, active_slot
        self.start, self.writes, self.end = start, list(writes), end    # start and end may be None (old firmware)
        self.tune_format, self.unit_format = tune_format, unit_format

    def check(self):
        """ValueError unless this plan keeps to its one slot and leaves the slot in use alone."""
        if self.slot == self.active_slot:
            raise ValueError(later(lambda slot=self.slot + 1: tr("map slot %d is the one in use: a tune is only ever sent to "
                                                                 "another slot") % slot))
        for write in self.writes:
            name_of_the_slot = write.parameter == units.SLOT_NAMES[self.slot] and write.slot == self.active_slot
            if write.slot != self.slot and not name_of_the_slot:
                raise ValueError(later(lambda told=(write.parameter, write.slot + 1, self.slot + 1):
                                       tr("the plan writes parameter %d to map slot %d, not to slot %d") % told))
            if write.parameter == units.ACTIVE_SLOT:
                raise ValueError(later(lambda: tr("the plan would change which map is in use")))


class Outcome:
    """What came of carrying a plan out."""

    def __init__(self, plan):
        self.plan = plan
        self.before = {}                # parameter -> the bytes the slot held (None: it had no such parameter)
        self.written = []               # parameters the unit acknowledged, in order
        self.unknown = []               # parameters the firmware says it does not have (FT Manager skips these too)
        self.confirmed = []             # read back and found the same
        self.differing = []             # read back different: {"parameter", "sent", "read"}
        self.unread = []                # could not be read back
        self.complete = False           # every request acknowledged or skipped, and the write closed
        self.stopped_at = None          # the parameter it stopped at, if it stopped
        self.problem = None

    @property
    def verified(self):
        """Everything that was written was read back and found the same."""
        return self.complete and not self.differing and not self.unread and len(self.confirmed) == len(self.written)


class Rehearsal:
    """What reading alone tells about a plan. Nothing is written to find it out."""

    def __init__(self, plan):
        self.plan = plan
        self.held = {}                  # parameter -> the bytes the slot the tune would go to holds (None: it has none)
        self.unread = []                # parameters of that slot that could not be read
        self.same = []                  # parameters the map in use holds exactly as the tune would have them
        self.differing = []             # that it holds otherwise: {"parameter", "tune", "unit"}
        self.absent = []                # that it does not have (a sending leaves these out, as FT Manager does)
        self.locked = []                # that it keeps under a tuner's password: what came back cannot be compared
        self.unread_in_use = []         # that could not be read
        self.in_both = []               # parameters both slots gave bytes for
        self.alike = []                 # those of them that read the same in both: all of them, and either the two
        #                                 slots hold the same tune or the unit does not keep its slots apart
        self.problem = None             # why it stopped early, if it did


def _tool(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def harness():
    """FuelTech's own code, if it can be run on this computer; else None."""
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools", "fueltech.py")
    server = os.path.join(ROOT, "flasher", "tools", "oracle", "fake_device_server.py")
    if not (os.path.exists(path) and os.path.exists(server)):
        return None
    module = _tool("fttune_fueltech_harness", path)
    return module if module.available() else None


class StandIn:
    """What FuelTech's code writes to while a plan is made: it says what the ECU says about itself,
    acknowledges every write, gives back what it was sent, and remembers every request."""

    def __init__(self, status_payload):
        self.status = bytes(status_payload)
        self.memory, self.packets = {}, []
        self._incoming, self._outgoing = bytearray(), bytearray()
        self._lock = threading.Lock()

    def note(self, text):
        pass

    def write(self, endpoint, data, timeout_ms=1000):
        with self._lock:
            self._incoming += data
            for request in packet.extract(self._incoming):
                self.packets.append(request)
                answer = self._answer(request)
                if answer is not None:
                    self._outgoing += demo._frame(request.command, answer)

    def _answer(self, request):
        slot, payload = (request.flags >> 3) & 0x0F, request.payload
        if request.command == STATUS:
            return self.status
        if request.command == START_WRITE:
            return bytes([ACK])
        if request.command == END_WRITE:
            return None
        if request.command == SEND_RAM_EEPROM and len(payload) >= 4:
            self.memory[(slot, int.from_bytes(payload[:2], "big"))] = bytes(payload[4:])
            return bytes([ACK])
        if request.command == READ_RAM and len(payload) == 2:
            kept = self.memory.get((slot, int.from_bytes(payload, "big")))
            return bytes([NACK, 3]) if kept is None else bytes([ACK]) + payload + kept
        return bytes([NACK, 2])

    def read(self, endpoint, timeout_ms):
        deadline = time.monotonic() + timeout_ms / 1000.0
        while True:
            with self._lock:
                if endpoint == EP_IN and self._outgoing:
                    data, self._outgoing = bytes(self._outgoing), bytearray()
                    return data
            if time.monotonic() >= deadline:
                return b""
            time.sleep(0.002)


def run_fueltech(calls, device):
    """Have FuelTech's own code do ``calls`` (operations of the harness) with ``device`` as its unit (anything
    with the link's write and read); returns its answers. SendError if it cannot be run."""
    tools = harness()
    if tools is None:
        raise SendError(later(lambda: tr("FuelTech's own code cannot be run on this computer (it needs dotnet and the built "
                                         "harness), and without it fttune does not know what to send")))
    server = _tool("fttune_fake_device_server", os.path.join(ROOT, "flasher", "tools", "oracle",
                                                             "fake_device_server.py")).FakeDeviceServer(device)
    try:
        return tools.run(calls, port=server.port)
    finally:
        server.close()


TUNERS_PASSWORD = 183       # the parameter a tuner's password is kept in: never asked of a unit here


class ReadThrough(StandIn):
    """What FuelTech's code asks while it reads a whole tune out of an ECU. Each parameter it asks for is read
    from the ECU by fttune itself, the way it reads a table, and handed on; nothing FuelTech's code sends
    reaches the ECU, and whatever is not a question about a parameter is turned down here."""

    def __init__(self, status_payload, unit):
        super().__init__(status_payload)
        self.unit, self.held, self.locked, self.unread, self.refused = unit, {}, [], [], []

    def _answer(self, request):
        slot, payload = (request.flags >> 3) & 0x0F, request.payload
        if request.command == STATUS:
            return self.status
        if request.command == READ_RAM and len(payload) == 2:
            parameter = int.from_bytes(payload, "big")
            if parameter == TUNERS_PASSWORD:
                return bytes([ACK]) + payload + bytes(16)       # as if none were set
            try:
                kept = self.unit.read_kept(parameter, slot=slot)
            except IOError:
                self.unread.append(parameter)
                return bytes([NACK, 3])
            if kept is None:
                return bytes([NACK, 3])
            if kept[1]:
                self.locked.append(parameter)                   # under a tuner's password: left alone
                return bytes([NACK, 3])
            self.held[(slot, parameter)] = kept[0]
            return bytes([ACK]) + payload + kept[0]
        self.refused.append(request.command)
        return bytes([NACK, 2])


def read_tune(unit, status_payload, slot):
    """The whole tune in one map slot of an ECU, settings and all, as the bytes of a tune file: FT Manager's own
    Device.ReadAdjust makes it from what the ECU holds. SendError if it cannot be had, or if the ECU keeps
    any of it under a tuner's password."""
    stand_in = ReadThrough(status_payload, unit)
    with tempfile.TemporaryDirectory(prefix="fttune-") as folder:
        path = os.path.join(folder, "unit.ftm")
        answer = run_fueltech([{"op": "read_adjust", "slot": slot, "active": slot, "save_to": path}], stand_in)[0]
        result = answer.get("result") or {}
        if stand_in.locked:
            raise SendError(later(lambda: tr("the ECU keeps parts of its tune under a tuner's password, so its settings are "
                                             "not read")))
        if stand_in.unread:
            raise SendError(later(lambda count=len(stand_in.unread): tr("%d parts of the tune could not be read from the ECU")
                                  % count))
        if "exception" in answer or not result.get("ok") or not result.get("saved"):
            told = answer.get("exception") or result.get("save_error") or result.get("error")      # FuelTech's code's own words
            raise SendError(later(lambda told=told: tr("FuelTech's own code could not read the ECU's tune: %s")
                                  % (told or tr("no reason given"))[:300]))
        with open(path, "rb") as fh:
            return fh.read()


def buffers_of(tune_files):
    """For each tune file (its bytes), what FuelTech's own code would hold in an ECU for it: {parameter: bytes}."""
    tools = harness()
    if tools is None:
        raise SendError(later(lambda: tr("FuelTech's own code cannot be run on this computer (it needs dotnet and the built "
                                         "harness)")))
    with tempfile.TemporaryDirectory(prefix="fttune-") as folder:
        calls = []
        for number, data in enumerate(tune_files):
            path = os.path.join(folder, "%d.ftm" % number)
            with open(path, "wb") as fh:
                fh.write(data)
            calls.append({"op": "adjust_buffers_from_file", "path": path, "parameters": "all"})
        answers = tools.run(calls)
    found = []
    for answer in answers:
        if "exception" in answer:
            raise SendError(later(lambda told=answer["exception"][:300]: tr("FuelTech's own code could not read the tune: %s")
                                  % told))
        found.append({int(key): bytes.fromhex(value) for key, value in answer["result"].items() if key != "compat" and value})
    return found


def setting_bytes(before, after):
    """What a change to a tune (the bytes of a tune file before and after) changes in an ECU's memory, by FuelTech's
    own encoding of both: {parameter: ({position: byte before}, {position: byte after})}. SendError if a parameter
    would change its length."""
    old, new = buffers_of([before, after])
    changed = {}
    for parameter in sorted(set(old) | set(new)):
        a, b = old.get(parameter, b""), new.get(parameter, b"")
        if a == b:
            continue
        if len(a) != len(b):
            raise SendError(later(lambda parameter=parameter: tr("the change would alter the size of a part of the tune "
                                                                 "(parameter %d)") % parameter))
        at = [i for i in range(len(a)) if a[i] != b[i]]
        changed[parameter] = ({i: a[i] for i in at}, {i: b[i] for i in at})
    return changed


def run_ft_managers_write(path, slot, device, active_slot):
    """Have FT Manager's own Device.WriteAdjust write the tune file into ``slot`` of ``device``
    (anything with the link's write and read); returns what it reported. SendError if it cannot be run."""
    answer = run_fueltech([{"op": "write_adjust", "path": path, "slot": slot, "active": active_slot}], device)[0]
    if "exception" in answer:
        raise SendError(later(lambda told=answer["exception"][:300]: tr("FuelTech's own code could not prepare the write: %s")
                              % told))
    return answer["result"]


def _raw(request):
    """A recorded request as the bytes it was sent as."""
    body = bytes([request.flags >> 8, request.flags & 0xFF, (request.command >> 8) & 0x7F, request.command & 0xFF,
                  len(request.payload) >> 8, len(request.payload) & 0xFF]) + request.payload
    crc = packet.crc_kermit(body)
    return bytes([packet.SYNC]) + body + bytes([crc & 0xFF, crc >> 8])


def plan_from(requests, slot, active_slot):
    """The plan in a list of recorded requests. SendError if they are not what a tune write looks like."""
    start = end = None
    writes = []
    for request in requests:
        to = (request.flags >> 3) & 0x0F
        if request.command in (STATUS, READ_RAM):
            continue                                    # FT Manager asking; nothing that changes the unit
        if end is not None:
            raise SendError(later(lambda command=request.command: tr("FuelTech's code sent a request after closing the write "
                                                                     "(command %d)") % command))
        if request.command == START_WRITE and start is None and not writes and to == slot:
            start = _raw(request)
        elif request.command == SEND_RAM_EEPROM and len(request.payload) >= 4 and request.payload[2:4] == b"\xff\xff":
            writes.append(Write(int.from_bytes(request.payload[:2], "big"), to, bytes(request.payload[4:]), _raw(request)))
        elif request.command == END_WRITE and to == slot:
            end = _raw(request)
        else:
            raise SendError(later(lambda command=request.command: tr("FuelTech's code sent something fttune does not know "
                                                                     "how to carry out (command %d)") % command))
    if not writes:
        raise SendError(later(lambda: tr("FuelTech's code wrote nothing")))
    plan = Plan(slot, active_slot, start, writes, end)
    try:
        plan.check()
    except ValueError as exc:
        raise SendError(reason(exc))
    return plan


def plan_for(path, slot, status_payload, active_slot):
    """What FT Manager's own code sends to write the tune file at ``path`` into map slot ``slot`` (counted
    from 0) of an ECU that answers ``status_payload`` when asked what it is and has ``active_slot`` in use."""
    status = model.StatusInfo.parse(bytes(status_payload))
    if status is None:
        raise SendError(later(lambda: tr("the ECU's answer about itself could not be read")))
    tune = mapfile.MapFile(path)
    made_for = model.StatusInfo()
    made_for.product_id = tune.product_id
    if made_for.ft_class != status.ft_class:
        # FT Manager would rewrite the tune for the other product here; that is not something to do unasked
        raise SendError(later(lambda classes=(made_for.ft_class, status.ft_class): tr("this tune is for an FT%d and the ECU "
                                                                                       "is an FT%d") % classes))
    if slot == active_slot:
        raise SendError(later(lambda: tr("map slot %d is the one in use: a tune is only ever sent to another slot") % (slot + 1)))
    stand_in = StandIn(status_payload)
    result = run_ft_managers_write(path, slot, stand_in, active_slot)
    if not result.get("ok"):
        raise SendError(later(lambda told=result.get("error"): tr("FuelTech's own code gave up preparing the write: %s")
                              % (told or tr("no reason given"))))
    plan = plan_from(stand_in.packets, slot, active_slot)
    plan.tune_format, plan.unit_format = result.get("tune_format"), result.get("unit_format")
    return plan


def carry_out(unit, plan, progress=None, settle_s=SETTLE_S, attempts=3, sleep=time.sleep):
    """Write a plan to the ECU and check it; returns an Outcome. ValueError if the plan is not one to carry out.

    In order: what the slot holds is read and kept; the write is opened; each parameter is sent and must be
    acknowledged (a parameter the firmware does not have is skipped, as FT Manager skips it; any other
    refusal, or silence, stops everything); the write is closed; every written parameter is read back
    and compared. ``progress(stage, done, total)`` is called as it goes.
    """
    plan.check()
    outcome = Outcome(plan)
    tell = progress or (lambda stage, done, total: None)
    total = len(plan.writes)

    stage = "keeping what the slot holds"
    try:
        for done, write in enumerate(plan.writes):
            outcome.before[write.parameter] = unit.read_parameter(write.parameter, slot=write.slot)
            tell(stage, done + 1, total)
    except IOError as exc:
        outcome.problem = later(lambda detail=reason(exc): tr("Nothing was written: what the slot holds could not be read "
                                                              "first (%s).") % said(detail))
        return outcome

    stage = "writing"
    try:
        if plan.start is not None and not unit.acknowledged(plan.start, attempts=attempts):
            raise IOError(later(lambda: tr("the ECU refused to open the write")))
    except IOError as exc:
        outcome.problem = later(lambda detail=reason(exc): tr("Nothing was written: %s.") % said(detail))
        return outcome
    try:
        for done, write in enumerate(plan.writes):
            outcome.stopped_at = write.parameter
            if unit.acknowledged(write.raw, attempts=attempts):
                outcome.written.append(write.parameter)
            else:
                outcome.unknown.append(write.parameter)
            tell(stage, done + 1, total)
        outcome.stopped_at = None
        outcome.complete = True
    except IOError as exc:
        outcome.problem = later(lambda at=(outcome.stopped_at, len(outcome.written), total), detail=reason(exc):
                                tr("The write stopped at parameter %d after %d of %d: %s. Map slot %d now holds part of "
                                   "the new tune and part of what it held before: do not select it.")
                                % (at + (said(detail), plan.slot + 1)))
    finally:
        if plan.end is not None:
            try:
                unit.link.send(plan.end)
            except Exception:                                   # the link is gone; there is nobody to tell
                pass
    if not outcome.complete:
        return outcome

    stage = "reading back"
    sleep(settle_s)
    sent = {write.parameter: write for write in plan.writes}
    for done, parameter in enumerate(outcome.written):
        write = sent[parameter]
        try:
            read = unit.read_parameter(parameter, slot=write.slot)
        except IOError:
            read = None
        if read is None:
            outcome.unread.append(parameter)
        elif read == write.data:
            outcome.confirmed.append(parameter)
        else:
            outcome.differing.append({"parameter": parameter, "sent": write.data, "read": read})
        tell(stage, done + 1, len(outcome.written))
    return outcome


def rehearse(unit, plan, progress=None, give_up_after=3):
    """Read, and only read, what carrying ``plan`` out would touch; returns a Rehearsal. ValueError if the plan
    is not one to carry out.

    First what the slot the tune would go to holds now: the reading carry_out does before it writes. Then
    the same parameters of the map in use, compared with what the tune would send. An ECU that runs this very
    tune holds every one of them the same; that is the check carry_out makes after writing, made without writing.
    It also notes which parameters the two slots hold alike: an ECU on which every one of them reads alike either
    has the same tune in both slots or does not keep its slots apart, and then a sending could land on the map in use.
    It gives up when ``give_up_after`` requests in a row went unanswered. ``progress(stage, done, total)`` is
    called as it goes.
    """
    plan.check()
    found = Rehearsal(plan)
    tell = progress or (lambda stage, done, total: None)
    unanswered = 0

    def read(write, slot, unread):
        """What the ECU gives for that parameter of that slot; False if it could not be read."""
        nonlocal unanswered
        try:
            kept = unit.read_kept(write.parameter, slot=slot)
        except units.Refused:
            unread.append(write.parameter)              # it answered, with a refusal
            unanswered = 0
            return False
        except IOError as exc:
            unread.append(write.parameter)
            unanswered += 1
            if unanswered >= give_up_after:
                found.problem = later(lambda parameter=write.parameter, detail=reason(exc):
                                      tr("The rehearsal stopped at parameter %d: %s. Nothing was written.")
                                      % (parameter, said(detail)))
            return False
        unanswered = 0
        return kept

    for done, write in enumerate(plan.writes):
        kept = read(write, write.slot, found.unread)
        if found.problem:
            return found
        if kept is not False:
            found.held[write.parameter] = None if kept is None else kept[0]
        tell("reading the slot", done + 1, len(plan.writes))

    of_the_map = [write for write in plan.writes if write.slot == plan.slot]     # the other slot's name is no part of it
    for done, write in enumerate(of_the_map):
        kept = read(write, plan.active_slot, found.unread_in_use)
        if found.problem:
            return found
        if kept is None:
            found.absent.append(write.parameter)
        elif kept is not False and kept[1]:
            found.locked.append(write.parameter)
        elif kept is not False and kept[0] == write.data:
            found.same.append(write.parameter)
        elif kept is not False:
            found.differing.append({"parameter": write.parameter, "tune": write.data, "unit": kept[0]})
        if kept and not kept[1] and found.held.get(write.parameter) is not None:
            found.in_both.append(write.parameter)
            if kept[0] == found.held[write.parameter]:
                found.alike.append(write.parameter)
        tell("reading the map in use", done + 1, len(of_the_map))
    return found
