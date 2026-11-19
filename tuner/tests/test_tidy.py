"""FT Manager's own conduct around its converters: before a write, after a read, and on loading an older tune file.

Each rule is tried on a small tune made here, so that these run anywhere. Where FuelTech's own code can be run, the
rules are also compared with it on FT Manager's sample tunes and on the owner's tune (from a log read out of the car's
ECU), where those are on this computer.
"""
import glob
import os
import shutil
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

from fttune import edit, mapfile, tidy

TUNER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TUNER)
SAMPLES = os.path.join(ROOT, "installer-payload", "C:", "Fueltech")
OWNER_LOGS = os.path.join(ROOT.split(os.sep + os.path.join(".claude", "worktrees"))[0], "tuner", "logs")
sys.path.insert(0, os.path.join(TUNER, "tools"))
sys.path.insert(0, os.path.join(ROOT, "flasher"))
import fueltech                                                      # noqa: E402


# ---- a small tune made by hand ---------------------------------------------------------------------------------------

def _put(root, path, text=None):
    node = root
    for name in path.split("/"):
        found = node.find(name)
        node = found if found is not None else ET.SubElement(node, name)
    if text is not None:
        node.text = text
    return node


def _list(root, path, tag, values):
    holder = _put(root, path)
    holder.clear()
    for value in values:
        ET.SubElement(holder, tag).text = value
    return holder


def _table(root, path, rows, columns, value=lambda r, c: 0.0):
    node = _put(root, path)
    node.clear()
    _list(node, "Linhas", "double", [tidy._net(r) for r in rows])
    _list(node, "Colunas", "double", [tidy._net(c) for c in columns])
    holder = ET.SubElement(node, "Tabela")
    for r in rows:
        item = ET.SubElement(holder, "Item")
        ET.SubElement(ET.SubElement(item, "Key"), "double").text = tidy._net(r)
        cells = ET.SubElement(ET.SubElement(item, "Value"), "SerializableDictionaryOfDoubleDouble")
        for c in columns:
            cell = ET.SubElement(cells, "Item")
            ET.SubElement(ET.SubElement(cell, "Key"), "double").text = tidy._net(c)
            ET.SubElement(ET.SubElement(cell, "Value"), "double").text = tidy._net(value(r, c))


def _keyed(root, path, key, item, count, fields):
    holder = _put(root, path)
    holder.clear()
    for number in range(count):
        entry = ET.SubElement(holder, "Item")
        ET.SubElement(ET.SubElement(entry, "Key"), key).text = str(number)
        thing = ET.SubElement(ET.SubElement(entry, "Value"), item)
        for name, value in fields:
            ET.SubElement(thing, name).text = value


def _items(root, path, item, count, fields):
    holder = _put(root, path)
    holder.clear()
    for _ in range(count):
        thing = ET.SubElement(holder, item)
        for name, value in fields:
            ET.SubElement(thing, name).text = value


