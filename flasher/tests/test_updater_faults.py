"""What the update procedure does when things go wrong, and how it resumes afterwards."""
import os
import unittest

from ftflash.device import Device
from ftflash.updater import Refused, UpdateError
from tests.test_updater import CURRENT_LOADERS, DASH, ECU, OLD_UNIT, USB, RecordingUi, Tap, UpdaterCase

ID, ERASE, LINE, COMPARE, PINS, WRITE, SLOT, CRC, VERSION = 3840, 3841, 3842, 3843, 3845, 3847, 3849, 3851, 3852
USB_STATUS = 3854
PPC5644A, PPC5645S, ARM = 1, 3, 5
ECU_CRC_SLOT, DASH_CRC_SLOT, USB_CRC_SLOT = 0xFFC00, 0x1FFC00, 129032


def count(tap, token):
    return sum(1 for _, t in tap.requests if t == token)


def index_of(tap, token):
    return next(i for i, (_, t) in enumerate(tap.requests) if t == token)


class FaultCase(UpdaterCase):
    def assert_fully_updated(self, ecu):
        self.assertEqual(ecu.bricked, [])
        self.assertEqual((ecu.chip(ECU).running.name, ecu.chip(DASH).running.name, ecu.chip(USB).running.name),
                         ("FT550_ECU", "Interface EN", "USB"))
        self.assertEqual((ecu.chip(ECU).boot_version, ecu.chip(DASH).boot_version, ecu.chip(USB).boot_version),
                         (198, 198, 235))
        self.assertEqual(ecu.version, 57200)
        ecu_image, dash_image = self.image("FT550_ECU"), self.image("Interface EN")
        self.assertEqual(ecu.chip(ECU).read(ecu_image.start, len(ecu_image.data)), ecu_image.data)
        self.assertEqual(ecu.chip(DASH).read(dash_image.start, len(dash_image.data)), dash_image.data)

    def reference_run(self):
        """An undisturbed update of the old unit, for locating points to interrupt at."""
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        self.updater(clock, device).run()
        return tap

    def rerun(self, clock, ecu, ui=None, **options):
        """Plug the cable back in and run the update again over a fresh connection."""
        tap = Tap(ecu)
        return tap, self.updater(clock, Device(tap, clock=clock), ui=ui, **options).run()

    def unit_with_display_bootloader_rewrite_under_way_behind_a_running_engine(self, wait=2.5):
        # e.g. an update that was stopped just after it started the display's bootloader updater
        clock, ecu, tap, device = self.rig(**dict(OLD_UNIT, ecu_boot=198))
        m = self.image("Bootloader Interface")
        device.boot_enter_state(True, True, True, False)
        device.boot_erase(DASH, PPC5645S, m.start, DASH_CRC_SLOT + 1024)
        device.boot_write_compare_elf(DASH, PPC5645S, m.start, m.data)
        device.boot_write_crc(DASH, PPC5645S, DASH_CRC_SLOT, m.crc32_block)
        device.boot_enter_state(True, False, False, False)          # returns 2 s after both processors started
        started = ecu.chip(DASH).started_at
        clock.sleep(wait)                                           # 2.5: the display is erasing its bootloader
        self.assertEqual(ecu.chip(ECU).mode, "app")
        self.assertEqual(ecu.chip(DASH).mode, "updater")
        return clock, ecu, started


class TransientFaultTest(FaultCase):
    def test_lost_requests_and_replies_do_not_stop_the_update(self):
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        for command, dev, nth in ((WRITE, ECU, 2), (WRITE, DASH, 5), (ERASE, ECU, 3), (ID, DASH, 1),
                                  (LINE, USB, 4), (COMPARE, USB, 9), (CRC, ECU, 1), (VERSION, ECU, 1)):
            ecu.inject("lose-request", command, dev, nth)
        for command, dev, nth in ((WRITE, ECU, 4), (ERASE, DASH, 2), (LINE, USB, 11), (SLOT, USB, 1)):
            ecu.inject("lose-reply", command, dev, nth)
        self.updater(clock, device).run()
        self.assert_fully_updated(ecu)

    def test_refused_requests_are_repeated(self):
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        for command, dev, nth in ((WRITE, ECU, 3), (ERASE, DASH, 1), (LINE, USB, 2), (ID, ECU, 2)):
            ecu.inject("refuse", command, dev, nth)
        self.updater(clock, device).run()
        self.assert_fully_updated(ecu)

    def test_line_that_fails_to_program_gets_its_page_erased_and_written_again(self):
        clock, ecu, tap, device = self.rig(**CURRENT_LOADERS)
        ecu.inject("bad-write", WRITE, ECU, 3)
        self.updater(clock, device).run()
        image = self.image("FT550_ECU")
        self.assertEqual(ecu.chip(ECU).read(image.start, len(image.data)), image.data)
        self.assertEqual(count(tap, ("erase", ECU, 0)), 2)
        self.assertEqual(count(tap, ("erase", ECU, 1)), 1)


