"""Behaviour of the command layer that the byte-for-byte recordings cannot show:
timing, patience with slow replies, and what happens when the USB link itself fails."""
import unittest

from ftflash.device import Device, DeviceError
from ftflash.transport import TransportError
from tests.support.scripted_device import ScriptedDevice
from tests.support.transports import FakeClock, ScriptedTransport

ECU, DASH, USB = 1, 2, 3
PPC5644A, PIC18, ARM = 1, 4, 5
WRITE_LINE, COMPARE_LINE, WRITE_COMPARE_LINE, ERASE_PAGE, ENTER_STATE = 3842, 3843, 3847, 3841, 3845


class LaggyTransport(ScriptedTransport):
    """Replies become readable only ``lag_ms`` after the request that caused them.

    ``lags`` gives the delay for the 1st, 2nd, ... request; later requests are answered at once.
    Like a real device, replies come out in the order the requests went in.
    """

    def __init__(self, device, clock, lags):
        super().__init__(device, clock)
        self.lags = list(lags)
        self.scheduled = []             # [(due time, endpoint, bytes)] in request order
        self._latest = 0.0

    def write(self, endpoint, data, timeout_ms=1000):
        before = len(self.device.requests)
        super().write(endpoint, data, timeout_ms)
        if len(self.device.requests) > before:
            lag = self.lags.pop(0) if self.lags else 0
            reply = self.device.read(endpoint | 0x80)
            if reply:
                self._latest = max(self._latest, self.clock.now() + lag / 1000.0)
                self.scheduled.append((self._latest, endpoint | 0x80, reply))

    def read(self, endpoint, timeout_ms):
        due = [s for s in self.scheduled if s[1] == endpoint]
        if due and due[0][0] <= self.clock.now() + timeout_ms / 1000.0:
            self.scheduled.remove(due[0])
            if due[0][0] > self.clock.now():
                self.clock.sleep(due[0][0] - self.clock.now())
            return due[0][2]
        if timeout_ms > 0:
            self.clock.sleep(timeout_ms / 1000.0)
        return b""


class FailingWriteTransport(ScriptedTransport):
    def __init__(self, device, clock, failures):
        super().__init__(device, clock)
        self.failures = failures

    def write(self, endpoint, data, timeout_ms=1000):
        if self.failures > 0:
            self.failures -= 1
            raise TransportError("pipe error")
        super().write(endpoint, data, timeout_ms)


def commands(fake):
    return [command for _, _, command, _ in fake.requests]


def request_times(transport, fake):
    """Clock time at which each request's first USB transfer was written."""
    starts = [entry[3] for entry in transport.log if entry[0] == "write" and entry[2][:1] == b"\xaa"]
    assert len(starts) == len(fake.requests)
    return starts


class PatienceTest(unittest.TestCase):
    def test_reply_slower_than_ft_manager_allows_is_accepted_without_resending(self):
        # FT Manager gives a line write 300 ms; a reply after 700 ms must not trigger a resend
        fake, clock = ScriptedDevice(), FakeClock()
        dev = Device(LaggyTransport(fake, clock, lags=[700, 700]), clock=clock)
        self.assertTrue(dev.boot_write_compare_elf(ECU, PPC5644A, 0x10000, bytes(2048)))
        self.assertEqual(commands(fake), [WRITE_COMPARE_LINE, WRITE_COMPARE_LINE])

    def test_missing_reply_is_retried_only_after_three_times_ft_managers_timeout(self):
        fake, clock = ScriptedDevice(plan=[{"cmd": WRITE_COMPARE_LINE, "nth": 1, "action": "drop"}]), FakeClock()
        transport = ScriptedTransport(fake, clock)
        dev = Device(transport, clock=clock)
        dev.boot_write_compare_elf(ECU, PPC5644A, 0x10000, bytes(1024))
        first, second = request_times(transport, fake)
        self.assertGreaterEqual(second - first, 0.9)

    def test_reply_that_shows_up_just_after_giving_up_is_not_taken_as_the_answer_to_the_resend(self):
        # 1st request: refused, but the refusal arrives 10 ms after we stopped waiting.
        # The resend is accepted. Taking the stale refusal for the resend would cause a third send.
        plan = [{"cmd": WRITE_COMPARE_LINE, "nth": 1, "action": "nack", "code": 10, "extra": "0040"}]
        fake, clock = ScriptedDevice(plan=plan), FakeClock()
        dev = Device(LaggyTransport(fake, clock, lags=[910]), clock=clock)
        self.assertTrue(dev.boot_write_compare_elf(ECU, PPC5644A, 0x10000, bytes(1024)))
        self.assertEqual(commands(fake), [WRITE_COMPARE_LINE, WRITE_COMPARE_LINE])

    def test_erase_waits_at_least_fifteen_seconds_per_powerpc_page(self):
        fake, clock = ScriptedDevice(plan=[{"cmd": ERASE_PAGE, "nth": 1, "action": "drop"}]), FakeClock()
        transport = ScriptedTransport(fake, clock)
        Device(transport, clock=clock).boot_erase(ECU, PPC5644A, 0x10000, 0x1FFFF)
        first, second = request_times(transport, fake)
        self.assertGreaterEqual(second - first, 15.0)


