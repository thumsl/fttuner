"""A tune and an ECU: reading the whole tune out of one, what a change to a setting changes in it, and sending a tune.

All of it is fttune's own code. A tune's settings become an ECU's bytes and the way back by the layout of the ECU's
map format (layout.py), and FT Manager's own conduct around that, before it sends a tune and after it read one, is
tidy.py's. A plan is what FT Manager's Device.WriteAdjust sends, in its order: the tests compare the two byte for
byte, where FuelTech's own code can be run. FT Manager itself uses that routine only for ECUs of map formats below
182. From 182 on (the owner's FT550 is 182) it asks the ECU for a hash of each parameter and writes only those that
differ, with the same bytes; fttune writes them all. Where fttune's own code does not cover an ECU or a
tune (a map format without a checked layout, a step of FT Manager's not done in tidy.py, a value that does not fit
its field), nothing is guessed: SendError, with the reason. So also for what FT Manager's send dialog refuses (the
automatic gearbox below map format 185) and for a tune whose idle actuator FT Manager's rules would give outputs
that do something else. A tune locked to an ECU's serial number is not checked: FT Manager compares the number
enciphered with a key of its own.

Carrying a plan out adds what FT Manager does not do: what the slot held is read first and kept,
and afterwards every parameter is read back and compared with what was sent. As FT Manager, it carries on past
a parameter the ECU says it does not have, and past the ECU's refusal of the security settings (CARRIED_ON).

A plan can also be rehearsed: everything carrying it out would read is read, the map in use is
compared with what the tune would send, and nothing is written.

A plan only ever writes to one map slot, never the one in use (plus that slot's name, which the
unit keeps with the slot in use). Whether a real ECU may be written to at all is decided by the
session, not here. Nothing here has ever been tried on a real ECU.

What is said here is kept for later (i18n.later): it is made in a thread of the session's own, and told
on the page afterwards in the page's language.
"""
import collections
import os
import time
import xml.etree.ElementTree as ET

from . import layout, mapfile, tidy
from . import unit as units
from .i18n import later, reason, said, tr
from ftflash import model                                           # noqa: E402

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
        self.not_taken = []             # refused, and carried on from as FT Manager does (CARRIED_ON): {"parameter", "error"}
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


def _holds(plan, parameter, read, sent):
    """Whether an ECU that gives ``read`` for a parameter holds what was, or would be, sent for it. A block of settings
    it may keep longer than FT Manager's converter for its map format writes it (seen: an FT550 on firmware 5.31
    keeps four bytes more of 296 and ten more of 856, and hashes them with the rest); what it gives then starts with
    what was sent, and what follows is its own."""
    if read == sent:
        return True
    try:
        block = plan.unit_format is not None and layout.whole_block(plan.unit_format, parameter)
    except layout.Unknown:
        return False
    return bool(block) and len(read) > len(sent) and read[:len(sent)] == sent


TUNERS_PASSWORD = 183       # the parameter a tuner's password is kept in: never asked of an ECU here
GIVE_UP_AFTER = 3           # reading a tune stops after this many parameters in a row went unanswered
# FT Manager reads the log channels' settings (parameter 460, in two pieces) in a step of its own, which carries on
# when the ECU says it has no such parameter: the tune keeps a fresh tune's channel settings then. Of any other
# parameter, that answer makes it give up reading the tune (Device.ReadFTManager_DataloggerSettings, ReadAdjust).
MAY_LACK = (460, 1116)


def _status(status_payload):
    status = status_payload if isinstance(status_payload, model.StatusInfo) else model.StatusInfo.parse(bytes(status_payload))
    if status is None:
        raise SendError(later(lambda: tr("the ECU's answer about itself could not be read")))
    return status


