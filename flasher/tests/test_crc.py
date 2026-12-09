import unittest

from ftflash.crc import crc_kermit


def kermit_by_definition(data):
    """CRC-16/KERMIT as the CRC catalogue defines it: width 16, polynomial 0x1021, initial value 0,
    input and output reflected, nothing xor'ed at the end. Bit by bit, unreflected register."""
    def reflect(value, width):
        return int(format(value, "0%db" % width)[::-1], 2)
    crc = 0
    for byte in data:
        crc ^= reflect(byte, 8) << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return reflect(crc, 16)


class CrcTest(unittest.TestCase):
    def test_standard_check_value(self):
        # CRC-16/KERMIT catalogue check value for the ASCII string "123456789"
        self.assertEqual(crc_kermit(b"123456789"), 0x2189)

    def test_empty_input_is_zero(self):
        self.assertEqual(crc_kermit(b""), 0)

    def test_matches_the_catalogue_definition_for_varied_inputs(self):
        self.assertEqual(kermit_by_definition(b"123456789"), 0x2189)
        inputs = [bytes([b]) for b in (0x00, 0x01, 0x80, 0xAA, 0xFF)]
        inputs += [bytes(range(256)), bytes(1000), b"\xff" * 333, bytes((i * 131 + 7) & 0xFF for i in range(4099))]
        for data in inputs:
            with self.subTest(length=len(data), start=data[:4].hex()):
                self.assertEqual(crc_kermit(data), kermit_by_definition(data))

    def test_packet_followed_by_its_crc_low_byte_first_checks_to_zero(self):
        body = bytes.fromhex("00010f000000")           # flags, command 0x0F00, size 0
        crc = crc_kermit(body)
        self.assertEqual(crc_kermit(body + bytes([crc & 0xFF, crc >> 8])), 0)


if __name__ == "__main__":
    unittest.main()
