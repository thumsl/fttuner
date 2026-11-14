"""A virtual PowerFT ECU for rehearsing updates.

It models the three processors of an FT550-style unit (engine computer, display, USB
bridge), each with a bootloader and an application area, the boot pins the bridge
controls, the settings memory, and the unsolicited traffic of the running firmware.

What it is: a stand-in that speaks the USB protocol and keeps state, strict enough to
catch a wrong or incomplete update sequence (a processor whose bootloader rewrite is
interrupted is "bricked" for good).

What it is not: FuelTech's firmware. Images are scrambled for the real bootloaders, so the
simulator cannot run or check them. It treats the firmware file as an answer key: flash
that holds exactly the bytes of a known image reports that image's checksum and can
"start"; anything else cannot. How real bootloaders react in situations FT Manager never
creates is not known; those spots are marked ASSUMPTION below.
"""
import zlib

from .. import bootmap, model, packet
from ..bootmap import ARM, DASH, ECU, PPC5644A, PPC5645S, USB
from ..device import (ACK, BOOT_CALC_RANGE_CRC, BOOT_COMPARE_LINE, BOOT_ENTER_STATE, BOOT_ERASE_PAGE, BOOT_GET_ID,
                      BOOT_GET_STATUS_EP2, BOOT_READ_MEMORY, BOOT_RESET_CI, BOOT_SET_PROGRESS,
                      BOOT_WRITE_COMPARE_LINE, BOOT_WRITE_LINE, BOOT_WRITE_MEMORY, BOOT_WRITE_VERSION, BROADCAST,
                      DATALOGGER_FLASH, ENABLE_BROADCAST, EXTERNAL_EEPROM, GET_STATUS, INTERNAL_FLASH, NACK,
                      READ_MEMORY, REALTIME, STARTUP_BROADCAST)
from ..transport import Transport, TransportError

ERR_COMMAND_NOT_FOUND, ERR_ADDRESS_NOT_FOUND, ERR_INVALID_SIZE, ERR_INVALID_MEMORY = 2, 4, 5, 6
ERR_INVALID_POSITION, ERR_COMPARE = 8, 10

EEPROM_SIZE = 249856            # what FT Manager's backup reads: 4096 bytes of settings + 5 map slots
MAPS_START = 4096
FACTORY_RESET_FLAG = 37
SERIAL_AT = 41

# how long things take inside the virtual unit, in seconds
T_BOOT = 2.5                    # reset until the firmware answers
T_LINE = {PPC5644A: 0.004, PPC5645S: 0.004, ARM: 0.001}
T_ERASE = {PPC5644A: 1.2, PPC5645S: 1.2, ARM: 0.02}
T_CRC_PER_MB = 0.6
# A bootloader-updater program: idles first (FT Manager resets the display processor a second time
# about 2.3 s after starting its updater, so a real one cannot begin at once), then rewrites.
UPDATER_STARTS_AT, UPDATER_ERASING_UNTIL, UPDATER_WRITING_UNTIL, UPDATER_VERIFYING_UNTIL = 4.0, 6.0, 8.5, 9.5
BROADCAST_PERIOD = 0.1
STARTUP_PERIOD = 0.25
UNREAD_BACKLOG_S = 6.0          # ASSUMPTION: how much unread broadcast traffic waits for the computer
EPSILON = 1e-9
REALTIME_SIZE = 600             # long enough for every layout FT Manager 5.72 can decode

PROCESS_NAMES = {0: "working", 1: "erase", 2: "write"}


def _be16(v):
    return bytes([(v >> 8) & 0xFF, v & 0xFF])


def _be32(v):
    return (v & 0xFFFFFFFF).to_bytes(4, "big")


def _filler(n, seed):
    return bytes((i * 73 + seed * 29 + (i >> 7) * 11) & 0xFF for i in range(n))


class Image:
    """One entry of the answer key: an image some processor can hold."""

    def __init__(self, name, dev, start, data, version, boot_updater=False, crc16=0, crc32=0, crc32_inv=0,
                 crc_block=None):
        self.name, self.dev, self.start, self.data = name, dev, start, bytes(data)
        self.version, self.boot_updater = version, boot_updater
        self.crc16, self.crc32, self.crc32_inv, self.crc_block = crc16, crc32, crc32_inv, crc_block

    @property
    def end(self):
        return self.start + len(self.data) - 1

    @classmethod
    def from_file(cls, m):
        return cls(m.name, m.dev, m.start, m.data, m.version, m.boot_updater, m.crc16, m.crc32, m.crc32_inv,
                   m.crc32_block)


