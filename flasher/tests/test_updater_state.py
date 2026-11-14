"""How the updater reads the unit's condition, and what it will not do on a guess.

Every case in this file was first demonstrated as a real problem by an independent review of
an earlier version: a healthy unit taken for an interrupted update, a bootloader rewrite that
went unnoticed, a reset repeated too late, a factory reset forgotten when resuming.
"""
import unittest

from ftflash import packet
from ftflash.device import Device
from ftflash.transport import TransportError
from ftflash.updater import RESET_QUARANTINE_S, Refused, UpdateError
from tests.test_updater import CURRENT_LOADERS, DASH, ECU, OLD_UNIT, USB, RecordingUi, Tap
from tests.test_updater_faults import ARM, PINS, USB_STATUS, FaultCase, count, index_of

STATUS = 0
WRITES = ("erase", "write", "line", "slot", "crc-block", "version")


def pins(tap):
    return [token for _, token in tap.requests if token[0] == "pins"]


class SlowFirmwareTest(FaultCase):
    """Ignition switched on a moment ago: the firmware does not answer the first status requests."""

    def unit_just_switched_on(self, **unit):
        clock, ecu, tap, device = self.rig(**unit)
        ecu.boot_seconds = 7.0                      # the first ten status requests take 6.5 s
        ecu.power_off()
        clock.sleep(1.0)
        ecu.power_on()
        clock.sleep(0.5)
        return clock, ecu, tap, device

    def test_firmware_that_is_still_starting_is_recognised_as_a_running_unit(self):
        clock, ecu, tap, device = self.unit_just_switched_on(**CURRENT_LOADERS)
        plan = self.updater(clock, device).plan()
        self.assertEqual(plan.state, "running")
        self.assertEqual(plan.status.version, 55000)
        self.assertIsNone(plan.refusal)
        self.assertEqual(pins(tap), [])

    def test_unit_just_switched_on_gets_its_settings_backup_like_any_other(self):
        clock, ecu, tap, device = self.unit_just_switched_on(**CURRENT_LOADERS)
        original = bytes(ecu.eeprom)
        report = self.updater(clock, device).run()
        self.assertFalse(report.recovery)
        with open(report.backup_path, "rb") as fh:
            self.assertEqual(fh.read(), original)
        self.assertEqual(report.after.version, 57200)

    def test_unit_just_switched_on_is_still_refused_while_its_map_is_in_slot_four(self):
        clock, ecu, tap, device = self.unit_just_switched_on(**dict(CURRENT_LOADERS, compat=170, active_map=3))
        with self.assertRaises(Refused) as caught:
            self.updater(clock, device).run()
        self.assertIn("slot 4", str(caught.exception))
        self.assert_untouched(ecu, tap)

    def test_downgrade_of_a_unit_just_switched_on_still_needs_permission(self):
        clock, ecu, tap, device = self.unit_just_switched_on(**dict(CURRENT_LOADERS, version=58000))
        with self.assertRaises(Refused) as caught:
            self.updater(clock, device).run()
        self.assertIn("factory", str(caught.exception))
        self.assert_untouched(ecu, tap)

    def test_permitted_downgrade_of_a_unit_just_switched_on_still_gets_its_factory_reset(self):
        clock, ecu, tap, device = self.unit_just_switched_on(**dict(CURRENT_LOADERS, version=58000))
        report = self.updater(clock, device, allow_factory_reset=True).run()
        self.assertTrue(report.factory_reset)
        self.assertTrue(ecu.maps_were_reset)

    def test_forcing_recovery_of_a_unit_that_is_merely_slow_to_start_ends_in_a_normal_update(self):
        clock, ecu, tap, device = self.unit_just_switched_on(**CURRENT_LOADERS)
        ecu.boot_seconds = 40.0                     # silent through every first look
        report = self.updater(clock, device, force_recover=True).run()
        self.assertFalse(report.recovery)
        self.assertIsNotNone(report.backup_path)
        self.assertEqual(report.after.version, 57200)

    def test_status_answer_from_a_bootloader_update_program_is_not_taken_for_running_firmware(self):
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        m = self.image("Bootloader ECU")
        device.boot_enter_state(True, True, True, False)
        device.boot_erase(ECU, 1, m.start, 0xFFC00 + 1024)
        device.boot_write_compare_elf(ECU, 1, m.start, m.data)
        device.boot_write_crc(ECU, 1, 0xFFC00, m.crc32_block)
        device.boot_enter_state(True, False, True, False)
        clock.sleep(30.0)                           # the rewrite is long over; the program keeps reporting "finished"
        plan = self.updater(clock, Device(Tap(ecu), clock=clock)).plan()
        self.assertNotEqual(plan.state, "running")
        self.assertIsNone(plan.refusal)


