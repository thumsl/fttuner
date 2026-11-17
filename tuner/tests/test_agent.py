"""What an agent can ask of the running app."""
import os
import shutil
import tempfile
import time
import unittest

from fttune import agent, catalog
from fttune.logfile import Shelf
from fttune.server import serve
from fttune.session import Session

SAMPLE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                      "installer-payload", "C:", "Fueltech", "_SAMPLE START MAPS", "Import Drag Race",
                      "FT550 VQ35DE 60-2 VVT.ftm")


def wait_for(condition, seconds=3.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = condition()
        if value:
            return value
        time.sleep(0.02)
    return condition()


LOGS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                    "installer-payload", "C:", "Fueltech", "Samples")
TURBO = "660ft - Street LS E85 single turbo 5.037s.ftml"


class Served(unittest.TestCase):
    def serve(self, opened):
        folder = tempfile.mkdtemp(prefix="fttune-test-")             # never the logs read out of a real ECU
        self.addCleanup(shutil.rmtree, folder, True)
        self.session = Session(ecu_logs=folder)
        opened(self.session)
        server = serve(self.session, port=0, shelf=Shelf(LOGS))
        self.addCleanup(self.session.close)
        self.addCleanup(server.shutdown)
        return agent.App("http://127.0.0.1:%d" % server.server_address[1])