def missing_layout(compat):
    """Why fttune's own code does not know the settings of map format ``compat``, in words that say what to do (kept
    for later); None where it does (a layout that passed its checks against FuelTech's converter)."""
    if compat is not None and layout.known(compat):
        return None
    if compat is not None and os.path.exists(os.path.join(layout.DATA, "layout_%d.json" % int(compat))):
        return later(lambda: tr("fttune's layout of map format %d did not pass its checks against FT Manager's own "
                                "converter, so fttune neither reads nor writes the settings of a tune in that format")
                     % compat)
    return later(lambda: tr("fttune has no layout of map format %s yet, so it neither reads nor writes the settings of a "
                            "tune in that format. On a computer with FT Manager unpacked and dotnet, tools/gen_layout.py "
                            "%s makes it (about 20 minutes)") % (compat, compat))


def refusal(exc):
    """A SendError for what layout or tidy turned down, saying why."""
    if isinstance(exc, SendError):
        return exc
    if isinstance(exc, tidy.NotCovered):
        return SendError(reason(exc))
    if isinstance(exc, layout.Unknown):
        return SendError(later(lambda detail=str(exc): tr("fttune does not reproduce this part of the tune exactly: %s")
                               % detail))
    return SendError(later(lambda detail=reason(exc): tr("a value does not fit the field the ECU keeps it in: %s")
                           % said(detail)))


def _named_as_in_file(tune):
    """The tune's name as its file writes it (MapFile.name has it trimmed)."""
    node = tune._root.find("Name")
    return "" if node is None or node.text is None else node.text


def read_settings(unit, status_payload, slot, active_slot=None, progress=None, kept=None):
    """The whole tune in one map slot of an ECU, settings and all, as FT Manager makes it of what the ECU holds
    (Device.ReadAdjust): a MapFile. Its ``unread`` are the settings fttune does not reproduce exactly from the ECU's
    bytes: they hold a fresh tune's values and are not to be taken as read.

    Each parameter is read from the ECU in the order FT Manager reads them, but for the one a tuner's password is
    kept in, which is never asked. Then the layout of the ECU's map format makes the tune of them (layout.decode),
    and FT Manager's own conversions after a read are made (tidy.after_read). Its name is the slot's, and its map
    slot this one (FT Manager reads the slot's name through the slot in use, ``active_slot``: by default the one
    read). SendError if it cannot be had, if the ECU keeps any of it under a tuner's password, if it lacks a
    part the format has (FT Manager gives up then too, but for the log channels' settings, MAY_LACK), and where
    fttune's own code does not cover the ECU. ``progress(done, total)`` is called as
    it goes. ``kept``, a dict, is given each parameter's answer as it comes, whatever comes of the rest: (its bytes,
    whether they came enciphered), or None where the ECU has no such parameter; a parameter it did not answer for is
    left out. (The session takes the tables from it, so that they are not read again.)

    The tune is marked as loaded (MapFile.as_loaded) where FT Manager's loader would leave it as it is
    (tidy.leaves_as_is), so that working out a change to it does not load it again."""
    status = _status(status_payload)
    why = missing_layout(status.compat)
    if why is not None:
        raise SendError(why)
    if not tidy.covers("after_read", status.compat, status.product_id, status.product_var):
        raise SendError(later(lambda: tr("what FT Manager makes of a tune read from an ECU of map format %d is not done by "
                                         "fttune") % status.compat))
    order = [parameter for parameter in layout.read_order(status.compat) if parameter != TUNERS_PASSWORD]
    held, locked, unread, absent, unanswered = {}, [], [], [], 0
    answers = kept
    for done, parameter in enumerate(order):
        try:
            answer = unit.read_kept(parameter, slot=slot)
        except units.Refused:
            unread.append(parameter)
            unanswered = 0
            continue
        except IOError as exc:
            unread.append(parameter)
            unanswered += 1
            if unanswered >= GIVE_UP_AFTER:
                raise SendError(later(lambda detail=reason(exc): tr("the ECU stopped answering while its tune was read "
                                                                    "(%s)") % said(detail)))
            continue
        unanswered = 0
        if answers is not None:
            answers[parameter] = answer
        if answer is None:
            absent.append(parameter)
        elif answer[1]:
            locked.append(parameter)                    # under a tuner's password: left alone
        else:
            held[parameter] = answer[0]
        if progress is not None:
            progress(done + 1, len(order))
    if locked:
        raise SendError(later(lambda: tr("the ECU keeps parts of its tune under a tuner's password, so its settings are "
                                         "not read")))
    if unread:
        raise SendError(later(lambda count=len(unread): tr("%d parts of the tune could not be read from the ECU") % count))
    if [parameter for parameter in absent if parameter not in MAY_LACK]:
        absent = [parameter for parameter in absent if parameter not in MAY_LACK]
        raise SendError(later(lambda told=(", ".join(str(p) for p in absent[:8]), status.compat):
                              tr("the ECU has no parameter %s, which a tune of map format %d holds, so fttune does not "
                                 "make a tune of what it has") % told))
    try:
        name = unit.slot_name(slot, active_slot=slot if active_slot is None else active_slot)
    except IOError:
        name = ""
    try:
        with mapfile.no_collection():
            decoded = layout.decode(status.compat, held, {"product_id": status.product_id,
                                                          "product_var": status.product_var, "firmware": status.version})
            tune = tidy.after_read(decoded, status)
    except (layout.Unknown, tidy.NotCovered, ValueError) as exc:
        raise refusal(exc)
    root = tune._root
    # as Device.ReadAdjust sets them, but for the serial number, which FT Manager writes enciphered with a key of its
    # own: it stays empty. Its own version stands in SW_Version, so this one is fttune's.
    for tag, text in (("Name", name), ("Index", str(slot)), ("SW_Version", "fttune"),
                      ("FT_CLASS", _ecu_class(status.product_id))):
        node = root.find(tag)
        if node is None:
            node = ET.SubElement(root, tag)
        node.text = text
    tune = mapfile.MapFile(tune.path, root=root)
    tune.unread = set(getattr(decoded, "unread", ()))
    tune.longer = dict(getattr(decoded, "longer", {}))      # blocks the ECU keeps longer than its map format's converter
    tune.as_loaded = tidy.leaves_as_is(tune)
    return tune