def made(compat=182, product=550, cylinders=4, gears=5, stages=6, version=137, **settings):
    """A tune of an FT550 holding every place FT Manager's rules use, all of it plain: sequential injection, nothing
    on, every table fitted to the engine. ``settings`` {place: text} are put in last."""
    root = ET.Element("Adjust")
    head = (("AdjustVersion", str(version)), ("Index", "0"), ("Versao_COMPAT", str(compat)), ("Versao_GERAL", "53100"),
            ("Versao_ECU", "53100"), ("Versao_UI", "53100"), ("Boot_ECU", "198"), ("Boot_UI", "198"), ("ProductVar", "0"),
            ("Language", "1"), ("Hard_Ver_ECU", "3"), ("Hard_Ver_UI", "3"), ("SERIAL", "x"), ("FW_VERSION_FIRST", "53100"),
            ("FW_VERSION_CONV", "53100"), ("FW_VERSION_BETA", "65535"), ("FW_VERSION_FACTDEF", "53100"),
            ("FT_CLASS", "FT6_CLASS" if product >= 600 else "FT55_CLASS"), ("ProductID", str(product)), ("Name", "made"))
    for name, text in head:
        _put(root, name, text)
    config = (("NoCilindros", str(cylinders)), ("BankAOutNum", str(cylinders)), ("BankBOutNum", str(cylinders)),
              ("EngineFlags/BankA_Mode", "Sequencial"), ("EngineFlags/BankB_Mode", "Sequencial"),
              ("EngineFlags/BankA_Enabled", "true"), ("EngineFlags/BankB_Enabled", "false"),
              ("EngineFlags/WastedSpark", "Perdida"), ("EngineFlags/Coil", "Single"),
              ("EngineFlags/HardCut_Enabled", "false"), ("EngineFlags/HardCut_ValueMode", "Tabela"),
              ("IdleFlags/ActuatorType", "Nenhum"), ("IdleFlags/IdleActuatorInvertOutput", "false"),
              ("IdleFlags/IdleEnabled", "false"), ("AuxOutFlags7/StepMotorModel", "Unipolar"), ("IdlePWMFrequency", "100"),
              ("GearQtde", str(gears)), ("MaxRPM", "9000"), ("HardCutRPM", "8000"), ("IgnitionMaxCutLevel", "50"),
              ("IgnitionMaxCutRange", "100"), ("TractionCtrlFlags/Enabled", "true"),
              ("AuxOutFlags2/GearController_EN", "false"), ("AuxOutFlags3/GearController_SensorType", "Analog"),
              ("Gearchgmngr_Flags/Enabled", "false"), ("Gearchgmngr_Flags/Mode", "Analog"),
              ("ProNitro_Stages", str(stages)), ("ProNitroFlags/OutputMode", "Normal"),
              ("AuxOutFlags7/AutoGearBox_InterGears_EN", "false"), ("AutoGearboxFlags/Enabled", "false"),
              ("Blip_Act_Delay", "0.05"), ("AutoGearBox_V2_Flags", "0"), ("AutoGearBox_V2_Adaptive_Threshold", "0"),
              ("AutoGearBox_V2_Adaptive_Min_RPM", "0"), ("AutoGearBox_V2_KissPoint_Debounce", "0"),
              ("AutoGearBox_V2_HoldRamp_ON_Rate", "0"), ("AutoGearBox_V2_HoldRamp_OFF_Rate", "0"),
              ("AutoGearBox_V2_DriverLin_Min", "0"), ("AutoGearBox_V2_DriverLin_Max", "0"), ("AuxOutFlags4/GPS_En", "true"),
              ("WheelFlags/FrontDataSource", "GPS"), ("WheelFlags/RearDataSource", "WhiteWire"),
              ("AuxOutFlags2/TwoStep_Launch_Delay_EN", "true")) + tuple((path, "true") for path in tidy._DRAG_OFF[1:])
    for path, text in config:
        _put(root, "Config/" + path, text)
    _list(root, "Config/GearCtrl_Cut_Ign", "double", ["-40"] * 5)
    cyl = [float(n) for n in range(1, cylinders + 1)]
    for path in tidy._CYLINDER_TRIMS:
        if path != "InjTables/Inj_ProNitroCylinder_Table":
            _table(root, path, [1000.0, 2000.0], cyl)
    stage = [float(n) for n in range(1, stages + 1)]
    for path, along in tidy._NITROUS_STAGES:
        if path == "InjTables/Inj_ProNitroCylinder_Table":
            _table(root, path, stage, cyl)
        elif along == "rows":
            _table(root, path, stage, [0.0, 100.0])
        else:
            _table(root, path, [0.0], stage)
    gear = lambda n: [float(g) for g in range(1, n + 1)]
    for path, count in (("Func_GearChangeEnrichment_NEW_Table", gears - 1), ("Gear_Change_Retard_NEW_Table", gears - 1),
                        ("Func_GearEnrich_NEW_Table", gears), ("Func_GearRetard_NEW_Table", gears),
                        ("AutoGearbox_GearChange_Table", (gears - 1) * 2), ("AutoGearbox_LinePress_Table", gears),
                        ("AutoGearbox_LinePress_ChangeTrim_Table", gears), ("Lockup_Table", gears * 2),
                        ("ALS_Opening_Table", gears)):
        _table(root, "FuncTables/" + path, gear(count), [0.0, 50.0])
    _table(root, "FuncTables/HardCut_Gear_Table", [0.0], gear(gears), lambda r, c: 9000.0)
    for number in range(1, 21):
        sensor = "IOSensors/Config_In_%d" % number
        for name, value in tidy._FRESH_INPUT:
            _put(root, sensor + "/" + name, value if isinstance(value, str) else tidy._net(value))
        _put(root, sensor + "/LineaTable/Tabela")
    for path in tidy._OUTPUTS:
        for name, text in (("OutputFunction", "Nenhum"), ("OutputMode", "GPIO_Normal"), ("PWMTimeBase", "0")):
            _put(root, path + "/" + name, text)
    _put(root, "Datalogger/ChannelCount", "2")
    channels = _put(root, "Datalogger/Channels")
    for measure in ("RPMIndex", "TPSIndex"):
        item = ET.SubElement(channels, "DataloggerChannelItem")
        ET.SubElement(item, "ChannelID").text = measure
        ET.SubElement(item, "ChannelDivClock").text = "10"
    shown = _put(root, "Datalogger/FTManagerChannels")
    for measure in ("RPMIndex", "TPSIndex"):
        item = ET.SubElement(shown, "FTManagerChannelConfig")
        for name, text in (("ChannelID", measure), ("Enable", "true"), ("Smooth", "1"), ("Group", "0"),
                           ("MaxValue", "100"), ("MinValue", "0")):
            ET.SubElement(item, name).text = text
    for path in tidy._DASHES:
        holder = _put(root, path)
        item = ET.SubElement(holder, "InterfaceDashItem")
        for name, text in (("DashItem", "DASH_ITEM_MAP"), ("ExibMin", "0"), ("ExibMax", "100"), ("AlarmMin", "0"),
                           ("AlarmMax", "100")):
            ET.SubElement(item, name).text = text
    solenoids = [(name, "false") for name in tidy._SOLENOIDS]
    for path, count in (("Config/AutoGearboxOut_Interm_Map_Up/Items", 23), ("Config/AutoGearboxOut_Interm_Map_Down/Items", 23),
                        ("Config/AutoGearboxOut_Map_Up/Items", 13), ("Config/AutoGearboxOut_Map_Down/Items", 13),
                        ("Config/AutoGearboxOut_Interm_Map_Up_Full/Items", 25),
                        ("Config/AutoGearboxOut_Interm_Map_Dn_Full/Items", 25)):
        _items(root, path, "AutoGearboxOutMapItem", count, solenoids)
    _items(root, tidy._GEARBOX_V1, "AutoGearBox_Gear_Config_TableItem", 13,
           list(zip(tidy._GEAR_CONFIG_FIELDS, ["0"] * 8 + ["100"] * 6)))
    _items(root, tidy._GEARBOX_V2, "AutoGearBox_V2_Gear_Config_TableItem", 13,
           [(name, "100" if "PWM" in name else "0") for name in sorted(set(new for new, _ in tidy._GEARBOX_V2_TO_V1))] +
           [(name, "0") for name in ("ON_PreCharge_LowLoad", "ON_PreCharge_HighLoad", "OFF_PreCharge_LowLoad",
                                     "OFF_PreCharge_HighLoad", "Dn_Hold_ON_PWM", "Dn_Final_PWM", "Dn_Hold_OFF_PWM",
                                     "Up_PreCharge_ON_PWM", "Up_PreCharge_OFF_PWM", "Dn_PreCharge_ON_PWM",
                                     "Dn_PreCharge_OFF_PWM")])
    _keyed(root, "Config/AutoGearBox_Timers_Table/Tbl", "int", "AutoGearBox_Timer_TableItem", 31,
           [(name, "0") for name in ("TPS_1", "TPS_2", "TPS_3", "TPS_4")])
    _keyed(root, "Config/AutoGearBox_Pwm_Table/Table", "int", "AutoGearBox_Pwm_TableItem", 13,
           list(zip(tidy._PWM_FIELDS, ["0"] * 10 + ["100"] * 10)))
    for side in ("Dn", "Up"):
        _keyed(root, "Config/AutoGearBox_GearShift_Config_%s_Table/Table" % side, "int",
               "AutoGearBox_GearShift_Config_TableItem", 10, [(name, "0") for name in tidy._SHIFT_PWM])
    _put(root, "Config/Blip_Delay_Table/Tbl")
    _list(root, "Config/ProNitroFlags/StageInjBank", "ProNitroStageInjBankEnum", ["BankA"] * 6)
    for path, text in settings.items():
        _put(root, path, text)
    return mapfile.MapFile("made.ftm", text=ET.tostring(root))


def status(compat=182, product=550, variation=0):
    """An ECU's answer about itself."""
    two = lambda v: int(v).to_bytes(2, "big")
    return (two(compat) + two(53100) * 3 + two(198) * 2 + two(product) + two(1) + two(3) * 2 + b"0" * 17 + two(variation) +
            two(1) + bytes(8) + bytes([0]) + two(53100) * 2 + two(65535) + two(53100))


