"""Channels worked out from a log's own (computed.py): FT Manager's math channels, the estimate of power, and a person's
formulas, as the page and the agents get them."""
import json
import math
import os
import tempfile
import unittest
import urllib.request

from fttune import catalog, computed, logfile
from fttune.prefs import Prefs

THERE = os.path.exists(os.path.join(catalog.DATA, "measures.json"))
RPM, MAP, FUEL_PRESSURE, LAMBDA, TARGET, ADVANCE, FLOW_A, PULSE_A, EGT_1, EGT_2 = 24, 1, 5, 231, 151, 55, 351, 25, 206, 207


class Tune:
    """What computed.py reads of a log's tune: settings by their place."""

    name = "a tune"

    def __init__(self, **settings):
        self.settings = {"Config/" + key: str(value) for key, value in settings.items()}

    def setting(self, path):
        return self.settings.get(path)


def a_log(channels, tune=None):
    """A log that holds just these channels: {number: (every ms, readings)}, all of them measured."""
    log = object.__new__(logfile.LogFile)
    known = catalog.channels(catalog.NEWEST)
    log.channels = [logfile.Channel(number, "analog", every, [float(value) for value in values], True, known.get(number))
                    for number, (every, values) in channels.items()]
    log._by_number = {channel.id: channel for channel in log.channels}
    log.zero_s, log._combined, log._why, log._tune, log._tune_text = 0.0, None, None, tune, None
    log.name, log.path, log.recorded, log.ecu, log.software_version, log.notes, log.from_ecu = "a log", "a log.ftml", None, None, None, {}, False
    log.start_s, log.end_s = 0.0, max(channel.time(len(channel.values) - 1, 0.0) for channel in log.channels)
    log.duration_s, log.run = log.end_s, (0.0, 0.0)
    return log


def engine(count=10, rpm=7000.0, flow=280.0, pulse=9.31, lam=0.82, advance=40.0, boost=1.0, tune=None):
    """A log of an engine held at one point: every channel the estimate needs, ``count`` readings of each."""
    return a_log({RPM: (20, [rpm] * count), FLOW_A: (20, [flow] * count), PULSE_A: (20, [pulse] * count),
                  LAMBDA: (20, [lam] * count), ADVANCE: (20, [advance] * count), MAP: (20, [boost] * count)},
                 tune or Tune(FuelType="Ethanol", InjDeadTime_A=1.05))


def worked(log, number):
    return next(channel for channel in log.channels if channel.id == number)


