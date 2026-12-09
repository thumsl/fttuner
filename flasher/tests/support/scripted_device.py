"""A protocol-level fake FuelTech device for tests.

It understands just enough of the 0xAA packet framing to split what the host writes into
requests, answers each one with a canned reply, and records every USB OUT transfer exactly
as it arrived. It keeps no ECU state: it exists so that the bytes written by ftflash can be
compared one to one with those FuelTech's own code writes for the same calls (that comparison
needs FuelTech's code and is kept in a private lab, out of this repository).

The framing and CRC here are written out independently of the ftflash package on purpose.
"""
import threading

ACK, NACK = 0x06, 0x15

# Commands the fake answers. Anything else is silently ignored, like a real device would
# ignore a request it does not implement.
CMD_GET_STATUS = 0
CMD_ENABLE_BROADCAST = 271
CMD_READ_MEMORY = 768
CMD_WRITE_MEMORY = 769
CMD_BOOT_GET_ID = 3840
CMD_BOOT_ERASE_PAGE = 3841
CMD_BOOT_WRITE_LINE = 3842
CMD_BOOT_COMPARE_LINE = 3843
CMD_BOOT_RESET_CI = 3844
CMD_BOOT_ENTER_STATE = 3845
CMD_BOOT_WRITE_COMPARE_LINE = 3847
CMD_BOOT_READ_MEMORY = 3848
CMD_BOOT_WRITE_MEMORY = 3849
CMD_BOOT_CALC_CRC = 3851
CMD_BOOT_WRITE_VERSION = 3852
CMD_BOOT_GET_STATUS_EP2 = 3854
CMD_BOOT_SET_PROGRESS = 3855

SILENT = {CMD_BOOT_RESET_CI, CMD_BOOT_SET_PROGRESS}

DEFAULT_CONFIG = {
    # per device type (1 = ECU, 2 = DASH, 3 = USB): what BootloaderGetID reports
    "boot": {
        "1": {"ci": 1, "boot_version": 198, "pages": 7, "lines": 4096, "line_size": 1024,
              "password": "0102030405060708", "language": 1, "version_main": 57200, "hardware": 3,
              "product_id": 550, "product_var": 0, "serial": "12345678901234567", "version_ci": 2,
              "ft_class": 4},
        "2": {"ci": 3, "boot_version": 198, "pages": 6, "lines": 2048, "line_size": 1024,
              "password": "1112131415161718", "language": 1, "version_main": 57200, "hardware": 3,
              "product_id": 550, "product_var": 0, "serial": "12345678901234567", "version_ci": 2,
              "ft_class": 4},
        "3": {"ci": 5, "boot_version": 235, "pages": 64, "lines": 2048, "line_size": 64,
              "password": "2122232425262728", "language": 1, "version_main": 240, "hardware": 1,
              "product_id": 550, "product_var": 0, "serial": "12345678901234567", "version_ci": 0,
              "ft_class": 4},
    },
    # what GetStatusInfo reports while the normal firmware is running
    "status": {"compat": 190, "general": 55000, "ecu": 55000, "ui": 55000, "boot_ecu": 198,
               "boot_ui": 198, "product_id": 550, "language": 1, "hw_ecu": 3, "hw_ui": 3,
               "serial": "12345678901234567", "product_var": 0, "memory_var": 1,
               "crc_ecu": 0x11223344, "crc_ui": 0x55667788, "updater_state": 0,
               "fw_first": 50000, "fw_conv": 55000, "fw_beta": 0, "fw_factdef": 55000},
    # what the USB bridge chip reports on the second endpoint pair
    "usb_status": {"version": 240, "voltage_raw": 620, "processor": 1, "boot_version": 235},
    "crc": 0x1A2B3C4D,          # reply to BootloaderCalculateRangeCRC
    "memory_fill": 0xA5,        # byte used to fill Read_Memory replies (xor'd with the offset)
}


def crc_kermit(data):
    """CRC-16/KERMIT, bit by bit (poly 0x8408 reflected, init 0)."""
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return crc


def be16(v):
    return bytes([(v >> 8) & 0xFF, v & 0xFF])


def be32(v):
    return bytes([(v >> 24) & 0xFF, (v >> 16) & 0xFF, (v >> 8) & 0xFF, v & 0xFF])


def frame(flags, command, payload, response=True):
    body = bytes(flags) + bytes([(command >> 8) | (0x80 if response else 0), command & 0xFF]) + be16(len(payload)) + bytes(payload)
    crc = crc_kermit(body)
    return b"\xAA" + body + bytes([crc & 0xFF, crc >> 8])


