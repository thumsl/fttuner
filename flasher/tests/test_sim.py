"""The virtual ECU used for rehearsals.

These tests pin down how the simulated unit behaves. That behaviour is a model built from
what FT Manager expects of a real ECU; where the real unit's behaviour is not known, the
model is deliberately strict (it refuses or "bricks" rather than quietly accepting).
"""
import os
import unittest

from ftflash import ftfw, model
from ftflash.clock import VirtualClock
from ftflash.device import Device, DeviceError
from ftflash.sim.ecu import SimTransport, VirtualEcu

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "ft550_synthetic.ftfw")

ECU, DASH, USB = 1, 2, 3
PPC5644A, PPC5645S, ARM = 1, 3, 5
EXTERNAL_EEPROM, INTERNAL_FLASH = 4, 1
ECU_CRC_SLOT, DASH_CRC_SLOT, USB_CRC_SLOT = 0xFFC00, 0x1FFC00, 129032


def rig(**options):
    firmware = ftfw.load(FIXTURE)
    clock = VirtualClock()
    ecu = VirtualEcu(clock, catalog=[firmware], **options)
    return firmware, clock, ecu, Device(SimTransport(ecu), clock=clock)


def image(firmware, name):
    return next(m for m in firmware.files if m.name == name)


def install(dev, m, ci, crc_slot):
    """Erase, write and checksum-stamp one PowerPC image the way an update does."""
    dev.boot_erase(m.dev, ci, m.start, crc_slot + 1024)
    dev.boot_write_compare_elf(m.dev, ci, m.start, m.data)
    dev.boot_write_crc(m.dev, ci, crc_slot, m.crc32_block)


class NormalModeTest(unittest.TestCase):
    def test_running_unit_reports_its_product_version_and_language(self):
        _, _, ecu, dev = rig(version=55000, language=1)
        status = dev.get_status_info(ECU)
        self.assertEqual((status.product_id, status.version, status.language), (550, 55000, 1))
        self.assertEqual(status.serial, ecu.serial_text)

    def test_running_unit_does_not_answer_bootloader_requests(self):
        _, _, _, dev = rig()
        self.assertIsNone(dev.boot_get_id(ECU))
        self.assertIsNone(dev.boot_get_id(DASH))

    def test_usb_bridge_reports_its_version_voltage_and_processor(self):
        _, _, _, dev = rig(usb_version=230)
        usb = dev.boot_get_usb_status()
        self.assertEqual((usb.version, usb.processor), (230, 1))
        self.assertGreater(usb.voltage, 4.5)

    def test_settings_memory_can_be_read_back_exactly(self):
        _, _, ecu, dev = rig()
        self.assertEqual(dev.read_memory(ECU, EXTERNAL_EEPROM, 0, 249856), bytes(ecu.eeprom))

    def test_unsolicited_broadcast_traffic_does_not_disturb_requests(self):
        _, clock, ecu, dev = rig()
        clock.sleep(5.0)                                   # let broadcast packets pile up
        self.assertEqual(dev.get_status_info(ECU).product_id, 550)
        self.assertTrue(dev.broadcast_seen)

    def test_broadcast_stops_when_switched_off(self):
        _, clock, ecu, dev = rig()
        self.assertTrue(dev.set_enable_broadcast(False))
        ecu.read(0x81, 0)                                   # discard what was already queued
        clock.sleep(5.0)
        self.assertEqual(ecu.read(0x81, 0), b"")

    def test_running_firmware_announces_the_active_map_slot_in_its_real_time_packets(self):
        for layout in (0, 8, 9, 14):
            with self.subTest(layout=layout):
                _, _, _, dev = rig(active_map=3, realtime_layout=layout)
                self.assertEqual(model.active_map_slot(dev.listen_for_realtime(1.0)), 3)

    def test_real_time_packets_stop_and_start_with_the_broadcast(self):
        _, _, _, dev = rig()
        dev.set_enable_broadcast(False)
        self.assertIsNone(dev.listen_for_realtime(1.0))
        dev.set_enable_broadcast(True)
        self.assertIsNotNone(dev.listen_for_realtime(1.0))

    def test_restarted_firmware_broadcasts_again_even_if_it_had_been_switched_off(self):
        _, clock, _, dev = rig()
        dev.set_enable_broadcast(False)
        dev.boot_enter_state(True, False, False, False)
        clock.sleep(5.0)
        self.assertIsNotNone(dev.listen_for_realtime(1.0))

    def test_unit_can_be_set_up_to_send_no_real_time_packets(self):
        _, _, _, dev = rig(realtime_layout=None)
        self.assertIsNone(dev.listen_for_realtime(2.0))
        self.assertEqual(dev.get_status_info(ECU).product_id, 550)

    def test_unit_in_update_mode_sends_no_real_time_packets(self):
        _, _, _, dev = rig()
        dev.boot_enter_state(True, True, True, False)
        self.assertIsNone(dev.listen_for_realtime(2.0))

    def test_broadcast_stops_the_moment_the_processors_are_reset_into_their_bootloaders(self):
        _, _, _, dev = rig()
        dev.get_status_info(ECU)                                # answered long before the tool would give up
        dev.boot_enter_state(True, True, True, False)
        self.assertIsNone(dev.listen_for_realtime(2.0))
        self.assertFalse(dev.broadcast_seen)

    def test_nothing_from_the_firmware_gets_through_while_the_bridge_is_in_its_own_bootloader(self):
        _, _, ecu, dev = rig()
        dev.boot_enter_state(False, True, True, True)           # the processors keep running their firmware
        self.assertEqual(ecu.chip(ECU).mode, "app")
        self.assertIsNone(dev.listen_for_realtime(2.0))
        self.assertFalse(dev.broadcast_seen)

    def test_broadcast_resumes_as_soon_as_the_bridge_passes_traffic_again(self):
        firmware, _, _, dev = rig()
        m = image(firmware, "USB")
        dev.boot_enter_state(False, True, True, True)           # bridge into its own bootloader; firmware keeps running
        dev.boot_calc_range_crc(USB, ARM, m.start, m.end)       # answered at once, though the tool would wait 30 s
        dev.boot_enter_state(False, True, True, False)          # bridge firmware again
        self.assertIsNotNone(dev.listen_for_realtime(1.0))