class StaleInputTest(unittest.TestCase):
    def test_reply_left_over_from_an_earlier_session_is_not_taken_for_the_first_answer(self):
        # e.g. the tool was stopped while the unit still had an answer waiting to be read
        from tests.support.scripted_device import frame
        fake, clock = ScriptedDevice(), FakeClock()
        leftover = ScriptedDevice()
        leftover.write(1, frame(bytes([0, DASH]), 3840, b"", response=False))
        fake._pending[0x81] += leftover.read(0x81)              # an identify reply from the display processor
        dev = Device(ScriptedTransport(fake, clock), clock=clock)
        dev.discard_stale_input()
        self.assertEqual(dev.boot_get_id(ECU).ci, PPC5644A)

    def test_discarding_stale_input_sends_nothing(self):
        fake, clock = ScriptedDevice(), FakeClock()
        Device(ScriptedTransport(fake, clock), clock=clock).discard_stale_input()
        self.assertEqual(fake.transfers, [])

    def test_discarding_stale_input_survives_a_broken_link(self):
        fake, clock = ScriptedDevice(), FakeClock()

        class DeadTransport(ScriptedTransport):
            def read(self, endpoint, timeout_ms):
                raise TransportError("no device")

        Device(DeadTransport(fake, clock), clock=clock).discard_stale_input()


