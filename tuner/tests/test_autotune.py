"""Autotune: the controller in simulated time, the simulated engine it is rehearsed on, and the session that runs it.

The controller is tested against a small plant of this file's own, the simulated ECU's engine against its fuel
table; neither is a real engine, and nothing here says how a real ECU or a real lambda sensor behaves.
"""
import collections
import math
import os
import time
import unittest

from fttune import autotune
from fttune.tables import Table

SAMPLE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                      "installer-payload", "C:", "Fueltech", "_SAMPLE START MAPS", "Import Drag Race",
                      "FT550 VQ35DE 60-2 VVT.ftm")
ROWS = [1000.0, 1500.0, 2000.0, 2500.0, 3000.0, 3500.0, 4000.0]
COLUMNS = [-0.8, -0.6, -0.4, -0.2, 0.0, 0.5, 1.0]


def table_of(make):
    return [[make(r, c) for c in range(len(COLUMNS))] for r in range(len(ROWS))]


START = table_of(lambda r, c: round(2.0 + 0.3 * r + 0.4 * c, 3))


class Plant:
    """An engine for the controller to work on: a fuel table, what each cell of it should hold above the dead time
    (``need``, in effective fuel), a dead time, the time the exhaust takes to the sensor, and on request a closed
    loop of the ECU's, noise, and a table whose changes have ``power`` times the effect they should."""

    def __init__(self, cells=START, need=None, dead=0.0, delay=0.3, target=0.9, closed_loop=False, noise=0.0,
                 power=1.0):
        self.table = [list(line) for line in cells]
        self.start_eff = Table(None, ROWS, COLUMNS, [[v - dead for v in line] for line in cells])
        if need is None:
            need = [[v - dead for v in line] for line in cells]
        self.need = Table(None, ROWS, COLUMNS, need)
        self.dead, self.delay, self.target = dead, delay, target
        self.closed_loop, self.noise, self.power = closed_loop, noise, power
        self.correction = 0.0
        self.rpm, self.map, self.tps, self.temp = ROWS[3], COLUMNS[2], 30.0, 85.0
        self.fixed = {}                         # readings to report whatever the engine does
        self._exhaust = collections.deque()
        self.lam = target

    def at(self, t, dt):
        point = (self.rpm, self.map)
        eff = max(1e-6, Table(None, ROWS, COLUMNS, self.table).at(*point) - self.dead)
        if self.power != 1.0:
            first = self.start_eff.at(*point)
            eff = first * (eff / first) ** self.power
        burnt = self.target * self.need.at(*point) / (eff * (1.0 + self.correction / 100.0))
        self._exhaust.append((t + self.delay, burnt))
        while self._exhaust and self._exhaust[0][0] <= t + 1e-9:
            self.lam = self._exhaust.popleft()[1]
        read, applied = self.lam + self.noise * math.sin(t * 5.3), self.correction    # reported: what this burnt with
        if self.closed_loop:
            self.correction = max(-25.0, min(25.0, self.correction + (read / self.target - 1.0) * 100.0 * dt * 1.2))
        reading = {"rpm": self.rpm, "map": self.map, "tps": self.tps, "tps_rate": 0.0, "lam": read,
                   "target": self.target, "correction": applied, "temp": self.temp,
                   "pulse": Table(None, ROWS, COLUMNS, self.table).at(*point)}
        reading.update(self.fixed)
        return reading


def settings(**changes):
    """What these tests run with: the plant's delay exactly, and no window but the one a test sets."""
    given = {"rpm_min": 0, "temp_min": 0, "delay_fixed_s": 0.3, "delay_flow_s": 0.0}
    given.update(changes)
    return autotune.clean(given, strict=True)


def run(tuner, plant, seconds, t=0.0, dt=0.05, write=True, each=None):
    """Feed the controller the plant's readings for a while and write what it plans into the plant's table.
    Returns the time it ends at and every write, as {(row, column): value}."""
    writes = []
    for _ in range(int(round(seconds / dt))):
        t = round(t + dt, 6)
        tuner.feed(t, plant.at(t, dt))
        if write:
            due = tuner.plan(t)
            if due:
                for (r, c), value in due.items():
                    plant.table[r][c] = value
                tuner.wrote(t, due)
                writes.append(due)
        if each is not None:
            each(t)
    return t, writes


def tuner_for(plant, chosen, **options):
    return autotune.Tuner(ROWS, COLUMNS, plant.table, chosen, **options)