class BootModeTest(unittest.TestCase):
    def test_boot_pins_put_both_processors_into_their_bootloaders(self):
        _, _, ecu, dev = rig(ecu_boot=150, dash_boot=160)
        self.assertTrue(dev.boot_enter_state(True, True, True, False))
        e, d = dev.boot_get_id(ECU), dev.boot_get_id(DASH)
        self.assertEqual((e.ci, e.boot_version, e.product_id), (PPC5644A, 150, 500))   # old loaders omit the product
        self.assertEqual((d.ci, d.boot_version, d.product_id), (PPC5645S, 160, 550))
        self.assertIsNone(dev.get_status_info(ECU, attempts=2))

    def test_releasing_the_pins_with_intact_firmware_brings_the_unit_back(self):
        _, _, ecu, dev = rig(version=55000)
        dev.boot_enter_state(True, True, True, False)
        dev.boot_enter_state(True, False, False, False)
        self.assertEqual(dev.wait_for_firmware(60).version, 55000)

    def test_line_written_to_an_erased_page_compares_equal(self):
        _, _, ecu, dev = rig()
        dev.boot_enter_state(True, True, True, False)
        dev.boot_erase(ECU, PPC5644A, 0x10000, 0x1FFFF)
        self.assertTrue(dev.boot_write_elf(ECU, PPC5644A, 0x10000, bytes(range(256)) * 4))
        self.assertTrue(dev.boot_compare_elf(ECU, PPC5644A, 0x10000, bytes(range(256)) * 4))

    def test_compare_against_different_bytes_is_refused(self):
        _, _, ecu, dev = rig()
        dev.boot_enter_state(True, True, True, False)
        dev.boot_erase(ECU, PPC5644A, 0x10000, 0x1FFFF)
        dev.boot_write_elf(ECU, PPC5644A, 0x10000, bytes(1024))
        with self.assertRaises(DeviceError):
            dev.boot_compare_elf(ECU, PPC5644A, 0x10000, b"\x01" + bytes(1023))

    def test_writing_other_data_over_a_written_line_without_erasing_is_refused(self):
        _, _, ecu, dev = rig()
        dev.boot_enter_state(True, True, True, False)
        with self.assertRaises(DeviceError):
            dev.boot_write_elf(ECU, PPC5644A, 0x10000, b"\x5a" * 1024)       # old firmware is still there

    def test_writing_the_same_line_twice_is_accepted(self):
        _, _, ecu, dev = rig()
        dev.boot_enter_state(True, True, True, False)
        dev.boot_erase(ECU, PPC5644A, 0x10000, 0x1FFFF)
        dev.boot_write_elf(ECU, PPC5644A, 0x10000, b"\x5a" * 1024)
        self.assertTrue(dev.boot_write_elf(ECU, PPC5644A, 0x10000, b"\x5a" * 1024))

    def test_erasing_a_page_blanks_that_page_only(self):
        _, _, ecu, dev = rig()
        dev.boot_enter_state(True, True, True, False)
        dev.boot_erase(ECU, PPC5644A, 0x10000, 0x3FFFF)                      # pages 0 and 1
        dev.boot_write_elf(ECU, PPC5644A, 0x10000, b"\x11" * 1024)           # page 0
        dev.boot_write_elf(ECU, PPC5644A, 0x20000, b"\x22" * 1024)           # page 1
        dev.boot_erase(ECU, PPC5644A, 0x10000, 0x1FFFF)                      # page 0 again
        self.assertIsNone(ecu.chip(ECU).read(0x10000, 1024))
        self.assertEqual(ecu.chip(ECU).read(0x20000, 1024), b"\x22" * 1024)

    def test_the_bootloaders_own_area_cannot_be_written(self):
        _, _, ecu, dev = rig()
        dev.boot_enter_state(True, True, True, False)
        with self.assertRaises(DeviceError):
            dev.boot_write_elf(ECU, PPC5644A, 0x8000, bytes(1024))
        self.assertEqual(ecu.bricked, [])