class LinkFailureTest(unittest.TestCase):
    def test_failed_usb_write_counts_as_a_missing_reply_and_is_retried(self):
        fake, clock = ScriptedDevice(), FakeClock()
        dev = Device(FailingWriteTransport(fake, clock, failures=2), clock=clock)
        info = dev.boot_get_id(ECU)
        self.assertEqual(info.boot_version, 198)

    def test_after_a_link_error_the_connection_is_re_established_before_the_next_try(self):
        # the unit may drop off the bus and come back (FT Manager reconnects by itself too)
        fake, clock = ScriptedDevice(), FakeClock()
        transport = FailingWriteTransport(fake, clock, failures=1)
        dev = Device(transport, clock=clock)
        self.assertEqual(dev.boot_get_id(ECU).boot_version, 198)
        self.assertEqual(transport.recoveries, 1)

    def test_a_link_that_cannot_be_re_established_still_only_counts_as_a_missing_reply(self):
        fake, clock = ScriptedDevice(), FakeClock()

        class Gone(FailingWriteTransport):
            def recover(self):
                raise TransportError("no device")

        dev = Device(Gone(fake, clock, failures=3), clock=clock)
        self.assertEqual(dev.boot_get_id(ECU).boot_version, 198)

    def test_half_received_data_from_before_a_link_error_is_not_joined_to_what_comes_after(self):
        fake, clock = ScriptedDevice(), FakeClock()

        class DropsMidReply(ScriptedTransport):
            cut = True

            def read(self, endpoint, timeout_ms):
                data = super().read(endpoint, timeout_ms)
                if data and self.cut:
                    self.cut = False
                    self.device._pending[endpoint] = bytearray()        # the rest of the reply never arrives
                    self.pending_error = True
                    return data[:5]
                if getattr(self, "pending_error", False):
                    self.pending_error = False
                    raise TransportError("device re-enumerated")
                return data

        dev = Device(DropsMidReply(fake, clock), clock=clock)
        self.assertEqual(dev.boot_get_id(ECU).boot_version, 198)
        self.assertEqual(dev.boot_get_id(DASH).ci, 3)

    def test_answer_that_was_on_its_way_when_the_link_failed_is_not_taken_for_the_next_requests_answer(self):
        # Line 1 goes out and is written, but reading its answer fails once. It is sent again. If the
        # first answer were then taken for the second request's, every later answer would be credited
        # to the line after the one it belongs to - and the refusal of line 2 would never be seen.
        plan = [{"cmd": WRITE_COMPARE_LINE, "nth": 3, "action": "nack", "code": 10, "extra": "0041"}]
        fake, clock = ScriptedDevice(plan=plan), FakeClock()

        class OneReadError(ScriptedTransport):
            failed = False

            def read(inner, endpoint, timeout_ms):
                if fake.requests and not inner.failed:
                    inner.failed = True
                    raise TransportError("pipe error")
                return super().read(endpoint, timeout_ms)

        dev = Device(OneReadError(fake, clock), clock=clock)
        self.assertTrue(dev.boot_write_compare_elf(ECU, PPC5644A, 0x10000, bytes(2048)))
        self.assertEqual(commands(fake), [WRITE_COMPARE_LINE] * 4)      # line 1 twice, line 2 twice

    def test_usb_link_that_stays_broken_ends_in_a_device_error_for_writes(self):
        fake, clock = ScriptedDevice(), FakeClock()
        dev = Device(FailingWriteTransport(fake, clock, failures=10 ** 6), clock=clock)
        with self.assertRaises(DeviceError):
            dev.boot_write_compare_elf(ECU, PPC5644A, 0x10000, bytes(1024))
        self.assertEqual(fake.requests, [])


    def test_screen_progress_message_on_a_broken_link_is_dropped_quietly(self):
        # it is only cosmetic; the next real request reports the broken link properly
        fake, clock = ScriptedDevice(), FakeClock()
        dev = Device(FailingWriteTransport(fake, clock, failures=10 ** 6), clock=clock)
        dev.boot_set_progress(ECU, 2, 50)
        self.assertEqual(fake.requests, [])
        self.assertIn("USB link", dev.last_error)

    def test_processor_reset_request_on_a_broken_link_reports_failure(self):
        fake, clock = ScriptedDevice(), FakeClock()
        dev = Device(FailingWriteTransport(fake, clock, failures=10 ** 6), clock=clock)
        self.assertFalse(dev.boot_reset_ci(ECU))


class Announcing(ScriptedTransport):
    """A unit that also sends the given packets on its own, each at its given time."""

    def __init__(self, device, clock, schedule):
        super().__init__(device, clock)
        self.schedule = sorted(schedule)

    def read(self, endpoint, timeout_ms):
        if endpoint == 0x81 and self.schedule and not self.device._pending[0x81]:
            due, data = self.schedule[0]
            if due <= self.clock.now() + timeout_ms / 1000.0:
                self.schedule.pop(0)
                if due > self.clock.now():
                    self.clock.sleep(due - self.clock.now())
                return data
        return super().read(endpoint, timeout_ms)


def unsolicited(command, payload=bytes(4)):
    from tests.support.scripted_device import frame
    return frame(bytes([0, ECU]), command, payload)