def _ecu_class(product_id):
    """The class of ECU a tune says it is for, as FT Manager works it out from the product number (Adjust.ProductID)."""
    for low, high, name in ((400, 500, "FT45_CLASS"), (500, 550, "FT5_CLASS"), (550, 600, "FT55_CLASS"),
                            (600, 700, "FT6_CLASS")):
        if low <= product_id < high:
            return name
    return "UNKNOWN"


def read_tune(unit, status_payload, slot, active_slot=None):
    """The whole tune in one map slot of an ECU (see read_settings), as the bytes of a tune file."""
    from .edit import saved
    return saved(read_settings(unit, status_payload, slot, active_slot))


def _tune_of(data):
    if isinstance(data, mapfile.MapFile):
        return data
    try:
        return mapfile.MapFile("tune", data=bytes(data))
    except Exception as exc:                        # not a tune file at all
        raise SendError(later(lambda detail=str(exc)[:200]: tr("the tune file could not be read: %s") % detail))


def lacking(tune, compat):
    """The settings an ECU of map format ``compat`` keeps that the tune file does not have. layout.encode would give
    them the values of its template, and FT Manager's converter does otherwise (a gearbox table with fewer entries
    makes a shorter block): a tune that lacks any is not encoded here. A tune file FT Manager 5.72 saved has them all."""
    values = layout._values(tune)
    return [path for path, entry in layout._load(compat).settings.items() if path not in values and not entry.get("keyed")]


def _whole_tune(tune, compat):
    missing = lacking(tune, compat)
    if missing:
        raise SendError(later(lambda told=(len(missing), compat, ", ".join(missing[:3])):
                              tr("the tune lacks %d settings that an ECU of map format %d keeps (%s), and fttune does not "
                                 "make them up") % told))


