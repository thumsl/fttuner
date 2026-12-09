import unittest

from ftflash import bootmap

ECU, DASH, USB = 1, 2, 3
PPC5644A, PIC32, PPC5645S, PIC18, ARM, ARM_S32, ARM_LPC5514, S12X = 1, 2, 3, 4, 5, 7, 8, 9

# The PowerPC application area as FT Manager splits it: page n runs from the n-th limit up to the next.
POWERPC_LIMITS = (0x10000, 0x20000, 0x40000, 0x80000, 0x100000, 0x200000, 0x300000, 0x400000)


class PageMapTest(unittest.TestCase):
    def test_powerpc_pages_run_from_one_limit_up_to_the_next(self):
        for ci in (PPC5644A, PPC5645S):
            for page in range(7):
                first, last = POWERPC_LIMITS[page], POWERPC_LIMITS[page + 1] - 1
                with self.subTest(ci=ci, page=page):
                    self.assertEqual(bootmap.get_page(ECU, ci, first), page)
                    self.assertEqual(bootmap.get_page(ECU, ci, (first + last) // 2), page)
                    self.assertEqual(bootmap.get_page(ECU, ci, last), page)

    def test_powerpc_address_below_the_application_area_has_no_page(self):
        self.assertEqual(bootmap.get_page(ECU, PPC5644A, 0xFFFF), bootmap.NO_PAGE)
        self.assertEqual(bootmap.get_page(DASH, PPC5645S, 0), bootmap.NO_PAGE)

    def test_powerpc_address_past_the_top_of_the_map_gives_page_zero(self):
        self.assertEqual(bootmap.get_page(ECU, PPC5644A, 0x400000), 0)
        self.assertEqual(bootmap.get_page(ECU, PPC5644A, 0x1000000), 0)

    def test_other_chips_count_pages_of_one_size(self):
        cases = [(USB, ARM, 0x67FF, 12), (USB, ARM, 0x6800, 13),                  # 2 KB
                 (ECU, ARM_S32, 0x2FFF, 2), (ECU, ARM_S32, 0x3000, 3),            # 4 KB
                 (USB, ARM_LPC5514, 0x3FF, 1), (USB, ARM_LPC5514, 0x400, 2),      # 512 bytes
                 (ECU, PIC32, 0x3000, 3), (ECU, PIC18, 0xC0, 3)]                  # 4 KB, 64 bytes
        for dev, ci, address, page in cases:
            with self.subTest(ci=ci, address=hex(address)):
                self.assertEqual(bootmap.get_page(dev, ci, address), page)

    def test_pic32_kseg_addresses_count_by_their_low_24_bits(self):
        self.assertEqual(bootmap.get_page(ECU, PIC32, 0x9D003000), 3)
        self.assertEqual(bootmap.get_page(ECU, PIC32, 0xBD003000), 3)

    def test_pic18_usb_bridge_is_always_page_one(self):
        for address in (0, 0xC0, 0x3FC0):
            self.assertEqual(bootmap.get_page(USB, PIC18, address), 1)

    def test_powerpc_page_start_is_where_get_page_begins_that_page(self):
        for page in range(7):
            start = bootmap.page_start(PPC5644A, page)
            with self.subTest(page=page):
                self.assertEqual(start, POWERPC_LIMITS[page])
                self.assertEqual(bootmap.get_page(ECU, PPC5644A, start), page)
                self.assertEqual(bootmap.get_page(ECU, PPC5644A, start - 1), (page - 1) & 0xFFFF)

    def test_line_sizes(self):
        # BootloaderUtils.GetLineSize
        sizes = {PPC5644A: 1024, PPC5645S: 1024, PIC32: 512, PIC18: 64, ARM: 64, ARM_LPC5514: 32, ARM_S32: 1024,
                 S12X: 512, 0: 0, 6: 0}
        for ci, size in sizes.items():
            with self.subTest(ci=ci):
                self.assertEqual(bootmap.line_size(ci), size)

    def test_pages_between_lists_every_page_the_range_touches(self):
        # 0x100000 is the first byte of PowerPC page 4, 0xFFBFF and 0xFFC00 lie in page 3
        self.assertEqual(bootmap.pages_between(ECU, PPC5644A, 0x10000, 0x100000), [0, 1, 2, 3, 4])
        self.assertEqual(bootmap.pages_between(ECU, PPC5644A, 0x10000, 0xFFBFF), [0, 1, 2, 3])
        self.assertEqual(bootmap.pages_between(ECU, PPC5644A, 0xFFC00, 0x100000), [3, 4])
        # 0x400000 is past the top of the map, which gives page 0
        self.assertEqual(bootmap.pages_between(ECU, PPC5644A, 0x10000, 0x400000), [0])
        self.assertEqual(bootmap.pages_between(DASH, PPC5645S, 0x10000, 0x200000), [0, 1, 2, 3, 4, 5])
        # ARM pages are 2 KB: 0x6800 starts page 13, 0x7FFF ends page 15
        self.assertEqual(bootmap.pages_between(USB, ARM, 0x6800, 0x7FFF), [13, 14, 15])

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