class RealTimeListenTest(unittest.TestCase):
    """The running firmware sends real-time packets on its own; FT Manager never asks for them."""
    REALTIME, BROADCAST = 262, 267

    def rig(self, schedule=()):
        fake, clock = ScriptedDevice(), FakeClock()
        return fake, clock, Device(Announcing(fake, clock, schedule), clock=clock)

    def test_listening_returns_the_firmwares_next_real_time_packet_without_sending_anything(self):
        fake, clock, dev = self.rig([(0.3, unsolicited(self.BROADCAST)),
                                     (0.4, unsolicited(self.REALTIME, b"\x00\x0e\x01\x02"))])
        self.assertEqual(dev.listen_for_realtime(1.0), b"\x00\x0e\x01\x02")
        self.assertEqual(fake.transfers, [])

    def test_listening_gives_up_after_the_time_allowed(self):
        fake, clock, dev = self.rig([(0.3, unsolicited(self.BROADCAST))])
        self.assertIsNone(dev.listen_for_realtime(1.5))
        self.assertGreaterEqual(clock.now(), 1.5)
        self.assertLess(clock.now(), 1.7)

    def test_packet_already_read_before_listening_started_does_not_count(self):
        # it may date from before the map was switched
        fake, clock, dev = self.rig()
        fake._pending[0x81] += unsolicited(self.REALTIME, b"\x00\x0e\x09\x09")
        self.assertIsNotNone(dev.get_status_info(ECU))              # reads past the old packet
        self.assertIsNone(dev.listen_for_realtime(0.5))

    def test_packet_still_waiting_in_the_unit_when_listening_starts_does_not_count_either(self):
        fake, clock, dev = self.rig([(2.0, unsolicited(self.REALTIME, b"\x00\x0e\x00\x02"))])
        fake._pending[0x81] += unsolicited(self.REALTIME, b"\x00\x0e\x09\x09")      # nobody has read this yet
        self.assertIsNone(dev.listen_for_realtime(0.5))
        self.assertEqual(dev.listen_for_realtime(3.0), b"\x00\x0e\x00\x02")

    def test_real_time_packets_are_never_taken_for_the_answer_to_a_request(self):
        fake, clock, dev = self.rig()
        fake._pending[0x81] += unsolicited(self.REALTIME, b"\x00\x0e" + bytes(40))
        self.assertEqual(dev.get_status_info(ECU).version, 55000)
        self.assertEqual(commands(fake), [0])

    def test_listening_on_a_broken_link_reports_nothing_heard(self):
        fake, clock = ScriptedDevice(), FakeClock()

        class DeadTransport(ScriptedTransport):
            def read(self, endpoint, timeout_ms):
                raise TransportError("no device")

        dev = Device(DeadTransport(fake, clock), clock=clock)
        self.assertIsNone(dev.listen_for_realtime(1.0))
        self.assertIn("USB link", dev.last_error)


class WaitForFirmwareTest(unittest.TestCase):
    """After the final restart FT Manager waits for the firmware's broadcast (up to 60 s), then 300 ms,
    then asks for the status once."""
    BROADCAST, STARTUP = 267, 272

    def rig(self, schedule, **fake_options):
        fake, clock = ScriptedDevice(**fake_options), FakeClock()
        transport = Announcing(fake, clock, schedule)
        return fake, clock, transport, Device(transport, clock=clock)

    def test_nothing_is_sent_until_the_firmware_has_announced_itself(self):
        fake, clock, transport, dev = self.rig([(1.0, unsolicited(self.STARTUP)),
                                                (5.0, unsolicited(self.BROADCAST))])
        status = dev.wait_for_firmware(60)
        self.assertEqual(status.version, 55000)
        self.assertEqual(commands(fake), [0])
        self.assertAlmostEqual(request_times(transport, fake)[0], 5.3, places=2)

    def test_status_is_asked_for_once_at_the_end_even_if_no_broadcast_was_heard(self):
        fake, clock, transport, dev = self.rig([])
        self.assertEqual(dev.wait_for_firmware(60).version, 55000)
        self.assertEqual(commands(fake), [0])
        self.assertAlmostEqual(request_times(transport, fake)[0], 60.3, places=2)

    def test_firmware_that_never_answers_gets_ft_managers_ten_status_requests_and_no_more(self):
        fake, clock, transport, dev = self.rig([], plan=[{"cmd": 0, "nth": n, "action": "drop"} for n in range(1, 30)])
        self.assertIsNone(dev.wait_for_firmware(20))
        self.assertEqual(commands(fake), [0] * 10)

    def test_broadcast_heard_early_still_waits_out_a_minimum_time_when_one_is_asked_for(self):
        # FT Manager after a factory reset: not before 21 rounds of 100 ms have passed
        fake, clock, transport, dev = self.rig([(0.5, unsolicited(self.BROADCAST))])
        dev.wait_for_firmware(60, at_least_s=2.1)
        self.assertAlmostEqual(request_times(transport, fake)[0], 2.4, places=2)

    def test_answer_that_does_not_come_from_normal_firmware_does_not_count_as_started(self):
        # e.g. a bootloader-update program answering the status request: it reports no product
        fake, clock, transport, dev = self.rig([], config={"status": {"product_id": 0}})
        self.assertIsNone(dev.wait_for_firmware(5))

    def test_link_that_drops_while_waiting_is_reconnected_and_the_wait_goes_on(self):
        fake, clock = ScriptedDevice(), FakeClock()

        class Dropping(Announcing):
            failures = 3

            def read(inner, endpoint, timeout_ms):
                if inner.failures:
                    inner.failures -= 1
                    raise TransportError("device re-enumerating")
                return super().read(endpoint, timeout_ms)

        transport = Dropping(fake, clock, [(4.0, unsolicited(self.BROADCAST))])
        dev = Device(transport, clock=clock)
        self.assertEqual(dev.wait_for_firmware(60).version, 55000)
        self.assertEqual(transport.recoveries, 3)


