"""A tune and an ECU: reading it out, what a setting changes, what to send to write a whole tune, and carrying that
out with a check. All of it fttune's own code; where FuelTech's own code can be run (tools/yardstick.py), it is
compared with what that code does for the same ECU, byte for byte.

The ECU is always the simulated one. What a real ECU answers to a write is not known (see fttune/demo.py).
"""
import base64
import glob
import hashlib
import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from unittest import mock

from fttune import demo, edit, layout, mapfile, sending, tables, tidy, unit
from fttune.link import Link
from ftflash import packet
from ftflash.bootmap import ECU
from tests import current

TUNER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TUNER)
SAMPLE = current.SAMPLE
SAMPLES = os.path.join(ROOT, "installer-payload", "C:", "Fueltech")
OWNER_LOGS = os.path.join(ROOT.split(os.sep + os.path.join(".claude", "worktrees"))[0], "tuner", "logs")


def small_plan(slot=1, active_slot=0, parameters=((2000, b"\x01\x02"), (2001, b"\x03"), (2002, b"\x04\x05\x06"))):
    """A plan made by hand: three parameters and the slot's name."""
    writes = [sending.Write(number, slot, data, unit.write_request(number, data, slot)) for number, data in parameters]
    name = unit.encode_name("A new tune")
    writes.append(sending.Write(unit.SLOT_NAMES[slot], active_slot, name, unit.write_request(unit.SLOT_NAMES[slot], name, active_slot)))
    return sending.Plan(slot, active_slot, unit.start_write_request(slot), writes, unit.end_write_request(slot))


@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample maps are not here")
class CarryingOutTest(unittest.TestCase):
    def setUp(self):
        self.device = demo.DemoUnit(mapfile.MapFile(SAMPLE), active_slot=0)
        self.link = Link(self.device, poll_ms=5).start()
        self.addCleanup(self.link.close)
        self.unit = unit.Unit(self.link)
        self.steps = []

    def send(self, plan):
        return sending.carry_out(self.unit, plan, progress=lambda stage, done, total: self.steps.append((stage, done, total)),
                                 settle_s=0, attempts=2)

    def test_what_was_sent_is_read_back_and_found_the_same(self):
        outcome = self.send(small_plan())
        self.assertTrue(outcome.complete)
        self.assertEqual(outcome.written, [2000, 2001, 2002, unit.SLOT_NAMES[1]])
        self.assertEqual((outcome.confirmed, outcome.differing, outcome.unread, outcome.unknown),
                         ([2000, 2001, 2002, unit.SLOT_NAMES[1]], [], [], []))
        self.assertEqual(self.device.memory[(1, 2002)], b"\x04\x05\x06")
        self.assertEqual(self.unit.slot_name(1, active_slot=0), "A new tune")

    def test_write_is_opened_before_and_closed_after_the_parameters(self):
        self.send(small_plan())
        asked = [command for command, _ in self.device.requests if command in (520, 514, 521)]
        self.assertEqual(asked, [520, 514, 514, 514, 514, 521])

    def test_what_the_slot_held_before_is_kept(self):
        self.device.memory[(1, 2001)] = b"\xaa\xbb"
        outcome = self.send(small_plan())
        self.assertEqual(outcome.before[2001], b"\xaa\xbb")
        self.assertIsNone(outcome.before[2000])                         # the slot had no such parameter
        self.assertEqual(outcome.before[unit.SLOT_NAMES[1]], unit.encode_name(""))

    def test_parameter_the_firmware_does_not_have_is_left_out_and_told(self):
        self.device.unknown.add(2001)
        outcome = self.send(small_plan())
        self.assertTrue(outcome.complete)                               # FT Manager goes on past these too
        self.assertEqual((outcome.unknown, outcome.written), ([2001], [2000, 2002, unit.SLOT_NAMES[1]]))
        self.assertNotIn(2001, outcome.confirmed)

    def test_refusal_stops_the_write_says_where_and_still_closes_it(self):
        self.device.refuse[2001] = 5
        outcome = self.send(small_plan())
        self.assertFalse(outcome.complete)
        self.assertEqual((outcome.written, outcome.stopped_at), ([2000], 2001))
        self.assertIn("refused", outcome.problem)
        self.assertEqual([command for command, _ in self.device.requests if command in (520, 521)], [520, 521])
        self.assertNotIn((1, 2002), self.device.memory)                 # nothing after the refusal was sent
        self.assertEqual(self.device.active_slot, 0)

    def test_refusal_11_of_the_security_settings_is_carried_on_from_as_ft_manager_does(self):
        self.device.refuse[856] = 11                                    # Device.WriteRam counts this one as done
        outcome = self.send(small_plan(parameters=((2000, b"\x01\x02"), (856, b"\x03"), (2002, b"\x04\x05\x06"))))
        self.assertTrue(outcome.complete, outcome.problem)
        self.assertEqual(outcome.not_taken, [{"parameter": 856, "error": 11}])
        self.assertEqual(outcome.written, [2000, 2002, unit.SLOT_NAMES[1]])
        self.assertEqual(outcome.confirmed, outcome.written)            # it is not read back, so not "differing" either
        self.assertEqual((outcome.differing, outcome.unread, outcome.unknown), ([], [], []))
        self.assertTrue(outcome.verified)
        self.assertEqual(self.device.memory[(1, 2002)], b"\x04\x05\x06")   # what came after it was written

    def test_any_other_refusal_stops_the_write_even_of_the_security_settings_or_with_error_11(self):
        for parameter, error in ((856, 5), (2001, 11)):
            with self.subTest(parameter=parameter, error=error):
                self.device.refuse = {parameter: error}
                outcome = self.send(small_plan(parameters=((2000, b"\x01\x02"), (parameter, b"\x03"), (2002, b"\x04"))))
                self.assertFalse(outcome.complete)
                self.assertEqual((outcome.written, outcome.not_taken, outcome.stopped_at), ([2000], [], parameter))

    def test_unit_that_stops_answering_stops_the_write(self):
        self.device.deaf_after = 1                                      # answers one write, then nothing
        outcome = self.send(small_plan())
        self.assertFalse(outcome.complete)
        self.assertEqual((outcome.written, outcome.stopped_at), ([2000], 2001))
        self.assertIn("did not answer", outcome.problem)

    def test_unit_that_does_not_open_the_write_gets_nothing_written(self):
        self.device.silent = True
        outcome = self.send(small_plan())
        self.assertFalse(outcome.complete)
        self.assertEqual(outcome.written, [])
        self.assertEqual([command for command, _ in self.device.requests if command == 514], [])

    def test_bytes_that_read_back_differently_are_reported_one_by_one(self):
        self.device.keeps = {2002: b"\x04\x05\x07"}                     # this "firmware" alters what it is sent
        outcome = self.send(small_plan())
        self.assertTrue(outcome.complete)
        self.assertEqual([entry["parameter"] for entry in outcome.differing], [2002])
        self.assertEqual((outcome.differing[0]["sent"], outcome.differing[0]["read"]), (b"\x04\x05\x06", b"\x04\x05\x07"))
        self.assertNotIn(2002, outcome.confirmed)

    def test_slot_in_use_is_never_written_to(self):
        with self.assertRaises(ValueError) as caught:
            self.send(small_plan(slot=0, active_slot=0))
        self.assertIn("in use", str(caught.exception))
        self.assertEqual([command for command, _ in self.device.requests if command in (520, 514)], [])

    def test_plan_that_reaches_for_another_slot_is_not_carried_out(self):
        plan = small_plan()
        plan.writes.insert(1, sending.Write(2005, 2, b"\x00", unit.write_request(2005, b"\x00", 2)))
        with self.assertRaises(ValueError):
            self.send(plan)
        self.assertEqual([command for command, _ in self.device.requests if command in (520, 514)], [])

    def test_progress_is_told_stage_by_stage(self):
        self.send(small_plan())
        stages = [stage for stage, _, _ in self.steps]
        self.assertEqual(sorted(set(stages), key=stages.index), ["keeping what the slot holds", "writing", "reading back"])
        self.assertEqual(self.steps[-1][1:], (4, 4))


