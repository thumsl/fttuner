import unittest

from ftflash.crc import crc_kermit
from tests.support import golden


class CrcTest(unittest.TestCase):
    def test_standard_check_value(self):
        # CRC-16/KERMIT catalogue check value for the ASCII string "123456789"
        self.assertEqual(crc_kermit(b"123456789"), 0x2189)

    def test_empty_input_is_zero(self):
        self.assertEqual(crc_kermit(b""), 0)

    def test_matches_fueltech_crc_for_recorded_inputs(self):
        for call, result in golden.cases("pure_crc"):
            data = bytes.fromhex(call["data"])[call["index"]:]
            with self.subTest(data=call["data"][:32]):
                self.assertEqual(crc_kermit(data), result["result"])

    def test_packet_followed_by_its_crc_low_byte_first_checks_to_zero(self):
        body = bytes.fromhex("00010f000000")           # flags, command 0x0F00, size 0
        crc = crc_kermit(body)
        self.assertEqual(crc_kermit(body + bytes([crc & 0xFF, crc >> 8])), 0)


if __name__ == "__main__":
    unittest.main()
