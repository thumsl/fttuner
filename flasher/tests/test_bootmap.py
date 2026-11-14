import unittest

from ftflash import bootmap
from tests.support import golden

# divisor FuelTech uses per chip type when turning an address into a page number
PAGE_DIVISOR = {2: 4096, 4: 64, 5: 2048, 7: 4096, 8: 512}


class PageMapTest(unittest.TestCase):
    def test_get_page_matches_fueltech_for_every_chip_type_and_boundary(self):
        checked = 0
        for call, result in golden.cases("pure_pages"):
            if call["op"] != "get_page":
                continue
            ci, address = call["ci"], call["address"]
            if ci in PAGE_DIVISOR and address // PAGE_DIVISOR[ci] > 0xFFFF and not (ci == 4 and call["dev"] == 3):
                # .NET leaves a float->ushort conversion that overflows platform dependent;
                # no real image has addresses this high for these chips.
                continue
            with self.subTest(dev=call["dev"], ci=ci, address=hex(address)):
                self.assertEqual(bootmap.get_page(call["dev"], ci, address), result["result"])
            checked += 1
        self.assertGreater(checked, 800)

    def test_line_size_matches_fueltech_for_every_chip_type(self):
        seen = 0
        for call, result in golden.cases("pure_pages"):
            if call["op"] == "line_size":
                with self.subTest(ci=call["ci"]):
                    self.assertEqual(bootmap.line_size(call["ci"]), result["result"])
                seen += 1
        self.assertEqual(seen, 10)

    def test_page_start_matches_fueltech(self):
        seen = 0
        for call, result in golden.cases("pure_pages"):
            if call["op"] == "page_start":
                with self.subTest(ci=call["ci"], page=call["page"]):
                    self.assertEqual(bootmap.page_start(call["ci"], call["page"]), result["result"])
                seen += 1
        self.assertGreater(seen, 20)

    def test_pages_between_reproduces_the_erase_lists_fueltech_sent(self):
        # page numbers taken from the boot_erase_ecu / boot_erase_dash recordings
        self.assertEqual(bootmap.pages_between(1, 1, 0x10000, 0x100000), [0, 1, 2, 3, 4])
        self.assertEqual(bootmap.pages_between(1, 1, 0x10000, 0xFFBFF), [0, 1, 2, 3])
        self.assertEqual(bootmap.pages_between(1, 1, 0xFFC00, 0x100000), [3, 4])
        self.assertEqual(bootmap.pages_between(1, 1, 0x10000, 0x400000), [0])
        self.assertEqual(bootmap.pages_between(2, 3, 0x10000, 0x200000), [0, 1, 2, 3, 4, 5])
        self.assertEqual(bootmap.pages_between(3, 5, 0x6800, 0x7FFF), [13, 14, 15])

    def test_pages_between_is_empty_when_the_start_page_is_past_the_end_page(self):
        self.assertEqual(bootmap.pages_between(1, 1, 0x80000, 0x10000), [])

    def test_pages_between_refuses_addresses_below_the_powerpc_application_area(self):
        # FuelTech's map yields page 65535 there (0 - 1 as an unsigned short); erasing by that
        # number would be nonsense, so it must never be turned into erase requests.
        with self.assertRaises(ValueError):
            bootmap.pages_between(1, 1, 0x8000, 0x20000)
        with self.assertRaises(ValueError):
            bootmap.pages_between(1, 1, 0x10000, 0x8000)


class CrcIndexTest(unittest.TestCase):
    # addresses are the Device.*_CRC_INDEX constants of FT Manager 5.72
    def test_ecu_chip_uses_the_1mb_slot_before_bootloader_2_00(self):
        self.assertEqual(bootmap.crc_index(1, 198), 1047552)
        self.assertEqual(bootmap.crc_index(1, 199), 1047552)

    def test_ecu_chip_uses_the_4mb_slot_from_bootloader_2_00(self):
        self.assertEqual(bootmap.crc_index(1, 200), 4193280)

    def test_display_chip(self):
        self.assertEqual(bootmap.crc_index(3, 198), 2096128)

    def test_usb_chips(self):
        self.assertEqual(bootmap.crc_index(5, 0), 129032)
        self.assertEqual(bootmap.crc_index(8, 0), 130568)
        self.assertEqual(bootmap.crc_index(4, 0), 16320)

    def test_chip_types_without_a_crc_slot_give_zero(self):
        for ci in (0, 2, 6, 7, 9):
            self.assertEqual(bootmap.crc_index(ci, 198), 0)


class EraseTimeoutTest(unittest.TestCase):
    # Device.TIMEOUT_BOOT_ERASE_* in milliseconds
    def test_powerpc_pages_get_fifteen_seconds(self):
        self.assertEqual(bootmap.erase_timeout_ms(1), 15000)
        self.assertEqual(bootmap.erase_timeout_ms(3), 15000)

    def test_small_chips_get_their_short_timeouts(self):
        self.assertEqual(bootmap.erase_timeout_ms(2), 300)
        self.assertEqual(bootmap.erase_timeout_ms(4), 1000)
        self.assertEqual(bootmap.erase_timeout_ms(5), 300)
        self.assertEqual(bootmap.erase_timeout_ms(8), 300)

    def test_unlisted_chip_types_fall_back_to_the_powerpc_timeout(self):
        self.assertEqual(bootmap.erase_timeout_ms(7), 15000)


if __name__ == "__main__":
    unittest.main()
