"""FT Manager's own screens, menu and rules applied to a tune: what is listed, what is in use, and a page's fields."""
import json
import os
import tempfile
import unittest
import urllib.error
import urllib.request

from fttune import catalog, demo, edit, mapfile, screens
from fttune.prefs import Prefs
from fttune.server import serve
from fttune.session import Session

from tests.test_session import SAMPLE, wait_for

MAIN_MAP, IGN_MODE = "Config/EngineFlags/MainMap", "Config/EditionModeFlags/IgnTableMode"
DWELL_MODE = "Config/EngineFlags/DwellMode"
BY_TIMING = "Config/IdleFlags/IdleEnabled"          # FT Manager's "Idle by timing limits: Enabled"
TRACTION = "Config/TractionCtrlFlags/Enabled"
FUEL_MAP, FUEL_TPS, IGN_MAP, IGN_TPS, IGN_SIMPLE = 42, 44, 46, 47, 72
DWELL_MAP, DWELL_RPM = 735, 733
THERE = os.path.exists(SAMPLE) and screens.data() is not None


def rows_of(page):
    """{label: field} of a page, the fields of its blocks under "block > label"."""
    found = {}

    def walk(blocks, above=""):
        for block in blocks:
            title = block["title"] or above
            if block.get("switch"):
                found[title + " > switch"] = block["switch"]
            for row in block["rows"]:
                found[(title + " > " if title else "") + row["label"]] = row
            walk(block.get("blocks", []), title)

    walk(page["blocks"])
    return found