class FailedUpdaterTest(FaultCase):
    def unit_whose_engine_updater_ended_in_an_error(self):
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        m = self.image("Bootloader ECU")
        device.boot_enter_state(True, True, True, False)
        device.boot_erase(ECU, 1, m.start, 0xFFC00 + 1024)
        device.boot_write_compare_elf(ECU, 1, m.start, m.data)
        device.boot_write_crc(ECU, 1, 0xFFC00, m.crc32_block)
        ecu.updater_result = 6                      # "finished with error"
        device.boot_enter_state(True, False, True, False)
        clock.sleep(30.0)
        return clock, ecu

    def test_processor_whose_bootloader_update_ended_in_an_error_is_left_alone(self):
        clock, ecu = self.unit_whose_engine_updater_ended_in_an_error()
        tap = Tap(ecu)
        updater = self.updater(clock, Device(tap, clock=clock))
        plan = updater.plan()
        self.assertEqual(plan.state, "updater-failed")
        self.assertIn("finished with error", plan.refusal)
        with self.assertRaises(Refused):
            updater.run()
        self.assertEqual(pins(tap), [])
        self.assertFalse(any(t[0] in WRITES for _, t in tap.requests))


class ConfirmedPlanTest(FaultCase):
    """The owner confirms what they were shown. If the unit is in another condition when the update
    starts, it does not start."""

    def test_units_that_differ_only_in_how_they_answer_count_as_different(self):
        from ftflash.updater import Plan, plan_difference
        self.assertIsNone(plan_difference(Plan(state="bootloader"), Plan(state="bootloader")))
        self.assertIn("how it answers", plan_difference(Plan(state="bootloader"), Plan(state="updater-finished")))

    def test_update_goes_ahead_when_the_unit_is_as_it_was_when_confirmed(self):
        clock, ecu, tap, device = self.rig(**CURRENT_LOADERS)
        updater = self.updater(clock, device)
        plan = updater.plan()
        self.assertEqual(updater.run(confirmed=plan).after.version, 57200)

    def test_unit_found_in_update_mode_after_a_normal_look_was_confirmed_is_left_alone(self):
        clock, ecu, tap, device = self.rig(**CURRENT_LOADERS)
        updater = self.updater(clock, device)
        plan = updater.plan()
        Device(Tap(ecu), clock=clock).boot_enter_state(True, True, True, False)
        before = len(tap.requests)
        with self.assertRaises(Refused) as caught:
            updater.run(confirmed=plan)
        self.assertIn("not in the condition", str(caught.exception))
        self.assertFalse(any(t[0] in ("pins",) + WRITES for _, t in tap.requests[before:]))

    def test_map_switched_to_slot_four_after_confirming_stops_the_update(self):
        clock, ecu, tap, device = self.rig(**dict(CURRENT_LOADERS, compat=170, active_map=0))
        updater = self.updater(clock, device)
        plan = updater.plan()
        ecu.active_map = 3
        with self.assertRaises(Refused) as caught:
            updater.run(confirmed=plan)
        self.assertIn("slot 4", str(caught.exception))
        self.assert_untouched(ecu, tap)

    def test_another_map_slot_in_use_than_when_confirmed_stops_the_update(self):
        clock, ecu, tap, device = self.rig(**dict(CURRENT_LOADERS, compat=170, active_map=0))
        updater = self.updater(clock, device)
        plan = updater.plan()
        ecu.active_map = 2
        with self.assertRaises(Refused):
            updater.run(confirmed=plan)
        self.assert_untouched(ecu, tap)


