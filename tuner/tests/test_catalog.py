"""The catalogues of live channels and tables, generated from FT Manager's own code."""
import os
import unittest

from fttune import catalog, finding, i18n


class ChannelCatalogTest(unittest.TestCase):
    def test_the_everyday_channels_are_there_with_their_numbers_and_scaling(self):
        channels = catalog.channels(189)
        expected = {0: ("TPSIndex", 0.1), 1: ("MAPIndex", 0.001), 3: ("EngineTempIndex", 0.1), 8: ("VBatIndex", 0.01),
                    9: ("Lambda1Index", 0.001), 24: ("RPMIndex", 1.0), 25: ("InjBankAIndex", 0.01),
                    55: ("IgnAdvanceIndex", 0.1)}
        for number, (key, factor) in expected.items():
            with self.subTest(channel=key):
                self.assertEqual(channels[number].key, key)
                self.assertAlmostEqual(channels[number].factor, factor)

    def test_raw_values_are_scaled_the_way_ft_manager_scales_them(self):
        channels = catalog.channels(189)
        self.assertAlmostEqual(channels[1].value(-650), -0.65)          # manifold pressure, bar
        self.assertAlmostEqual(channels[0].value(1000), 100.0)          # throttle, %
        self.assertAlmostEqual(channels[8].value(1385), 13.85)          # battery, V

    def test_engine_speed_never_goes_negative(self):
        # FT Manager shows 0 for a raw value below zero on speed channels
        rpm = catalog.channels(189)[24]
        self.assertEqual(rpm.value(-5), 0.0)
        self.assertEqual(rpm.value(6500), 6500.0)

    def test_oldest_map_formats_scale_lambda_differently(self):
        self.assertAlmostEqual(catalog.channels(189)[9].value(950), 0.95)
        self.assertAlmostEqual(catalog.channels(126)[9].value(95), 0.95)

    def test_format_between_the_oldest_and_the_newest_scales_as_ft_manager_scales_that_format(self):
        # only formats 126 to 128 send lambda in hundredths; a format that has no rules of its own in the data
        # scales like the newest one, and is not given the rules of the last older format that has some
        for compat in (129, 150, 172, 182, 188):
            self.assertEqual(catalog.channels(compat)[231].factor, 0.001, compat)
            self.assertAlmostEqual(catalog.channels(compat)[9].value(935), 0.935, places=6, msg=compat)
        for compat in (126, 127, 128):
            self.assertEqual(catalog.channels(compat)[231].factor, 0.01, compat)

    def test_map_format_older_than_any_known_is_treated_like_the_oldest_known(self):
        self.assertEqual(catalog.channels(100)[231].factor, 0.01)

    def test_map_format_newer_than_known_is_treated_like_the_newest_known(self):
        self.assertEqual(catalog.channels(250)[1].factor, catalog.channels(189)[1].factor)

    def test_channels_have_names_a_person_can_read(self):
        channels = catalog.channels(189)
        self.assertEqual(channels[24].label, "RPM")
        self.assertEqual(channels[24].unit, "rpm")
        self.assertEqual(channels[1].unit, "bar")
        wet = next(c for c in channels.values() if c.key == "WetNitro1Index")
        self.assertEqual(wet.label, "Wet Nitro1")                       # FT Manager has no name for it: from its key

    @unittest.skipUnless(os.path.exists(i18n.FUELTECH), "FT Manager's words were not read out here")
    def test_a_channel_says_its_name_in_each_language_found_by_any(self):
        # FT Manager's names differ from language to language: the O2 target is "sonda" in Spanish, not in Portuguese
        target = catalog.channels(189)[151]
        self.assertEqual(target.names, ["O2 Target", "Sonda objetivo", "Alvo do malha fechada"])
        self.assertEqual(target.describe()["names"], target.names)
        # a channel called otherwise here than FT Manager calls it (the engine's temperature, spelled out as it spells
        # out the air's; the air's, shorter in Portuguese) is found by FT Manager's own words too
        engine, air = catalog.channels(183)[3], catalog.channels(183)[2]
        self.assertEqual((engine.key, engine.label, air.label), ("EngineTempIndex", "Engine temperature", "Air temperature"))
        self.assertEqual(engine.names, ["Engine temperature", "Temperatura del motor", "Temperatura do motor",
                                        "Engine temp.", "Temp. del motor", "Temp. Motor"])
        self.assertEqual(air.names, ["Air temperature", "Temperatura del aire", "Temperatura do ar", "Temperatura do ar na admissão"])
        found = finding.Index([finding.Thing("channel", "Alvo do malha fechada", "live value", "#live/151",
                                             names=[name for name in target.names if name != "Alvo do malha fechada"])])
        self.assertEqual([result["title"] for result in found.rank("sonda")["results"]], ["Alvo do malha fechada"])

    def test_ft_managers_standard_set_of_broadcast_channels_is_known(self):
        self.assertEqual(catalog.STANDARD_BROADCAST[:4], [0, 1, 8, 24])
        self.assertEqual(len(catalog.STANDARD_BROADCAST), 47)
        self.assertTrue(set(catalog.STANDARD_BROADCAST) <= set(catalog.channels(189)))