def axis(tune, path, along="Colunas"):
    return [float(d.text) for d in tune._root.findall("%s/%s/double" % (path, along))]


# ---- the rules on small tunes ------------------------------------------------------------------------------------------

class NumbersTest(unittest.TestCase):
    def test_numbers_are_written_as_ft_manager_writes_them(self):
        self.assertEqual([tidy._net(v) for v in (2000.0, 0.6, 1e-05, -0.0, 1.5e20, 7, True, False)],
                         ["2000", "0.6", "1E-05", "-0", "1.5E+20", "7", "true", "false"])

    def test_a_number_is_made_whole_halves_to_the_even_one(self):
        self.assertEqual([tidy._whole(v) for v in (2.5, 3.5, 3.4999, -0.5)], [2, 4, 3, 0])

    def test_one_added_after_one_taken_out_takes_its_place(self):
        kept = tidy._Ordered()
        for key in (1.0, 2.0, 3.0, 4.0):
            kept.add(key, 0.0)
        kept.remove(2.0)
        kept.remove(3.0)
        kept.add(9.0, 0.0)
        kept.add(8.0, 0.0)
        self.assertEqual(kept.keys(), [1.0, 8.0, 9.0, 4.0])

    def test_the_same_key_twice_is_refused(self):
        kept = tidy._Ordered()
        kept.add(1.0, 0.0)
        with self.assertRaises(tidy.NotCovered):
            kept.add(1.0, 2.0)


