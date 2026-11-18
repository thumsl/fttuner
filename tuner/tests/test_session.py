"""The application state behind the UI and the agent tools, and its HTTP interface."""
import json
import os
import tempfile
import time
import unittest
import urllib.parse
import urllib.request

from fttune import catalog, layout
from fttune.logfile import Shelf
from fttune.server import serve
from fttune.session import Session
from tests import current

SAMPLE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                      "installer-payload", "C:", "Fueltech", "_SAMPLE START MAPS", "Import Drag Race",
                      "FT550 VQ35DE 60-2 VVT.ftm")


LOGS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                    "installer-payload", "C:", "Fueltech", "Samples")
TURBO_LOG = "660ft - Street LS E85 single turbo 5.037s.ftml"


def wait_for(condition, seconds=3.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = condition()
        if value:
            return value
        time.sleep(0.02)
    return condition()


@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample maps are not here")
class DemoSessionTest(unittest.TestCase):
    def setUp(self):
        self.session = Session()
        self.addCleanup(self.session.close)
        self.session.open_demo(SAMPLE)

    def test_state_says_what_is_connected(self):
        state = self.session.state()
        self.assertEqual(state["source"], "demo")
        self.assertTrue(state["connected"])
        # the sample (map format 172) as FT Manager would send it to an ECU of format 182 (demo.tune_for)
        self.assertEqual((state["unit"]["product"], state["unit"]["firmware"], state["unit"]["map_format"]),
                         ("FT550", "4.91", self.session.compat))
        self.assertEqual(self.session.compat, 172 if not layout.known(182) else 182)

    def test_every_table_of_the_units_map_format_is_listed_with_the_main_ones_first(self):
        listed = self.session.state()["tables"]
        self.assertEqual(len(listed), len(catalog.tables(self.session.compat)))
        self.assertEqual([t["parameter"] for t in listed[:6]], [42, 43, 44, 45, 46, 47])
        self.assertEqual(listed[0]["title"], "Main fuel table A (by MAP)")

    def test_table_is_read_from_the_unit_when_asked_for(self):
        table = self.session.table(42)
        self.assertEqual((len(table["rows"]), len(table["columns"])), (24, 11))
        self.assertAlmostEqual(table["cells"][0][0], 2.517)
        self.assertEqual((table["row_channel"], table["column_channel"], table["value_unit"]), (24, 1, "ms"))

    def test_table_is_read_only_once(self):
        self.session.table(42)
        asked = len(self.session.demo.requests)
        self.session.table(42)
        self.assertEqual(len(self.session.demo.requests), asked)

    def test_table_can_be_read_again_on_request(self):
        self.session.table(42)
        asked = len(self.session.demo.requests)
        self.session.table(42, fresh=True)
        self.assertEqual(len(self.session.demo.requests), asked + 1)

    def test_table_says_which_slot_it_came_from_and_when(self):
        before = time.time()
        table = self.session.table(42)
        self.assertEqual(table["slot"], 0)
        self.assertTrue(before <= table["read_at"] <= time.time())

    def test_main_tables_are_marked_as_such_in_the_list(self):
        listed = self.session.state()["tables"]
        self.assertEqual([t["parameter"] for t in listed if t["main"]], [42, 43, 44, 45, 46, 47])

    def test_table_the_unit_does_not_have_is_reported_as_missing(self):
        self.assertIsNone(self.session.table(9999))

    def test_live_frame_carries_scaled_values_for_ft_managers_standard_channels(self):
        frame = wait_for(lambda: self.session.frame() if self.session.frame()["values"] else None)
        values = frame["values"]
        self.assertTrue(set(catalog.STANDARD_BROADCAST) <= set(values))
        self.assertTrue(500 <= values[catalog.RPM] <= 9000)
        self.assertTrue(13.0 <= values[8] <= 15.0)

    def test_live_frame_says_which_map_slot_is_in_use(self):
        frame = wait_for(lambda: self.session.frame() if self.session.frame()["slot"] is not None else None)
        self.assertEqual(frame["slot"], 0)

    def test_more_channels_can_be_added_to_the_ones_always_watched(self):
        self.session.watch([9, 10])
        frame = wait_for(lambda: self.session.frame() if 9 in self.session.frame()["values"] else None)
        self.assertIn(catalog.RPM, frame["values"])
        self.assertIn(10, frame["values"])

    def test_state_names_the_channels_to_keep_in_view_all_the_time(self):
        state = self.session.state()
        watched = {c["id"] for c in state["watching"]}
        self.assertEqual(state["vitals"][:3], [catalog.RPM, catalog.MAP, catalog.TPS])
        self.assertTrue(8 <= len(state["vitals"]) <= 14)
        self.assertTrue(set(state["vitals"]) <= watched, "every one of them must be among the values the ECU sends")

    def test_state_says_which_channels_are_always_sent(self):
        self.session.watch([9])
        state = self.session.state()
        self.assertEqual(state["standard"], sorted(catalog.STANDARD_BROADCAST))
        self.assertNotIn(9, state["standard"])

    def test_channel_list_describes_what_is_being_watched(self):
        watched = {c["id"]: c for c in self.session.state()["watching"]}
        self.assertEqual((watched[24]["label"], watched[24]["unit"]), ("RPM", "rpm"))


OTHER_TUNE = os.path.join(LOGS, "Sample FuelTech.ftm")
TRACTION = "SEC_ITEM_ADJCMP_TRACTIONCTRL"


@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample maps are not here")
class FeaturesOfTheTuneTest(unittest.TestCase):
    def setUp(self):
        self.session = Session()
        self.addCleanup(self.session.close)
        self.session.open_demo(SAMPLE)

    def test_tables_say_which_feature_they_belong_to_and_whether_they_are_in_use(self):
        listed = {t["parameter"]: t for t in self.session.state()["tables"]}
        self.assertEqual((listed[42]["feature"], listed[42]["group"], listed[42]["in_use"]),
                         ("Main fuel injection table", "Injection", True))
        self.assertFalse(listed[44]["in_use"])
        self.assertIn("Main map load is MAP", listed[44]["why"])
        self.assertEqual(listed[42]["bundle"], "SEC_ITEM_MAPINJ_MAIN")

    def test_features_are_listed_with_whether_they_are_switched_on(self):
        state = self.session.state()
        named = {f["name"]: f for f in state["features"]}
        self.assertEqual((named["Active traction control"]["on"], named["Active traction control"]["tables"]), (False, 18))
        self.assertTrue(named["O2 closed loop"]["on"])
        self.assertIsNone(named["Engine temperature compensation"]["on"])
        self.assertTrue(state["features_known"])

    def test_feature_page_gathers_its_settings_and_its_tables(self):
        page = self.session.feature(TRACTION)
        self.assertEqual((page["name"], page["group"], page["on"], len(page["tables"])),
                         ("Active traction control", "Other Functions", False, 18))
        self.assertIn({"setting": "TractionCtrlFlags › Enabled", "value": "false",
                       "path": "Config/TractionCtrlFlags/Enabled",
                       "label": "Active traction control enabled"}, page["settings"])
        self.assertEqual(page["tables"][0]["in_use"], False)
        self.assertTrue(page["help"].startswith("Active Traction Control"))

    def test_search_finds_features_tables_settings_and_live_values_by_a_word(self):
        found = self.session.search("idle")["results"]
        self.assertTrue({"page", "table", "setting", "channel"} <= {result["kind"] for result in found})
        self.assertEqual((found[0]["kind"], found[0]["title"], found[0]["go"]),
                         ("page", "Idle actuator", "#page/nodeConfigIdleActuator"))

    def test_search_looks_inside_ft_managers_help_texts(self):
        # the page it is about is switched off in this tune: found once a person chose to find what is off
        self.assertNotIn("Active traction control", [r["title"] for r in self.session.search("wheel speed difference")["results"]])
        self.session.set_prefs({"show_off": True})
        found = self.session.search("wheel speed difference")["results"]
        self.assertEqual((found[0]["kind"], found[0]["title"], found[0]["off"]), ("page", "Active traction control", True))
        self.assertIn("wheel speed difference", found[0]["detail"])

    def test_search_for_extra_finds_values_ft_manager_does_not_show(self):
        found = self.session.search("extra cpu")["results"]
        self.assertIn(("channel", "CPU temperature"), [(r["kind"], r["title"]) for r in found])
        self.assertTrue(all(r["kind"] == "channel" and "extra" in r["detail"] for r in found))

    def test_search_takes_every_word_into_account_and_nothing_matches_nothing(self):
        self.assertEqual(self.session.search("   ")["results"], [])
        self.assertEqual(self.session.search("traction zzzzzz")["results"], [])

    def test_search_finds_things_by_ft_managers_own_names_for_them(self):
        for asked in ("InjFastDecayPulse", "nodeInjFastDecayPulse", "FastDecay"):
            found = self.session.search(asked)["results"][0]
            self.assertEqual((found["kind"], found["title"], found["go"]),
                             ("page", "Acceleration fuel enrichment and decay", "#page/nodeInjFastDecayPulse"), asked)
            self.assertIn("nodeInjFastDecayPulse", found["detail"])     # what it was found by, where its name does not say
        found = self.session.search("Config/FastInjDeltaMaxTps_0")["results"]
        self.assertEqual([(r["kind"], r["title"]) for r in found], [("setting", "TPS/MAP variation for max fuel pump shot")])
        self.assertEqual(self.session.search("TPSIndex")["results"][0]["go"], "#live/0")

    def test_search_takes_a_slip_of_the_keyboard_for_the_word_meant(self):
        self.assertEqual(self.session.search("acceleraton enrichment")["results"][0]["title"], "Acceleration fuel enrichment and decay")

    def test_search_tells_the_best_few_of_each_kind_and_counts_the_rest(self):
        found = self.session.search("ignition")
        self.assertEqual(len(found["results"]), 12)
        self.assertEqual((found["results"][0]["kind"], found["results"][0]["title"]), ("page", "Ignition"))
        self.assertTrue({"page", "setting", "channel"} <= {r["kind"] for r in found["results"]})
        self.assertGreater(found["more"], 20)
        everything = self.session.search("ignition", limit=200)      # "Show all": what was shown stays, the rest follow
        self.assertEqual(len(everything["results"]), len(found["results"]) + found["more"])
        self.assertEqual(everything["results"][:12], found["results"])
        scores = [r["score"] for r in everything["results"][12:]]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_search_counts_what_it_left_out_for_being_off(self):
        found = self.session.search("traction control")       # switched off in this tune
        self.assertFalse([r for r in found["results"] if r["kind"] in ("page", "table")])
        self.assertGreater(found["off"], 10)
        self.session.set_prefs({"show_off": True})
        found = self.session.search("traction control")
        self.assertEqual(found["off"], 0)
        self.assertIn(("page", "Active traction control"), [(r["kind"], r["title"]) for r in found["results"]])

    def test_feature_the_tune_does_not_have_has_no_page(self):
        self.assertIsNone(self.session.feature("SEC_ITEM_NO_SUCH_THING"))


@unittest.skipUnless(os.path.exists(OTHER_TUNE), "FT Manager's sample maps are not here")
class OpenedTuneTest(unittest.TestCase):
    """A tune file picked on the page."""

    def setUp(self):
        self.session = Session()
        self.addCleanup(self.session.close)
        with open(OTHER_TUNE, "rb") as fh:
            self.data = fh.read()
        from fttune import mapfile
        self.other = mapfile.MapFile(OTHER_TUNE)

    def test_without_a_unit_the_tune_is_simply_what_is_open(self):
        self.session.open_tune("Sample FuelTech.ftm", self.data)
        state = self.session.state()
        self.assertEqual((state["source"], state["connected"], state["map"]["name"], state["viewing"]),
                         ("file", False, self.other.name, None))
        self.assertEqual(self.session.table(42)["cells"], self.other.table(42).cells)

    def test_with_a_unit_connected_the_file_is_browsed_in_its_place_and_live_values_go_on(self):
        self.session.open_demo(SAMPLE)
        units = self.session.table(42)["cells"]
        self.session.open_tune("Sample FuelTech.ftm", self.data)
        state = self.session.state()
        self.assertEqual((state["source"], state["connected"]), ("demo", True))
        self.assertEqual(state["viewing"], {"file": "Sample FuelTech.ftm"})
        self.assertEqual(state["map"]["name"], self.other.name)
        self.assertEqual(self.session.table(42)["cells"], self.other.table(42).cells)
        self.assertNotIn("slot", self.session.table(42))
        self.assertTrue(wait_for(lambda: self.session.frame()["values"]))
        self.session.close_tune()
        self.assertIsNone(self.session.state()["viewing"])
        self.assertEqual(self.session.table(42)["cells"], units)

    def test_file_that_is_not_a_tune_is_refused_and_nothing_changes(self):
        self.session.open_demo(SAMPLE)
        with self.assertRaises(ValueError):
            self.session.open_tune("notes.ftm", b"not a tune")
        self.assertIsNone(self.session.state()["viewing"])


def _harness_there():
    """Whether fttune's own code can send the tune the sending tests send (tests/current.py)."""
    return current.there()


@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample maps are not here")
class SendingATuneTest(unittest.TestCase):
    """Sending the tune file that is open to a spare map slot of the ECU. The ECU is always the simulated one."""

    def setUp(self):
        import shutil
        import tempfile
        self.folder = tempfile.mkdtemp(prefix="fttune-test-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.session = Session(backups=self.folder)
        self.addCleanup(self.session.close)

    def beside_the_simulated_unit(self, session=None):
        session = session or self.session
        session.open_demo(current.path())
        session.open_tune("copy.ftm", current.data())
        wait_for(lambda: session.frame()["slot"] is not None)          # it says which slot is in use four times a second

    def as_a_real_unit(self, **options):
        """The simulated ECU, but reached the way a real one is: nothing tells the session that it is not real."""
        from fttune import demo, mapfile
        device = demo.DemoUnit(current.tune())
        session = Session(backups=self.folder, **options)
        self.addCleanup(session.close)
        session.follow(lambda: device, "usb")
        session.open_tune("copy.ftm", current.data())
        wait_for(lambda: session.frame()["age"] is not None and session.frame()["slot"] is not None)
        return session, device

    def wait(self, session=None):
        session = session or self.session
        deadline = time.monotonic() + 180.0
        while session.sending["stage"] not in ("done", "failed") and time.monotonic() < deadline:
            time.sleep(0.05)
        return session.state()["sending"]

    def test_without_a_unit_nothing_can_be_sent_and_it_says_why(self):
        self.session.open_file(SAMPLE)
        send = self.session.state()["send"]
        self.assertFalse(send["can"])
        self.assertIn("No ECU", send["why"])

    def test_tune_the_unit_holds_itself_is_not_something_to_send(self):
        self.session.open_demo(SAMPLE)
        send = self.session.state()["send"]
        self.assertFalse(send["can"])
        self.assertIn("tune file", send["why"])

    def test_slots_of_the_unit_are_listed_with_their_names_and_which_one_is_in_use(self):
        self.beside_the_simulated_unit()
        slots = self.session.unit_slots()
        self.assertEqual([(s["slot"], s["in_use"]) for s in slots], [(0, True), (1, False), (2, False)])
        self.assertEqual((slots[0]["name"], slots[1]["name"]), ("VQ35DE 60-2", ""))

    @unittest.skipUnless(current.there(), "needs the layout of map format 182")
    def test_slot_in_use_is_refused_and_nothing_is_sent(self):
        self.beside_the_simulated_unit()
        with self.assertRaises(ValueError) as caught:
            self.session.send_tune(0)
        self.assertIn("in use", str(caught.exception))
        self.assertEqual([c for c, _ in self.session.demo.requests if c in (520, 514)], [])

    def test_slot_the_unit_does_not_have_is_refused(self):
        self.beside_the_simulated_unit()
        with self.assertRaises(ValueError):
            self.session.send_tune(3)

    @unittest.skipUnless(current.there(), "needs the layout of map format 182")
    def test_real_unit_is_locked_unless_fttune_was_started_to_allow_writing(self):
        session, device = self.as_a_real_unit()
        send = session.state()["send"]
        self.assertFalse(send["can"])
        self.assertIn("--allow-writes", send["why"])
        with self.assertRaises(ValueError):
            session.send_tune(1)
        with self.assertRaises(ValueError):
            session.activate_slot(1)
        self.assertEqual([c for c, _ in device.requests if c in (520, 514)], [])

    @unittest.skipUnless(current.there(), "needs the layout of map format 182")
    def test_real_unit_with_its_engine_running_is_refused_even_when_writing_is_allowed(self):
        session, device = self.as_a_real_unit(allow_writes=True)
        with self.assertRaises(ValueError) as caught:
            session.send_tune(1)
        self.assertIn("engine", str(caught.exception))
        self.assertEqual([c for c, _ in device.requests if c in (520, 514)], [])

    @unittest.skipUnless(current.there(), "needs the layout of map format 182")
    def test_tune_is_sent_to_the_spare_slot_checked_and_what_the_slot_held_is_kept_in_a_file(self):
        self.beside_the_simulated_unit()
        started = self.session.send_tune(1)
        self.assertEqual((started["slot"], started["stage"]), (1, "preparing"))
        sent = self.wait()
        self.assertEqual((sent["stage"], sent["problem"]), ("done", None))
        result = sent["result"]
        self.assertTrue(result["complete"] and result["verified"])
        self.assertGreater(result["written"], 300)
        self.assertEqual((result["unknown"], result["differing"], result["unread"]), ([], [], []))
        with open(result["kept_in"]) as fh:
            kept = json.load(fh)
        self.assertEqual((kept["slot"], kept["parameters"]["2000"] if "2000" in kept["parameters"] else None), (2, None))
        self.assertGreater(len(kept["parameters"]), 300)
        self.assertEqual(self.session.demo.active_slot, 0)              # the map in use is as it was
        self.assertEqual(self.session.unit_slots()[1]["name"].strip(), "VQ35DE 60-2")

    @unittest.skipUnless(current.there(), "needs the layout of map format 182")
    def test_tune_sent_again_writes_only_what_the_slot_does_not_hold_and_the_rehearsal_says_so_first(self):
        self.beside_the_simulated_unit()                                # an ECU of map format 182: sent to by hashes
        self.assertTrue(self.session.state()["send"]["by_hash"])
        self.session.send_tune(1)
        first = self.wait()["result"]
        self.assertEqual((first["by_hash"], first["to_write"], first["held"]), (True, first["total"], []))
        self.session.rehearse_send(1)
        rehearsed = self.wait()["result"]
        self.assertEqual((rehearsed["by_hash"], rehearsed["would_write"], rehearsed["unhashed"]), (True, 3, None))
        self.assertEqual(len(rehearsed["held"]), rehearsed["total"] - 3)
        self.session.send_tune(1)
        again = self.wait()["result"]
        self.assertTrue(again["verified"])
        # the log channels' settings in their two pieces, and the name: the simulated ECU keeps no block longer
        self.assertEqual((again["written"], again["to_write"], len(again["held"]), again["blank"]),
                         (3, 3, again["total"] - 3, []))

    @unittest.skipUnless(current.there(), "needs the layout of map format 182")
    def test_file_of_what_a_slot_held_is_named_after_the_unit_it_came_from(self):
        self.beside_the_simulated_unit()
        self.session.send_tune(1)
        kept_in = self.wait()["result"]["kept_in"]
        self.assertTrue(os.path.basename(kept_in).startswith("550DEMO00000SIM00-slot-2-before-"), kept_in)
        self.assertEqual(os.path.dirname(kept_in), self.folder)

    @unittest.skipUnless(current.there(), "needs the layout of map format 182")
    def test_changes_made_to_the_file_are_what_is_sent(self):
        self.beside_the_simulated_unit()
        self.session.edit_cell(42, 0, 0, 3.0)
        self.session.send_tune(2)
        self.assertTrue(self.wait()["result"]["verified"])
        kind = next(k for k in catalog.tables(182).values() if k.parameter == 42)
        self.assertEqual(self.session.unit.read_table(kind, slot=2).cells[0][0], 3.0)
        self.assertAlmostEqual(self.session.unit.read_table(kind, slot=0).cells[0][0], 2.517)

    @unittest.skipUnless(current.there(), "needs the layout of map format 182")
    def test_unit_is_switched_to_the_new_tune_only_when_asked_and_only_after_a_checked_send(self):
        self.beside_the_simulated_unit()
        with self.assertRaises(ValueError):
            self.session.activate_slot(1)                               # nothing was sent there
        self.session.send_tune(1)
        self.assertTrue(self.wait()["result"]["verified"])
        self.assertEqual(self.session.demo.active_slot, 0)
        with self.assertRaises(ValueError):
            self.session.activate_slot(2)                               # not the slot that was sent to
        self.assertEqual(self.session.activate_slot(1), 1)
        self.assertEqual(self.session.demo.active_slot, 1)

    @unittest.skipUnless(current.there(), "needs the layout of map format 182")
    def test_write_that_is_refused_half_way_is_told_and_the_slot_cannot_be_selected(self):
        self.beside_the_simulated_unit()
        self.session.demo.refuse[46] = 5                                # the unit refuses the main ignition table
        self.session.send_tune(1)
        sent = self.wait()
        self.assertEqual(sent["stage"], "failed")
        self.assertIn("do not select it", sent["problem"])
        self.assertFalse(sent["result"]["complete"])
        with self.assertRaises(ValueError):
            self.session.activate_slot(1)
        self.assertEqual(self.session.demo.active_slot, 0)

    # ---- a rehearsal: everything a sending reads, and nothing it writes ----------------------------------

    WRITES = (520, 514, 521)

    @unittest.skipUnless(current.there(), "needs the layout of map format 182")
    def test_sending_can_be_rehearsed_wherever_it_could_be_sent_and_it_says_so(self):
        self.beside_the_simulated_unit()
        send = self.session.state()["send"]
        self.assertEqual((send["can"], send["rehearse"]), (True, True))
        self.session.open_file(current.path())                          # no unit: nothing to rehearse with
        self.assertFalse(self.session.state()["send"]["rehearse"])

    @unittest.skipUnless(current.there(), "needs the layout of map format 182")
    def test_real_unit_that_is_locked_for_writing_can_still_be_rehearsed_with(self):
        session, device = self.as_a_real_unit()
        send = session.state()["send"]
        self.assertEqual((send["can"], send["rehearse"]), (False, True))
        self.assertIn("--allow-writes", send["why"])

    @unittest.skipUnless(current.there(), "needs the layout of map format 182")
    def test_real_unit_with_its_engine_running_is_not_rehearsed_with(self):
        session, device = self.as_a_real_unit()
        with self.assertRaises(ValueError) as caught:
            session.rehearse_send(1)
        self.assertIn("engine", str(caught.exception))
        self.assertIsNone(session.sending)

    @unittest.skipUnless(current.there(), "needs the layout of map format 182")
    def test_slot_in_use_and_slot_the_unit_does_not_have_are_not_rehearsed_for(self):
        self.beside_the_simulated_unit()
        for slot, reason in ((0, "in use"), (3, "no map slot")):
            with self.assertRaises(ValueError) as caught:
                self.session.rehearse_send(slot)
            self.assertIn(reason, str(caught.exception))
        self.assertIsNone(self.session.sending)

    @unittest.skipUnless(current.there(), "needs the layout of map format 182")
    def test_rehearsal_on_a_locked_real_unit_reads_everything_and_writes_nothing(self):
        session, device = self.as_a_real_unit()
        device.engine.stopped = True                                    # ignition on, engine not running
        wait_for(lambda: session.unit.live.snapshot()[0].get(catalog.RPM) == 0)
        started = session.rehearse_send(1)
        self.assertEqual((started["slot"], started["stage"], started["rehearsal"]), (1, "preparing", True))
        done = self.wait(session)
        self.assertEqual((done["stage"], done["problem"]), ("done", None))
        result = done["result"]
        self.assertTrue(result["rehearsal"])
        self.assertGreater(result["total"], 300)
        self.assertEqual((result["read"], result["unread"]), (result["total"], []))
        self.assertEqual((result["lacks"], result["in_both"], result["alike"]), (result["total"] - 1, 0, 0))   # an empty slot
        in_use = result["in_use"]
        self.assertEqual((in_use["slot"], in_use["unread"], in_use["locked"]), (0, [], []))
        self.assertEqual(in_use["same"] + len(in_use["differing"]) + len(in_use["absent"]), in_use["compared"])
        self.assertEqual(in_use["compared"], result["total"] - 1)       # all but the name of the other slot
        self.assertEqual([c for c, _ in device.requests if c in self.WRITES], [])
        self.assertEqual(os.listdir(self.folder), [])                   # nothing was sent, so nothing was kept in a file
        with self.assertRaises(ValueError):
            session.activate_slot(1)                                    # a rehearsal is no reason to select anything

    @unittest.skipUnless(current.there(), "needs the layout of map format 182")
    def test_unit_that_runs_the_very_tune_is_found_to_hold_it_parameter_by_parameter(self):
        self.beside_the_simulated_unit()
        self.session.send_tune(1)
        self.assertTrue(self.wait()["result"]["verified"])
        self.assertEqual(self.session.activate_slot(1), 1)              # the unit now runs what FT Manager's code wrote
        asked = len(self.session.demo.requests)
        self.session.rehearse_send(2)
        result = self.wait()["result"]
        in_use = result["in_use"]
        self.assertEqual((in_use["slot"], in_use["differing"], in_use["absent"], in_use["unread"]), (1, [], [], []))
        self.assertEqual(in_use["same"], in_use["compared"])
        self.assertEqual([c for c, _ in self.session.demo.requests[asked:] if c in self.WRITES], [])

    @unittest.skipUnless(current.there(), "needs the layout of map format 182")
    def test_slot_that_reads_just_like_the_map_in_use_is_told(self):
        self.beside_the_simulated_unit()
        self.session.send_tune(1)
        self.assertTrue(self.wait()["result"]["verified"])              # map 2 now holds what map 1 runs
        self.session.rehearse_send(1)
        result = self.wait()["result"]
        self.assertGreater(result["in_both"], 300)
        self.assertEqual(result["alike"], result["in_both"])

    @unittest.skipUnless(current.there(), "needs the layout of map format 182")
    def test_what_the_map_in_use_holds_differently_is_named(self):
        self.beside_the_simulated_unit()
        self.session.send_tune(1)
        self.assertTrue(self.wait()["result"]["verified"])
        self.session.activate_slot(1)
        self.session.edit_cell(46, 0, 0, 12.5)                          # the file now differs in the main ignition table
        self.session.rehearse_send(2)
        in_use = self.wait()["result"]["in_use"]
        kind = next(k for k in catalog.tables(182).values() if k.parameter == 46)
        self.assertEqual(in_use["differing"], [kind.title])
        self.assertEqual(in_use["same"], in_use["compared"] - 1)


@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample maps are not here")
class EditingTest(unittest.TestCase):
    """Changing the tune file that is being browsed."""

    def setUp(self):
        self.session = Session()
        self.addCleanup(self.session.close)
        self.session.open_file(SAMPLE)

    def test_tune_file_can_be_edited_and_says_so(self):
        self.assertEqual(self.session.state()["edit"], {"can": True, "why": None, "changes": [], "undo": 0,
                                                        "live": False, "settings": True})

    def test_flipping_a_switch_shows_everywhere_at_once(self):
        self.session.edit_setting("Config/TractionCtrlFlags/Enabled", "true")
        state = self.session.state()
        self.assertEqual(len(state["edit"]["changes"]), 1)
        self.assertTrue(next(f for f in state["features"] if f["key"] == TRACTION)["on"])
        self.assertTrue(self.session.feature(TRACTION)["on"])

    def test_settings_of_a_feature_say_where_they_are_kept_so_they_can_be_changed(self):
        first = self.session.feature(TRACTION)["settings"][0]
        self.assertEqual(first["path"], "Config/TractionCtrlFlags/Enabled")

    def test_changed_cell_is_what_the_table_shows(self):
        kept = self.session.edit_cell(42, 0, 0, 3.00049)
        self.assertEqual((kept, self.session.table(42)["cells"][0][0]), (3.0, 3.0))

    def test_one_operation_changes_several_cells(self):
        done = self.session.edit_apply(42, [[0, 0], [0, 1]], "set", 3.0)
        cells = self.session.table(42)["cells"]
        self.assertEqual((done, cells[0][0], cells[0][1]), (2, 3.0, 3.0))
        self.assertEqual(len(self.session.state()["edit"]["changes"]), 2)

    def test_last_change_can_be_taken_back(self):
        self.session.edit_apply(42, [[0, 0], [0, 1]], "set", 3.0)
        self.assertEqual(self.session.state()["edit"]["undo"], 1)
        undone = self.session.edit_undo()
        self.assertEqual((undone["kind"], undone["cells"]), ("cells", 2))
        self.assertEqual(self.session.state()["edit"], {"can": True, "why": None, "changes": [], "undo": 0,
                                                        "live": False, "settings": True})
        self.assertAlmostEqual(self.session.table(42)["cells"][0][0], 2.517)
        self.assertIsNone(self.session.edit_undo())

    def test_changes_can_be_thrown_away(self):
        self.session.edit_cell(42, 0, 0, 3.0)
        self.session.edit_revert()
        self.assertEqual(self.session.state()["edit"]["changes"], [])
        self.assertAlmostEqual(self.session.table(42)["cells"][0][0], 2.517)

    def test_saving_gives_a_tune_file_with_the_changes(self):
        self.session.edit_setting("Config/TractionCtrlFlags/Enabled", "true")
        name, data = self.session.edit_save()
        self.assertTrue(name.endswith(".ftm") and "edited" in name)
        from fttune import mapfile
        self.assertEqual(mapfile.MapFile(name, data=data).setting("Config/TractionCtrlFlags/Enabled"), "true")

    def test_settings_of_a_units_tune_cannot_be_changed_and_it_says_why(self):
        self.session.open_demo(SAMPLE)
        wait_for(lambda: self.session.frame()["slot"] is not None)      # it says which slot is in use four times a second
        edit = self.session.state()["edit"]
        self.assertEqual((edit["can"], edit["live"], edit["settings"]), (True, True, False))
        with self.assertRaises(ValueError) as caught:
            self.session.edit_setting("Config/TractionCtrlFlags/Enabled", "true")
        self.assertIn("tables", str(caught.exception))

    def test_file_opened_beside_a_unit_can_be_edited(self):
        self.session.open_demo(SAMPLE)
        with open(SAMPLE, "rb") as fh:
            self.session.open_tune("copy.ftm", fh.read())
        self.session.edit_cell(42, 0, 0, 3.0)
        self.assertEqual(self.session.table(42)["cells"][0][0], 3.0)
        self.session.close_tune()
        self.assertEqual(self.session.state()["edit"]["changes"], [])
        self.assertAlmostEqual(self.session.table(42)["cells"][0][0], 2.517)


@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample maps are not here")
class ChangingAUnitsTuneTest(unittest.TestCase):
    """Changing the tables of the tune an ECU runs, in its working memory. The ECU is always the simulated one."""

    RAM, FLASH = 513, 514

    def setUp(self):
        import shutil
        import tempfile
        self.folder = tempfile.mkdtemp(prefix="fttune-test-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.session = Session(journal=self.folder, check_every_s=0.1, stalled_after_s=0.4)
        self.addCleanup(self.session.close)

    def simulated(self):
        self.session.open_demo(SAMPLE)
        wait_for(lambda: self.session.frame()["slot"] is not None)
        return self.session.demo

    def as_a_real_unit(self, running=False, **options):
        """The simulated ECU, reached the way a real one is: nothing tells the session that it is not real."""
        from fttune import demo, mapfile
        device = demo.DemoUnit(mapfile.MapFile(SAMPLE))
        device.engine.stopped = not running
        session = Session(journal=self.folder, **options)
        self.addCleanup(session.close)
        session.follow(lambda: device, "usb")
        wait_for(lambda: session.frame()["age"] is not None and session.frame()["slot"] is not None)
        wait_for(lambda: catalog.RPM in session.unit.live.snapshot()[0])
        return session, device

    def writes(self, device):
        return [c for c, _ in device.requests if c in (self.RAM, self.FLASH)]

    def test_tables_of_a_simulated_units_tune_can_be_changed_and_it_says_that_is_live(self):
        self.simulated()
        self.assertEqual(self.session.state()["edit"], {"can": True, "why": None, "changes": [], "undo": 0,
                                                        "live": True, "settings": False})

    def test_real_unit_is_locked_unless_fttune_was_started_to_allow_writing(self):
        session, device = self.as_a_real_unit()
        edit = session.state()["edit"]
        self.assertEqual((edit["can"], edit["live"]), (False, False))
        self.assertIn("--allow-writes", edit["why"])
        for change in (lambda: session.edit_cell(42, 0, 0, 3.0), lambda: session.edit_apply(42, [[0, 0]], "set", 3.0),
                       session.edit_keep):
            with self.assertRaises(ValueError):
                change()
        self.assertEqual(self.writes(device), [])

    def test_changed_cell_is_on_the_unit_and_in_the_table_shown(self):
        device = self.simulated()
        self.assertAlmostEqual(self.session.table(42)["cells"][0][0], 2.517)
        kept = self.session.edit_cell(42, 0, 0, 3.00049)
        self.assertEqual((kept, self.session.table(42)["cells"][0][0]), (3.0, 3.0))
        self.assertEqual(self.writes(device), [self.RAM])
        changes = self.session.state()["edit"]["changes"]
        self.assertEqual([(c["parameter"], c["row"], c["column"], c["before"], c["after"]) for c in changes], [(42, 0, 0, 2.517, 3.0)])

    def test_several_cells_are_changed_taken_back_and_put_back(self):
        device = self.simulated()
        self.assertEqual(self.session.edit_apply(42, [[0, 0], [0, 1]], "add", 0.5), 2)
        self.session.edit_cell(46, 1, 1, 20.0)
        self.assertEqual(self.session.state()["edit"]["undo"], 2)
        self.assertEqual(self.session.edit_undo()["parameter"], 46)
        self.assertEqual(len(self.session.state()["edit"]["changes"]), 2)
        self.session.edit_revert()
        self.assertEqual(self.session.state()["edit"]["changes"], [])
        self.assertAlmostEqual(self.session.table(42)["cells"][0][0], 2.517)
        self.assertNotIn(self.FLASH, self.writes(device))               # none of it ever went to flash

    def test_keeping_puts_the_changes_into_the_units_flash(self):
        device = self.simulated()
        self.session.edit_cell(42, 0, 0, 3.0)
        self.assertEqual(len(self.session.edit_keep()), 1)
        self.assertEqual(self.writes(device), [self.RAM, self.FLASH])
        self.assertEqual(self.session.state()["edit"]["changes"], [])
        device.restart()
        self.assertEqual(self.session.table(42, fresh=True)["cells"][0][0], 3.0)

    def test_real_unit_that_allows_writing_is_changed_and_saved_with_its_engine_running(self):
        session, device = self.as_a_real_unit(running=True, allow_writes=True)
        self.assertTrue(session.state()["edit"]["live"])
        session.edit_cell(42, 0, 0, 3.0)                                # that is what tuning a running engine is
        self.assertEqual(self.writes(device), [self.RAM])
        self.assertEqual(len(session.edit_keep()), 1)                   # and saving is not held back for the engine
        self.assertEqual(self.writes(device), [self.RAM, self.FLASH])
        self.assertEqual(session.state()["edit"]["changes"], [])
        with open(os.path.join(self.folder, os.listdir(self.folder)[0])) as fh:
            kept = [json.loads(line) for line in fh][-1]
        self.assertEqual(kept["what"], "keep")
        self.assertGreater(kept["engine"]["rpm"], 0)                    # the journal says what the engine was doing

    def test_file_opened_beside_the_unit_is_what_is_changed_and_the_unit_is_left_alone(self):
        device = self.simulated()
        with open(SAMPLE, "rb") as fh:
            self.session.open_tune("copy.ftm", fh.read())
        edit = self.session.state()["edit"]
        self.assertEqual((edit["can"], edit["live"], edit["settings"]), (True, False, True))
        self.session.edit_cell(42, 0, 0, 3.0)
        self.assertEqual(self.writes(device), [])
        with self.assertRaises(ValueError):
            self.session.edit_keep()                                    # a file is saved, not kept on a unit

    def test_changes_made_to_the_unit_are_still_listed_while_a_file_is_looked_at(self):
        self.simulated()
        self.session.edit_cell(42, 0, 0, 3.0)
        with open(SAMPLE, "rb") as fh:
            self.session.open_tune("copy.ftm", fh.read())
        self.assertEqual(self.session.state()["edit"]["changes"], [])   # those of the file
        self.session.close_tune()
        self.assertEqual(len(self.session.state()["edit"]["changes"]), 1)

    def test_unit_that_switches_to_another_map_makes_the_remembered_changes_void(self):
        device = self.simulated()
        self.session.edit_cell(42, 0, 0, 3.0)
        device.active_slot = 1                                          # as chosen on the unit's own screen
        wait_for(lambda: self.session.frame()["slot"] == 1)
        self.assertEqual(self.session.state()["edit"]["changes"], [])
        self.assertEqual(self.session.state()["edit"]["undo"], 0)

    def test_changes_the_ignition_dropped_are_no_longer_listed_when_the_unit_is_back(self):
        device = self.simulated()
        self.session.edit_cell(42, 0, 0, 3.0)
        self.session.edit_cell(46, 1, 1, 20.0)
        device.silent = True                                            # ignition off
        self.assertTrue(wait_for(lambda: not self.session.state()["connected"], 5.0))
        device.restart()
        device.silent = False                                           # and on again
        self.assertTrue(wait_for(lambda: self.session.state()["connected"], 5.0))
        self.assertTrue(wait_for(lambda: self.session.state()["edit"]["changes"] == [], 5.0))
        self.assertAlmostEqual(self.session.table(42, fresh=True)["cells"][0][0], 2.517)

    def test_what_the_unit_does_not_go_along_with_is_told_as_the_reason(self):
        device = self.simulated()
        device.refuse[42] = 5
        with self.assertRaises(ValueError) as caught:
            self.session.edit_cell(42, 0, 0, 3.0)
        self.assertIn("refused", str(caught.exception))

    def test_every_change_to_a_real_unit_is_written_into_a_journal_with_what_the_engine_was_doing(self):
        session, device = self.as_a_real_unit(running=True, allow_writes=True)
        session.edit_cell(42, 0, 0, 3.0, who="agent")
        session.edit_undo()
        files = os.listdir(self.folder)
        self.assertEqual(len(files), 1)
        self.assertTrue(files[0].startswith("550DEMO00000SIM00-"), files)
        with open(os.path.join(self.folder, files[0])) as fh:
            lines = [json.loads(line) for line in fh]
        self.assertEqual([(line["what"], line["who"], line["parameter"]) for line in lines], [("change", "agent", 42), ("undo", "page", 42)])
        self.assertEqual(lines[0]["cells"], [{"row": 0, "column": 0, "before": 2.517, "after": 3.0}])
        self.assertGreater(lines[0]["engine"]["rpm"], 0)
        self.assertIn("time", lines[0])

    def test_page_can_tell_from_the_live_values_that_something_was_changed_by_someone_else(self):
        self.simulated()
        before = self.session.frame()["revision"]
        self.assertEqual(self.session.state()["revision"], before)
        self.session.agent_allow(True)
        switched = self.session.frame()["revision"]
        self.assertNotEqual(switched, before)
        self.session.agent_apply(42, [[0, 0]], "multiply", 1.02)       # as an agent does, with no page involved
        changed = self.session.frame()["revision"]
        self.assertNotEqual(changed, switched)
        self.assertEqual(self.session.state()["revision"], changed)
        self.assertEqual(self.session.frame()["revision"], changed)     # and it stays put while nothing changes

    def test_simulated_unit_leaves_no_journal(self):
        self.simulated()
        self.session.edit_cell(42, 0, 0, 3.0)
        self.assertEqual(os.listdir(self.folder), [])


@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample maps are not here")
class AgentChangesTest(unittest.TestCase):
    """What an agent may change of the tune an ECU runs: nothing until it is switched on, then little at a time."""

    RAM, FLASH = 513, 514

    def setUp(self):
        import shutil
        import tempfile
        self.folder = tempfile.mkdtemp(prefix="fttune-test-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.session = Session(journal=self.folder, check_every_s=0.1, stalled_after_s=0.4)
        self.addCleanup(self.session.close)
        self.session.open_demo(SAMPLE)
        wait_for(lambda: self.session.frame()["slot"] is not None)

    def writes(self):
        return [c for c, _ in self.session.demo.requests if c in (self.RAM, self.FLASH)]

    def test_agent_changes_nothing_until_that_is_switched_on(self):
        agent = self.session.state()["agent"]
        self.assertEqual((agent["on"], agent["can"], agent["why"]), (False, True, None))
        self.assertIsNone(agent["tables"])                              # no list: any table of the tune
        self.assertEqual(agent["limits"], {"level": "normal", "free": False, "step": 15.0, "total": 60.0,
                                           "degrees": 3.0, "degrees_total": 10.0})
        with self.assertRaises(ValueError) as caught:
            self.session.agent_apply(42, [[0, 0]], "multiply", 1.02)
        self.assertIn("switched on", str(caught.exception))
        self.assertEqual(self.writes(), [])

    def test_switched_on_it_changes_cells_of_the_tables_it_was_given(self):
        self.session.agent_allow(True)
        done = self.session.agent_apply(42, [[0, 0]], "multiply", 1.04)
        self.assertEqual(done["cells"], 1)
        self.assertEqual(done["changed"], [{"row": 0, "column": 0, "row_value": 400.0, "column_value": -1.0,
                                            "before": 2.517, "after": 2.618}])
        self.assertEqual(self.writes(), [self.RAM])
        self.assertTrue(self.session.state()["agent"]["on"])
        self.assertEqual(len(self.session.state()["edit"]["changes"]), 1)      # the same list the page shows

    def test_step_beyond_its_limit_is_refused_before_anything_is_sent(self):
        self.session.agent_allow(True, level="careful")
        with self.assertRaises(ValueError) as caught:
            self.session.agent_apply(42, [[0, 0], [0, 1]], "multiply", 1.2)
        self.assertIn("5 %", str(caught.exception))
        self.assertEqual(self.writes(), [])

    def test_ignition_is_limited_in_degrees(self):
        self.session.agent_allow(True, level="careful")
        self.session.agent_apply(46, [[1, 1]], "add", 1.0)
        with self.assertRaises(ValueError) as caught:
            self.session.agent_apply(46, [[1, 1]], "add", 1.5)
        self.assertIn("1 \u00b0", str(caught.exception))
        self.assertEqual(self.writes(), [self.RAM])

    def test_level_can_be_chosen_without_switching_the_agent_on_or_off(self):
        self.assertEqual(self.session.agent_limits(level="careful")["limits"]["level"], "careful")
        self.assertFalse(self.session.state()["agent"]["on"])
        self.session.agent_allow(True)
        self.assertEqual(self.session.state()["agent"]["limits"]["level"], "careful")      # switching on keeps the level
        self.assertEqual(self.session.agent_limits(level="free")["limits"]["free"], True)
        self.assertTrue(self.session.state()["agent"]["on"])
        self.session.agent_apply(42, [[0, 0]], "set", 5.0)                                  # nearly double: nothing holds it back
        self.assertEqual(self.writes(), [self.RAM])
        with self.assertRaises(ValueError):
            self.session.agent_limits(level="reckless")

    def test_at_the_usual_level_a_cell_moves_by_fifteen_per_cent_at_a_time(self):
        self.session.agent_allow(True)
        self.session.agent_apply(42, [[0, 0]], "multiply", 1.14)
        with self.assertRaises(ValueError) as caught:
            self.session.agent_apply(42, [[0, 1]], "multiply", 1.2)
        self.assertIn("15 %", str(caught.exception))

    def test_small_steps_do_not_add_up_past_the_limit_for_the_whole(self):
        self.session.agent_allow(True, level="careful")
        for _ in range(5):
            self.session.agent_apply(42, [[0, 0]], "multiply", 1.045)       # 24.6 % in all
        with self.assertRaises(ValueError) as caught:
            self.session.agent_apply(42, [[0, 0]], "multiply", 1.045)
        self.assertIn("25 %", str(caught.exception))
        self.assertEqual(len(self.writes()), 5)

    def other_table(self):
        """A table that is not one of the six main ones and holds something."""
        return next(t["parameter"] for t in self.session.state()["tables"]
                    if not t["main"] and (self.session.table(t["parameter"]) or {}).get("rows"))

    def test_any_table_of_the_tune_may_be_changed(self):
        other = self.other_table()
        smallest = 1.0 / catalog.tables(172)[other].value_scale         # one step of what a cell can hold
        self.session.agent_allow(True)
        self.assertEqual(self.session.agent_apply(other, [[0, 0]], "add", smallest)["cells"], 1)
        self.assertEqual(self.writes(), [self.RAM])

    def test_table_the_unit_does_not_have_is_refused(self):
        self.session.agent_allow(True)
        with self.assertRaises(ValueError) as caught:
            self.session.agent_apply(31999, [[0, 0]], "add", 1.0)
        self.assertIn("no table", str(caught.exception))
        self.assertEqual(self.writes(), [])

    def test_agent_can_be_kept_to_tables_that_are_named_and_let_loose_again(self):
        other = self.other_table()
        self.session.agent_allow(True, tables=[other])
        self.assertEqual(self.session.state()["agent"]["tables"], [other])
        with self.assertRaises(ValueError) as caught:
            self.session.agent_apply(42, [[0, 0]], "multiply", 1.01)
        self.assertIn("not one of the tables", str(caught.exception))
        self.assertEqual(self.writes(), [])
        self.session.agent_allow(False)
        self.session.agent_allow(True)                                  # switched on again: still kept to them
        self.assertEqual(self.session.state()["agent"]["tables"], [other])
        self.session.agent_allow(True, tables="all")
        self.assertIsNone(self.session.state()["agent"]["tables"])
        self.session.agent_apply(42, [[0, 0]], "multiply", 1.01)
        self.assertEqual(self.writes(), [self.RAM])

    def test_it_takes_its_latest_change_back_and_puts_everything_back_but_cannot_keep(self):
        self.session.agent_allow(True)
        self.session.agent_apply(42, [[0, 0]], "multiply", 1.04)
        self.session.agent_apply(46, [[1, 1]], "add", 1.0)
        self.assertEqual(self.session.agent_undo()["parameter"], 46)
        self.assertEqual(len(self.session.agent_revert()), 1)
        self.assertEqual(self.session.state()["edit"]["changes"], [])
        self.assertAlmostEqual(self.session.table(42)["cells"][0][0], 2.517)
        self.assertFalse(hasattr(self.session, "agent_keep"))
        self.assertNotIn(self.FLASH, self.writes())

    def test_switching_it_off_stops_the_agent_and_leaves_what_it_changed(self):
        self.session.agent_allow(True)
        self.session.agent_apply(42, [[0, 0]], "multiply", 1.04)
        self.session.agent_allow(False)
        for change in (lambda: self.session.agent_apply(42, [[0, 0]], "multiply", 1.01), self.session.agent_undo,
                       self.session.agent_revert):
            with self.assertRaises(ValueError):
                change()
        self.assertEqual(len(self.session.state()["edit"]["changes"]), 1)

    def test_it_is_off_again_after_the_unit_was_away(self):
        self.session.agent_allow(True)
        self.session.demo.silent = True
        self.assertTrue(wait_for(lambda: not self.session.state()["connected"], 5.0))
        self.session.demo.silent = False
        self.assertTrue(wait_for(lambda: self.session.state()["connected"], 5.0))
        self.assertFalse(self.session.state()["agent"]["on"])

    # ---- quicker work: cells named by what runs along the axes, one reading of the unit less, what the engine did lately

    def reads_of(self, parameter):
        return [1 for command, payload in self.session.demo.requests if command == 512 and payload == parameter.to_bytes(2, "big")]

    def test_cells_can_be_named_by_the_values_along_the_axes(self):
        self.session.agent_allow(True)
        done = self.session.agent_apply(42, None, "multiply", 1.05, rows=[400, 800], columns=[-1.0, -0.9])
        self.assertEqual(done["cells"], 6)                              # 400, 600 and 800 rpm at -1.0 and -0.9 bar
        self.assertEqual(sorted({(c["row_value"], c["column_value"]) for c in done["changed"]}),
                         [(400.0, -1.0), (400.0, -0.9), (600.0, -1.0), (600.0, -0.9), (800.0, -1.0), (800.0, -0.9)])
        one = self.session.agent_apply(42, None, "multiply", 1.01, rows=[1000, 1000], columns=[0.0, 0.0])
        self.assertEqual([(c["row_value"], c["column_value"]) for c in one["changed"]], [(1000.0, 0.0)])

    def test_cells_are_named_one_way_or_the_other_and_the_range_has_to_hold_some(self):
        self.session.agent_allow(True)
        for wrong in (dict(cells=[[0, 0]], rows=[400, 800], columns=[-1.0, -0.9]), dict(cells=None),
                      dict(cells=None, rows=[401, 599], columns=[-1.0, 0.0]), dict(cells=None, rows=[400, 800])):
            with self.assertRaises(ValueError):
                self.session.agent_apply(42, wrong.pop("cells"), "multiply", 1.01, **wrong)
        self.assertEqual(self.writes(), [])

    def test_change_asks_the_unit_for_the_table_twice_and_no_third_time_to_show_it(self):
        self.session.agent_allow(True)
        self.session.table(42)
        before = len(self.reads_of(42))
        self.session.agent_apply(42, [[0, 0]], "multiply", 1.04)
        self.assertEqual(self.session.table(42)["cells"][0][0], 2.618)
        self.assertEqual(len(self.reads_of(42)) - before, 2)            # what it holds, and what it holds afterwards

    def test_answer_to_a_change_carries_what_the_tool_needs_without_asking_again(self):
        self.session.agent_allow(True)
        done = self.session.agent_apply(42, [[0, 0]], "multiply", 1.04)
        self.assertEqual((done["row_unit"], done["column_unit"], done["value_unit"]), ("rpm", "bar", "ms"))
        self.assertGreater(done["engine"]["RPM (rpm)"], 0)

    def test_what_the_engine_did_lately_is_laid_over_a_table_at_once(self):
        wait_for(lambda: len(self.session.unit.live.history(5.0)) > 12)
        started = time.monotonic()
        seen = self.session.live_on_table(42, [231, 151], seconds=5)
        self.assertLess(time.monotonic() - started, 0.5)                # nothing is waited for
        self.assertEqual((seen["table"]["parameter"], seen["row_axis"]["unit"], seen["column_axis"]["unit"]), (42, "rpm", "bar"))
        self.assertGreater(seen["readings"], 12)
        cell = seen["cells"][0]
        self.assertEqual(set(cell), {"row", "column", "table_value", "readings", "seconds", "values"})
        self.assertEqual(set(cell["values"]["O2 Closed Loop"]), {"min", "mean", "max", "left_out"})
        self.assertIn("O2 Target", cell["values"])
        self.assertEqual(sum(c["readings"] for c in seen["cells"]), seen["readings"])
        self.assertEqual(seen["bounds"], {"O2 Closed Loop": {"low": 0.6, "high": 1.3, "from": "autotune"},
                                          "O2 Target": {"low": None, "high": None, "from": "every"}})
        self.assertEqual(seen["left_out"]["O2 Closed Loop"],
                         sum(c["values"].get("O2 Closed Loop", {}).get("left_out", 0) for c in seen["cells"]))
        self.assertEqual(seen["left_out"]["O2 Target"], 0)
        # nothing of the simulated engine's lambda is between 0.10 and 0.11: every cell is left without a mean
        narrow = self.session.live_on_table(42, [231], seconds=5, bounds=(0.10, 0.11))
        self.assertTrue(all(c["values"]["O2 Closed Loop"]["mean"] is None for c in narrow["cells"] if c["values"]))
        self.assertGreater(narrow["left_out"]["O2 Closed Loop"], 0)
        self.assertIsNotNone(seen["engine_now"])

    def test_table_whose_axes_are_not_known_cannot_have_live_values_laid_over_it(self):
        other = self.other_table()
        with self.assertRaises(ValueError) as caught:
            self.session.live_on_table(other, [231], seconds=5)
        self.assertIn("axes", str(caught.exception))

    def test_real_unit_that_is_locked_for_writing_cannot_have_it_switched_on(self):
        from fttune import demo, mapfile
        device = demo.DemoUnit(mapfile.MapFile(SAMPLE))
        session = Session(journal=self.folder)
        self.addCleanup(session.close)
        session.follow(lambda: device, "usb")
        wait_for(lambda: session.frame()["slot"] is not None)
        agent = session.state()["agent"]
        self.assertEqual((agent["on"], agent["can"]), (False, False))
        self.assertIn("--allow-writes", agent["why"])
        with self.assertRaises(ValueError):
            session.agent_allow(True)
        self.assertFalse(session.state()["agent"]["on"])

    def test_limits_can_be_set_when_it_is_switched_on(self):
        self.session.agent_allow(True, step=2, total=10, degrees=0.5, degrees_total=2)
        self.assertEqual(self.session.state()["agent"]["limits"], {"level": "custom", "free": False, "step": 2.0, "total": 10.0,
                                                                   "degrees": 0.5, "degrees_total": 2.0})
        with self.assertRaises(ValueError):
            self.session.agent_apply(42, [[0, 0]], "multiply", 1.04)
        self.session.agent_apply(42, [[0, 0]], "multiply", 1.02)
        for wrong in ({"step": 0}, {"step": -1}, {"total": "much"}, {"degrees": 100}):
            with self.assertRaises(ValueError):
                self.session.agent_allow(True, **wrong)


@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample maps are not here")
class StayingConnectedTest(unittest.TestCase):
    """The ECU is switched off and on, or plugged in late, while the app runs."""

    def setUp(self):
        self.session = Session(check_every_s=0.1, stalled_after_s=0.4)
        self.addCleanup(self.session.close)

    def fresh(self):
        age = self.session.frame()["age"]
        return age is not None and age < 0.3

    def test_live_values_come_back_after_the_unit_restarted(self):
        self.session.open_demo(SAMPLE)
        self.assertTrue(wait_for(self.fresh))
        self.session.demo.restart()                     # as after ignition off and on: it forgot what to send
        self.assertTrue(wait_for(lambda: not self.fresh()), "the simulated ECU should have stopped sending")
        self.assertTrue(wait_for(self.fresh, 5.0), "nobody asked the ECU for its live values again")

    def test_unit_that_stops_answering_is_reported_and_found_again(self):
        self.session.open_demo(SAMPLE)
        self.assertTrue(wait_for(self.fresh))
        self.session.demo.silent = True
        self.assertTrue(wait_for(lambda: not self.session.state()["connected"], 5.0))
        self.assertIn("stopped answering", self.session.state()["problem"])
        self.session.demo.silent = False
        self.assertTrue(wait_for(lambda: self.session.state()["connected"], 5.0))
        self.assertIsNone(self.session.state()["problem"])
        self.assertTrue(wait_for(self.fresh, 5.0))

    def test_request_for_more_channels_that_does_not_get_through_is_made_again(self):
        self.session.open_demo(SAMPLE)
        self.assertTrue(wait_for(self.fresh))
        self.session.demo.failing_writes = True         # the cable, for a moment
        self.session.watch([9])                         # must not blow up
        self.session.demo.failing_writes = False
        self.assertTrue(wait_for(lambda: 9 in self.session.frame()["values"] and self.fresh(), 5.0))

    def test_tables_are_read_again_after_the_unit_was_away(self):
        self.session.open_demo(SAMPLE)
        self.session.table(42)
        self.session.demo.silent = True
        self.assertTrue(wait_for(lambda: not self.session.state()["connected"], 5.0))
        self.session.demo.silent = False
        self.assertTrue(wait_for(lambda: self.session.state()["connected"], 5.0))
        asked = len([r for r in self.session.demo.requests if r[0] == 512])
        self.session.table(42)
        self.assertEqual(len([r for r in self.session.demo.requests if r[0] == 512]), asked + 1,
                         "its map may have been changed meanwhile")

    def test_unit_that_is_plugged_in_later_is_picked_up(self):
        from fttune import demo, mapfile
        from ftflash.transport import TransportError
        tries = []

        def plug():
            tries.append(1)
            if len(tries) < 3:
                raise TransportError("No FuelTech ECU found on USB.")
            return demo.DemoUnit(mapfile.MapFile(SAMPLE))

        self.session.follow(plug, "usb")
        state = self.session.state()
        self.assertEqual((state["source"], state["connected"]), ("usb", False))
        self.assertIn("No FuelTech ECU found", state["problem"])
        self.assertTrue(wait_for(lambda: self.session.state()["connected"], 5.0))
        self.assertTrue(wait_for(self.fresh, 5.0))
        self.assertEqual(self.session.state()["unit"]["product"], "FT550")


@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample maps are not here")
class FileSessionTest(unittest.TestCase):
    def test_map_file_alone_gives_its_tables_and_no_live_values(self):
        session = Session()
        self.addCleanup(session.close)
        session.open_file(SAMPLE)
        state = session.state()
        self.assertEqual((state["source"], state["connected"]), ("file", False))
        self.assertEqual(state["map"]["name"], "VQ35DE 60-2")
        self.assertAlmostEqual(session.table(42)["cells"][0][0], 2.517)
        self.assertEqual(session.frame()["values"], {})


@unittest.skipUnless(current.there(), "FT Manager's sample tune or the layout of map format 182 is not here")
class TablesFromTheSettingsTest(unittest.TestCase):
    """The tables read with the ECU's settings are not asked of the ECU again."""

    def table_reads(self, device):
        from fttune.link import READ_RAM
        tables = catalog.tables(182)
        return [payload for command, payload in list(device.requests)
                if command == READ_RAM and len(payload) == 2 and int.from_bytes(payload, "big") in tables]

    def test_after_the_settings_are_read_every_table_is_served_without_a_request_and_as_a_fresh_read(self):
        session = Session(settings_from_unit=True)
        self.addCleanup(session.close)
        session.open_demo(current.path())
        self.assertTrue(wait_for(lambda: session.unit_tune is not None, 60), session.state()["unit_settings"])
        device, parameters = session.demo, sorted(catalog.tables(session.compat))
        asked = len(self.table_reads(device))
        served = {parameter: session.table(parameter) for parameter in parameters}
        self.assertEqual(len(self.table_reads(device)), asked)
        self.assertEqual(sum(found is None for found in served.values()), 0)
        for parameter in parameters:
            fresh = session.table(parameter, fresh=True)
            self.assertEqual(dict(served[parameter], read_at=0), dict(fresh, read_at=0), parameter)
        self.assertEqual(len(self.table_reads(device)), asked + len(parameters))

    def test_a_table_remembered_already_is_kept_as_it_is(self):
        session = Session()
        self.addCleanup(session.close)
        session.open_demo(current.path())
        kept = {"cells": "as it was"}
        with session._lock:
            unit, cache = session.unit, session._tables
            cache[(0, 42)] = kept
        answers = {42: (b"", False), 43: None}
        session._tables_read(unit, 0, answers, cache)
        self.assertIs(session._tables[(0, 42)], kept)
        self.assertIsNone(session._tables[(0, 43)])                     # the ECU has no such table: as table() has it
        session._tables_read(unit, 0, {44: None}, {})                   # what was remembered was dropped meanwhile
        self.assertNotIn((0, 44), session._tables)


class NoSourceTest(unittest.TestCase):
    def test_session_without_a_unit_or_file_says_so(self):
        session = Session()
        state = session.state()
        self.assertEqual((state["source"], state["connected"], state["tables"]), ("none", False, []))


@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample maps are not here")
class HttpTest(unittest.TestCase):
    def setUp(self):
        self.session = Session(ecu_logs=tempfile.mkdtemp())        # (not the logs read out of the owner's ECU)
        self.session.open_demo(SAMPLE)
        self.server = serve(self.session, port=0, shelf=Shelf(LOGS))
        self.addCleanup(self.session.close)
        self.addCleanup(self.server.shutdown)
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=5) as reply:
            return reply.status, reply.headers.get("Content-Type"), reply.read()

    def test_state_is_served_as_json(self):
        status, kind, body = self.get("/api/state")
        self.assertEqual((status, kind), (200, "application/json"))
        self.assertEqual(json.loads(body)["unit"]["product"], "FT550")

    def test_table_is_served_by_its_parameter_number(self):
        _, _, body = self.get("/api/table?parameter=46")
        self.assertEqual(json.loads(body)["title"], "Main ignition table (by MAP)")

    def test_table_is_read_again_when_asked_for_fresh(self):
        self.get("/api/table?parameter=46")
        asked = len(self.session.demo.requests)
        self.get("/api/table?parameter=46&fresh=1")
        self.assertEqual(len(self.session.demo.requests), asked + 1)

    def test_unknown_table_is_a_404(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.get("/api/table?parameter=9999")
        self.assertEqual(caught.exception.code, 404)

    def test_live_values_are_pushed_as_a_stream_of_events(self):
        with urllib.request.urlopen(self.base + "/api/live", timeout=5) as stream:
            self.assertEqual(stream.headers.get("Content-Type"), "text/event-stream")
            frames = []
            while len(frames) < 3:
                line = stream.readline().decode()
                if line.startswith("data: "):
                    frames.append(json.loads(line[6:]))
        self.assertIn(str(catalog.RPM), frames[-1]["values"])

    def test_newest_live_values_can_be_fetched_once(self):
        wait_for(lambda: self.session.frame()["values"] and self.session.frame()["slot"] is not None)
        _, kind, body = self.get("/api/frame")
        frame = json.loads(body)
        self.assertEqual(kind, "application/json")
        self.assertIn(str(catalog.RPM), frame["values"])
        self.assertEqual(frame["slot"], 0)

    def test_logs_of_the_folder_are_listed(self):
        _, _, body = self.get("/api/logs")
        listed = json.loads(body)
        self.assertEqual(listed["folder"], LOGS)
        self.assertEqual(len(listed["logs"]), 3)

    def test_log_is_summed_up_by_its_file_name(self):
        _, _, body = self.get("/api/log?file=" + urllib.parse.quote(TURBO_LOG))
        summary = json.loads(body)
        self.assertEqual((summary["firmware"], summary["channels_count"]), ("2.11", 48))

    def test_readings_of_a_log_are_served_for_a_stretch_of_time(self):
        _, _, body = self.get("/api/log/series?file=%s&channels=24,1&start=0&end=1&points=50" % urllib.parse.quote(TURBO_LOG))
        answer = json.loads(body)
        self.assertEqual([s["id"] for s in answer["series"]], [24, 1])
        self.assertEqual(answer["series"][0]["samples"], 101)
        self.assertLessEqual(len(answer["series"][0]["values"]), 50)

    def test_log_is_laid_over_a_table_of_its_tune(self):
        _, _, body = self.get("/api/log/table?file=%s&parameter=46&channel=231&start=0&end=5" % urllib.parse.quote(TURBO_LOG))
        found = json.loads(body)
        self.assertEqual((found["table"]["title"], found["readings"]), ("Main ignition table (by MAP)", 501))

    def test_table_whose_axes_are_not_known_cannot_be_laid_under_a_log(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.get("/api/log/table?file=%s&parameter=59&channel=231" % urllib.parse.quote(TURBO_LOG))
        self.assertEqual(caught.exception.code, 422)

    def post(self, path, body, kind="application/octet-stream"):
        request = urllib.request.Request(self.base + path, data=body, headers={"Content-Type": kind}, method="POST")
        with urllib.request.urlopen(request, timeout=10) as reply:
            return reply.status, json.loads(reply.read())

    def test_log_file_can_be_handed_over_by_the_page(self):
        with open(os.path.join(LOGS, TURBO_LOG), "rb") as fh:
            status, entry = self.post("/api/logs/add?name=" + urllib.parse.quote("my run.ftml"), fh.read())
        self.assertEqual((status, entry["file"]), (201, "my run.ftml"))
        _, _, body = self.get("/api/logs")
        self.assertEqual(json.loads(body)["logs"][0]["file"], "my run.ftml")
        _, _, body = self.get("/api/log?file=" + urllib.parse.quote("my run.ftml"))
        self.assertEqual(json.loads(body)["firmware"], "2.11")

    def test_handed_over_file_that_is_not_a_log_is_refused(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post("/api/logs/add?name=notes.ftml", b"not a log at all")
        self.assertEqual(caught.exception.code, 422)
        self.assertIn("not an FT Manager log", json.loads(caught.exception.read())["error"])

    def test_handing_over_is_only_accepted_as_plain_bytes(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:        # what a form on some other web page could send
            self.post("/api/logs/add?name=x.ftml", b"anything", kind="text/plain")
        self.assertEqual(caught.exception.code, 415)

    def test_search_is_served_and_includes_log_files(self):
        _, _, body = self.get("/api/search?q=idle+actuator")
        self.assertEqual(json.loads(body)["results"][0]["title"], "Idle actuator")
        _, _, body = self.get("/api/search?q=single+turbo")
        self.assertIn(("log", os.path.splitext(TURBO_LOG)[0]), [(r["kind"], r["title"]) for r in json.loads(body)["results"]])     # ".ftml" left out

    def test_feature_page_is_served(self):
        _, _, body = self.get("/api/feature?item=" + TRACTION)
        self.assertEqual(json.loads(body)["name"], "Active traction control")
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.get("/api/feature?item=SEC_ITEM_NO_SUCH_THING")
        self.assertEqual(caught.exception.code, 404)

    def test_tune_file_can_be_handed_over_by_the_page_and_put_away_again(self):
        with open(OTHER_TUNE, "rb") as fh:
            status, answer = self.post("/api/tune/open?name=" + urllib.parse.quote("Sample FuelTech.ftm"), fh.read())
        self.assertEqual((status, answer["viewing"]), (201, {"file": "Sample FuelTech.ftm"}))
        status, answer = self.post("/api/tune/close", b"")
        self.assertEqual((status, answer["viewing"]), (200, None))

    def test_handed_over_file_that_is_not_a_tune_is_refused(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post("/api/tune/open?name=notes.ftm", b"not a tune")
        self.assertEqual(caught.exception.code, 422)

    def test_edits_are_made_and_saved_over_http(self):
        with open(SAMPLE, "rb") as fh:
            self.post("/api/tune/open?name=copy.ftm", fh.read())
        status, answer = self.post("/api/edit/setting", json.dumps({"path": "Config/TractionCtrlFlags/Enabled",
                                                                    "value": "true"}).encode(), kind="application/json")
        self.assertEqual((status, len(answer["changes"])), (200, 1))
        status, answer = self.post("/api/edit/cell", json.dumps({"parameter": 42, "row": 0, "column": 0,
                                                                 "value": 3.0}).encode(), kind="application/json")
        self.assertEqual((answer["kept"], len(answer["changes"])), (3.0, 2))
        with urllib.request.urlopen(self.base + "/api/edit/save", timeout=5) as reply:
            self.assertIn("attachment", reply.headers.get("Content-Disposition"))
            self.assertEqual(reply.read()[:2], b"\x1f\x8b")
        status, answer = self.post("/api/edit/revert", b"{}", kind="application/json")
        self.assertEqual(answer["changes"], [])

    def test_several_cells_are_changed_at_once_over_http_and_the_change_taken_back(self):
        with open(SAMPLE, "rb") as fh:
            self.post("/api/tune/open?name=copy.ftm", fh.read())
        status, answer = self.post("/api/edit/apply", json.dumps({
            "parameter": 42, "cells": [[0, 0], [0, 1], [0, 2]], "operation": "interpolate", "along": "columns"}).encode(),
            kind="application/json")
        self.assertEqual((status, answer["done"], len(answer["changes"])), (200, 3, 1))     # only the middle one moved
        status, answer = self.post("/api/edit/apply", json.dumps({
            "parameter": 42, "cells": [[0, 0], [1, 1]], "operation": "multiply", "value": 1.1}).encode(), kind="application/json")
        self.assertEqual((answer["done"], len(answer["changes"])), (2, 3))
        status, answer = self.post("/api/edit/undo", b"{}", kind="application/json")
        self.assertEqual((answer["undone"]["kind"], answer["undone"]["cells"], len(answer["changes"])), ("cells", 2, 1))
        self.post("/api/edit/undo", b"{}", kind="application/json")
        status, answer = self.post("/api/edit/undo", b"{}", kind="application/json")
        self.assertEqual((status, answer["undone"], answer["changes"]), (200, None, []))

    def test_operation_that_cannot_be_done_is_refused_with_the_reason(self):
        with open(SAMPLE, "rb") as fh:
            self.post("/api/tune/open?name=copy.ftm", fh.read())
        for body, reason in (({"parameter": 42, "cells": [[0, 0]], "operation": "interpolate", "along": "rows"}, "two"),
                             ({"parameter": 42, "cells": [[0, 0]], "operation": "add"}, "number"),
                             ({"parameter": 42, "cells": "these", "operation": "smooth"}, "cells"),
                             ({"parameter": 42, "cells": [[0, 0], [99, 0]], "operation": "smooth"}, "no cell")):
            with self.assertRaises(urllib.error.HTTPError) as caught:
                self.post("/api/edit/apply", json.dumps(body).encode(), kind="application/json")
            self.assertEqual(caught.exception.code, 422, body)
            self.assertIn(reason, json.loads(caught.exception.read())["error"], body)
            caught.exception.close()

    @unittest.skipUnless(_harness_there(), "needs the layout of map format 182")
    def test_slots_are_listed_and_a_send_that_may_not_be_is_refused_with_the_reason_over_http(self):
        self.session.open_demo(current.path())
        self.post("/api/tune/open?name=copy.ftm", current.data())
        wait_for(lambda: self.session.frame()["slot"] is not None)
        _, _, body = self.get("/api/unit/slots")
        self.assertEqual([(s["slot"], s["in_use"]) for s in json.loads(body)["slots"]], [(0, True), (1, False), (2, False)])
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post("/api/unit/send", json.dumps({"slot": 0}).encode(), kind="application/json")
        self.assertEqual(caught.exception.code, 422)
        self.assertIn("in use", json.loads(caught.exception.read())["error"])
        caught.exception.close()
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post("/api/unit/activate", json.dumps({"slot": 1}).encode(), kind="application/json")
        self.assertEqual(caught.exception.code, 422)
        caught.exception.close()
        with self.assertRaises(urllib.error.HTTPError) as caught:           # what a form on another web page could send
            self.post("/api/unit/send", json.dumps({"slot": 1}).encode(), kind="text/plain")
        self.assertEqual(caught.exception.code, 415)
        caught.exception.close()
        _, _, body = self.get("/api/unit/sending")
        self.assertIsNone(json.loads(body)["sending"])

    @unittest.skipUnless(_harness_there(), "needs the layout of map format 182")
    def test_rehearsal_that_may_not_be_made_is_refused_with_the_reason_over_http(self):
        self.session.open_demo(current.path())
        self.post("/api/tune/open?name=copy.ftm", current.data())
        wait_for(lambda: self.session.frame()["slot"] is not None)
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post("/api/unit/rehearse", json.dumps({"slot": 0}).encode(), kind="application/json")
        self.assertEqual(caught.exception.code, 422)
        self.assertIn("in use", json.loads(caught.exception.read())["error"])
        caught.exception.close()
        with self.assertRaises(urllib.error.HTTPError) as caught:           # what a form on another web page could send
            self.post("/api/unit/rehearse", json.dumps({"slot": 1}).encode(), kind="text/plain")
        self.assertEqual(caught.exception.code, 415)
        caught.exception.close()
        _, _, body = self.get("/api/unit/sending")
        self.assertIsNone(json.loads(body)["sending"])

    def test_units_tune_is_changed_kept_and_put_back_over_http(self):
        wait_for(lambda: self.session.frame()["slot"] is not None)
        _, answer = self.post("/api/edit/cell", json.dumps({"parameter": 42, "row": 0, "column": 0, "value": 3.0}).encode(),
                              kind="application/json")
        self.assertEqual((answer["kept"], answer["edit"]["live"], len(answer["edit"]["changes"])), (3.0, True, 1))
        _, answer = self.post("/api/edit/keep", b"{}", kind="application/json")
        self.assertEqual((len(answer["kept_on_unit"]), answer["edit"]["changes"]), (1, []))
        self.assertIn(514, [c for c, _ in self.session.demo.requests])
        self.session.demo.refuse[42] = 5
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post("/api/edit/cell", json.dumps({"parameter": 42, "row": 0, "column": 0, "value": 3.5}).encode(),
                      kind="application/json")
        self.assertEqual(caught.exception.code, 422)
        self.assertIn("refused", json.loads(caught.exception.read())["error"])
        caught.exception.close()

    def test_agent_is_switched_on_from_the_page_and_then_changes_cells_over_http(self):
        wait_for(lambda: self.session.frame()["slot"] is not None)
        body = json.dumps({"parameter": 42, "cells": [[0, 0]], "operation": "multiply", "value": 1.04}).encode()
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post("/api/agent/apply", body, kind="application/json")
        self.assertEqual(caught.exception.code, 422)
        self.assertIn("switched on", json.loads(caught.exception.read())["error"])
        caught.exception.close()
        _, answer = self.post("/api/agent/allow", json.dumps({"on": True}).encode(), kind="application/json")
        self.assertTrue(answer["agent"]["on"])
        _, answer = self.post("/api/agent/apply", body, kind="application/json")
        self.assertEqual((answer["cells"], answer["changed"][0]["after"], answer["not_kept"]), (1, 2.618, 1))
        _, answer = self.post("/api/agent/undo", b"{}", kind="application/json")
        self.assertEqual((answer["undone"]["parameter"], answer["not_kept"]), (42, 0))
        with self.assertRaises(urllib.error.HTTPError) as caught:           # there is no keeping for an agent
            self.post("/api/agent/keep", b"{}", kind="application/json")
        self.assertEqual(caught.exception.code, 404)
        caught.exception.close()
        with self.assertRaises(urllib.error.HTTPError) as caught:           # what a form on another web page could send
            self.post("/api/agent/allow", json.dumps({"on": True}).encode(), kind="text/plain")
        self.assertEqual(caught.exception.code, 415)
        caught.exception.close()

    # ---- only this computer's own page may ask: a web page from elsewhere must not reach a unit through the browser

    def ask(self, method, path, headers, body=None):
        request = urllib.request.Request(self.base + path, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=5) as reply:
                return reply.status
        except urllib.error.HTTPError as exc:
            exc.close()
            return exc.code

    def test_request_that_names_another_host_is_refused(self):
        # what a page does that had its own name pointed at this computer (DNS rebinding)
        self.assertEqual(self.ask("GET", "/api/state", {"Host": "evil.example:%d" % self.server.server_address[1]}), 403)
        self.assertEqual(self.ask("POST", "/api/edit/cell", {"Host": "evil.example", "Content-Type": "application/json"},
                                  json.dumps({"parameter": 42, "row": 0, "column": 0, "value": 3.0}).encode()), 403)
        self.assertEqual([c for c, _ in self.session.demo.requests if c in (513, 514)], [])

    def test_request_sent_by_a_page_from_elsewhere_is_refused(self):
        port = self.server.server_address[1]
        body = json.dumps({"parameter": 42, "row": 0, "column": 0, "value": 3.0}).encode()
        for origin in ("https://evil.example", "http://127.0.0.1:%d" % (port + 1), "null"):
            self.assertEqual(self.ask("POST", "/api/edit/cell", {"Origin": origin, "Content-Type": "application/json"}, body),
                             403, origin)
        self.assertEqual([c for c, _ in self.session.demo.requests if c in (513, 514)], [])

    def test_this_computers_own_page_and_tools_are_answered(self):
        port = self.server.server_address[1]
        wait_for(lambda: self.session.frame()["slot"] is not None)
        body = json.dumps({"parameter": 42, "row": 0, "column": 0, "value": 3.0}).encode()
        for headers in ({"Origin": "http://127.0.0.1:%d" % port}, {"Origin": "http://localhost:%d" % port,
                                                                  "Host": "localhost:%d" % port}, {}):
            self.assertEqual(self.ask("POST", "/api/edit/cell", dict(headers, **{"Content-Type": "application/json"}), body),
                             200, headers)
        self.assertEqual(self.ask("GET", "/", {"Host": "localhost:%d" % port}), 200)

    # ---- fttune's page as served from the web reaches the fttune on the computer it is opened on

    def reply(self, method, path, headers, body=None):
        request = urllib.request.Request(self.base + path, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=5) as reply:
                return reply.status, reply.headers
        except urllib.error.HTTPError as exc:
            exc.close()
            return exc.code, exc.headers

    def test_page_from_fttunes_site_is_answered(self):
        wait_for(lambda: self.session.frame()["slot"] is not None)
        site = "https://tuner.thums.com.br"
        # what the browser asks first, as the page sends JSON and its language
        status, headers = self.reply("OPTIONS", "/api/edit/cell", {
            "Origin": site, "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,x-language", "Access-Control-Request-Private-Network": "true"})
        self.assertEqual(status, 204)
        self.assertEqual(headers["Access-Control-Allow-Origin"], site)
        self.assertIn("POST", headers["Access-Control-Allow-Methods"])
        self.assertEqual({name.strip().lower() for name in headers["Access-Control-Allow-Headers"].split(",")},
                         {"content-type", "x-language"})
        self.assertEqual(headers["Access-Control-Allow-Private-Network"], "true")
        status, headers = self.reply("GET", "/api/state", {"Origin": site, "X-Language": "en"})
        self.assertEqual((status, headers["Access-Control-Allow-Origin"]), (200, site))
        body = json.dumps({"parameter": 42, "row": 0, "column": 0, "value": 3.0}).encode()
        status, headers = self.reply("POST", "/api/edit/cell", {"Origin": site, "Content-Type": "application/json"}, body)
        self.assertEqual((status, headers["Access-Control-Allow-Origin"]), (200, site))

    def test_page_from_elsewhere_is_not_let_in_by_asking_first(self):
        port = self.server.server_address[1]
        for origin in ("https://evil.example", "http://tuner.thums.com.br", "https://tuner.thums.com.br.evil.example"):
            status, headers = self.reply("OPTIONS", "/api/edit/cell", {"Origin": origin, "Access-Control-Request-Method": "POST"})
            self.assertEqual((status, headers["Access-Control-Allow-Origin"]), (403, None), origin)
            status, headers = self.reply("GET", "/api/state", {"Origin": origin})
            self.assertEqual((status, headers["Access-Control-Allow-Origin"]), (403, None), origin)
        # the site's page, with this computer called by another name (DNS rebinding), is refused all the same
        status, _ = self.reply("GET", "/api/state", {"Origin": "https://tuner.thums.com.br", "Host": "evil.example:%d" % port})
        self.assertEqual(status, 403)
        # this computer's own page needs no permission to read what it is sent
        status, headers = self.reply("GET", "/api/state", {"Origin": "http://127.0.0.1:%d" % port})
        self.assertEqual((status, headers["Access-Control-Allow-Origin"]), (200, None))

    def test_edit_the_tune_will_not_take_is_refused_with_the_reason(self):
        with open(SAMPLE, "rb") as fh:
            self.post("/api/tune/open?name=copy.ftm", fh.read())
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post("/api/edit/cell", json.dumps({"parameter": 42, "row": 0, "column": 0, "value": 99}).encode(),
                      kind="application/json")
        self.assertEqual(caught.exception.code, 422)
        self.assertIn("holds values", json.loads(caught.exception.read())["error"])

    def test_log_that_is_not_there_is_a_404(self):
        for path in ("/api/log?file=nothing.ftml", "/api/log/series?file=nothing.ftml&channels=24",
                     "/api/log?file=..%2F..%2Fsecret.ftml"):
            with self.assertRaises(urllib.error.HTTPError) as caught:
                self.get(path)
            self.assertEqual(caught.exception.code, 404, path)

    def test_channel_a_log_does_not_have_is_a_404(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.get("/api/log/series?file=%s&channels=999999" % urllib.parse.quote(TURBO_LOG))
        self.assertEqual(caught.exception.code, 404)

    def test_the_page_itself_is_served(self):
        status, kind, body = self.get("/")
        self.assertEqual(status, 200)
        self.assertTrue(kind.startswith("text/html"))
        self.assertIn(b"<title>", body)

    def test_files_outside_the_web_folder_are_not_served(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.get("/../session.py")
        self.assertIn(caught.exception.code, (403, 404))

    def test_extra_channels_can_be_requested_over_http(self):
        request = urllib.request.Request(self.base + "/api/watch", data=json.dumps({"ids": [9]}).encode(),
                                         headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(request, timeout=5) as reply:
            self.assertEqual(reply.status, 200)
        self.assertTrue(wait_for(lambda: 9 in self.session.frame()["values"]))


if __name__ == "__main__":
    unittest.main()
