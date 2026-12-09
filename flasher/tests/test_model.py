"""Decoding what the unit says, checked with replies built here by hand from the layouts in ftflash/model.py."""
import unittest

from ftflash import model


def u16(value):
    return value.to_bytes(2, "big")


def boot_reply(ci=1, boot=198, product=550, version_ci=2, ft_class=4):
    """Reply to 'identify': ACK, five 16-bit fields, password, then from bootloader 1.60 on the identity."""
    return (b"\x06" + u16(ci) + u16(boot) + u16(7) + u16(4096) + u16(1024) + bytes(range(1, 9)) +
            bytes([2]) + u16(57200) + u16(3) + u16(product) + u16(100) + b"ABCDEF1234567XYZ9" +
            u16(version_ci) + bytes([ft_class]))


def status_reply(product=551, memory_var=1, updater=5):
    """Reply to 'status': ten 16-bit fields, the serial number, then fields added over the years."""
    return (b"".join(u16(v) for v in (190, 55010, 55011, 55012, 198, 197, product, 2, 3, 4)) + b"ABCDEF1234567XYZ9" +
            u16(300) + u16(memory_var) + bytes.fromhex("8899aabb") + bytes.fromhex("01020304") + bytes([updater]) +
            b"".join(u16(v) for v in (50000, 55000, 7, 55001)))


class BootInfoTest(unittest.TestCase):
    def test_full_reply_is_read_field_by_field(self):
        info = model.BootInfo.parse(boot_reply())
        self.assertEqual((info.ci, info.boot_version, info.page_count, info.line_count, info.line_size),
                         (1, 198, 7, 4096, 1024))
        self.assertEqual(info.password, 0x0102030405060708)
        self.assertEqual((info.language, info.version_main, info.version_hardware, info.product_id, info.product_var),
                         (2, 57200, 3, 550, 100))
        self.assertEqual(info.serial, "ABCDEF.1234567.XYZ9")
        self.assertEqual((info.version_ci, info.ft_class), (2, model.FT550_CLASS))

    def test_reply_too_short_to_hold_the_basic_fields_is_rejected(self):
        with self.assertRaises(ValueError):
            model.BootInfo.parse(boot_reply()[:10])

    def test_short_reply_leaves_what_it_does_not_hold_at_the_defaults(self):
        basic = model.BootInfo.parse(boot_reply()[:11])
        self.assertEqual((basic.boot_version, basic.line_size, basic.password), (198, 1024, 0))
        self.assertEqual((basic.product_id, basic.ft_class, basic.serial), (500, model.FT500_CLASS, ""))
        with_password = model.BootInfo.parse(boot_reply()[:19])
        self.assertEqual((with_password.password, with_password.product_id), (0x0102030405060708, 500))
        with_identity = model.BootInfo.parse(boot_reply()[:45])
        self.assertEqual((with_identity.product_id, with_identity.serial, with_identity.version_ci),
                         (550, "ABCDEF.1234567.XYZ9", 0))
        without_class = model.BootInfo.parse(boot_reply()[:47])
        self.assertEqual((without_class.version_ci, without_class.ft_class), (2, model.FT500_CLASS))

    def test_bootloader_older_than_1_60_reports_only_the_basic_fields(self):
        info = model.BootInfo.parse(boot_reply(boot=159))
        self.assertEqual((info.boot_version, info.language, info.product_id, info.serial), (159, 0, 500, ""))

    def test_bootloader_version_256_or_ffff_reads_as_1_00(self):
        self.assertEqual(model.BootInfo.parse(boot_reply(boot=256)).boot_version, 100)
        self.assertEqual(model.BootInfo.parse(boot_reply(boot=0xFFFF)).boot_version, 100)

    def test_unknown_product_is_taken_for_an_ft500(self):
        info = model.BootInfo.parse(boot_reply(product=999))
        self.assertEqual((info.product_id, info.ft_class), (500, model.FT500_CLASS))

    def test_values_outside_their_range_read_as_unset(self):
        info = model.BootInfo.parse(boot_reply(ci=10, version_ci=0xFFFF, ft_class=6))
        self.assertEqual((info.ci, info.version_ci, info.ft_class), (0, 0, model.FT500_CLASS))


