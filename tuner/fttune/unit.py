"""What can be asked of a running unit.

Requests are built the way FT Manager's Device class builds them:
  status          GetStatusInfo
  one parameter   ReadRam          one parameter (a table, a block of settings) of one map slot
  hashes          ReadRamHash      the SHA-224 hash of what each of a few parameters of one map slot holds
  live values     ConfigBroadcast  "send me these channels", then the ECU broadcasts them
  a memory        ReadMemory       bytes of one of its memories, such as its log memory (logmemory.py)
  writing         StartWriteAdjust, WriteRamAndFlash, EndWriteAdjust, SetActiveAdjust
  an output       ManualOutTest    have it switch one of its outputs on for half a second (pins.py)
The real-time packets the firmware sends unasked say which map slot is in use, and what its inputs and outputs do.

Nothing in this module decides to write: it only knows how a write is asked for and answered.
What is written, where to and whether at all is decided in sending.py and session.py.
"""
import collections
import itertools
import random
import threading
import time

from . import catalog, pins, scope, tables
from .i18n import later, tr
from .link import (ACK, BROADCAST, BROADCAST_CONFIG, END_WRITE, ERROR_PARAMETER_NOT_FOUND, NACK, READ_HASH, READ_MEMORY,
                   READ_RAM, REALTIME, SEND_RAM, SEND_RAM_EEPROM, START_WRITE, STATUS, T_HASH, T_REPLY, T_WRITTEN, Link)
from ftflash import model, packet                                   # noqa: E402  (link made it importable)
from ftflash.bootmap import ECU                                     # noqa: E402


ACTIVE_SLOT = 281                       # the parameter that says which map slot is in use
RECENT_PACKETS = 20 * 60 * 10           # live values are kept for this many packets: ten minutes at twenty a second
SLOT_NAMES = (113, 114, 116, 118, 165)  # the parameters that hold the names of map slots 1 to 5
NAME_LENGTH = 26
# Reading one of the ECU's memories (Device.ReadMemory): in pieces of this many bytes, and FT Manager gives up after
# this many pieces in a row that came back with nothing usable. A refusal that the ECU is busy is one of those too.
MEMORY_PIECE, MEMORY_TRIES, ERROR_BUSY = 2048, 100, 7
# Device.ErrorType, for saying what a refusal means
MEMORY_ERRORS = {1: "group not found", 2: "command not found", 3: "parameter not found", 4: "address not found",
                 5: "invalid size", 6: "invalid memory", 7: "busy", 8: "invalid position", 9: "read size invalid"}
# Hashes (Device.ReadRamHash): FT Manager asks for at most this many parameters in one request (AdjustManager), and
# each hash is a SHA-224, 28 bytes. A request is asked this many times before its parameters are left out (FT Manager:
# REPEAT_OPERATION_CNT, 10), and after this many requests in a row went unanswered the rest are not asked at all.
HASHES_A_REQUEST, HASH_SIZE, HASH_TRIES, HASH_GIVE_UP_AFTER = 30, 28, 3, 2


class Protected(Exception):
    """The ECU sent a table encrypted: the map is password-protected."""


class Refused(IOError):
    """The ECU answered a request with a refusal; ``code`` is the firmware's error number."""

    def __init__(self, message, code):
        super().__init__(message)
        self.code = code


class Stopped(Exception):
    """A long reading was told to stop; what it says is why."""


def memory_request(memory, address, size):
    """Ask for ``size`` bytes of one of the ECU's memories from ``address`` on (Device.ReadMemoryPacket)."""
    return packet.build(ECU, READ_MEMORY, bytes([memory]) + int(address).to_bytes(4, "big") + int(size).to_bytes(2, "big"))


def hash_request(parameters, slot=0):
    """Ask for the hash of what each of these parameters of one map slot holds (Device.ReadRamHash): each parameter's
    number, then 28 zero bytes for each parameter. Addressed like a read; a real FT550 answered it so."""
    numbers = b"".join(int(parameter).to_bytes(2, "big") for parameter in parameters)
    return packet.build(ECU, READ_HASH, numbers + bytes(HASH_SIZE * len(parameters)), adjust=slot)


def write_request(parameter, data, slot=0):
    """Write one whole parameter of one map slot, to memory and to flash (Device.WriteRamAndFlash)."""
    return packet.build(ECU, SEND_RAM_EEPROM, int(parameter).to_bytes(2, "big") + b"\xff\xff" + bytes(data), adjust=slot)