class VerificationTest(FaultCase):
    def test_engine_image_with_a_wrong_checksum_is_written_again(self):
        clock, ecu, tap, device = self.rig(**CURRENT_LOADERS)
        ecu.inject("wrong-checksum", CRC, ECU, 1)
        ui = RecordingUi()
        report = self.updater(clock, device, ui=ui).run()
        self.assertEqual(count(tap, ("erase", ECU, 0)), 2)
        self.assertEqual(count(tap, ("crc", ECU)), 2)
        self.assertEqual(report.after.version, 57200)
        self.assertTrue(any("FT550_ECU" in w for w in ui.warnings), ui.warnings)

    def test_display_image_with_a_wrong_checksum_is_written_again(self):
        clock, ecu, tap, device = self.rig(**CURRENT_LOADERS)
        ecu.inject("wrong-checksum", CRC, DASH, 1)
        self.updater(clock, device).run()
        self.assertEqual(count(tap, ("erase", DASH, 0)), 2)

    def test_bridge_image_with_a_wrong_checksum_is_written_again(self):
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        ecu.inject("wrong-checksum", CRC, USB, 2)                # the bridge firmware (second bridge image)
        self.updater(clock, device).run()
        self.assert_fully_updated(ecu)
        self.assertEqual(count(tap, ("crc", USB)), 3)

    def test_checksum_that_never_matches_stops_the_update_with_the_unit_still_in_update_mode(self):
        clock, ecu, tap, device = self.rig(**CURRENT_LOADERS)
        for nth in (1, 2, 3, 4, 5):
            ecu.inject("wrong-checksum", CRC, ECU, nth)
        with self.assertRaises(UpdateError) as caught:
            self.updater(clock, device).run()
        message = str(caught.exception)
        self.assertIn("FT550_ECU", message)
        self.assertIn("update mode", message)
        self.assertEqual(count(tap, ("crc", ECU)), 3)              # three attempts, like FT Manager offers
        self.assertEqual(count(tap, ("pins", 1, 0, 0, 0)), 0)      # never restarted into unverified firmware
        self.assertEqual(count(tap, ("version",)), 0)
        self.assertEqual(ecu.chip(ECU).mode, "boot")
        self.assertEqual(ecu.bricked, [])

    def test_failed_factory_reset_request_stops_before_the_restart(self):
        clock, ecu, tap, device = self.rig(**dict(CURRENT_LOADERS, version=58000))
        ecu.inject("refuse", SLOT, ECU, 1)
        with self.assertRaises(UpdateError):
            self.updater(clock, device, allow_factory_reset=True).run()
        self.assertEqual(count(tap, ("pins", 1, 0, 0, 0)), 0)
        self.assertFalse(ecu.maps_were_reset)