@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample maps are not here")
class RehearsingTest(unittest.TestCase):
    """Reading what a sending would touch, and nothing else. The ECU is the simulated one."""

    WRITES = (520, 514, 521)

    def setUp(self):
        self.device = demo.DemoUnit(mapfile.MapFile(SAMPLE), active_slot=0)
        self.link = Link(self.device, poll_ms=5).start()
        self.addCleanup(self.link.close)
        self.unit = unit.Unit(self.link)
        self.steps = []

    def rehearse(self, plan, **options):
        return sending.rehearse(self.unit, plan, progress=lambda stage, done, total: self.steps.append((stage, done, total)),
                                **options)

    def test_nothing_is_written(self):
        before = dict(self.device.memory)
        found = self.rehearse(small_plan())
        self.assertIsNone(found.problem)
        self.assertEqual([command for command, _ in self.device.requests if command in self.WRITES], [])
        self.assertEqual(self.device.memory, before)
        self.assertEqual(self.device.active_slot, 0)

    def test_what_the_slot_holds_is_read_as_a_sending_would_keep_it(self):
        self.device.memory[(1, 2001)] = b"\xaa\xbb"
        found = self.rehearse(small_plan())
        self.assertEqual(found.held[2001], b"\xaa\xbb")
        self.assertIsNone(found.held[2000])                             # the slot has no such parameter
        self.assertEqual(found.held[unit.SLOT_NAMES[1]], unit.encode_name(""))
        self.assertEqual(found.unread, [])

    def test_map_in_use_is_compared_with_what_the_tune_would_send(self):
        self.device.memory[(0, 2000)] = b"\x01\x02"                     # as the tune has it
        self.device.memory[(0, 2001)] = b"\x09"                         # not as the tune has it; of 2002 the unit has none
        found = self.rehearse(small_plan())
        self.assertEqual((found.same, found.absent, found.locked, found.unread_in_use), ([2000], [2002], [], []))
        self.assertEqual(found.differing, [{"parameter": 2001, "tune": b"\x03", "unit": b"\x09"}])

    def test_name_of_the_other_slot_is_no_part_of_the_map_in_use(self):
        found = self.rehearse(small_plan())
        compared = found.same + found.absent + found.locked + [entry["parameter"] for entry in found.differing]
        self.assertEqual(sorted(compared), [2000, 2001, 2002])

    def test_slot_that_reads_just_like_the_map_in_use_is_noticed(self):
        for parameter, data in ((2000, b"\x01\x02"), (2001, b"\x09")):
            self.device.memory[(0, parameter)] = self.device.memory[(1, parameter)] = data
        self.device.memory[(1, 2002)] = b"\x07"                         # only the other slot has this one
        found = self.rehearse(small_plan())
        self.assertEqual((found.in_both, found.alike), ([2000, 2001], [2000, 2001]))

    def test_slots_that_hold_different_things_are_not_called_alike(self):
        self.device.memory[(0, 2000)], self.device.memory[(1, 2000)] = b"\x01\x02", b"\x01\x03"
        found = self.rehearse(small_plan())
        self.assertEqual((found.in_both, found.alike), ([2000], []))

    def test_what_the_unit_keeps_under_a_password_is_not_called_different(self):
        class Locked:
            """An ECU that hands every parameter back the way it does for a map a tuner has locked."""

            def read_kept(self, parameter, slot=0):
                return b"\x7f\x7f", True

        found = sending.rehearse(Locked(), small_plan())
        self.assertEqual((found.locked, found.differing, found.same), ([2000, 2001, 2002], [], []))

    def test_unit_that_does_not_answer_ends_the_rehearsal_and_says_so(self):
        self.device.silent = True
        found = self.rehearse(small_plan(), give_up_after=1)
        self.assertIn("did not answer", found.problem)
        self.assertEqual((found.held, found.same), ({}, []))

    def test_progress_is_told_for_both_readings(self):
        self.rehearse(small_plan())
        stages = [stage for stage, _, _ in self.steps]
        self.assertEqual(sorted(set(stages), key=stages.index), ["reading the slot", "reading the map in use"])
        self.assertEqual((self.steps[3][1:], self.steps[-1][1:]), ((4, 4), (3, 3)))

    def test_slot_in_use_is_not_one_to_rehearse_a_sending_to(self):
        with self.assertRaises(ValueError) as caught:
            self.rehearse(small_plan(slot=0, active_slot=0))
        self.assertIn("in use", str(caught.exception))
        self.assertEqual([command for command, _ in self.device.requests if command == 512], [])


def members(plan):
    """A plan, member for member, for comparing two."""
    return (plan.slot, plan.active_slot, plan.start, plan.end, plan.tune_format, plan.unit_format,
            [tuple(write) for write in plan.writes])


def status(compat=182, product=550, variation=0):
    """An ECU's answer about itself."""
    two = lambda v: int(v).to_bytes(2, "big")
    return (two(compat) + two(53100) * 3 + two(198) * 2 + two(product) + two(1) + two(3) * 2 + b"0" * 17 + two(variation) +
            two(1) + bytes(8) + bytes([0]) + two(53100) * 2 + two(65535) + two(53100))


def edited(path, changes):
    """A tune file like the one at ``path`` with settings changed ({place: value}), written beside the tests."""
    draft = edit.Draft(mapfile.MapFile(path))
    for place, value in changes.items():
        draft.set_setting(place, value, named=True)
    where = os.path.join(tempfile.gettempdir(), "fttune-test-edited-%d.ftm" % os.getpid())
    with open(where, "wb") as fh:
        fh.write(draft.save())
    return where


