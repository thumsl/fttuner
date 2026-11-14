"""Which features of a tune are switched on, and which tables are in use, read from the tune's settings."""
import os
import unittest

from fttune import catalog, features, mapfile

SAMPLE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                      "installer-payload", "C:", "Fueltech", "_SAMPLE START MAPS", "Import Drag Race",
                      "FT550 VQ35DE 60-2 VVT.ftm")
TRACTION, CLOSED_LOOP, NITROUS, TIME_BASED = ("SEC_ITEM_ADJCMP_TRACTIONCTRL", "SEC_ITEM_MAPINJ_LAMBDACLOSEDLOOP",
                                              "SEC_ITEM_ADJCMP_NOXCTRL", "SEC_ITEM_ADJCMP_TMRBASED")


class Settings:
    """A stand-in tune that holds just the settings a test is about."""

    def __init__(self, **values):
        self.values = {path.replace("__", "/"): value for path, value in values.items()}

    def setting(self, path):
        return self.values.get(path)


class SwitchRulesTest(unittest.TestCase):
    def test_feature_is_off_when_its_switch_says_false(self):
        state = features.feature(Settings(Config__TractionCtrlFlags__Enabled="false"), TRACTION)
        self.assertEqual(state, {"on": False, "settings": [{"setting": "TractionCtrlFlags › Enabled", "value": "false"}]})

    def test_feature_is_on_when_its_switch_says_true(self):
        self.assertTrue(features.feature(Settings(Config__TractionCtrlFlags__Enabled="true"), TRACTION)["on"])

    def test_mode_setting_means_on_unless_it_says_disabled(self):
        self.assertFalse(features.feature(Settings(Config__AuxOutFlags__NITRO_Mode="Disabled"), NITROUS)["on"])
        self.assertTrue(features.feature(Settings(Config__AuxOutFlags__NITRO_Mode="RPM"), NITROUS)["on"])

    def test_feature_with_several_switches_is_on_if_any_of_them_is(self):
        off = dict.fromkeys(("Config__AuxOutFlags__TimeBasedRetard_EN", "Config__AuxOutFlags__TimeBasedEnrich_EN",
                             "Config__AuxOutFlags__CrankShaftTimeBasedRetard_EN",
                             "Config__AuxOutFlags__DriveShaftTimeBasedRetard_EN",
                             "Config__AuxOutFlags__DriveShaftTimeBasedRevLimiter_EN"), "false")
        self.assertFalse(features.feature(Settings(**off), TIME_BASED)["on"])
        self.assertTrue(features.feature(Settings(**dict(off, Config__AuxOutFlags__TimeBasedEnrich_EN="true")), TIME_BASED)["on"])

    def test_feature_whose_switch_the_tune_does_not_hold_is_unknown(self):
        self.assertIsNone(features.feature(Settings(), TRACTION))

    def test_feature_without_a_rule_is_unknown(self):
        self.assertIsNone(features.feature(Settings(Config__TractionCtrlFlags__Enabled="true"), "SEC_ITEM_MAPINJ_ENGINETEMP"))

    def test_every_rule_is_about_a_menu_item_ft_manager_has(self):
        items = catalog.fueltech_names()["menu_items"]
        for item in features.SWITCHES:
            self.assertIn(item, items)


