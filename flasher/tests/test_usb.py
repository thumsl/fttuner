"""The real USB link. No FuelTech hardware is needed (or touched) by these tests."""
import io
import unittest

from ftflash import usb
from ftflash.transport import TransportError
from tests.support.scripted_device import ScriptedDevice
from tests.support.transports import FakeClock, ScriptedTransport


def endpoint(address, attributes=2, max_packet=64):
    return bytes([7, 5, address, attributes, max_packet & 0xFF, max_packet >> 8, 0])


def configuration(endpoints, interface=0, value=1):
    body = bytes([9, 4, interface, 0, len(endpoints), 0xFF, 0, 0, 0]) + b"".join(endpoints)
    total = 9 + len(body)
    return bytes([9, 2, total & 0xFF, total >> 8, 1, value, 0, 0x80, 50]) + body


EXPECTED = configuration([endpoint(0x81), endpoint(0x01), endpoint(0x82), endpoint(0x02)])


class DescriptorTest(unittest.TestCase):
    def test_endpoints_are_listed_per_interface_with_type_and_packet_size(self):
        layout = usb.parse_config_descriptor(EXPECTED)
        self.assertEqual(layout["configuration"], 1)
        self.assertEqual(layout["interfaces"], {0: [(0x81, "bulk", 64), (0x01, "bulk", 64), (0x82, "bulk", 64),
                                                    (0x02, "bulk", 64)]})

    def test_interrupt_endpoints_are_reported_as_such(self):
        layout = usb.parse_config_descriptor(configuration([endpoint(0x83, attributes=3, max_packet=8)]))
        self.assertEqual(layout["interfaces"][0], [(0x83, "interrupt", 8)])

    def test_descriptor_cut_short_is_rejected(self):
        with self.assertRaises(ValueError):
            usb.parse_config_descriptor(EXPECTED[:20])

    def test_data_that_is_not_a_configuration_descriptor_is_rejected(self):
        with self.assertRaises(ValueError):
            usb.parse_config_descriptor(bytes(32))


class LayoutCheckTest(unittest.TestCase):
    def test_the_layout_ft_manager_expects_passes(self):
        self.assertIsNone(usb.check_layout(usb.parse_config_descriptor(EXPECTED)))

    def test_missing_bridge_endpoint_is_named(self):
        layout = usb.parse_config_descriptor(configuration([endpoint(0x81), endpoint(0x01), endpoint(0x02)]))
        self.assertIn("0x82", usb.check_layout(layout))

    def test_endpoint_of_the_wrong_type_is_named(self):
        layout = usb.parse_config_descriptor(configuration(
            [endpoint(0x81), endpoint(0x01), endpoint(0x82, attributes=3), endpoint(0x02)]))
        self.assertIn("0x82", usb.check_layout(layout))

    def test_unexpected_configuration_number_is_reported(self):
        layout = usb.parse_config_descriptor(configuration(
            [endpoint(0x81), endpoint(0x01), endpoint(0x82), endpoint(0x02)], value=2))
        self.assertIn("configuration", usb.check_layout(layout))

    def test_endpoints_on_another_interface_do_not_count(self):
        layout = usb.parse_config_descriptor(configuration(
            [endpoint(0x81), endpoint(0x01), endpoint(0x82), endpoint(0x02)], interface=1))
        self.assertIsNotNone(usb.check_layout(layout))


def libusb_available():
    try:
        usb.load_libusb()
        return True
    except TransportError:
        return False