class ControllerTest(unittest.TestCase):
    def test_a_lean_cell_is_enriched_until_lambda_meets_the_target(self):
        plant = Plant(need=table_of(lambda r, c: START[r][c] * 1.10))
        tuner = tuner_for(plant, settings())
        highest = []
        _, writes = run(tuner, plant, 30, each=lambda t: highest.append(plant.table[3][2]))
        self.assertLess(abs(plant.table[3][2] / (START[3][2] * 1.10) - 1), 0.015)
        self.assertLessEqual(max(highest), START[3][2] * 1.12)
        self.assertLessEqual(len(writes), 12)

    def test_the_dead_time_is_left_out_of_what_is_scaled(self):
        cells = table_of(lambda r, c: 1.60)
        plant = Plant(cells, need=table_of(lambda r, c: (1.60 - 1.05) * 1.10), dead=1.05)
        tuner = tuner_for(plant, settings(), dead=1.05)
        run(tuner, plant, 30)
        self.assertAlmostEqual(plant.table[3][2], 1.655, delta=0.01)

    def test_the_ecus_own_correction_counts_as_error(self):
        plant = Plant(need=table_of(lambda r, c: START[r][c] * 1.08), closed_loop=True)
        tuner = tuner_for(plant, settings())
        run(tuner, plant, 40)
        self.assertAlmostEqual(plant.table[3][2] / START[3][2], 1.08, delta=0.015)
        self.assertLess(abs(plant.correction), 1.0)

    def test_a_reading_belongs_to_where_the_engine_was(self):
        plant = Plant(need=table_of(lambda r, c: START[r][c] * (1.10 if (r, c) == (1, 2) else 1.0)), delay=0.4)
        plant.rpm = ROWS[1]
        tuner = tuner_for(plant, settings(delay_fixed_s=0.4))
        t, _ = run(tuner, plant, 10)
        self.assertGreater(plant.table[1][2], START[1][2] * 1.03)          # the lean cell was found
        plant.rpm = ROWS[5]                                             # a step to a cell that is right
        seen = []
        run(tuner, plant, 10, t=t, each=lambda t: seen.append(plant.table[5][2]))
        self.assertEqual(set(seen), {START[5][2]})

    def test_between_cells_the_four_around_share_it(self):
        plant = Plant(need=table_of(lambda r, c: START[r][c] * 1.10))
        plant.rpm, plant.map = (ROWS[2] + ROWS[3]) / 2, (COLUMNS[2] + COLUMNS[3]) / 2
        tuner = tuner_for(plant, settings())
        run(tuner, plant, 60)
        four = [(2, 2), (2, 3), (3, 2), (3, 3)]
        moved = [plant.table[r][c] / START[r][c] - 1 for r, c in four]
        self.assertTrue(all(0 < m <= 0.105 for m in moved), moved)
        here = Table(None, ROWS, COLUMNS, plant.table).at(plant.rpm, plant.map)
        self.assertLess(abs(here / plant.need.at(plant.rpm, plant.map) - 1), 0.015)

    def test_nothing_is_learnt_outside_the_limits(self):
        lean = table_of(lambda r, c: START[r][c] * 1.10)
        cases = {
            "rpm": ({"rpm_min": 3000}, {}),
            "cold": ({"temp_min": 70}, {"temp": 40.0}),
            "lambda": ({}, {"lam": 0.0}),
            "lambda too": ({}, {"lam": 1.6}),
            "throttle": ({}, {"tps_rate": 100.0}),
            "target": ({}, {"target": 0.0}),
        }
        for name, (chosen, fixed) in cases.items():
            with self.subTest(name):
                plant = Plant(need=lean)
                plant.fixed = fixed
                tuner = tuner_for(plant, settings(**chosen))
                _, writes = run(tuner, plant, 10)
                self.assertEqual((writes, plant.table), ([], START))
                stats = tuner.snapshot(10.0, brief=True)["stats"]
                self.assertEqual(stats["used"], 0)
                self.assertGreater(stats["rejected"].get(name.split()[0], 0), 100, stats["rejected"])

    def test_a_cell_stops_at_its_limits(self):
        plant = Plant(need=table_of(lambda r, c: START[r][c] * 1.6), target=0.75)
        tuner = tuner_for(plant, settings(total_max=25))
        _, writes = run(tuner, plant, 60)
        self.assertAlmostEqual(plant.table[3][2], START[3][2] * 1.25, delta=0.0015)
        self.assertTrue(tuner.snapshot(60.0)["cells"]["flags"][3][2] & autotune.LIMIT)
        before = START[3][2]
        for due in writes:
            if (3, 2) in due:
                self.assertLessEqual(due[(3, 2)] / before - 1, 0.06 + 0.001)
                before = due[(3, 2)]

    def test_under_boost_fuel_is_only_added(self):
        def boosted(factor, **chosen):
            plant = Plant(need=table_of(lambda r, c: START[r][c] * factor))
            plant.map = COLUMNS[5]                                      # 0.5 bar
            return plant, tuner_for(plant, settings(**chosen))

        plant, tuner = boosted(0.90)
        run(tuner, plant, 20)
        self.assertEqual(plant.table[3][5], START[3][5])
        self.assertTrue(tuner.snapshot(20.0)["cells"]["flags"][3][5] & autotune.HELD)

        plant, tuner = boosted(1.15)
        first = {}

        def watch(t):
            if tuner.snapshot(t, brief=True)["stats"]["used"] and "used" not in first:
                first["used"] = t
            if plant.table[3][5] > START[3][5] and "enriched" not in first:
                first["enriched"] = t

        run(tuner, plant, 10, each=watch)
        self.assertLessEqual(first["enriched"] - first["used"], 0.6)

        plant, tuner = boosted(0.90, boost_rich_only=False)
        run(tuner, plant, 20)
        self.assertLess(plant.table[3][5], START[3][5])

    def test_propose_changes_nothing_until_asked(self):
        plant = Plant(need=table_of(lambda r, c: START[r][c] * 1.10))
        tuner = tuner_for(plant, settings(mode="propose"))
        t, writes = run(tuner, plant, 10)
        self.assertEqual((writes, plant.table), ([], START))
        proposed = tuner.snapshot(t)["cells"]["proposed"][3][2]
        self.assertGreater(proposed, START[3][2])
        self.assertEqual(tuner.plan(t), {})
        self.assertEqual(tuner.plan(t, force=True)[(3, 2)], proposed)

    def test_unvisited_neighbours_follow_by_a_share(self):
        need = table_of(lambda r, c: START[r][c] * (1.09 if (r, c) == (3, 3) else 1.0))

        def settled(**chosen):
            plant = Plant(need=need)
            plant.map = COLUMNS[3]
            tuner = tuner_for(plant, settings(**chosen))
            t, _ = run(tuner, plant, 30)
            return plant, tuner.snapshot(t)["cells"]

        plant, cells = settled()
        share = lambda r, c: math.log(plant.table[r][c] / START[r][c]) / math.log(plant.table[3][3] / START[3][3])
        self.assertTrue(1.07 < plant.table[3][3] / START[3][3] < 1.10)
        for r in range(1, 6):
            for c in range(1, 6):
                d = max(abs(r - 3), abs(c - 3))
                if d:
                    self.assertAlmostEqual(share(r, c), 0.5 ** d, delta=0.06, msg=(r, c))
                    self.assertEqual(cells["kind"][r][c], 2)
        self.assertEqual(cells["kind"][3][3], 1)

        plant, cells = settled(spread=0)
        self.assertEqual([v for r, line in enumerate(plant.table) for c, v in enumerate(line) if (r, c) != (3, 3)],
                         [v for r, line in enumerate(START) for c, v in enumerate(line) if (r, c) != (3, 3)])

        plant, cells = settled(rpm_min=ROWS[3])
        self.assertEqual(plant.table[2][3], START[2][3])                # below the window
        self.assertGreater(plant.table[4][3], START[4][3])

    def test_a_cell_read_and_found_right_holds_its_neighbours(self):
        # (3, 3) is 9 % lean, (3, 5) two columns on is right: the cell between them hears both, each a cell away
        need = table_of(lambda r, c: START[r][c] * (1.09 if (r, c) == (3, 3) else 1.0))
        plant = Plant(need=need)
        plant.map = COLUMNS[5]
        tuner = tuner_for(plant, settings())
        t, writes = run(tuner, plant, 10)
        self.assertEqual(writes, [])                                    # read, and nothing to change
        plant.map = COLUMNS[3]
        t, _ = run(tuner, plant, 30, t=t)
        moved = lambda r, c: math.log(plant.table[r][c] / START[r][c]) / math.log(plant.table[3][3] / START[3][3])
        self.assertTrue(1.07 < plant.table[3][3] / START[3][3] < 1.10)
        self.assertEqual(plant.table[3][5], START[3][5])                # nothing is carried to a cell that was read
        self.assertAlmostEqual(moved(3, 4), 0.25, delta=0.05)           # half of the mean of what its two neighbours say
        self.assertAlmostEqual(moved(3, 2), 0.5, delta=0.06)            # away from the cell that was read: as before

    def test_hunting_is_damped(self):
        plant = Plant(need=table_of(lambda r, c: START[r][c] * 1.10), power=3.0)
        tuner = tuner_for(plant, settings(gain=0.8))
        run(tuner, plant, 60)
        self.assertLess(abs(plant.lam / plant.target - 1), 0.03)

    def test_a_cell_whose_lambda_does_not_answer_is_left_alone(self):
        plant = Plant(need=table_of(lambda r, c: START[r][c] * 1.10), power=0.0)    # more fuel changes nothing
        tuner = tuner_for(plant, settings())
        t, writes = run(tuner, plant, 60)
        self.assertLessEqual(len([due for due in writes if (3, 2) in due]), 2)
        self.assertLessEqual(plant.table[3][2], START[3][2] * (1 + 2 * 0.06) + 0.001)
        self.assertTrue(tuner.snapshot(t)["cells"]["flags"][3][2] & autotune.STUCK)
        self.assertEqual(tuner.snapshot(t, brief=True)["stats"]["stuck"], 1)

    def test_a_cell_between_others_that_answers_in_part_is_not_stuck(self):
        plant = Plant(need=table_of(lambda r, c: START[r][c] * 1.10))
        plant.rpm = ROWS[3] + 0.25 * (ROWS[4] - ROWS[3])                 # weights 0.75 and 0.25
        tuner = tuner_for(plant, settings())
        stuck = []
        run(tuner, plant, 60, each=lambda t: stuck.append(
            any(flags & autotune.STUCK for line in tuner.snapshot(t)["cells"]["flags"] for flags in line)))
        self.assertFalse(any(stuck))
        here = Table(None, ROWS, COLUMNS, plant.table).at(plant.rpm, plant.map)
        self.assertLess(abs(here / plant.need.at(plant.rpm, plant.map) - 1), 0.015)

    def test_someone_elses_change_becomes_the_new_start(self):
        plant = Plant(need=table_of(lambda r, c: START[r][c] * 1.10))
        tuner = tuner_for(plant, settings())
        t, _ = run(tuner, plant, 1.5)                                   # some evidence, nothing written yet
        theirs = [list(line) for line in plant.table]
        theirs[3][2] = 4.444
        self.assertEqual(tuner.table_is(t, theirs), [(3, 2)])
        cells = tuner.snapshot(t)["cells"]
        self.assertEqual((cells["base"][3][2], cells["now"][3][2], cells["kind"][3][2]), (4.444, 4.444, 0))
        self.assertEqual((cells["seen"][3][2], cells["error"][3][2]), (0.0, None))
        self.assertEqual(tuner.restore(), {})

    def test_what_the_ecu_lost_is_proposed_again_and_written_when_asked(self):
        plant = Plant(need=table_of(lambda r, c: START[r][c] * 1.10))
        tuner = tuner_for(plant, settings())
        t, writes = run(tuner, plant, 30)
        ran = [list(line) for line in plant.table]
        changed = {(r, c) for r, line in enumerate(ran) for c, value in enumerate(line) if value != START[r][c]}
        self.assertTrue(writes and changed)
        back = [list(line) for line in START]                       # switched off before a save: as at the start...
        back[0][0] = 9.999                                          # ...but for a cell someone changed meanwhile
        lost = tuner.came_back(back)
        self.assertEqual(set(lost), changed - {(0, 0)})
        found = tuner.snapshot(t)
        self.assertEqual(found["cells"]["now"], back)
        self.assertEqual({cell: found["cells"]["proposed"][cell[0]][cell[1]] for cell in lost},
                         {cell: ran[cell[0]][cell[1]] for cell in lost})
        self.assertEqual((found["cells"]["base"][0][0], found["cells"]["proposed"][0][0]), (9.999, None))
        self.assertEqual((found["stats"]["changed"], found["stats"]["proposed"]), (0, len(lost)))
        self.assertEqual(tuner.restore(), {})                       # the ECU holds what the run began with
        due = tuner.plan(t, force=True)
        self.assertEqual(due, {cell: ran[cell[0]][cell[1]] for cell in lost})
        tuner.wrote(t, due)
        found = tuner.snapshot(t)
        self.assertEqual((found["stats"]["changed"], found["stats"]["proposed"]), (len(lost), 0))
        self.assertEqual(found["log"][0]["kind"], "again")
        tuner.came_back(back)                                       # lost once more, and this time put back
        tuner.wrote(t, {}, back=True)
        found = tuner.snapshot(t)
        self.assertEqual((found["stats"]["proposed"], found["stats"]["writes"]), (0, len(writes) + 1))

    def test_a_run_taken_up_from_its_record_is_the_run_it_was(self):
        import json
        plant = Plant(need=table_of(lambda r, c: START[r][c] * 1.10))
        tuner = tuner_for(plant, settings())
        t, _ = run(tuner, plant, 30)
        tuner.came_back(START)                                      # with something proposed again, too
        kept = json.loads(json.dumps(tuner.record(t)))
        again = autotune.Tuner.taken_up(kept, settings(), t + 100.0)
        before, after = tuner.snapshot(t), again.snapshot(t + 100.0)
        settled = lambda grid: [[flags & ~autotune.SETTLING for flags in line] for line in grid]
        for name in ("base", "now", "kind", "proposed", "error", "seen", "age"):
            self.assertEqual(after["cells"][name], before["cells"][name], name)
        self.assertEqual(settled(after["cells"]["flags"]), settled(before["cells"]["flags"]))
        self.assertEqual(after["stats"], before["stats"])
        self.assertEqual(after["log"], before["log"])
        self.assertEqual(after["seconds"], before["seconds"])

    def test_a_cell_at_or_under_the_dead_time_still_moves_and_never_goes_negative(self):
        for value, factor in ((1.05, 1.10), (0.80, 1.10), (1.05, 0.75), (0.80, 0.75)):
            with self.subTest(value=value, factor=factor):
                cells = table_of(lambda r, c: value)
                # the engine's own dead time is what the controller works with for so small a pulse (0.8 of it), so
                # that its corrections answer as they should
                plant = Plant(cells, need=table_of(lambda r, c: 0.2 * value * factor), dead=0.8 * value)
                tuner = tuner_for(plant, settings(), dead=1.05)
                lowest = []
                run(tuner, plant, 30, each=lambda t: lowest.append(plant.table[3][2]))
                self.assertGreater(min(lowest), 0)
                self.assertNotEqual(plant.table[3][2], value)
                self.assertEqual(plant.table[3][2] > value, factor > 1)

    def test_two_readings_at_the_same_instant_do_no_harm(self):
        plant = Plant(need=table_of(lambda r, c: START[r][c] * 1.10))
        tuner = tuner_for(plant, settings())
        t, _ = run(tuner, plant, 3, write=False)
        before = tuner.snapshot(t)
        reading = plant.at(t, 0.0)
        tuner.feed(t, reading)
        tuner.feed(t, reading)
        after = tuner.snapshot(t)
        self.assertEqual((after["seconds"], after["cells"]["seen"]), (before["seconds"], before["cells"]["seen"]))
        self.assertEqual(after["stats"]["used"], before["stats"]["used"])

    def test_a_gap_in_the_readings_starts_afresh(self):
        plant = Plant(need=table_of(lambda r, c: START[r][c] * 1.10))
        tuner = tuner_for(plant, settings())
        t, _ = run(tuner, plant, 5, write=False)
        used = tuner.snapshot(t, brief=True)["stats"]["used"]
        t += 1.0                                                        # a second without readings
        tuner.feed(t, plant.at(t, 0.05))
        found = tuner.snapshot(t, brief=True)
        self.assertEqual((found["now"]["gate"], found["seconds"]), ("starting", 4.95))
        run(tuner, plant, 1.0, t=t, write=False)                        # the settling time
        self.assertEqual(tuner.snapshot(t, brief=True)["stats"]["used"], used)

    def test_settings_are_checked(self):
        gentle = autotune.clean({"level": "gentle"})
        self.assertEqual({name: gentle[name] for name in autotune.LEVELS["gentle"]}, autotune.LEVELS["gentle"])
        self.assertEqual(gentle["level"], "gentle")
        self.assertEqual(autotune.clean({"gain": 0.4}, gentle)["level"], "custom")
        self.assertEqual(autotune.clean({"level": "fast", "gain": 0.8})["level"], "fast")
        self.assertNotIn("bogus", autotune.clean({"bogus": 1}))
        self.assertEqual(autotune.clean({"gain": 3})["gain"], 0.5)                  # left out
        with self.assertRaises(ValueError) as caught:
            autotune.clean({"gain": 3}, strict=True)
        self.assertIn("gain", str(caught.exception))
        with self.assertRaises(ValueError):
            autotune.clean({"rpm_min": 3000, "rpm_max": 2000}, strict=True)
        self.assertEqual(autotune.clean({"rpm_max": None, "target": 0.9, "dead_time": "ecu"})["target"], 0.9)
        self.assertEqual(set(autotune.clean({})), set(autotune.DEFAULTS))

    def test_a_32_by_32_table_keeps_up(self):
        rows, columns = [500.0 + 250 * i for i in range(32)], [-1.0 + 0.1 * j for j in range(32)]
        tuner = autotune.Tuner(rows, columns, [[3.0] * 32 for _ in range(32)], settings(), step=0.001)
        started = time.monotonic()
        for i in range(2000):
            t = i * 0.04
            tuner.feed(t, {"rpm": 1000 + 2 * i, "map": -0.8 + 0.0005 * i, "tps": 20.0, "tps_rate": 0.0, "lam": 0.95,
                           "target": 0.9, "correction": 0.0, "temp": 85.0, "pulse": 3.0})
            due = tuner.plan(t)
            if due:
                tuner.wrote(t, due)
        self.assertLess((time.monotonic() - started) / 2000, 0.001)