def loaded(tune):
    """A tune file as FT Manager's loader leaves it (tidy.on_load): what layout.encode takes. A tune marked as loaded
    already (MapFile.as_loaded) is that as it is, and is handed back itself. SendError where fttune does not bring a
    tune file of its file version up to date."""
    if tune.as_loaded:
        return tune
    try:
        return tidy.on_load(tune)
    except (tidy.NotCovered, ValueError) as exc:
        raise refusal(exc)


def held_by(tune, compat=None):
    """What an ECU of map format ``compat`` (the tune's own by default) holds for a tune file: {parameter: bytes}, every
    parameter a sending writes (layout.encode of the tune as FT Manager's loader leaves it), and the other names the
    converter has for parts of them, as a simulated ECU is to hold them. Nothing of FT Manager's tidying-up before a
    write is in it. SendError where fttune's own code does not cover it."""
    compat = tune.compat if compat is None else compat
    why = missing_layout(compat)
    if why is not None:
        raise SendError(why)
    tune = loaded(tune)
    _whole_tune(tune, compat)
    try:
        found = layout.encode(tune, compat)
        written = set(layout.parameters(compat))
        found.update({number: data for number, data in layout.blocks_of(tune, compat).items() if number not in written})
    except (layout.Unknown, ValueError) as exc:
        raise refusal(exc)
    return found


def buffers_of(tune_files):
    """For each tune file (its bytes, or a MapFile), what an ECU of its map format would hold for it: {parameter:
    bytes} (held_by)."""
    return [held_by(_tune_of(data)) for data in tune_files]


def _pieces(compat):
    """{parameter: (the converter's block, first byte, length or None for all of it)} of what an ECU of the format
    holds. (The layout keeps this; it has no function for it yet.)"""
    return {number: tuple(piece) for number, piece in layout._load(compat).pieces.items()}


def setting_bytes(before, after):
    """What a change to a tune (before and after: each a MapFile, or the bytes of a tune file) changes in an ECU's memory,
    by the layout of the tune's map format: {parameter: ({position: byte before}, {position: byte after})}. A block of settings the ECU
    holds in pieces (parameter 460 as 460 and 1116) is given by its pieces, each as the ECU holds it. SendError where a
    setting is not reproduced exactly, a value does not fit, or a part would change its size."""
    old = _tune_of(before)
    why = missing_layout(old.compat)
    if why is not None:
        raise SendError(why)
    try:
        old, new = loaded(old), loaded(_tune_of(after))
        _whole_tune(old, old.compat)
        _whole_tune(new, old.compat)
        changed = layout.setting_bytes(old.compat, old, new)
        pieces = _pieces(old.compat)
    except (layout.Unknown, ValueError) as exc:
        raise refusal(exc)
    found = {}
    for block, (was, now) in changed.items():
        parts = [(parameter, first, size) for parameter, (of, first, size) in pieces.items() if of == block and size]
        if not parts:
            found[block] = (was, now)
            continue
        for parameter, first, size in parts:
            inside = [at for at in now if first <= at < first + size]
            if inside:
                found[parameter] = ({at - first: was[at] for at in inside}, {at - first: now[at] for at in inside})
        if any(not any(first <= at < first + size for _, first, size in parts) for at in now):
            raise SendError(later(lambda block=block: tr("the change would alter a part of block %d that no parameter of "
                                                         "the ECU holds") % block))
    return found


def _cannot_write(compat):
    """Why FT Manager itself does not write a whole tune to an ECU of this map format, if it does not."""
    if layout._load(compat).data.get("write_note"):
        return later(lambda: tr("FT Manager's own code does not manage to write a whole tune to an ECU of map format %d "
                                "(it stops at the log channels' settings), so fttune does not either") % compat)
    return None


LENIENT_CELLS = 157          # from this map format on, FT Manager's converter takes a cell its table lacks as 0


