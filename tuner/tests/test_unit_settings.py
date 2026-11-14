"""Settings of the tune a unit runs: read out of the unit by FuelTech's own code, and changed a byte or two at a time."""
import json
import os
import tempfile
import unittest

from fttune import catalog, demo, edit, mapfile, onunit, sending
from fttune.session import Session

from tests.test_session import SAMPLE, wait_for

KP, SWITCH = "Config/IdlePID_KP", "Config/IdleFlags/IdleEnabled"
BLOCK = 283                 # the block of settings the idle control's are in (found by FuelTech's own encoding)
RAM, FLASH = 513, 514


@unittest.skipUnless(sending.harness(), "FuelTech's own code cannot be run here")
class UnitSettingsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(SAMPLE, "rb") as fh:
            cls.blocks = sending.buffers_of([fh.read()])[0]

    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.device = demo.DemoUnit(mapfile.MapFile(SAMPLE))
        self.device.load(self.blocks)
        self.session = Session(journal=self.folder, allow_writes=True, settings_from_unit=True, check_every_s=0.1)
        self.addCleanup(self.session.close)
        self.session.follow(lambda: self.device, "usb")
        wait_for(lambda: self.session.state()["unit_settings"]["known"], seconds=60)

    def block(self):
        return self.session.unit.read_parameter(BLOCK, 0)

    def writes(self):
        return [(c, int.from_bytes(p[:2], "big")) for c, p in self.device.requests if c in (RAM, FLASH)]

    def test_units_settings_are_read_with_nothing_written_and_no_password_asked_for(self):
        state = self.session.state()
        self.assertTrue(state["edit"]["settings"])
        self.assertEqual(self.session.unit_tune.setting(KP), mapfile.MapFile(SAMPLE).setting(KP))
        self.assertEqual(self.session.feature("SEC_ITEM_ADJCMP_IDLECTRL")["settings_known"], True)
        commands = {c for c, _ in self.device.requests}
        self.assertFalse(commands & {RAM, FLASH, 515, 516, 519, 520, 521}, commands)
        self.assertNotIn(sending.TUNERS_PASSWORD, [int.from_bytes(p[:2], "big") for c, p in self.device.requests if c == 512])

    def test_setting_is_changed_in_the_units_working_memory_and_nothing_else_of_the_block_moves(self):
        before = self.block()
        answer = self.session.edit_setting(KP, "4")
        self.assertEqual(answer, {"before": "3", "after": "4"})
        after = self.block()
        self.assertEqual(self.writes(), [(RAM, BLOCK)])
        self.assertEqual(len(after), len(before))
        self.assertLessEqual(sum(1 for a, b in zip(before, after) if a != b), 2)
        self.assertEqual(self.session.unit_tune.setting(KP), "4")
        changes = self.session.state()["edit"]["changes"]
        self.assertEqual([(c["kind"], c["path"], c["before"], c["after"]) for c in changes], [("setting", KP, "3", "4")])
        with open(os.path.join(self.folder, os.listdir(self.folder)[0])) as fh:
            noted = [json.loads(line) for line in fh][-1]
        self.assertEqual((noted["what"], noted["setting"], noted["before"], noted["after"]), ("change", KP, "3", "4"))

    def test_setting_is_taken_back_put_back_and_saved_like_a_table(self):
        first = self.block()
        self.session.edit_setting(KP, "4")
        self.session.edit_setting(SWITCH, "true")
        self.session.edit_cell(42, 0, 0, 3.0)
        self.assertEqual(self.session.edit_undo()["parameter"], 42)
        self.assertEqual(self.session.edit_undo()["path"], SWITCH)
        self.assertEqual(self.session.unit_tune.setting(SWITCH), "false")
        self.assertEqual(self.session.unit_tune.setting(KP), "4")
        self.session.edit_revert()
        self.assertEqual((self.block(), self.session.unit_tune.setting(KP), self.session.state()["edit"]["changes"]), (first, "3", []))
        self.session.edit_setting(KP, "5")
        self.assertEqual(len(self.session.edit_keep()), 1)
        self.assertEqual(self.writes()[-1], (FLASH, BLOCK))
        self.device.restart()
        self.assertNotEqual(self.block(), first)
        self.assertEqual((self.session.unit_tune.setting(KP), self.session.state()["edit"]["changes"]), ("5", []))

    def test_setting_changed_on_the_unit_meanwhile_is_not_written_over(self):
        held = bytearray(self.block())
        changed = sending.setting_bytes(edit.saved(self.session.unit_tune), self._with(KP, "9"))
        (parameter, (_, wanted)), = changed.items()
        for at, byte in wanted.items():
            held[at] = byte                                         # as if set to 9 on the unit's own screen
        self.device.memory[(0, BLOCK)] = bytes(held)
        with self.assertRaises(ValueError) as caught:
            self.session.edit_setting(KP, "4")
        self.assertIn("changed on the unit", str(caught.exception))
        self.assertEqual(self.writes(), [])
        wait_for(lambda: self.session.unit_tune is not None and self.session.unit_tune.setting(KP) == "9", seconds=60)

    def _with(self, path, value):
        draft = edit.Draft(self.session.unit_tune)
        draft.set_setting(path, value)
        return draft.save()

    def test_agent_changes_a_setting_within_its_limits_once_switched_on(self):
        with self.assertRaises(ValueError):
            self.session.agent_setting(KP, 4)
        self.session.agent_allow(True)
        self.assertEqual(self.session.agent_setting(KP, 4.0)["after"], "4")         # one step of a small number
        with self.assertRaises(ValueError) as caught:
            self.session.agent_setting(KP, 9)
        self.assertIn("Go in steps", str(caught.exception))
        self.session.agent_limits(level="careful")
        with self.assertRaises(ValueError) as caught:
            self.session.agent_setting(SWITCH, True)
        self.assertIn("switch", str(caught.exception))
        self.session.agent_limits(level="free")
        self.assertEqual(self.session.agent_setting(KP, 9)["after"], "9")
        self.assertEqual(self.session.agent_setting(SWITCH, True)["after"], "true")
        self.assertEqual(self.session.agent_undo()["path"], SWITCH)

    def test_agents_tools_change_a_setting_take_it_back_and_keep_notes_over_http(self):
        from fttune import agent
        from fttune.server import serve
        server = serve(self.session, port=0)
        self.addCleanup(server.shutdown)
        app = agent.App("http://127.0.0.1:%d" % server.server_address[1])
        with self.assertRaises(agent.ToolError) as caught:
            app.change_setting(KP, 4)
        self.assertIn("switched on", str(caught.exception))
        self.session.agent_allow(True)
        listed = {s["path"]: s["value"] for s in app.read_feature("SEC_ITEM_ADJCMP_IDLECTRL")["settings"]}
        self.assertEqual(listed[KP], "3")
        done = app.change_setting(KP, 4)
        self.assertEqual((done["before"], done["after"], done["changes_not_saved"]), ("3", "4", 1))
        self.assertIn("RPM (rpm)", done["engine_now"])
        self.assertEqual(app.undo_change()["taken_back"], "IdlePID_KP")
        self.assertEqual(self.session.unit_tune.setting(KP), "3")
        self.session.notes_folder = tempfile.mkdtemp()
        app.add_note("KP 4 made the idle hunt; back to 3.")
        self.assertIn("KP 4 made the idle hunt", app.read_notes()["notes"])

    def test_setting_kept_in_two_parts_of_the_units_memory_is_changed_in_both_or_not_at_all(self):
        real, other = sending.setting_bytes, 1350
        at = 5
        was = self.session.unit.read_parameter(other, 0)[at]

        def two_parts(before, after):                   # as a newer firmware keeps the idle timing limits
            found = real(before, after)
            found[other] = ({at: was}, {at: (was + 1) % 256})
            return found

        sending.setting_bytes = two_parts
        self.addCleanup(setattr, sending, "setting_bytes", real)
        self.session.edit_setting(KP, "4")
        self.assertEqual(self.writes(), [(RAM, BLOCK), (RAM, other)])
        self.assertEqual(len(self.session.state()["edit"]["changes"]), 1)
        self.assertEqual(self.session.edit_undo()["path"], KP)
        self.assertEqual((self.session.unit.read_parameter(other, 0)[at], self.session.unit_tune.setting(KP)), (was, "3"))
        self.device.refuse[other] = 5                   # the second part is turned down: the first is taken back
        first = self.block()
        with self.assertRaises(ValueError):
            self.session.edit_setting(KP, "4")
        self.assertEqual((self.block(), self.session.state()["edit"]["changes"]), (first, []))

    def test_every_setting_of_the_units_tune_can_be_searched(self):
        found = self.session.find_settings("deadtime")
        self.assertEqual([s["path"] for s in found["settings"]], ["Config/InjDeadTime_A", "Config/InjDeadTime_B"])
        self.assertIn("Config/IdleIgnMin", [s["path"] for s in self.session.find_settings("idle ign")["settings"]])
        self.assertGreater(self.session.find_settings("")["more"], 1000)

    def test_named_choices_and_unknown_settings_are_refused(self):
        with self.assertRaises(ValueError):
            self.session.edit_setting("Config/IdleFlags/ActuatorType", "Stepper")
        with self.assertRaises(KeyError):
            self.session.edit_setting("Config/NoSuchSetting", "1")
        self.assertEqual(self.writes(), [])


