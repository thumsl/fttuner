"""The command-line tool, driven the way a person would drive it (output captured, no real USB)."""
import io
import os
import shutil
import tempfile
import unittest

from ftflash import cli, ftfw
from ftflash.clock import VirtualClock
from ftflash.sim.ecu import SimTransport, VirtualEcu

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "ft550_synthetic.ftfw")
ECU, DASH, USB = 1, 2, 3


class CliCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ftflash-cli-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def run_cli(self, *argv, **kwargs):
        out = io.StringIO()
        code = cli.main(list(argv), out=out, **kwargs)
        return code, out.getvalue()

    def unit(self, **options):
        """A virtual unit standing in for the real one behind the USB cable."""
        self.clock = VirtualClock()
        defaults = dict(version=50000, language=1, ecu_boot=190, dash_boot=190, usb_version=230, usb_boot=220)
        defaults.update(options)
        self.ecu = VirtualEcu(self.clock, catalog=[ftfw.load(FIXTURE)], **defaults)
        return dict(connect=lambda: SimTransport(self.ecu), clock=self.clock)

    def dirs(self):
        return ["--backup-dir", os.path.join(self.tmp, "backups"), "--trace-dir", os.path.join(self.tmp, "logs")]


class InspectTest(CliCase):
    def test_lists_what_the_file_is_for_and_every_image_in_it(self):
        code, text = self.run_cli("inspect", FIXTURE)
        self.assertEqual(code, 0)
        self.assertIn("FT550", text)
        self.assertIn("5.72", text)
        for name in ("USB BootUpdater", "USB", "Bootloader ECU", "Bootloader Interface", "Interface PT",
                     "Interface EN", "Interface ES", "FT550_ECU"):
            self.assertIn(name, text)
        self.assertEqual(text.count("bootloader updater"), 3)

    def test_shows_where_each_image_goes_and_how_big_it_is(self):
        _, text = self.run_cli("inspect", FIXTURE)
        line = next(l for l in text.splitlines() if "FT550_ECU" in l)
        self.assertIn("engine computer", line)
        self.assertIn("0x00010000", line)
        self.assertIn("6 KB", line)

    def test_a_file_that_is_not_firmware_is_reported_without_a_traceback(self):
        path = os.path.join(self.tmp, "junk.ftfw")
        with open(path, "wb") as fh:
            fh.write(b"not firmware at all")
        code, text = self.run_cli("inspect", path)
        self.assertEqual(code, 2)
        self.assertIn("not a FuelTech firmware file", text)
        self.assertNotIn("Traceback", text)

    def test_a_missing_file_is_reported_without_a_traceback(self):
        code, text = self.run_cli("inspect", os.path.join(self.tmp, "nope.ftfw"))
        self.assertEqual(code, 2)
        self.assertNotIn("Traceback", text)