@unittest.skipUnless(THERE, "FT Manager's sample maps or the data read out of FT Manager are not here")
class ViewTest(unittest.TestCase):
    def setUp(self):
        self.draft = edit.Draft(mapfile.MapFile(SAMPLE))

    def view(self):
        return screens.View(self.draft.tune, self.draft.tune.compat)

    def use(self, parameter):
        view = self.view()
        return view.table_use(view.kinds[parameter])

    def test_only_one_main_ignition_table_applies_and_it_follows_the_main_map(self):
        # FT Manager shows the ignition table by MAP or the one by TPS, never both: the one the main fuel map is by
        self.assertEqual((self.draft.tune.setting(MAIN_MAP), self.draft.tune.setting(IGN_MODE)), ("MAP", "Avancado"))
        self.assertTrue(self.use(IGN_MAP)["in_use"])
        self.assertEqual(self.use(IGN_TPS), {"in_use": False, "why": "Not in use with this tune: Main map load is MAP."})
        self.assertFalse(self.use(IGN_SIMPLE)["in_use"])
        self.draft.set_setting(MAIN_MAP, "TPS", named=True)
        self.assertEqual([self.use(p)["in_use"] for p in (IGN_MAP, IGN_TPS, FUEL_MAP, FUEL_TPS)], [False, True, False, True])
        self.draft.set_setting(IGN_MODE, "Simples", named=True)
        self.assertEqual([self.use(p)["in_use"] for p in (IGN_MAP, IGN_TPS, IGN_SIMPLE)], [False, False, True])

    def test_dwell_table_in_use_is_the_one_the_dwell_mode_names(self):
        self.assertEqual(self.draft.tune.setting(DWELL_MODE), "Tensao_MAP")
        self.assertEqual([self.use(p)["in_use"] for p in (DWELL_MAP, DWELL_RPM)], [True, False])
        self.draft.set_setting(DWELL_MODE, "Tensao_RPM", named=True)
        self.assertEqual([self.use(p)["in_use"] for p in (DWELL_MAP, DWELL_RPM)], [False, True])

    def test_feature_switched_on_in_map_options_is_listed_from_then_on(self):
        view = self.view()
        self.assertIs(view.shown("nodeFuncTractionControl"), False)
        self.assertEqual(view.switch_of("nodeFuncTractionControl"), {"path": TRACTION, "on": False})
        self.assertIn("Active traction control is off", view.why_not("nodeFuncTractionControl"))
        options = rows_of(view.page("nodeConfigMapOptions", view.table_use))
        self.assertEqual((options["Other Functions > Active traction control"]["path"],
                          options["Other Functions > Active traction control"]["value"]), (TRACTION, "false"))
        self.draft.set_setting(TRACTION, "true")
        self.assertIs(self.view().shown("nodeFuncTractionControl"), True)

    def test_list_has_every_table_of_the_tune_once_under_headings_of_ours(self):
        view = self.view()
        menu = view.menu(view.table_use)
        self.assertEqual([heading["name"] for heading in menu][:5], ["Main", "Fuel", "Ignition", "Idle", "Engine"])
        listed = []

        def walk(items):
            for item in items:
                if item.get("table") is not None:
                    listed.append(item["table"])
                listed.extend(table["table"] for table in item.get("tables", []))      # the tables drawn on its page
                walk(item.get("items", []))

        for heading in menu:
            walk(heading["items"])
        self.assertEqual(sorted(listed), sorted(view.kinds))
        idle = next(heading for heading in menu if heading["name"] == "Idle")
        self.assertEqual([item["name"] for item in idle["items"]], ["Idle speed control", "Idle actuator"])

    def test_a_feature_is_one_page_with_its_small_tables_and_keeps_large_ones_as_entries(self):
        view = self.view()
        listed = {item["id"]: item for heading in view.menu(view.table_use) for item in heading["items"]}
        enrichment = listed["nodeInjFastDecayPulse"]           # FT Manager: a screen and two tables of its own
        self.assertNotIn("items", enrichment)
        self.assertEqual([(table["table"], table["off"]) for table in enrichment["tables"]], [(48, False), (49, False)])
        page = view.page("nodeInjFastDecayPulse", view.table_use)
        self.assertEqual([(table["parameter"], table["drawn"]) for table in page["tables"]], [(48, True), (49, True)])
        closed_loop = listed["nodeInjClosedLoopConfig"]         # its targets and limits on it, its 32 by 32 tables not
        self.assertEqual([table["table"] for table in closed_loop["tables"] if not table["off"]], [430, 439, 440, 452])
        self.assertEqual([item["table"] for item in closed_loop["items"]], [431, 432, 433, 434])
        self.assertEqual([item["table"] for item in listed["nodeFuncVVTI"]["items"]], [1213, 1214, 1215, 1216])
        self.assertEqual(len([item for item in listed["nodeLaunchOptionsTimeBased"]["items"] if not item["off"]]), 18)

    def test_small_features_set_up_together_are_one_page_of_parts(self):
        view = self.view()
        cooling = next(heading for heading in view.menu(view.table_use) if heading["name"] == "Cooling and pumps")
        together = cooling["items"][0]
        self.assertEqual((together["name"], together["page"], together["off"]), ("Fans and pumps", True, False))
        self.assertEqual([part["name"] for part in together["parts"] if not part["off"]], ["Thermatic fan #1", "Fuel pump"])
        self.assertEqual([table["table"] for table in together["tables"] if not table["off"]], [957])
        page = view.page(together["id"], view.table_use)
        self.assertEqual([(part["id"], part["off"]) for part in page["parts"]][:2], [("nodeFuncEletro_1", False), ("nodeFuncEletro_2", True)])
        self.assertEqual([table["parameter"] for table in page["parts"][0]["tables"] if table["drawn"]], [957])
        self.assertIsNone(view.page("our:no-such-page", view.table_use))

    def test_idle_page_is_ft_managers_screen_with_blocks_units_and_what_can_be_used(self):
        view = self.view()
        page = view.page("nodeFuncIdle", view.table_use)
        self.assertEqual((page["name"], page["heading"], page["off"]), ("Idle speed control", "Idle", False))
        rows = rows_of(page)
        switch = rows["Idle by timing limits > switch"]
        self.assertEqual((switch["path"], switch["value"]), (BY_TIMING, "false"))
        low = rows["Idle by timing limits > Minimum"]
        self.assertEqual((low["path"], low["value"], low["unit"], low["kind"]), ("Config/IdleIgnMin", "15", "°", "number"))
        self.assertEqual((low["disabled"], low["why"]), (True, "Not used while Idle by timing limits › Enabled is off."))
        self.assertEqual(low["max"], 25.0)              # never above the maximum beside it
        position = rows["Position on idle"]
        self.assertEqual((position["kind"], position["value"], [(o["label"], o["value"]) for o in position["options"]]),
                         ("choice", "false", [("Automatic", "true"), ("Fixed", "false")]))
        self.assertEqual([table["title"] for table in page["tables"] if not table["off"]],
                         ["Idle actuator position", "Post-start position", "Target idle RPM", "Post-start RPM"])
        self.draft.set_setting(BY_TIMING, "true")
        view = self.view()
        self.assertNotIn("disabled", rows_of(view.page("nodeFuncIdle", view.table_use))["Idle by timing limits > Minimum"])

    def test_idle_actuator_is_one_choice_among_ft_managers_four_and_the_rest_waits_for_it(self):
        view = self.view()
        rows = rows_of(view.page("nodeConfigIdleActuator", view.table_use))
        actuator = rows["Idle actuator"]
        self.assertEqual((actuator["path"], actuator["value"]), ("Config/IdleFlags/ActuatorType", "PWM"))
        self.assertEqual([(o["label"], o["value"]) for o in actuator["options"]],
                         [("None", "Nenhum"), ("Electronic throttle", "ETPS"), ("Stepper motor", "StepMotor"), ("PWM valve", "PWM")])
        steps = rows["Step motor model > Number of steps"]
        self.assertEqual((steps["disabled"], steps["why"], steps["unit"]), (True, "Not used while Idle actuator is PWM valve.", "steps"))
        self.assertNotIn("disabled", rows["PWM valve > Actutator frequency"])       # (FT Manager's own spelling)

    def test_rule_that_cannot_be_worked_out_decides_nothing(self):
        view = self.view()
        known, unknown = {"k": 1}, {"u": 1}
        self.assertEqual(view.settled([{"is": {"k": 0}}, {"is": known, "w": {"k": 0}}], 1), 0)     # the later one does not hold
        self.assertEqual(view.settled([{"is": {"k": 0}}, {"is": known, "w": known}], 0), 1)         # a later one counts over an earlier
        self.assertIsNone(view.settled([{"is": {"k": 0}, "w": unknown}], 1))          # it may hold or not
        self.assertEqual(view.settled([{"is": {"k": 1}, "w": unknown}], 1), 1)        # it would change nothing either way
        self.assertIsNone(view.worked({"o": "and", "a": [known, unknown]}))
        self.assertEqual(view.worked({"o": "and", "a": [{"k": 0}, unknown]}), 0)
        self.assertEqual(view.worked({"o": "or", "a": [known, unknown]}), 1)