@unittest.skipUnless(current.there(), "FT Manager's sample tune or the layout of map format 182 is not here")
class PlanTest(unittest.TestCase):
    """What fttune's own code sends to write a whole tune: FT Manager's Device.WriteAdjust, done here."""

    @classmethod
    def setUpClass(cls):
        cls.tune = current.tune()
        cls.status = demo.DemoUnit(cls.tune)._status()
        cls.plan = sending.plan_for(current.path(), 1, cls.status, active_slot=0)

    def test_write_is_opened_for_the_slot_then_parameters_follow_then_it_is_closed(self):
        self.assertEqual(self.plan.start, unit.start_write_request(1))
        self.assertEqual(self.plan.end, unit.end_write_request(1))
        self.assertEqual([w.parameter for w in self.plan.writes[:-1]], layout.parameters(182))
        self.assertEqual((self.plan.tune_format, self.plan.unit_format), (182, 182))

    def test_everything_goes_to_the_chosen_slot_and_its_name_through_the_slot_in_use(self):
        elsewhere = [(w.parameter, w.slot) for w in self.plan.writes if w.slot != 1]
        self.assertEqual(elsewhere, [(unit.SLOT_NAMES[1], 0)])
        named = self.plan.writes[-1]
        self.assertEqual(unit.decode_name(named.data).strip(), self.tune.name)    # the file's own name ends in a space

    def test_requests_are_the_ecus_own_write_requests(self):
        for write in self.plan.writes:
            self.assertEqual(unit.write_request(write.parameter, write.data, write.slot), write.raw, write.parameter)

    def test_tables_in_it_hold_what_the_tune_file_holds(self):
        sent = {w.parameter: w.data for w in self.plan.writes}
        compared = 0
        for table in self.tune.tables():
            if table.empty or table.kind.parameter not in sent:
                continue
            theirs = tables.decode(table.kind, sent[table.kind.parameter])
            if (theirs.rows, theirs.columns) != (table.rows, table.columns):
                continue                                # FT Manager's tidying-up before a write reshapes a few tables
            for line, their_line in zip(table.cells, theirs.cells):
                for value, their_value in zip(line, their_line):
                    self.assertAlmostEqual(value, their_value, delta=0.5 / table.kind.value_scale + 1e-9, msg=table.kind.key)
            compared += 1
        self.assertGreater(compared, 150)

    def test_what_the_tidying_up_changed_is_told(self):
        self.assertIsInstance(self.plan.said, list)
        for told in self.plan.said:
            self.assertIsInstance(told, str)

    def test_ecu_of_another_product_is_not_planned_for(self):
        other = bytearray(self.status)
        other[12:14] = (600).to_bytes(2, "big")                        # says it is an FT600
        with self.assertRaises(sending.SendError) as caught:
            sending.plan_for(current.path(), 1, bytes(other), active_slot=0)
        self.assertIn("FT600", str(caught.exception))

    def test_slot_in_use_is_not_planned_for(self):
        with self.assertRaises(sending.SendError) as caught:
            sending.plan_for(current.path(), 0, self.status, active_slot=0)
        self.assertIn("in use", str(caught.exception))

    def test_tune_file_older_than_fttune_brings_up_to_date_is_refused_and_says_why(self):
        old = edit.Draft(current.made_from()).tune
        old._root.find("AdjustVersion").text = "100"
        where = os.path.join(tempfile.gettempdir(), "fttune-test-old-%d.ftm" % os.getpid())
        with open(where, "wb") as fh:
            fh.write(edit.saved(old))
        with self.assertRaises(sending.SendError) as caught:
            sending.plan_for(where, 1, self.status, active_slot=0)
        self.assertIn("older FT Manager", str(caught.exception))
        self.assertIn("older FT Manager", sending.cannot_send(self.status, mapfile.MapFile(where)))
        self.assertIsNone(sending.cannot_send(self.status, self.tune))
        self.assertIsNone(sending.cannot_send(self.status, current.made_from()))       # file version 124 is

    def test_ecu_of_a_map_format_without_a_layout_is_refused_and_no_tool_to_run_is_named(self):
        for compat in (175, 172):
            with self.assertRaises(sending.SendError) as caught:
                sending.plan_for(current.path(), 1, status(compat), active_slot=0)
            self.assertIn("map format %d" % compat, str(caught.exception))
            self.assertNotIn("gen_layout", str(caught.exception))
        said = str(sending.cannot_send(status(175), self.tune))
        self.assertIn("no layout of map format 175", said)
        self.assertNotIn("gen_layout", said)

    @unittest.skipUnless(layout.known(127), "the layout of map format 127 is not here")
    def test_ecu_of_map_format_127_is_refused_as_ft_managers_own_write_fails_there(self):
        with self.assertRaises(sending.SendError) as caught:
            sending.plan_for(current.path(), 1, status(127), active_slot=0)
        self.assertIn("127", str(caught.exception))

    def test_value_that_does_not_fit_is_refused_naming_the_setting_and_nothing_is_planned(self):
        with self.assertRaises(sending.SendError) as caught:
            sending.plan_for(edited(current.path(), {"Config/IdlePID_KP": "100000"}), 1, self.status, active_slot=0)
        self.assertIn("IdlePID_KP", str(caught.exception))

    @unittest.skipUnless(layout.known(156), "the layout of map format 156 is not here")
    def test_table_without_one_of_its_cells_is_refused_where_ft_managers_own_write_stops_on_it(self):
        lacking = edit.Draft(self.tune).tune
        cells = lacking._root.find(self.tune.table(42).kind.path + "/Tabela/Item/Value")[0]
        cells.remove(cells[0])
        where = os.path.join(tempfile.gettempdir(), "fttune-test-cell-%d.ftm" % os.getpid())
        with open(where, "wb") as fh:
            fh.write(edit.saved(lacking))
        with self.assertRaises(sending.SendError) as caught:
            sending.plan_for(where, 1, status(156), active_slot=0)
        self.assertIn("no cell", str(caught.exception))
        self.assertEqual(len(sending.plan_for(where, 1, status(157), active_slot=0).writes), len(layout.parameters(157)) + 1)

    def test_automatic_gearbox_below_map_format_185_is_refused_as_ft_managers_send_dialog_refuses_it(self):
        where = edited(current.path(), {"Config/AutoGearboxFlags/Enabled": "true"})
        with self.assertRaises(sending.SendError) as caught:
            sending.plan_for(where, 1, self.status, active_slot=0)
        self.assertIn("automatic gearbox", str(caught.exception))
        self.assertIn("automatic gearbox", sending.cannot_send(self.status, mapfile.MapFile(where)))
        self.assertNotIn("automatic gearbox", str(sending.cannot_send(status(189), mapfile.MapFile(where))))
        self.assertIsNone(sending.cannot_send(self.status, self.tune))

    def test_idle_actuator_that_would_take_outputs_in_use_is_refused_naming_each_and_what_it_did(self):
        where = edited(current.path(), {"Config/IdleFlags/ActuatorType": "StepMotor"})    # a bipolar one: C1 to C4
        with self.assertRaises(sending.SendError) as caught:
            sending.plan_for(where, 1, self.status, active_slot=0)
        told = str(caught.exception)
        for output in ("C1 (Lenta_PWM)", "C3 (VVTI_Exaust_1)", "C4 (VVTI_Intake_1)"):
            self.assertIn(output, told)
        self.assertNotIn("C2", told)                                    # it was free
        self.assertIn("by hand", told)

    def test_idle_actuator_whose_outputs_are_free_is_planned_as_ft_manager_tidies_it(self):
        where = edited(current.path(), {"Config/IdleFlags/ActuatorType": "StepMotor",
                                        "Config/AuxOutFlags7/StepMotorModel": "Unipolar"})     # A9 to A12, all free
        plan = sending.plan_for(where, 1, self.status, active_slot=0)
        self.assertIn("outputs A9 to A12 were given to the idle stepper motor", plan.said)

    def test_tune_that_lacks_settings_of_the_format_is_refused(self):
        with self.assertRaises(sending.SendError) as caught:
            sending.buffers_of([edit.saved(layout.fresh(182))])
        self.assertIn("lacks", str(caught.exception))

    def test_whole_tune_carried_out_on_the_simulated_ecu_is_confirmed_and_reads_as_the_file(self):
        device = demo.DemoUnit(self.tune, active_slot=0)
        link = Link(device, poll_ms=2).start()
        self.addCleanup(link.close)
        simulated = unit.Unit(link)
        outcome = sending.carry_out(simulated, self.plan, settle_s=0)
        self.assertTrue(outcome.complete, outcome.problem)
        self.assertEqual((outcome.unknown, outcome.differing, outcome.unread), ([], [], []))
        self.assertEqual(len(outcome.confirmed), len(self.plan.writes))
        self.assertEqual(device.active_slot, 0)                         # the map in use was not touched
        fuel = simulated.read_table(self.tune.table(42).kind, slot=1)
        self.assertEqual((fuel.rows, fuel.columns), (self.tune.table(42).rows, self.tune.table(42).columns))
        self.assertAlmostEqual(fuel.cells[0][0], self.tune.table(42).cells[0][0])
        # and read out again, the slot gives the tune as sent
        read = sending.read_settings(simulated, device._status(), 1, active_slot=0)
        self.assertEqual(read.setting("Config/IdlePID_KP"), self.tune.setting("Config/IdlePID_KP"))
        self.assertEqual(read.name, self.tune.name)

    def test_ecu_that_keeps_blocks_longer_than_the_converter_writes_them_confirms_a_sending_and_reads_as_the_file(self):
        # as a real FT550 on firmware 5.31 does: four bytes more of 296, ten more of 856
        device = demo.DemoUnit(self.tune, active_slot=0)
        device.tails = {296: bytes(4), 856: bytes.fromhex("a1400fa00064002800c8")}
        device.load(sending.buffers_of([current.data()])[0])
        link = Link(device, poll_ms=2).start()
        self.addCleanup(link.close)
        simulated = unit.Unit(link)
        self.assertEqual(len(simulated.read_parameter(296, 0)), 576)
        found = sending.rehearse(simulated, self.plan)
        self.assertEqual((found.problem, found.differing), (None, []))
        self.assertIn(296, found.same)
        outcome = sending.carry_out(simulated, self.plan, settle_s=0)
        self.assertTrue(outcome.verified, (outcome.problem, [entry["parameter"] for entry in outcome.differing]))
        self.assertEqual((len(simulated.read_parameter(296, 1)), len(simulated.read_parameter(856, 1))), (576, 100))
        for slot in (0, 1):
            read = sending.read_settings(simulated, device._status(), slot, active_slot=0)
            self.assertEqual(read.longer, {296: 4, 856: 10})
            self.assertEqual(read.setting("Config/IdlePID_KP"), self.tune.setting("Config/IdlePID_KP"))
            self.assertEqual(read.setting("Interface/UnitDensity"), self.tune.setting("Interface/UnitDensity"))

    def test_test_block_of_the_security_settings_is_zeros_from_map_format_182_on_as_ft_managers_sending_writes_it(self):
        marked = edit.Draft(self.tune).tune
        marked._root.find(sending.TEST_BLOCK).text = base64.b64encode(bytes(range(1, 17))).decode()
        where = os.path.join(tempfile.gettempdir(), "fttune-test-block-%d.ftm" % os.getpid())
        with open(where, "wb") as fh:
            fh.write(edit.saved(marked))
        for compat in (182, 189):                       # (the layouts below 182 have no test block)
            if not layout.known(compat):
                continue
            with self.subTest(compat=compat):
                block, (first, size) = layout._load(compat).settings[sending.TEST_BLOCK]["fields"][0][:2]
                plan = sending.plan_for(where, 1, status(compat), active_slot=0)
                plain = sending.plan_for(current.path(), 1, status(compat), active_slot=0)
                data = {write.parameter: write.data for write in plan.writes}[block]
                self.assertEqual(data[first:first + size], bytes(size))
                # nothing else of it differs from the plan of the same tune with zeros there
                self.assertEqual(data[:first] + data[first + size:],
                                 {w.parameter: w.data for w in plain.writes}[block][:first] +
                                 {w.parameter: w.data for w in plain.writes}[block][first + size:])