class SimulateTest(CliCase):
    def test_old_unit_is_rehearsed_to_a_fully_updated_unit(self):
        code, text = self.run_cli("simulate", FIXTURE, "--fast")
        self.assertEqual(code, 0)
        self.assertIn("simulated", text)
        for name in ("USB BootUpdater", "Bootloader ECU", "Bootloader Interface", "Interface EN", "FT550_ECU"):
            self.assertIn(name, text)
        self.assertRegex(text, r"Rehearsal result: .*5\.72")
        self.assertIn("nothing damaged", text)

    def test_shows_the_virtual_units_screen_before_and_after(self):
        _, text = self.run_cli("simulate", FIXTURE, "--fast")
        self.assertIn("dashboard running", text)
        self.assertIn("FT550  5.00  EN", text)
        self.assertIn("FT550  5.72  EN", text)

    def test_does_not_present_the_throwaway_backup_of_the_virtual_unit_as_a_real_file(self):
        _, text = self.run_cli("simulate", FIXTURE, "--fast")
        self.assertNotIn(".eeprom.bin", text)
        self.assertIn("backup", text.lower())

    def test_shows_the_update_screen_while_an_image_is_written(self):
        _, text = self.run_cli("simulate", FIXTURE, "--fast")
        self.assertIn("UPDATE MODE", text)
        self.assertRegex(text, r"writing +100%")

    def test_unit_with_current_bootloaders_reports_what_it_skips(self):
        code, text = self.run_cli("simulate", FIXTURE, "--fast", "--unit", "current")
        self.assertEqual(code, 0)
        self.assertRegex(text, r"Bootloader ECU: .*already at 1\.98")
        self.assertRegex(text, r"USB: .*already at 2\.40")

    def test_unit_details_can_be_set_individually(self):
        code, text = self.run_cli("simulate", FIXTURE, "--fast", "--firmware", "5.60", "--language", "PT")
        self.assertEqual(code, 0)
        self.assertIn("FT550  5.60  PT", text)
        self.assertIn("Interface PT", text)

    def test_pulling_the_cable_part_way_is_rehearsed_including_the_second_run(self):
        code, text = self.run_cli("simulate", FIXTURE, "--fast", "--pull-cable-at", "60")
        self.assertEqual(code, 0)
        self.assertIn("cable pulled", text.lower())
        self.assertIn("plugged back in", text.lower())
        self.assertIn("nothing damaged", text)

    def test_cutting_power_part_way_is_rehearsed_including_the_second_run(self):
        code, text = self.run_cli("simulate", FIXTURE, "--fast", "--cut-power-at", "70")
        self.assertEqual(code, 0)
        self.assertIn("power", text.lower())
        self.assertIn("nothing damaged", text)

    def test_rehearsal_runs_the_update_once_more_when_only_the_bridge_was_repaired(self):
        # power cut while the bridge firmware is written: the next run repairs the bridge and stops
        code, text = self.run_cli("simulate", FIXTURE, "--fast", "--cut-power-at", "70")
        self.assertIn("The USB bridge was repaired", text)
        self.assertIn("running the update again, as it asked", text)
        self.assertRegex(text, r"Rehearsal result: .*5\.72")

    def test_a_downgrade_is_refused_in_rehearsal_just_as_it_would_be_for_real(self):
        code, text = self.run_cli("simulate", FIXTURE, "--fast", "--firmware", "5.80")
        self.assertEqual(code, 1)
        self.assertIn("factory", text.lower())

    def test_a_map_in_use_in_slot_four_is_refused_in_rehearsal_just_as_it_would_be_for_real(self):
        code, text = self.run_cli("simulate", FIXTURE, "--fast", "--active-map", "4")
        self.assertEqual(code, 1)
        self.assertIn("slot 4", text)
        self.assertIn("Refused", text)

    def test_firmware_for_a_can_module_cannot_be_rehearsed(self):
        real = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                            "installer-payload", "FTFW", "NanoPRO.ftfw")
        if not os.path.exists(real):
            self.skipTest("NanoPRO.ftfw not present")
        code, text = self.run_cli("simulate", real, "--fast")
        self.assertEqual(code, 1)
        self.assertIn("CAN", text)


