"""FuelTech USB packet framing.

    offset size
    0      1    0xAA sync byte
    1      2    flags, big endian: bits 0-2 target chip, bits 3-6 map slot, bits 10-12 crypto
    3      1    command high byte ("group"); bit 7 set on replies
    4      1    command low byte
    5      2    payload size, big endian
    7      n    payload
    7+n    2    CRC-16/KERMIT over bytes 1..7+n-1, low byte first
"""
from .crc import crc_kermit

SYNC = 0xAA
HEADER = 7
MAX_BUFFER = 70000      # a little more than the largest possible packet


class Packet:
    __slots__ = ("flags", "group", "command", "is_response", "payload", "crc_residue")

    def __init__(self, flags, group, command, is_response, payload, crc_residue):
        self.flags = flags
        self.group = group
        self.command = command
        self.is_response = is_response
        self.payload = payload
        self.crc_residue = crc_residue      # 0 when the CRC is good

    def __repr__(self):
        return "Packet(command=%d, response=%s, payload=%s)" % (self.command, self.is_response, self.payload.hex())


def flags(dev, adjust=0, crypto=0):
    value = (dev & 0x07) | ((adjust & 0x0F) << 3) | ((crypto & 0x07) << 10)
    return bytes([value >> 8, value & 0xFF])


def build(dev, command, payload=b"", adjust=0):
    """One request packet addressed to chip ``dev``."""
    payload = bytes(payload)
    if len(payload) > 0xFFFF:
        raise ValueError("payload of %d bytes does not fit in one packet" % len(payload))
    body = (flags(dev, adjust) + bytes([(command >> 8) & 0xFF, command & 0xFF, len(payload) >> 8, len(payload) & 0xFF]) +
            payload)
    crc = crc_kermit(body)
    return bytes([SYNC]) + body + bytes([crc & 0xFF, crc >> 8])


def parse(data):
    """Decode one whole packet. A wrong CRC is reported in ``crc_residue``, not raised."""
    if len(data) < HEADER or data[0] != SYNC:
        raise ValueError("not a packet: missing 0xAA sync byte")
    size = (data[5] << 8) | data[6]
    group = data[3] & 0x7F
    return Packet(flags=(data[1] << 8) | data[2], group=group, command=(group << 8) | data[4],
                  is_response=bool(data[3] & 0x80), payload=bytes(data[HEADER:HEADER + size]),
                  crc_residue=crc_kermit(data[1:]))


def extract(buffer):
    """Remove and return every complete, CRC-correct packet from ``buffer`` (a bytearray).

    Scans like FT Manager does: a sync byte that does not lead to a whole valid packet is
    stepped over, and whatever follows the last good packet stays for the next call.
    """
    packets = []
    pos = consumed = 0
    n = len(buffer)
    while pos < n:
        if buffer[pos] != SYNC:
            nxt = buffer.find(SYNC, pos + 1)
            if consumed == pos:
                # bytes right after consumed data that cannot start a packet: plain noise
                consumed = n if nxt < 0 else nxt
            if nxt < 0:
                break
            pos = nxt
            continue
        if n - pos < HEADER:
            break
        total = HEADER + ((buffer[pos + 5] << 8) | buffer[pos + 6]) + 2
        if n - pos >= total and crc_kermit(buffer[pos + 1:pos + total]) == 0:
            packets.append(parse(bytes(buffer[pos:pos + total])))
            pos += total
            consumed = pos
        else:
            pos += 1
    del buffer[:consumed]
    if len(buffer) > MAX_BUFFER:
        del buffer[:len(buffer) - MAX_BUFFER]
    return packets
