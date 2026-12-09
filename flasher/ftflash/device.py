"""The FuelTech command layer: one method per request FT Manager's updater makes.

Every request is built, chunked, retried and paced the way FTManager_USB.Device does it; a
test kept in a private lab, out of this repository, holds this module to byte-identical USB
traffic with FuelTech's own code for each call.

Deliberate differences, all on the cautious side:
  * replies are awaited PATIENCE times longer than FT Manager waits before a resend,
  * after a reply went missing, late leftovers are drained before the next request,
  * conditions FT Manager would crash or spin on (reads returning no data, re-erase offsets
    that fall outside the image, a line that fails again after every re-erase of its page)
    end in a DeviceError.
"""
from collections import deque

from . import bootmap, packet
from .bootmap import ARM, CAN, DASH, ECU, PIC18, PIC32, PPC5644A, USB
from .clock import Clock
from .model import VALID_PRODUCT_IDS, BootInfo, StatusInfo, UsbStatus
from .transport import TransportError

ACK, NACK = 0x06, 0x15

# Device.CommandType
GET_STATUS = 0
REALTIME = 262
BROADCAST = 267
ENABLE_BROADCAST = 271
STARTUP_BROADCAST = 272
READ_MEMORY = 768
BOOT_GET_ID = 3840
BOOT_ERASE_PAGE = 3841
BOOT_WRITE_LINE = 3842
BOOT_COMPARE_LINE = 3843
BOOT_RESET_CI = 3844
BOOT_ENTER_STATE = 3845
BOOT_WRITE_COMPARE_LINE = 3847
BOOT_READ_MEMORY = 3848
BOOT_WRITE_MEMORY = 3849
BOOT_CALC_RANGE_CRC = 3851
BOOT_WRITE_VERSION = 3852
BOOT_GET_STATUS_EP2 = 3854
BOOT_SET_PROGRESS = 3855

# packets the firmware sends on its own; they never answer a request
UNSOLICITED = {256, REALTIME, 270, BROADCAST, STARTUP_BROADCAST, 1024, 1285}

# Device.MemoryType
RAM, INTERNAL_FLASH, INTERNAL_EEPROM, EXTERNAL_FLASH, EXTERNAL_EEPROM, DATALOGGER_FLASH = range(6)

# Device.BootProcessEnum, shown on the ECU's screen during an update
PROCESS_UNKNOWN, PROCESS_ERASE, PROCESS_WRITE = 0, 1, 2

ERROR_NAMES = ["none", "group not found", "command not found", "parameter not found", "address not found",
               "invalid size", "invalid memory", "busy", "invalid position", "read size invalid", "compare",
               "operation", "test invalid mode", "not active adjust", "device not found", "many devices found",
               "invalid measure type", "invalid CAN port", "invalid CRC"]

EP_MAIN, EP_BRIDGE = 0x01, 0x02     # OUT endpoints; the matching IN endpoint is | 0x80

WRITE_CHUNK = 128                   # MyUsb.USB_WRITE_DATA_SIZE: FT Manager never writes more per transfer
READ_CHUNK = 2048                   # Device.MEMORY_SIZE_READ
REPEAT = 10                         # Device.REPEAT_OPERATION_CNT

# FT Manager's reply timeouts in milliseconds
T_DATA = 200
T_BOOT_STATUS = 200
T_BOOT_WRITE = 300
T_BOOT_CRC = 10000
T_BRIDGE = 500

PATIENCE = 3                        # we wait this many times longer than FT Manager does
DRAIN_QUIET_MS = 50
MAX_REERASE_ROUNDS = 3              # FT Manager has no limit and can wipe the same page for ever


class DeviceError(Exception):
    """A request could not be completed even after FT Manager's number of retries."""


def error_name(code):
    return ERROR_NAMES[code] if 0 <= code < len(ERROR_NAMES) else "error %d" % code


def _be16(value):
    return bytes([(value >> 8) & 0xFF, value & 0xFF])


def _be32(value):
    return bytes([(value >> 24) & 0xFF, (value >> 16) & 0xFF, (value >> 8) & 0xFF, value & 0xFF])