class FixUpsTest(unittest.TestCase):
    def test_a_tune_that_fits_its_engine_is_left_as_it_is(self):
        tune = made()
        fixed, said = tidy.fix_ups(tune)
        self.assertEqual(said, [])
        self.assertEqual(ET.tostring(fixed._root), ET.tostring(tune._root))

    def test_the_tune_handed_in_is_not_changed(self):
        tune = made(**{"Config/NoCilindros": "6"})
        before = ET.tostring(tune._root)
        tidy.fix_ups(tune)
        self.assertEqual(ET.tostring(tune._root), before)

    def test_cylinder_trims_get_a_column_for_each_cylinder(self):
        fixed, said = tidy.fix_ups(made(**{"Config/NoCilindros": "6", "Config/BankAOutNum": "6", "Config/BankBOutNum": "6"}))
        for path in tidy._CYLINDER_TRIMS:
            self.assertEqual(axis(fixed, path), [1.0, 2.0, 3.0, 4.0, 5.0, 6.0], path)
        self.assertIn("the cylinder trim tables were made to fit 6 cylinders", said)

    def test_cylinder_trims_lose_the_cylinders_the_engine_has_not(self):
        fixed, _ = tidy.fix_ups(made(cylinders=8, **{"Config/NoCilindros": "4", "Config/BankAOutNum": "4",
                                                     "Config/BankBOutNum": "4"}))
        self.assertEqual(axis(fixed, "IgnTables/Ign_CylinderTrim_Table"), [1.0, 2.0, 3.0, 4.0])
        cells = fixed._root.findall("IgnTables/Ign_CylinderTrim_Table/Tabela/Item/Value/*/Item")
        self.assertEqual(len(cells), 2 * 4)

    def test_bank_outputs_follow_the_injection_mode(self):
        cases = (("Sequencial", "2", "4"), ("Batch", "2", "2"), ("Batch", "1", "1"), ("Batch", "3", "4"),
                 ("SemiSequencial", "2", "2"), ("SemiSequencial", "1", "4"))
        for mode, outputs, kept in cases:
            fixed, _ = tidy.fix_ups(made(**{"Config/EngineFlags/BankA_Mode": mode, "Config/BankAOutNum": outputs}))
            self.assertEqual(fixed.setting("Config/BankAOutNum"), kept, (mode, outputs))

    def test_a_bipolar_stepper_takes_c1_to_c4_and_frees_a9_to_a12(self):
        fixed, said = tidy.fix_ups(made(**{"Config/IdleFlags/ActuatorType": "StepMotor",
                                           "Config/AuxOutFlags7/StepMotorModel": "Bipolar",
                                           "IOSensors/Config_A9/OutputFunction": "MPasso_1",
                                           "IOSensors/Config_A10/OutputFunction": "Boost"}))
        self.assertEqual([fixed.setting("IOSensors/Config_C%d/OutputFunction" % n) for n in range(1, 5)],
                         ["MPasso_1", "MPasso_2", "MPasso_3", "MPasso_4"])
        self.assertEqual(fixed.setting("IOSensors/Config_A9/OutputFunction"), "Nenhum")
        self.assertEqual(fixed.setting("IOSensors/Config_A10/OutputFunction"), "Boost")
        self.assertIn("outputs C1 to C4 were given to the idle stepper motor", said)

    def test_another_stepper_takes_a9_to_a12(self):
        fixed, _ = tidy.fix_ups(made(**{"Config/IdleFlags/ActuatorType": "StepMotor"}))
        self.assertEqual([fixed.setting("IOSensors/Config_A%d/OutputFunction" % n) for n in range(9, 13)],
                         ["MPasso_1", "MPasso_2", "MPasso_3", "MPasso_4"])

    def test_a_pwm_idle_valve_gets_idle_controls_mode_and_frequency(self):
        fixed, _ = tidy.fix_ups(made(**{"Config/IdleFlags/ActuatorType": "PWM", "Config/IdlePWMFrequency": "250",
                                        "Config/IdleFlags/IdleActuatorInvertOutput": "true",
                                        "IOSensors/Config_B3/OutputFunction": "Lenta_PWM"}))
        self.assertEqual(fixed.setting("IOSensors/Config_B3/OutputMode"), "PWM_Invertido")
        self.assertEqual(fixed.setting("IOSensors/Config_B3/PWMTimeBase"), "250")
        self.assertEqual(fixed.setting("IOSensors/Config_C1/OutputFunction"), "Nenhum")

    def test_a_pwm_idle_valve_without_an_output_gets_c1(self):
        fixed, _ = tidy.fix_ups(made(**{"Config/IdleFlags/ActuatorType": "PWM"}))
        self.assertEqual(fixed.setting("IOSensors/Config_C1/OutputFunction"), "Lenta_PWM")
        self.assertEqual(fixed.setting("IOSensors/Config_C1/OutputMode"), "PWM_Normal")
        self.assertEqual(fixed.setting("IOSensors/Config_C1/PWMTimeBase"), "100")

    def test_gear_tables_follow_the_number_of_gears(self):
        fixed, said = tidy.fix_ups(made(**{"Config/GearQtde": "3"}))
        rows = lambda name: axis(fixed, "FuncTables/" + name, "Linhas")
        self.assertEqual(rows("Func_GearEnrich_NEW_Table"), [1.0, 2.0, 3.0])
        self.assertEqual(rows("Func_GearChangeEnrichment_NEW_Table"), [1.0, 2.0])
        self.assertEqual(rows("AutoGearbox_GearChange_Table"), [1.0, 2.0, 3.0, 4.0])
        self.assertEqual(rows("Lockup_Table"), [float(n) for n in range(1, 7)])
        self.assertEqual(axis(fixed, "FuncTables/HardCut_Gear_Table"), [1.0, 2.0, 3.0])
        self.assertIn("the tables by gear were made to fit 3 gears", said)

    def test_the_rev_limit_by_gear_gets_new_gears_at_the_highest_rpm(self):
        fixed, _ = tidy.fix_ups(made(gears=4, **{"Config/GearQtde": "6", "Config/MaxRPM": "7500"}))
        self.assertEqual(axis(fixed, "FuncTables/HardCut_Gear_Table"), [1.0, 2.0, 3.0, 4.0, 5.0, 6.0])
        cells = [float(v.text) for v in fixed._root.findall("FuncTables/HardCut_Gear_Table/Tabela/Item/Value/*/Item/Value/double")]
        self.assertEqual(cells, [9000.0] * 4 + [7500.0] * 2)

    def test_a_strain_gauge_for_the_gear_change_takes_two_inputs(self):
        fixed, said = tidy.fix_ups(made(**{"Config/Gearchgmngr_Flags/Enabled": "true",
                                           "Config/Gearchgmngr_Flags/Mode": "StrainGauge"}))
        self.assertEqual(fixed.setting("IOSensors/Config_In_13/MeasureType"), "StrainGaugePIndex")
        self.assertEqual(fixed.setting("IOSensors/Config_In_14/MeasureType"), "StrainGaugeNIndex")
        self.assertEqual(fixed.setting("IOSensors/Config_In_14/AvrgPoints"), "63")
        points = fixed._root.findall("IOSensors/Config_In_13/LineaTable/Tabela/InSensorLineaItem")
        self.assertEqual([(p.findtext("Tension"), p.findtext("Value")) for p in points], [("0", "0"), ("5", "5")])
        self.assertIn("inputs 13 and 14 were set up for the strain gauge of the gear change", said)

    def test_the_strain_gauge_rule_tells_where_each_calibration_ended_before(self):
        tune = made(**{"Config/Gearchgmngr_Flags/Enabled": "true", "Config/Gearchgmngr_Flags/Mode": "StrainGauge",
                       "IOSensors/Config_In_13/LineaTableSize": "2", "IOSensors/Config_In_14/LineaTableSize": "2"})
        for number, upper in ((13, "5000"), (14, "5")):
            points = tune._root.find("IOSensors/Config_In_%d/LineaTable/Tabela" % number)
            for tension in ("0", upper):
                point = ET.SubElement(points, "InSensorLineaItem")
                ET.SubElement(point, "Tension").text = ET.SubElement(point, "Value").text = tension
        fixed, said = tidy.fix_ups(mapfile.MapFile("t", text=ET.tostring(tune._root)))
        self.assertIn("inputs 13 and 14 were set up for the strain gauge of the gear change", said)
        self.assertIn("the calibration of input 13 now ends at 5 as 5, where it ended at 5000 as 5000 (FT Manager writes "
                      "these numbers into a field the tune keeps in millivolts)", said)
        self.assertFalse([told for told in said if "input 14 now" in told])        # it ended at 5 as 5 already
        points = fixed._root.findall("IOSensors/Config_In_13/LineaTable/Tabela/InSensorLineaItem")
        self.assertEqual([(p.findtext("Tension"), p.findtext("Value")) for p in points], [("0", "0"), ("5", "5")])

    def test_what_the_idle_rule_would_take_is_told_output_by_output(self):
        stepper = {"Config/IdleFlags/ActuatorType": "StepMotor", "Config/AuxOutFlags7/StepMotorModel": "Bipolar"}
        self.assertEqual(tidy.idle_takes(made(**stepper)), [])                   # C1 to C4 free
        used = dict(stepper, **{"IOSensors/Config_C1/OutputFunction": "MPasso_2", "IOSensors/Config_C2/OutputFunction": "Fan_1",
                                "IOSensors/Config_C4/OutputFunction": "Boost"})
        self.assertEqual(tidy.idle_takes(made(**used)), [("C2", "Fan_1"), ("C4", "Boost")])   # C1 is the stepper's already
        fixed, _ = tidy.fix_ups(made(**used))
        self.assertEqual(fixed.setting("IOSensors/Config_C2/OutputFunction"), "MPasso_2")    # what FT Manager's rule does
        self.assertEqual(tidy.idle_takes(made(**dict(used, **{"Config/AuxOutFlags7/StepMotorModel": "Unipolar"}))), [])
        valve = {"Config/IdleFlags/ActuatorType": "PWM", "IOSensors/Config_C1/OutputFunction": "Boost"}
        self.assertEqual(tidy.idle_takes(made(**valve)), [("C1", "Boost")])
        self.assertEqual(tidy.idle_takes(made(**dict(valve, **{"IOSensors/Config_B3/OutputFunction": "Lenta_PWM"}))), [])
        self.assertEqual(tidy.idle_takes(made(**{"IOSensors/Config_C1/OutputFunction": "Boost"})), [])     # no idle actuator

    def test_gear_change_ignition_cuts_above_50_become_0(self):
        tune = made()
        tune._root.find("Config/GearCtrl_Cut_Ign")[2].text = "60"
        fixed, _ = tidy.fix_ups(mapfile.MapFile("t", text=ET.tostring(tune._root)))
        self.assertEqual([d.text for d in fixed._root.find("Config/GearCtrl_Cut_Ign")], ["-40", "-40", "0", "-40", "-40"])

    def test_nitrous_tables_follow_the_number_of_stages(self):
        fixed, said = tidy.fix_ups(made(**{"Config/ProNitro_Stages": "3"}))
        self.assertEqual(axis(fixed, "FuncTables/Func_ProNitroStagesTime_Table"), [1.0, 2.0, 3.0])
        self.assertEqual(axis(fixed, "IgnTables/Ign_ProNitro_Table", "Linhas"), [1.0, 2.0, 3.0])
        self.assertIn("the progressive nitrous tables were made to fit 3 stages", said)

    def test_nitrous_outputs_take_its_output_mode(self):
        fixed, _ = tidy.fix_ups(made(**{"Config/ProNitroFlags/OutputMode": "Invertida",
                                        "IOSensors/Config_A3/OutputFunction": "ProNitro_2"}))
        self.assertEqual(fixed.setting("IOSensors/Config_A3/OutputMode"), "GPIO_Invertido")

    def test_an_empty_range_is_made_one_wider(self):
        tune = made()
        tune._root.find("Interface/DashItems/InterfaceDashItem/ExibMax").text = "0"
        tune._root.find("Datalogger/FTManagerChannels/FTManagerChannelConfig/MaxValue").text = "0"
        fixed, said = tidy.fix_ups(mapfile.MapFile("t", text=ET.tostring(tune._root)))
        self.assertEqual(fixed._root.find("Interface/DashItems/InterfaceDashItem/ExibMax").text, "1")
        self.assertEqual(fixed._root.find("Datalogger/FTManagerChannels/FTManagerChannelConfig/MaxValue").text, "1")
        self.assertEqual(len(said), 1)