class WatchBeforeResetTest(FaultCase):
    """A processor rewriting its bootloader must not be reset, and may not answer when asked.
    So nothing is reset until the unit has been watched for a while."""

    def test_running_unit_is_watched_for_25_seconds_before_the_first_reset(self):
        clock, ecu, tap, device = self.rig(**CURRENT_LOADERS)
        self.updater(clock, device, skip_backup=True).run()
        first_pin_change = next(t for t, token in tap.requests if token[0] == "pins")
        self.assertGreaterEqual(first_pin_change - tap.requests[0][0], RESET_QUARANTINE_S)
        self.assertEqual(RESET_QUARANTINE_S, 25)

    def test_unit_found_in_update_mode_is_watched_just_as_long(self):
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        device.boot_enter_state(True, True, True, False)
        tap2, _ = self.rerun(clock, ecu)
        first_pin_change = next(t for t, token in tap2.requests if token[0] == "pins")
        self.assertGreaterEqual(first_pin_change - tap2.requests[0][0], RESET_QUARANTINE_S)

    def test_time_the_owner_took_to_confirm_counts_as_watching(self):
        clock, ecu, tap, device = self.rig(**CURRENT_LOADERS)
        updater = self.updater(clock, device, skip_backup=True)
        plan = updater.plan()
        clock.sleep(120.0)
        confirmed_at = clock.now()
        updater.run(confirmed=plan)
        first_pin_change = next(t for t, token in tap.requests if token[0] == "pins")
        self.assertLess(first_pin_change - confirmed_at, 10.0)

    def test_only_status_requests_are_sent_while_watching(self):
        clock, ecu, tap, device = self.rig(**CURRENT_LOADERS)
        self.updater(clock, device, skip_backup=True).run()
        first_pin_change = next(i for i, (_, token) in enumerate(tap.requests) if token[0] == "pins")
        kinds = {token[0] for _, token in tap.requests[:first_pin_change]}
        self.assertEqual(kinds, {"status", "usb-status"})

    def test_display_rewrite_is_noticed_although_its_first_answers_get_lost(self):
        clock, ecu, started = self.unit_with_display_bootloader_rewrite_under_way_behind_a_running_engine(wait=0.2)
        for nth in (1, 2):
            ecu.inject("lose-reply", STATUS, DASH, nth)
        ui = RecordingUi()
        self.rerun(clock, ecu, ui=ui)
        self.assertEqual(ecu.bricked, [])
        self.assert_fully_updated(ecu)
        self.assertTrue(any("waiting" in note for note in ui.notes), ui.notes)

    def test_display_rewrite_that_answers_nothing_while_it_works_is_outlasted(self):
        clock, ecu, started = self.unit_with_display_bootloader_rewrite_under_way_behind_a_running_engine(wait=2.6)
        ecu.updater_quiet_while_rewriting = True
        self.rerun(clock, ecu, skip_backup=True)
        self.assertEqual(ecu.bricked, [])
        self.assert_fully_updated(ecu)

    def test_rewrite_still_reported_after_ten_minutes_ends_in_a_refusal_without_any_reset(self):
        clock, ecu, started = self.unit_with_display_bootloader_rewrite_under_way_behind_a_running_engine(wait=0.2)
        ecu.updater_pace = 500                      # an updater that takes over an hour
        tap = Tap(ecu)
        with self.assertRaises(Refused) as caught:
            self.updater(clock, Device(tap, clock=clock), skip_backup=True).run()
        self.assertIn("still running", str(caught.exception))
        self.assertEqual(pins(tap), [])
        self.assertEqual(ecu.bricked, [])