def ram_write_request(parameter, data, slot=0):
    """Write one whole parameter of one map slot to the ECU's working memory, and not to its flash
    (Device.WriteRam with x = y = -1): what FT Manager's screens send when a table is changed while connected."""
    return packet.build(ECU, SEND_RAM, int(parameter).to_bytes(2, "big") + b"\xff\xff" + bytes(data), adjust=slot)


def start_write_request(slot, seconds=120):
    """Tell the ECU that a tune is about to be written to this slot (Device.StartWriteAdjust; FT Manager says 120)."""
    return packet.build(ECU, START_WRITE, int(seconds).to_bytes(2, "big"), adjust=slot)


def end_write_request(slot):
    """Tell the ECU that the tune has been written (Device.EndWriteAdjust). The ECU does not answer it."""
    return packet.build(ECU, END_WRITE, adjust=slot)


def activate_request(slot, active_slot):
    """Make ``slot`` the map in use (Device.SetActiveAdjust): a parameter of the slot that is in use now."""
    return write_request(ACTIVE_SLOT, int(slot).to_bytes(2, "big"), slot=active_slot)


def _swap_pairs(data):
    """ByteArray.InvertBytesToPPC: every two bytes change places; an odd last byte is dropped."""
    return b"".join(bytes([data[i + 1], data[i]]) for i in range(0, len(data) - 1, 2))


def encode_name(name):
    """A slot's name as it is kept in the ECU (Device.WriteAdjustName)."""
    raw = name.encode("latin-1", "replace")[:NAME_LENGTH]
    return _swap_pairs(raw + bytes(NAME_LENGTH - len(raw)))


def decode_name(raw):
    """Device.ReadAdjustName: the text up to the first zero byte."""
    return _swap_pairs(bytes(raw)).split(b"\x00")[0].decode("latin-1")