@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample maps are not here")
class SimulatedUnitTest(Served):
    def setUp(self):
        self.app = self.serve(lambda session: session.open_demo(SAMPLE))
        wait_for(lambda: self.session.frame()["values"] and self.session.frame()["slot"] is not None)

    def test_status_says_what_is_connected(self):
        status = self.app.status()
        self.assertEqual((status["source"], status["connected"], status["problem"]), ("simulated ECU", True, None))
        self.assertEqual((status["unit"]["product"], status["unit"]["firmware"]), ("FT550", "4.91"))
        tables = len(catalog.tables(self.session.compat))       # the simulated ECU's map format (demo.tune_for)
        self.assertEqual((status["tables"], status["live_values_being_sent"], status["map_in_use"]), (tables, 47, 1))

    def test_status_warns_that_a_simulation_does_not_measure_anything(self):
        self.assertIn("not measurements", self.app.status()["note"])

    def test_tables_are_listed_with_the_main_ones_first(self):
        listed = self.app.list_tables()
        self.assertEqual(listed["count"], len(catalog.tables(self.session.compat)))
        self.assertEqual(listed["tables"][0], {"parameter": 42, "title": "Main fuel table A (by MAP)", "main": True,
                                               "feature": "Main fuel injection table", "menu": "Injection",
                                               "in_use": True})

    def test_tables_can_be_searched_by_name(self):
        found = self.app.list_tables("main ignition")["tables"]
        self.assertEqual([t["parameter"] for t in found][:2], [46, 47])
        self.assertTrue(all(t["feature"] == "Main ignition table" for t in found[:2]))
        # tables FT Manager itself calls "Main ignition compensation" (flex fuel) are found by the same words
        self.assertTrue(all("main ignition" in (t["title"] + " " + t["feature"]).lower() for t in found))

    def test_table_that_is_not_in_use_says_why(self):
        by_throttle = next(t for t in self.app.list_tables("main fuel")["tables"] if t["parameter"] == 44)
        self.assertFalse(by_throttle["in_use"])
        self.assertIn("Main map load is MAP", by_throttle["why"])

    def test_anything_to_do_with_a_word_can_be_searched_for(self):
        found = self.app.search("idle")["results"]
        self.assertEqual(found[0], {"kind": "page", "name": "Idle actuator", "context": "Idle", "page": "nodeConfigIdleActuator"})
        # what is not in use in this tune (its traction control is switched off) is not found, unless a person chose so
        self.assertEqual([r for r in self.app.search("traction control")["results"]
                          if r["kind"] in ("page", "table") and "traction control" in r["name"].lower()], [])
        table = next(r for r in found if r["kind"] == "table")
        self.assertIsInstance(table["parameter"], int)
        self.assertTrue(any(r["kind"] == "channel" and isinstance(r["channel"], int) for r in found))

    def test_features_are_listed_with_whether_the_tune_has_them_switched_on(self):
        listed = self.app.list_features()
        self.assertTrue(listed["settings_known"])
        traction = next(f for f in listed["features"] if f["name"] == "Active traction control")
        self.assertEqual(traction, {"feature": "SEC_ITEM_ADJCMP_TRACTIONCTRL", "name": "Active traction control",
                                    "menu": "Other Functions", "tables": 18, "on": False})

    def test_feature_is_read_with_its_settings_and_tables(self):
        page = self.app.read_feature("SEC_ITEM_ADJCMP_TRACTIONCTRL")
        self.assertEqual((page["name"], page["on"], len(page["tables"])), ("Active traction control", False, 18))
        self.assertEqual(page["switched_by"], [{"setting": "TractionCtrlFlags › Enabled", "value": "false"}])
        self.assertGreater(len(page["settings"]), 20)
        self.assertEqual(set(page["tables"][0]), {"parameter", "title", "in_use", "why"})

    def test_feature_the_tune_does_not_have_is_refused_in_plain_words(self):
        with self.assertRaises(agent.ToolError) as caught:
            self.app.read_feature("SEC_ITEM_NO_SUCH_THING")
        self.assertIn("list_features", str(caught.exception))

    def test_table_comes_with_its_axes_units_and_cells(self):
        table = self.app.read_table(42)
        self.assertEqual((table["title"], table["value_unit"], table["map"]), ("Main fuel table A (by MAP)", "ms", 1))
        self.assertEqual((table["row_axis"]["unit"], table["row_axis"]["live_channel"], len(table["row_axis"]["values"])),
                         ("rpm", 24, 24))
        self.assertEqual((table["column_axis"]["unit"], len(table["column_axis"]["values"])), ("bar", 11))
        self.assertEqual((len(table["cells"]), len(table["cells"][0])), (24, 11))
        self.assertAlmostEqual(table["cells"][0][0], 2.517)

    def test_table_says_where_the_engine_is_on_it_right_now(self):
        table = self.app.read_table(42)
        now = table["engine_now"]
        rows, columns = table["row_axis"]["values"], table["column_axis"]["values"]
        self.assertIn(now["nearest_row"], rows)
        self.assertIn(now["nearest_column"], columns)
        self.assertEqual(now["nearest_cell"],
                         table["cells"][rows.index(now["nearest_row"])][columns.index(now["nearest_column"])])
        low, high = min(min(line) for line in table["cells"]), max(max(line) for line in table["cells"])
        self.assertTrue(low <= now["table_value"] <= high)
        self.assertTrue(400 <= now["row_value"] <= 9000)

    def test_curve_has_no_engine_position(self):
        self.assertNotIn("engine_now", self.app.read_table(59))

    def test_table_that_does_not_exist_is_refused_in_plain_words(self):
        with self.assertRaises(agent.ToolError) as caught:
            self.app.read_table(9999)
        self.assertIn("no table 9999", str(caught.exception))

    def test_live_values_come_with_names_and_units(self):
        live = self.app.live_values()
        self.assertEqual(len(live["values"]), 47)
        self.assertLess(live["age_seconds"], 1.0)
        speed = next(v for v in live["values"] if v["name"] == "RPM")
        self.assertEqual((speed["channel"], speed["unit"]), (24, "rpm"))
        self.assertTrue(400 <= speed["value"] <= 9000)

    def test_live_values_can_be_narrowed_by_name(self):
        names = [v["name"] for v in self.app.live_values("lambda")["values"]]
        self.assertEqual(sorted(names), ["O2 Closed Loop", "O2 Correction", "O2 Target"])       # found by internal name

    def test_sampling_sums_up_what_the_values_did_over_a_while(self):
        result = self.app.sample_live(seconds=1.0, channels=[24, 1])
        self.assertEqual([c["channel"] for c in result["channels"]], [24, 1])
        self.assertGreaterEqual(result["samples"], 5)
        speed = result["channels"][0]
        self.assertEqual((speed["name"], speed["unit"]), ("RPM", "rpm"))
        self.assertTrue(speed["min"] <= speed["mean"] <= speed["max"])
        self.assertNotIn("series", result)

    def test_sampling_without_naming_channels_covers_the_main_engine_values(self):
        result = self.app.sample_live(seconds=0.4)
        self.assertEqual([c["name"] for c in result["channels"]][:3], ["RPM", "MAP", "TPS"])

    def test_sampling_can_hand_over_the_readings_themselves(self):
        result = self.app.sample_live(seconds=0.6, channels=[24], series=True)
        series = result["series"]
        self.assertEqual(len(series["seconds"]), result["samples"])
        self.assertEqual(len(series["24"]), result["samples"])
        self.assertEqual(series["seconds"], sorted(series["seconds"]))

    def test_sampling_is_capped_at_a_minute(self):
        with self.assertRaises(agent.ToolError) as caught:
            self.app.sample_live(seconds=600)
        self.assertIn("60 seconds", str(caught.exception))

    def test_channels_can_be_searched_and_say_whether_they_are_being_sent(self):
        found = {c["channel"]: c for c in self.app.list_channels("lambda")["channels"]}
        self.assertEqual((found[231]["name"], found[231]["being_sent"]), ("O2 Closed Loop", True))
        self.assertEqual((found[9]["name"], found[9]["being_sent"]), ("O2 #1", False))

    def test_long_channel_lists_are_cut_and_say_so(self):
        listed = self.app.list_channels()
        self.assertEqual(len(listed["channels"]), 60)
        self.assertEqual(listed["matching"], 1350)

    def test_more_channels_can_be_asked_for(self):
        answer = self.app.watch_channels([9])
        self.assertEqual((answer["extra"], answer["being_sent"]), ([9], 48))
        self.assertTrue(wait_for(lambda: self.app.live_values("O2 #1")["values"]))

    def test_channel_the_firmware_does_not_know_is_refused(self):
        with self.assertRaises(agent.ToolError) as caught:
            self.app.watch_channels([99999])
        self.assertIn("99999", str(caught.exception))