class BootPinTimingTest(unittest.TestCase):
    def test_successful_pin_change_settles_for_two_seconds_then_reopens_the_link(self):
        fake, clock = ScriptedDevice(), FakeClock()
        transport = ScriptedTransport(fake, clock)
        self.assertTrue(Device(transport, clock=clock).boot_enter_state(True, True, True, False))
        sent_at = request_times(transport, fake)[0]
        reopened_at = [e[1] for e in transport.log if e[0] == "reopen"]
        self.assertEqual(len(reopened_at), 1)
        self.assertGreaterEqual(reopened_at[0] - sent_at, 2.0)

    def test_request_is_sent_150_ms_after_starting(self):
        fake, clock = ScriptedDevice(), FakeClock()
        transport = ScriptedTransport(fake, clock)
        Device(transport, clock=clock).boot_enter_state(True, True, True, False)
        self.assertAlmostEqual(request_times(transport, fake)[0], 0.150, places=6)

    def test_refused_pin_change_is_retried_after_a_pause_and_the_link_is_reopened_once_at_the_end(self):
        plan = [{"cmd": ENTER_STATE, "nth": n, "action": "nack", "code": 7} for n in (1, 2, 3, 4, 5)]
        fake, clock = ScriptedDevice(plan=plan), FakeClock()
        transport = ScriptedTransport(fake, clock)
        self.assertFalse(Device(transport, clock=clock).boot_enter_state(True, True, True, False))
        times = request_times(transport, fake)
        self.assertEqual(len(times), 5)
        for earlier, later in zip(times, times[1:]):
            self.assertGreaterEqual(later - earlier, 1.5)
        self.assertEqual(transport.reopens, 1)


class SlowChipPacingTest(unittest.TestCase):
    """The old PIC18 USB chip needs pauses that FT Manager hard-codes; keep them."""

    def test_pic18_line_write_pauses_300_ms_before_and_after_sending(self):
        fake, clock = ScriptedDevice(), FakeClock()
        transport = ScriptedTransport(fake, clock)
        Device(transport, clock=clock).boot_write_elf(USB, PIC18, 0x1C00, bytes(128))
        first, second = request_times(transport, fake)
        self.assertAlmostEqual(first, 0.3, places=6)
        self.assertAlmostEqual(second - first, 0.6, places=6)

    def test_pic18_usb_chip_gets_100_ms_between_write_and_compare(self):
        fake, clock = ScriptedDevice(), FakeClock()
        transport = ScriptedTransport(fake, clock)
        Device(transport, clock=clock).boot_write_elf_checked(USB, PIC18, 0x1C00, bytes(64))
        write_at, compare_at = request_times(transport, fake)
        self.assertEqual(commands(fake), [WRITE_LINE, COMPARE_LINE])
        self.assertAlmostEqual(compare_at - write_at, 0.3 + 0.1 + 0.3, places=6)

    def test_pic18_erase_pauses_one_second_before_sending_and_after_the_reply(self):
        fake, clock = ScriptedDevice(), FakeClock()
        transport = ScriptedTransport(fake, clock)
        Device(transport, clock=clock).boot_erase(USB, PIC18, 0x1C00, 0x2F7F)
        self.assertAlmostEqual(request_times(transport, fake)[0], 1.0, places=6)
        self.assertGreaterEqual(clock.now(), 3.0)

    def test_arm_lines_are_not_paced(self):
        fake, clock = ScriptedDevice(), FakeClock()
        transport = ScriptedTransport(fake, clock)
        Device(transport, clock=clock).boot_write_elf_checked(USB, ARM, 0x6800, bytes(128))
        self.assertEqual(clock.now(), 0.0)


