"""Packet framing, checked against the layout in ftflash/packet.py, built by hand here."""
import unittest

from ftflash import packet
from ftflash.crc import crc_kermit


def framed(body):
    """0xAA, then the body, then its CRC-16/KERMIT low byte first."""
    crc = crc_kermit(body)
    return b"\xaa" + body + bytes([crc & 0xFF, crc >> 8])


class FlagsTest(unittest.TestCase):
    # big endian; bits 0-2 target chip, bits 3-6 map slot, bits 10-12 crypto
    def test_target_chip_is_in_the_lowest_three_bits(self):
        self.assertEqual(packet.flags(1), b"\x00\x01")
        self.assertEqual(packet.flags(3), b"\x00\x03")

    def test_map_slot_is_in_bits_three_to_six(self):
        self.assertEqual(packet.flags(1, 1), b"\x00\x09")          # 1 | 1 << 3
        self.assertEqual(packet.flags(2, 5), b"\x00\x2a")          # 2 | 5 << 3
        self.assertEqual(packet.flags(0, 15), b"\x00\x78")         # 15 << 3

    def test_crypto_is_in_bits_ten_to_twelve(self):
        self.assertEqual(packet.flags(1, 0, 7), b"\x1c\x01")       # 1 | 7 << 10


class BuildTest(unittest.TestCase):
    def test_request_without_payload_is_laid_out_as_documented(self):
        # identify (0x0F00) to the ECU: flags 00 01, command 0f 00, size 00 00
        self.assertEqual(packet.build(1, 3840), framed(bytes.fromhex("00010f000000")))

    def test_payload_size_is_big_endian_and_crc_is_low_byte_first(self):
        # erase (0x0F01) page 4 on the ECU: two bytes of payload, 00 04
        built = packet.build(1, 3841, bytes([0x00, 0x04]))
        self.assertEqual(built[:9], bytes.fromhex("aa00010f0100020004"))
        crc = crc_kermit(built[1:9])
        self.assertEqual(built[9:], bytes([crc & 0xFF, crc >> 8]))

    def test_map_slot_goes_into_the_flags(self):
        self.assertEqual(packet.build(2, 0x0300, adjust=3)[1:3], b"\x00\x1a")

    def test_rejects_payload_that_does_not_fit_the_16_bit_size_field(self):
        with self.assertRaises(ValueError):
            packet.build(1, 3842, bytes(65536))


class ParseTest(unittest.TestCase):
    def test_reply_fields_are_read_from_their_places(self):
        # a reply from the display (flags 00 02) to command 0x0F07: bit 7 of the group byte marks a reply
        got = packet.parse(framed(bytes.fromhex("00028f070004") + bytes.fromhex("150a0041")))
        self.assertEqual((got.flags, got.group, got.command, got.is_response), (0x0002, 0x0F, 0x0F07, True))
        self.assertEqual(got.payload, bytes.fromhex("150a0041"))
        self.assertEqual(got.crc_residue, 0)

    def test_request_is_not_taken_for_a_reply(self):
        got = packet.parse(packet.build(3, 0x0F05, b"\x01"))
        self.assertEqual((got.flags, got.group, got.command, got.is_response), (0x0003, 0x0F, 0x0F05, False))
        self.assertEqual(got.payload, b"\x01")

    def test_flags_keep_all_sixteen_bits(self):
        got = packet.parse(framed(bytes.fromhex("1c0980000000")))
        self.assertEqual((got.flags, got.command, got.is_response), (0x1C09, 0x0000, True))

    def test_damaged_crc_shows_as_a_residue_other_than_zero(self):
        data = bytearray(framed(bytes.fromhex("00018f000000")))
        data[-1] ^= 0x01
        self.assertNotEqual(packet.parse(bytes(data)).crc_residue, 0)

    def test_rejects_data_not_starting_with_sync_byte(self):
        with self.assertRaises(ValueError):
            packet.parse(bytes.fromhex("ab00010f000000bdb9"))


def reply(command, payload, dev=1):
    """A well-formed device reply, built by hand from the documented layout."""
    from tests.support.scripted_device import frame
    return frame(bytes([0, dev]), command, payload)


class ExtractLimitsTest(unittest.TestCase):
    def test_noise_without_any_packet_does_not_accumulate_forever(self):
        buf = bytearray()
        for _ in range(40):
            buf += bytes(8192)
            packet.extract(buf)
        self.assertLessEqual(len(buf), 70000)

    def test_packet_arriving_after_a_lot_of_noise_is_still_found(self):
        buf = bytearray(bytes(200000))
        packet.extract(buf)
        buf += reply(3840, b"\x06")
        self.assertEqual([p.command for p in packet.extract(buf)], [3840])


class ExtractTest(unittest.TestCase):
    def test_single_complete_packet_is_returned_and_consumed(self):
        buf = bytearray(reply(3840, b"\x06"))
        got = packet.extract(buf)
        self.assertEqual([(p.command, p.payload) for p in got], [(3840, b"\x06")])
        self.assertEqual(buf, b"")

    def test_two_packets_back_to_back(self):
        buf = bytearray(reply(3841, b"\x06") + reply(3847, b"\x15\x0a\x00\x41"))
        got = packet.extract(buf)
        self.assertEqual([(p.command, p.payload) for p in got], [(3841, b"\x06"), (3847, b"\x15\x0a\x00\x41")])

    def test_incomplete_packet_is_kept_until_the_rest_arrives(self):
        whole = reply(3851, b"\x06\x11\x22\x33\x44")
        buf = bytearray(whole[:9])
        self.assertEqual(packet.extract(buf), [])
        self.assertEqual(buf, whole[:9])
        buf += whole[9:]
        self.assertEqual([p.payload for p in packet.extract(buf)], [b"\x06\x11\x22\x33\x44"])
        self.assertEqual(buf, b"")

    def test_leading_garbage_is_skipped(self):
        buf = bytearray(b"\x00\x13\x37" + reply(3840, b"\x06"))
        self.assertEqual([p.command for p in packet.extract(buf)], [3840])

    def test_packet_with_bad_crc_is_dropped_and_the_next_one_still_found(self):
        bad = bytearray(reply(3842, b"\x06"))
        bad[-1] ^= 0xFF
        buf = bytearray(bytes(bad) + reply(3843, b"\x06"))
        self.assertEqual([p.command for p in packet.extract(buf)], [3843])

    def test_sync_byte_inside_garbage_does_not_swallow_a_following_packet(self):
        # 0xAA followed by bytes that claim a huge size: must not wait forever for it
        buf = bytearray(b"\xaa\x01" + reply(3840, b"\x06"))
        self.assertEqual([p.command for p in packet.extract(buf)], [3840])


if __name__ == "__main__":
    unittest.main()