class Chip:
    def __init__(self, name, dev, ci, boot_version, app_start, flash_end):
        self.name, self.dev, self.ci, self.boot_version = name, dev, ci, boot_version
        self.app_start, self.flash_end = app_start, flash_end
        self.line_size = bootmap.line_size(ci)
        self.lines = {}                 # line number -> bytes written since the last erase
        self.slots = {}                 # address -> bytes written with "write memory" (USB checksum)
        self.mode = "boot"              # "app", "updater", "boot" or "dead"
        self.running = None
        self.started_at = 0.0
        self.erases = self.writes = 0

    def read(self, start, n):
        """Flash contents, or None if any part of the range is blank."""
        first, last = start // self.line_size, (start + n - 1) // self.line_size
        parts = []
        for line in range(first, last + 1):
            data = self.lines.get(line)
            if data is None or len(data) != self.line_size and line != last:
                return None
            parts.append(data)
        blob = b"".join(parts)
        offset = start - first * self.line_size
        return blob[offset:offset + n] if len(blob) >= offset + n else None

    def page_range(self, page):
        """Line numbers covered by a page, or None if the page is not part of this chip's map."""
        if self.ci in (PPC5644A, PPC5645S):
            limits = bootmap._PPC_MAP
            if not 0 <= page < len(limits):
                return None
            lo = limits[page]
            hi = limits[page + 1] if page + 1 < len(limits) else lo
        else:
            lo, hi = page * 2048, (page + 1) * 2048
            if lo < self.app_start or hi > self.flash_end:
                return None
        return range(lo // self.line_size, hi // self.line_size)

    def written_bytes(self):
        return sum(len(v) for v in self.lines.values())


class Screen:
    """What the unit's display shows, as far as the simulation knows."""

    def __init__(self, mode, target=None, step=None, percent=None):
        self.mode, self.target, self.step, self.percent = mode, target, step, percent


class VirtualEcu:
    def __init__(self, clock, catalog=(), product_id=550, product_var=0, version=55000, compat=170, language=1,
                 serial="550123A00456B0789", ecu_boot=198, dash_boot=198, usb_version=240, usb_boot=235,
                 ft_class=model.FT550_CLASS, time_scale=1.0, usb_voltage_raw=620, display=True, active_map=0,
                 realtime_layout=14):
        self.clock = clock
        self.active_map = active_map            # map slot in use, counted from 0
        self.realtime_layout = realtime_layout  # layout version of the real-time packets; None: none are sent
        self.has_display = display      # False models a LITE unit: no display processor at all
        self.usb_voltage_raw = usb_voltage_raw      # 620 reads as about 4.96 V
        self.time_scale = time_scale    # < 1 makes the unit faster than a real one
        self.product_id, self.product_var, self.compat, self.ft_class = product_id, product_var, compat, ft_class
        self.version, self.language, self.serial = version, language, serial
        self.powered = True
        self.pins = {ECU: False, DASH: False, USB: False}
        self.broadcast_enabled = True
        self.maps_were_reset = False
        self.bricked = []
        self.events = []                # (time, text): what happened inside, for the status view
        self.requests = 0
        self.progress = None            # last (dev, process, percent) the display was sent
        # --- things that can be made to go wrong, for rehearsing failures
        self.faults = []                # see inject()
        self._seen = {}
        self.power_cut_at_request = None
        self.power_cut_at_time = None
        self.updater_result = model.UPDATER_FINISHED_SUCCESS    # what bootloader-updater programs end with
        self.boot_seconds = T_BOOT              # how long the firmware takes to answer after a restart
        self.reported_version = None            # make the firmware report another version than was stamped
        self.reported_bridge_version = None     # likewise for the USB bridge's firmware
        # Engine/display updaters may stop answering once finished (FT Manager allows for that);
        # the bridge's cannot, because FT Manager waits for its "finished" without limit.
        self.updater_quiet_when_done = False
        self.bridge_bootloader_reports_status = True    # see the ASSUMPTION in _bridge_request
        self.updater_pace = 1.0                 # > 1: bootloader-updater programs take that many times longer
        # Things nobody outside FuelTech knows about real bootloader-updater programs; see docs, section 8
        self.updater_idle_s = UPDATER_STARTS_AT     # how long one waits before it begins to rewrite
        self.updater_quiet_first_s = 0.0            # > 0: it answers status requests only after running this long
        self.updater_quiet_while_rewriting = False  # True: no status answers while it erases or writes
        self.bridge_updater_forwards = True         # a bridge running its updater program passes traffic on
        self.catalog = []
        self.chips = {
            ECU: Chip("ECU", ECU, PPC5644A, ecu_boot, 0x10000, 0x400000),
            DASH: Chip("DASH", DASH, PPC5645S, dash_boot, 0x10000, 0x200000),
            USB: Chip("USB", USB, ARM, usb_boot, 0x6800, 0x20000),
        }
        self.eeprom = bytearray(_filler(EEPROM_SIZE, 5))
        self.eeprom[35:37] = _be16(language)
        self.eeprom[FACTORY_RESET_FLAG:FACTORY_RESET_FLAG + 2] = b"\x00\x00"
        self.eeprom[SERIAL_AT:SERIAL_AT + 17] = serial.encode("ascii")
        self.eeprom[200:202] = _be16(language)
        self._assembly = {}
        self._pending = {0x81: [], 0x82: []}        # [(due time, bytes)]
        self._busy_until = 0.0
        self._last_broadcast = clock.now()
        for firmware in catalog:
            self.add_firmware(firmware)
        self._install_factory_firmware(version, usb_version)
        if not display:
            absent = self.chips[DASH]
            absent.lines.clear()
            absent.mode, absent.boot_version = "absent", 0
        for chip in self.chips.values():
            self._start(chip, quiet=True)
            chip.started_at = clock.now() - 3600     # has been running for a while

    # ---- setup -------------------------------------------------------------------------

    def add_firmware(self, firmware):
        """Teach the unit about the images of a firmware file (extends the answer key)."""
        for m in firmware.files:
            if m.dev in self.chips:
                self.catalog.append(Image.from_file(m))

    def _install_factory_firmware(self, version, usb_version):
        for dev, size, ver, seed in ((ECU, 8192, version, 41), (DASH, 8192, version, 42), (USB, 2048, usb_version, 43)):
            chip = self.chips[dev]
            img = Image("factory " + chip.name, dev, chip.app_start, _filler(size, seed), ver, crc16=0x4000 + seed,
                        crc32=0x7000000 + seed, crc32_inv=0x7100000 + seed, crc_block=_filler(1024, seed + 50))
            self.catalog.append(img)
            for off in range(0, size, chip.line_size):
                chip.lines[(img.start + off) // chip.line_size] = img.data[off:off + chip.line_size]
            self._stamp(chip, img)

    def _stamp(self, chip, img):
        """Put an image's checksum where the bootloader looks for it."""
        slot = bootmap.crc_index(chip.ci, chip.boot_version)
        if chip.ci == ARM:
            chip.slots[slot] = _be16(img.crc16)
        else:
            chip.lines[slot // chip.line_size] = img.crc_block

    def inject(self, action, command, dev, nth=1):
        """Make the nth request of a kind go wrong.

        lose-request: it never arrives.        lose-reply: it is carried out, the answer is lost.
        refuse: answered with "busy".          wrong-checksum: a checksum request gets a wrong number.
        bad-write: the line is programmed with a flipped bit and reported as not matching.
        """
        if action not in ("lose-request", "lose-reply", "refuse", "wrong-checksum", "bad-write"):
            raise ValueError("unknown fault %r" % action)
        self.faults.append((command, dev, nth, action))

    def _fault(self, dev, command):
        key = (command, dev)
        self._seen[key] = self._seen.get(key, 0) + 1
        for c, d, nth, action in self.faults:
            if (c, d, nth) == (command, dev, self._seen[key]):
                return action
        return None

    def chip(self, dev):
        self._tick()                    # bring time-dependent state (a running updater) up to date
        return self.chips[dev]

    @property
    def serial_text(self):
        return self.serial[:6] + "." + self.serial[6:13] + "." + self.serial[13:]

    def _log(self, text):
        self.events.append((self.clock.now(), text))
        del self.events[:-400]

    # ---- life cycle of a processor ---------------------------------------------------------

    def _valid_image(self, chip):
        """The known image this chip holds completely, with its checksum in place; else None."""
        slot = bootmap.crc_index(chip.ci, chip.boot_version)
        for img in self.catalog:
            if img.dev != chip.dev:
                continue
            if chip.ci == ARM:
                stamped = chip.slots.get(slot) == _be16(img.crc16)
            else:
                stamped = img.crc_block is not None and chip.lines.get(slot // chip.line_size) == img.crc_block
            if stamped and chip.lines.get(img.start // chip.line_size) == img.data[:chip.line_size] and \
                    chip.read(img.start, len(img.data)) == img.data:
                return img
        return None

    def _updater_phase(self, chip, at=None):
        """Where a bootloader-updater program is in its work (now, or at an earlier moment)."""
        if chip.mode != "updater":
            return None
        if chip.boot_version >= chip.running.version:
            return model.UPDATER_FINISHED_SUCCESS
        elapsed = ((self.clock.now() if at is None else at) - chip.started_at) / (self.time_scale * self.updater_pace)
        elapsed -= self.updater_idle_s - UPDATER_STARTS_AT
        if elapsed < UPDATER_STARTS_AT:
            return model.UPDATER_VERIFYING          # checking what is installed; nothing touched yet
        if elapsed < UPDATER_ERASING_UNTIL:
            return model.UPDATER_ERASING
        if elapsed < UPDATER_WRITING_UNTIL:
            return model.UPDATER_WRITING
        if elapsed < UPDATER_VERIFYING_UNTIL:
            return model.UPDATER_VERIFYING
        if self.updater_result != model.UPDATER_FINISHED_SUCCESS:
            return self.updater_result
        chip.boot_version = chip.running.version
        self._log("%s: bootloader rewritten, now %s" % (chip.name, model.version_text(chip.boot_version)))
        return model.UPDATER_FINISHED_SUCCESS

    def _tick(self):
        if self.power_cut_at_time is not None and self.clock.now() >= self.power_cut_at_time:
            at, self.power_cut_at_time = self.power_cut_at_time, None
            self.power_off(at)
        for chip in self.chips.values():
            self._updater_phase(chip)

    def _interrupt(self, chip, why, at=None):
        """A reset or power cut hits this chip. Fatal while its bootloader is being rewritten."""
        if chip.mode == "absent":
            return False
        if self._updater_phase(chip, at) in (model.UPDATER_ERASING, model.UPDATER_WRITING):
            chip.mode, chip.running = "dead", None
            self.bricked.append(chip.name)
            self._log("%s: BRICKED - %s while its bootloader was being rewritten" % (chip.name, why))
            return False
        return chip.mode != "dead"

    def _start(self, chip, quiet=False):
        """Let the chip run whatever it holds, the way its bootloader would decide."""
        if chip.mode == "absent":
            return
        img = self._valid_image(chip)
        chip.started_at = self.clock.now()
        if img is None:
            chip.mode, chip.running = "boot", None
            if not quiet:
                self._log("%s: no complete firmware, staying in bootloader" % chip.name)
            return
        chip.running = img
        chip.mode = "updater" if img.boot_updater else "app"
        if chip.dev == ECU and chip.mode == "app":
            self.broadcast_enabled = True       # FT Manager waits for the broadcast after a restart without asking
        if chip.dev == ECU and chip.mode == "app" and self.eeprom[FACTORY_RESET_FLAG:FACTORY_RESET_FLAG + 2] == b"\xff\xff":
            self.eeprom[MAPS_START:] = b"\xff" * (EEPROM_SIZE - MAPS_START)
            self.eeprom[FACTORY_RESET_FLAG:FACTORY_RESET_FLAG + 2] = b"\x00\x00"
            self.maps_were_reset = True
            self._log("ECU: factory reset requested - maps wiped")
        if not quiet:
            self._log("%s: started %s (%s)" % (chip.name, img.name, model.version_text(img.version)))

    def _restart(self, chip, why="reset"):
        if not self._interrupt(chip, why):
            return
        if self.pins[chip.dev]:
            chip.mode, chip.running = "boot", None
            chip.started_at = self.clock.now()
            self._log("%s: in bootloader" % chip.name)
        else:
            self._start(chip)

    def power_off(self, at=None):
        if not self.powered:
            return
        for chip in self.chips.values():
            self._interrupt(chip, "power cut", at)
        self.powered = False
        self._log("power off")

    def power_on(self):
        self.powered = True
        self.pins = {ECU: False, DASH: False, USB: False}
        self.progress = None
        self._assembly.clear()
        self._pending = {0x81: [], 0x82: []}
        self._busy_until = self.clock.now()
        self._last_broadcast = self.clock.now()
        self.broadcast_enabled = True
        self._log("power on")
        for chip in self.chips.values():
            if chip.mode not in ("dead", "absent"):
                self._start(chip)

    def _bridge_passes_traffic(self):
        mode = self.chips[USB].mode
        return mode == "app" or (mode == "updater" and self.bridge_updater_forwards)

    def _firmware_up(self):
        ecu = self.chips[ECU]
        return self.powered and ecu.mode == "app" and self.clock.now() - ecu.started_at >= self.boot_seconds * self.time_scale

    # ---- what the display shows --------------------------------------------------------------

    def screen(self):
        self._tick()
        dash = self.chips[DASH]
        if dash.mode == "absent":
            return Screen("none")
        if not self.powered or dash.mode == "dead":
            return Screen("dark")
        if dash.mode == "updater":
            return Screen("bootloader-update")
        if dash.mode == "app":
            booted = self.clock.now() - dash.started_at >= self.boot_seconds * self.time_scale
            return Screen("dashboard" if booted else "starting")
        if self.progress is None:
            return Screen("update")
        dev, process, percent = self.progress
        return Screen("update", bootmap.DEVICE_NAMES[dev] if dev < 5 else "?", PROCESS_NAMES.get(process, "working"),
                      percent)

    # ---- USB side ------------------------------------------------------------------------

    def write(self, endpoint, data):
        if not self.powered or self.chips[USB].mode == "dead":
            return
        self._tick()
        buffer = self._assembly.setdefault(endpoint, bytearray())
        buffer += data
        for request in packet.extract(buffer):
            self.requests += 1
            if self.power_cut_at_request is not None and self.requests > self.power_cut_at_request:
                self.power_cut_at_request = None
                self.power_off()
                return
            dev = request.flags & 0x07
            fault = self._fault(dev, request.command)
            if fault == "lose-request":
                continue
            handler = self._bridge_request if endpoint == 0x02 else self._main_request
            if fault == "refuse":
                answer = (bytes([NACK, 7]), 0.003)
            elif fault == "bad-write":
                answer = self._bad_write(dev, request.payload)
            else:
                answer = handler(dev, request.command, request.payload)
            if answer is None or fault == "lose-reply":
                continue
            payload, seconds = answer
            if fault == "wrong-checksum" and payload[:1] == bytes([ACK]):
                payload = bytes([ACK]) + _be32(int.from_bytes(payload[1:5], "big") ^ 0x00010001)
            reply = self._frame(dev, request.command, payload)
            self._busy_until = max(self._busy_until, self.clock.now()) + seconds * self.time_scale
            self._pending[endpoint | 0x80].append((self._busy_until, reply))

    def _bad_write(self, dev, payload):
        """A programming error: the line ends up with a wrong bit and the bootloader notices."""
        chip = self.chips.get(dev)
        if chip is None or chip.mode != "boot" or len(payload) < 3:
            return None
        line = int.from_bytes(payload[:2], "big")
        chip.lines[line] = bytes([payload[2] ^ 0x04]) + payload[3:]
        self._log("%s: line %d programmed wrongly" % (chip.name, line))
        return bytes([NACK, ERR_COMPARE]) + payload[:2], T_LINE[chip.ci]

    @staticmethod
    def _frame(dev, command, payload):
        raw = bytearray(packet.build(dev, command, payload))
        raw[3] |= 0x80
        body = bytes(raw[1:-2])
        crc = packet.crc_kermit(body)
        return bytes([packet.SYNC]) + body + bytes([crc & 0xFF, crc >> 8])

    def _unsolicited(self):
        """Queue what the running firmware has sent on its own up to now.

        Returns the time its next packet is due, or None while it is not sending any.
        """
        now = self.clock.now()
        ecu = self.chips[ECU]
        if not self.powered or ecu.mode != "app" or not self._bridge_passes_traffic():
            self._last_broadcast = now
            return None
        booting_until = ecu.started_at + self.boot_seconds * self.time_scale
        t = max(self._last_broadcast, ecu.started_at, now - UNREAD_BACKLOG_S)
        if t >= booting_until and not self.broadcast_enabled:
            self._last_broadcast = now
            return None
        while True:
            period = STARTUP_PERIOD if t < booting_until else BROADCAST_PERIOD
            if t + period > now + EPSILON:
                break
            t += period
            if t <= booting_until:
                self._pending[0x81].append((t, self._frame(ECU, STARTUP_BROADCAST, b"\x00\x01")))
            elif self.broadcast_enabled:
                self._pending[0x81].append((t, self._frame(ECU, BROADCAST, _filler(32, int(t * 10) & 0xFF))))
                if self.realtime_layout is not None:
                    self._pending[0x81].append((t, self._frame(ECU, REALTIME, self._realtime())))
        self._last_broadcast = t
        self._pending[0x81].sort(key=lambda item: item[0])
        return t + period

    def _realtime(self):
        """One real-time packet. FT Manager takes the active map slot from these.

        ASSUMPTION: the firmware sends them unasked along with its broadcast (FT Manager never
        requests one), and stops when the broadcast is switched off. Everything in the packet
        except layout version, active slot and compatibility version is filler.
        """
        body = bytearray(_filler(REALTIME_SIZE, 77))
        body[0:2] = _be16(self.realtime_layout)
        offset = model.ACTIVE_MAP_OFFSET.get(self.realtime_layout)
        if offset is not None:
            body[offset:offset + 4] = _be16(self.active_map) + _be16(self.compat)
        else:
            # a layout from the future: wherever its fields are, the place where the oldest layout
            # keeps the slot (which FT Manager falls back to) reads as "slot 1"
            body[22:24] = _be16(0)
        return bytes(body)

    def read(self, endpoint, timeout_ms):
        deadline = self.clock.now() + timeout_ms / 1000.0
        queue = self._pending.setdefault(endpoint, [])
        while True:
            now = self.clock.now()
            next_unsolicited = self._unsolicited() if endpoint == 0x81 else None
            if queue and queue[0][0] <= now + EPSILON:
                out = bytearray()
                while queue and queue[0][0] <= now + EPSILON and len(out) < 4096:
                    out += queue.pop(0)[1]
                return bytes(out)
            upcoming = [t for t in (queue[0][0] if queue else None, next_unsolicited) if t is not None and t <= deadline]
            if not upcoming:
                if deadline > now:
                    self.clock.sleep(deadline - now)
                return b""
            self.clock.sleep(min(upcoming) - now)

    def reconnect(self):
        if not self.powered or self.chips[USB].mode == "dead":
            raise TransportError("no FuelTech device on the USB bus")

    # ---- requests on the bridge's own endpoint pair -------------------------------------------

    def _bridge_request(self, dev, command, payload):
        usb = self.chips[USB]
        if command == BOOT_ENTER_STATE and len(payload) >= 5:
            reset, _, boot_ecu, boot_dash, boot_usb = (bool(b) for b in payload[:5])
            self.pins[ECU], self.pins[DASH] = boot_ecu, boot_dash
            self._log("boot pins: reset=%d ECU=%d DASH=%d USB=%d" % (reset, boot_ecu, boot_dash, boot_usb))
            if boot_usb != self.pins[USB] or (boot_usb and usb.mode != "boot"):
                self.pins[USB] = boot_usb
                self._restart(usb, "mode switch")
            if reset:
                self.progress = None
                self._restart(self.chips[ECU])
                self._restart(self.chips[DASH])
                self._last_broadcast = self.clock.now()
            return (bytes([ACK]), 0.005) if usb.mode != "dead" else None
        if command == BOOT_GET_STATUS_EP2:
            # ASSUMPTION: the bridge's bootloader answers this too, reporting firmware version 0.
            # (FT Manager could not repair a bridge without firmware otherwise.)
            if usb.mode == "boot" and not self.bridge_bootloader_reports_status:
                return None
            version = usb.running.version if usb.mode in ("app", "updater") else 0
            if usb.mode == "app" and self.reported_bridge_version is not None:
                version = self.reported_bridge_version
            return (bytes([ACK]) + _be16(version) + _be16(self.usb_voltage_raw) + bytes([model.USB_ARM]) +
                    _be16(usb.boot_version)), 0.003
        return bytes([NACK, ERR_COMMAND_NOT_FOUND]), 0.002

    # ---- requests on the main endpoint pair -----------------------------------------------

    def _main_request(self, dev, command, payload):
        usb = self.chips[USB]
        if dev == USB:
            chip = usb
        elif not self._bridge_passes_traffic() or dev not in self.chips:
            return None                 # ASSUMPTION: the bridge forwards nothing while in its own bootloader
        else:
            chip = self.chips[dev]
        if chip.mode in ("dead", "absent"):
            return None
        if command == GET_STATUS:
            return self._status(chip)
        if chip.mode == "boot":
            return self._bootloader_request(chip, command, payload)
        if chip.dev == ECU and self._firmware_up():
            return self._firmware_request(command, payload)
        return None

    def _status(self, chip):
        if chip.mode == "updater":
            phase = self._updater_phase(chip)
            if self.updater_quiet_when_done and chip.dev != USB and phase not in (
                    model.UPDATER_ERASING, model.UPDATER_WRITING, model.UPDATER_VERIFYING):
                return None
            if (self.clock.now() - chip.started_at) / self.time_scale < self.updater_quiet_first_s:
                return None
            if self.updater_quiet_while_rewriting and phase in (model.UPDATER_ERASING, model.UPDATER_WRITING):
                return None
            # FT Manager takes product and language from such a reply when nothing else answers
            body = (_be16(0) * 4 + _be16(self.chips[ECU].boot_version) + _be16(self.chips[DASH].boot_version) +
                    _be16(self.product_id) + _be16(self.language) + _be16(0) * 2 + self.serial.encode("ascii") +
                    _be16(0) * 2 + _be32(0) * 2 + bytes([self._updater_phase(chip)]) + _be16(0) * 4)
            return body, 0.004
        if chip.dev != ECU or not self._firmware_up():
            return None
        ecu, dash = self.chips[ECU], self.chips[DASH]
        ui = dash.running if dash.mode == "app" else None
        version = self.version if self.reported_version is None else self.reported_version
        body = (_be16(self.compat) + _be16(version) + _be16(ecu.running.version) +
                _be16(ui.version if ui else 0) + _be16(ecu.boot_version) + _be16(dash.boot_version) +
                _be16(self.product_id) + _be16(self.language) + _be16(3) + _be16(3) + self.serial.encode("ascii") +
                _be16(self.product_var) + _be16(1) + _be32(ecu.running.crc32) +
                _be32(ui.crc32_inv if ui else 0) + bytes([model.UPDATER_OFF]) + _be16(self.version) * 2 + _be16(0) +
                _be16(self.version))
        return body, 0.004

    def _firmware_request(self, command, payload):
        if command == ENABLE_BROADCAST and len(payload) == 2:
            self.broadcast_enabled = payload != b"\x00\x00"
            return bytes([ACK]), 0.003
        if command == READ_MEMORY and len(payload) == 7:
            mem, index, count = payload[0], int.from_bytes(payload[1:5], "big"), int.from_bytes(payload[5:7], "big")
            if mem == EXTERNAL_EEPROM:
                source = self.eeprom
            elif mem == DATALOGGER_FLASH:
                source = None
            else:
                return bytes([NACK, ERR_INVALID_MEMORY]), 0.003
            size = len(source) if source is not None else 65534 * 256
            if count == 0 or count > 4096 or index + count > size:
                return bytes([NACK, ERR_ADDRESS_NOT_FOUND]), 0.003
            data = bytes(source[index:index + count]) if source is not None else bytes(count)
            return bytes([ACK, mem]) + _be32(index) + data, 0.006
        return bytes([NACK, ERR_COMMAND_NOT_FOUND]), 0.003

    def _identity(self, chip):
        body = (bytes([ACK]) + _be16(chip.ci) + _be16(chip.boot_version) + _be16(8) +
                _be16((chip.flash_end - chip.app_start) // chip.line_size) + _be16(chip.line_size) + bytes(range(1, 9)))
        if chip.boot_version >= 160:
            body += (bytes([self.language & 0xFF]) + _be16(self.version) + _be16(3) + _be16(self.product_id) +
                     _be16(self.product_var) + self.serial.encode("ascii"))
        if chip.boot_version >= 161:
            body += _be16(2)
        if chip.boot_version >= 190:
            body += bytes([self.ft_class])
        return body

    def _bootloader_request(self, chip, command, payload):
        nack = lambda code, extra=b"": (bytes([NACK, code]) + extra, 0.003)
        if command == BOOT_GET_ID:
            return self._identity(chip), 0.003
        if command == BOOT_ERASE_PAGE and len(payload) == 2:
            page = int.from_bytes(payload, "big")
            lines = chip.page_range(page)
            if lines is None:
                return nack(ERR_INVALID_POSITION)
            for line in [n for n in chip.lines if n in lines]:
                del chip.lines[line]
            chip.erases += 1
            self._log("%s: page %d erased" % (chip.name, page))
            return bytes([ACK]), T_ERASE[chip.ci]
        if command in (BOOT_WRITE_LINE, BOOT_COMPARE_LINE, BOOT_WRITE_COMPARE_LINE) and len(payload) > 2:
            line, data = int.from_bytes(payload[:2], "big"), payload[2:]
            address = line * chip.line_size
            if len(data) > chip.line_size:
                return nack(ERR_INVALID_SIZE)
            if address < chip.app_start or address + len(data) > chip.flash_end:
                return nack(ERR_INVALID_POSITION)
            stored = chip.lines.get(line)
            if command == BOOT_COMPARE_LINE:
                return (bytes([ACK]), 0.002) if stored == data else nack(ERR_COMPARE)
            if stored is None:
                chip.lines[line] = data
                chip.writes += 1
            elif stored != data:        # flash can only be programmed once per erase
                return nack(ERR_COMPARE, payload[:2] if command == BOOT_WRITE_COMPARE_LINE else b"")
            return bytes([ACK]), T_LINE[chip.ci]
        if command == BOOT_CALC_RANGE_CRC and len(payload) == 8:
            start, end = int.from_bytes(payload[:4], "big"), int.from_bytes(payload[4:], "big")
            if end < start or start < chip.app_start or end >= chip.flash_end:
                return nack(ERR_ADDRESS_NOT_FOUND)
            return bytes([ACK]) + _be32(self._checksum(chip, start, end)), T_CRC_PER_MB * (end - start + 1) / 1e6
        if command == BOOT_WRITE_MEMORY and len(payload) > 5:
            mem, index, data = payload[0], int.from_bytes(payload[1:5], "big"), payload[5:]
            if mem == EXTERNAL_EEPROM and chip.dev in (ECU, DASH) and index + len(data) <= EEPROM_SIZE:
                self.eeprom[index:index + len(data)] = data
                return bytes([ACK]), 0.005
            if mem == INTERNAL_FLASH and chip.ci == ARM and chip.app_start <= index < chip.flash_end:
                chip.slots[index] = data
                return bytes([ACK]), 0.005
            return nack(ERR_INVALID_MEMORY)
        if command == BOOT_READ_MEMORY and len(payload) == 7:
            mem, index, count = payload[0], int.from_bytes(payload[1:5], "big"), int.from_bytes(payload[5:7], "big")
            if mem != EXTERNAL_EEPROM or chip.dev != ECU or index + count > EEPROM_SIZE:
                return nack(ERR_INVALID_MEMORY)
            return bytes([ACK, mem]) + _be32(index) + bytes(self.eeprom[index:index + count]), 0.005
        if command == BOOT_WRITE_VERSION and len(payload) == 3 and chip.dev == ECU:
            self.language, self.version = payload[0], int.from_bytes(payload[1:], "big")
            self.eeprom[35:37] = self.eeprom[200:202] = _be16(self.language)
            self._log("ECU: version stamped %s, language %s" % (model.version_text(self.version),
                                                                 model.LANGUAGES.get(self.language, "?")))
            return bytes([ACK]), 0.01
        if command == BOOT_SET_PROGRESS and len(payload) == 4 and chip.dev == DASH:
            if chip.boot_version >= 160:
                self.progress = (int.from_bytes(payload[:2], "big"), payload[2], payload[3])
            return None
        if command == BOOT_RESET_CI:
            return None
        return nack(ERR_COMMAND_NOT_FOUND)

    def _checksum(self, chip, start, end):
        """The answer key: flash holding exactly a known image yields that image's checksum."""
        content = chip.read(start, end - start + 1)
        if content is not None:
            for img in self.catalog:
                if img.dev == chip.dev and img.start == start and img.data == content:
                    if chip.ci == ARM:
                        return img.crc16
                    inverted = chip.dev == DASH or self.ft_class == model.FT450_CLASS
                    return img.crc32_inv if inverted else img.crc32
        return (zlib.crc32(content if content is not None else b"blank") ^ 0x5A5A5A5A) & 0x7FFFFFFF | 0x40000000


class SimTransport(Transport):
    """USB link to a VirtualEcu."""

    def __init__(self, ecu, unplug_after=None):
        self.ecu = ecu
        self.unplug_after = unplug_after        # pull the cable after this many requests (for rehearsing)

    def _check(self):
        if self.unplug_after is not None and self.ecu.requests >= self.unplug_after:
            raise TransportError("USB cable unplugged")

    def write(self, endpoint, data, timeout_ms=1000):
        self._check()
        self.ecu.write(endpoint, data)

    def read(self, endpoint, timeout_ms):
        self._check()
        return self.ecu.read(endpoint, timeout_ms)

    def reopen(self):
        self._check()
        self.ecu.reconnect()

    def reset_device(self):
        pass

    def close(self):
        pass