def sha(data):
    return hashlib.sha224(data).digest()


@unittest.skipUnless(current.there(), "FT Manager's sample tune or the layout of map format 182 is not here")
class HashesTest(unittest.TestCase):
    """Command 528, which FT Manager sends with from map format 182 on: the hash of what each parameter of a slot holds."""

    def setUp(self):
        self.device = demo.DemoUnit(current.tune(), active_slot=0)
        self.device.load(sending.buffers_of([current.data()])[0])
        self.link = Link(self.device, poll_ms=2).start()
        self.addCleanup(self.link.close)
        self.unit = unit.Unit(self.link)
        self.parameters = layout.parameters(182)

    def asked(self):
        return [payload for command, payload in self.device.requests if command == 528]

    def test_request_is_each_parameter_then_28_zero_bytes_for_each_addressed_like_a_read(self):
        raw = unit.hash_request([283, 1116], slot=2)
        self.assertEqual(raw, packet.build(ECU, 528, bytes.fromhex("011b045c") + bytes(56), adjust=2))
        self.assertEqual(packet.parse(raw).flags, packet.parse(packet.build(ECU, 512, b"\x01\x1b", adjust=2)).flags)

    def test_every_hash_is_that_of_what_the_slot_keeps_asked_thirty_to_a_request(self):
        found = self.unit.hashes(self.parameters, slot=0)
        self.assertEqual(sorted(found), sorted(self.parameters))
        for parameter in self.parameters:
            self.assertEqual(found[parameter], sha(self.device.memory[(0, parameter)]), parameter)
        self.assertEqual([len(payload) // 30 for payload in self.asked()], [30] * 13 + [6])
        self.assertEqual([payload[:2] for payload in self.asked()][:2],
                         [p.to_bytes(2, "big") for p in (self.parameters[0], self.parameters[30])])

    def test_what_is_only_in_working_memory_is_not_in_the_hash(self):
        kept = self.device.memory[(0, 42)]
        self.device.working[(0, 42)] = b"\x00" + kept[1:]
        self.assertEqual(self.unit.hashes([42], slot=0), {42: sha(kept)})

    def test_slot_that_keeps_nothing_and_parameter_the_firmware_lacks_are_hashed_as_assumed(self):
        self.device.unknown.add(46)
        self.assertEqual(self.unit.hashes([42, 46], slot=1), {42: sha(b""), 46: bytes(28)})

    def test_late_answer_to_another_request_is_dropped_and_the_right_one_taken(self):
        self.unit.hashes(self.parameters[:30], slot=0)
        self.device.hash_stale_once = True              # the answer to the first request comes again, before the next one's
        found = self.unit.hashes(self.parameters[30:60], slot=0)
        self.assertEqual(found, {p: sha(self.device.memory[(0, p)]) for p in self.parameters[30:60]})
        self.assertEqual(len(self.asked()), 2)          # and the second was not asked again

    def test_refusal_is_told_with_its_error_and_nothing_more_is_asked(self):
        self.device.hash_refused = 2                    # a firmware that does not know the command
        with self.assertRaises(unit.Refused) as caught:
            self.unit.hashes(self.parameters, slot=1)
        self.assertEqual((caught.exception.code, len(self.asked())), (2, 1))

    def test_requests_that_stay_unanswered_leave_their_parameters_out_and_the_rest_is_not_asked(self):
        self.device.hash_silent = True
        self.assertEqual(self.unit.hashes(self.parameters, slot=0, tries=1), {})
        self.assertEqual(len(self.asked()), unit.HASH_GIVE_UP_AFTER)


@unittest.skipUnless(current.there(), "FT Manager's sample tune or the layout of map format 182 is not here")
class SendingByHashTest(unittest.TestCase):
    """A sending to an ECU of map format 182 or above, as FT Manager makes it: the slot's hashes are asked inside the
    opened write and only what differs is written, with the log channels' settings and the slot's name. The ECU keeps
    296 and 856 longer than the converter writes them, as a real FT550 on firmware 5.31 does."""

    WRITES = (520, 514, 521)

    @classmethod
    def setUpClass(cls):
        cls.tune = current.tune()
        cls.status = demo.DemoUnit(cls.tune)._status()
        cls.plan = sending.plan_for(current.path(), 1, cls.status, active_slot=0)
        draft = edit.Draft(cls.tune)
        draft.set_cell(42, 0, 0, 3.0)
        where = os.path.join(tempfile.gettempdir(), "fttune-test-one-table-%d.ftm" % os.getpid())
        with open(where, "wb") as fh:
            fh.write(draft.save())
        cls.changed = sending.plan_for(where, 1, cls.status, active_slot=0)
        cls.name = unit.SLOT_NAMES[1]

    def setUp(self):
        self.device = demo.DemoUnit(self.tune, active_slot=0)
        self.device.tails = {296: bytes(4), 856: bytes.fromhex("a1400fa00064002800c8")}
        self.device.load(sending.buffers_of([current.data()])[0])
        self.link = Link(self.device, poll_ms=2).start()
        self.addCleanup(self.link.close)
        self.unit = unit.Unit(self.link)

    def send(self, plan):
        outcome = sending.carry_out(self.unit, plan, settle_s=0)
        self.assertTrue(outcome.verified, (outcome.problem, outcome.differing[:1], outcome.unread))
        return outcome

    def test_slot_that_held_nothing_is_written_everything(self):
        self.assertTrue(self.plan.by_hash)
        outcome = self.send(self.plan)
        self.assertEqual(outcome.written, [write.parameter for write in self.plan.writes])
        self.assertEqual((outcome.already, outcome.blank, outcome.unhashed), ([], [], None))

    def test_tune_sent_to_a_slot_that_holds_it_writes_only_the_longer_blocks_the_log_settings_and_the_name(self):
        self.send(self.plan)
        asked = len(self.device.requests)
        outcome = self.send(self.plan)
        self.assertEqual(outcome.written, [296, 856, 460, 1116, self.name])
        self.assertEqual((outcome.to_write, outcome.confirmed), (outcome.written, outcome.written))
        self.assertEqual(len(outcome.already), len(self.plan.writes) - 5)
        # the hashes are asked once the write is opened, and before anything is written
        commands = [c for c, _ in self.device.requests[asked:] if c in self.WRITES + (528,)]
        self.assertEqual(commands, [520] + [528] * 14 + [514] * 5 + [521])

    def test_tune_that_differs_in_one_table_writes_that_table_too(self):
        self.send(self.plan)
        outcome = self.send(self.changed)
        self.assertEqual(sorted(outcome.written, key=str), sorted([42, 296, 856, 460, 1116, self.name], key=str))
        self.assertEqual(self.unit.read_table(self.tune.table(42).kind, slot=1).cells[0][0], 3.0)

    def test_hash_of_all_zeros_counts_as_the_same_and_is_not_written(self):
        self.send(self.plan)
        self.device.unknown.add(42)                     # this "firmware" hashes it as zeros
        outcome = self.send(self.changed)
        self.assertEqual((outcome.blank, outcome.written), ([42], [296, 856, 460, 1116, self.name]))
        self.assertNotEqual(self.unit.read_table(self.tune.table(42).kind, slot=1).cells[0][0], 3.0)

    @unittest.skipUnless(layout.known(168), "the layout of map format 168 is not here")
    def test_ecu_below_map_format_182_is_sent_everything_and_never_asked_for_hashes(self):
        self.send(self.plan)                            # the slot holds the tune: by its hashes almost nothing is written
        older = sending.plan_for(current.path(), 1, status(168), active_slot=0)
        self.assertFalse(older.by_hash)
        asked = len(self.device.requests)
        outcome = sending.carry_out(self.unit, older, settle_s=0)
        self.assertEqual(outcome.written, [write.parameter for write in older.writes])
        self.assertEqual((outcome.to_write, outcome.already, outcome.unhashed), (outcome.written, [], None))
        self.assertEqual([c for c, _ in self.device.requests[asked:] if c == 528], [])

    def test_ecu_that_does_not_answer_or_refuses_the_request_for_hashes_is_written_everything_and_it_says_so(self):
        self.send(self.plan)
        for switch, value, told in (("hash_silent", True, "did not say"), ("hash_refused", 2, "(error 2)")):
            with self.subTest(switch=switch):
                setattr(self.device, switch, value)
                outcome = self.send(self.plan)
                setattr(self.device, switch, getattr(demo.DemoUnit(self.tune), switch))
                self.assertEqual(outcome.written, [write.parameter for write in self.plan.writes])
                self.assertIn(told, outcome.unhashed)
                self.assertIn("every parameter was sent", outcome.unhashed)

    def test_rehearsal_says_what_the_sending_then_writes_and_writes_nothing(self):
        self.send(self.plan)
        asked = len(self.device.requests)
        found = sending.rehearse(self.unit, self.changed)
        self.assertIsNone(found.problem)
        self.assertEqual([c for c, _ in self.device.requests[asked:] if c in self.WRITES], [])
        self.assertEqual(sorted(found.would_write, key=str), sorted([42, 296, 856, 460, 1116, self.name], key=str))
        outcome = self.send(self.changed)
        self.assertEqual((found.would_write, found.already, found.blank), (outcome.to_write, outcome.already, outcome.blank))


@unittest.skipUnless(current.there(), "FT Manager's sample tune or the layout of map format 182 is not here")
class SettingBytesTest(unittest.TestCase):
    """What a change to one setting changes in an ECU's memory."""

    def change(self, place, value):
        draft = edit.Draft(current.tune())
        draft.set_setting(place, value, named=True)
        return sending.setting_bytes(current.data(), draft.save())

    def test_one_setting_is_a_byte_or_two_of_one_block(self):
        changed = self.change("Config/IdlePID_KP", "4")
        self.assertEqual(list(changed), [283])
        before, after = changed[283]
        self.assertEqual(sorted(before), sorted(after))
        self.assertLessEqual(len(after), 2)

    def test_a_block_the_ecu_holds_in_two_pieces_is_given_by_its_pieces(self):
        with mock.patch.object(sending.layout, "setting_bytes",
                               return_value={460: ({5: 1, 2180: 2}, {5: 3, 2180: 4}), 283: ({0: 0}, {0: 1})}):
            changed = self.change("Config/IdlePID_KP", "4")
        self.assertEqual(changed, {460: ({5: 1}, {5: 3}), 1116: ({2: 2}, {2: 4}), 283: ({0: 0}, {0: 1})})

    def test_value_that_does_not_fit_is_refused_naming_the_setting(self):
        with self.assertRaises(sending.SendError) as caught:
            self.change("Config/IdlePID_KP", "100000")
        self.assertIn("IdlePID_KP", str(caught.exception))

    def test_name_the_format_does_not_have_is_refused(self):
        with self.assertRaises(sending.SendError):
            self.change("Config/EngineFlags/WheelSensorEdge", "Sideways")

    def test_tune_of_a_map_format_without_a_layout_is_refused(self):
        with self.assertRaises(sending.SendError) as caught:
            sending.setting_bytes(edit.saved(current.made_from()), edit.saved(current.made_from()))
        self.assertIn("map format 172", str(caught.exception))


class Locked:
    """An ECU that hands every parameter back the way it does for a map a tuner has locked."""

    def read_kept(self, parameter, slot=0):
        return b"\x7f\x7f", True

    def slot_name(self, index, active_slot):
        return ""


@unittest.skipUnless(current.there(), "FT Manager's sample tune or the layout of map format 182 is not here")
class ReadingTest(unittest.TestCase):
    """The whole tune read out of an ECU (the simulated one) by fttune's own code."""

    def setUp(self):
        self.tune = current.tune()
        self.device = demo.DemoUnit(self.tune, active_slot=0)
        self.device.load(sending.buffers_of([current.data()])[0])
        self.link = Link(self.device, poll_ms=2).start()
        self.addCleanup(self.link.close)
        self.unit = unit.Unit(self.link)

    def read(self):
        return sending.read_settings(self.unit, self.device._status(), 0)

    def test_tune_read_holds_the_settings_and_tables_the_ecu_holds(self):
        read = self.read()
        for place in ("Config/IdlePID_KP", "Config/IdleFlags/IdleEnabled", "Config/EngineFlags/WheelSensorEdge"):
            self.assertEqual(read.setting(place), self.tune.setting(place), place)
        self.assertEqual((read.table(42).rows, read.table(42).cells), (self.tune.table(42).rows, self.tune.table(42).cells))
        self.assertEqual((read.name, read.fields["Index"], read.compat, read.product_id), (self.tune.name, "0", 182, 550))
        self.assertEqual(read.unread, {"SecurityConfig/Security_Tuner_Password"})
        self.assertEqual(read.fields["AdjustVersion"], "137")

    def test_the_tuners_password_is_never_asked_and_nothing_is_written(self):
        self.read()
        asked = [int.from_bytes(p[:2], "big") for c, p in self.device.requests if c == 512]
        self.assertNotIn(sending.TUNERS_PASSWORD, asked)
        self.assertEqual([c for c, _ in self.device.requests if c not in (512, 513, 517, 518)], [])
        self.assertEqual(asked[:len(layout.read_order(182))][:3], layout.read_order(182)[:3])

    def test_read_tune_gives_a_tune_file(self):
        self.assertEqual(mapfile.MapFile("read", data=sending.read_tune(self.unit, self.device._status(), 0)).compat, 182)

    def test_ecu_that_keeps_its_tune_under_a_password_is_refused(self):
        with self.assertRaises(sending.SendError) as caught:
            sending.read_settings(Locked(), self.device._status(), 0)
        self.assertIn("password", str(caught.exception))

    def test_ecu_that_lacks_a_part_of_the_tune_is_refused_naming_it_as_ft_manager_gives_up_too(self):
        del self.device.memory[(0, 283)]
        with self.assertRaises(sending.SendError) as caught:
            self.read()
        self.assertIn("283", str(caught.exception))

    def test_ecu_without_the_log_channels_settings_is_read_on_as_ft_manager_reads_on(self):
        # FT Manager's reading carries on without them, with a fresh tune's channel settings (none), and then makes
        # the log settings of the channels the ECU logs
        for parameter in sending.MAY_LACK:
            del self.device.memory[(0, parameter)]
        read = self.read()
        asked = [int.from_bytes(p[:2], "big") for c, p in self.device.requests if c == 512]
        self.assertTrue(set(sending.MAY_LACK) <= set(asked))
        logged = [item.findtext("ChannelID") for item in read._root.find("Datalogger/Channels")]
        shown = [item.findtext("ChannelID") for item in read._root.find("Datalogger/FTManagerChannels")]
        self.assertEqual(sorted(shown), sorted(set(logged) - set(tidy._NOT_SCALED)))
        held = {n: d for (slot, n), d in self.device.memory.items() if slot == 0 and n in layout.read_order(182)}
        decoded = layout.decode(182, held)                      # without the block: its settings are not taken as read
        self.assertTrue(any(place.startswith("Datalogger/FTManagerChannels/") for place in decoded.unread))
        self.assertEqual(len(decoded._root.find("Datalogger/FTManagerChannels")), 0)        # and are a fresh tune's: none

    def test_ecu_with_half_of_the_log_channels_settings_is_not_read(self):
        del self.device.memory[(0, 1116)]
        with self.assertRaises(sending.SendError) as caught:
            self.read()
        self.assertIn("log channels' settings", str(caught.exception))

    def test_ecu_that_stops_answering_is_not_read(self):
        self.device.silent = True
        with self.assertRaises(sending.SendError):
            self.read()

    def test_ecu_of_a_map_format_without_a_layout_is_refused_and_no_tool_to_run_is_named(self):
        with self.assertRaises(sending.SendError) as caught:
            sending.read_settings(self.unit, status(175), 0)
        self.assertIn("no layout of map format 175", str(caught.exception))
        self.assertNotIn("gen_layout", str(caught.exception))
        self.assertEqual([c for c, _ in self.device.requests if c == 512], [])


def as_sent_from_182(plan):
    """FT Manager's own Device.WriteAdjust plan as its sending from map format 182 on writes those bytes: the same, but
    for the security settings' test block, which that sending fills with zeros (sending._test_block_cleared says
    where in FT Manager). Below 182 the plan itself."""
    if not sending.by_hash(plan.unit_format):
        return plan
    block, (first, size) = layout._load(plan.unit_format).settings[sending.TEST_BLOCK]["fields"][0][:2]
    writes = []
    for write in plan.writes:
        if write.parameter == block and write.slot == plan.slot:
            data = write.data[:first] + bytes(size) + write.data[first + size:]
            write = sending.Write(write.parameter, write.slot, data, unit.write_request(write.parameter, data, write.slot))
        writes.append(write)
    return sending.Plan(plan.slot, plan.active_slot, plan.start, writes, plan.end, plan.tune_format, plan.unit_format)


def _yardstick():
    """tools/yardstick.py where FuelTech's own code can be run here, else None."""
    sys.path.insert(0, os.path.join(TUNER, "tools"))
    try:
        import yardstick
    except Exception:
        return None
    return yardstick if yardstick.harness() is not None else None


YARDSTICK = _yardstick()


@unittest.skipUnless(YARDSTICK and current.there(), "needs the FuelTech-code harness and the sample tunes")
class ReadAgainstFuelTechTest(unittest.TestCase):
    """The tune read by fttune's own code against what FT Manager's own Device.ReadAdjust makes of the same ECU."""

    def against(self, tune, lacking=(), left_out=lambda unread: unread):
        """Where the two readings differ. ``lacking``: parameters the ECU does not have; ``left_out(the places not
        taken as read)``: those of them the comparison leaves out."""
        device = demo.DemoUnit(tune, active_slot=0)
        device.load(sending.buffers_of([edit.saved(tune)])[0])
        for parameter in lacking:
            del device.memory[(0, parameter)]
        link = Link(device, poll_ms=2).start()
        self.addCleanup(link.close)
        simulated = unit.Unit(link)
        ours = sending.read_settings(simulated, device._status(), 0)
        theirs = mapfile.MapFile("theirs", data=YARDSTICK.read_adjust(simulated, device._status(), 0))
        import gen_layout
        return gen_layout.compare_tunes(ours, theirs, layout._load(tune.compat).tables, left_out(ours.unread))

    def test_settings_and_tables_are_what_ft_managers_own_read_makes_of_them(self):
        tunes = [current.tune(compat) for compat in (182, 189) if current.there(compat)]
        owner = _owners_tune()
        if owner is not None:
            tunes.append(owner)
        for tune in tunes:
            differ = self.against(tune)
            # the serial number FT Manager writes enciphered with a key of its own, and its own version
            self.assertEqual(sorted(place for place, _, _ in differ), ["SERIAL", "SW_Version"], tune.compat)

    def test_ecu_without_the_log_channels_settings_is_read_as_ft_manager_reads_it(self):
        """FT Manager then makes the log settings of every channel the ECU logs, as fttune does: the same channels in
        the same order with the same scales, but for the colour, which FT Manager makes up at random where it has
        none of its own for a channel."""
        if not current.there(182):
            self.skipTest("the layout of map format 182 is not here")
        # the settings made are compared too, though they count as not read from the ECU
        made = lambda unread: {place for place in unread if not place.startswith("Datalogger/FTManagerChannels/")}
        differ = self.against(current.tune(182), lacking=sending.MAY_LACK, left_out=made)
        places = sorted(place for place, _, _ in differ)
        self.assertTrue(any(place.startswith("Datalogger/FTManagerChannels/") for place in places))     # compared, then
        colours = [place for place in places if place.startswith("Datalogger/FTManagerChannels/")
                   and place.rsplit("/", 1)[-1] in ("ColorR", "ColorG", "ColorB")]
        self.assertEqual([place for place in places if place not in colours], ["SERIAL", "SW_Version"])


def _owners_tune():
    """The tune of the owner's ECU, from the newest of its logs; None where those are not on this computer."""
    from fttune import logfile
    found = sorted(glob.glob(os.path.join(OWNER_LOGS, "*.ftml")))
    return logfile.LogFile(found[-1]).tune if found else None


# The jobs of the strict comparison: tune files (made current by FuelTech's own loader and saver) and ECUs (map
# format, product, product variation) to send them to.
VARIATIONS = {(550, 600): (0, 401, 601, 700, 800), (600, 700): (0, 601)}       # by product number; others 0 only


def _jobs(folder):
    samples = sorted(glob.glob(os.path.join(SAMPLES, "**", "*.ftm"), recursive=True))
    picked = [current.SAMPLE] + samples[::max(1, len(samples) // 10)][:10]
    made = YARDSTICK.resave(picked, folder)
    paths = [saved for _, saved in made] + [current.path(compat) for compat in (182, 189) if current.there(compat)]
    owner = _owners_tune()
    if owner is not None:
        where = os.path.join(folder, "owner.ftm")
        with open(where, "wb") as fh:
            fh.write(edit.saved(owner))
        paths.append(where)
    jobs = []
    formats = [compat for compat in (127, 156, 157, 168, 182, 189) if layout.known(compat)]
    for number, path in enumerate(paths):
        tune = mapfile.MapFile(path)
        product = tune.product_id
        variations = next((v for (low, high), v in VARIATIONS.items() if low <= product < high), (0,))
        for compat in formats:
            jobs.append((path, compat, product, variations[(number + compat) % len(variations)]))
    return jobs


@unittest.skipUnless(YARDSTICK and current.there() and os.path.isdir(SAMPLES), "needs the FuelTech-code harness and the sample tunes")
class PlanAgainstFuelTechTest(unittest.TestCase):
    """The strict test of a sending: for every job, the plan fttune's own code makes is identical, member for member and
    byte for byte, to the plan of what FT Manager's own Device.WriteAdjust sent to a stand-in for the same ECU. For an
    ECU of map format 182 or above, to what FT Manager's sending there writes of the same: WriteAdjust's bytes with
    the security settings' test block zeros (as_sent_from_182), and nothing else allowed to differ."""

    def test_every_plan_is_ft_managers_byte_for_byte(self):
        import concurrent.futures
        import shutil
        folder = tempfile.mkdtemp(prefix="fttune-plans-")
        self.addCleanup(shutil.rmtree, folder, True)
        jobs = _jobs(folder)

        def one(job):
            path, compat, product, variation = job
            answer = status(compat, product, variation)
            try:
                ours = sending.plan_for(path, 1, answer, 0)
            except sending.SendError as exc:
                return job, "refused", str(exc)
            try:
                theirs = YARDSTICK.ft_managers_plan(path, 1, answer, 0)
            except sending.SendError as exc:
                return job, "only ours", str(exc)
            theirs = as_sent_from_182(theirs)
            if members(ours) == members(theirs):
                return job, "identical", None
            a, b = members(ours), members(theirs)
            told = [name for name, x, y in zip(("slot", "active", "start", "end", "tune_format", "unit_format"), a, b) if x != y]
            told += ["write %d: %s / %s" % (n, w[0], v[0]) for n, (w, v) in enumerate(zip(a[6], b[6])) if w != v][:5]
            if len(a[6]) != len(b[6]):
                told.append("%d writes / %d" % (len(a[6]), len(b[6])))
            return job, "different", "; ".join(told)

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            found = list(pool.map(one, jobs))
        tally = {}
        for _, kind, _ in found:
            tally[kind] = tally.get(kind, 0) + 1
        print("\nplans compared with FT Manager's own: %s" % tally)
        for job, kind, told in found:
            if kind != "identical":
                print("  %s %s: %s" % (job[1:] + (os.path.basename(job[0]),), kind, (told or "")[:200]))
        self.assertEqual([(job[1:], told) for job, kind, told in found if kind in ("different", "only ours")], [])
        self.assertGreater(tally.get("identical", 0), len(jobs) // 2)


@unittest.skipUnless(YARDSTICK and current.there(), "needs the FuelTech-code harness and the sample maps")
class SingleParameterWritesAreFtManagersTest(unittest.TestCase):
    """The two requests a change to the tune an ECU runs is made of, against what FuelTech's own code sends for them."""

    def sent_by_ft_manager(self, operation, parameter, data, slot):
        class TakesEveryWrite(YARDSTICK.StandIn):
            """The stand-in, which also acknowledges a write to working memory alone."""

            def _answer(self, request):
                return bytes([6]) if request.command == 513 else super()._answer(request)

        device = TakesEveryWrite(demo.DemoUnit(current.tune())._status())
        answer = YARDSTICK.run_fueltech([{"op": operation, "slot": slot, "parameter": parameter, "data": data.hex()}], device)[0]
        self.assertTrue(answer.get("result"), answer)
        return [YARDSTICK._raw(request) for request in device.packets if request.command in (513, 514)]

    def test_write_to_working_memory_is_byte_for_byte_ft_managers(self):
        data = bytes(range(60))
        for slot in (0, 2):
            self.assertEqual(self.sent_by_ft_manager("write_ram", 42, data, slot), [unit.ram_write_request(42, data, slot)])

    def test_write_of_one_parameter_to_flash_is_byte_for_byte_ft_managers(self):
        data = bytes(range(60))
        self.assertEqual(self.sent_by_ft_manager("write_ram_and_flash", 46, data, 0), [unit.write_request(46, data, 0)])


def as_file(tune):
    """A tune as the bytes of a tune file (not compressed: edit.saved would take longer than the rest)."""
    return b'<?xml version="1.0"?>\n' + ET.tostring(tune._root)


def as_today(before, after):
    """A setting change worked out as it was before tunes were handed over as they are: both written out as tune
    files, read in again and loaded by on_load through the file's text, never element by element."""
    with mock.patch.object(tidy, "_by_element", lambda root: None):
        try:
            return sending.setting_bytes(as_file(before), as_file(after))
        except sending.SendError as exc:
            return ("refused", str(exc))


def other_value(rng, tune, path):
    """A value to give a setting: on and off swapped, numbers near and far (some too large to fit), named choices of
    the format and one it does not have."""
    before = tune.setting(path)
    if before in ("true", "false"):
        return "false" if before == "true" else "true"
    if edit._is_number(before):
        number = float(before)
        return rng.choice([str(int(number) + 1), str(int(number) - 1), "%g" % (number * 2 + 0.5), "0", "99999999",
                           "-1", "%g" % (number / 3)])
    choices = [c for c in (layout.choices(tune.compat, path) or []) if c != before]
    return rng.choice(choices + ["NotAChoiceOfIt"]) if choices else "NotAChoiceOfIt"


@unittest.skipUnless(current.there(), "FT Manager's sample tune or the layout of map format 182 is not here")
class SameResultsTest(unittest.TestCase):
    """A setting change worked out from the tunes held (MapFiles, marked as loaded or not) gives what it gave through
    tune files and on_load: the same bytes, or the same refusal. (When this was written the comparison was made for
    200 changes on each of three tunes, and on the owner's own; the old way takes over a second a change, so the
    test keeps a sample.)"""

    COUNT = 30

    @classmethod
    def setUpClass(cls):
        import random
        cls.file = current.tune()
        cls.loaded = tidy.on_load(cls.file)
        device = demo.DemoUnit(cls.file, active_slot=0)
        device.load(sending.buffers_of([cls.file])[0])
        link = Link(device, poll_ms=2).start()
        try:
            cls.read = sending.read_settings(unit.Unit(link), device._status(), 0)
        finally:
            link.close()
        settings = sorted(p for p in layout._load(current.FORMAT).settings if cls.file.setting(p) is not None
                          and "AdjustVersion" not in p)
        rng = random.Random(182)
        cls.changes = [(path, other_value(rng, cls.file, path)) for path in rng.sample(settings, cls.COUNT)]

    def compare(self, base, changes):
        refused = 0
        for path, value in changes:
            draft = edit.Draft(base)
            draft.set_setting(path, value, named=True)
            try:
                ours = sending.setting_bytes(base, draft.tune)
            except sending.SendError as exc:
                ours = ("refused", str(exc))
                refused += 1
            self.assertEqual(ours, as_today(base, draft.tune), (path, value))
        return refused

    def test_marked_tune_and_its_drafts_give_what_their_files_give(self):
        self.assertTrue(self.loaded.as_loaded)
        refused = self.compare(self.loaded, self.changes)
        self.assertTrue(0 < refused < self.COUNT, refused)          # both kinds of outcome were compared

    def test_tune_file_and_tune_read_from_an_ecu_give_what_their_files_give(self):
        self.assertFalse(self.file.as_loaded)
        self.compare(self.file, self.changes[:6])
        self.compare(self.read, self.changes[6:12])

    def test_ecus_tune_is_marked_only_where_on_load_would_leave_it_as_it_is(self):
        self.assertEqual(self.read.as_loaded, tidy.leaves_as_is(mapfile.MapFile("x", data=as_file(self.read))))
        if not self.read.as_loaded:     # the fresh tune's values it holds where the ECU keeps nothing have old names
            again = tidy.on_load(self.read)
            self.assertNotEqual(as_file(again), as_file(self.read))

    def test_draft_given_a_name_the_loader_replaces_is_loaded_again(self):
        draft = edit.Draft(self.loaded)
        self.assertTrue(draft.tune.as_loaded)
        path = next(place for place, _ in draft.tune.every_setting() if place.endswith("/SecurityItem"))
        draft.set_setting(path, "SEC_ITEM_NENHUM", named=True)
        self.assertTrue(draft.tune.as_loaded)
        draft.set_setting(path, "SEC_ITEM_SENSOR_CAMS", named=True)
        self.assertFalse(draft.tune.as_loaded)
        self.assertEqual(sending.loaded(draft.tune)._root.find(path).text, "SEC_ITEM_NENHUM")

    def test_check_gives_what_it_gave_through_files(self):
        import random
        rng = random.Random(7)
        for path, value in rng.sample(self.changes, 6):
            draft = edit.Draft(self.loaded)
            draft.set_setting(path, value, named=True)
            today = edit.Draft(mapfile.MapFile("tune", data=as_file(self.loaded)))
            today.tune = mapfile.MapFile("tune", data=as_file(draft.tune))
            with mock.patch.object(tidy, "_by_element", lambda root: None):
                expected = edit.check(today)
            self.assertEqual(edit.check(draft), expected, (path, value))


class NoFuelTechCodeTest(unittest.TestCase):
    """fttune does its work with its own code: nothing in the package runs FuelTech's, or reads FT Manager's program."""

    # what reaching FuelTech's code would take: the harness's module, dotnet, the harness itself, the unpacked program
    WORDS = ("fueltech.py", "import fueltech", "yardstick", "Oracle", "fake_device_server", "which(\"dotnet\"",
             "\"dotnet\"", "subprocess", "decompiled", "spec_from_file_location", ".dll")
    # the installed app's own modules start the system's programs (an update's installer, pkexec, osascript, zenity,
    # the launch agent's open): never FuelTech's, which every other word keeps out of them as well
    SYSTEM = ("app.py", "autostart.py", "desktop.py", "updates.py")

    def test_the_package_does_not_reach_fuel_techs_code(self):
        package = os.path.join(TUNER, "fttune")
        found = []
        for name in sorted(os.listdir(package)):
            if not name.endswith(".py"):
                continue
            with open(os.path.join(package, name), encoding="utf-8") as fh:
                for number, line in enumerate(fh, 1):
                    code = line.split("#")[0]
                    found += ["%s:%d %s" % (name, number, word) for word in self.WORDS if word in code
                              and not (word == "subprocess" and name in self.SYSTEM)]
                    if "installer-payload" in code and name != "cli.py":
                        found.append("%s:%d installer-payload" % (name, number))
        self.assertEqual(found, [])

    def test_only_the_command_line_names_ft_managers_sample_files_and_nothing_of_its_program(self):
        with open(os.path.join(TUNER, "fttune", "cli.py"), encoding="utf-8") as fh:
            lines = [line for line in fh if "installer-payload" in line]
        self.assertTrue(all('"C:", "Fueltech"' in line for line in lines), lines)   # its sample tunes and logs, as data


if __name__ == "__main__":
    unittest.main()