@unittest.skipUnless(THERE, "FT Manager's sample maps or the data read out of FT Manager are not here")
class TablesAsFtManagerNamesThemTest(unittest.TestCase):
    def test_rows_columns_and_cells_are_named_with_their_units(self):
        kinds = catalog.tables(182)
        trim = kinds[1782]                              # the table the question was about: which axis is time?
        self.assertEqual((trim.title, trim.row_name, trim.column_name, trim.column_unit, trim.value_name, trim.value_unit),
                         ("Time based Individual fuel trim", "Cylinder", "Time", "s", "Percentage", "%"))
        dwell = kinds[DWELL_RPM]
        self.assertEqual((dwell.row_name, dwell.row_unit, dwell.column_name, dwell.column_unit, dwell.value_unit),
                         ("RPM", "rpm", "Volts", "V", "ms"))
        self.assertEqual((kinds[FUEL_MAP].title, kinds[FUEL_MAP].value_unit), ("Main fuel table A (by MAP)", "ms"))

    def test_no_table_is_called_by_its_internal_name(self):
        for compat in (172, 182, catalog.NEWEST):
            plain = [kind.title for kind in catalog.tables(compat).values()
                     if kind.title == catalog._words(kind.path.split("/")[-1]) and " " in kind.title and kind.title.split()[0] in ("Inj", "Ign", "Func")]
            self.assertEqual(plain, [], compat)
        self.assertEqual(catalog.tables(182)[48].title, "Acceleration enrichment pulse")
        self.assertEqual(catalog.tables(182)[375].title, "Timing table for rev launch")