class ProbeTest(CliCase):
    def test_reports_the_units_identity_versions_and_bridge_without_changing_anything(self):
        code, text = self.run_cli("probe", "--trace-dir", self.tmp, **self.unit())
        self.assertEqual(code, 0)
        self.assertIn("FT550", text)
        self.assertIn("5.00", text)
        self.assertIn(self.ecu.serial_text, text)
        self.assertRegex(text, r"bootloader.*1\.90")
        self.assertRegex(text, r"USB bridge.*2\.30")
        self.assertEqual(self.ecu.chip(ECU).mode, "app")
        self.assertEqual(self.ecu.chip(ECU).erases + self.ecu.chip(DASH).erases + self.ecu.chip(USB).erases, 0)

    def test_with_a_firmware_file_it_lists_what_an_update_would_do(self):
        code, text = self.run_cli("probe", FIXTURE, "--trace-dir", self.tmp, **self.unit())
        self.assertEqual(code, 0)
        self.assertRegex(text, r"Bootloader ECU +update bootloader 1\.90 to 1\.98")
        self.assertRegex(text, r"FT550_ECU +update to 5\.72")
        self.assertNotIn("Interface PT", text)

    def test_with_a_firmware_file_it_says_why_an_update_would_be_refused(self):
        code, text = self.run_cli("probe", FIXTURE, "--trace-dir", self.tmp, **self.unit(version=57200))
        self.assertEqual(code, 1)
        self.assertIn("already runs 5.72", text)

    def test_reports_which_map_slot_is_in_use(self):
        code, text = self.run_cli("probe", "--trace-dir", self.tmp, **self.unit(active_map=1))
        self.assertEqual(code, 0)
        self.assertRegex(text, r"maps +slot 2 of 4 is in use")

    def test_says_so_when_the_unit_does_not_report_which_map_slot_is_in_use(self):
        code, text = self.run_cli("probe", "--trace-dir", self.tmp, **self.unit(realtime_layout=None))
        self.assertEqual(code, 0)
        self.assertRegex(text, r"maps +4 slots; the unit did not report which one is in use")

    def test_probing_without_a_file_only_asks_for_status_and_listens(self):
        self.run_cli("probe", "--trace-dir", self.tmp, **self.unit(realtime_layout=None))
        self.assertEqual(self.ecu.requests, 2)

    def test_with_a_firmware_file_it_refuses_a_unit_whose_map_in_use_is_in_slot_four(self):
        code, text = self.run_cli("probe", FIXTURE, "--trace-dir", self.tmp, **self.unit(active_map=3))
        self.assertEqual(code, 1)
        self.assertRegex(text, r"maps +slot 4 of 4 is in use")
        self.assertIn("would be refused", text)
        self.assertIn("copy that map to slot 1, 2 or 3", text)

    def test_slot_number_no_unit_can_have_is_shown_as_not_reported(self):
        code, text = self.run_cli("probe", "--trace-dir", self.tmp, **self.unit(active_map=9))
        self.assertRegex(text, r"maps +4 slots; the unit did not report which one is in use")

    def test_slot_number_beyond_what_the_firmware_should_have_is_shown_and_refused(self):
        # FT Manager goes by the slot number the unit reports, whatever its firmware generation
        code, text = self.run_cli("probe", FIXTURE, "--trace-dir", self.tmp, **self.unit(compat=190, active_map=3))
        self.assertEqual(code, 1)
        self.assertRegex(text, r"maps +slot 4 is in use \(firmware of this generation should have 3\)")
        self.assertIn("would be refused", text)

    def test_no_unit_connected_is_reported_plainly(self):
        def nothing_there():
            from ftflash.transport import TransportError
            raise TransportError("No FuelTech ECU found on USB.")

        code, text = self.run_cli("probe", "--trace-dir", self.tmp, connect=nothing_there)
        self.assertEqual(code, 2)
        self.assertIn("No FuelTech ECU found", text)
        self.assertNotIn("Traceback", text)

    def test_everything_sent_and_received_is_written_to_a_trace_file(self):
        self.run_cli("probe", "--trace-dir", self.tmp, **self.unit())
        traces = [f for f in os.listdir(self.tmp) if f.endswith(".trace.txt")]
        self.assertEqual(len(traces), 1)
        with open(os.path.join(self.tmp, traces[0])) as fh:
            content = fh.read()
        self.assertIn("OUT ep01", content)
        self.assertIn("IN  ep81", content)


class BackupTest(CliCase):
    def test_saves_the_settings_memory_to_a_file_and_says_where(self):
        target = os.path.join(self.tmp, "backups")
        code, text = self.run_cli("backup", "--backup-dir", target, "--trace-dir", self.tmp, **self.unit())
        self.assertEqual(code, 0)
        files = [f for f in os.listdir(target) if f.endswith(".eeprom.bin")]
        self.assertEqual(len(files), 1)
        with open(os.path.join(target, files[0]), "rb") as fh:
            self.assertEqual(fh.read(), bytes(self.ecu.eeprom))
        self.assertIn(files[0], text)

    def test_unit_that_is_not_running_its_firmware_cannot_be_backed_up(self):
        kwargs = self.unit()
        from ftflash.device import Device
        Device(SimTransport(self.ecu), clock=self.clock).boot_enter_state(True, True, True, False)
        code, text = self.run_cli("backup", "--backup-dir", self.tmp, "--trace-dir", self.tmp, **kwargs)
        self.assertEqual(code, 1)
        self.assertIn("not running", text)