class BeforeWriteTest(unittest.TestCase):
    def test_the_ecus_own_fields_are_taken_and_not_told(self):
        tune = made(compat=182)
        sent, said = tidy.before_write(tune, status(189))
        self.assertEqual(sent.compat, 189)
        self.assertEqual(said, [])
        self.assertEqual(tune.compat, 182)

    def test_a_tune_for_another_kind_of_ecu_is_refused(self):
        with self.assertRaises(tidy.NotCovered):
            tidy.before_write(made(product=550), status(189, product=600))

    def test_log_channels_beyond_the_count_are_left_out(self):
        sent, said = tidy.before_write(made(**{"Datalogger/ChannelCount": "1"}), status(189))
        self.assertEqual(len(sent._root.find("Datalogger/Channels")), 1)
        self.assertIn("the log's channels beyond its number of channels were left out", said)

    def test_below_186_the_gearbox_settings_by_gear_are_copied_back(self):
        tune = made()
        tune._root.find(tidy._GEARBOX_V2)[3].find("Rise_Ramp").text = "0.4"
        sent, _ = tidy.before_write(mapfile.MapFile("t", text=ET.tostring(tune._root)), status(185))
        item = sent._root.find(tidy._GEARBOX_V1)[3]
        self.assertEqual((item.findtext("Rise_Ramp_LowLoad"), item.findtext("Rise_Ramp_HighLoad")), ("0.4", "0.4"))
        sent, _ = tidy.before_write(mapfile.MapFile("t", text=ET.tostring(tune._root)), status(186))
        self.assertEqual(sent._root.find(tidy._GEARBOX_V1)[3].findtext("Rise_Ramp_LowLoad"), "0")

    def test_below_184_the_solenoid_maps_are_taken_from_the_full_ones(self):
        tune = made()
        tune._root.find("Config/AutoGearboxOut_Interm_Map_Up_Full/Items")[4].find("Solenoid_2").text = "true"
        sent, _ = tidy.before_write(mapfile.MapFile("t", text=ET.tostring(tune._root)), status(182))
        self.assertEqual(sent._root.find("Config/AutoGearboxOut_Map_Up/Items")[2].findtext("Solenoid_2"), "true")

    def test_below_158_gears_1_to_6_are_taken_out_where_a_table_goes_past_its_highest_gear(self):
        # FT Manager's own mistake, kept: it means the gears past the 6th
        tune = made(gears=8, compat=150, **{"Config/GearQtde": "8"})
        for name in ("Func_GearRetard_Table", "Func_GearEnrich_Table", "Func_GearChangeEnrichment_Table",
                     "Gear_Change_Retard_Table", "LedBar_RPM_Table", "LedBar_RPM_NEW_Table"):
            _table(tune._root, "FuncTables/" + name, [1.0], [0.0])
        for name in ("GearRPMDrop", "GearSpeedRatio", "GearAnalogLevels", "ShiftAlertOutRpmGear", "ShiftAlertRpmGear",
                     "GearCtrl_Cut_Duration", "GearCtrl_Cut_Level", "WSTGT_Target_Fast_Gear", "GearChangeOut_PowerRed_Dur",
                     "GearChangeOut_PowerRed_Ign", "GearChangeOut_PowerRed_Cut", "GearDetect_Delay"):
            _list(tune._root, "Config/" + name, "double", ["0"] * 5)
        for name in ("GearRPMDrop_NEW", "GearSpeedRatio_NEW", "GearAnalogLevels_NEW", "GearChangeOutRpm_NEW",
                     "ShiftAlertRpmGear_NEW", "GearCtrl_Cut_Duration_NEW", "GearCtrl_Cut_Ign_NEW", "GearCtrl_Cut_Level_NEW",
                     "WSTGT_Target_Fast_Gear_NEW", "GearChangeOut_PowerRed_Dur_NEW", "GearChangeOut_PowerRed_Ign_NEW",
                     "GearChangeOut_PowerRed_Cut_NEW", "GearDetect_Delay_NEW"):
            _list(tune._root, "Config/" + name, "double", ["1"] * 10)
        for path, text in (("Config/AuxOutFlags/GearDetectionMode", "RPM"), ("Config/AuxOutFlags4/GearDetectionMode_New", "Sensor"),
                           ("Config/TwoStep_Lauch_Delay", "0.5"), ("Config/LaunchControlFlags/ThreeStepInputMode", "a"),
                           ("Config/AuxOutFlags8/ThreeStepInputMode", "b"), ("Config/Gearchgmngr_Flags/Downshift_ETC_En", "false"),
                           ("Config/AuxOutFlags8/GCM_BlipEN", "false"), ("Config/AuxOutFlags8/Blip_InputMode", "button"),
                           ("Config/AuxOutFlags6/BlipInputMode", "false"), ("Config/AuxOutFlags2/GearChangeOut_DurationMode", "x"),
                           ("Config/AuxOutFlags4/GearChangeOut_DurationMode", "x")):
            _put(tune._root, path, text)
        sent, said = tidy.before_write(mapfile.MapFile("t", text=ET.tostring(tune._root)), status(157))
        self.assertEqual(axis(sent, "FuncTables/Func_GearRetard_Table", "Linhas"), [7.0, 8.0])
        self.assertEqual(sent.setting("Config/TwoStep_Lauch_Delay"), "500")
        self.assertIn("the settings and tables by gear were converted as map formats below 158 keep them", said)

    def test_an_nmca_ecu_gets_its_rev_limit(self):
        sent, said = tidy.before_write(made(), status(182, variation=601))
        self.assertEqual(sent.setting("Config/HardCutRPM"), "10700")
        self.assertEqual(sent.setting("Config/EngineFlags/HardCut_ValueMode"), "Unico")
        self.assertIn("what an ECU of the NMCA class may not use was switched off", said)

    def test_a_vnt_ecu_loses_traction_control_and_its_output(self):
        sent, _ = tidy.before_write(made(**{"IOSensors/Config_B2/OutputFunction": "TracCtrl_Out"}), status(182, variation=800))
        self.assertEqual(sent.setting("Config/TractionCtrlFlags/Enabled"), "false")
        self.assertEqual(sent.setting("IOSensors/Config_B2/OutputFunction"), "Nenhum")
        self.assertEqual(sent.setting("Config/HardCutRPM"), "7000")       # at most 7000 rpm

    def test_a_sportsman_401_ecu_loses_bracket_racing_too(self):
        tune = made(**{"IOSensors/Config_A5/OutputFunction": "BRACKET", "IOSensors/Config_In_4/MeasureType": "Bracket_BumpUpBtn_Index",
                       "IOSensors/Config_A6/OutputFunction": "TracCtrl_Out"})
        sent, _ = tidy.before_write(tune, status(182, variation=400))
        self.assertEqual([sent.setting("IOSensors/Config_A5/OutputFunction"), sent.setting("IOSensors/Config_A6/OutputFunction")],
                         ["BRACKET", "Nenhum"])
        sent, _ = tidy.before_write(tune, status(182, variation=401))
        self.assertEqual([sent.setting("IOSensors/Config_A5/OutputFunction"), sent.setting("IOSensors/Config_In_4/MeasureType")],
                         ["Nenhum", "Nenhum"])

    def test_a_stock_car_ecu_is_left_alone(self):
        _, said = tidy.before_write(made(), status(182, variation=700))
        self.assertEqual(said, [])