class ProgressTest(unittest.TestCase):
    def test_line_writes_report_bytes_done_out_of_total(self):
        seen = []
        fake, clock = ScriptedDevice(), FakeClock()
        dev = Device(ScriptedTransport(fake, clock), clock=clock)
        dev.boot_write_compare_elf(ECU, PPC5644A, 0x10000, bytes(3000), progress=lambda t, d, s: seen.append((t, d, s)))
        self.assertEqual(seen, [(3000, 1024, "write"), (3000, 2048, "write"), (3000, 3000, "write")])

    def test_erase_reports_pages_done_out_of_total(self):
        seen = []
        fake, clock = ScriptedDevice(), FakeClock()
        dev = Device(ScriptedTransport(fake, clock), clock=clock)
        dev.boot_erase(ECU, PPC5644A, 0x10000, 0x40000, progress=lambda t, d, s: seen.append((t, d, s)))
        # one call per page and, like FT Manager, a closing call repeating the total
        self.assertEqual(seen, [(3, 1, "erase"), (3, 2, "erase"), (3, 3, "erase"), (3, 3, "erase")])


class GuardTest(unittest.TestCase):
    def test_chip_type_without_a_known_line_size_is_refused_before_anything_is_sent(self):
        fake, clock = ScriptedDevice(), FakeClock()
        dev = Device(ScriptedTransport(fake, clock), clock=clock)
        with self.assertRaises(DeviceError):
            dev.boot_write_elf(ECU, 6, 0x10000, bytes(64))          # PPC5746B: FT Manager has no line size
        self.assertEqual(fake.transfers, [])

    def test_erase_range_outside_the_flash_map_is_refused_before_anything_is_sent(self):
        fake, clock = ScriptedDevice(), FakeClock()
        dev = Device(ScriptedTransport(fake, clock), clock=clock)
        with self.assertRaises(DeviceError):
            dev.boot_erase(ECU, PPC5644A, 0x100, 0x20000)
        self.assertEqual(fake.transfers, [])

    def test_line_that_never_programs_stops_with_an_error_after_three_rounds_of_erasing_its_page(self):
        # FT Manager erases the page and starts it again for ever: lines before the bad one succeed
        # each time round, which resets its failure count. Flash does not have erases to spare.
        # (Within one round FT Manager's own limit applies: see the recorded "gives up" scenario.)
        rounds = 12                                     # each: lines 0 and 1 accepted, line 2 refused six times
        plan = [{"cmd": WRITE_COMPARE_LINE, "nth": r * 8 + n, "action": "nack", "code": 10, "extra": "0042"}
                for r in range(rounds) for n in range(3, 9)]
        fake, clock = ScriptedDevice(plan=plan), FakeClock()
        dev = Device(ScriptedTransport(fake, clock), clock=clock)
        with self.assertRaises(DeviceError) as caught:
            dev.boot_write_compare_elf(ECU, PPC5644A, 0x10000, bytes(4096))
        self.assertIn("3 rounds", str(caught.exception))
        self.assertEqual(commands(fake).count(ERASE_PAGE), 3)

    def test_memory_read_stops_with_an_error_when_the_device_keeps_refusing(self):
        plan = [{"cmd": 768, "nth": n, "action": "nack", "code": 6} for n in range(1, 200)]
        fake, clock = ScriptedDevice(plan=plan), FakeClock()
        dev = Device(ScriptedTransport(fake, clock), clock=clock)
        with self.assertRaises(DeviceError):
            dev.read_memory(ECU, 4, 0, 4096)
        self.assertEqual(len(fake.requests), 101)

    def test_memory_read_treats_a_reply_carrying_no_data_as_a_failure_instead_of_looping(self):
        plan = [{"cmd": 768, "nth": n, "action": "payload", "hex": "060400000000"} for n in range(1, 200)]
        fake, clock = ScriptedDevice(plan=plan), FakeClock()
        dev = Device(ScriptedTransport(fake, clock), clock=clock)
        with self.assertRaises(DeviceError):
            dev.read_memory(ECU, 4, 0, 4096)


if __name__ == "__main__":
    unittest.main()