class StartingAnUpdaterTest(FaultCase):
    """The request that starts a bootloader-update program resets the processor. Sent again too late,
    it would hit the rewrite it started."""

    def pin_changes_before(self, token):
        reference = self.reference_run()
        return sum(1 for _, t in reference.requests[:index_of(reference, token)] if t[0] == "pins")

    def young_and_silent(self, ecu):
        ecu.updater_quiet_first_s = 3.5             # FT Manager asks nothing in the first 10 s; nobody knows
        ecu.updater_idle_s = 2.5                    # FT Manager's own second reset comes after 2.15 s

    def test_start_whose_answer_was_lost_is_not_repeated_while_the_young_updater_is_still_silent(self):
        earlier = self.pin_changes_before(("pins", 1, 0, 1, 0))
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        self.young_and_silent(ecu)
        ecu.inject("lose-reply", PINS, USB, earlier + 1)
        self.updater(clock, device).run()
        self.assertEqual(ecu.bricked, [])
        self.assert_fully_updated(ecu)
        self.assertEqual(count(tap, ("pins", 1, 0, 1, 0)), 1)

    def test_start_that_never_arrived_is_sent_again_once_the_bootloader_shows_it_is_still_there(self):
        earlier = self.pin_changes_before(("pins", 1, 0, 1, 0))
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        self.young_and_silent(ecu)
        ecu.inject("lose-request", PINS, USB, earlier + 1)
        self.updater(clock, device).run()
        self.assert_fully_updated(ecu)
        self.assertEqual(count(tap, ("pins", 1, 0, 1, 0)), 2)

    def test_displays_second_start_request_is_left_out_when_the_first_ones_answer_was_lost(self):
        # FT Manager sends it 2.15 s after the first; after the wait for the lost answer it would come too late
        earlier = self.pin_changes_before(("pins", 1, 0, 0, 0))
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        self.young_and_silent(ecu)
        ecu.inject("lose-reply", PINS, USB, earlier + 1)
        self.updater(clock, device).run()
        self.assertEqual(ecu.bricked, [])
        self.assert_fully_updated(ecu)
        self.assertEqual(count(tap, ("pins", 1, 0, 0, 0)), 2)       # one start, and the final restart

    def test_lost_answer_to_the_displays_second_start_request_does_not_lead_to_a_third(self):
        earlier = self.pin_changes_before(("pins", 1, 0, 0, 0))
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        self.young_and_silent(ecu)
        ecu.inject("lose-reply", PINS, USB, earlier + 2)
        self.updater(clock, device).run()
        self.assertEqual(ecu.bricked, [])
        self.assert_fully_updated(ecu)
        self.assertEqual(count(tap, ("pins", 1, 0, 0, 0)), 3)       # the pair, and the final restart

    def test_bridge_image_is_not_written_again_once_its_updater_was_started(self):
        # the link cannot be reopened for a while right after the bridge updater was started
        class FlakyReopen(Tap):
            began = None

            def write(inner, endpoint, data, timeout_ms=1000):
                if inner.began is None and bytes(data) == packet.build(USB, PINS, bytes([0, 0, 1, 1, 0])):
                    inner.began = inner.ecu.clock.now()
                super().write(endpoint, data, timeout_ms)

            def reopen(inner):
                if inner.began is not None and inner.ecu.clock.now() - inner.began < 6.0:
                    raise TransportError("device not found on the bus")
                super().reopen()

        clock, ecu, _, _ = self.rig(**OLD_UNIT)
        ecu.updater_pace = 2.0                      # the rewrite runs from 8 s to 17 s after the start
        tap = FlakyReopen(ecu)
        with self.assertRaises(UpdateError) as caught:
            self.updater(clock, Device(tap, clock=clock)).run()
        self.assertIn("leave the unit powered", str(caught.exception))
        self.assertEqual(ecu.bricked, [])
        self.assertEqual([t for t in pins(tap) if t == ("pins", 0, 1, 1, 1)], [("pins", 0, 1, 1, 1)])
        clock.sleep(30.0)
        self.rerun(clock, ecu)
        self.assert_fully_updated(ecu)

    def test_silent_updater_is_given_six_unanswered_polls_before_the_unit_is_reset_again(self):
        # FT Manager moves on after one to six; each unanswered poll is ten requests
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        ecu.updater_quiet_when_done = True
        self.updater(clock, device).run()
        start = index_of(tap, ("pins", 1, 0, 1, 0))
        back = next(i for i in range(start, len(tap.requests)) if tap.requests[i][1] == ("pins", 1, 1, 1, 0))
        polls = [t for t, token in tap.requests[start:back] if token == ("status", ECU)]
        self.assertEqual(len(polls), 60)
        self.assertGreaterEqual(tap.requests[back][0] - polls[0], 36.0)

    def test_updater_that_reports_anything_but_progress_or_success_stops_the_update(self):
        for state, name in ((0, "off"), (1, "CRC error"), (6, "finished with error"), (255, "unavailable")):
            with self.subTest(state=name):
                clock, ecu, tap, device = self.rig(**OLD_UNIT)
                ecu.updater_result = state
                with self.assertRaises(UpdateError) as caught:
                    self.updater(clock, device).run()
                self.assertIn("'%s'" % name, str(caught.exception))
                self.assertEqual(pins(tap)[-1], ("pins", 0, 1, 1, 0))       # nothing was reset after that

    def test_bootloader_that_is_still_the_old_one_after_its_updater_ran_is_reported(self):
        clock, ecu, tap, device = self.rig(**dict(OLD_UNIT, usb_version=240, usb_boot=235))
        ecu.updater_result = 6                      # the updaters end "finished with error" ...
        ecu.updater_quiet_when_done = True          # ... and say nothing once done, which counts as finished
        report = self.updater(clock, device).run()
        outcome = dict(report.images)
        self.assertIn("1.90", outcome["Bootloader ECU"])
        self.assertIn("1.90", outcome["Bootloader Interface"])
        self.assertTrue(any("Bootloader ECU" in note for note in report.notes), report.notes)
        self.assertEqual(report.after.version, 57200)       # the firmware itself went in, as with FT Manager


