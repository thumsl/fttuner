"""The text view of the virtual ECU: its screen, its three processors, its settings memory."""
import os
import unittest

from ftflash import ftfw
from ftflash.clock import VirtualClock
from ftflash.device import Device
from ftflash.sim import panel
from ftflash.sim.ecu import SimTransport, VirtualEcu

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "ft550_synthetic.ftfw")
ECU, DASH, USB = 1, 2, 3


def rig(**unit):
    clock = VirtualClock()
    ecu = VirtualEcu(clock, catalog=[ftfw.load(FIXTURE)], **unit)
    return clock, ecu, Device(SimTransport(ecu), clock=clock)


def text(ecu):
    return "\n".join(panel.render(ecu))


class ScreenBoxTest(unittest.TestCase):
    def test_running_unit_shows_the_dashboard_with_version_and_language(self):
        _, ecu, _ = rig(version=55000, language=1)
        screen = "\n".join(panel.screen_lines(ecu))
        self.assertIn("FT550", screen)
        self.assertIn("5.50", screen)
        self.assertIn("EN", screen)

    def test_dashboard_view_admits_that_the_real_gauges_are_not_drawn(self):
        _, ecu, _ = rig()
        self.assertIn("not simulated", "\n".join(panel.screen_lines(ecu)))

    def test_update_mode_shows_which_processor_which_step_and_the_percentage(self):
        _, ecu, dev = rig()
        dev.boot_enter_state(True, True, True, False)
        dev.boot_set_progress(ECU, 2, 42)
        screen = "\n".join(panel.screen_lines(ecu))
        self.assertIn("ECU", screen)
        self.assertIn("writing", screen)
        self.assertIn("42%", screen)

    def test_progress_bar_is_filled_in_proportion(self):
        _, ecu, dev = rig()
        dev.boot_enter_state(True, True, True, False)
        dev.boot_set_progress(DASH, 1, 50)
        bar = next(line for line in panel.screen_lines(ecu) if "█" in line or "░" in line)
        self.assertEqual(bar.count("█"), bar.count("░"))

    def test_update_mode_without_any_progress_message_says_it_is_waiting(self):
        _, ecu, dev = rig()
        dev.boot_enter_state(True, True, True, False)
        self.assertIn("waiting", "\n".join(panel.screen_lines(ecu)).lower())

    def test_unit_without_power_has_a_dark_screen(self):
        _, ecu, _ = rig()
        ecu.power_off()
        self.assertIn("dark", "\n".join(panel.screen_lines(ecu)).lower())

    def test_unit_without_a_display_says_so(self):
        _, ecu, _ = rig(product_id=551, display=False)
        self.assertIn("no display", "\n".join(panel.screen_lines(ecu)).lower())

    def test_every_screen_line_has_the_same_width(self):
        _, ecu, dev = rig()
        widths = {len(line) for line in panel.screen_lines(ecu)}
        dev.boot_enter_state(True, True, True, False)
        dev.boot_set_progress(ECU, 1, 100)
        widths |= {len(line) for line in panel.screen_lines(ecu)}
        self.assertEqual(len(widths), 1)


class ProcessorRowsTest(unittest.TestCase):
    def test_each_processor_shows_its_bootloader_version_and_what_it_runs(self):
        _, ecu, _ = rig(version=55000, ecu_boot=190, dash_boot=198, usb_version=230, usb_boot=220)
        view = text(ecu)
        self.assertRegex(view, r"Engine computer.*bootloader 1\.90.*running")
        self.assertRegex(view, r"Display.*bootloader 1\.98.*running")
        self.assertRegex(view, r"USB bridge.*bootloader 2\.20.*running.*2\.30")

    def test_processor_in_its_bootloader_is_shown_as_waiting_for_firmware(self):
        _, ecu, dev = rig()
        dev.boot_enter_state(True, True, True, False)
        self.assertRegex(text(ecu), r"Engine computer.*in bootloader")

    def test_destroyed_processor_is_called_out(self):
        _, ecu, _ = rig()
        ecu.chip(ECU).mode = "dead"
        ecu.bricked.append("ECU")
        self.assertRegex(text(ecu), r"Engine computer.*BRICKED")

    def test_settings_memory_line_says_whether_the_maps_are_as_they_were(self):
        _, ecu, _ = rig()
        self.assertIn("maps untouched", text(ecu))
        ecu.maps_were_reset = True
        self.assertIn("maps ERASED", text(ecu))

    def test_view_is_labelled_as_a_simulation(self):
        _, ecu, _ = rig()
        self.assertIn("simulated", text(ecu).lower())

    def test_latest_event_inside_the_unit_is_shown(self):
        _, ecu, dev = rig()
        dev.boot_enter_state(True, True, True, False)
        dev.boot_erase(ECU, 1, 0x10000, 0x1FFFF)
        self.assertIn("page 0 erased", text(ecu))


if __name__ == "__main__":
    unittest.main()