def broadcast_request(ident, channel_ids):
    """The "send me these channels" request: an identifier, then one bit per channel number.

    The ECU then broadcasts that identifier followed by the channels' values in ascending
    order of their numbers (Device.ConfigBroadcast).
    """
    wanted = sorted(set(channel_ids))
    size = (((wanted[-1] + 1) // 8) + 1)
    bits = bytearray(size)
    for number in wanted:
        bits[number // 8] |= 1 << (number % 8)
    return packet.build(ECU, BROADCAST_CONFIG, ident.to_bytes(2, "big") + bytes(bits))


class Live:
    """The newest live values, updated by the link's reading thread."""

    def __init__(self):
        self._lock = threading.Lock()
        self.ident = None
        self.order = []                 # channel numbers in the order the unit sends them
        self.raw = {}                   # channel number -> latest raw value
        self.received_at = None
        self.packets = 0
        self.active_slot = None         # map slot in use, counted from 0
        self._realtime = None           # (when it came, the latest real-time packet as it came): see pins.read
        self._rate_window = []
        # the live values of the last minutes, each packet as it came: (when, raw values by channel number)
        self.recent = collections.deque(maxlen=RECENT_PACKETS)

    def expect(self, ident, channel_ids):
        with self._lock:
            self.ident, self.order, self.raw = ident, sorted(set(channel_ids)), {}
            self.recent.clear()         # another selection of channels: what was kept does not line up with it

    def broadcast(self, p):
        payload = p.payload
        with self._lock:
            if self.ident is None or len(payload) < 2 or int.from_bytes(payload[:2], "big") != self.ident:
                return                  # an older selection's packet, or nobody asked yet
            count = min(len(self.order), (len(payload) - 2) // 2)
            for index in range(count):
                self.raw[self.order[index]] = int.from_bytes(payload[2 + index * 2:4 + index * 2], "big", signed=True)
            now = time.monotonic()
            self.received_at = now
            self.packets += 1
            self.recent.append((now, dict(self.raw)))
            self._rate_window = [t for t in self._rate_window if now - t < 2.0] + [now]

    def realtime(self, p):
        slot = model.active_map_slot(p.payload)
        with self._lock:
            self.active_slot = slot if slot is not None and slot < 5 else None
            self._realtime = (time.monotonic(), bytes(p.payload))

    def realtime_seen(self):
        """(the ECU's latest real-time packet as it came, seconds since it came); (None, None) before the first."""
        with self._lock:
            if self._realtime is None:
                return None, None
            return self._realtime[1], time.monotonic() - self._realtime[0]

    def since(self, packets):
        """(how many packets have come in all, [(when, raw values by channel number)] of those that came after the
        first ``packets`` of them, oldest first): at most what is kept. For a reader that takes each packet once."""
        with self._lock:
            new = min(self.packets - int(packets), len(self.recent))
            if new <= 0:
                return self.packets, []
            found = list(itertools.islice(reversed(self.recent), new))
            found.reverse()
            return self.packets, found

    def history(self, seconds):
        """The packets of the last ``seconds``, oldest first: [(seconds ago, raw values by channel number)]."""
        with self._lock:
            now = time.monotonic()
            return [(now - when, raw) for when, raw in self.recent if now - when <= seconds]

    def snapshot(self):
        """(raw values by channel number, seconds since they arrived or None, packets per second, active slot)."""
        with self._lock:
            age = None if self.received_at is None else time.monotonic() - self.received_at
            window = self._rate_window
            rate = (len(window) - 1) / (window[-1] - window[0]) if len(window) > 2 and window[-1] > window[0] else 0.0
            return dict(self.raw), age, rate, self.active_slot


class Unit:
    def __init__(self, link):
        self.link = link
        self.status_payload = None      # the unit's latest answer to "who are you", as it came
        self.status_answer = None       # ... and the latest of any length, also one too short to be read (for a report)
        self.live = Live()
        link.on(BROADCAST, self.live.broadcast)
        link.on(REALTIME, self.live.realtime)

    def status(self, attempts=10):
        """The firmware's status reply, or None if it does not answer."""
        raw = packet.build(ECU, STATUS)
        for _ in range(attempts):
            answer = self.link.request(raw, STATUS, attempts=1)
            if answer is not None:
                self.status_answer = bytes(answer.payload)
                info = model.StatusInfo.parse(answer.payload)
                if info is not None:
                    self.status_payload = bytes(answer.payload)
                    return info
        return None

    def _read(self, parameter, slot, what):
        """(bytes, encrypted) of one parameter of one map slot; None if the firmware has no such parameter.
        ``what()`` says what was asked for, in words, when that went wrong. What went wrong is kept for later: it is
        also met in threads of the session's own (a sending), and told on the page afterwards."""
        raw = packet.build(ECU, READ_RAM, int(parameter).to_bytes(2, "big"), adjust=slot)
        named = int(parameter).to_bytes(2, "big")
        # The answer that gives a parameter names it: one that names another is an earlier request's, come late,
        # and is not this one's (a refusal names nothing, and is taken).
        ours = lambda answer: answer.payload[:1] != bytes([ACK]) or answer.payload[1:3] == named
        for tries_left in (2, 1, 0):
            answer = self.link.request(raw, READ_RAM, taken=ours)
            if answer is None:
                raise IOError(later(lambda: tr("the ECU did not answer the request for %s") % what()))
            payload = answer.payload
            if payload[:2] == bytes([NACK, ERROR_BUSY]) and tries_left:
                time.sleep(T_REPLY)                 # busy: asked again in a moment, as FT Manager asks again
                continue
            break
        if payload[:1] == bytes([NACK]):
            if payload[1:2] == bytes([ERROR_PARAMETER_NOT_FOUND]):
                return None
            raise Refused(later(lambda code=payload[1:2].hex(): tr("the ECU refused the request for %s (error %s)") % (what(), code)),
                          payload[1] if len(payload) > 1 else None)
        if payload[:1] != bytes([ACK]) or len(payload) < 3 or int.from_bytes(payload[1:3], "big") != parameter:
            raise IOError(later(lambda: tr("unexpected answer to the request for %s") % what()))
        return payload[3:], bool((answer.flags >> 10) & 0x07)

    def read_kept(self, parameter, slot=0):
        """(the bytes of one parameter of one map slot as the ECU gives them, whether it keeps them under a
        tuner's password and so gave them enciphered). None if it has no such parameter."""
        return self._read(parameter, slot, lambda: tr("parameter %d") % parameter)

    def read_parameter(self, parameter, slot=0):
        """The bytes of one parameter of one map slot, as the ECU keeps them. None if it has no such parameter."""
        found = self.read_kept(parameter, slot)
        return None if found is None else found[0]

    def hashes(self, parameters, slot=0, progress=None, tries=HASH_TRIES, give_up_after=HASH_GIVE_UP_AFTER):
        """{parameter: the 28 bytes of the SHA-224 hash of what that parameter of map slot ``slot`` holds} for those of
        ``parameters`` the ECU answered for, asked thirty to a request as Device.ReadRamHash asks. The answer is an
        acknowledgement, the first parameter asked, then 28 bytes for each parameter in the order asked (so a real
        FT550 on firmware 5.31 answered). An answer is taken only when it names the first parameter asked: one that
        names another is an earlier request's, come late. A request that stays unanswered, one the ECU answers with
        "no such parameter", and an answer of another length leave their parameters out, as FT Manager leaves them
        (it then writes them); after ``give_up_after`` requests in a row went unanswered, the rest are not asked.
        Refused for any other refusal (a firmware that does not know the command says error 2).
        ``progress(asked so far, all)`` is called after each request."""
        parameters = [int(parameter) for parameter in parameters]
        found, unanswered = {}, 0
        for at in range(0, len(parameters), HASHES_A_REQUEST):
            batch = parameters[at:at + HASHES_A_REQUEST]
            if unanswered >= give_up_after:
                break
            named = batch[0].to_bytes(2, "big")
            ours = lambda answer, named=named: answer.payload[:1] != bytes([ACK]) or answer.payload[1:3] == named
            raw = hash_request(batch, slot)
            for tries_left in (2, 1, 0):
                answer = self.link.request(raw, READ_HASH, timeout_s=T_HASH, attempts=tries, taken=ours)
                if answer is not None and answer.payload[:2] == bytes([NACK, ERROR_BUSY]) and tries_left:
                    time.sleep(T_REPLY)                 # busy: asked again in a moment
                    continue
                break
            if progress is not None:
                progress(at + len(batch), len(parameters))
            if answer is None:
                unanswered += 1
                continue
            unanswered = 0
            payload = answer.payload
            if payload[:1] == bytes([NACK]):
                if payload[1:2] == bytes([ERROR_PARAMETER_NOT_FOUND]):
                    continue
                raise Refused(later(lambda code=payload[1:2].hex(): tr("the ECU refused the request for hashes (error %s)")
                                    % code), payload[1] if len(payload) > 1 else None)
            body = payload[3:]
            if payload[:1] != bytes([ACK]) or len(body) != HASH_SIZE * len(batch):
                continue
            for index, parameter in enumerate(batch):
                found[parameter] = bytes(body[HASH_SIZE * index:HASH_SIZE * (index + 1)])
        return found

    def read_table(self, kind, slot=0):
        """One table of one map slot. None if the firmware has no such table."""
        found = self._read(kind.parameter, slot, lambda: tr("table %s") % kind.key)
        if found is None:
            return None
        if found[1]:
            raise Protected("table %s came back encrypted: the map is password-protected" % kind.key)
        return tables.decode(kind, found[0])

    def acknowledged(self, raw, attempts=3):
        """Send one prepared write request (or the start of a write) and wait for the ECU to acknowledge it.

        True: acknowledged. False: the firmware says it has no such parameter, which FT Manager takes
        as "nothing to write here" and goes on. Refused: any other refusal. IOError: no answer at all.
        """
        command = packet.parse(raw).command
        # The answer to a write names nothing, so a late one cannot be told from the next write's: the first
        # wait is a long one, and the request is sent again only when that passed without an answer.
        answer = self.link.request(raw, command, attempts=attempts, first_s=T_WRITTEN)
        if answer is None:
            raise IOError(later(lambda: tr("the ECU did not answer a write request")))
        payload = answer.payload
        if payload[:1] == bytes([ACK]):
            return True
        if payload[:1] == bytes([NACK]):
            if payload[1:2] == bytes([ERROR_PARAMETER_NOT_FOUND]):
                return False
            raise Refused(later(lambda code=payload[1:2].hex(): tr("the ECU refused a write (error %s)") % code),
                          payload[1] if len(payload) > 1 else None)
        raise IOError(later(lambda start=payload[:4].hex(): tr("unexpected answer to a write request: %s") % start))

    def test_output(self, number, slot=0, product_id=None):
        """Ask the ECU to switch one of its outputs on for half a second (pins.test_request; ``slot``: the map in use,
        as FT Manager addresses it). Asked twice at most, each waited for as FT Manager waits. Refused if the ECU
        turns it down; IOError if it does not answer, or with something else."""
        answer = self.link.request(pins.test_request(number, slot, product_id), SEND_RAM, attempts=2)
        if answer is None:
            raise IOError(later(lambda: tr("the ECU did not answer")))
        payload = answer.payload
        if payload[:1] == bytes([ACK]):
            return
        if payload[:1] == bytes([NACK]):
            raise Refused(later(lambda code=payload[1:2].hex(): tr("the ECU refused it (error %s)") % code),
                          payload[1] if len(payload) > 1 else None)
        raise IOError(later(lambda start=payload[:4].hex(): tr("unexpected answer: %s") % start))

    def slot_name(self, index, active_slot):
        """The name of map slot ``index`` (counted from 0), read the way FT Manager reads it: through the slot in use."""
        raw = self.read_parameter(SLOT_NAMES[index], slot=active_slot)
        return "" if raw is None else decode_name(raw)

    def read_memory(self, memory, address, size, progress=None, stop=None, tries=MEMORY_TRIES):
        """``size`` bytes of one of the ECU's memories (``memory``: Device.MemoryType) from ``address`` on, the way
        Device.ReadMemory reads them: in pieces of 2048 bytes, each one request, so that other requests go on in
        between. An answer is taken when it is for this memory and this address and holds no more than was asked;
        any other (a late answer to an earlier piece) is asked again. ``progress(bytes so far, size)`` is called
        after each piece; ``stop()`` is looked at before each and stops the reading with what it says (Stopped).
        Refused at once for a refusal, unless the ECU says it is busy; IOError after ``tries`` pieces in a row came
        back with nothing usable. Nothing half read is returned."""
        out, at, end, failed = bytearray(), int(address), int(address) + int(size), 0
        while at < end:
            why = stop() if stop is not None else None
            if why:
                raise Stopped(why)
            want = min(MEMORY_PIECE, end - at)
            answer = self.link.request(memory_request(memory, at, want), READ_MEMORY, attempts=1)
            payload = answer.payload if answer is not None else b""
            if payload[:1] == bytes([NACK]) and len(payload) > 1 and payload[1] != ERROR_BUSY:
                raise Refused(later(lambda code=payload[1], where=at: tr("the ECU refused to give its memory at %d (error %d: %s)")
                                    % (where, code, MEMORY_ERRORS.get(code, "?"))), payload[1])
            if len(payload) > 6 and payload[0] == ACK and payload[1] == memory and \
                    int.from_bytes(payload[2:6], "big") == at and len(payload) - 6 <= want:
                out += payload[6:]
                at += len(payload) - 6
                failed = 0
                if progress is not None:
                    progress(at - int(address), int(size))
                continue
            failed += 1
            if failed >= tries:
                raise IOError(later(lambda where=at, count=failed: tr("the ECU did not give its memory at %d (%d tries in a row)")
                                    % (where, count)))
            if answer is not None:
                # It answered, with something else: busy, or late for an earlier piece. Give what is still on its way
                # the time to arrive, so that it is dropped before the next request and not taken for its answer.
                time.sleep(T_REPLY)
        return bytes(out)

    def scope(self, rate, seconds, reader=None):
        """Run the ECU's oscilloscope at ``rate`` samples a second for ``seconds`` (see scope.py). Returns
        (what it sent, read as scans: a scope.Reader; whether it went into the mode; whether it confirmed
        leaving it). Refused if it turns the mode down; IOError if it does not answer the request for it.
        With a ``reader`` of the caller's, the scans can be looked at while they come."""
        reader = reader or scope.Reader()
        started, stopped = self.link.stream(scope.request(True, rate), scope.request(False), scope.COMMAND, seconds, reader.feed)
        if started is None:
            raise IOError(later(lambda: tr("the ECU did not answer the request for its oscilloscope")))
        if started.payload[:1] != bytes([ACK]):
            raise Refused(later(lambda code=started.payload[1:2].hex(): tr("the ECU turned the oscilloscope down (error %s)")
                                % code), started.payload[1] if len(started.payload) > 1 else None)
        return reader, True, stopped is not None and stopped.payload[:1] == bytes([ACK])

    def watch(self, channel_ids, wait_s=1.5):
        """Ask the ECU to broadcast these channels. True once its broadcast carries the new selection."""
        wanted = sorted(set(channel_ids))
        ident = random.randrange(1, 0xFFFF)
        self.live.expect(ident, wanted)
        self.link.send(broadcast_request(ident, wanted))
        deadline = time.monotonic() + wait_s
        while time.monotonic() < deadline:
            if self.live.snapshot()[0]:
                return True
            time.sleep(0.02)
        return False