def reading_of(values):
    """A live packet of the simulated engine, as the session hands one to the controller."""
    return {"rpm": values[24], "map": values[1], "tps": values[0], "tps_rate": values.get(230), "lam": values[231],
            "target": values[151], "correction": values[152], "temp": values[3], "pulse": values[25]}


@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample maps are not here")
class SimulatedEngineTest(unittest.TestCase):
    """The simulated ECU's engine, whose lambda follows its fuel table, and autotune on it."""

    def setUp(self):
        from fttune import mapfile
        self.tune = mapfile.MapFile(SAMPLE)

    def drive(self, closed_loop, write, laps=6):
        """Six laps of the driving cycle at 25 readings a second; the errors of the readings used in the last lap."""
        from fttune import demo
        engine = demo.Engine(self.tune, closed_loop=closed_loop)
        fuel = engine.fuel
        tuner = autotune.Tuner(fuel.rows, fuel.columns, fuel.cells, autotune.clean({}), dead=engine.dead,
                               target_table=self.tune.table(430))
        lap = sum(step[0] for step in engine.CYCLE)
        errors, dt = [], 0.04
        for i in range(1, int(laps * lap / dt) + 1):
            t = i * dt
            tuner.feed(t, reading_of(engine.at(t, dt)))
            now = tuner.snapshot(t, brief=True)["now"]
            if t > (laps - 1) * lap and now["gate"] == "ok":
                errors.append(abs(now["error"]) / 100.0)
            due = tuner.plan(t) if write else {}
            if due:
                for (r, c), value in due.items():
                    engine.fuel.cells[r][c] = value
                tuner.wrote(t, due)
        return sum(errors) / len(errors), tuner

    def test_the_simulated_engine_is_off_its_target_where_its_tune_is_wrong(self):
        from fttune import demo
        engine = demo.Engine(self.tune, closed_loop=False)
        worst = 0.0
        for i in range(1, int(36.0 / 0.04)):
            values = engine.at(i * 0.04, 0.04)
            if values[25] > 0:                                          # not on the overrun
                worst = max(worst, abs(values[231] / engine.lambda_target - 1))
        self.assertGreater(worst, 0.05)

    def test_autotune_brings_the_simulated_engine_to_its_target(self):
        for closed_loop in (False, True):
            with self.subTest(closed_loop=closed_loop):
                tuned, tuner = self.drive(closed_loop, write=True)
                left, _ = self.drive(closed_loop, write=False)
                self.assertLess(tuned, 0.02)
                self.assertLess(tuned, left / 3)
                self.assertGreater(tuner.snapshot(0, brief=True)["stats"]["changed"], 10)

    def test_the_simulated_ecu_runs_on_what_was_written_to_it(self):
        from fttune import catalog, demo, tables, unit
        from fttune.link import Link
        device = demo.DemoUnit(self.tune, active_slot=0)
        link = Link(device, poll_ms=5).start()
        self.addCleanup(link.close)
        ecu = unit.Unit(link)
        kind = catalog.tables(self.tune.compat)[42]
        written, _ = tables.patch(kind, ecu.read_parameter(42, slot=0), {(5, 5): 7.777})
        self.assertTrue(ecu.acknowledged(unit.ram_write_request(42, written, 0)))
        self.assertEqual(device.engine.fuel.cells[5][5], 7.777)
        device.restart()
        self.assertEqual(device.engine.fuel.cells[5][5], self.tune.table(42).cells[5][5])