class InterruptionTest(FaultCase):
    def test_cable_pulled_during_the_backup_changes_nothing(self):
        clock, ecu, tap, device = self.rig(unplug_after=40, **OLD_UNIT)
        with self.assertRaises(UpdateError) as caught:
            self.updater(clock, device).run()
        self.assertIn("Nothing was changed", str(caught.exception))
        self.assertEqual(count(tap, ("pins", 1, 1, 1, 0)), 0)
        self.assertEqual(ecu.chip(ECU).mode, "app")
        self.assertEqual(os.listdir(self.tmp), [])

    def test_cable_pulled_while_writing_the_engine_image_can_be_resumed(self):
        cut = index_of(self.reference_run(), ("crc", ECU)) - 3          # inside the last image
        clock, ecu, tap, device = self.rig(unplug_after=cut, **OLD_UNIT)
        maps = bytes(ecu.eeprom[4096:])
        with self.assertRaises(UpdateError) as caught:
            self.updater(clock, device).run()
        self.assertIn("run the update again", str(caught.exception))
        self.assertEqual(ecu.bricked, [])
        tap2, report = self.rerun(clock, ecu)
        self.assert_fully_updated(ecu)
        self.assertTrue(report.recovery)
        self.assertIsNone(report.backup_path)
        self.assertEqual(count(tap2, ("read",)), 0)
        self.assertEqual(bytes(ecu.eeprom[4096:]), maps)

    def test_update_can_be_resumed_wherever_the_cable_is_pulled(self):
        length = len(self.reference_run().requests)
        first_change = 125                                           # just past the backup
        for cut in range(first_change, length + 9, 9):
            with self.subTest(cut=cut):
                clock, ecu, tap, device = self.rig(unplug_after=cut, **OLD_UNIT)
                try:
                    self.updater(clock, device).run()
                except UpdateError:
                    pass
                self.assertEqual(ecu.bricked, [], "bricked by the interrupted run itself")
                self.rerun(clock, ecu, reinstall=True)
                self.assert_fully_updated(ecu)

    def assert_stops_with_an_explanation(self, cut, **options):
        clock, ecu, tap, device = self.rig(unplug_after=cut, **OLD_UNIT)
        with self.assertRaises(UpdateError) as caught:              # and nothing else, e.g. a raw device error
            self.updater(clock, device, **options).run()
        self.assertNotEqual(str(caught.exception), "")
        self.assertEqual(ecu.bricked, [])
        return str(caught.exception)

    def test_cable_pulled_at_any_request_up_to_entering_update_mode_stops_with_an_explanation(self):
        last = index_of(self.reference_run(), ("pins", 1, 1, 1, 0)) + 12
        for cut in range(1, last):
            with self.subTest(cut=cut):
                self.assert_stops_with_an_explanation(cut)

    def test_cable_pulled_at_any_request_while_the_bridge_is_updated_stops_with_an_explanation(self):
        # every single request from entering update mode to the first engine image (backup left out to save time)
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        self.updater(clock, device, skip_backup=True).run()
        first, last = index_of(tap, ("pins", 1, 1, 1, 0)) - 2, index_of(tap, ("erase", ECU, 0)) + 5
        for cut in range(first, last):
            with self.subTest(cut=cut):
                self.assert_stops_with_an_explanation(cut, skip_backup=True)

    def test_cable_pulled_while_entering_update_mode_says_that_nothing_was_written(self):
        cut = index_of(self.reference_run(), ("pins", 1, 1, 1, 0))
        message = self.assert_stops_with_an_explanation(cut)
        self.assertIn("Nothing was written", message)

    def test_cable_pulled_at_the_final_restart_says_that_everything_was_written(self):
        reference = self.reference_run()
        cut = max(i for i, (_, t) in enumerate(reference.requests) if t == ("pins", 1, 0, 0, 0))
        clock, ecu, tap, device = self.rig(unplug_after=cut + 1, **OLD_UNIT)    # it goes out; nothing comes back
        with self.assertRaises(UpdateError) as caught:
            self.updater(clock, device).run()
        self.assertIn("Everything was written", str(caught.exception))
        self.assertIn("ignition off and on", str(caught.exception))

    def test_cable_pulled_just_as_a_bootloader_rewrite_starts_says_to_leave_the_unit_powered(self):
        cut = index_of(self.reference_run(), ("pins", 1, 0, 1, 0)) + 1      # the start command goes out, then silence
        clock, ecu, tap, device = self.rig(unplug_after=cut, **OLD_UNIT)
        with self.assertRaises(UpdateError) as caught:
            self.updater(clock, device).run()
        self.assertIn("leave the unit powered", str(caught.exception))
        self.assertEqual(ecu.bricked, [])
        self.rerun(clock, ecu)
        self.assert_fully_updated(ecu)

    def test_failure_before_any_bootloader_rewrite_does_not_mention_one(self):
        clock, ecu, tap, device = self.rig(**CURRENT_LOADERS)
        for nth in (1, 2, 3):
            ecu.inject("wrong-checksum", CRC, DASH, nth)
        with self.assertRaises(UpdateError) as caught:
            self.updater(clock, device).run()
        self.assertNotIn("bootloader rewrite", str(caught.exception))

    def test_power_cut_while_writing_an_image_can_be_resumed_after_power_returns(self):
        cut = index_of(self.reference_run(), ("crc", DASH)) - 2
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        ecu.power_cut_at_request = cut
        with self.assertRaises(UpdateError):
            self.updater(clock, device).run()
        self.assertEqual(ecu.bricked, [])
        ecu.power_on()
        self.rerun(clock, ecu)
        self.assert_fully_updated(ecu)

    def test_power_cut_during_a_bootloader_rewrite_is_the_one_thing_that_cannot_be_recovered(self):
        # Same exposure as with FT Manager: the processor is rewriting its own bootloader.
        reference = self.reference_run()
        started = reference.requests[index_of(reference, ("pins", 1, 0, 1, 0))][0]
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        ecu.power_cut_at_time = started + 5.0                       # the rewrite runs from 4 s to 8.5 s
        ui = RecordingUi()
        with self.assertRaises(UpdateError):
            self.updater(clock, device, ui=ui).run()
        self.assertEqual(ecu.bricked, ["ECU"])
        self.assertTrue(any("do not switch off" in stage for stage in ui.stages), ui.stages)