def _cell_missing(tune, compat):
    """(the table, the row, the column) of the first cell a table of the tune does not hold under its own row and
    column, where FT Manager's converter for an ECU of map format ``compat`` stops with an error on such a cell (below
    LENIENT_CELLS it looks every cell up by its row and column as they are); None where there is none."""
    if compat >= LENIENT_CELLS:
        return None
    from . import catalog
    for kind in catalog.tables(compat).values():
        node = tune._root.find(kind.path)
        if node is None or node.find("Linhas") is None:
            continue
        rows = [float(d.text) for d in node.findall("Linhas/double")]
        columns = [float(d.text) for d in node.findall("Colunas/double")]
        cells = {float(item.find("Key/double").text): {float(cell.find("Key/double").text)
                                                         for cell in item.findall("Value/*/Item")}
                 for item in node.findall("Tabela/Item")}
        for row in rows:
            for column in columns:
                if column not in cells.get(row, ()):
                    return kind, row, column
    return None


def cannot_send(status, tune):
    """Why fttune's own code cannot make what to send of this tune for this ECU, as far as that is told without making
    it (kept for later); None where it can be tried. ``status``: the ECU's answer about itself (a StatusInfo or its
    bytes); ``tune``: the tune file, a MapFile."""
    status = _status(status)
    why = missing_layout(status.compat) or _cannot_write(status.compat)
    if why is not None:
        return why
    if not tidy.covers("before_write", status.compat, status.product_id, status.product_var):
        return later(lambda: tr("what FT Manager does to a tune before it sends it to an ECU of map format %d is not done "
                                "by fttune") % status.compat)
    version = tune._number("AdjustVersion")
    if not tidy.covers("on_load", tune.compat, tune.product_id, file_version=version):
        return later(lambda: tr("this tune file was saved by an older FT Manager (file version %d), and fttune does not "
                                "bring such a file up to date: open it in FT Manager and save it again, then send that "
                                "file") % version)
    return _refused_in_ft_managers_dialog(status, tune)


AUTO_GEARBOX_FROM = 185     # FT Manager's send dialog refuses a tune with the automatic gearbox on for an ECU below this


def _refused_in_ft_managers_dialog(status, tune):
    """Why FT Manager's own send dialog refuses this tune for this ECU before it writes anything, where fttune can tell
    it as FT Manager does (kept for later); None otherwise. Of its checks, the automatic gearbox below map format 185.
    StatusInfo.IsAdjustCompatible (a converter for the ECU's map format) is missing_layout's. A tune locked to a serial
    number is not checked: FT Manager compares the ECU's serial number enciphered with a key of its own, which fttune
    does not hold."""
    if status.compat < AUTO_GEARBOX_FROM and tune.setting("Config/AutoGearboxFlags/Enabled") == "true":
        return later(lambda: tr("the tune has the automatic gearbox switched on, and FT Manager does not send such a tune "
                                "to an ECU of map format %d (only from %d on)") % (status.compat, AUTO_GEARBOX_FROM))
    return None


def _idle_takes(tune):
    """SendError where FT Manager's rule for the idle actuator (tidy.idle_takes) would take outputs that are in use."""
    taken = tidy.idle_takes(tune)
    if taken:
        raise SendError(later(lambda told=", ".join("%s (%s)" % output for output in taken):
                              tr("before sending, FT Manager's rules give the idle actuator outputs that do something else, "
                                 "and these would lose what they do: %s. Assign the idle actuator's outputs by hand first, "
                                 "then send the tune") % told))