class AfterReadTest(unittest.TestCase):
    def test_below_189_the_new_gearbox_settings_are_made_from_the_old(self):
        tune = made()
        tune._root.find(tidy._GEARBOX_V1)[0].find("Rise_Ramp_LowLoad").text = "0.3"
        read = tidy.after_read(mapfile.MapFile("t", text=ET.tostring(tune._root)), status(185))
        item = read._root.find(tidy._GEARBOX_V2)[0]
        self.assertEqual((item.findtext("Rise_Ramp"), item.findtext("Up_Final_PWM"), item.findtext("Up_PreCharge_ON_PWM")),
                         ("0.3", "100", "100"))
        self.assertEqual(read.setting("Config/AutoGearBox_V2_Adaptive_Min_RPM"), "500")

    def test_below_189_new_gearbox_settings_that_say_something_are_kept(self):
        tune = made()
        tune._root.find(tidy._GEARBOX_V2)[5].find("Fall_Ramp").text = "0.2"
        read = tidy.after_read(mapfile.MapFile("t", text=ET.tostring(tune._root)), status(188))
        self.assertEqual(read.setting("Config/AutoGearBox_V2_Adaptive_Min_RPM"), "0")

    def test_format_189_is_left_as_read(self):
        tune = made(compat=189)
        read = tidy.after_read(tune, status(189))
        self.assertEqual(ET.tostring(read._root), ET.tostring(tune._root))

    def test_below_184_the_blip_delays_come_from_the_blips_delay(self):
        read = tidy.after_read(made(), status(182))
        delays = read._root.findall("Config/Blip_Delay_Table/Tbl/Item")
        self.assertEqual([d.findtext("Key/double") for d in delays], [str(n) for n in range(9)])
        self.assertEqual({d.findtext("Value/Blip_Delay_TableItem/UpShift_Delay") for d in delays}, {"0.05"})

    def test_below_184_the_gear_settings_come_from_the_first_solenoid_on(self):
        tune = made()
        _put(tune._root, "Config/AutoGearboxOut_Map_Up/Items")[2].find("Solenoid_2").text = "true"
        timers = tune._root.find("Config/AutoGearBox_Timers_Table/Tbl")
        for number, values in ((4, ("1", "3")), (5, ("5", "7")), (6, ("2", "2"))):
            item = timers[number].find("Value/AutoGearBox_Timer_TableItem")
            item.find("TPS_2").text, item.find("TPS_3").text = values
        pwm = tune._root.find("Config/AutoGearBox_Pwm_Table/Table")[2].find("Value/AutoGearBox_Pwm_TableItem")
        pwm.find("PWM_HOLD_SolB").text, pwm.find("PWM_SolB").text = "40", "90"
        read = tidy.after_read(mapfile.MapFile("t", text=ET.tostring(tune._root)), status(183))
        item = read._root.find(tidy._GEARBOX_V1)[2]
        got = [item.findtext(name) for name in tidy._GEAR_CONFIG_FIELDS]
        self.assertEqual(got, ["2", "2", "2", "2", "0", "0", "6", "6", "40", "40", "90", "90", "90", "90"])

    def test_log_settings_are_kept_once_each_the_shown_ones_first(self):
        tune = made(compat=189)
        shown = tune._root.find("Datalogger/FTManagerChannels")
        shown[0].find("Enable").text = "false"
        shown.append(ET.fromstring(ET.tostring(shown[1])))
        read = tidy.after_read(tune, status(189))
        self.assertEqual([i.findtext("ChannelID") for i in read._root.find("Datalogger/FTManagerChannels")],
                         ["TPSIndex", "RPMIndex"])

    @unittest.skipUnless(os.path.exists(os.path.join(TUNER, "fttune", "data", "log_channels.json")),
                         "FT Manager's table of log channels (fttune/data/log_channels.json) is not here")
    def test_a_logged_channel_without_settings_is_given_ft_managers_own_which_come_first(self):
        tune = made(compat=189, **{"Config/MaxPress": "2.5"})
        for _ in range(2):                                      # logged twice: its settings are made once
            item = ET.SubElement(tune._root.find("Datalogger/Channels"), "DataloggerChannelItem")
            ET.SubElement(item, "ChannelID").text = "MAPIndex"
        read = tidy.after_read(tune, status(189))
        shown = read._root.find("Datalogger/FTManagerChannels")
        self.assertEqual([i.findtext("ChannelID") for i in shown], ["MAPIndex", "RPMIndex", "TPSIndex"])
        self.assertEqual([child.tag for child in shown[0]], list(tidy._LOG_SETTINGS))
        # the top of its scale is the tune's highest pressure, as FT Manager takes it
        self.assertEqual((shown[0].findtext("MaxValue"), shown[0].findtext("MinAuto"), shown[0].findtext("TimeBased"),
                          shown[0].findtext("DecimalPlaces")), ("2.5", "true", "false", "0"))
        again = tidy.after_read(read, status(189))              # and then it has them: nothing more is made
        self.assertEqual(ET.tostring(again._root), ET.tostring(read._root))

    def test_a_logged_channel_ft_managers_table_does_not_know_is_not_covered(self):
        tune = made(compat=189)
        item = ET.SubElement(tune._root.find("Datalogger/Channels"), "DataloggerChannelItem")
        ET.SubElement(item, "ChannelID").text = "NoSuchChannelIndex"
        with self.assertRaises(tidy.NotCovered):
            tidy.after_read(tune, status(189))

    def test_old_formats_are_not_covered(self):
        with self.assertRaises(tidy.NotCovered):
            tidy.after_read(made(compat=168), status(168))