@unittest.skipUnless(THERE, "the channels read out of FT Manager are not here")
class FormulaTest(unittest.TestCase):
    def test_a_channel_is_named_between_brackets_in_any_language_or_by_its_key(self):
        log = a_log({FUEL_PRESSURE: (10, [3.0, 3.5, 4.0]), MAP: (10, [-0.5, 0.0, 1.0])})
        for formula in ("[Fuel pressure] - [MAP]", "[fuelpressureindex]-[MAPIndex]", "[Pressão de combustível] - [map]"):
            self.assertEqual(computed.check(log, formula), {"samples": 3, "min": 3.0, "max": 3.5}, formula)

    def test_signs_functions_and_comparisons_work_out_as_written(self):
        function, names = computed.parse("max([A], [B]) ^ 2 + if([A] > 1, 10, 0) + avg([A], [B]) + ([A] >= 2 and [B] < 1)")
        self.assertEqual(names, ["A", "B"])
        self.assertEqual(function(2.0, 0.5), 4.0 + 10 + 1.25 + 1.0)

    def test_what_has_no_number_is_nan_never_an_error(self):
        function, _ = computed.parse("[A] / [B] + sqrt([A]) + log([B])")
        values = computed.work_out(function, [[4.0, -1.0, 4.0], [2.0, 2.0, 0.0]])
        self.assertEqual(values[0], 2.0 + 2.0 + math.log(2.0))
        self.assertTrue(math.isnan(values[1]) and math.isnan(values[2]))
        function, _ = computed.parse("[A] ^ 0.5")             # a negative number's root would be a complex one
        self.assertTrue(math.isnan(computed.work_out(function, [[-4.0]])[0]))

    def test_nothing_but_numbers_channels_signs_and_the_functions_listed_is_taken(self):
        for formula in ("__import__('os')", "[A].real", "[A][0]", "lambda: [A]", "open([A])", "[A] if 1 else 2", "abs + [A]",
                        "[A](1)", "'text' + [A]", "[A", "[] + 1", "", "1 + 2", "round([A], 1, 2)", "[A] [B]"):
            with self.assertRaises(ValueError, msg=formula):
                computed.parse(formula)

    def test_a_channel_the_log_does_not_have_is_said(self):
        log = a_log({MAP: (10, [0.0, 1.0])})
        self.assertEqual(computed.check(log, "[MAP] - [Nothing like it]"), {"missing": ["Nothing like it"]})

    def test_a_person_channels_are_kept_numbered_and_a_name_taken_is_refused(self):
        kept = computed.change_custom([], {"name": "Fuel ΔP", "unit": "bar", "formula": "[Fuel pressure] - [MAP]"})
        kept = computed.change_custom(kept, {"name": "Twice", "unit": "bar", "formula": "[Fuel ΔP] * 2", "decimals": 3})
        self.assertEqual([(entry["id"], entry["name"], entry["decimals"]) for entry in kept],
                         [(computed.FIRST_CUSTOM, "Fuel ΔP", 2), (computed.FIRST_CUSTOM + 1, "Twice", 3)])
        with self.assertRaises(ValueError):
            computed.change_custom(kept, {"name": "twice", "formula": "[MAP]"})       # a name of yours taken
        with self.assertRaises(ValueError):
            computed.change_custom(kept, {"name": "MAP", "formula": "[TPS]"})         # FT Manager's
        with self.assertRaises(ValueError):
            computed.change_custom(kept, {"name": "Broken", "formula": "[MAP] +"})
        changed = computed.change_custom(kept, {"id": computed.FIRST_CUSTOM, "name": "Fuel ΔP", "formula": "[Fuel pressure]-[MAP]-0.1"})
        self.assertEqual(changed[0]["formula"], "[Fuel pressure]-[MAP]-0.1")
        self.assertEqual([entry["id"] for entry in computed.change_custom(changed, drop=computed.FIRST_CUSTOM)], [computed.FIRST_CUSTOM + 1])

    def test_a_person_channel_may_use_those_before_it_and_is_worked_out_on_its_fastest_channel(self):
        log = a_log({FUEL_PRESSURE: (10, [3.0, 3.2, 3.4, 3.6]), MAP: (20, [0.0, 1.0])})
        kept = computed.change_custom([], {"name": "Fuel ΔP", "unit": "bar", "formula": "[Fuel pressure] - [MAP]"})
        kept = computed.change_custom(kept, {"name": "Twice", "unit": "bar", "formula": "[Fuel ΔP] * 2"})
        kept = computed.change_custom(kept, {"name": "Later", "unit": "", "formula": "[After it] + 1"})
        kept = computed.change_custom(kept, {"name": "After it", "unit": "", "formula": "[MAP]"})
        computed.attach(log, kept)
        difference, twice = log.channel(computed.FIRST_CUSTOM), log.channel(computed.FIRST_CUSTOM + 1)
        self.assertEqual(difference.every_ms, 10)
        # MAP read 0 at 20 ms and 1 at 40 ms: at 10 ms it holds its first reading, at 30 ms it lies half way
        self.assertEqual([round(value, 6) for value in difference.values], [3.0, 3.2, 2.9, 2.6])
        self.assertEqual([round(value, 6) for value in twice.values], [6.0, 6.4, 5.8, 5.2])
        self.assertIsNone(log.channel(computed.FIRST_CUSTOM + 2))           # uses one listed after it
        self.assertIsNotNone(log.channel(computed.FIRST_CUSTOM + 3))
        described = next(entry for entry in log.describe()["channels"] if entry["id"] == computed.FIRST_CUSTOM)
        json.dumps(log.describe(), allow_nan=False)
        self.assertEqual((described["label"], described["computed"], described["formula"]), ("Fuel ΔP", "custom", "[Fuel pressure] - [MAP]"))