class ResetSafetyTest(FaultCase):
    def unit_with_engine_bootloader_rewrite_under_way(self):
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        m = self.image("Bootloader ECU")
        device.boot_enter_state(True, True, True, False)
        device.boot_erase(ECU, PPC5644A, m.start, ECU_CRC_SLOT + 1024)
        device.boot_write_compare_elf(ECU, PPC5644A, m.start, m.data)
        device.boot_write_crc(ECU, PPC5644A, ECU_CRC_SLOT, m.crc32_block)
        device.boot_enter_state(True, False, True, False)           # returns 2 s after the updater started
        started = ecu.chip(ECU).started_at
        clock.sleep(2.5)                                            # 4.5 s in: erasing the old bootloader
        return clock, ecu, started

    def test_update_started_while_a_bootloader_is_being_rewritten_waits_instead_of_resetting(self):
        clock, ecu, started = self.unit_with_engine_bootloader_rewrite_under_way()
        ui = RecordingUi()
        tap, report = self.rerun(clock, ecu, ui=ui)
        self.assert_fully_updated(ecu)
        self.assertTrue(any("waiting" in note for note in ui.notes), ui.notes)
        first_pin_change = next(t for t, token in tap.requests if token[0] == "pins")
        self.assertGreaterEqual(first_pin_change, started + 9.5)    # the rewrite is over by then

    def test_bootloader_rewrite_that_stops_reporting_is_given_thirty_quiet_seconds_then_taken_as_done(self):
        clock, ecu, started = self.unit_with_engine_bootloader_rewrite_under_way()
        ecu.updater_quiet_when_done = True                          # answers while working, then says nothing
        tap, report = self.rerun(clock, ecu)
        self.assert_fully_updated(ecu)
        first_pin_change = next(t for t, token in tap.requests if token[0] == "pins")
        self.assertGreaterEqual(first_pin_change, started + 9.5 + 30)

    def test_display_bootloader_rewrite_behind_a_running_engine_is_waited_for_before_any_reset(self):
        clock, ecu, started = self.unit_with_display_bootloader_rewrite_under_way_behind_a_running_engine()
        ui = RecordingUi()
        tap, report = self.rerun(clock, ecu, ui=ui)
        self.assertEqual(ecu.bricked, [])
        self.assert_fully_updated(ecu)
        self.assertFalse(report.recovery)                           # the engine firmware answered: a normal update
        self.assertTrue(any("waiting" in note for note in ui.notes), ui.notes)
        first_pin_change = next(t for t, token in tap.requests if token[0] == "pins")
        self.assertGreaterEqual(first_pin_change, started + 9.5)

    def test_display_bootloader_rewrite_is_waited_for_even_when_the_backup_is_skipped(self):
        clock, ecu, started = self.unit_with_display_bootloader_rewrite_under_way_behind_a_running_engine()
        self.rerun(clock, ecu, skip_backup=True)
        self.assertEqual(ecu.bricked, [])
        self.assert_fully_updated(ecu)

    def test_bridge_bootloader_rewrite_behind_a_running_engine_is_waited_for_before_the_bridge_is_touched(self):
        clock, ecu, tap, device = self.rig(**dict(OLD_UNIT, ecu_boot=198, dash_boot=198))
        m = self.image("USB BootUpdater")
        device.boot_enter_state(False, False, False, True)          # bridge into its bootloader; processors keep running
        device.boot_erase(USB, ARM, m.start, m.end)
        device.boot_write_elf_checked(USB, ARM, m.start, m.data)
        device.boot_write_memory(USB, ARM, 1, USB_CRC_SLOT, bytes([m.crc16 >> 8, m.crc16 & 0xFF]))
        device.boot_enter_state(False, False, False, False)         # the bridge runs its updater; returns 2 s later
        started = ecu.chip(USB).started_at
        clock.sleep(2.5)
        self.assertEqual(ecu.chip(USB).mode, "updater")
        tap2, report = self.rerun(clock, ecu, skip_backup=True)
        self.assertEqual(ecu.bricked, [])
        self.assert_fully_updated(ecu)
        first_pin_change = next(t for t, token in tap2.requests if token[0] == "pins")
        self.assertGreaterEqual(first_pin_change, started + 9.5)

    def test_scattered_unanswered_polls_during_a_slow_bootloader_rewrite_are_not_taken_for_finished(self):
        # six polls without an answer mean "carry on" only if nothing was heard in between
        from ftflash import packet
        status_request = packet.build(ECU, 0)

        class Patchy(Tap):
            """Loses every status request to the engine processor during six 7-second spells."""
            started = None

            def write(inner, endpoint, data, timeout_ms=1000):
                now = inner.ecu.clock.now()
                if inner.started is None and bytes(data) == packet.build(USB, PINS, bytes([1, 0, 0, 1, 0])):
                    inner.started = now
                if inner.started is not None and bytes(data) == status_request:
                    since = now - inner.started
                    if since < 80 and since % 10 < 7 and since >= 20:
                        return
                super().write(endpoint, data, timeout_ms)

        clock, ecu, _, _ = self.rig(**OLD_UNIT)
        ecu.updater_pace = 12           # this unit's updaters idle 48 s, then erase and write until 102 s
        tap = Patchy(ecu)
        self.updater(clock, Device(tap, clock=clock)).run()
        self.assertEqual(ecu.bricked, [])
        back = next(t for t, token in tap.requests if token == ("pins", 1, 1, 1, 0) and tap.started is not None
                    and t > tap.started)
        self.assertGreaterEqual(back - tap.started, 9.5 * 12 - 2.0)        # 2 s: the pin change itself settles

    def test_updater_programs_that_fall_silent_once_done_are_handled_like_ft_manager_handles_them(self):
        # FT Manager: after the 10 s wait, six unanswered status requests mean "carry on"
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        ecu.updater_quiet_when_done = True
        self.updater(clock, device).run()
        self.assert_fully_updated(ecu)

    def test_unconfirmed_start_of_a_bootloader_update_is_not_repeated_when_it_took_effect(self):
        reference = self.reference_run()
        start = index_of(reference, ("pins", 1, 0, 1, 0))
        earlier_pin_changes = sum(1 for _, t in reference.requests[:start] if t[0] == "pins")
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        ecu.inject("lose-reply", PINS, USB, earlier_pin_changes + 1)
        self.updater(clock, device).run()
        self.assert_fully_updated(ecu)
        self.assertEqual(count(tap, ("pins", 1, 0, 1, 0)), 1)

    def test_start_of_a_bootloader_update_that_never_arrived_is_sent_again(self):
        reference = self.reference_run()
        start = index_of(reference, ("pins", 1, 0, 1, 0))
        earlier_pin_changes = sum(1 for _, t in reference.requests[:start] if t[0] == "pins")
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        ecu.inject("lose-request", PINS, USB, earlier_pin_changes + 1)
        self.updater(clock, device).run()
        self.assert_fully_updated(ecu)
        self.assertEqual(count(tap, ("pins", 1, 0, 1, 0)), 2)

    def test_updater_reporting_an_error_stops_the_update_without_another_reset(self):
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        ecu.updater_result = 6                                       # "finished with error"
        with self.assertRaises(UpdateError) as caught:
            self.updater(clock, device).run()
        self.assertIn("do not switch it off", str(caught.exception))
        last_pins = [t for _, t in tap.requests if t[0] == "pins"][-1]
        self.assertEqual(last_pins, ("pins", 0, 1, 1, 0))            # the one that started the bridge updater