def _refusal(reply):
    """Why a reply is not an ACK, as text; None if it is one."""
    if reply is None:
        return "no reply"
    kind = reply.payload[:1]
    if kind == bytes([ACK]):
        return None
    if kind == bytes([NACK]):
        return "refused: " + (error_name(reply.payload[1]) if len(reply.payload) > 1 else "no reason given")
    return "unexpected reply " + reply.payload[:8].hex()


class Device:
    def __init__(self, transport, clock=None):
        self.transport = transport
        self.clock = clock or Clock()
        self.last_error = None
        self.broadcast_seen = False         # the normal firmware announced itself since the last reset
        self.realtime = None                # payload of the firmware's newest real-time packet
        self._buffers = {}
        self._queues = {}
        self._stale = set()

    # ---- plumbing ----------------------------------------------------------------------

    def _fail(self, text):
        self.last_error = text
        return text

    def _send(self, raw, endpoint=EP_MAIN):
        for offset in range(0, len(raw), WRITE_CHUNK):
            self.transport.write(endpoint, raw[offset:offset + WRITE_CHUNK], 1000)

    def _pump(self, endpoint_in, timeout_ms):
        """Read once and sort whatever arrived into the reply queue."""
        data = self.transport.read(endpoint_in, timeout_ms)
        if not data:
            return False
        buffer = self._buffers.setdefault(endpoint_in, bytearray())
        buffer += data
        queue = self._queues.setdefault(endpoint_in, deque())
        for p in packet.extract(buffer):
            if p.command == BROADCAST:
                self.broadcast_seen = True
            elif p.command == STARTUP_BROADCAST:
                self.broadcast_seen = False
            elif p.command == REALTIME:
                self.realtime = p.payload
            if p.command not in UNSOLICITED:
                queue.append(p)
        return True

    def _wait(self, command, timeout_ms, endpoint_in):
        deadline = self.clock.now() + timeout_ms * PATIENCE / 1000.0
        queue = self._queues.setdefault(endpoint_in, deque())
        while True:
            while queue:
                p = queue.popleft()
                if p.command == command:
                    return p
            remaining_ms = int(round((deadline - self.clock.now()) * 1000))
            if remaining_ms <= 0:
                return None
            self._pump(endpoint_in, remaining_ms)

    def _drain(self, endpoint_in):
        """Throw away replies that arrived after we stopped waiting for them."""
        for _ in range(64):
            if not self._pump(endpoint_in, DRAIN_QUIET_MS):
                break
        self._buffers.pop(endpoint_in, None)
        self._queues.pop(endpoint_in, None)

    def _exchange(self, raw, command, timeout_ms, endpoint=EP_MAIN, after_send_s=0.0):
        """Send one request and return its reply packet, or None."""
        endpoint_in = endpoint | 0x80
        try:
            if endpoint_in in self._stale:
                self._drain(endpoint_in)
                self._stale.discard(endpoint_in)
            self._send(raw, endpoint)
            if after_send_s:
                self.clock.sleep(after_send_s)
            reply = self._wait(command, timeout_ms, endpoint_in)
        except TransportError as exc:
            self._fail("USB link error: %s" % exc)
            self.clock.sleep(T_DATA / 1000.0)
            self._buffers.pop(endpoint_in, None)        # a half-received reply is worthless now
            self._stale.add(endpoint_in)                # the request may have been carried out all the same
            try:
                self.transport.recover()                # the unit may have dropped off the bus and come back
            except TransportError:
                pass
            return None
        if reply is None:
            self._stale.add(endpoint_in)
        return reply

    def discard_stale_input(self):
        """At the start of a session: throw away answers the unit still holds from an earlier one."""
        for endpoint_in in (EP_MAIN | 0x80, EP_BRIDGE | 0x80):
            try:
                self._drain(endpoint_in)
            except TransportError as exc:
                self._fail("USB link error: %s" % exc)
        self._stale.clear()

    def forget_pending(self):
        """Drop buffered input, e.g. after the chips were reset."""
        self._buffers.clear()
        self._queues.clear()
        self._stale.clear()
        self.broadcast_seen = False

    # ---- normal firmware -----------------------------------------------------------------

    def get_status_info(self, dev=ECU, attempts=REPEAT):
        raw = packet.build(dev, GET_STATUS)
        for _ in range(attempts):
            reply = self._exchange(raw, GET_STATUS, T_DATA)
            if reply is None:
                self._fail("status: no reply")
                continue
            info = StatusInfo.parse(reply.payload)
            if info is not None:
                return info
            self._fail("status: reply could not be decoded")
        return None

    def wait_for_firmware(self, timeout_s, at_least_s=0.0):
        """After a restart: wait for the firmware to announce itself, then ask for its status.

        Like FT Manager's updater: nothing is sent until the firmware's broadcast has been heard
        (or ``timeout_s`` is over), then 300 ms pass, then the status is requested. Returns the
        status, or None if the firmware does not answer.
        """
        endpoint_in = EP_MAIN | 0x80
        started = self.clock.now()
        while True:
            waited = self.clock.now() - started
            if waited >= timeout_s or (self.broadcast_seen and waited >= at_least_s):
                break
            try:
                self._pump(endpoint_in, 100)
            except TransportError as exc:               # the unit may drop off the bus while it restarts
                self._fail("USB link error: %s" % exc)
                self.clock.sleep(T_DATA / 1000.0)
                self._buffers.pop(endpoint_in, None)
                try:
                    self.transport.recover()
                except TransportError:
                    pass
        self.clock.sleep(0.3)
        status = self.get_status_info(ECU)
        return status if status is not None and status.product_id in VALID_PRODUCT_IDS else None

    def listen_for_realtime(self, timeout_s):
        """Wait for the firmware's next real-time packet without sending anything.

        Returns its payload, or None if none came in time. A packet that was sent before this
        call does not count, whether it has been read already or is still waiting in the unit:
        it may date from before something was changed.
        """
        endpoint_in = EP_MAIN | 0x80
        self.realtime = None
        try:
            self._drain(endpoint_in)
            self.realtime = None
            deadline = self.clock.now() + timeout_s
            while self.realtime is None:
                remaining_ms = int(round((deadline - self.clock.now()) * 1000))
                if remaining_ms <= 0:
                    break
                self._pump(endpoint_in, remaining_ms)
        except TransportError as exc:
            self._fail("USB link error: %s" % exc)
        return self.realtime

    def set_enable_broadcast(self, enable):
        raw = packet.build(ECU, ENABLE_BROADCAST, b"\xff\xff" if enable else b"\x00\x00")
        problem = _refusal(self._exchange(raw, ENABLE_BROADCAST, T_DATA))
        if problem:
            self._fail("broadcast switch: " + problem)
        return problem is None

    def read_memory(self, dev, mem, index, size, progress=None):
        out = bytearray()
        pos, end, fails = index, index + size, 0
        while pos < end:
            want = min(READ_CHUNK, end - pos)
            raw = packet.build(dev, READ_MEMORY, bytes([mem]) + _be32(pos) + _be16(want))
            reply = self._exchange(raw, READ_MEMORY, T_DATA)
            data, problem = None, _refusal(reply)
            if problem is None:
                p = reply.payload
                if len(p) > 6 and p[1] == mem and int.from_bytes(p[2:6], "big") == pos and len(p) - 6 <= want:
                    data = p[6:]
                else:
                    problem = "reply does not match the request"
            if data:
                out += data
                pos += len(data)
                fails = 0
                if progress:
                    progress(size, pos - index, "read")
            else:
                self._fail("read memory %d at 0x%X: %s" % (mem, pos, problem))
                fails += 1
                if fails > REPEAT * 10:
                    raise DeviceError(self.last_error)
        return bytes(out)

    # ---- USB bridge chip (second endpoint pair) --------------------------------------------

    def boot_enter_state(self, reset, ecu, dash, usb, attempts=5):
        """Set the boot pins: which chips start in their bootloader, and whether to reset now.

        FT Manager tries up to 5 times. Each try that reaches the unit acts again, so callers
        for whom a repeated reset would be harmful pass attempts=1 and check for themselves.
        """
        raw = packet.build(USB, BOOT_ENTER_STATE, bytes([bool(reset), 0, bool(ecu), bool(dash), bool(usb)]))
        ok = False
        for _ in range(attempts):
            self.clock.sleep(0.150)
            problem = _refusal(self._exchange(raw, BOOT_ENTER_STATE, T_BRIDGE / PATIENCE, EP_BRIDGE))
            if problem is None:
                ok = True
                self.clock.sleep(2.0)
                break
            self._fail("boot pins: " + problem)
            self.clock.sleep(1.5)
        self.forget_pending()
        self._reopen()
        return ok

    def _reopen(self):
        for attempt in range(3):
            try:
                self.transport.reopen()
                return
            except TransportError as exc:
                self._fail("USB link error: %s" % exc)
                self.clock.sleep(1.5)
        raise DeviceError("could not reconnect to the ECU over USB: %s" % self.last_error)

    def boot_get_usb_status(self):
        raw = packet.build(USB, BOOT_GET_STATUS_EP2)
        for _ in range(3):
            reply = self._exchange(raw, BOOT_GET_STATUS_EP2, T_BRIDGE / PATIENCE, EP_BRIDGE)
            problem = _refusal(reply)
            if problem is None:
                return UsbStatus.parse(reply.payload)
            self._fail("USB bridge status: " + problem)
        return None

    # ---- bootloader --------------------------------------------------------------------

    def boot_get_id(self, dev, attempts=REPEAT):
        raw = packet.build(dev, BOOT_GET_ID)
        for _ in range(attempts):
            reply = self._exchange(raw, BOOT_GET_ID, T_BOOT_STATUS)
            problem = _refusal(reply)
            if problem is None:
                try:
                    return BootInfo.parse(reply.payload)
                except ValueError as exc:
                    raise DeviceError(str(exc))
            self._fail("identify %s: %s" % (bootmap.DEVICE_NAMES[dev], problem))
        return None

    def boot_erase(self, dev, ci, start, end, progress=None):
        try:
            pages = bootmap.pages_between(dev, ci, start, end)
        except ValueError as exc:
            raise DeviceError(str(exc))
        self._erase_pages(dev, ci, pages, progress)
        return True

    def _erase_pages(self, dev, ci, pages, progress=None):
        for done, page in enumerate(pages, 1):
            self._erase_page(dev, ci, page)
            if progress:
                progress(len(pages), done, "erase")
        if progress:
            progress(len(pages), len(pages), "erase")       # FT Manager reports completion once more

    def _erase_page(self, dev, ci, page):
        raw = packet.build(dev, BOOT_ERASE_PAGE, _be16(page))
        slow = ci == PIC18
        problem = "not attempted"
        for _ in range(REPEAT):
            if slow:
                self.clock.sleep(1.0)
            reply = self._exchange(raw, BOOT_ERASE_PAGE, bootmap.erase_timeout_ms(ci), after_send_s=1.0 if slow else 0.0)
            if reply is not None and slow:
                self.clock.sleep(1.0)
            problem = _refusal(reply)
            if problem is None:
                return
            self._fail("erase page %d of %s: %s" % (page, bootmap.DEVICE_NAMES[dev], problem))
        raise DeviceError(self.last_error)

    def _line(self, command, dev, ci, address, chunk):
        """One line-sized request (write, compare or both). Returns None or what went wrong."""
        raw = packet.build(dev, command, _be16((address // bootmap.line_size(ci)) & 0xFFFF) + chunk)
        slow = ci == PIC18 and command != BOOT_WRITE_COMPARE_LINE
        if slow:
            self.clock.sleep(0.3)
        problem = _refusal(self._exchange(raw, command, T_BOOT_WRITE, after_send_s=0.3 if slow else 0.0))
        if problem:
            return "%s line at 0x%X of %s: %s" % ({BOOT_WRITE_LINE: "write", BOOT_COMPARE_LINE: "compare"}.get(
                command, "write+compare"), address, bootmap.DEVICE_NAMES[dev], problem)
        return None

    @staticmethod
    def _image_base(ci, index):
        if bootmap.line_size(ci) <= 0:
            raise DeviceError("chip type %d has no known line size; refusing to write" % ci)
        return bootmap._pic32_address(index) if ci == PIC32 else index

    def _line_loop(self, command, stage, dev, ci, index, data, progress):
        index = self._image_base(ci, index)
        size, pos, fails = bootmap.line_size(ci), 0, 0
        while pos < len(data):
            chunk = data[pos:pos + size]
            problem = self._line(command, dev, ci, index + pos, chunk)
            if problem is None:
                fails = 0
                pos += len(chunk)
            else:
                self._fail(problem)
                fails += 1
                if fails > REPEAT:
                    raise DeviceError(problem)
            if progress:
                progress(len(data), pos, stage)
        return True

    def boot_write_elf(self, dev, ci, index, data, progress=None):
        return self._line_loop(BOOT_WRITE_LINE, "write", dev, ci, index, data, progress)

    def boot_compare_elf(self, dev, ci, index, data, progress=None):
        return self._line_loop(BOOT_COMPARE_LINE, "compare", dev, ci, index, data, progress)

    def boot_write_crc(self, dev, ci, index, data, progress=None):
        return self._line_loop(BOOT_WRITE_LINE, "write", dev, ci, index, data, progress)

    def _restart_after_reerase(self, dev, ci, index, pos, rounds, new_round):
        """After repeated failures FT Manager wipes the page and starts it again.

        ``rounds`` counts, per page, the runs of failures that got this far while writing the
        image. Lines that succeed in between reset FT Manager's failure count, so without a
        limit of our own a line that never programs would have its page erased for ever.
        """
        page = bootmap.get_page(dev, ci, index + pos)
        if new_round:
            if rounds.get(page, 0) >= MAX_REERASE_ROUNDS:
                raise DeviceError("the line at 0x%X of %s still does not program after %d rounds of erasing its "
                                  "page and writing it again" % (index + pos, bootmap.DEVICE_NAMES[dev],
                                                                 MAX_REERASE_ROUNDS))
            rounds[page] = rounds.get(page, 0) + 1
        self._erase_pages(dev, ci, [page])
        restart = bootmap.page_start(ci, page) - index
        if not 0 <= restart <= pos:
            # FT Manager crashes here (its page arithmetic is wrong for the USB chips);
            # the page is now blank, so the whole image has to be started over.
            raise DeviceError("page %d of %s was wiped after repeated failures; the image must be written again"
                              % (page, bootmap.DEVICE_NAMES[dev]))
        return restart

    def boot_write_compare_elf(self, dev, ci, index, data, progress=None):
        """Write with the bootloader checking each line itself (bootloaders 1.60 and later)."""
        index = self._image_base(ci, index)
        size, pos, fails, rounds = bootmap.line_size(ci), 0, 0, {}
        while pos < len(data):
            chunk = data[pos:pos + size]
            problem = self._line(BOOT_WRITE_COMPARE_LINE, dev, ci, index + pos, chunk)
            if problem is None:
                fails = 0
                pos += len(chunk)
            else:
                self._fail(problem)
                fails += 1
                if fails > REPEAT:
                    raise DeviceError(problem)
                if fails > REPEAT // 2:
                    pos = self._restart_after_reerase(dev, ci, index, pos, rounds, fails == REPEAT // 2 + 1)
            if progress:
                progress(len(data), pos, "write")
        return True

    def boot_write_elf_checked(self, dev, ci, index, data, progress=None):
        """Write each line, then ask the chip to compare it (FT Manager's BootloaderWriteELF_PIC18)."""
        index = self._image_base(ci, index)
        size, pos, fails, rounds = bootmap.line_size(ci), 0, 0, {}
        while pos < len(data):
            chunk = data[pos:pos + size]
            problem = self._line(BOOT_WRITE_LINE, dev, ci, index + pos, chunk)
            compared = False
            if problem is None:
                if dev == USB and ci == PIC18:
                    self.clock.sleep(0.1)
                problem = self._line(BOOT_COMPARE_LINE, dev, ci, index + pos, chunk)
                compared = True
            if problem is None:
                fails = 0
                pos += len(chunk)
            else:
                self._fail(problem)
                fails += 1
                if fails > REPEAT:
                    raise DeviceError(problem)
                if compared and fails > REPEAT // 2:
                    pos = self._restart_after_reerase(dev, ci, index, pos, rounds, fails == REPEAT // 2 + 1)
            if progress:
                progress(len(data), pos, "write")
        return True

    def boot_calc_range_crc(self, dev, ci, start, end):
        """Checksum the chip computes over its own flash; None if it did not answer properly."""
        raw = packet.build(dev, BOOT_CALC_RANGE_CRC, _be32(start) + _be32(end))
        reply = self._exchange(raw, BOOT_CALC_RANGE_CRC, T_BOOT_CRC)
        problem = _refusal(reply)
        if problem is None and len(reply.payload) >= 5:
            return int.from_bytes(reply.payload[1:5], "big", signed=True)
        self._fail("checksum of %s: %s" % (bootmap.DEVICE_NAMES[dev], problem or "reply too short"))
        return None

    def boot_write_memory(self, dev, ci, mem, index, data):
        raw = packet.build(dev, BOOT_WRITE_MEMORY, bytes([mem]) + _be32(index) + bytes(data))
        problem = _refusal(self._exchange(raw, BOOT_WRITE_MEMORY, T_BOOT_WRITE))
        if problem:
            self._fail("write memory %d at 0x%X: %s" % (mem, index, problem))
        return problem is None

    def boot_read_memory(self, dev, ci, mem, index, count):
        raw = packet.build(dev, BOOT_READ_MEMORY, bytes([mem]) + _be32(index) + _be16(count))
        reply = self._exchange(raw, BOOT_READ_MEMORY, T_BOOT_WRITE)
        problem = _refusal(reply)
        if problem:
            self._fail("read memory %d at 0x%X: %s" % (mem, index, problem))
            return None
        return reply.payload[6:]

    def boot_set_version(self, version, language, can=False):
        """Stamp the firmware version and language once all images are in place."""
        if not 0 <= language <= 0xFF:
            self._fail("language %r does not fit in one byte" % language)
            return False
        raw = packet.build(CAN if can else ECU, BOOT_WRITE_VERSION, bytes([language]) + _be16(version))
        for _ in range(15):
            problem = _refusal(self._exchange(raw, BOOT_WRITE_VERSION, T_BOOT_WRITE))
            if problem is None:
                return True
            self._fail("write version: " + problem)
            self.clock.sleep(1.0)
        return False

    def boot_factory_reset(self):
        """Flag the settings memory for a return to factory defaults at next start."""
        return self.boot_write_memory(ECU, PPC5644A, EXTERNAL_EEPROM, 37, b"\xff\xff")

    def boot_set_language(self, language, ft450=False):
        dev = DASH if ft450 else ECU
        value = _be16(language)
        return (self.boot_write_memory(dev, PPC5644A, EXTERNAL_EEPROM, 35, value) and
                self.boot_write_memory(dev, PPC5644A, EXTERNAL_EEPROM, 200, value))

    def boot_get_serial(self):
        data = self.boot_read_memory(ECU, PPC5644A, EXTERNAL_EEPROM, 41, 16) or b""
        text = ""
        for byte in data:
            text += chr(byte)
            if len(text) in (6, 14):
                text += "."
        return text

    def _send_only(self, raw):
        """A request that gets no reply. False if the USB link refused it."""
        try:
            self._send(raw)
            return True
        except TransportError as exc:
            self._fail("USB link error: %s" % exc)
            return False

    def boot_reset_ci(self, dev):
        return self._send_only(packet.build(dev, BOOT_RESET_CI))

    def boot_set_progress(self, dev, process, progress):
        """Tell the display chip what to show: which chip, which step, how many percent."""
        self._send_only(packet.build(DASH, BOOT_SET_PROGRESS, _be16(dev) + bytes([process & 0xFF, progress & 0xFF])))