class OnLoadTest(unittest.TestCase):
    def test_renamed_choices_are_read_as_ft_manager_reads_them(self):
        tune = made(**{"Config/EngineFlags2/HardCut_CustomIgnMode": "MainIgnMap",
                       "Interface/DashItems/InterfaceDashItem/DashItem": "DASH_ITEM_GLOBALDATA_CLUTCHPOS"})
        loaded = tidy.on_load(tune)
        self.assertEqual(loaded.setting("Config/EngineFlags2/HardCut_CustomIgnMode"), "Disable")
        self.assertEqual(loaded.setting("Interface/DashItems/InterfaceDashItem/DashItem"), "DASH_ITEM_CLUTCHPOS")

    def test_an_empty_row_of_a_table_is_read_as_one_cell_of_0(self):
        tune = made()
        row = tune._root.find("IgnTables/Ign_CylinderTrim_Table/Tabela/Item/Value/SerializableDictionaryOfDoubleDouble")
        row.clear()
        loaded = tidy.on_load(mapfile.MapFile("t", text=ET.tostring(tune._root)))
        cells = loaded._root.findall("IgnTables/Ign_CylinderTrim_Table/Tabela/Item")[0].findall("Value/*/Item")
        self.assertEqual([(c.findtext("Key/double"), c.findtext("Value/double")) for c in cells], [("0", "0")])

    def test_a_file_of_version_136_gets_six_injector_banks_all_a(self):
        if not _fresh_here():
            self.skipTest("FT Manager's starting values (the layout data) are not on this computer")
        tune = made(version=136)
        flags = tune._root.find("Config/ProNitroFlags")
        flags.remove(flags.find("StageInjBank"))
        loaded = tidy.on_load(mapfile.MapFile("t", text=ET.tostring(tune._root)))
        self.assertEqual([n.text for n in loaded._root.find("Config/ProNitroFlags/StageInjBank")], ["BankA"] * 6)
        self.assertEqual(loaded.setting("AdjustVersion"), "137")

    def test_a_file_older_than_123_is_not_covered(self):
        with self.assertRaises(tidy.NotCovered):
            tidy.on_load(made(version=122))

    def test_a_digital_input_set_to_a_period_is_refused_as_fueltechs_loader_cannot_read_it(self):
        for value in ("RisingPeriod", "FallingPeriod"):
            with self.subTest(value=value):
                with self.assertRaises(tidy.NotCovered) as caught:
                    tidy.on_load(made(**{"IOSensors/Config_In_5/ChConfig/DigitalConfig": value}))
                self.assertIn("IOSensors/Config_In_5/ChConfig/DigitalConfig (%s)" % value, str(caught.exception))
                self.assertIn("cannot read", str(caught.exception))
        loaded = tidy.on_load(made(**{"IOSensors/Config_In_5/ChConfig/DigitalConfig": "Rising_Edge"}))
        self.assertEqual(loaded.setting("IOSensors/Config_In_5/ChConfig/DigitalConfig"), "Rising")


def _fresh_here():
    try:
        tidy._fresh()
        return True
    except tidy.NotCovered:
        return False


@unittest.skipUnless(_fresh_here(), "FT Manager's starting values (the layout data) are not on this computer")
class OnLoadOlderTest(unittest.TestCase):
    def test_what_an_older_file_lacks_gets_ft_managers_starting_value(self):
        tune = made(version=130)
        config = tune._root.find("Config")
        config.remove(config.find("IdlePWMFrequency"))
        ET.SubElement(config, "SomethingFTManagerForgot").text = "1"
        loaded = tidy.on_load(mapfile.MapFile("t", text=ET.tostring(tune._root)))
        fresh = tidy._fresh()
        self.assertEqual(loaded.setting("Config/IdlePWMFrequency"), fresh.findtext("Config/IdlePWMFrequency"))
        self.assertIsNone(loaded.setting("Config/SomethingFTManagerForgot"))
        self.assertEqual((loaded.name, loaded.setting("Config/NoCilindros")), ("made", "4"))
        self.assertEqual(loaded.setting("AdjustVersion"), "137")

    def test_below_133_the_old_solenoid_maps_are_emptied_into_the_full_ones(self):
        tune = made(version=132)
        tune._root.find("Config/AutoGearboxOut_Map_Up/Items")[1].find("Solenoid_3").text = "true"
        loaded = tidy.on_load(mapfile.MapFile("t", text=ET.tostring(tune._root)))
        self.assertEqual(loaded._root.find("Config/AutoGearboxOut_Interm_Map_Up_Full/Items")[2].findtext("Solenoid_3"), "true")
        self.assertEqual(loaded._root.find("Config/AutoGearboxOut_Map_Up/Items")[1].findtext("Solenoid_3"), "false")

    def test_below_124_the_air_conditioning_follows_the_vehicle(self):
        loaded = tidy.on_load(made(version=123, **{"Config/AuxOutFlags7/vehicleMode": "Eletric"}))
        self.assertEqual(loaded.setting("Config/AuxOutFlags7/Ac_RPM_Source"), "Eletric")


class CoversTest(unittest.TestCase):
    def test_what_is_covered(self):
        self.assertTrue(tidy.covers("before_write", 182, 550, 0))
        self.assertTrue(tidy.covers("before_write", 127, 500, 300))
        self.assertFalse(tidy.covers("before_write", 190, 550, 0))
        self.assertTrue(tidy.covers("after_read", 172, 600, 0))
        self.assertFalse(tidy.covers("after_read", 171, 600, 0))
        self.assertTrue(tidy.covers("on_load", 182, file_version=136))
        self.assertTrue(tidy.covers("on_load", 182, file_version=123))
        self.assertFalse(tidy.covers("on_load", 182, file_version=122))
        self.assertFalse(tidy.covers("something else", 182))