class TableCatalogTest(unittest.TestCase):
    def test_main_tables_have_their_parameter_numbers_and_scaling(self):
        tables = catalog.tables(189)
        fuel, spark = tables[42], tables[46]
        self.assertEqual((fuel.key, fuel.path), ("Inj_Main_MAP_TableA", "InjTables/Inj_MainMap_A_Table"))
        self.assertEqual((fuel.row_scale, fuel.column_scale, fuel.value_scale), (1, 1000, 1000))
        self.assertEqual((spark.path, spark.value_scale), ("IgnTables/Ign_MainMap_Table", 10))

    def test_newest_map_format_has_360_tables_and_older_ones_fewer(self):
        self.assertEqual(len(catalog.tables(189)), 360)
        self.assertEqual(len(catalog.tables(170)), 252)
        self.assertEqual(len(catalog.tables(126)), 89)

    def test_main_tables_say_which_live_channels_run_along_their_axes(self):
        tables = catalog.tables(189)
        self.assertEqual((tables[42].row_channel, tables[42].column_channel), (24, 1))      # rpm by manifold pressure
        self.assertEqual((tables[44].row_channel, tables[44].column_channel), (24, 0))      # rpm by throttle
        self.assertEqual(tables[42].value_unit, "ms")
        self.assertEqual(tables[46].value_unit, "°")

    def test_tables_without_a_hand_written_title_get_one_from_their_name(self):
        table = catalog.tables(189)[42]
        self.assertEqual(table.title, "Main fuel table A (by MAP)")
        other = next(t for t in catalog.tables(189).values() if t.key == "Inj_Lambda_Time_Tbl")
        self.assertEqual(other.title, "Aux by time (2-step)")       # what FT Manager calls the entry of its menu that shows it
        grid = next(t for t in catalog.tables(189).values() if t.key == "Inj_FastInjectPulse_Table")
        self.assertEqual(grid.title, "Acceleration enrichment pulse")       # shown in a grid of a screen only: a title of ours


class TableNamesTest(unittest.TestCase):
    """A table is called what FT Manager calls the screen that shows it (generated from its code)."""

    def setUp(self):
        self.tables = catalog.tables(catalog.NEWEST)
        self.by_key = {table.key: table for table in self.tables.values()}

    def test_table_carries_the_name_of_ft_managers_screen_for_it(self):
        self.assertEqual(self.tables[61].title, "MAP auxiliary compensation")
        self.assertEqual(self.by_key["Tbl_TractionCtrl_TPS_Time_1"].title, "Time based slip target table #1")
        self.assertEqual(self.by_key["WMI_Pwm_LambdaTarget_Tbl"].title, "PWM Compensation by O2 target")

    def test_tables_one_screen_shows_either_of_are_told_apart_by_what_differs_in_them(self):
        self.assertEqual(self.tables[430].title, "O2 closed loop target table (by MAP)")
        self.assertEqual(self.tables[439].title, "O2 closed loop target table (by TPS)")
        self.assertEqual(self.by_key["Ign_Aux_TPS_Table"].title, "TPS auxiliary compensation")
        self.assertEqual(self.by_key["Ign_Aux_TPS_Table_Legacy"].title, "TPS auxiliary compensation (simple mode)")
        self.assertEqual(self.by_key["Idle_Target_Pos_ETC_Table"].title, "Idle actuator position (electronic throttle)")

    def test_no_two_tables_of_one_feature_have_the_same_title(self):
        seen = {}
        for table in self.tables.values():
            self.assertNotIn((table.bundle, table.title), seen, table.key)
            seen[(table.bundle, table.title)] = table.key

    def test_main_tables_keep_their_plain_titles(self):
        self.assertEqual(self.tables[42].title, "Main fuel table A (by MAP)")
        self.assertEqual(self.tables[46].title, "Main ignition table (by MAP)")

    def test_table_is_called_after_the_entry_of_ft_managers_menu_that_shows_it(self):
        self.assertEqual(self.by_key["Inj_Lambda_Time_Tbl"].title, "Aux by time (2-step)")
        self.assertEqual(self.by_key["Two_Step_Spool_Table"].title, "Timing table for rev launch")

    def test_older_map_formats_get_the_same_names(self):
        self.assertEqual(catalog.tables(172)[61].title, "MAP auxiliary compensation")