@unittest.skipUnless(THERE, "the channels read out of FT Manager are not here")
class FtManagerMathTest(unittest.TestCase):
    def test_base_fuel_pressure_is_fuel_pressure_less_map_on_maps_clock(self):
        log = a_log({MAP: (20, [-0.5, 0.0, 1.0]), FUEL_PRESSURE: (10, [3.0, 3.1, 3.2, 3.3, 3.4, 3.5])})
        computed.attach(log)
        pressure = log.channel(computed.DIFF_PRESSURE)
        self.assertEqual((pressure.label, pressure.unit, pressure.every_ms), ("Base fuel pressure (differential)", "bar", 20))
        self.assertEqual([round(value, 6) for value in pressure.values], [3.6, 3.3, 2.5])

    def test_the_mean_exhaust_temperature_leaves_out_what_measures_nothing(self):
        log = a_log({EGT_1: (10, [700, 710, 3276.7]), EGT_2: (10, [720, 730, 740])})
        computed.attach(log)
        self.assertEqual(log.channel(computed.EGT_AVERAGE).values, [710.0, 720.0, 740.0])

    def test_one_the_log_recorded_itself_stays_as_recorded(self):
        log = a_log({MAP: (20, [0.0]), FUEL_PRESSURE: (20, [3.0]), computed.DIFF_PRESSURE: (20, [9.0])})
        computed.attach(log)
        self.assertEqual([channel.values for channel in log.channels if channel.id == computed.DIFF_PRESSURE], [[9.0]])