@unittest.skipUnless(THERE, "FT Manager's sample maps or the data read out of FT Manager are not here")
class SessionPagesTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.prefs = Prefs(os.path.join(self.folder, "prefs.json"))
        self.session = Session(prefs=self.prefs)
        self.addCleanup(self.session.close)
        self.session.open_file(SAMPLE)

    def test_table_that_is_off_is_not_changed_unless_a_person_allowed_it(self):
        before = self.session.table(IGN_TPS)["cells"][0][0]
        with self.assertRaises(ValueError) as refused:
            self.session.edit_cell(IGN_TPS, 0, 0, before + 1)
        self.assertIn("is not in use in this tune", str(refused.exception))
        self.assertIn("Main map load is MAP", str(refused.exception))
        with self.assertRaises(ValueError):
            self.session.edit_apply(IGN_TPS, [[0, 0]], "add", 1)
        self.assertEqual(self.session.state()["edit"]["changes"], [])
        self.session.edit_cell(IGN_MAP, 0, 0, self.session.table(IGN_MAP)["cells"][0][0] + 1)      # the one in use: as ever
        self.session.set_prefs({"edit_off": True})
        self.session.edit_cell(IGN_TPS, 0, 0, before + 1)
        self.assertEqual(self.session.table(IGN_TPS)["cells"][0][0], before + 1)

    def test_state_lists_what_ft_manager_lists_and_says_what_is_off(self):
        state = self.session.state()
        self.assertEqual(state["page"], 18)
        tables = {table["parameter"]: table for table in state["tables"]}
        self.assertEqual((tables[IGN_MAP]["in_use"], tables[IGN_TPS]["in_use"]), (True, False))
        main = state["menu"][0]
        self.assertEqual(main["name"], "Main")
        self.assertEqual([(item["name"], item["off"]) for item in main["items"] if not item["off"]],
                         [("Main fuel table A (by MAP)", False), ("Main ignition table (by MAP)", False),
                          ("Features (Map options)", False)])

    def test_changing_a_setting_on_a_page_changes_what_is_listed_at_once(self):
        self.assertFalse(self.session.page("nodeFuncTractionControl") is None)
        self.assertTrue(self.session.page("nodeFuncTractionControl")["off"])
        self.session.edit_setting(TRACTION, "true")
        self.assertFalse(self.session.page("nodeFuncTractionControl")["off"])
        change = self.session.state()["edit"]["changes"][0]
        self.assertEqual((change["path"], change["label"]), (TRACTION, "Features (Map options) › Other Functions › Active traction control"))

    def test_choice_with_names_is_changed_to_one_of_fueltechs_own_names_only(self):
        self.session.edit_setting("Config/IdleFlags/ActuatorType", "StepMotor")
        self.assertEqual(self.session._shown_tune().setting("Config/IdleFlags/ActuatorType"), "StepMotor")
        with self.assertRaises(ValueError):
            self.session.edit_setting("Config/IdleFlags/ActuatorType", "Sideways")

    def test_search_leaves_out_what_is_off_unless_a_person_chose_to_find_it(self):
        found = self.session.search("main ignition")["results"]
        self.assertIn("Main ignition table (by MAP)", [result["title"] for result in found])
        self.assertNotIn("Main ignition table (by TPS)", [result["title"] for result in found])
        self.session.set_prefs({"show_off": True})
        found = {result["title"]: result for result in self.session.search("main ignition")["results"]}
        self.assertTrue(found["Main ignition table (by TPS)"]["off"])
        self.assertIn("off", found["Main ignition table (by TPS)"]["detail"])

    def test_search_finds_a_page_put_together_by_the_words_of_each_of_its_parts(self):
        found = {result["title"]: result for result in self.session.search("fuel pump")["results"]}
        self.assertEqual(found["Fans and pumps"]["go"], "#page/our:cooling-and-pumps-fans-and-pumps")
        found = {result["title"]: result for result in self.session.search("fan #1 pwm")["results"]}
        self.assertEqual(found["Fan #1 PWM by engine temperature"]["go"], "#page/our:cooling-and-pumps-fans-and-pumps/957")
        found = {result["title"]: result for result in self.session.search("deceleration fuel decay")["results"]}
        self.assertEqual(found["Deceleration fuel decay"]["go"], "#page/nodeInjFastDecayPulse/49")
        page = self.session.page("our:fuel-starting")
        self.assertEqual([part["name"] for part in page["parts"]], ["Prime pulse", "Engine start", "Post start enrichment"])

    def test_what_a_person_chose_is_kept_in_its_file(self):
        self.session.set_prefs({"show_off": True, "agent_level": "careful", "favourites": [125, 3, 125], "no_such_thing": 1,
                                "edit_off": "yes"})
        again = Prefs(self.prefs.path)
        self.assertEqual((again.get("show_off"), again.get("agent_level"), again.get("favourites"), again.get("edit_off")),
                         (True, "careful", [125, 3], False))
        self.assertNotIn("no_such_thing", again.values)

    def test_views_of_a_logs_channels_are_kept_each_name_once(self):
        self.session.set_prefs({"log_views": [
            {"name": "  Drag   pass ", "channels": [24, "206", 207, 24], "joined": [207, 999], "cuts": True},
            {"name": "drag pass", "channels": [1]},                     # a name taken before (in another case)
            {"name": "", "channels": [1]}, {"name": "broken", "channels": ["x"]}, "not a view",
            {"name": "Street", "channels": [3, 2], "cuts": False}]})
        self.assertEqual(Prefs(self.prefs.path).get("log_views"), [
            {"name": "Drag pass", "channels": [24, 206, 207], "joined": [207], "cuts": True},
            {"name": "Street", "channels": [3, 2], "joined": [], "cuts": False}])

    def test_page_and_preferences_over_http(self):
        server = serve(self.session, port=0)
        self.addCleanup(server.shutdown)
        base = "http://127.0.0.1:%d" % server.server_address[1]
        with urllib.request.urlopen(base + "/api/page?entry=nodeFuncIdle", timeout=5) as reply:
            page = json.loads(reply.read())
        self.assertEqual((page["name"], bool(page["help"])), ("Idle speed control", True))
        with self.assertRaises(urllib.error.HTTPError) as missing:
            urllib.request.urlopen(base + "/api/page?entry=nodeNoSuchThing", timeout=5)
        self.assertEqual(missing.exception.code, 404)
        request = urllib.request.Request(base + "/api/prefs", data=json.dumps({"show_off": True}).encode(),
                                         headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(request, timeout=5) as reply:
            self.assertTrue(json.loads(reply.read())["show_off"])
        with urllib.request.urlopen(base + "/api/state", timeout=5) as reply:
            self.assertTrue(json.loads(reply.read())["prefs"]["show_off"])


@unittest.skipUnless(THERE, "FT Manager's sample maps or the data read out of FT Manager are not here")
class AgentAtStartTest(unittest.TestCase):
    def session(self, **chosen):
        prefs = Prefs(None)
        prefs.update(chosen)
        session = Session(allow_writes=True, journal=tempfile.mkdtemp(), check_every_s=0.1, prefs=prefs)
        self.addCleanup(session.close)
        session.follow(lambda: demo.DemoUnit(mapfile.MapFile(SAMPLE)), "usb")
        wait_for(lambda: session.state()["connected"] and session.frame()["slot"] is not None)
        return session

    def test_agent_is_off_at_every_start_unless_a_person_chose_otherwise(self):
        agent = self.session().agent_state()
        self.assertEqual((agent["on"], agent["limits"]["level"]), (False, "normal"))

    def test_agent_is_on_with_the_chosen_limits_as_soon_as_an_ecu_is_there(self):
        agent = self.session(agent_at_start=True, agent_level="careful").agent_state()
        self.assertEqual((agent["on"], agent["limits"]["level"]), (True, "careful"))


if __name__ == "__main__":
    unittest.main()