class ChannelUnitsTest(unittest.TestCase):
    """Units of live channels are the ones FT Manager's own screens write (generated), never guessed from a name."""

    def setUp(self):
        self.by_key = {channel.key: channel for channel in catalog.channels(catalog.NEWEST).values()}

    def test_unit_is_the_one_ft_manager_writes_beside_the_channel(self):
        for key, unit in (("MAPIndex", "bar"), ("TPSIndex", "%"), ("VBatIndex", "V"), ("InjBankAIndex", "ms"),
                          ("LambdaMF_Index", "\u03bb"), ("NitroPressureIndex", "psi"), ("DeltaTPS_Index", "%/s"),
                          ("Nitro_RetardRPMIndex", "\u00b0"), ("O2NanoPro_Resistence_Index", "Ohm"),
                          ("CamSyncAngleIndex", "\u00b0 BTDC")):
            self.assertEqual(self.by_key[key].unit, unit, key)

    def test_ft_managers_odd_spellings_are_written_the_usual_way(self):
        for key, unit in (("EngineTempIndex", "\u00b0C"), ("RPMIndex", "rpm"), ("ExtIgn_Discharge_1Index", "\u00b5s"),
                          ("MAF_input_Hz_Index", "Hz"), ("HbridgeFB1Index", "A"), ("EngineTorque_Index", "Nm"),
                          ("Flow_PumpA_Index", "L/min"), ("Fuel_EthanolPerc_Index", "%")):
            self.assertEqual(self.by_key[key].unit, unit, key)

    def test_channel_ft_manager_gives_no_unit_has_none_whatever_its_name_suggests(self):
        for key in ("RPMBasedOut_Digital_Index", "CPUTempIndex", "ActualGearIndex", "AdvancedDiag_LostPulse"):
            self.assertEqual(self.by_key[key].unit, "", key)

    def test_most_channels_have_a_unit(self):
        self.assertGreater(len([channel for channel in self.by_key.values() if channel.unit]), 780)


class LooseTableUnitsTest(unittest.TestCase):
    """Units of tables other than the six main ones, where they were read off FT Manager's own screen for the table."""

    def test_cold_start_auxiliary_is_seconds_over_engine_temperature(self):
        table = catalog.tables(catalog.NEWEST)[863]
        self.assertEqual((table.column_unit, table.value_unit), ("\u00b0C", "s"))

    def test_units_are_the_ones_ft_manager_gives_the_tables_rows_columns_and_cells(self):
        table = next(t for t in catalog.tables(catalog.NEWEST).values() if t.key == "Inj_Aux_EngineTemp_Table")
        self.assertEqual((table.row_unit, table.column_unit, table.value_unit), ("", "\u00b0C", "%"))
        self.assertEqual((table.column_name, table.value_name), ("Temperature", "Percentage"))

    def test_table_ft_manager_shows_as_fields_of_a_screen_has_the_units_of_those_fields(self):
        # the pump shot: FT Manager's screen shows it as "Inj. time [ms] for [RPM]", never as a table
        table = next(t for t in catalog.tables(catalog.NEWEST).values() if t.key == "Inj_FastInjectPulse_Table")
        self.assertEqual((table.row_unit, table.column_unit, table.value_unit), ("\u00b0C", "rpm", "ms"))
        self.assertEqual((table.column_name, table.value_name), ("RPM", "Injection time"))

    def test_every_table_says_what_its_columns_and_cells_are(self):
        # each has a unit, or a name where the thing has none (a stage, a colour code, a gain)
        nowhere = {"EV_TorquePWMOut_Table"}         # FT Manager shows it on no screen: nothing is known of it
        for table in catalog.tables(catalog.NEWEST).values():
            if table.key not in nowhere:
                self.assertTrue(table.column_unit or table.column_name, table.key)
                self.assertTrue(table.value_unit or table.value_name, table.key)


class FuelTechNamesTest(unittest.TestCase):
    """Names come from FT Manager's own English texts where it has one."""

    def setUp(self):
        self.channels = catalog.channels(catalog.NEWEST)
        self.by_key = {channel.key: channel for channel in self.channels.values()}

    def test_channels_carry_the_names_ft_manager_shows(self):
        self.assertEqual([self.channels[number].label for number in (catalog.RPM, catalog.MAP, catalog.TPS)],
                         ["RPM", "MAP", "TPS"])
        self.assertEqual(self.by_key["TractionCtrl_SlipError_Index"].label, "Traction control - Slip error")
        self.assertEqual(self.by_key["VBatIndex"].label, "Battery voltage")

    def test_channel_ft_manager_has_no_name_for_keeps_its_internal_one(self):
        unnamed = [c for c in self.channels.values() if c.key not in catalog.fueltech_names()["channels"]]
        self.assertEqual(len(unnamed), 72)
        self.assertTrue(all(c.label for c in unnamed))

    def test_units_survive_the_change_of_names(self):
        self.assertEqual((self.channels[catalog.RPM].unit, self.channels[catalog.MAP].unit, self.by_key["VBatIndex"].unit),
                         ("rpm", "bar", "V"))

    def test_channel_says_whether_ft_manager_would_show_it(self):
        self.assertFalse(self.channels[catalog.RPM].hidden)
        self.assertTrue(self.by_key["CPUTempIndex"].hidden)
        self.assertTrue(self.by_key["CPUTempIndex"].describe()["hidden"])
        self.assertEqual(sum(1 for c in self.channels.values() if c.hidden), 367)


