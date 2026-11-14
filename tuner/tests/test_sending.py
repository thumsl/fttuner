"""Sending a tune to a unit: what FT Manager's own code would send, and carrying that out with a check.

The unit is always the simulated one. What a real unit answers to a write is not known (see fttune/demo.py).
"""
import os
import sys
import unittest

from fttune import demo, mapfile, sending, tables, unit
from fttune.link import Link
from ftflash import packet

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import fueltech                                                      # noqa: E402

SAMPLE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                      "installer-payload", "C:", "Fueltech", "_SAMPLE START MAPS", "Import Drag Race",
                      "FT550 VQ35DE 60-2 VVT.ftm")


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
    """Reading what a sending would touch, and nothing else. The unit is the simulated one."""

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
            """A unit that hands every parameter back the way it does for a map a tuner has locked."""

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


@unittest.skipUnless(fueltech.available() and os.path.exists(SAMPLE), "needs the FuelTech-code harness and the sample maps")
class PlanFromFuelTechsCodeTest(unittest.TestCase):
    """The plan is what FT Manager's own Device.WriteAdjust sends, recorded from a stand-in device."""

    @classmethod
    def setUpClass(cls):
        cls.tune = mapfile.MapFile(SAMPLE)
        cls.status = demo.DemoUnit(cls.tune)._status()
        cls.plan = sending.plan_for(SAMPLE, 1, cls.status, active_slot=0)

    def test_write_is_opened_for_the_slot_then_parameters_follow_then_it_is_closed(self):
        self.assertEqual(self.plan.start, unit.start_write_request(1))
        self.assertEqual(self.plan.end, unit.end_write_request(1))
        self.assertGreater(len(self.plan.writes), 300)

    def test_everything_goes_to_the_chosen_slot_and_its_name_through_the_slot_in_use(self):
        elsewhere = [(w.parameter, w.slot) for w in self.plan.writes if w.slot != 1]
        self.assertEqual(elsewhere, [(unit.SLOT_NAMES[1], 0)])
        named = next(w for w in self.plan.writes if w.parameter == unit.SLOT_NAMES[1])
        self.assertEqual(unit.decode_name(named.data).strip(), self.tune.name)    # the file's own name ends in a space

    def test_requests_this_project_builds_are_byte_for_byte_ft_managers(self):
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
                continue                                # FT Manager's fix-up before a write reshapes a few tables
            for line, their_line in zip(table.cells, theirs.cells):
                for value, their_value in zip(line, their_line):
                    self.assertAlmostEqual(value, their_value, delta=0.5 / table.kind.value_scale + 1e-9, msg=table.kind.key)
            compared += 1
        self.assertGreater(compared, 150)

    def test_unit_of_another_product_is_not_planned_for(self):
        other = bytearray(self.status)
        other[12:14] = (600).to_bytes(2, "big")                        # says it is an FT600
        with self.assertRaises(sending.SendError) as caught:
            sending.plan_for(SAMPLE, 1, bytes(other), active_slot=0)
        self.assertIn("FT600", str(caught.exception))

    def test_whole_tune_carried_out_on_the_simulated_unit_is_confirmed_and_reads_as_the_file(self):
        device = demo.DemoUnit(mapfile.MapFile(SAMPLE), active_slot=0)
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
        self.assertAlmostEqual(fuel.cells[0][0], 2.517)

    def test_ft_managers_own_write_leaves_the_simulated_unit_holding_the_same_bytes(self):
        ours = demo.DemoUnit(mapfile.MapFile(SAMPLE), active_slot=0)
        link = Link(ours, poll_ms=2).start()
        self.addCleanup(link.close)
        sending.carry_out(unit.Unit(link), self.plan, settle_s=0)
        theirs = demo.DemoUnit(mapfile.MapFile(SAMPLE), active_slot=0)
        answer = sending.run_ft_managers_write(SAMPLE, 1, theirs, active_slot=0)
        self.assertTrue(answer["ok"], answer)
        self.assertGreater(len(theirs.memory), 300)
        self.assertEqual(theirs.memory, ours.memory)


@unittest.skipUnless(os.path.exists(SAMPLE) and fueltech.available(), "needs FT Manager's sample maps and the FuelTech-code harness")
class SingleParameterWritesAreFtManagersTest(unittest.TestCase):
    """The two requests a change to the tune a unit runs is made of, against what FuelTech's own code sends for them."""

    class TakesEveryWrite(sending.StandIn):
        """The stand-in, which also acknowledges a write to working memory alone."""

        def _answer(self, request):
            return bytes([6]) if request.command == 513 else super()._answer(request)

    def sent_by_ft_manager(self, operation, parameter, data, slot):
        device = self.TakesEveryWrite(demo.DemoUnit(mapfile.MapFile(SAMPLE))._status())
        answer = sending.run_fueltech([{"op": operation, "slot": slot, "parameter": parameter, "data": data.hex()}], device)[0]
        self.assertTrue(answer.get("result"), answer)
        return [sending._raw(request) for request in device.packets if request.command in (513, 514)]

    def test_write_to_working_memory_is_byte_for_byte_ft_managers(self):
        data = bytes(range(60))
        for slot in (0, 2):
            self.assertEqual(self.sent_by_ft_manager("write_ram", 42, data, slot), [unit.ram_write_request(42, data, slot)])

    def test_write_of_one_parameter_to_flash_is_byte_for_byte_ft_managers(self):
        data = bytes(range(60))
        self.assertEqual(self.sent_by_ft_manager("write_ram_and_flash", 46, data, 0), [unit.write_request(46, data, 0)])


if __name__ == "__main__":
    unittest.main()