class StatusInfoTest(unittest.TestCase):
    def test_full_reply_is_read_field_by_field(self):
        s = model.StatusInfo.parse(status_reply())
        self.assertEqual((s.compat, s.version, s.version_ecu, s.version_ui, s.boot_ecu, s.boot_ui),
                         (190, 55010, 55011, 55012, 198, 197))
        self.assertEqual((s.product_id, s.language, s.hardware_ecu, s.hardware_ui), (551, 2, 3, 4))
        self.assertEqual((s.serial, s.product_var, s.memory_var), ("ABCDEF.1234567.XYZ9", 300, 1))
        self.assertEqual((s.crc_ecu, s.crc_ui), (0x8899AABB - (1 << 32), 0x01020304))       # signed 32-bit
        self.assertEqual(s.updater_state, model.UPDATER_FINISHED_SUCCESS)
        self.assertEqual((s.fw_first, s.fw_conv, s.fw_beta, s.fw_factdef), (50000, 55000, 7, 55001))
        self.assertEqual(s.ft_class, 550)

    def test_reply_shorter_than_the_serial_number_yields_nothing(self):
        self.assertIsNone(model.StatusInfo.parse(status_reply()[:36]))
        self.assertEqual(model.StatusInfo.parse(status_reply()[:37]).serial, "ABCDEF.1234567.XYZ9")

    def test_truncated_reply_is_read_up_to_its_last_whole_field(self):
        s = model.StatusInfo.parse(status_reply()[:40])
        self.assertEqual((s.product_var, s.memory_var), (300, 0))
        s = model.StatusInfo.parse(status_reply()[:48])
        self.assertEqual((s.memory_var, s.crc_ecu, s.crc_ui), (1, 0x8899AABB - (1 << 32), 0))
        s = model.StatusInfo.parse(status_reply()[:55])
        self.assertEqual((s.updater_state, s.fw_first, s.fw_conv, s.fw_beta), (model.UPDATER_FINISHED_SUCCESS,
                                                                               50000, 55000, 0))

    def test_unknown_updater_state_reads_as_off(self):
        self.assertEqual(model.StatusInfo.parse(status_reply(updater=7)).updater_state, model.UPDATER_OFF)
        self.assertEqual(model.StatusInfo.parse(status_reply(updater=255)).updater_state, model.UPDATER_UNAVAILABLE)

    def test_datalogger_size_follows_the_memory_variant(self):
        # StatusInfo.GetDataloggerMemorySize(incHeader: true): 65534 or 32768 pages of 256 bytes
        self.assertEqual(model.StatusInfo.parse(status_reply(memory_var=1)).datalogger_size(), 65534 * 256)
        self.assertEqual(model.StatusInfo.parse(status_reply(memory_var=0)).datalogger_size(), 32768 * 256)


class UsbStatusTest(unittest.TestCase):
    # ACK, version, voltage reading (volts: reading * 8.192 / 1023), processor, bootloader version
    FULL = b"\x06" + u16(240) + u16(620) + bytes([model.USB_ARM]) + u16(235)

    def test_full_reply_is_read_field_by_field(self):
        u = model.UsbStatus.parse(self.FULL)
        self.assertEqual((u.version, u.processor, u.boot_version), (240, model.USB_ARM, 235))
        self.assertAlmostEqual(u.voltage, 620 * 8.192 / 1023, places=9)

    def test_truncated_reply_is_read_up_to_its_last_whole_field(self):
        u = model.UsbStatus.parse(self.FULL[:6])
        self.assertEqual((u.version, u.processor, u.boot_version), (240, model.USB_ARM, 0))
        u = model.UsbStatus.parse(self.FULL[:4])
        self.assertEqual((u.version, u.voltage, u.processor), (240, 0.0, model.USB_PIC))
        self.assertEqual(model.UsbStatus.parse(self.FULL[:2]).version, 0)

    def test_unknown_processor_reads_as_the_pic(self):
        self.assertEqual(model.UsbStatus.parse(self.FULL[:5] + b"\x09" + self.FULL[6:]).processor, model.USB_PIC)


class ActiveMapSlotTest(unittest.TestCase):
    """The firmware's real-time packet says which map slot is in use; FT Manager reads it from there."""

    @staticmethod
    def realtime(layout, length, offset=None, slot=0):
        payload = bytearray(u16(layout) + bytes((i * 37 + 11) & 0xFF for i in range(2, length)))
        if offset is not None:
            payload[offset:offset + 2] = u16(slot)
        return bytes(payload)

    def test_slot_is_read_where_each_layout_keeps_it(self):
        # RealTimeValues.UpdateRealTime_V0..V14
        for layout, offset in ((0, 22), (8, 22), (9, 18), (10, 26), (11, 30), (12, 30), (13, 34), (14, 38)):
            with self.subTest(layout=layout):
                self.assertEqual(model.active_map_slot(self.realtime(layout, 60, offset, 2)), 2)

    def test_layout_versions_newer_than_ft_manager_knows_are_not_guessed_at(self):
        for layout in (15, 99, 0xFFFF):
            self.assertIsNone(model.active_map_slot(self.realtime(layout, 60, 22, 2)))

    def test_packet_cut_off_before_the_end_of_the_slot_field_yields_nothing(self):
        self.assertIsNone(model.active_map_slot(self.realtime(14, 40, 38, 2)[:39]))
        self.assertEqual(model.active_map_slot(self.realtime(14, 40, 38, 2)), 2)

    def test_empty_packet_yields_nothing(self):
        self.assertIsNone(model.active_map_slot(b""))
        self.assertIsNone(model.active_map_slot(b"\x00"))


class VersionTextTest(unittest.TestCase):
    def test_firmware_version_number_reads_as_major_minor(self):
        self.assertEqual(model.version_text(57200), "5.72")
        self.assertEqual(model.version_text(55000), "5.50")

    def test_sub_release_digits_are_shown_when_present(self):
        self.assertEqual(model.version_text(57201), "5.72.01")

    def test_small_numbers_are_shown_as_bootloader_style_versions(self):
        self.assertEqual(model.version_text(198), "1.98")
        self.assertEqual(model.version_text(240), "2.40")


if __name__ == "__main__":
    unittest.main()