class ChecksumTest(unittest.TestCase):
    def test_engine_processor_reports_the_files_checksum_for_a_complete_image(self):
        fw, _, ecu, dev = rig()
        m = image(fw, "FT550_ECU")
        dev.boot_enter_state(True, True, True, False)
        install(dev, m, PPC5644A, ECU_CRC_SLOT)
        self.assertEqual(dev.boot_calc_range_crc(ECU, PPC5644A, m.start, m.end), m.crc32)

    def test_display_processor_reports_the_inverted_checksum(self):
        fw, _, ecu, dev = rig()
        m = image(fw, "Interface EN")
        dev.boot_enter_state(True, True, True, False)
        install(dev, m, PPC5645S, DASH_CRC_SLOT)
        self.assertEqual(dev.boot_calc_range_crc(DASH, PPC5645S, m.start, m.end), m.crc32_inv)

    def test_one_wrong_byte_changes_the_checksum(self):
        fw, _, ecu, dev = rig()
        m = image(fw, "FT550_ECU")
        dev.boot_enter_state(True, True, True, False)
        dev.boot_erase(ECU, PPC5644A, m.start, ECU_CRC_SLOT + 1024)
        damaged = bytearray(m.data)
        damaged[1500] ^= 0x01
        dev.boot_write_compare_elf(ECU, PPC5644A, m.start, bytes(damaged))
        got = dev.boot_calc_range_crc(ECU, PPC5644A, m.start, m.end)
        self.assertIsNotNone(got)
        self.assertNotIn(got, (m.crc32, m.crc32_inv))

    def test_checksum_of_a_range_with_blank_lines_does_not_match_either(self):
        fw, _, ecu, dev = rig()
        m = image(fw, "FT550_ECU")
        dev.boot_enter_state(True, True, True, False)
        dev.boot_erase(ECU, PPC5644A, m.start, ECU_CRC_SLOT + 1024)
        dev.boot_write_compare_elf(ECU, PPC5644A, m.start, m.data[:2048])
        self.assertNotEqual(dev.boot_calc_range_crc(ECU, PPC5644A, m.start, m.end), m.crc32)


