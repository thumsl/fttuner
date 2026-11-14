"""Writing to a unit: the requests for it, and the simulated unit that takes them.

Nothing here touches USB. What a real unit answers to a write is not known; the simulated one
answers the way FT Manager's own code expects to be answered (see the notes in fttune/demo.py).
"""
import os
import unittest

from fttune import demo, mapfile, unit
from fttune.link import Link
from ftflash import packet

SAMPLE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                      "installer-payload", "C:", "Fueltech", "_SAMPLE START MAPS", "Import Drag Race",
                      "FT550 VQ35DE 60-2 VVT.ftm")


class RequestsTest(unittest.TestCase):
    def test_write_names_the_slot_and_the_parameter_then_two_ff_bytes_then_the_data(self):
        sent = packet.parse(unit.write_request(42, b"\x01\x02\x03", slot=2))
        self.assertEqual((sent.command, sent.crc_residue, (sent.flags >> 3) & 0x0F, sent.flags & 0x07), (514, 0, 2, 1))
        self.assertEqual(sent.payload, b"\x00\x2a\xff\xff\x01\x02\x03")

    def test_write_to_working_memory_alone_differs_only_in_its_command(self):
        sent = packet.parse(unit.ram_write_request(42, b"\x01\x02\x03", slot=2))
        self.assertEqual((sent.command, sent.crc_residue, (sent.flags >> 3) & 0x0F, sent.flags & 0x07), (513, 0, 2, 1))
        self.assertEqual(sent.payload, b"\x00\x2a\xff\xff\x01\x02\x03")

    def test_start_of_a_write_carries_the_time_the_unit_is_to_allow_for_it(self):
        sent = packet.parse(unit.start_write_request(1))
        self.assertEqual((sent.command, (sent.flags >> 3) & 0x0F, sent.payload), (520, 1, b"\x00\x78"))     # 120, as FT Manager

    def test_end_of_a_write_carries_nothing(self):
        sent = packet.parse(unit.end_write_request(1))
        self.assertEqual((sent.command, (sent.flags >> 3) & 0x0F, sent.payload), (521, 1, b""))

    def test_name_of_a_slot_travels_as_26_bytes_with_each_pair_swapped(self):
        raw = unit.encode_name("VQ35DE")
        self.assertEqual((len(raw), raw[:6]), (26, b"QV53ED"))
        self.assertEqual(unit.decode_name(raw), "VQ35DE")
        self.assertEqual(unit.decode_name(unit.encode_name("A name that is far too long for a slot")), "A name that is far too lon")


@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample maps are not here")
class SimulatedUnitTakesWritesTest(unittest.TestCase):
    def setUp(self):
        self.device = demo.DemoUnit(mapfile.MapFile(SAMPLE))
        self.link = Link(self.device, poll_ms=5).start()
        self.addCleanup(self.link.close)
        self.unit = unit.Unit(self.link)

    def test_parameter_written_to_a_slot_reads_back_from_that_slot_and_no_other(self):
        self.assertTrue(self.unit.acknowledged(unit.write_request(2000, b"\x12\x34", slot=1)))
        self.assertEqual(self.unit.read_parameter(2000, slot=1), b"\x12\x34")
        self.assertIsNone(self.unit.read_parameter(2000, slot=0))

    def test_table_of_the_tune_it_holds_reads_as_bytes_too(self):
        raw = self.unit.read_parameter(42, slot=0)
        self.assertEqual((raw[0], raw[1]), (24, 11))                    # rows and columns of the main fuel table

    def test_tune_it_holds_is_in_one_slot_and_the_other_slots_are_empty(self):
        self.assertIsNotNone(self.unit.read_parameter(42, slot=0))
        self.assertIsNone(self.unit.read_parameter(42, slot=1))         # as a real unit keeps its slots apart
        self.assertIsNone(self.unit.read_parameter(42, slot=2))

    def test_write_to_working_memory_is_what_is_read_until_the_ignition_is_cycled(self):
        kept = self.unit.read_parameter(42, slot=0)
        changed = kept[:-2] + b"\x12\x34"
        self.assertTrue(self.unit.acknowledged(unit.ram_write_request(42, changed, slot=0)))
        self.assertEqual(self.unit.read_parameter(42, slot=0), changed)
        self.device.restart()                                           # ignition off and on
        self.assertEqual(self.unit.read_parameter(42, slot=0), kept)

    def test_write_to_flash_is_still_there_after_the_ignition_was_cycled(self):
        changed = self.unit.read_parameter(42, slot=0)[:-2] + b"\x12\x34"
        self.assertTrue(self.unit.acknowledged(unit.write_request(42, changed, slot=0)))
        self.device.restart()
        self.assertEqual(self.unit.read_parameter(42, slot=0), changed)

    def test_write_to_flash_replaces_what_was_only_in_working_memory(self):
        kept = self.unit.read_parameter(42, slot=0)
        self.unit.acknowledged(unit.ram_write_request(42, kept[:-2] + b"\x12\x34", slot=0))
        self.unit.acknowledged(unit.write_request(42, kept[:-2] + b"\x56\x78", slot=0))
        self.assertEqual(self.unit.read_parameter(42, slot=0), kept[:-2] + b"\x56\x78")

    def test_write_to_working_memory_can_be_refused_like_any_other(self):
        self.device.unknown.add(2001)
        self.assertFalse(self.unit.acknowledged(unit.ram_write_request(2001, b"\x00", slot=0)))
        self.device.refuse[2002] = 5
        with self.assertRaises(unit.Refused):
            self.unit.acknowledged(unit.ram_write_request(2002, b"\x00", slot=0))
        self.assertIsNone(self.unit.read_parameter(2002, slot=0))

    def test_start_of_a_write_is_acknowledged_and_its_end_is_not_answered(self):
        self.assertTrue(self.unit.acknowledged(unit.start_write_request(1)))
        self.unit.link.send(unit.end_write_request(1))
        self.assertEqual([command for command, _ in self.device.requests][-2:], [520, 521])

    def test_parameter_the_firmware_does_not_have_is_refused_and_that_is_told_apart(self):
        self.device.unknown.add(2001)
        self.assertFalse(self.unit.acknowledged(unit.write_request(2001, b"\x00", slot=1)))
        self.assertIsNone(self.unit.read_parameter(2001, slot=1))

    def test_write_refused_for_another_reason_is_an_error(self):
        self.device.refuse[2002] = 5
        with self.assertRaises(unit.Refused) as caught:
            self.unit.acknowledged(unit.write_request(2002, b"\x00", slot=1))
        self.assertEqual(caught.exception.code, 5)

    def test_write_nobody_answers_is_an_error(self):
        self.device.silent = True
        with self.assertRaises(IOError):
            self.unit.acknowledged(unit.write_request(2000, b"\x00", slot=1), attempts=2)

    def test_slots_have_names_and_the_one_in_use_carries_the_tunes(self):
        self.assertEqual(self.unit.slot_name(0, active_slot=0), "VQ35DE 60-2")
        self.assertEqual(self.unit.slot_name(1, active_slot=0), "")

    def test_writing_which_slot_is_in_use_makes_it_the_one_in_use(self):
        self.assertTrue(self.unit.acknowledged(unit.activate_request(2, active_slot=0)))
        self.assertEqual(self.device.active_slot, 2)


if __name__ == "__main__":
    unittest.main()