def plan_for(path, slot, status_payload, active_slot):
    """What to send to write the tune file at ``path`` into map slot ``slot`` (counted from 0) of an ECU that answers
    ``status_payload`` when asked what it is and has ``active_slot`` in use: FT Manager's Device.WriteAdjust, done by
    fttune's own code. The tune file is read as FT Manager's loader reads it (tidy.on_load), tidied up and converted
    for the ECU as FT Manager does before sending (tidy.before_write), and encoded for the ECU's map format
    (layout.encode); each parameter is written in FT Manager's order, and the slot's name last. ``said`` of the plan:
    what the tidying-up changed, in words. SendError, and never part of a plan, where any of it is not covered."""
    status = _status(status_payload)
    try:
        tune = mapfile.MapFile(path)
    except Exception as exc:
        raise SendError(later(lambda detail=str(exc)[:200]: tr("the tune file could not be read: %s") % detail))
    made_for = model.StatusInfo()
    made_for.product_id = tune.product_id
    if made_for.ft_class != status.ft_class:
        # FT Manager would rewrite the tune for the other product here; that is not something to do unasked
        raise SendError(later(lambda classes=(made_for.ft_class, status.ft_class): tr("this tune is for an FT%d and the ECU "
                                                                                       "is an FT%d") % classes))
    if slot == active_slot:
        raise SendError(later(lambda: tr("map slot %d is the one in use: a tune is only ever sent to another slot") % (slot + 1)))
    if not 0 <= slot < len(units.SLOT_NAMES):
        raise SendError(later(lambda: tr("the ECU has no map slot %d") % (slot + 1)))
    why = missing_layout(status.compat) or _cannot_write(status.compat)
    if why is not None:
        raise SendError(why)
    try:
        ready = loaded(tune)
        why = _refused_in_ft_managers_dialog(status, ready)
        if why is not None:
            raise SendError(why)
        _idle_takes(ready)
        sent, told = tidy.before_write(ready, status)
        _whole_tune(sent, status.compat)
        missing = _cell_missing(sent, status.compat)
        if missing is not None:
            raise SendError(later(lambda kind=missing[0], told=(missing[1], missing[2], status.compat):
                                  tr("%s has no cell at %g and %g, and FT Manager's own code stops with an error on such "
                                     "a table when it writes to an ECU of map format %d") % ((kind.title,) + told)))
        held = layout.encode(sent, status.compat)
        order = layout.parameters(status.compat)
    except (layout.Unknown, tidy.NotCovered, ValueError) as exc:
        raise refusal(exc)
    writes = [Write(parameter, slot, held[parameter], units.write_request(parameter, held[parameter], slot))
              for parameter in order]
    name, named = units.SLOT_NAMES[slot], units.encode_name(_named_as_in_file(sent))
    writes.append(Write(name, active_slot, named, units.write_request(name, named, active_slot)))
    plan = Plan(slot, active_slot, units.start_write_request(slot), writes, units.end_write_request(slot),
                tune_format=tune.compat, unit_format=status.compat)
    plan.said = list(told)
    try:
        plan.check()
    except ValueError as exc:
        raise SendError(reason(exc))
    return plan


# FT Manager's write of one parameter (Device.WriteRam to flash) counts this refusal as done, for this parameter only:
# error 11 (ERROR_OPERATION) on the security settings, 856. It goes on as after "no such parameter".
CARRIED_ON = {856: 11}


def carry_out(unit, plan, progress=None, settle_s=SETTLE_S, attempts=3, sleep=time.sleep):
    """Write a plan to the ECU and check it; returns an Outcome. ValueError if the plan is not one to carry out.

    In order: what the slot holds is read and kept; the write is opened; each parameter is sent and must be
    acknowledged (a parameter the firmware does not have is skipped, as FT Manager skips it; the one refusal FT
    Manager counts as done, CARRIED_ON, is carried on from and the parameter listed as not taken; any other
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
            try:
                taken = unit.acknowledged(write.raw, attempts=attempts)
            except units.Refused as exc:
                if exc.code != CARRIED_ON.get(write.parameter):
                    raise
                outcome.not_taken.append({"parameter": write.parameter, "error": exc.code})
            else:
                (outcome.written if taken else outcome.unknown).append(write.parameter)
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
        elif _holds(plan, parameter, read, write.data):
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
        elif kept is not False and _holds(plan, write.parameter, kept[0], write.data):
            found.same.append(write.parameter)
        elif kept is not False:
            found.differing.append({"parameter": write.parameter, "tune": write.data, "unit": kept[0]})
        if kept and not kept[1] and found.held.get(write.parameter) is not None:
            found.in_both.append(write.parameter)
            if kept[0] == found.held[write.parameter]:
                found.alike.append(write.parameter)
        tell("reading the map in use", done + 1, len(of_the_map))
    return found