@unittest.skipUnless(THERE, "the channels read out of FT Manager are not here")
class EstimateTest(unittest.TestCase):
    def power(self, log, settings=None, number=computed.CRANK_POWER):
        computed.attach(log, [], settings or {})
        return worked(log, number).values[0]

    def test_at_the_best_mixture_and_timing_it_is_the_fuel_over_the_bsfc(self):
        log = engine(lam=0.82, advance=40.0)
        net = 280.0 * (9.31 - 1.05) / 9.31                   # the dead time flows no fuel
        self.assertAlmostEqual(self.power(log, {"bsfc": 0.85}), net / 0.85 * computed.HP, places=6)      # in kW
        self.assertAlmostEqual(worked(log, computed.BEST_POWER).values[0], net / 0.85 * computed.HP, places=6)
        self.assertAlmostEqual(worked(log, computed.AIR_FLOW).values[0], net * 9.0 * 0.82 * 453.59237 / 3600, places=6)   # g/s

    def test_fuel_the_air_cannot_burn_makes_no_power(self):
        # twice the fuel into the same air reads half the lambda: no more power, a little less
        lean, rich = self.power(engine(flow=200.0, lam=0.82)), self.power(engine(flow=200.0 * 0.82 / 0.55, lam=0.55))
        self.assertLess(rich, lean)
        self.assertGreater(rich, lean * 0.7)

    def test_mixture_costs_a_little_rich_and_more_lean_of_best(self):
        self.assertEqual(computed.mixture(0.82, 0.82), 1.0)
        self.assertAlmostEqual(computed.mixture(1.0, 0.88), 1 - computed.STOICH_COST)
        self.assertLess(computed.mixture(1.1, 0.88), computed.mixture(1.0, 0.88))
        self.assertGreater(computed.mixture(0.75, 0.88), 0.95)

    def test_timing_short_of_best_costs_torque_and_past_it_costs_nothing(self):
        best = computed.best_timing(32.0, 6.0, 1.0, 7000.0)
        self.assertEqual(best, 26.0)
        self.assertAlmostEqual(computed.timing(10.0), 0.96)
        self.assertEqual(computed.timing(-5.0), 1.0)
        tuned, retarded = self.power(engine(advance=best)), self.power(engine(advance=best - 10.0))
        self.assertAlmostEqual(retarded / tuned, 0.96)
        log = engine(advance=best - 10.0)
        computed.attach(log, [], {})
        self.assertAlmostEqual(worked(log, computed.TIMING_LOSS).values[0], 4.0)

    def test_best_timing_is_lower_at_low_engine_speed(self):
        self.assertAlmostEqual(computed.best_timing(30.0, 6.0, 0.0, 1000.0), 21.0)
        self.assertAlmostEqual(computed.best_timing(30.0, 6.0, -0.6, 2500.0), 25.5)    # (no more under vacuum)

    def test_stopped_or_cut_it_makes_nothing_and_without_lambda_it_says_nothing(self):
        self.assertEqual(self.power(engine(rpm=0.0)), 0.0)
        log = a_log({RPM: (20, [7000] * 2), FLOW_A: (20, [280, 0]), LAMBDA: (20, [0.82, 1.5])}, Tune(FuelType="Ethanol"))
        computed.attach(log, [], {})
        self.assertEqual(worked(log, computed.CRANK_POWER).values[1], 0.0)                # a fuel cut
        log = engine(lam=9.99)
        self.assertTrue(math.isnan(self.power(log)))
        stretch = worked(log, computed.CRANK_POWER).stretch(log.zero_s)
        self.assertEqual((stretch["samples"], stretch["values"]), (0, []))
        json.dumps(log.describe(), allow_nan=False)

    def test_a_gap_is_null_in_the_readings_and_left_out_of_their_extremes(self):
        log = a_log({RPM: (20, [7000] * 4), FLOW_A: (20, [280] * 4), LAMBDA: (20, [0.82, 9.99, 0.82, 0.82])}, Tune(FuelType="Ethanol"))
        computed.attach(log, [], {"bsfc": 0.8})
        stretch, kw = worked(log, computed.CRANK_POWER).stretch(log.zero_s), 350.0 * computed.HP
        self.assertEqual(stretch["values"], [kw, None, kw, kw])
        self.assertEqual((stretch["min"], stretch["max"], stretch["mean"]), (kw, kw, kw))
        json.dumps(stretch, allow_nan=False)

    def test_kept_in_kw_and_nm_and_the_drivetrains_loss(self):
        log = engine()
        computed.attach(log, [], {"drivetrain_loss": 20})
        kw = worked(log, computed.CRANK_POWER).values[0]
        self.assertAlmostEqual(worked(log, computed.WHEEL_POWER).values[0], kw * 0.8, places=6)
        self.assertAlmostEqual(worked(log, computed.CRANK_TORQUE).values[0], kw * 1000 / (7000 * math.pi / 30), places=6)
        self.assertEqual([worked(log, number).unit for number in (computed.CRANK_POWER, computed.CRANK_TORQUE, computed.AIR_FLOW)],
                         ["kW", "Nm", "g/s"])

    def test_the_fuel_comes_from_the_tune_and_the_bsfc_from_it_and_the_compression(self):
        use = computed.effective(engine(), {})
        self.assertEqual((use["fuel"], use["fuel_from"], use["bsfc_from"], use["dead_time_ms"]), ("Ethanol", "tune", "compression", 1.05))
        self.assertTrue(0.70 <= use["bsfc"] <= 0.95, use["bsfc"])         # FT Manager's help: E100 0.70 to 0.95
        gasoline = computed.effective(engine(tune=Tune(FuelType="Gasoline")), {})
        self.assertTrue(0.40 <= gasoline["bsfc"] <= 0.55, gasoline["bsfc"])
        higher = computed.effective(engine(), {"compression": 11.0})
        self.assertLess(higher["bsfc"], use["bsfc"])
        self.assertEqual(computed.effective(engine(tune=Tune()), {})["fuel_from"], "guess")

    def test_without_the_ecus_fuel_flow_it_is_the_total_flow_times_the_duty_cycle(self):
        log = a_log({RPM: (20, [7000] * 2), 98: (20, [50.0] * 2), LAMBDA: (20, [0.82] * 2)},
                    Tune(FuelType="Ethanol", InjBankA_TotalFlow=520))
        self.assertAlmostEqual(self.power(log, {"bsfc": 0.8}), 260.0 / 0.8 * computed.HP)

    def test_lambda_error_is_how_far_lambda_is_from_its_target(self):
        log = a_log({LAMBDA: (10, [0.88, 0.80, 9.99]), TARGET: (10, [0.80, 0.80, 0.80])})
        computed.attach(log)
        values = log.channel(computed.LAMBDA_ERROR).values
        self.assertAlmostEqual(values[0], 10.0)
        self.assertEqual(values[1], 0.0)
        self.assertTrue(math.isnan(values[2]))