# ---- compared with FuelTech's own code ---------------------------------------------------------------------------------

def _owner_tune():
    """The tune of the owner's ECU, from the newest of its logs; None where those are not on this computer."""
    from fttune import logfile
    found = sorted(glob.glob(os.path.join(OWNER_LOGS, "*.ftml")))
    return logfile.LogFile(found[-1]).tune if found else None


def _samples(count):
    found = sorted(glob.glob(os.path.join(SAMPLES, "**", "*.ftm"), recursive=True))
    step = max(1, len(found) // count)
    return found[::step][:count]


def _leaves(root):
    out = []

    def walk(node, place):
        if not len(node):
            out.append((place, (node.text or "").strip()))
        seen = {}
        for child in node:
            seen[child.tag] = seen.get(child.tag, -1) + 1
            walk(child, "%s/%s[%d]" % (place, child.tag, seen[child.tag]))
    for child in root:
        if child.tag not in ("SERIAL", "SW_Version", "Index", "Name"):
            walk(child, child.tag)
    return out


def _differences(a, b):
    def same(x, y):
        if x == y:
            return True
        try:
            return abs(float(x) - float(y)) <= 1e-9 * max(abs(float(x)), abs(float(y)))
        except ValueError:
            return False
    left, right = dict(_leaves(a)), dict(_leaves(b))
    return sorted(p for p in set(left) | set(right) if not same(left.get(p), right.get(p)))[:10]


@unittest.skipUnless(fueltech.available() and os.path.isdir(SAMPLES), "needs the FuelTech-code harness and the sample tunes")
class AgainstFuelTechTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.mkdtemp(prefix="fttune-tidy-")
        cls.current = []
        calls = []
        for number, path in enumerate(_samples(4)):
            calls.append({"op": "resave_tune", "path": path, "save_to": os.path.join(cls.folder, "%d.ftm" % number)})
        for call, answer in zip(calls, fueltech.run(calls)):
            if (answer.get("result") or {}).get("saved"):
                cls.current.append(call["save_to"])
        owner = _owner_tune()
        if owner is not None:
            path = os.path.join(cls.folder, "owner.ftm")
            with open(path, "wb") as fh:
                fh.write(edit.saved(owner))
            cls.current.append(path)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.folder, ignore_errors=True)

    def test_fix_ups_encode_as_fuel_techs_own(self):
        calls = []
        for number, path in enumerate(self.current):
            fixed = os.path.join(self.folder, "fixed%d.ftm" % number)
            with open(fixed, "wb") as fh:
                fh.write(edit.saved(tidy.fix_ups(mapfile.MapFile(path))[0]))
            calls += [{"op": "adjust_buffers_from_file", "path": path, "parameters": "all", "fix": True},
                      {"op": "adjust_buffers_from_file", "path": fixed, "parameters": "all", "fix": False}]
        answers = fueltech.run(calls)
        for number, path in enumerate(self.current):
            theirs, ours = answers[2 * number]["result"], answers[2 * number + 1]["result"]
            self.assertEqual([k for k in theirs if theirs[k] != ours.get(k)], [], path)

    def test_on_load_of_a_current_file_is_fuel_techs_loader(self):
        calls = [{"op": "resave_tune", "path": path, "save_to": path + ".again"} for path in self.current]
        fueltech.run(calls)
        for path in self.current:
            mine = tidy.on_load(mapfile.MapFile(path))
            self.assertEqual(_differences(mapfile.MapFile(path + ".again")._root, mine._root), [], path)

    def test_before_write_sends_what_fuel_techs_own_sends_and_after_read_reads_as_it_reads(self):
        # What FT Manager sends is compared, not the tune it keeps: after sending, Device.WriteAdjust reads parameter 297
        # and the log settings back into the tune and converts it as after a read.
        import yardstick
        from fttune.link import READ_RAM

        class Holder(yardstick.StandIn):
            def _answer(self, request):                     # no tuner's password
                if request.command == READ_RAM and request.payload == (183).to_bytes(2, "big"):
                    return bytes([1]) + request.payload + bytes(16)
                return super()._answer(request)

        path = self.current[-1]                             # the owner's tune where it is here
        tune = tidy.on_load(mapfile.MapFile(path))          # FuelTech's write_adjust loads the file
        answer = status(tune.compat, tune.product_id)
        read = os.path.join(self.folder, "read.ftm")
        writer = Holder(answer)
        yardstick.run_fueltech([{"op": "write_adjust", "path": path, "slot": 1, "active": 0}], writer)
        held = {p: v for (slot, p), v in writer.memory.items() if slot == 1}
        mine = os.path.join(self.folder, "mine.ftm")
        with open(mine, "wb") as fh:
            fh.write(edit.saved(tidy.before_write(tune, answer)[0]))
        ours = fueltech.run([{"op": "adjust_buffers_from_file", "path": mine, "parameters": "all", "fix": False}])[0]["result"]
        ours = {int(k): bytes.fromhex(v) for k, v in ours.items() if k != "compat" and v}
        whole = held.get(460, b"") + held.get(1116, b"")
        self.assertEqual([p for p in held if p not in (460, 1116) and ours.get(p) != held[p]], [])
        self.assertIn(ours.get(460), (whole, held.get(460)))
        reader = Holder(answer)
        reader.memory = dict(writer.memory)
        yardstick.run_fueltech([{"op": "read_adjust", "slot": 1, "active": 1, "save_to": read}], reader)
        order = []
        for request in reader.packets:
            number = int.from_bytes(request.payload, "big") if request.command == READ_RAM else None
            if number is not None and number not in order:
                order.append(number)
        held[460] = whole
        held.pop(1116, None)
        decoded = os.path.join(self.folder, "decoded.ftm")
        fueltech.run([{"op": "decode_buffers", "compat": tune.compat, "buffers": {str(k): v.hex() for k, v in held.items()},
                       "order": [n for n in order if n in held], "product_id": tune.product_id, "name": tune.name,
                       "save_to": decoded}])
        if tidy.covers("after_read", tune.compat):
            got = tidy.after_read(mapfile.MapFile(decoded), answer)
            self.assertEqual(_differences(mapfile.MapFile(read)._root, got._root), [])


if __name__ == "__main__":
    unittest.main()