class StartingFirmwareTest(unittest.TestCase):
    def test_complete_image_with_checksum_block_runs_and_reports_its_version(self):
        fw, _, ecu, dev = rig(version=55000)
        dev.boot_enter_state(True, True, True, False)
        install(dev, image(fw, "FT550_ECU"), PPC5644A, ECU_CRC_SLOT)
        install(dev, image(fw, "Interface EN"), PPC5645S, DASH_CRC_SLOT)
        dev.boot_set_version(57200, 1)
        dev.boot_enter_state(True, False, False, False)
        status = dev.wait_for_firmware(60)
        self.assertEqual((status.version, status.version_ecu, status.version_ui), (57200, 57200, 57200))

    def test_image_without_its_checksum_block_does_not_start(self):
        fw, _, ecu, dev = rig()
        m = image(fw, "FT550_ECU")
        dev.boot_enter_state(True, True, True, False)
        dev.boot_erase(ECU, PPC5644A, m.start, ECU_CRC_SLOT + 1024)
        dev.boot_write_compare_elf(ECU, PPC5644A, m.start, m.data)
        dev.boot_enter_state(True, False, False, False)
        self.assertIsNone(dev.wait_for_firmware(20))
        self.assertEqual(ecu.chip(ECU).mode, "boot")

    def test_half_written_image_does_not_start_but_the_bootloader_still_answers(self):
        fw, _, ecu, dev = rig()
        m = image(fw, "FT550_ECU")
        dev.boot_enter_state(True, True, True, False)
        dev.boot_erase(ECU, PPC5644A, m.start, ECU_CRC_SLOT + 1024)
        dev.boot_write_compare_elf(ECU, PPC5644A, m.start, m.data[:3072])
        dev.boot_enter_state(True, False, False, False)
        self.assertIsNone(dev.wait_for_firmware(20))
        self.assertEqual(dev.boot_get_id(ECU).ci, PPC5644A)
        self.assertEqual(ecu.bricked, [])

    def test_settings_survive_an_update_that_does_not_ask_for_factory_reset(self):
        fw, _, ecu, dev = rig()
        before = bytes(ecu.eeprom[4096:])
        dev.boot_enter_state(True, True, True, False)
        install(dev, image(fw, "FT550_ECU"), PPC5644A, ECU_CRC_SLOT)
        dev.boot_enter_state(True, False, False, False)
        dev.wait_for_firmware(60)
        self.assertEqual(bytes(ecu.eeprom[4096:]), before)

    def test_factory_reset_flag_wipes_the_maps_at_next_start(self):
        fw, _, ecu, dev = rig()
        before = bytes(ecu.eeprom[4096:])
        dev.boot_enter_state(True, True, True, False)
        self.assertTrue(dev.boot_factory_reset())
        dev.boot_enter_state(True, False, False, False)
        dev.wait_for_firmware(60)
        self.assertNotEqual(bytes(ecu.eeprom[4096:]), before)
        self.assertTrue(ecu.maps_were_reset)


class BootloaderUpdaterTest(unittest.TestCase):
    def start_updater(self, dev, fw, ecu):
        dev.boot_enter_state(True, True, True, False)
        install(dev, image(fw, "Bootloader ECU"), PPC5644A, ECU_CRC_SLOT)
        self.assertTrue(dev.boot_enter_state(True, False, True, False))     # engine processor runs, display held

    def test_updater_program_rewrites_the_bootloader_and_reports_its_progress(self):
        fw, clock, ecu, dev = rig(ecu_boot=150)
        self.start_updater(dev, fw, ecu)
        seen = []
        for _ in range(400):
            status = dev.get_status_info(ECU, attempts=1)
            if status is not None:
                seen.append(status.updater_state)
                if status.updater_state == 5:
                    break
            clock.sleep(0.05)
        self.assertEqual(seen[-1], 5)
        self.assertTrue({2, 3, 4} <= set(seen), seen)
        self.assertEqual(ecu.chip(ECU).boot_version, 198)

    def test_resetting_the_processor_while_its_bootloader_is_being_rewritten_destroys_it(self):
        fw, clock, ecu, dev = rig(ecu_boot=150)
        self.start_updater(dev, fw, ecu)
        clock.sleep(3.0)                                    # 5 s after start: the rewrite is under way
        dev.boot_enter_state(True, True, True, False)
        self.assertEqual(ecu.bricked, ["ECU"])
        self.assertIsNone(dev.boot_get_id(ECU))

    def test_updater_does_not_touch_the_bootloader_in_its_first_four_seconds(self):
        # FT Manager itself sends a second reset about 2.3 s after starting the display's
        # updater, so a real updater cannot be rewriting anything that early.
        fw, clock, ecu, dev = rig(ecu_boot=150)
        self.start_updater(dev, fw, ecu)                    # returns 2 s after the start
        clock.sleep(1.5)
        dev.boot_enter_state(True, False, True, False)      # restart it 3.65 s in
        self.assertEqual(ecu.bricked, [])
        clock.sleep(60)
        self.assertEqual(ecu.chip(ECU).boot_version, 198)

    def test_resetting_after_the_updater_finished_is_safe(self):
        fw, clock, ecu, dev = rig(ecu_boot=150)
        self.start_updater(dev, fw, ecu)
        clock.sleep(60)
        dev.boot_enter_state(True, True, True, False)
        self.assertEqual(ecu.bricked, [])
        self.assertEqual(dev.boot_get_id(ECU).boot_version, 198)


