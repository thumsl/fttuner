import unittest

from ftflash import packet
from tests.support import golden


class FlagsTest(unittest.TestCase):
    def test_matches_fueltech_flags_for_every_device_and_adjust_slot(self):
        for call, result in golden.cases("pure_flags"):
            with self.subTest(dev=call["dev"], adjust=call["adjust"]):
                self.assertEqual(packet.flags(call["dev"], call["adjust"]).hex(), result["result"])


class BuildTest(unittest.TestCase):
    def test_identify_ecu_request_is_byte_identical_to_fueltech(self):
        # first transfer of the boot_get_id recording: BootloaderGetID(ECU)
        self.assertEqual(packet.build(1, 3840).hex(), "aa00010f000000bdb9")

    def test_payload_size_is_big_endian_and_crc_is_low_byte_first(self):
        # erase page 4 on the ECU, from the boot_erase_ecu recording
        self.assertEqual(packet.build(1, 3841, bytes([0x00, 0x04])).hex(), "aa00010f0100020004845a")

    def test_rejects_payload_that_does_not_fit_the_16_bit_size_field(self):
        with self.assertRaises(ValueError):
            packet.build(1, 3842, bytes(65536))


class ParseTest(unittest.TestCase):
    def test_fields_match_fueltech_packet_parser(self):
        for call, result in golden.cases("pure_packet"):
            want = result["result"]
            got = packet.parse(bytes.fromhex(call["data"]))
            with self.subTest(data=call["data"][:24]):
                self.assertEqual(got.payload.hex(), want["Payload"])
                self.assertEqual(got.flags, want["Flags"])
                self.assertEqual(got.group, want["Group"])
                self.assertEqual(got.is_response, want["IsResposnse"])
                self.assertEqual(got.crc_residue, want["CRC"])

    def test_command_matches_fueltech_for_recorded_packets(self):
        for call, result in golden.cases("pure_packet"):
            with self.subTest(data=call["data"][:24]):
                self.assertEqual(packet.parse(bytes.fromhex(call["data"])).command, result["result"]["Command"])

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