@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample maps are not here")
class ChangingTablesTest(Served):
    """The tools that change the tune the ECU runs. The ECU is the simulated one."""

    def setUp(self):
        self.app = self.serve(lambda session: session.open_demo(SAMPLE))
        wait_for(lambda: self.session.frame()["values"] and self.session.frame()["slot"] is not None)

    def writes(self):
        return [c for c, _ in self.session.demo.requests if c in (513, 514)]

    def test_status_says_that_changing_is_switched_off_and_how_far_it_would_go(self):
        status = self.app.edit_status()
        self.assertFalse(status["can_change"])
        self.assertIn("switched on", status["why_not"])
        self.assertEqual((status["limits"]["level"], status["limits"]["percent_per_change"]), ("normal", 15.0))
        self.assertIn("largest", status["limits"]["how"])
        self.assertEqual((status["any_table"], status["tables"]), (True, []))
        self.assertEqual(status["changes_not_kept"], [])

    def test_change_is_refused_in_plain_words_while_it_is_switched_off(self):
        with self.assertRaises(agent.ToolError) as caught:
            self.app.change_table(42, [[0, 0]], "multiply", 1.02)
        self.assertIn("switched on", str(caught.exception))
        self.assertEqual(self.writes(), [])

    def test_switched_on_a_change_is_made_and_says_what_it_did_and_what_the_engine_was_doing(self):
        self.session.agent_allow(True)
        self.assertTrue(self.app.edit_status()["can_change"])
        done = self.app.change_table(42, [[0, 0], [0, 1]], "multiply", 1.04)
        self.assertEqual(done["cells_changed"], 2)
        first = done["changed"][0]
        self.assertEqual((first["rpm"], first["bar"], first["before"], first["after"]), (400.0, -1.0, 2.517, 2.618))
        self.assertEqual(done["table"], "Main fuel table A (by MAP)")
        self.assertIn("RPM", " ".join(done["engine_now"]))
        self.assertIn("working memory", done["note"])
        self.assertEqual(self.writes(), [513])
        self.assertEqual(len(self.app.edit_status()["changes_not_kept"]), 2)

    def test_change_beyond_the_limit_is_refused_with_the_limit_named(self):
        self.session.agent_allow(True)
        with self.assertRaises(agent.ToolError) as caught:
            self.app.change_table(42, [[0, 0]], "set", 5.0)
        self.assertIn("15 %", str(caught.exception))
        self.assertEqual(self.writes(), [])

    def test_latest_change_is_taken_back_and_everything_is_put_back(self):
        self.session.agent_allow(True)
        self.app.change_table(42, [[0, 0]], "multiply", 1.04)
        self.app.change_table(46, [[1, 1]], "add", 1.0)
        undone = self.app.undo_change()
        self.assertEqual((undone["taken_back"], undone["cells_still_changed"]), ("Main ignition table (by MAP)", 1))
        back = self.app.put_back_changes()
        self.assertEqual((back["put_back"], back["cells_still_changed"]), (["Main fuel table A (by MAP)"], 0))
        self.assertAlmostEqual(self.session.table(42)["cells"][0][0], 2.517)
        self.assertNotIn(514, self.writes())

    def test_undo_with_nothing_to_take_back_says_so(self):
        self.session.agent_allow(True)
        self.assertIsNone(self.app.undo_change()["taken_back"])

    def test_cells_are_named_by_engine_speed_and_load_and_the_answer_says_what_the_engine_is_doing(self):
        self.session.agent_allow(True)
        done = self.app.change_table(42, operation="multiply", value=1.05, rows=[400, 600], columns=[-1.0, -1.0])
        self.assertEqual((done["cells_changed"], [c["rpm"] for c in done["changed"]]), (2, [400.0, 600.0]))
        self.assertIn("RPM (rpm)", done["engine_now"])

    def test_what_the_engine_did_lately_over_a_table_comes_back_at_once(self):
        wait_for(lambda: len(self.session.unit.live.history(5.0)) > 12)
        started = time.time()
        seen = self.app.live_on_table(42, seconds=5)
        self.assertLess(time.time() - started, 1.0)
        self.assertEqual(seen["table"], "Main fuel table A (by MAP)")
        cell = seen["cells"][0]
        self.assertIn("rpm", cell)
        self.assertIn("bar", cell)
        self.assertIn("O2 Closed Loop", cell["values"])
        self.assertIn("lag", seen["note"])
        self.assertEqual(seen["bounds"]["O2 Closed Loop"], {"low": 0.6, "high": 1.3, "from": "autotune"})
        self.assertEqual(seen["bounds"]["O2 Target"]["from"], "every")
        self.assertIn("O2 Closed Loop", seen["left_out"])
        given = self.app.live_on_table(42, seconds=5, low=0.7, high=0.8)
        self.assertEqual(given["bounds"]["O2 Closed Loop"], {"low": 0.7, "high": 0.8, "from": "given"})
        self.assertEqual(self.app.live_on_table(42, seconds=5, every=True)["left_out"]["O2 Closed Loop"], 0)

    def test_status_names_the_tables_when_the_agent_is_kept_to_some(self):
        self.session.agent_allow(True, tables=[42, 46])
        status = self.app.edit_status()
        self.assertFalse(status["any_table"])
        self.assertEqual([(t["parameter"], t["title"]) for t in status["tables"]],
                         [(42, "Main fuel table A (by MAP)"), (46, "Main ignition table (by MAP)")])