class EarlyStopTest(FaultCase):
    def test_answer_left_over_from_an_earlier_session_does_not_pass_for_the_units_current_state(self):
        clock, ecu, tap, device = self.rig(**CURRENT_LOADERS)
        from ftflash import packet
        ecu.broadcast_enabled = False
        tap.write(1, packet.build(ECU, 0))                          # "status?" - and the answer is never read
        clock.sleep(1.0)
        device.boot_enter_state(True, True, True, False)            # the unit is now in update mode
        self.assertTrue(ecu._pending[0x81], "the old answer should still be waiting in the unit")
        plan = self.updater(clock, Device(Tap(ecu), clock=clock)).plan()
        self.assertEqual(plan.state, "bootloader")                  # not "running firmware 5.50"
        self.assertIsNone(plan.refusal)

    def test_engine_processor_that_does_not_identify_in_update_mode_gets_the_unit_restarted_untouched(self):
        clock, ecu, tap, device = self.rig(**CURRENT_LOADERS)
        for nth in range(1, 40):
            ecu.inject("lose-request", ID, ECU, nth)
        with self.assertRaises(UpdateError) as caught:
            self.updater(clock, device).run()
        self.assertIn("nothing was changed", str(caught.exception).lower())
        self.assertFalse(any(t[0] in ("erase", "write", "line", "slot", "version") for _, t in tap.requests))
        self.assertEqual([t for _, t in tap.requests if t[0] == "pins"][-1], ("pins", 1, 0, 0, 0))
        self.assertEqual(device.wait_for_firmware(60).version, 55000)