class ScriptedDevice:
    """Fake device. ``plan`` is a list of faults: {"cmd": int, "nth": int, "action": ...}.

    Actions: "drop" (no reply), "nack" (with "code"), "badcrc" (reply with a broken CRC),
    "payload" (reply with the given hex payload instead of the canned one).
    ``nth`` counts requests of that command starting at 1.
    """

    def __init__(self, config=None, plan=None):
        self.config = merged(DEFAULT_CONFIG, config or {})
        self.plan = list(plan or [])
        self.transfers = []                 # [(endpoint, bytes)] every OUT transfer, in order
        self.requests = []                  # [(endpoint, flags, command, payload)]
        self.events = []                    # transfers plus ("note", text) markers, in order
        self._assembly = {0x01: bytearray(), 0x02: bytearray()}
        self._pending = {0x81: bytearray(), 0x82: bytearray()}
        self._seen = {}
        self._lock = threading.Condition()

    # ---- host side -------------------------------------------------------------------

    def write(self, endpoint, data):
        data = bytes(data)
        with self._lock:
            self.transfers.append((endpoint, data))
            self.events.append(("out", endpoint, data))
            buf = self._assembly.setdefault(endpoint, bytearray())
            buf += data
            for flags, command, payload in self._extract(buf):
                self.requests.append((endpoint, flags, command, payload))
                reply = self._reply(endpoint, flags, command, payload)
                if reply:
                    self._pending[endpoint | 0x80] += reply
            self._lock.notify_all()
        return len(data)

    def read(self, endpoint, timeout_ms=0, maxlen=4096):
        with self._lock:
            q = self._pending.setdefault(endpoint, bytearray())
            if not q and timeout_ms > 0:
                self._lock.wait(timeout_ms / 1000.0)
            out = bytes(q[:maxlen])
            del q[:maxlen]
            return out

    def note(self, text):
        with self._lock:
            self.events.append(("note", text))

    def trace_by_call(self):
        """Split the recorded OUT transfers at 'call N ...' notes -> list of [(ep, hex), ...]."""
        calls, current = [], None
        for ev in self.events:
            if ev[0] == "note":
                if ev[1].startswith("call "):
                    current = []
                    calls.append(current)
                elif ev[1] == "end":
                    current = None
            elif current is not None:
                current.append([ev[1], ev[2].hex()])
        return calls

    # ---- device side -----------------------------------------------------------------

    @staticmethod
    def _extract(buf):
        out = []
        while buf:
            start = buf.find(b"\xAA")
            if start < 0:
                del buf[:]
                break
            if start:
                del buf[:start]
            if len(buf) < 7:
                break
            size = (buf[5] << 8) | buf[6]
            total = 7 + size + 2
            if len(buf) < total:
                break
            packet = bytes(buf[:total])
            if crc_kermit(packet[1:]) != 0:
                del buf[:1]
                continue
            del buf[:total]
            out.append((packet[1:3], ((packet[3] & 0x7F) << 8) | packet[4], packet[7:7 + size]))
        return out

    def _fault(self, command):
        n = self._seen[command] = self._seen.get(command, 0) + 1
        for rule in self.plan:
            if rule["cmd"] == command and rule.get("nth", 1) == n:
                return rule
        return None

    def _reply(self, endpoint, flags, command, payload):
        fault = self._fault(command)
        if fault and fault["action"] == "drop":
            return b""
        if command in SILENT:
            return b""
        if fault and fault["action"] == "nack":
            body = bytes([NACK, fault.get("code", 11)]) + bytes.fromhex(fault.get("extra", ""))
        elif fault and fault["action"] == "payload":
            body = bytes.fromhex(fault["hex"])
        else:
            body = self._canned(endpoint, flags, command, payload)
            if body is None:
                return b""
        packet = frame(flags, command, body)
        if fault and fault["action"] == "badcrc":
            packet = packet[:-1] + bytes([packet[-1] ^ 0xFF])
        return packet

    def _canned(self, endpoint, flags, command, payload):
        cfg = self.config
        dev = str(flags[1] & 0x07)
        if command == CMD_GET_STATUS:
            s = cfg["status"]
            return (be16(s["compat"]) + be16(s["general"]) + be16(s["ecu"]) + be16(s["ui"]) + be16(s["boot_ecu"]) +
                    be16(s["boot_ui"]) + be16(s["product_id"]) + be16(s["language"]) + be16(s["hw_ecu"]) +
                    be16(s["hw_ui"]) + s["serial"].encode("ascii") + be16(s["product_var"]) + be16(s["memory_var"]) +
                    be32(s["crc_ecu"]) + be32(s["crc_ui"]) + bytes([s["updater_state"]]) + be16(s["fw_first"]) +
                    be16(s["fw_conv"]) + be16(s["fw_beta"]) + be16(s["fw_factdef"]))
        if command == CMD_BOOT_GET_ID:
            b = cfg["boot"].get(dev)
            if b is None:
                return None
            return (bytes([ACK]) + be16(b["ci"]) + be16(b["boot_version"]) + be16(b["pages"]) + be16(b["lines"]) +
                    be16(b["line_size"]) + bytes.fromhex(b["password"]) + bytes([b["language"]]) +
                    be16(b["version_main"]) + be16(b["hardware"]) + be16(b["product_id"]) + be16(b["product_var"]) +
                    b["serial"].encode("ascii") + be16(b["version_ci"]) + bytes([b["ft_class"]]))
        if command == CMD_BOOT_GET_STATUS_EP2:
            u = cfg["usb_status"]
            return bytes([ACK]) + be16(u["version"]) + be16(u["voltage_raw"]) + bytes([u["processor"]]) + be16(u["boot_version"])
        if command == CMD_BOOT_CALC_CRC:
            return bytes([ACK]) + be32(cfg["crc"])
        if command in (CMD_READ_MEMORY, CMD_BOOT_READ_MEMORY):
            mem, index = payload[0], int.from_bytes(payload[1:5], "big")
            count = int.from_bytes(payload[5:7], "big")
            data = bytes(((index + i) ^ cfg["memory_fill"]) & 0xFF for i in range(count))
            return bytes([ACK, mem]) + be32(index) + data
        if command in (CMD_BOOT_ERASE_PAGE, CMD_BOOT_WRITE_LINE, CMD_BOOT_COMPARE_LINE, CMD_BOOT_WRITE_COMPARE_LINE,
                       CMD_BOOT_WRITE_MEMORY, CMD_BOOT_WRITE_VERSION, CMD_BOOT_ENTER_STATE, CMD_ENABLE_BROADCAST,
                       CMD_WRITE_MEMORY):
            return bytes([ACK])
        return None


def merged(base, override):
    out = {}
    for key, value in base.items():
        if isinstance(value, dict):
            out[key] = merged(value, override.get(key, {}))
        else:
            out[key] = override.get(key, value)
    for key, value in override.items():
        if key not in out:
            out[key] = value
    return out