class DisplayTest(unittest.TestCase):
    def test_the_ecus_own_screen_says_which_units_unless_a_person_chose(self):
        said = computed.display(Tune(**{"FuelType": "Ethanol", "AuxOutFlags7/FuelCalc_DensiCustom": "false"}))
        self.assertEqual(said["ecu"], {kind: None for kind in computed.DISPLAY})       # a tune that does not say
        self.assertEqual(said["stoich"], 9.0)
        self.assertEqual(computed.display(None), {"ecu": None, "fuel": None, "stoich": None, "density": None})   # no ECU
        tune = Tune(FuelType="Methanol")
        tune.settings.update({"Interface/UnitPower": "2", "Interface/UnitTorque": "1", "Interface/UnitFlow": "4",
                              "Interface/UnitPress": "1", "Interface/UnitLambda": "1"})
        said = computed.display(tune)
        self.assertEqual([said["ecu"][kind] for kind in ("power", "torque", "fuel_flow", "pressure", "lambda", "temperature")],
                         ["hp", "kgf·m", "cc/min", "psi", "AFR", None])          # (a kind the tune does not set)
        self.assertEqual((said["fuel"], said["stoich"], said["density"]), ("Methanol", 6.45, 0.792))
        tune.settings.update({"Config/AuxOutFlags7/FuelCalc_DensiCustom": "true", "Config/FuelCalc_Fuel_Density": "0.8"})
        self.assertEqual(computed.display(tune)["density"], 0.8)

    def test_a_persons_units_are_kept_as_chosen(self):
        units = computed.clean_units({"torque": "kgf·m", "power": "bogus", "colour": "red"})
        self.assertEqual((units["torque"], units["power"], len(units)), ("kgf·m", "ecu", len(computed.DISPLAY)))
        self.assertEqual(computed.clean_units({"power": "ecu"}, units)["torque"], "kgf·m")


class SettingsTest(unittest.TestCase):
    def test_what_is_wrong_is_said_when_asked_strictly_and_left_out_otherwise(self):
        for given in ({"bsfc": 9}, {"fuel": "Diesel"}, {"power_unit": "W"}, {"compression": "high"}, {"drivetrain_loss": None},
                      {"colour": 1}):
            with self.assertRaises(ValueError, msg=given):
                computed.clean_power(given, strict=True)
            self.assertEqual(computed.clean_power(given), computed.POWER_DEFAULTS)
        self.assertEqual(computed.clean_power({"bsfc": "0,8", "fuel": "E85"})["bsfc"], 0.8)
        self.assertIsNone(computed.clean_power({"bsfc": None}, {"bsfc": 0.8})["bsfc"])

    def test_they_are_kept_over_a_restart(self):
        path = os.path.join(tempfile.mkdtemp(), "prefs.json")
        prefs = Prefs(path)
        prefs.update({"power_estimate": {"bsfc": 0.8, "fuel": "Methanol"},
                      "computed_channels": [{"id": computed.FIRST_CUSTOM, "name": "ΔP", "unit": "bar", "formula": "[A] - [B]"},
                                            {"id": computed.FIRST_CUSTOM + 1, "name": "Bad", "formula": "[A] +"}]})
        again = Prefs(path)
        self.assertEqual((again.get("power_estimate")["bsfc"], again.get("power_estimate")["fuel"]), (0.8, "Methanol"))
        self.assertEqual([entry["name"] for entry in again.get("computed_channels")], ["ΔP"])


