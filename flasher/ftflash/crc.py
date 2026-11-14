"""CRC used on every FuelTech USB packet: CRC-16/KERMIT (reflected 0x1021, initial value 0).

The device and FT Manager append it low byte first, so running the CRC over a packet body
followed by its CRC gives 0.
"""


def _make_table():
    table = []
    for byte in range(256):
        crc = byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
        table.append(crc)
    return table


_TABLE = _make_table()


def crc_kermit(data):
    crc = 0
    for byte in data:
        crc = (crc >> 8) ^ _TABLE[(crc ^ byte) & 0xFF]
    return crc