class UpdateTest(CliCase):
    def test_after_confirmation_the_unit_is_updated_and_the_result_reported(self):
        code, text = self.run_cli("update", FIXTURE, *self.dirs(), input_fn=lambda prompt: "UPDATE", **self.unit())
        self.assertEqual(code, 0, text)
        self.assertEqual(self.ecu.version, 57200)
        self.assertEqual(self.ecu.chip(ECU).running.name, "FT550_ECU")
        self.assertRegex(text, r"5\.00.*5\.72")
        self.assertIn("eeprom.bin", text)

    def test_the_same_update_is_rehearsed_on_a_virtual_copy_of_the_unit_first(self):
        _, text = self.run_cli("update", FIXTURE, *self.dirs(), input_fn=lambda prompt: "UPDATE", **self.unit())
        self.assertLess(text.index("Rehearsal"), text.index("Type UPDATE"))
        self.assertIn("passed", text[text.index("Rehearsal"):text.index("Type UPDATE")])

    def test_the_warnings_are_shown_before_the_question(self):
        prompts = []

        def answer(prompt):
            prompts.append(prompt)
            return "UPDATE"

        _, text = self.run_cli("update", FIXTURE, *self.dirs(), input_fn=answer, **self.unit())
        before = text[:text.index("Type UPDATE")] if "Type UPDATE" in text else text
        self.assertIn("ignition", before.lower())
        self.assertIn("do not", before.lower())
        self.assertEqual(len(prompts), 1)

    def test_anything_but_the_confirmation_word_cancels_with_the_unit_untouched(self):
        code, text = self.run_cli("update", FIXTURE, *self.dirs(), input_fn=lambda prompt: "yes", **self.unit())
        self.assertEqual(code, 1)
        self.assertIn("Cancelled", text)
        self.assertEqual(self.ecu.version, 50000)
        self.assertEqual(self.ecu.chip(ECU).erases, 0)

    def test_no_way_to_ask_means_no_update(self):
        def no_terminal(prompt):
            raise EOFError

        code, text = self.run_cli("update", FIXTURE, *self.dirs(), input_fn=no_terminal, **self.unit())
        self.assertEqual(code, 1)
        self.assertEqual(self.ecu.chip(ECU).erases, 0)

    def test_a_refused_update_never_gets_as_far_as_the_question(self):
        asked = []
        code, text = self.run_cli("update", FIXTURE, *self.dirs(), input_fn=lambda p: asked.append(p) or "UPDATE",
                                  **self.unit(version=57200))
        self.assertEqual(code, 1)
        self.assertEqual(asked, [])
        self.assertIn("already runs 5.72", text)

    def test_unit_that_does_not_report_its_active_map_slot_is_refused_until_the_owner_vouches_for_it(self):
        asked = []
        code, text = self.run_cli("update", FIXTURE, *self.dirs(), input_fn=lambda p: asked.append(p) or "UPDATE",
                                  **self.unit(realtime_layout=None))
        self.assertEqual(code, 1)
        self.assertEqual(asked, [])
        self.assertIn("--active-map-checked", text)
        self.assertEqual(self.ecu.chip(ECU).erases, 0)
        code, text = self.run_cli("update", FIXTURE, "--active-map-checked", *self.dirs(),
                                  input_fn=lambda prompt: "UPDATE", **self.unit(realtime_layout=None))
        self.assertEqual(code, 0, text)
        self.assertIn("passed", text[text.index("Rehearsal"):text.index("Type UPDATE")])
        self.assertEqual(self.ecu.version, 57200)

    def test_warning_about_maps_beyond_the_third_slot_is_shown_before_the_question(self):
        _, text = self.run_cli("update", FIXTURE, *self.dirs(), input_fn=lambda prompt: "no", **self.unit())
        self.assertIn("slot 4 will not be selectable", text[:text.index("Type UPDATE")])

    def test_ignition_cycled_while_the_question_is_showing_still_gets_a_proper_update(self):
        kwargs = self.unit()
        self.ecu.boot_seconds = 7.0                 # after the cycle the firmware misses the first status requests

        def typed(prompt):
            self.ecu.power_off()
            self.clock.sleep(1.0)
            self.ecu.power_on()
            self.clock.sleep(0.5)
            return "UPDATE"

        code, text = self.run_cli("update", FIXTURE, *self.dirs(), input_fn=typed, **kwargs)
        self.assertEqual(code, 0, text)
        self.assertEqual(len([f for f in os.listdir(os.path.join(self.tmp, "backups")) if f.endswith(".bin")]), 1)
        self.assertEqual(self.ecu.version, 57200)

    def test_map_switched_to_slot_four_while_the_question_is_showing_stops_the_update(self):
        kwargs = self.unit()

        def typed(prompt):
            self.ecu.active_map = 3
            return "UPDATE"

        code, text = self.run_cli("update", FIXTURE, *self.dirs(), input_fn=typed, **kwargs)
        self.assertEqual(code, 1)
        self.assertIn("slot 4", text)
        self.assertEqual(self.ecu.chip(ECU).erases, 0)
        self.assertEqual(self.ecu.version, 50000)

    def test_unit_that_changed_while_the_question_was_showing_is_not_updated(self):
        # nothing wrong with the new state in itself (another of the first three slots), but it is
        # not what was shown and confirmed
        kwargs = self.unit()

        def typed(prompt):
            self.ecu.active_map = 2
            return "UPDATE"

        code, text = self.run_cli("update", FIXTURE, *self.dirs(), input_fn=typed, **kwargs)
        self.assertEqual(code, 1)
        self.assertIn("not in the condition", text)
        self.assertEqual(self.ecu.chip(ECU).erases, 0)
        self.assertEqual(self.ecu.chip(ECU).mode, "app")

    def test_backup_folder_that_cannot_be_written_is_refused_before_the_question(self):
        blocker = os.path.join(self.tmp, "not-a-folder")
        with open(blocker, "w") as fh:
            fh.write("x")
        asked = []
        code, text = self.run_cli("update", FIXTURE, "--backup-dir", os.path.join(blocker, "backups"), "--trace-dir",
                                  self.tmp, input_fn=lambda p: asked.append(p) or "UPDATE", **self.unit())
        self.assertEqual(code, 1)
        self.assertEqual(asked, [])
        self.assertIn("backup", text)
        self.assertNotIn("Traceback", text)

    def test_bridge_repair_ends_with_the_request_to_run_the_update_again(self):
        from ftflash.device import Device
        kwargs = self.unit()
        device = Device(SimTransport(self.ecu), clock=self.clock)
        image = next(m for m in ftfw.load(FIXTURE).files if m.name == "USB")
        device.boot_enter_state(True, True, True, False)
        device.boot_enter_state(False, True, True, True)
        device.boot_erase(USB, 5, image.start, image.end)
        self.ecu.power_off()
        self.ecu.power_on()
        self.clock.sleep(10.0)
        code, text = self.run_cli("update", FIXTURE, *self.dirs(), input_fn=lambda prompt: "UPDATE", **kwargs)
        self.assertEqual(code, 1)
        self.assertIn("run the update again", text)
        self.assertNotIn("Done.", text)
        self.assertEqual(self.ecu.chip(USB).running.name, "USB")
        code, text = self.run_cli("update", FIXTURE, *self.dirs(), input_fn=lambda prompt: "UPDATE", **kwargs)
        self.assertEqual(code, 0, text)
        self.assertEqual(self.ecu.version, 57200)

    def test_internal_error_during_the_update_is_reported_with_what_to_do_and_traced(self):
        from ftflash import updater

        def broken(self_, confirmed=None):
            raise RuntimeError("something nobody thought of")

        original, rehearse = updater.Updater.run, cli.rehearse
        updater.Updater.run = broken
        cli.rehearse = lambda *a, **k: None
        self.addCleanup(setattr, updater.Updater, "run", original)
        self.addCleanup(setattr, cli, "rehearse", rehearse)
        code, text = self.run_cli("update", FIXTURE, *self.dirs(), input_fn=lambda prompt: "UPDATE", **self.unit())
        self.assertEqual(code, 1)
        self.assertIn("something nobody thought of", text)
        self.assertIn("run the update again", text)
        self.assertNotIn("Traceback", text)
        logs = os.path.join(self.tmp, "logs")
        with open(os.path.join(logs, os.listdir(logs)[0])) as fh:
            self.assertIn("Traceback", fh.read())

    def test_internal_error_before_the_update_started_says_that_nothing_was_changed(self):
        def broken(*args, **kwargs):
            raise RuntimeError("something nobody thought of")

        original = cli.rehearse
        cli.rehearse = broken
        self.addCleanup(setattr, cli, "rehearse", original)
        asked = []
        code, text = self.run_cli("update", FIXTURE, *self.dirs(), input_fn=lambda p: asked.append(p) or "UPDATE",
                                  **self.unit())
        self.assertEqual(code, 1)
        self.assertEqual(asked, [])
        self.assertIn("Nothing on the unit was changed", text)
        self.assertNotIn("Traceback", text)
        self.assertEqual(self.ecu.chip(ECU).erases, 0)

    def test_a_failed_rehearsal_stops_before_the_real_unit_is_touched(self):
        asked = []
        original = cli.rehearse
        cli.rehearse = lambda *a, **k: "the virtual unit ended up damaged"
        self.addCleanup(setattr, cli, "rehearse", original)
        code, text = self.run_cli("update", FIXTURE, *self.dirs(), input_fn=lambda p: asked.append(p) or "UPDATE",
                                  **self.unit())
        self.assertEqual(code, 1)
        self.assertEqual(asked, [])
        self.assertIn("the virtual unit ended up damaged", text)
        self.assertEqual(self.ecu.chip(ECU).mode, "app")

    def test_a_failure_part_way_is_reported_with_what_to_do_next(self):
        kwargs = self.unit()
        for attempt in (1, 2, 3):                                   # the engine image never verifies
            self.ecu.inject("wrong-checksum", 3851, ECU, attempt)
        code, text = self.run_cli("update", FIXTURE, *self.dirs(), input_fn=lambda prompt: "UPDATE", **kwargs)
        self.assertEqual(code, 1)
        self.assertIn("run the update again", text)
        self.assertNotIn("Traceback", text)

    def test_interrupting_the_update_explains_the_units_state_instead_of_a_traceback(self):
        kwargs = self.unit()
        ecu = self.ecu

        class Interrupted(SimTransport):
            def write(self, endpoint, data, timeout_ms=1000):
                if ecu.requests > 200:
                    raise KeyboardInterrupt
                super().write(endpoint, data, timeout_ms)

        kwargs["connect"] = lambda: Interrupted(ecu)
        code, text = self.run_cli("update", FIXTURE, *self.dirs(), input_fn=lambda prompt: "UPDATE", **kwargs)
        self.assertEqual(code, 130)
        self.assertIn("Interrupted", text)
        self.assertIn("run the update again", text)

    def test_firmware_that_has_not_answered_yet_is_reported_as_written_with_a_note(self):
        kwargs = self.unit()
        self.ecu.boot_seconds = 300
        code, text = self.run_cli("update", FIXTURE, *self.dirs(), input_fn=lambda prompt: "UPDATE", **kwargs)
        self.assertEqual(code, 0)
        self.assertIn("not answered", text)
        self.assertIn("probe", text)

    def test_progress_of_each_image_is_reported_in_steps_while_it_is_written(self):
        _, text = self.run_cli("update", FIXTURE, *self.dirs(), input_fn=lambda prompt: "UPDATE", **self.unit())
        steps = [line for line in text.splitlines() if line.strip().startswith("FT550_ECU: writing")]
        self.assertGreaterEqual(len(steps), 4, steps)
        self.assertTrue(steps[-1].strip().endswith("100%"), steps)

    def test_the_session_with_the_unit_is_traced_to_a_file(self):
        self.run_cli("update", FIXTURE, *self.dirs(), input_fn=lambda prompt: "UPDATE", **self.unit())
        logs = os.listdir(os.path.join(self.tmp, "logs"))
        self.assertEqual(len([f for f in logs if f.endswith(".trace.txt")]), 1)