class BridgeStatusTest(FaultCase):
    """FT Manager decides from the bridge's status reply whether a bridge image is written at all.

    Without that reply it writes nothing (its update fails). ftflash must not guess either.
    """

    def lose_bridge_status_after_the_first(self, ecu, replies=40):
        for nth in range(2, 2 + replies):               # the first one is the look before touching anything
            ecu.inject("lose-request", USB_STATUS, USB, nth)

    def assert_bridge_not_written(self, tap):
        touched = [t for _, t in tap.requests if t[0] in ("erase", "write", "compare", "slot", "crc") and USB in t[1:2]]
        self.assertEqual(touched, [])
        self.assertEqual(count(tap, ("pins", 0, 1, 1, 1)), 0)

    def test_bridge_that_stops_answering_its_status_request_is_not_rewritten(self):
        clock, ecu, tap, device = self.rig(**CURRENT_LOADERS)       # bridge already current: nothing to write
        self.lose_bridge_status_after_the_first(ecu)
        with self.assertRaises(UpdateError) as caught:
            self.updater(clock, device).run()
        self.assertIn("USB bridge", str(caught.exception))
        self.assert_bridge_not_written(tap)
        self.assertEqual(ecu.chip(USB).running.name, "factory USB")

    def test_unit_is_restarted_untouched_when_the_bridge_status_goes_missing(self):
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        self.lose_bridge_status_after_the_first(ecu)
        with self.assertRaises(UpdateError) as caught:
            self.updater(clock, device).run()
        self.assertIn("restarted normally", str(caught.exception))
        self.assert_bridge_not_written(tap)
        self.assertFalse(any(t[0] in ("erase", "write", "line", "slot", "version") for _, t in tap.requests))
        self.assertEqual([t for _, t in tap.requests if t[0] == "pins"][-1], ("pins", 1, 0, 0, 0))
        self.assertEqual(device.wait_for_firmware(60).version, 50000)
        self.assertEqual(ecu.bricked, [])

    def test_status_reply_lost_only_now_and_then_does_not_stop_the_update(self):
        # the request is repeated three times, like FT Manager's
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        for nth in (2, 3, 5):
            ecu.inject("lose-request", USB_STATUS, USB, nth)
        self.updater(clock, device).run()
        self.assert_fully_updated(ecu)

    def test_unit_being_resumed_stays_in_update_mode_when_the_bridge_status_goes_missing(self):
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        device.boot_enter_state(True, True, True, False)
        self.lose_bridge_status_after_the_first(ecu)
        with self.assertRaises(UpdateError) as caught:
            self.updater(clock, device).run()
        self.assertIn("still in update mode", str(caught.exception))
        self.assert_bridge_not_written(tap)
        self.assertEqual(count(tap, ("pins", 1, 0, 0, 0)), 0)
        self.assertEqual(ecu.chip(ECU).mode, "boot")

    def test_bridge_firmware_written_while_the_processors_wait_must_bring_the_engine_bootloader_back_into_reach(self):
        # FT Manager's check after writing bridge firmware: the engine bootloader answers through it.
        # The bridge merely reporting a new version is not enough in a normal update.
        reference = self.reference_run()
        after_bridge_firmware = [i for i, (_, t) in enumerate(reference.requests) if t == ("crc", USB)][1]
        engine_ids_before = sum(1 for _, t in reference.requests[:after_bridge_firmware] if t == ("id", ECU))
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        for nth in range(engine_ids_before + 1, engine_ids_before + 200):
            ecu.inject("lose-request", ID, ECU, nth)
        with self.assertRaises(UpdateError) as caught:
            self.updater(clock, device).run()
        self.assertIn("did not come back", str(caught.exception))
        self.assertFalse(any(t[0] in ("erase", "write", "crc-block") and t[1] in (ECU, DASH) for _, t in tap.requests))