class EndOfUpdateTest(FaultCase):
    def seconds_from_restart_to_status(self, **options):
        clock, ecu, tap, device = self.rig(**dict(CURRENT_LOADERS, **options.pop("unit", {})))
        ecu.boot_seconds = 0.5                      # firmware that is up before anyone listens for it
        self.updater(clock, device, **options).run()
        restart = max(i for i, (_, token) in enumerate(tap.requests) if token == ("pins", 1, 0, 0, 0))
        return tap.requests[restart + 1][0] - tap.requests[restart][0]

    def test_after_a_factory_reset_the_status_is_not_asked_for_before_ft_managers_22_rounds_have_passed(self):
        # 2 s settling after the pin change, then 22 x 100 ms, then 300 ms
        waited = self.seconds_from_restart_to_status(unit=dict(version=58000), allow_factory_reset=True)
        self.assertGreaterEqual(waited, 2.0 + 2.2 + 0.3)

    def test_without_a_factory_reset_there_is_no_such_minimum(self):
        self.assertLess(self.seconds_from_restart_to_status(), 3.5)


class RetryTest(FaultCase):
    def test_image_that_is_not_a_bootloader_updater_is_still_retried_after_updaters_have_run(self):
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        for nth in (1, 2, 3):
            ecu.inject("wrong-checksum", 3851, ECU, nth)
        with self.assertRaises(UpdateError) as caught:
            self.updater(clock, device).run()
        self.assertEqual(count(tap, ("crc", ECU)), 3)
        self.assertNotIn("leave the unit powered", str(caught.exception))
        self.assertIn("FT550_ECU could not be written after 3 attempts", str(caught.exception))