class RehearsalTwinTest(CliCase):
    """The virtual copy the update is rehearsed on has to behave like the unit that was probed."""

    def plan_for(self, **unit):
        from ftflash.device import Device
        from ftflash.updater import Options, Updater
        self.unit(**unit)
        self.fw = ftfw.load(FIXTURE)
        options = Options(backup_dir=self.tmp, active_map_checked=True)
        return Updater(Device(SimTransport(self.ecu), clock=self.clock), self.fw, clock=self.clock,
                       options=options).plan(), options

    def test_twin_of_a_unit_that_does_not_report_its_map_slot_does_not_report_one_either(self):
        from ftflash.updater import Options
        plan, options = self.plan_for(realtime_layout=None)
        self.assertIsNone(plan.refusal)
        self.assertIsNone(cli.rehearse(self.fw, plan, options))
        unvouched = cli.rehearse(self.fw, plan, Options(backup_dir=self.tmp))
        self.assertIn("did not report", unvouched)

    def test_unit_whose_serial_number_is_not_plain_text_can_still_be_rehearsed(self):
        plan, options = self.plan_for()
        plan.status.serial = "55012\u00e9.A00456B.0789"
        self.assertIsNone(cli.rehearse(self.fw, plan, options))

    def test_twin_has_the_same_map_slot_in_use_as_the_unit(self):
        plan, options = self.plan_for(active_map=2)
        self.assertIsNone(cli.rehearse(self.fw, plan, options))
        plan.active_map = 3                                     # had the unit said slot 4 ...
        self.assertIn("slot 4", cli.rehearse(self.fw, plan, options))