@unittest.skipUnless(THERE, "the channels read out of FT Manager are not here")
class OverHttpTest(unittest.TestCase):
    """The page asks for what a formula gives, keeps a person's channels and the estimate's settings."""

    def setUp(self):
        from fttune.server import serve
        from fttune.session import Session
        self.session = Session(prefs=Prefs(os.path.join(tempfile.mkdtemp(), "prefs.json")))
        self.addCleanup(self.session.close)
        shelf = logfile.Shelf(None)
        log = engine()
        shelf._added = [("engine.ftml", 0.0, 0, log, False, b"")]
        server = serve(self.session, port=0, shelf=shelf)
        self.addCleanup(server.shutdown)
        self.base = "http://127.0.0.1:%d" % server.server_address[1]

    def ask(self, path, body=None):
        request = urllib.request.Request(self.base + path, data=None if body is None else json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=10) as reply:
                return reply.status, json.loads(reply.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def test_a_formula_is_checked_kept_and_then_listed_with_the_log(self):
        status, answer = self.ask("/api/log/formula", {"file": "engine.ftml", "formula": "[RPM] / 1000"})
        self.assertEqual((status, answer), (200, {"samples": 10, "min": 7.0, "max": 7.0}))
        self.assertEqual(self.ask("/api/log/formula", {"file": "engine.ftml", "formula": "[RPM] /"})[0], 422)
        status, kept = self.ask("/api/log/computed", {"channel": {"name": "Krpm", "unit": "", "formula": "[RPM] / 1000"}})
        self.assertEqual((status, [entry["name"] for entry in kept]), (200, ["Krpm"]))
        status, summary = self.ask("/api/log?file=engine.ftml")
        listed = {channel["id"]: channel for channel in summary["channels"]}
        self.assertEqual((listed[computed.FIRST_CUSTOM]["label"], listed[computed.FIRST_CUSTOM]["max"]), ("Krpm", 7.0))
        self.assertEqual(summary["estimate"]["fuel"], "Ethanol")
        status, series = self.ask("/api/log/series?file=engine.ftml&channels=%d,%d" % (computed.FIRST_CUSTOM, computed.CRANK_POWER))
        self.assertEqual((status, len(series["series"])), (200, 2))

    def test_the_estimates_settings_say_what_is_wrong(self):
        status, answer = self.ask("/api/log/power", {"changes": {"bsfc": 5}})
        self.assertEqual(status, 422)
        self.assertIn("0.25", answer["error"])
        status, settings = self.ask("/api/log/power", {"changes": {"bsfc": 0.8, "fuel": "E85"}})
        self.assertEqual((status, settings["bsfc"], settings["fuel"]), (200, 0.8, "E85"))
        _, summary = self.ask("/api/log?file=engine.ftml")
        self.assertEqual((summary["estimate"]["fuel"], summary["estimate"]["bsfc"], summary["display"]["fuel"]), ("E85", 0.8, "Ethanol"))
        status, answer = self.ask("/api/log/power", {"changes": {"power_unit": "cv"}})      # units are the page's, for every value
        self.assertEqual(status, 422)


if __name__ == "__main__":
    unittest.main()