class BundlesTest(unittest.TestCase):
    """Tables grouped the way FT Manager's menu groups them."""

    def setUp(self):
        self.tables = catalog.tables(catalog.NEWEST)
        self.by_key = {kind.key: kind for kind in self.tables.values()}

    def test_table_belongs_to_a_menu_item_and_that_to_a_menu(self):
        main = self.tables[42]
        self.assertEqual((main.bundle, main.bundle_name, main.group_name),
                         ("SEC_ITEM_MAPINJ_MAIN", "Main fuel injection table", "Injection"))
        self.assertFalse(main.placed_by_name)

    def test_traction_control_tables_are_one_bundle(self):
        traction = [kind for kind in self.tables.values() if kind.bundle == "SEC_ITEM_ADJCMP_TRACTIONCTRL"]
        self.assertEqual(len(traction), 18)
        self.assertEqual({(kind.bundle_name, kind.group_name) for kind in traction},
                         {("Active traction control", "Other Functions")})

    def test_tables_ft_manager_leaves_out_of_its_list_are_placed_by_their_name(self):
        for key, bundle, name in (("Inj_Main_MAP_TableA_Legacy", "SEC_ITEM_MAPINJ_MAIN", "Main fuel injection table"),
                                  ("Inj_ProN_TableA", "SEC_ITEM_ADJCMP_PRONITRO", "Pro-Nitrous"),
                                  ("Wheelie_Height_Tmr_Cut_Table", "SEC_ITEM_ADJCMP_WHEELIE", "Wheelie control"),
                                  ("DrvShf_TmrRetRPM_Sup_Tbl", "SEC_ITEM_ADJCMP_TMRBASED", "Time based compensations")):
            kind = self.by_key[key]
            self.assertEqual((kind.bundle, kind.bundle_name, kind.placed_by_name), (bundle, name, True), key)
        self.assertEqual(self.by_key["Inj_ProN_TableA"].group_name, "Drag Race Features")

    def test_only_one_table_is_left_without_a_bundle(self):
        loose = [kind.key for kind in self.tables.values() if kind.bundle is None]
        self.assertEqual(loose, ["Ign_Duration_Rpm_Map_Table"])
        self.assertEqual((self.by_key[loose[0]].bundle_name, self.by_key[loose[0]].group_name), ("Not grouped", "Other"))

    def test_placing_by_name_only_uses_menu_items_ft_manager_has(self):
        items = catalog.fueltech_names()["menu_items"]
        for pattern, item in catalog.PLACED_BY_NAME:
            self.assertIn(item, items, pattern)

    def test_groups_come_in_ft_managers_menu_order(self):
        self.assertEqual(catalog.group_order()[:4], ["Injection", "Ignition", "Other Functions", "Drag Race Features"])


class FuelTechHelpTest(unittest.TestCase):
    """FT Manager's own help page for a feature, kept as plain text."""

    def test_feature_has_ft_managers_help_text(self):
        text = catalog.fueltech_help("SEC_ITEM_ADJCMP_TRACTIONCTRL")
        self.assertTrue(text.startswith("Active Traction Control"))
        self.assertIn("wheel speed difference", text)
        self.assertNotIn("<", text)

    def test_feature_without_a_help_page_has_none(self):
        self.assertIsNone(catalog.fueltech_help("SEC_ITEM_NO_SUCH_THING"))

    def test_most_features_with_tables_have_one(self):
        bundles = {kind.bundle for kind in catalog.tables(catalog.NEWEST).values() if kind.bundle}
        with_help = [bundle for bundle in bundles if catalog.fueltech_help(bundle)]
        self.assertGreater(len(with_help), len(bundles) * 0.6)


class NewestFormatTest(unittest.TestCase):
    def test_the_newest_format_named_in_code_is_the_one_the_generated_lists_are_for(self):
        import json
        import os
        for name in ("measures.json", "tables.json"):
            with open(os.path.join(catalog.DATA, name)) as fh:
                self.assertEqual(json.load(fh)["newest_format"], catalog.NEWEST, name)


if __name__ == "__main__":
    unittest.main()