class KeepAwakeTest(unittest.TestCase):
    def test_missing_helper_program_is_not_an_error(self):
        self.assertIsNone(cli.keep_awake(command=("/nonexistent/caffeinate",)))

    def test_helper_is_started_and_tied_to_this_process(self):
        process = cli.keep_awake(command=("true",))
        self.assertIsNotNone(process)
        self.assertEqual(process.args[-2:], ["-w", str(os.getpid())])
        process.wait(timeout=10)


class LauncherTest(unittest.TestCase):
    LAUNCHER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "ftflash")

    @unittest.skipUnless(os.path.exists("/usr/bin/python3"), "system python3 not present")
    def test_launcher_runs_from_any_folder(self):
        import subprocess
        with tempfile.TemporaryDirectory() as elsewhere:
            done = subprocess.run([self.LAUNCHER, "inspect", FIXTURE], cwd=elsewhere, capture_output=True, text=True,
                                  timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("FT550_ECU", done.stdout)

    @unittest.skipUnless(os.path.exists("/usr/bin/python3"), "system python3 not present")
    def test_launcher_ignores_look_alike_modules_in_the_current_folder(self):
        # firmware folders are downloads: a stray json.py or ftflash.py there must not be picked up
        import subprocess
        with tempfile.TemporaryDirectory() as hostile:
            for name in ("json.py", "ftflash.py", "struct.py"):
                with open(os.path.join(hostile, name), "w") as fh:
                    fh.write("raise SystemExit('hijacked by %s')\n" % name)
            done = subprocess.run([self.LAUNCHER, "simulate", FIXTURE, "--fast"], cwd=hostile, capture_output=True,
                                  text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stdout[-400:] + done.stderr)
        self.assertNotIn("hijacked", done.stdout + done.stderr)


class UsageTest(CliCase):
    def test_no_arguments_prints_the_available_commands(self):
        code, text = self.run_cli()
        self.assertEqual(code, 2)
        for command in ("inspect", "simulate", "probe", "backup", "update"):
            self.assertIn(command, text)


if __name__ == "__main__":
    unittest.main()