class UsbBridgeChipTest(unittest.TestCase):
    def test_bridge_identifies_itself_once_put_into_its_bootloader(self):
        _, _, ecu, dev = rig(usb_boot=220)
        self.assertIsNone(dev.boot_get_id(USB))
        dev.boot_enter_state(False, True, True, True)
        info = dev.boot_get_id(USB)
        self.assertEqual((info.ci, info.boot_version), (ARM, 220))

    def test_new_bridge_firmware_runs_after_image_and_checksum_are_in_place(self):
        fw, _, ecu, dev = rig(usb_version=230)
        m = image(fw, "USB")
        dev.boot_enter_state(False, True, True, True)
        dev.boot_erase(USB, ARM, m.start, m.end)
        dev.boot_write_elf_checked(USB, ARM, m.start, m.data)
        dev.boot_write_memory(USB, ARM, INTERNAL_FLASH, USB_CRC_SLOT, bytes([m.crc16 >> 8, m.crc16 & 0xFF]))
        self.assertEqual(dev.boot_calc_range_crc(USB, ARM, m.start, m.end) & 0xFFFF, m.crc16)
        dev.boot_enter_state(False, True, True, False)
        self.assertEqual(dev.boot_get_usb_status().version, 240)

    def test_bridge_without_valid_firmware_stays_in_its_bootloader_and_remains_reachable(self):
        fw, _, ecu, dev = rig()
        m = image(fw, "USB")
        dev.boot_enter_state(False, True, True, True)
        dev.boot_erase(USB, ARM, m.start, m.end)
        dev.boot_enter_state(False, True, True, False)
        self.assertEqual(ecu.chip(USB).mode, "boot")
        self.assertEqual(dev.boot_get_id(USB).ci, ARM)
        self.assertEqual(ecu.bricked, [])


class ScreenTest(unittest.TestCase):
    def test_screen_shows_the_dashboard_while_the_firmware_runs(self):
        _, _, ecu, _ = rig()
        self.assertEqual(ecu.screen().mode, "dashboard")

    def test_screen_shows_the_step_and_percentage_it_was_last_sent(self):
        _, _, ecu, dev = rig(dash_boot=198)
        dev.boot_enter_state(True, True, True, False)
        dev.boot_set_progress(ECU, 2, 42)
        screen = ecu.screen()
        self.assertEqual((screen.mode, screen.target, screen.step, screen.percent), ("update", "ECU", "write", 42))

    def test_old_display_bootloader_ignores_progress_messages(self):
        _, _, ecu, dev = rig(dash_boot=150)
        dev.boot_enter_state(True, True, True, False)
        dev.boot_set_progress(ECU, 2, 42)
        self.assertIsNone(ecu.screen().percent)


class TimingTest(unittest.TestCase):
    def test_erasing_a_powerpc_page_takes_about_a_second_of_unit_time(self):
        _, clock, ecu, dev = rig()
        dev.boot_enter_state(True, True, True, False)
        before = clock.now()
        dev.boot_erase(ECU, PPC5644A, 0x10000, 0x1FFFF)
        self.assertAlmostEqual(clock.now() - before, 1.2, places=3)

    def test_time_scale_shortens_everything_the_unit_does(self):
        _, clock, ecu, dev = rig(time_scale=0.1)
        dev.boot_enter_state(True, True, True, False)
        before = clock.now()
        dev.boot_erase(ECU, PPC5644A, 0x10000, 0x1FFFF)
        self.assertAlmostEqual(clock.now() - before, 0.12, places=3)


class PowerTest(unittest.TestCase):
    def test_unit_without_power_answers_nothing(self):
        _, _, ecu, dev = rig()
        ecu.power_off()
        self.assertIsNone(dev.get_status_info(ECU, attempts=2))
        self.assertIsNone(dev.boot_get_usb_status())

    def test_power_cycle_in_the_middle_of_an_image_leaves_the_bootloader_reachable(self):
        fw, clock, ecu, dev = rig()
        m = image(fw, "FT550_ECU")
        dev.boot_enter_state(True, True, True, False)
        dev.boot_erase(ECU, PPC5644A, m.start, ECU_CRC_SLOT + 1024)
        dev.boot_write_compare_elf(ECU, PPC5644A, m.start, m.data[:2048])
        ecu.power_off()
        ecu.power_on()
        dev.forget_pending()
        self.assertIsNone(dev.wait_for_firmware(20))
        self.assertEqual(dev.boot_get_id(ECU).ci, PPC5644A)

    def test_cutting_power_during_a_bootloader_rewrite_destroys_that_processor(self):
        fw, clock, ecu, dev = rig(ecu_boot=150)
        dev.boot_enter_state(True, True, True, False)
        install(dev, image(fw, "Bootloader ECU"), PPC5644A, ECU_CRC_SLOT)
        dev.boot_enter_state(True, False, True, False)
        clock.sleep(3.0)
        ecu.power_off()
        self.assertEqual(ecu.bricked, ["ECU"])


if __name__ == "__main__":
    unittest.main()