@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample maps are not here")
class MapFileTest(Served):
    def setUp(self):
        self.app = self.serve(lambda session: session.open_file(SAMPLE))

    def test_status_says_it_is_a_file_without_live_values(self):
        status = self.app.status()
        self.assertEqual((status["source"], status["connected"], status["map"]["name"]), ("map file", False, "VQ35DE 60-2"))

    def test_table_is_read_from_the_file(self):
        table = self.app.read_table(46)
        self.assertEqual((table["title"], table["value_unit"]), ("Main ignition table (by MAP)", "°"))
        self.assertNotIn("engine_now", table)
        self.assertNotIn("map", table)

    def test_live_values_are_refused_with_the_reason(self):
        for ask in (self.app.live_values, lambda: self.app.sample_live(seconds=0.2)):
            with self.assertRaises(agent.ToolError) as caught:
                ask()
            self.assertIn("no ecu is connected", str(caught.exception).lower())


@unittest.skipUnless(os.path.exists(os.path.join(LOGS, TURBO)), "FT Manager's sample logs are not here")
class LogsTest(Served):
    """Logs need no ECU: a map file on its own is enough to have the app running."""

    def setUp(self):
        self.app = self.serve(lambda session: session.open_file(SAMPLE))

    def test_logs_are_listed_by_file_name(self):
        listed = self.app.list_logs()
        self.assertEqual(listed["folder"], LOGS)
        self.assertIn(TURBO, [entry["file"] for entry in listed["logs"]])
        self.assertTrue(all(entry["megabytes"] > 0.1 for entry in listed["logs"]))

    def test_log_is_summed_up_with_its_channels(self):
        log = self.app.read_log(TURBO)
        self.assertEqual((log["firmware"], log["tune"], log["recorded"]), ("2.11", "388 advanced", "2016-04-21 15:18:11"))
        self.assertAlmostEqual(log["starts_at_s"], -30.5)
        self.assertAlmostEqual(log["run"]["to_s"], 5.623)
        speed = next(c for c in log["channels"] if c["channel"] == 24)
        self.assertEqual(speed, {"channel": 24, "name": "RPM", "unit": "rpm", "kind": "analog", "every_ms": 10,
                                 "samples": 4084, "min": 544.0, "max": 7315.0})

    def test_channels_that_recorded_nothing_are_left_out_of_the_summary(self):
        self.assertTrue(all(c["samples"] > 0 for c in self.app.read_log(TURBO)["channels"]))

    def test_readings_of_a_stretch_come_thinned_and_summed_up(self):
        answer = self.app.log_readings(TURBO, [24, 1], start=0, end=5, points=40)
        speed, pressure = answer["channels"]
        self.assertEqual((speed["name"], speed["samples"], pressure["name"]), ("RPM", 501, "MAP"))
        self.assertLessEqual(len(speed["values"]), 40)
        self.assertEqual(len(speed["values"]), len(speed["seconds"]))
        self.assertTrue(speed["min"] <= speed["mean"] <= speed["max"])

    def test_engine_position_on_a_table_during_a_log(self):
        found = self.app.log_on_table(TURBO, 46, 231, start=0, end=5)
        self.assertEqual((found["table"]["title"], found["channel"]["label"], found["readings"]),
                         ("Main ignition table (by MAP)", "O2 Closed Loop", 501))
        self.assertEqual(sum(cell["readings"] + cell["left_out"] for cell in found["cells"]), 501)
        self.assertEqual(found["bounds"], {"low": 0.6, "high": 1.3, "from": "autotune"})
        self.assertEqual(found["left_out"], sum(cell["left_out"] for cell in found["cells"]))

    def test_readings_kept_over_a_table_can_be_chosen(self):
        every = self.app.log_on_table(TURBO, 46, 231, start=0, end=5, every=True)
        self.assertEqual((every["bounds"]["from"], every["left_out"]), ("every", 0))
        self.assertEqual(sum(cell["readings"] for cell in every["cells"]), 501)
        given = self.app.log_on_table(TURBO, 46, 231, start=0, end=5, low=0.8, high=0.9)
        self.assertEqual(given["bounds"], {"low": 0.8, "high": 0.9, "from": "given"})
        kept = [cell for cell in given["cells"] if cell["readings"]]
        self.assertTrue(all(0.8 <= cell["min"] <= cell["max"] <= 0.9 for cell in kept))
        self.assertEqual(self.app.log_on_table(TURBO, 46, 24, start=0, end=5)["left_out"], 0)     # engine speed
        with self.assertRaises(agent.ToolError) as caught:
            self.app.log_on_table(TURBO, 46, 231, low=1.2, high=0.8)
        self.assertIn("above the highest", str(caught.exception))

    def test_log_that_is_not_there_is_refused_in_plain_words(self):
        for ask in (lambda: self.app.read_log("nothing.ftml"), lambda: self.app.log_readings("nothing.ftml", [24]),
                    lambda: self.app.log_on_table("nothing.ftml", 46, 231)):
            with self.assertRaises(agent.ToolError) as caught:
                ask()
            self.assertIn("no log nothing.ftml", str(caught.exception))

    def test_channel_a_log_does_not_have_is_refused_in_plain_words(self):
        with self.assertRaises(agent.ToolError) as caught:
            self.app.log_readings(TURBO, [999999])
        self.assertIn("999999", str(caught.exception))

    def test_table_that_cannot_be_laid_under_a_log_says_why(self):
        with self.assertRaises(agent.ToolError) as caught:
            self.app.log_on_table(TURBO, 59, 231)
        self.assertIn("axes", str(caught.exception))