class ResumeTest(FaultCase):
    def interrupted(self, percent=70, **options):
        """A unit on 5.80 whose (permitted) downgrade was cut off part way."""
        unit = dict(CURRENT_LOADERS, version=58000)
        clock, ecu, tap, device = self.rig(**unit)
        self.updater(clock, device, **options).run()
        total = len(tap.requests)
        clock, ecu, tap, device = self.rig(unplug_after=total * percent // 100, **unit)
        with self.assertRaises(UpdateError):
            self.updater(clock, device, **options).run()
        return clock, ecu

    def test_resumed_downgrade_still_resets_the_unit_to_factory_defaults(self):
        for percent in (40, 70, 95):
            with self.subTest(percent=percent):
                clock, ecu = self.interrupted(percent, allow_factory_reset=True)
                ui = RecordingUi()
                tap, report = self.rerun(clock, ecu, ui=ui, allow_factory_reset=True)
                self.assertTrue(report.factory_reset)
                self.assertTrue(ecu.maps_were_reset)
                self.assertEqual(ecu.version, 57200)
                self.assertTrue(any("factory" in w for w in ui.warnings), ui.warnings)

    def test_resumed_downgrade_is_refused_without_permission_before_this_run_changes_anything(self):
        clock, ecu = self.interrupted(70, allow_factory_reset=True)
        tap = Tap(ecu)
        with self.assertRaises(Refused) as caught:
            self.updater(clock, Device(tap, clock=clock)).run()
        self.assertIn("factory", str(caught.exception))
        self.assertFalse(any(t[0] in ("pins",) + WRITES for _, t in tap.requests))

    def test_plan_for_a_unit_in_update_mode_says_that_it_will_be_reset_to_factory_defaults(self):
        clock, ecu = self.interrupted(70, allow_factory_reset=True)
        plan = self.updater(clock, Device(Tap(ecu), clock=clock), allow_factory_reset=True).plan()
        self.assertEqual(plan.state, "bootloader")
        self.assertTrue(plan.factory_reset)
        self.assertTrue(any("factory" in note for note in plan.notes), plan.notes)

    def test_unit_in_update_mode_whose_variant_differs_from_the_file_also_needs_permission(self):
        clock, ecu, tap, device = self.rig(**dict(CURRENT_LOADERS, product_var=100))
        device.boot_enter_state(True, True, True, False)
        before = len(tap.requests)
        with self.assertRaises(Refused):
            self.updater(clock, device).run()
        self.assertFalse(any(t[0] in ("pins",) + WRITES for _, t in tap.requests[before:]))

    def test_unit_in_update_mode_without_a_language_is_refused_before_this_run_changes_anything(self):
        clock, ecu, tap, device = self.rig(**dict(CURRENT_LOADERS, language=9))
        device.boot_enter_state(True, True, True, False)
        before = len(tap.requests)
        with self.assertRaises(Refused):
            self.updater(clock, device).run()
        self.assertFalse(any(t[0] in ("pins",) + WRITES for _, t in tap.requests[before:]))

    def test_unit_found_in_update_mode_is_not_advised_to_switch_off_when_it_cannot_be_reached(self):
        # its engine processor may hold a bootloader-update program that a power cycle would start
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        device.boot_enter_state(True, True, True, False)
        for nth in range(2, 60):
            ecu.inject("lose-request", PINS, USB, nth)
        with self.assertRaises(UpdateError) as caught:
            self.updater(clock, device).run()
        self.assertNotIn("ignition off", str(caught.exception))
        self.assertIn("Do not switch", str(caught.exception))


class BridgeRepairTest(FaultCase):
    def unit_whose_bridge_lost_its_firmware(self, power_cycled, **unit):
        clock, ecu, tap, device = self.rig(**dict(OLD_UNIT, **unit))
        m = self.image("USB")
        device.boot_enter_state(True, True, True, False)
        device.boot_enter_state(False, True, True, True)
        device.boot_erase(USB, ARM, m.start, m.end)
        if power_cycled:
            ecu.power_off()
            ecu.power_on()
            clock.sleep(10.0)
        self.assertEqual(ecu.chip(USB).mode, "boot")
        return clock, ecu

    def test_bridge_is_repaired_first_and_the_firmware_update_left_for_a_run_of_its_own(self):
        # the engine and display firmware are running behind it: that update deserves its own look,
        # backup and confirmation
        clock, ecu = self.unit_whose_bridge_lost_its_firmware(power_cycled=True)
        ui = RecordingUi()
        tap, report = self.rerun(clock, ecu, ui=ui)
        self.assertEqual(ecu.chip(USB).running.name, "USB")
        self.assertEqual(ecu.version, 50000)
        self.assertFalse(report.finished)
        self.assertTrue(any("run the update again" in note for note in report.notes), report.notes)
        self.assertFalse(any(t[0] in WRITES and t[1:2] in ((ECU,), (DASH,)) for _, t in tap.requests))
        self.assertEqual(pins(tap)[-1], ("pins", 1, 0, 0, 0))
        self.assertEqual(ecu.pins, {ECU: False, DASH: False, USB: False})
        self.assertEqual(ecu.chip(ECU).mode, "app")

    def test_run_after_the_bridge_repair_is_an_ordinary_update_with_its_backup(self):
        clock, ecu = self.unit_whose_bridge_lost_its_firmware(power_cycled=True)
        self.rerun(clock, ecu)
        tap, report = self.rerun(clock, ecu)
        self.assertTrue(report.finished)
        self.assertFalse(report.recovery)
        self.assertIsNotNone(report.backup_path)
        self.assert_fully_updated(ecu)

    def test_bridge_repair_on_a_unit_that_needs_nothing_else_does_not_claim_nothing_was_changed(self):
        clock, ecu = self.unit_whose_bridge_lost_its_firmware(power_cycled=True, version=57200)
        tap, report = self.rerun(clock, ecu)
        self.assertEqual(dict(report.images)["USB"], "written")
        self.assertFalse(any("Nothing was changed" in note for note in report.notes), report.notes)

    def test_bridge_stuck_while_the_processors_wait_in_update_mode_is_repaired_and_the_update_resumed(self):
        clock, ecu = self.unit_whose_bridge_lost_its_firmware(power_cycled=False)
        tap, report = self.rerun(clock, ecu)
        self.assertTrue(report.finished)
        self.assert_fully_updated(ecu)

    def stop_between_the_bridge_images(self, **knobs):
        reference = self.reference_run()
        second_look = [i for i, (_, t) in enumerate(reference.requests) if t == ("usb-status",)][2]
        asked_before = sum(1 for _, t in reference.requests[:second_look] if t == ("usb-status",))
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        for name, value in knobs.items():
            setattr(ecu, name, value)
        for nth in range(asked_before + 1, asked_before + 4):
            ecu.inject("lose-request", USB_STATUS, USB, nth)
        with self.assertRaises(UpdateError) as caught:
            self.updater(clock, device).run()
        return clock, ecu, str(caught.exception)

    def test_stop_between_the_two_bridge_images_says_what_the_bridge_was_left_with(self):
        clock, ecu, message = self.stop_between_the_bridge_images()
        self.assertEqual(ecu.chip(USB).running.name, "USB BootUpdater")
        self.assertIn("Already written in this run: USB BootUpdater.", message)
        self.assertIn("bridge", message)
        self.assertNotIn("restarted normally", message)
        self.assertIn("run the update again", message)

    def test_update_is_completed_after_a_stop_between_the_two_bridge_images(self):
        clock, ecu, _ = self.stop_between_the_bridge_images()
        self.rerun(clock, ecu)
        self.assert_fully_updated(ecu)

    def test_bridge_left_with_its_updater_program_is_repaired_even_if_that_program_passes_nothing_on(self):
        # nobody knows whether a real bridge forwards traffic while it runs its updater program
        clock, ecu, _ = self.stop_between_the_bridge_images(bridge_updater_forwards=False)
        tap, report = self.rerun(clock, ecu)
        self.assertEqual(ecu.chip(USB).running.name, "USB")
        self.assertFalse(report.finished)
        self.rerun(clock, ecu)
        self.assert_fully_updated(ecu)

    def test_image_for_another_bridge_processor_is_not_written_into_a_bridge_that_only_identifies_itself(self):
        import copy
        clock, ecu = self.unit_whose_bridge_lost_its_firmware(power_cycled=True)
        ecu.bridge_bootloader_reports_status = False        # all there is to go by: its identity as a bootloader
        other = copy.copy(self.image("USB"))
        other.name, other.ci = "USB (other processor)", 8   # ARM_LPC5514
        self.firmware.files.insert(0, other)
        tap, report = self.rerun(clock, ecu)
        self.assertEqual(dict(report.images)["USB (other processor)"], "skipped: not for this bridge's processor")
        self.assertEqual(ecu.chip(USB).running.name, "USB")

    def test_repaired_bridge_must_report_the_version_that_was_just_written(self):
        clock, ecu = self.unit_whose_bridge_lost_its_firmware(power_cycled=True)
        ecu.reported_bridge_version = 230
        tap = Tap(ecu)
        with self.assertRaises(UpdateError) as caught:
            self.updater(clock, Device(tap, clock=clock)).run()
        self.assertIn("did not come back", str(caught.exception))

    def test_bridge_that_reports_another_product_is_put_back_and_left_alone(self):
        clock, ecu, _ = self.stop_between_the_bridge_images(bridge_updater_forwards=False)
        ecu.product_id = 600
        tap = Tap(ecu)
        with self.assertRaises(UpdateError) as caught:
            self.updater(clock, Device(tap, clock=clock)).run()
        self.assertIn("FT600", str(caught.exception))
        self.assertFalse(any(t[0] in WRITES for _, t in tap.requests))
        self.assertEqual(ecu.chip(USB).mode, "updater")             # running its program again, as found


if __name__ == "__main__":
    unittest.main()