class OpenTest(unittest.TestCase):
    @unittest.skipUnless(libusb_available(), "libusb is not installed")
    def test_opening_without_a_fueltech_unit_connected_explains_what_is_missing(self):
        if usb.find_units():
            self.skipTest("a FuelTech unit is actually connected")
        with self.assertRaises(TransportError) as caught:
            usb.UsbTransport()
        self.assertIn("No FuelTech", str(caught.exception))

    @unittest.skipUnless(libusb_available(), "libusb is not installed")
    def test_no_fueltech_device_at_all_is_told_apart_from_a_failure(self):
        if usb.find_units():
            self.skipTest("a FuelTech unit is actually connected")
        with self.assertRaises(usb.NotFound):
            usb.UsbTransport()

    @unittest.skipUnless(libusb_available(), "libusb is not installed")
    def test_every_device_on_the_bus_is_listed_without_opening_it(self):
        lib = usb.load_libusb()
        devices = usb.list_devices(lib)
        for device in devices:
            self.assertRegex(device["id"], r"^[0-9a-f]{4}:[0-9a-f]{4}$")
            self.assertEqual(device["name"] is not None, device["id"].startswith("1c5e:"))
        fueltech = [device["name"] is None for device in devices]
        self.assertEqual(fueltech, sorted(fueltech), "FuelTech's are listed first")
        self.assertRegex(usb.libusb_version(lib) or "1.0.0.0", r"^\d+\.\d+\.\d+\.\d+")

    def test_missing_libusb_is_explained_with_the_install_command(self):
        with self.assertRaises(TransportError) as caught:
            usb.load_libusb(paths=["/nonexistent/libusb-1.0.dylib"], search=False)
        self.assertIn(usb.INSTALL_LIBUSB, str(caught.exception))


class TraceTest(unittest.TestCase):
    def setUp(self):
        self.out = io.StringIO()
        self.clock = FakeClock()
        self.inner = ScriptedTransport(ScriptedDevice(), self.clock)
        self.traced = usb.TraceTransport(self.inner, self.out, self.clock)

    def test_data_passes_through_unchanged_in_both_directions(self):
        request = bytes.fromhex("aa00010f000000bdb9")
        self.traced.write(1, request)
        reply = self.traced.read(0x81, 100)
        self.assertEqual(self.inner.device.transfers, [(1, request)])
        self.assertEqual(reply[:1], b"\xaa")

    def test_every_transfer_is_logged_with_direction_endpoint_and_hex(self):
        self.traced.write(1, bytes.fromhex("aa00010f000000bdb9"))
        self.traced.read(0x81, 100)
        lines = self.out.getvalue().splitlines()
        self.assertRegex(lines[0], r"OUT ep01 +9 aa00010f000000bdb9$")
        self.assertRegex(lines[1], r"IN  ep81 +\d+ aa00018f")

    def test_reads_that_time_out_are_not_logged_as_data(self):
        self.traced.read(0x81, 100)
        self.assertEqual(self.out.getvalue(), "")

    def test_link_errors_are_logged_and_passed_on(self):
        class Broken(ScriptedTransport):
            def write(self, endpoint, data, timeout_ms=1000):
                raise TransportError("pipe error")

        traced = usb.TraceTransport(Broken(ScriptedDevice(), self.clock), self.out, self.clock)
        with self.assertRaises(TransportError):
            traced.write(1, b"\x00")
        self.assertIn("pipe error", self.out.getvalue())

    def test_trace_that_can_no_longer_be_written_does_not_get_in_the_way_of_the_traffic(self):
        # a full disk in the middle of an update must not be what stops it
        class FullDisk(io.StringIO):
            def write(self, text):
                raise OSError(28, "No space left on device")

        traced = usb.TraceTransport(self.inner, FullDisk(), self.clock)
        request = bytes.fromhex("aa00010f000000bdb9")
        traced.write(1, request)
        self.assertEqual(traced.read(0x81, 100)[:1], b"\xaa")
        traced.reopen()
        self.assertEqual(self.inner.device.transfers, [(1, request)])
        self.assertIn("No space left", traced.problem)

    def test_reconnects_are_logged(self):
        self.traced.reopen()
        self.assertIn("reopen", self.out.getvalue())

    def test_recovery_attempts_are_passed_on_and_logged(self):
        self.traced.recover()
        self.assertEqual(self.inner.recoveries, 1)
        self.assertIn("recover", self.out.getvalue())


if __name__ == "__main__":
    unittest.main()