def _harness_there():
    """Whether fttune's own code reads the tune of the simulated ECU these tests use (tests/current.py)."""
    from tests import current
    return current.there()


@unittest.skipUnless(os.path.exists(SAMPLE) and _harness_there(), "the sample tune or the layout of map format 182 is not here")
class EcuLogsTest(Served):
    """The logs in a simulated ECU's own memory, read out and then read like any other log."""

    def setUp(self):
        from tests import current
        self.app = self.serve(lambda session: session.open_demo(current.path()))
        self.session.demo.memory_delay_s = 0
        wait_for(lambda: self.session.frame()["slot"] is not None)

    def test_the_newest_is_read_out_and_can_be_looked_into_at_once(self):
        listed = self.app.list_ecu_logs()
        self.assertEqual([entry["log"] for entry in listed["logs"]], [3, 2, 1])     # newest first
        self.assertEqual((listed["logs"][0]["name"], listed["logs"][0]["map_slot"], listed["logs"][0]["file"]), ("Log 3", 1, None))
        fetched = self.app.fetch_ecu_log()
        self.assertEqual((fetched["file"], fetched["read_before"]), ("Simulated ECU, log 3.ftml", False))
        self.assertEqual(fetched["read_log"]["tune"], "VQ35DE 60-2")
        self.assertIn("read from the ECU just now", fetched["tune"])
        self.assertEqual([cut["cause"] for cut in fetched["read_log"]["cuts"]], [7002])      # the rev limiter
        runs = self.app.log_readings(fetched["file"], ["cuts"])["channels"][0]["runs"]
        self.assertTrue(runs and all(run[2] == 7002 for run in runs))
        self.assertIn(24, [channel["channel"] for channel in fetched["read_log"]["channels"]])
        found = self.app.log_on_table(fetched["file"], 42, 231)
        self.assertGreater(found["readings"], 100)
        self.assertIn({"file": fetched["file"], "from_ecu": True},
                      [{key: entry[key] for key in ("file", "from_ecu")} for entry in self.app.list_logs()["logs"]])
        again = self.app.fetch_ecu_log(3)                   # read before: not read out again
        self.assertEqual((again["file"], again["read_before"]), (fetched["file"], True))

    def test_a_log_the_ecu_does_not_have_is_refused_in_plain_words(self):
        with self.assertRaises(agent.ToolError) as caught:
            self.app.fetch_ecu_log(9)
        self.assertIn("no log 9", str(caught.exception))


class NotRunningTest(unittest.TestCase):
    def test_tools_say_so_when_the_app_is_not_running(self):
        app = agent.App("http://127.0.0.1:9")
        with self.assertRaises(agent.ToolError) as caught:
            app.status()
        self.assertIn("fttune is not running", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