def wait_for(condition, seconds=3.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = condition()
        if value:
            return value
        time.sleep(0.02)
    return condition()


FAST = {"rpm_min": 500, "temp_min": 0, "level": "fast", "evidence_s": 0.3, "write_every_s": 0.25}
RAM, FLASH = 513, 514


@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample maps are not here")
class SessionTest(unittest.TestCase):
    """The session runs autotune against the simulated ECU, in real time."""

    def setUp(self):
        import shutil
        import tempfile
        from fttune.session import Session
        self.folder = tempfile.mkdtemp(prefix="fttune-test-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.session = Session(journal=self.folder, check_every_s=0.1, stalled_after_s=0.4)
        self.addCleanup(self.session.close)

    def simulated(self):
        self.session.open_demo(SAMPLE)
        wait_for(lambda: self.session.frame()["slot"] is not None and self.session.frame()["values"])
        return self.session.demo

    def brief(self, session=None):
        return (session or self.session).autotune_state(brief=True)

    def changing(self, seconds=20):
        """Wait until the run has changed a cell of the ECU's table."""
        self.assertTrue(wait_for(lambda: self.brief()["stats"]["changed"] > 0, seconds), self.brief())

    def original(self):
        from fttune import mapfile
        return mapfile.MapFile(SAMPLE).table(42).cells

    def test_autotune_changes_the_ecus_table_and_says_what_it_did(self):
        device = self.simulated()
        started = self.session.autotune_start(FAST)
        self.assertEqual((started["state"], started["who"], started["table"]["parameter"]), ("running", "page", 42))
        self.changing()
        writes = [command for command, _ in device.requests if command in (RAM, FLASH)]
        self.assertIn(RAM, writes)
        self.assertNotIn(FLASH, writes)
        state = self.session.state()
        self.assertEqual(state["autotune"]["state"], "running")
        self.assertTrue(state["edit"]["changes"])
        self.assertEqual({c["parameter"] for c in state["edit"]["changes"]}, {42})
        found = self.session.autotune_state()
        self.assertTrue(found["log"])
        self.assertEqual(len(found["cells"]["now"]), 24)
        self.assertEqual(self.session.autotune_stop()["state"], "stopped")
        self.session.edit_undo()                                        # the whole run is one step
        self.assertEqual(self.session.table(42, fresh=True)["cells"], self.original())
        self.assertEqual(self.session.state()["edit"]["undo"], 0)

    def test_propose_only_runs_on_a_locked_ecu_and_writes_nothing(self):
        from fttune import demo, mapfile
        from fttune.session import Session
        device = demo.DemoUnit(mapfile.MapFile(SAMPLE))
        session = Session(journal=self.folder, check_every_s=0.1, stalled_after_s=0.4)
        self.addCleanup(session.close)
        session.follow(lambda: device, "usb")                           # taken for a real ECU: writing is locked
        wait_for(lambda: session.frame()["age"] is not None and session.frame()["slot"] is not None)
        with self.assertRaises(ValueError) as caught:
            session.autotune_start(FAST)
        self.assertIn("--allow-writes", str(caught.exception))
        self.assertIn("Propose only", str(caught.exception))
        self.assertEqual(session.autotune_start(dict(FAST, mode="propose"))["state"], "running")
        self.assertTrue(wait_for(lambda: self.brief(session)["stats"]["proposed"] > 0, 20), self.brief(session))
        with self.assertRaises(ValueError):
            session.autotune_apply()
        self.assertNotIn(RAM, [command for command, _ in device.requests])

    def test_it_stops_when_the_ecu_goes_away(self):
        device = self.simulated()
        self.session.autotune_start(FAST)
        device.silent = True
        self.assertTrue(wait_for(lambda: self.brief()["state"] == "stopped" and self.brief()["said"], 10), self.brief())

    def test_it_stops_when_the_table_was_changed_on_the_ecu(self):
        from fttune import catalog, tables
        device = self.simulated()
        self.session.autotune_start(FAST)
        self.changing()
        kind = catalog.tables(172)[42]
        with device._lock:                                              # as from the ECU's own screen
            theirs, _ = tables.patch(kind, device.working[(0, 42)], {(23, 10): 9.999})
            device.working[(0, 42)] = theirs
        self.assertTrue(wait_for(lambda: self.brief()["state"] == "stopped", 20), self.brief())
        self.assertIn("changed on the ECU", self.brief()["said"])
        self.assertEqual(device.working[(0, 42)], theirs)              # not written over

    def test_a_stopped_run_is_resumed_and_reset_forgets_it(self):
        self.simulated()
        self.session.autotune_start(FAST)
        self.changing()
        stopped = self.session.autotune_stop()
        self.assertEqual(stopped["state"], "stopped")
        with_record = stopped["stats"]["writes"]
        resumed = self.session.autotune_start()
        self.assertEqual(resumed["state"], "running")
        self.assertGreaterEqual(resumed["stats"]["writes"], with_record)        # the same run, going on
        with self.assertRaises(ValueError):
            self.session.autotune_reset()                               # not while it runs
        self.session.autotune_stop()
        self.assertEqual(self.session.autotune_reset()["state"], "idle")
        self.assertNotIn("stats", self.brief())

    def test_put_back_gives_the_table_what_it_held(self):
        self.simulated()
        self.session.autotune_start(FAST)
        self.changing()
        back = self.session.autotune_put_back()
        self.assertEqual((back["state"], back["stats"]["changed"]), ("stopped", 0))
        self.assertEqual(self.session.table(42, fresh=True)["cells"], self.original())
        self.assertEqual(back["log"][0]["kind"], "back")

    def test_what_the_ecu_lost_while_it_was_away_is_proposed_again_and_applied(self):
        device = self.simulated()
        self.session.autotune_start(FAST)
        self.changing()
        self.session.autotune_stop()
        ran = self.session.autotune_state()["cells"]["now"]
        device.silent = True                                            # the cable...
        self.assertTrue(wait_for(lambda: not self.session.connected, 10))
        device.restart()                                                # ...and the ignition off and on meanwhile
        device.silent = False
        self.assertTrue(wait_for(lambda: self.brief()["stats"]["proposed"] > 0, 10), self.brief())
        found = self.session.autotune_state()
        self.assertEqual((found["state"], found["stats"]["changed"]), ("stopped", 0))
        self.assertEqual(found["cells"]["now"], self.original())
        self.assertIn("came back without", found["said"])
        self.assertTrue(found["can_write"])
        applied = self.session.autotune_apply()
        self.assertEqual((applied["stats"]["proposed"], applied["log"][0]["kind"], applied["said"]), (0, "again", None))
        self.assertEqual(self.session.table(42, fresh=True)["cells"], ran)

    def test_a_real_ecus_run_is_kept_on_disk_and_taken_up_by_the_next_start(self):
        from fttune import demo, mapfile
        from fttune.session import Session
        device = demo.DemoUnit(mapfile.MapFile(SAMPLE))

        def started():
            session = Session(journal=self.folder, check_every_s=0.1, stalled_after_s=0.4, allow_writes=True)
            self.addCleanup(session.close)
            session.follow(lambda: device, "usb")                       # taken for a real ECU
            wait_for(lambda: session.frame()["age"] is not None and session.frame()["slot"] is not None)
            return session

        first = started()
        first.autotune_start(FAST)
        self.assertTrue(wait_for(lambda: self.brief(first)["stats"]["changed"] > 0, 20), self.brief(first))
        first.autotune_stop()
        ran = first.autotune_state()["cells"]["now"]
        first.close()                                                   # fttune closed...
        device.restart()                                                # ...and the ignition off and on
        second = started()
        self.assertTrue(wait_for(lambda: self.brief(second).get("stats", {}).get("proposed", 0) > 0, 10),
                        self.brief(second))
        self.assertEqual(self.brief(second)["state"], "stopped")
        second.autotune_apply()
        self.assertEqual(second.table(42, fresh=True)["cells"], ran)
        kept = [name for name in os.listdir(self.folder) if name.endswith("-autotune.json")]
        self.assertEqual(len(kept), 1)
        second.autotune_reset()                                         # forgotten here, and on disk
        self.assertFalse([name for name in os.listdir(self.folder) if name.endswith("-autotune.json")])

    def test_an_agent_is_held_to_its_level_and_to_the_switch(self):
        self.simulated()
        own = {"rpm_min": 500, "temp_min": 0}
        with self.assertRaises(ValueError) as caught:
            self.session.agent_autotune("start", {"settings": own})
        self.assertIn("switched on", str(caught.exception))
        self.session.agent_allow(True)
        self.session.agent_limits(level="careful")
        started = self.session.agent_autotune("start", {"settings": own})
        self.assertEqual((started["state"], started["who"]), ("running", "agent"))
        self.assertEqual((started["settings"]["step_max"], started["settings"]["total_max"]), (5, 25))
        self.assertEqual(self.session.prefs.get("autotune")["step_max"], 6)
        self.session.agent_allow(False)
        self.assertEqual(self.brief()["state"], "stopped")
        self.assertTrue(self.brief()["said"])
        self.session.autotune_start(FAST)                               # a person's run
        self.session.agent_allow(True)
        for action, body in (("settings", {"gain": 0.3}), ("start", {}), ("apply", {}), ("put_back", {})):
            with self.assertRaises(ValueError) as caught:
                self.session.agent_autotune(action, body)
            self.assertIn("person", str(caught.exception))
        self.assertEqual(self.session.agent_autotune("stop", {})["state"], "stopped")
        taken = self.session.agent_autotune("start", {})               # after a person's run: a new one
        self.assertEqual((taken["who"], taken["stats"]["writes"]), ("agent", 0))


@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample maps are not here")
class OverHttpTest(unittest.TestCase):
    """What the page and the agent tools are given, over a served simulated ECU."""

    def setUp(self):
        from fttune import agent
        from fttune.server import serve
        from fttune.session import Session
        self.session = Session(check_every_s=0.1, stalled_after_s=0.4)
        self.addCleanup(self.session.close)
        self.session.open_demo(SAMPLE)
        served = serve(self.session, port=0)
        self.addCleanup(served.shutdown)
        self.url = "http://127.0.0.1:%d" % served.server_address[1]
        self.app = agent.App(self.url)
        wait_for(lambda: self.session.frame()["slot"] is not None and self.session.frame()["values"])

    def get(self, path):
        import json
        import urllib.request
        with urllib.request.urlopen(self.url + path) as reply:
            return json.loads(reply.read())

    def post(self, path, body, kind="application/json"):
        import json
        import urllib.error
        import urllib.request
        request = urllib.request.Request(self.url + path, data=json.dumps(body).encode(), method="POST",
                                         headers={"Content-Type": kind})
        try:
            with urllib.request.urlopen(request) as reply:
                return reply.status, json.loads(reply.read())
        except urllib.error.HTTPError as exc:
            with exc:
                return exc.code, json.loads(exc.read())

    def test_the_page_is_given_autotune_and_its_settings_are_checked(self):
        idle = self.get("/api/autotune")
        self.assertEqual((idle["state"], idle["table"]["parameter"], idle["table"]["load"], idle["can"]),
                         ("idle", 42, "map", True))
        self.assertEqual(set(idle["settings"]), set(autotune.DEFAULTS))
        self.assertEqual(set(idle["levels"]), {"gentle", "normal", "fast"})
        self.assertEqual(idle["now"]["gate"], "idle")
        state = self.get("/api/state")
        self.assertEqual((state["page"], state["autotune"]["state"]), (17, "idle"))
        self.assertIn("autotune", state["prefs"])
        self.assertEqual(self.post("/api/autotune/settings", {"gain": 0.3}, kind="text/plain")[0], 415)
        status, refused = self.post("/api/autotune/settings", {"gain": 3})
        self.assertEqual(status, 422)
        self.assertIn("gain", refused["error"])
        status, taken = self.post("/api/autotune/settings", {"gain": 0.3})
        self.assertEqual((status, taken["settings"]["gain"], taken["settings"]["level"]), (200, 0.3, "custom"))
        self.assertEqual(self.session.prefs.get("autotune")["gain"], 0.3)

    def test_an_agent_starts_watches_and_stops_it(self):
        from fttune import agent
        with self.assertRaises(agent.ToolError) as caught:
            self.app.autotune_start(rpm_min=500, temp_min=0)
        self.assertIn("switched on", str(caught.exception))
        self.session.agent_allow(True)
        started = self.app.autotune_start(rpm_min=500, temp_min=0)
        self.assertEqual((started["state"], started["started_by"], started["settings"]["rpm_min"]),
                         ("running", "agent", 500))
        status = self.app.autotune_status()
        self.assertEqual(status["state"], "running")
        self.assertIn("Bank B", status["note"])
        running = self.post("/api/autotune/start", {})[1]              # the page sees the agent's run
        self.assertEqual(running.get("error"), "Autotune is running already: stop it first.")
        self.assertEqual(self.app.autotune_stop()["state"], "stopped")
        self.assertEqual(self.get("/api/autotune?brief=1").get("cells", "left out"), "left out")


if __name__ == "__main__":
    unittest.main()
