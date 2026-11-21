"""An ECU's tune while the ECU is away: kept, changed, and held against the ECU's when it is back.

The ECU is the simulated one, reached as a real one is, holding a current tune of map format 182 (tests/current.py)."""
import os
import shutil
import tempfile
import unittest

from fttune import demo, edit, mapfile, offline, sending, tables
from fttune import catalog
from fttune.session import Session

from tests import current
from tests.test_session import wait_for

KP = "Config/IdlePID_KP"
FUEL, SPARK = 42, 46
RAM, FLASH = 513, 514


@unittest.skipUnless(current.there(), "the sample tune or the layout of map format 182 is not here")
class OfflineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.blocks = sending.buffers_of([current.data()])[0]

    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="fttune-test-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.kept_in = os.path.join(self.folder, "offline")
        self.device = demo.DemoUnit(current.tune())
        self.device.load(self.blocks)
        self.device.engine.stopped = True
        self.session = self.started()

    def started(self, opener=None, **options):
        options.setdefault("allow_writes", True)
        session = Session(journal=self.folder, offline=self.kept_in, settings_from_unit=True, check_every_s=0.05,
                          stalled_after_s=0.3, **options)
        self.addCleanup(session.close)
        session.follow(opener or (lambda: self.device), "usb")
        if opener is None:
            self.assertTrue(wait_for(lambda: session.state()["unit_settings"]["known"], 60))
        return session

    def away(self, session=None, cycled=False):
        session = session or self.session
        self.device.silent = True
        self.assertTrue(wait_for(lambda: not session.state()["connected"], 5.0))
        if cycled:
            self.device.restart()                       # the ignition was off: its working memory is gone

    def back(self, session=None):
        session = session or self.session
        self.device.silent = False
        self.assertTrue(wait_for(lambda: session.state()["connected"], 5.0))
        self.assertTrue(wait_for(lambda: session.state()["unit_settings"]["known"], 60))
        # held against the ECU: either a person is asked, or the ECU's own tune is on show again
        self.assertTrue(wait_for(lambda: session.copy is None or session.copy.waiting, 10.0))

    def writes(self):
        return [(c, int.from_bytes(p[:2], "big")) for c, p in self.device.requests if c in (RAM, FLASH)]

    def cell(self, parameter=FUEL, row=0, column=0, session=None):
        return (session or self.session).table(parameter)["cells"][row][column]

    def on_the_ecu(self, parameter=FUEL, row=0, column=0):
        kind = catalog.tables(182)[parameter]
        return tables.decode(kind, self.session.unit.read_parameter(parameter, 0)).cells[row][column]

    def items(self, found, group):
        return next(entry["items"] for entry in found["groups"] if entry["id"] == group)

    # ---- away ---------------------------------------------------------------------------------------------------

    def test_ecu_that_goes_away_leaves_its_tune_on_show_and_it_can_be_changed(self):
        before = self.cell()
        self.away()
        state = self.session.state()
        self.assertEqual((state["copy"]["away"], state["copy"]["waiting"], state["copy"]["changes"]), (True, False, 0))
        self.assertEqual(state["copy"]["unit"]["serial"].replace(".", ""), self.device.serial)
        self.assertEqual((state["edit"]["can"], state["edit"]["live"], state["edit"]["settings"]), (True, False, True))
        self.assertEqual(self.cell(), before)
        self.assertEqual(self.session.edit_cell(FUEL, 0, 0, before + 0.5), before + 0.5)
        self.session.edit_setting(KP, "5")
        state = self.session.state()
        self.assertEqual(state["copy"]["changes"], 2)
        self.assertEqual([(c["kind"], c["before"], c["after"]) for c in state["edit"]["changes"]],
                         [("setting", "3", "5"), ("cell", before, before + 0.5)])
        self.assertEqual(self.cell(), before + 0.5)
        self.assertEqual(self.writes(), [])                             # nothing was asked of the ECU, and nothing could

    def test_changes_made_while_it_is_away_are_taken_back_and_discarded_like_a_files(self):
        before = self.cell()
        self.away()
        self.session.edit_cell(FUEL, 0, 0, before + 0.5)
        self.session.edit_cell(FUEL, 0, 1, 9.0)
        self.assertEqual(self.session.edit_undo()["kind"], "cells")
        self.assertEqual(self.session.state()["copy"]["changes"], 1)
        self.session.edit_revert()
        self.assertEqual((self.session.state()["copy"]["changes"], self.cell()), (0, before))
        self.assertTrue(self.session.state()["copy"]["away"])           # its tune stays on show

    def test_setting_the_ecu_would_not_take_is_refused_while_it_is_away(self):
        self.away()
        with self.assertRaises(ValueError):
            self.session.edit_setting("Config/EngineFlags/WheelSensorEdge", "Sideways")
        with self.assertRaises((ValueError, KeyError)):
            self.session.edit_setting("Name", "another")

    # ---- back ---------------------------------------------------------------------------------------------------

    def test_ecu_that_comes_back_unchanged_shows_its_own_tune_again(self):
        self.away()
        self.back()
        state = self.session.state()
        self.assertIsNone(state["copy"])
        self.assertTrue(state["edit"]["live"])
        self.assertEqual(self.writes(), [])

    def test_what_was_changed_while_it_was_away_is_asked_about_and_written_when_chosen(self):
        before = self.cell()
        self.away()
        self.session.edit_cell(FUEL, 0, 0, before + 0.5)
        self.session.edit_cell(FUEL, 2, 3, 7.0)
        self.session.edit_setting(KP, "5")
        self.back()
        state = self.session.state()
        self.assertEqual((state["copy"]["waiting"], state["copy"]["asked"], state["copy"]["away"]), (True, 1, False))
        self.assertEqual(self.cell(), before + 0.5)                     # the tune kept is what is on show
        self.assertEqual(self.on_the_ecu(), before)                     # and the ECU has none of it yet
        found = self.session.differences()
        self.assertEqual((found["of"], found["places"], found["can"]), ("copy", 3, True))
        mine = self.items(found, "mine")
        self.assertEqual([(item["kind"], item["id"]) for item in mine], [("table", "mine:t42"), ("setting", "mine:s" + KP)])
        self.assertEqual([(c["row"], c["column"], c["yours"], c["ecu"]) for c in mine[0]["cells"]],
                         [(0, 0, before + 0.5, before), (2, 3, 7.0, self.on_the_ecu(FUEL, 2, 3))])
        self.assertEqual((mine[1]["yours"], mine[1]["ecu"]), ("5", "3"))
        self.assertEqual((self.items(found, "lost"), self.items(found, "theirs")), ([], []))
        done = self.session.write_differences([item["id"] for item in mine])
        self.assertEqual((len(done["written"]), done["failed"], done["left"]), (2, [], 0))
        self.assertEqual({c for c, _ in self.writes()}, {RAM})          # its working memory: saving is a step of its own
        self.assertEqual((self.on_the_ecu(), self.on_the_ecu(FUEL, 2, 3)), (before + 0.5, 7.0))
        state = self.session.state()
        self.assertIsNone(state["copy"])
        self.assertTrue(state["edit"]["live"])
        self.assertEqual(len(state["edit"]["changes"]), 3)              # changes like any other: to save, or to put back
        self.assertEqual(self.session.unit_tune.setting(KP), "5")
        self.session.edit_revert()
        self.assertEqual(self.on_the_ecu(), before)

    def test_what_is_not_chosen_is_given_up(self):
        before = self.cell()
        self.away()
        self.session.edit_cell(FUEL, 0, 0, before + 0.5)
        self.session.edit_cell(SPARK, 1, 1, 20.0)
        self.back()
        done = self.session.write_differences(["mine:t%d" % SPARK])
        self.assertEqual(done["failed"], [])
        self.assertIsNone(self.session.state()["copy"])
        self.assertEqual((self.on_the_ecu(), self.on_the_ecu(SPARK, 1, 1)), (before, 20.0))

    def test_ecus_tune_can_be_taken_in_place_of_what_was_changed(self):
        before = self.cell()
        self.away()
        self.session.edit_cell(FUEL, 0, 0, before + 0.5)
        with self.assertRaises(ValueError):
            self.session.drop_copy()                                    # while it is away there is nothing else to show
        self.back()
        self.session.drop_copy()
        self.assertIsNone(self.session.state()["copy"])
        self.assertEqual((self.cell(), self.writes()), (before, []))

    def test_what_the_ecu_lost_with_its_working_memory_is_offered_again(self):
        before = self.cell()
        self.session.edit_cell(FUEL, 0, 0, before + 0.5)                # in its working memory, and not saved
        self.away(cycled=True)
        self.assertEqual(self.cell(), before + 0.5)                     # as it was last known
        self.back()
        self.assertEqual(self.on_the_ecu(), before)
        found = self.session.differences()
        lost = self.items(found, "lost")
        self.assertEqual([(item["id"], len(item["cells"])) for item in lost], [("lost:t42", 1)])
        self.assertEqual(self.items(found, "mine"), [])
        self.session.write_differences(["lost:t42"])
        self.assertEqual(self.on_the_ecu(), before + 0.5)
        self.assertIsNone(self.session.state()["copy"])

    def test_unsaved_change_the_ecu_still_holds_is_nothing_to_ask_about(self):
        before = self.cell()
        self.session.edit_cell(FUEL, 0, 0, before + 0.5)
        self.away()                                                     # the cable only: the ignition stayed on
        self.back()
        self.assertIsNone(self.session.state()["copy"])
        self.assertEqual(self.on_the_ecu(), before + 0.5)

    def test_what_was_changed_on_the_ecu_meanwhile_is_told_apart_and_left_alone_unless_chosen(self):
        before, kind = self.cell(), catalog.tables(182)[SPARK]
        self.away()
        self.session.edit_cell(FUEL, 0, 0, before + 0.5)
        held = self.device.memory[(0, SPARK)]                           # as changed on the ECU's own screen
        self.device.memory[(0, SPARK)] = tables.patch(kind, held, {(1, 1): 21.0})[0]
        self.back()
        found = self.session.differences()
        self.assertEqual([item["id"] for item in self.items(found, "mine")], ["mine:t42"])
        theirs = self.items(found, "theirs")
        self.assertEqual([(item["id"], item["cells"][0]["ecu"]) for item in theirs], [("theirs:t46", 21.0)])
        self.session.write_differences(["mine:t42"])
        self.assertEqual((self.on_the_ecu(), self.on_the_ecu(SPARK, 1, 1)), (before + 0.5, 21.0))
        self.assertEqual(self.cell(SPARK, 1, 1), 21.0)                  # the ECU's own tune is on show, with its change

    def test_change_on_the_ecu_alone_asks_nothing(self):
        kind = catalog.tables(182)[SPARK]
        self.away()
        self.device.memory[(0, SPARK)] = tables.patch(kind, self.device.memory[(0, SPARK)], {(1, 1): 21.0})[0]
        self.back()
        self.assertIsNone(self.session.state()["copy"])
        self.assertEqual(self.cell(SPARK, 1, 1), 21.0)

    def test_write_that_fails_leaves_the_rest_waiting(self):
        before = self.cell()
        self.away()
        self.session.edit_cell(FUEL, 0, 0, before + 0.5)
        self.session.edit_cell(SPARK, 1, 1, 20.0)
        self.back()
        self.device.refuse[FUEL] = 5
        done = self.session.write_differences(["mine:t42", "mine:t46"])
        self.assertEqual(([entry["what"] for entry in done["failed"]], done["left"]), ([catalog.tables(182)[FUEL].title], 1))
        self.assertEqual(self.on_the_ecu(SPARK, 1, 1), 20.0)
        self.assertTrue(wait_for(lambda: self.session.copy is not None and self.session.copy.met, 5.0))
        found = self.session.differences()
        self.assertEqual([item["id"] for item in self.items(found, "mine")], ["mine:t42"])
        del self.device.refuse[FUEL]
        self.assertEqual(self.session.write_differences(["mine:t42"])["failed"], [])
        self.assertEqual(self.on_the_ecu(), before + 0.5)

    def test_real_ecu_that_is_locked_is_shown_the_differences_and_written_nothing(self):
        self.session.close()
        session = self.started(allow_writes=False)
        before = self.cell(session=session)
        self.away(session)
        session.edit_cell(FUEL, 0, 0, before + 0.5)
        self.back(session)
        found = session.differences()
        self.assertEqual((found["can"], found["places"]), (False, 1))
        self.assertIn("--allow-writes", found["why"])
        with self.assertRaises(ValueError):
            session.write_differences(["mine:t42"])
        self.assertEqual(self.writes(), [])

    # ---- kept on disk ---------------------------------------------------------------------------------------------

    def test_changes_outlast_fttune_and_wait_for_the_ecu(self):
        before = self.cell()
        self.away()
        self.session.edit_cell(FUEL, 0, 0, before + 0.5)
        self.session.edit_setting(KP, "5")
        self.session.close()

        def nobody():
            raise IOError("no ECU on the cable")

        offline_session = self.started(nobody)                          # fttune started with no ECU
        state = offline_session.state()
        self.assertEqual((state["source"], state["connected"], state["copy"]["away"], state["copy"]["changes"]),
                         ("usb", False, True, 2))
        self.assertEqual(self.cell(session=offline_session), before + 0.5)
        offline_session.edit_cell(FUEL, 0, 1, 9.0)
        offline_session.close()

        self.device.silent = False
        with_the_ecu = self.started()                                   # and then with it
        self.back(with_the_ecu)
        self.assertTrue(with_the_ecu.state()["copy"]["waiting"])
        mine = self.items(with_the_ecu.differences(), "mine")
        self.assertEqual([(item["kind"], len(item.get("cells", [1]))) for item in mine], [("table", 2), ("setting", 1)])

    def test_tune_of_the_ecu_seen_last_is_on_show_when_fttune_starts_without_it(self):
        before = self.cell()
        self.session.close()                                            # closed while connected, nothing changed

        def nobody():
            raise IOError("no ECU on the cable")

        session = self.started(nobody)
        state = session.state()
        self.assertEqual((state["copy"]["away"], state["copy"]["changes"], state["map"]["map_format"]), (True, 0, 182))
        self.assertEqual(self.cell(session=session), before)
        self.assertEqual(len(state["tables"]), len(catalog.tables(182)))

    def test_copy_of_another_map_slot_is_set_aside_and_stays_kept(self):
        before = self.cell()
        self.away()
        self.session.edit_cell(FUEL, 0, 0, before + 0.5)
        self.device.active_slot = 1                                     # another map was selected on its screen
        self.device.silent = False
        self.assertTrue(wait_for(lambda: self.session.state()["connected"] and self.session.copy is None, 10.0))
        self.assertIsNotNone(offline.kept(self.kept_in, self.session._unit_name(), 0))

    # ---- a tune file ---------------------------------------------------------------------------------------------

    def test_any_tune_on_show_is_saved_as_a_tune_file(self):
        before = self.cell()
        self.session.edit_cell(FUEL, 0, 0, before + 0.5)
        name, data = self.session.edit_save()                           # the ECU's own, with what was changed in it
        self.assertTrue(name.endswith(".ftm"), name)
        saved = mapfile.MapFile(name, data=data)
        self.assertEqual((saved.table(FUEL).cells[0][0], saved.compat, saved.setting(KP)), (before + 0.5, 182, "3"))
        self.away()
        self.session.edit_cell(FUEL, 0, 1, 9.0)
        name, data = self.session.edit_save()                           # as it was last known, with what was changed since
        saved = mapfile.MapFile(name, data=data)
        self.assertEqual((saved.table(FUEL).cells[0][0], saved.table(FUEL).cells[0][1]), (before + 0.5, 9.0))
        self.session.open_tune("mine.ftm", data)
        self.assertEqual(self.session.edit_save()[0], "mine.ftm")       # a tune file, changed or not
        self.session.edit_cell(FUEL, 0, 2, 8.0)
        self.assertIn("mine", self.session.edit_save()[0])

    def test_opening_a_tune_file_does_not_end_the_wait_for_an_ecu(self):
        self.session.close()
        there = []

        def later():
            if not there:
                raise IOError("no ECU on the cable")
            return self.device

        session = self.started(later)
        session.open_tune("mine.ftm", current.data())
        state = session.state()
        self.assertEqual((state["source"], state["viewing"]), ("usb", {"file": "mine.ftm"}))
        there.append(True)
        self.assertTrue(wait_for(lambda: session.state()["connected"], 5.0))
        self.assertEqual(session.state()["viewing"], {"file": "mine.ftm"})

    def test_tune_file_is_held_against_the_ecu_and_its_differences_written(self):
        before = self.cell()
        draft = edit.Draft(mapfile.MapFile("mine.ftm", data=self.session.edit_save()[1]))
        draft.set_cell(FUEL, 0, 0, before + 0.5)
        draft.set_setting(KP, "5")
        self.session.open_tune("mine.ftm", draft.save())
        self.assertTrue(self.session.state()["differences"]["can"])
        found = self.session.differences()
        self.assertEqual((found["of"], found["file"], found["places"]), ("file", "mine.ftm", 2))
        differs = self.items(found, "differs")
        self.assertEqual([item["id"] for item in differs], ["differs:t42", "differs:s" + KP])
        done = self.session.write_differences([item["id"] for item in differs])
        self.assertEqual(done["failed"], [])
        self.assertEqual((self.on_the_ecu(), self.session.unit_tune.setting(KP)), (before + 0.5, "5"))
        self.assertEqual(self.session.state()["viewing"], {"file": "mine.ftm"})      # the file stays open
        self.assertEqual(self.session.differences()["places"], 0)

    def test_tune_of_another_map_format_is_not_compared_difference_by_difference(self):
        self.session.open_tune("other.ftm", current.data(189))
        with self.assertRaises(ValueError) as caught:
            self.session.differences()
        self.assertIn("189", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