@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample maps are not here")
class SampleMapTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tune = mapfile.MapFile(SAMPLE)
        cls.kinds = catalog.tables(cls.tune.compat)
        cls.by_key = {kind.key: kind for kind in cls.kinds.values()}

    def test_setting_is_read_by_its_place_in_the_file(self):
        self.assertEqual(self.tune.setting("Config/TractionCtrlFlags/Enabled"), "false")
        self.assertEqual(self.tune.setting("Config/EngineFlags/MainMap"), "MAP")
        self.assertIsNone(self.tune.setting("Config/NoSuchThing/Enabled"))

    def test_every_switch_a_rule_names_exists_in_a_real_map_file(self):
        for path in features.every_setting_named():
            self.assertIsNotNone(self.tune.setting(path), path)

    def test_traction_control_is_off_in_this_tune_and_closed_loop_is_on(self):
        self.assertFalse(features.feature(self.tune, TRACTION)["on"])
        self.assertTrue(features.feature(self.tune, CLOSED_LOOP)["on"])

    def test_table_of_a_feature_that_is_off_is_not_in_use_and_says_why(self):
        state = features.table(self.tune, self.by_key["Tbl_TractionCtrl_TPS_Time_1"])
        self.assertFalse(state["in_use"])
        self.assertEqual(state["why"], "Active traction control is switched off in this tune (TractionCtrlFlags › Enabled is false).")

    def test_main_fuel_table_by_throttle_is_not_in_use_when_the_tune_works_by_pressure(self):
        self.assertTrue(features.table(self.tune, self.kinds[42])["in_use"])
        by_throttle = features.table(self.tune, self.kinds[44])
        self.assertFalse(by_throttle["in_use"])
        self.assertIn("EngineFlags › MainMap is MAP", by_throttle["why"])

    def test_second_bank_tables_are_not_in_use_when_that_bank_is_off(self):
        second = features.table(self.tune, self.kinds[43])
        self.assertFalse(second["in_use"])
        self.assertIn("BankB_Enabled is false", second["why"])

    def test_simple_mode_tables_are_not_in_use_in_advanced_mode(self):
        legacy = features.table(self.tune, self.by_key["Inj_Main_MAP_TableA_Legacy"])
        self.assertFalse(legacy["in_use"])
        self.assertIn("InjTableMode is Avancado", legacy["why"])

    def test_nothing_is_claimed_about_a_table_no_rule_covers(self):
        self.assertIsNone(features.table(self.tune, self.by_key["Inj_Aux_EngineTemp_Table"]))

    def test_settings_of_a_feature_are_listed_with_their_values(self):
        listed = features.settings(self.tune, TRACTION)
        names = [entry["setting"] for entry in listed]
        self.assertIn("TractionCtrlFlags › Enabled", names)
        self.assertEqual(next(e["value"] for e in listed if e["setting"] == "TractionCtrlFlags › Control_Mode"), "Speed_TPS")
        self.assertGreater(len(listed), 20)

    def test_setting_that_is_a_list_of_numbers_is_shown_as_one_setting(self):
        listed = {entry["setting"]: entry["value"] for entry in features.settings(self.tune, TRACTION)}
        self.assertIn("TractionCtrl_Analog_Levels", listed)
        self.assertGreater(listed["TractionCtrl_Analog_Levels"].count(","), 2)
        self.assertFalse(any(name.endswith("double") for name in listed))

    def test_switch_of_a_feature_carries_a_readable_label_beside_its_stored_name(self):
        first = features.settings(self.tune, "SEC_ITEM_ADJCMP_HARDCUT")[0]
        self.assertEqual((first["label"], first["setting"]), ("Rev limiter enabled", "EngineFlags › HardCut_Enabled"))
        self.assertEqual(features.settings(self.tune, TRACTION)[0]["label"], "Active traction control enabled")
        labels = [entry.get("label") for entry in features.settings(self.tune, TIME_BASED)]
        self.assertIn("Time based enrichment enabled", labels)
        self.assertEqual(features.settings(self.tune, NITROUS)[0]["label"], "Progressive nitrous control #1 mode")

    def test_setting_nobody_has_named_yet_has_no_label(self):
        plain = next(e for e in features.settings(self.tune, TRACTION) if e["setting"] == "TractionCtrl_RPM_Min")
        self.assertNotIn("label", plain)

    def test_idle_settings_are_gathered_from_everywhere_they_are_kept(self):
        names = [entry["setting"] for entry in features.settings(self.tune, "SEC_ITEM_ADJCMP_IDLECTRL")]
        self.assertIn("IdleFlags › IdleEnabled", names)
        self.assertIn("IdlePWMFrequency", names)
        self.assertNotIn("TractionCtrlFlags › Enabled", names)

    def test_features_that_are_off_come_last_in_their_menu(self):
        listed = features.bundles(self.tune.compat, self.tune)
        for menu in {f["group"] for f in listed}:
            off = [f["on"] is False for f in listed if f["group"] == menu]
            self.assertEqual(off, sorted(off), menu)

    def test_feature_says_whether_it_has_settings_to_show(self):
        named = {f["name"]: f for f in features.bundles(self.tune.compat, self.tune)}
        self.assertTrue(named["Active traction control"]["settings"])
        self.assertFalse(named["Engine temperature compensation"]["settings"])
        self.assertFalse(any(f["settings"] for f in features.bundles(self.tune.compat)))     # no tune, no settings

    def test_feature_with_no_settings_known_has_an_empty_list(self):
        self.assertEqual(features.settings(self.tune, "SEC_ITEM_MAPINJ_ENGINETEMP"), [])


if __name__ == "__main__":
    unittest.main()