class WithoutTheSettingsTest(unittest.TestCase):
    def test_plain_simulated_unit_says_why_a_setting_cannot_be_changed(self):
        session = Session(check_every_s=0.1)
        self.addCleanup(session.close)
        session.open_demo(SAMPLE)
        wait_for(lambda: session.frame()["slot"] is not None)
        self.assertFalse(session.state()["edit"]["settings"])
        with self.assertRaises(ValueError):
            session.edit_setting(KP, "4")


class LimitsOnSettingsTest(unittest.TestCase):
    def test_number_moves_by_the_levels_percent_or_one_step(self):
        limits = onunit.Limits()
        limits.check_setting("x", "700", "800", "700")              # 15 % of 700 is 105
        with self.assertRaises(onunit.LiveError):
            limits.check_setting("x", "700", "900", "700")
        limits.check_setting("x", "0.95", "0.96", "0.95")
        limits.check_setting("x", "0", "1", "0")
        with self.assertRaises(onunit.LiveError):
            limits.check_setting("x", "4", "5", "0")                # four steps in all from nothing


class NotesTest(unittest.TestCase):
    def test_notes_about_a_real_unit_are_kept_in_a_file_named_after_it_and_read_back(self):
        folder = tempfile.mkdtemp()
        device = demo.DemoUnit(mapfile.MapFile(SAMPLE))
        session = Session(notes=folder, journal=tempfile.mkdtemp(), check_every_s=0.1)
        self.addCleanup(session.close)
        session.follow(lambda: device, "usb")
        wait_for(lambda: session.status is not None)
        self.assertEqual(session.notes()["notes"], "")
        session.add_note("Dead time at 13.8 V measured as 0.62 ms.")
        session.add_note("  Idle hunts below 80 degrees:\n raise KP slowly. ", who="page")
        notes = session.notes()
        self.assertEqual(os.listdir(folder), [os.path.basename(notes["file"])])
        self.assertIn("(agent): Dead time at 13.8 V measured as 0.62 ms.", notes["notes"])
        self.assertIn("(page): Idle hunts below 80 degrees: raise KP slowly.", notes["notes"])
        with self.assertRaises(ValueError):
            session.add_note("   ")

    def test_notes_about_a_simulated_unit_are_not_written_anywhere(self):
        folder = tempfile.mkdtemp()
        session = Session(notes=folder, check_every_s=0.1)
        self.addCleanup(session.close)
        session.open_demo(SAMPLE)
        session.add_note("only a rehearsal")
        self.assertIn("only a rehearsal", session.notes()["notes"])
        self.assertEqual((session.notes()["file"], os.listdir(folder)), (None, []))