class UnusableAnswerTest(FaultCase):
    """An answer that cannot be decoded, or a link that dies where no step has its own handling,
    must still end in a statement about the unit's state, not in a raw error."""

    class Garbled(Device):
        def __init__(self, transport, clock, garble):
            super().__init__(transport, clock=clock)
            self.garble, self.identifies = garble, []

        def boot_get_id(self, dev):
            self.identifies.append(dev)
            if self.garble(dev, self.identifies):
                from ftflash.device import DeviceError
                raise DeviceError("bootloader identify reply too short (5 bytes)")
            return super().boot_get_id(dev)

    def test_engine_bootloader_whose_identity_cannot_be_decoded_gets_the_unit_restarted_untouched(self):
        # same as one that does not answer: nothing has been written to it, so its firmware can run again
        clock, ecu, tap, _ = self.rig(**CURRENT_LOADERS)
        device = self.Garbled(tap, clock, lambda dev, seen: dev == ECU)
        with self.assertRaises(UpdateError) as caught:
            self.updater(clock, device).run()
        message = str(caught.exception)
        self.assertIn("too short", message)
        self.assertIn("restarted normally", message)
        self.assertFalse(any(t[0] in ("erase", "write", "line", "slot", "version") for _, t in tap.requests))
        self.assertEqual([t for _, t in tap.requests if t[0] == "pins"][-1], ("pins", 1, 0, 0, 0))

    def test_failure_in_a_step_without_handling_of_its_own_is_reported_with_the_units_state(self):
        from ftflash.device import DeviceError

        class Surprising(Device):
            def boot_set_version(self, version, language, can=False):
                raise DeviceError("something unforeseen")

        clock, ecu, tap, _ = self.rig(**CURRENT_LOADERS)
        with self.assertRaises(UpdateError) as caught:
            self.updater(clock, Surprising(tap, clock=clock)).run()
        message = str(caught.exception)
        self.assertIn("something unforeseen", message)
        self.assertIn("update mode", message)
        self.assertIn("run the update again", message)

    def test_failure_before_this_run_changed_anything_says_so(self):
        from ftflash.device import DeviceError

        class Surprising(Device):
            def get_status_info(self, dev=ECU, attempts=10):
                if dev == DASH:
                    raise DeviceError("something unforeseen")
                return super().get_status_info(dev, attempts)

        clock, ecu, tap, _ = self.rig(**CURRENT_LOADERS)
        with self.assertRaises(UpdateError) as caught:
            self.updater(clock, Surprising(tap, clock=clock)).run()
        self.assertIn("Nothing was changed", str(caught.exception))
        self.assertFalse(any(t[0] in ("pins", "erase", "write", "line", "slot", "version") for _, t in tap.requests))

    def test_undecodable_answer_while_looking_at_the_unit_is_a_refusal(self):
        clock, ecu, tap, plain = self.rig(**CURRENT_LOADERS)
        plain.boot_enter_state(True, True, True, False)
        device = self.Garbled(tap, clock, lambda dev, seen: True)
        plan = self.updater(clock, device).plan()
        self.assertIn("could not be examined", plan.refusal)
        with self.assertRaises(Refused):
            self.updater(clock, device).run()


class RestartAfterEarlyStopTest(FaultCase):
    def test_restart_that_is_not_confirmed_is_reported_with_what_to_do(self):
        clock, ecu, tap, device = self.rig(**CURRENT_LOADERS)
        for nth in range(1, 40):
            ecu.inject("lose-request", ID, ECU, nth)            # the engine bootloader never identifies itself
        for nth in range(2, 40):
            ecu.inject("lose-request", PINS, USB, nth)          # and then the bridge ignores the restart request
        with self.assertRaises(UpdateError) as caught:
            self.updater(clock, device).run()
        message = str(caught.exception)
        self.assertIn("ignition off and on", message)
        self.assertNotIn("restarted normally", message)
        self.assertIn("Nothing was changed on the engine or display processor", message)


class RecoveryTest(FaultCase):
    def test_unit_found_in_update_mode_is_updated_without_a_backup(self):
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        device.boot_enter_state(True, True, True, False)
        report = self.updater(clock, device).run()
        self.assert_fully_updated(ecu)
        self.assertTrue(report.recovery)
        self.assertIsNone(report.before)
        self.assertEqual(os.listdir(self.tmp), [])

    def test_unit_whose_bridge_firmware_was_left_erased_is_recovered_through_the_bridge_bootloader(self):
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        m = self.image("USB")
        device.boot_enter_state(True, True, True, False)
        device.boot_enter_state(False, True, True, True)
        device.boot_erase(USB, 5, m.start, m.end)                    # bridge now has no firmware at all
        ecu.power_off()
        ecu.power_on()
        self.assertEqual(ecu.chip(USB).mode, "boot")
        self.rerun(clock, ecu)                                       # repairs the bridge and stops there
        self.assertEqual(ecu.chip(USB).running.name, "USB")
        self.rerun(clock, ecu)                                       # the update proper
        self.assert_fully_updated(ecu)

    def test_stuck_bridge_whose_bootloader_does_not_answer_the_status_request_is_still_repaired(self):
        # it identified itself as an ARM bridge in its bootloader: that says which image fits
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        m = self.image("USB")
        device.boot_enter_state(True, True, True, False)
        device.boot_enter_state(False, True, True, True)
        device.boot_erase(USB, 5, m.start, m.end)
        ecu.power_off()
        ecu.power_on()
        ecu.bridge_bootloader_reports_status = False
        self.rerun(clock, ecu)
        self.assertEqual(ecu.chip(USB).running.name, "USB")
        self.rerun(clock, ecu)
        self.assert_fully_updated(ecu)

    def test_unit_in_update_mode_gets_nothing_written_if_the_firmware_is_for_another_product(self):
        clock, ecu, tap, device = self.rig(**dict(OLD_UNIT, product_id=600))
        device.boot_enter_state(True, True, True, False)
        with self.assertRaises(UpdateError) as caught:
            self.updater(clock, device).run()
        self.assertIn("FT600", str(caught.exception))
        self.assertFalse(any(t[0] in ("erase", "write", "line", "slot") for _, t in tap.requests))

    def test_unit_in_update_mode_without_a_language_setting_needs_the_language(self):
        clock, ecu, tap, device = self.rig(**dict(CURRENT_LOADERS, language=9))
        device.boot_enter_state(True, True, True, False)
        with self.assertRaises(UpdateError):
            self.updater(clock, device).run()
        self.assertFalse(any(t[0] in ("erase", "write") for _, t in tap.requests))
        self.updater(clock, device, language="PT").run()
        self.assertEqual(ecu.chip(DASH).running.name, "Interface PT")

    def test_forcing_recovery_of_a_silent_unit_tries_update_mode_and_says_so_if_nothing_answers(self):
        clock, ecu, tap, device = self.rig(**CURRENT_LOADERS)
        ecu.chip(ECU).mode = ecu.chip(DASH).mode = "dead"
        with self.assertRaises(UpdateError) as caught:
            self.updater(clock, device, force_recover=True).run()
        self.assertNotIsInstance(caught.exception, Refused)
        self.assertEqual(count(tap, ("pins", 1, 1, 1, 0)), 1)
        self.assertFalse(any(t[0] in ("erase", "write", "line", "slot") for _, t in tap.requests))


if __name__ == "__main__":
    unittest.main()
