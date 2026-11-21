"""The ECU's inputs and outputs: its real-time packet read where FT Manager reads it, the request that has it switch
an output on, and a test held through a session: what is refused, what is asked of the ECU, and when it ends."""
import json
import os
import tempfile
import time
import unittest
import urllib.error
import urllib.request

from fttune import demo, mapfile, pins
from fttune.server import serve
from fttune.session import Session
from ftflash import model

from tests.test_session import SAMPLE, wait_for

TEST = pins.TEST_PARAMETER.to_bytes(2, "big") + bytes(2)


def packet_of(version, flags=(), inputs=(), outputs=(), on=(), faults=()):
    """A real-time packet of one layout version, with these flags set, these inputs ((number, channel, millivolts,
    status byte)) and these outputs ((number, function)), the pins of ``on`` and the faults of ``faults`` set."""
    flag_bytes, inputs_at, input_count, output_count = pins.LAYOUTS[version]
    outputs_at = inputs_at + 7 * input_count
    body = bytearray(outputs_at + 2 * output_count + 8)
    body[0:2] = version.to_bytes(2, "big")
    for n in flags:
        body[2 + n // 8] |= 0x80 >> n % 8
    for index in range(input_count):
        body[inputs_at + 7 * index:inputs_at + 7 * index + 2] = b"\xff\xff"
    for number, channel, millivolts, status in inputs:
        at = inputs_at + 7 * (number - 1)
        body[at:at + 7] = channel.to_bytes(2, "big") + millivolts.to_bytes(2, "big", signed=True) + bytes(2) + bytes([status])
    for number, function in outputs:
        body[outputs_at + 2 * (number - 1):outputs_at + 2 * number] = function.to_bytes(2, "big")
    for at, numbers in ((outputs_at + 2 * output_count, on), (outputs_at + 2 * output_count + 4, faults)):
        for number in numbers:
            body[at + (number - 1) // 8] |= 0x80 >> (number - 1) % 8
    return bytes(body)


class ReadTest(unittest.TestCase):
    def test_packet_is_read_where_ft_manager_reads_it(self):
        seen = pins.read(packet_of(14, flags=(pins.ENGINE_STARTED, pins.IGNITION_ON),
                                   inputs=[(1, 0, 612, 0x01), (5, 3, 2431, 0x82), (20, 8, -5, 0x41)],
                                   outputs=[(1, 257), (9, 769), (20, 1282), (32, 1541)], on=(9, 32), faults=(1,)))
        self.assertEqual((seen.version, seen.engine_started, seen.ignition, seen.usb_power, seen.test_running, seen.ftspark),
                         (14, True, True, False, False, False))
        self.assertEqual((len(seen.inputs), len(seen.outputs)), (20, 32))
        first, fifth, last = seen.inputs[0], seen.inputs[4], seen.inputs[19]
        self.assertEqual((first.number, first.measure, first.volts, first.state), (1, 0, 0.612, pins.INPUT_OK))
        self.assertEqual((fifth.measure, fifth.volts, fifth.state, fifth.overflow, fifth.underflow), (3, 2.431, pins.INPUT_ERROR, True, False))
        self.assertEqual((last.volts, last.state, last.underflow), (-0.005, pins.INPUT_OK, True))
        self.assertEqual(seen.inputs[1].measure, pins.NO_MEASURE)
        self.assertEqual([(o.number, o.function, o.on, o.fault) for o in seen.outputs if o.function],
                         [(1, 257, False, True), (9, 769, True, False), (20, 1282, False, False), (32, 1541, True, False)])

    def test_older_layouts_have_fewer_flags_inputs_and_outputs(self):
        seen = pins.read(packet_of(2, flags=(pins.USB_POWER, pins.TEST_RUNNING), inputs=[(11, 1, 5000, 1)], outputs=[(20, 1283)], on=(20,)))
        self.assertEqual((seen.usb_power, seen.test_running, seen.engine_started), (True, True, False))
        self.assertEqual((len(seen.inputs), len(seen.outputs), seen.inputs[10].volts, seen.outputs[19].on), (11, 20, 5.0, True))

    def test_packet_cut_short_or_of_an_unknown_layout_is_not_read(self):
        whole = packet_of(14)
        self.assertIsNone(pins.read(whole[:-1]))
        self.assertIsNone(pins.read((15).to_bytes(2, "big") + whole[2:]))
        self.assertIsNone(pins.read(b"\x00"))

    def test_every_layout_keeps_its_inputs_after_the_map_slot(self):
        # the same code of FT Manager's was walked twice (ftflash.model for the map slot): the two agree on what
        # there is, and the flags end before the slot, the slot before the inputs
        self.assertEqual(set(pins.LAYOUTS), set(model.ACTIVE_MAP_OFFSET))
        for version, (flag_bytes, inputs_at, _, _) in pins.LAYOUTS.items():
            self.assertLess(pins.FLAGS_AT + flag_bytes, model.ACTIVE_MAP_OFFSET[version] + 1)
            self.assertLess(model.ACTIVE_MAP_OFFSET[version] + 1, inputs_at)


class RequestTest(unittest.TestCase):
    def test_request_is_the_packet_ft_manager_sends(self):
        raw = pins.test_request(9, slot=0, product_id=550)
        self.assertEqual(raw[3:7], bytes([2, 1, 0, 8]))                 # command 513, eight bytes
        self.assertEqual(raw[7:15], bytes([0, 207, 0, 0, 0, 9, 1, 244]))   # parameter 207, place 0 0, output 9, 500
        self.assertEqual(pins.test_request(9, slot=2)[1:3], pins.test_request(9, slot=2)[1:3])
        self.assertNotEqual(pins.test_request(9, slot=2)[1:3], raw[1:3])   # addressed to the map in use

    def test_ft450_counts_its_outputs_without_two(self):
        number = lambda raw: int.from_bytes(raw[11:13], "big")
        self.assertEqual([number(pins.test_request(n, product_id=450)) for n in (1, 6, 7, 9, 17)], [1, 6, 5, 7, 15])
        self.assertEqual([number(pins.test_request(n, product_id=600)) for n in (6, 7, 9)], [6, 7, 9])

    def test_functions_are_told_apart_by_what_they_switch(self):
        kinds = {key: pins.kind(pins.function_number(key)) for key in (
            "Inj_A_Cil_1", "Inj_B_Cil_4", "Inj_A_Cil_2_Aux", "Ign_Cil_1", "Ign_Leading_2", "STARTER", "Wet_Nitro_1", "ProNitro_3",
            "Bomba", "TransbreakPulse", "LINELOCK", "Eletro_1", "Com_Var", "TACO")}
        self.assertEqual(kinds, {
            "Inj_A_Cil_1": "injector", "Inj_B_Cil_4": "injector", "Inj_A_Cil_2_Aux": "injector", "Ign_Cil_1": "coil",
            "Ign_Leading_2": "coil", "STARTER": "starter", "Wet_Nitro_1": "nitrous", "ProNitro_3": "nitrous", "Bomba": "fuel",
            "TransbreakPulse": "vehicle", "LINELOCK": "vehicle", "Eletro_1": "other", "Com_Var": "other", "TACO": "other"})
        self.assertIsNone(pins.kind(pins.NO_FUNCTION))
        self.assertEqual(set(pins.HOLD_S), set(pins.cautions()))
        named = {found["key"] for found in pins.catalog.fueltech_names()["outputs"].values()}
        self.assertEqual([key for keys in pins.KINDS.values() for key in keys if key not in named], [])   # every key is FuelTech's
        self.assertEqual([key for key in pins.EGATE if key not in named], [])
        self.assertEqual((pins.pin(1), pins.pin(9), pins.pin(17), pins.pin(21), pins.pin(32)),
                         (("A1", "blue", 1), ("B1", "gray", 1), ("C1", "yellow", 1), ("A9", "blue", 9), ("C8", "yellow", 8)))


@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample maps are not here")
class BenchTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.device = demo.DemoUnit(mapfile.MapFile(SAMPLE))

    def session(self, real=False, **more):
        session = Session(journal=self.folder, check_every_s=0.1, **more)
        self.addCleanup(session.close)
        if real:                                                        # the simulated ECU, taken for a real one
            session.follow(lambda: self.device, "usb")
        else:
            session.open_demo(SAMPLE)
            self.device = session.demo
        wait_for(lambda: session._rpm_now() is not None and session.bench.state()["live"], seconds=20)
        return session

    def tests(self):
        return [(int.from_bytes(payload[4:6], "big"), int.from_bytes(payload[6:8], "big"))
                for command, payload in self.device.requests if command == 513 and payload[:4] == TEST]

    def output(self, session, kind):
        return next(one for one in session.bench.state()["outputs"] if one["kind"] == kind)

    def test_inputs_and_outputs_are_those_the_ecu_says_it_has_in_use(self):
        session = self.session()
        state = session.bench.state()
        self.assertTrue(state["live"])
        self.assertFalse(state["can"])                                  # its engine runs
        self.assertIn("engine", state["why"])
        tune = mapfile.MapFile(SAMPLE)
        self.assertGreater(len(state["inputs"]), 3)
        self.assertTrue(all(tune.setting("IOSensors/Config_In_%d/ChConfig/ChMode" % one["number"]) != "Disabled" for one in state["inputs"]))
        self.assertIn("TPS", [one["label"] for one in state["inputs"]])
        self.assertTrue(all(one["state"] == "ok" and 0.4 <= one["volts"] <= 4.6 for one in state["inputs"]))
        self.assertEqual({one["pin"]: one["key"] for one in state["outputs"]},
                         {pins.pin(n)[0]: tune.setting("IOSensors/Config_%s/OutputFunction" % pins.pin(n)[0])
                          for n in range(1, 33) if tune.setting("IOSensors/Config_%s/OutputFunction" % pins.pin(n)[0]) != "Nenhum"})
        self.assertEqual(state["idle"] + len(state["outputs"]), 32)
        pump = next(one for one in state["outputs"] if one["key"] == "Bomba")
        self.assertEqual((pump["label"], pump["kind"], pump["on"]), ("Fuel pump", "fuel", True))

    def test_nothing_is_asked_while_the_engine_runs_or_before_a_person_switched_testing_on(self):
        session = self.session()
        coil = self.output(session, "coil")["number"]
        with self.assertRaises(ValueError) as caught:
            session.bench.beat(coil)
        self.assertIn("engine", str(caught.exception))
        self.stopped(session)
        with self.assertRaises(ValueError) as caught:
            session.bench.beat(coil)
        self.assertIn("not switched on", str(caught.exception))
        self.assertEqual(self.tests(), [])
        session.bench.arm(True)
        self.device.engine.stopped = False                              # and started again: refused again
        wait_for(lambda: not session.bench.state()["can"], seconds=20)
        with self.assertRaises(ValueError):
            session.bench.beat(coil)
        self.assertEqual(self.tests(), [])

    def test_held_output_is_asked_for_again_and_again_and_shows_on(self):
        session = self.session()
        self.stopped(session)
        session.bench.arm(True)
        coil = self.output(session, "coil")
        for _ in range(4):
            answer = session.bench.beat(coil["number"])
            time.sleep(0.1)
        self.assertEqual(self.tests(), [(coil["number"], 500)] * 4)
        self.assertEqual(answer["output"], coil["number"])
        wait_for(lambda: self.output(session, "coil")["on"], seconds=5)
        state = session.bench.state()
        self.assertEqual((state["testing"]["output"], session.state()["io"]), (coil["number"], {"armed": True, "testing": coil["number"]}))
        self.assertIn("tested", session.busy())
        with self.assertRaises(ValueError) as caught:                  # one at a time
            session.bench.beat(self.output(session, "injector")["number"])
        self.assertIn("one at a time", str(caught.exception))
        session.bench.stop()
        self.assertIsNone(session.bench.state()["testing"])
        self.assertEqual(session.bench.last["output"], coil["number"])
        wait_for(lambda: not self.output(session, "coil")["on"], seconds=5)       # the ECU lets go by itself
        self.assertEqual(len(self.tests()), 4)

    def test_hold_ends_by_itself_and_has_to_be_let_go_of_before_it_goes_on(self):
        session = self.session()
        self.stopped(session)
        session.bench.arm(True)
        coil = self.output(session, "coil")["number"]
        limit, gap = pins.HOLD_S["coil"], pins.GAP_S
        pins.HOLD_S["coil"], pins.GAP_S = 0.5, 0.4
        self.addCleanup(lambda: (pins.HOLD_S.__setitem__("coil", limit), setattr(pins, "GAP_S", gap)))
        with self.assertRaises(ValueError) as caught:
            for _ in range(40):
                session.bench.beat(coil)
                time.sleep(0.1)
        self.assertIn("press again", str(caught.exception))
        asked = len(self.tests())
        self.assertLess(asked, 8)
        for _ in range(8):                                              # still held: nothing more is asked, however long
            with self.assertRaises(ValueError):
                session.bench.beat(coil)
            time.sleep(0.1)
        self.assertEqual(len(self.tests()), asked)
        time.sleep(0.6)                                                 # let go of
        session.bench.beat(coil)
        self.assertEqual(len(self.tests()), asked + 1)

    def test_a_page_that_goes_away_ends_the_hold(self):
        session = self.session()
        self.stopped(session)
        session.bench.arm(True)
        gap = pins.GAP_S
        pins.GAP_S = 0.3
        self.addCleanup(lambda: setattr(pins, "GAP_S", gap))
        session.bench.beat(self.output(session, "fuel")["number"])
        wait_for(lambda: session.state()["io"]["testing"] is None, seconds=5)       # the session's own keeping closed it
        self.assertEqual(len(self.tests()), 1)

    def test_what_the_ecu_cannot_test_is_not_asked_of_it(self):
        session = self.session()
        self.stopped(session)
        session.bench.arm(True)
        idle = next(n for n in range(1, 33) if n not in {one["number"] for one in session.bench.state()["outputs"]})
        with self.assertRaises(ValueError) as caught:
            session.bench.beat(idle)
        self.assertIn("no function", str(caught.exception))
        with self.assertRaises(ValueError):
            session.bench.beat(40)
        self.device.usb_power = True
        wait_for(lambda: not session.bench.state()["can"], seconds=20)
        with self.assertRaises(ValueError) as caught:
            session.bench.beat(self.output(session, "coil")["number"])
        self.assertIn("USB", str(caught.exception))
        self.assertEqual(self.tests(), [])

    def test_ecu_that_turns_a_test_down_or_says_nothing_is_reported(self):
        session = self.session()
        self.stopped(session)
        session.bench.arm(True)
        coil = self.output(session, "coil")["number"]
        self.device.test_refused = 7
        with self.assertRaises(ValueError) as caught:
            session.bench.beat(coil)
        self.assertIn("error 07", str(caught.exception))
        self.assertIsNone(session.bench.state()["testing"])
        self.device.test_refused, self.device.test_deaf = None, True
        with self.assertRaises(ValueError) as caught:
            session.bench.beat(coil)
        self.assertIn("did not answer", str(caught.exception))
        self.assertIn("did not answer", session.bench.state()["last"]["said"])

    def test_real_ecu_is_asked_only_when_fttune_may_write_to_it_and_every_test_is_journalled(self):
        locked = self.session(real=True)
        self.stopped(locked)
        state = locked.bench.state()
        self.assertFalse(state["can"])
        self.assertIn("--allow-writes", state["why"])
        with self.assertRaises(ValueError) as caught:
            locked.bench.arm(True)
        self.assertIn("--allow-writes", str(caught.exception))
        with self.assertRaises(ValueError):
            locked.bench.beat(self.output(locked, "coil")["number"])
        self.assertEqual(self.tests(), [])
        locked.close()
        session = self.session(real=True, allow_writes=True)
        wait_for(lambda: session.bench.state()["can"], seconds=20)
        session.bench.arm(True)
        coil = self.output(session, "coil")
        for _ in range(3):
            session.bench.beat(coil["number"])
            time.sleep(0.3)
        session.bench.state()
        session.bench.stop()
        with open(os.path.join(self.folder, os.listdir(self.folder)[0])) as fh:
            noted = [json.loads(line) for line in fh][-1]
        self.assertEqual((noted["what"], noted["output"], noted["number"], noted["function"], noted["kind"], noted["requests"], noted["who"]),
                         ("output test", coil["pin"], coil["number"], coil["key"], "coil", 3, "page"))
        self.assertEqual((noted["pin_seen_on"], noted["test_flag_seen"], noted["fault_seen"], noted["engine"]["rpm"]), (True, True, False, 0.0))

    def stopped(self, session):
        self.device.engine.stopped = True
        wait_for(lambda: session._rpm_now() == 0 and not session.bench.state()["engine"]["started"], seconds=20)

    def test_tune_without_an_ecu_lists_what_it_assigns_and_tests_nothing(self):
        session = Session(journal=self.folder)
        self.addCleanup(session.close)
        session.open_file(SAMPLE)
        state = session.bench.state()
        self.assertEqual((state["live"], state["can"], state["engine"]), (False, False, None))
        self.assertIn("No ECU", state["why"])
        self.assertIn("Fuel pump", [one["label"] for one in state["outputs"]])
        self.assertTrue(all(one["on"] is None and not one["can"] for one in state["outputs"]))
        self.assertTrue(state["inputs"] and all(one["volts"] is None for one in state["inputs"]))
        with self.assertRaises(ValueError):
            session.bench.arm(True)

    def test_page_holds_an_output_over_http(self):
        session = self.session()
        server = serve(session, port=0)
        self.addCleanup(server.shutdown)
        base = "http://127.0.0.1:%d" % server.server_address[1]

        def ask(path, body=None, kind="application/json"):
            request = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                             headers={} if body is None else {"Content-Type": kind})
            try:
                with urllib.request.urlopen(request, timeout=10) as answer:
                    return answer.status, json.loads(answer.read())
            except urllib.error.HTTPError as error:
                return error.code, json.loads(error.read())

        self.assertEqual(ask("/api/demo/engine", {"running": False})[0], 200)
        wait_for(lambda: ask("/api/io")[1]["can"], seconds=20)
        coil = next(one for one in ask("/api/io")[1]["outputs"] if one["kind"] == "coil")["number"]
        self.assertEqual(ask("/api/io/test", {"output": coil})[0], 422)             # not switched on yet
        self.assertEqual(ask("/api/io/arm", {"on": True}, kind="text/plain")[0], 415)   # only as JSON
        self.assertEqual(ask("/api/io/arm", {"on": True}), (200, {"armed": True, "testing": None}))
        self.assertEqual(ask("/api/io/test", {})[0], 422)
        status, answer = ask("/api/io/test", {"output": coil})
        self.assertEqual((status, answer["output"]), (200, coil))
        self.assertEqual(ask("/api/io")[1]["testing"]["output"], coil)
        self.assertEqual(ask("/api/io/stop", {}), (200, {"armed": True, "testing": None}))
        self.assertEqual(ask("/api/io/arm", {"on": False})[1]["armed"], False)
        self.assertEqual(self.tests(), [(coil, 500)])

    def test_agent_reads_the_inputs_and_outputs_and_holds_none(self):
        from fttune import agent
        session = self.session()
        server = serve(session, port=0)
        self.addCleanup(server.shutdown)
        app = agent.App("http://127.0.0.1:%d" % server.server_address[1])
        told = app.inputs_outputs()
        self.assertTrue(told["live"] and told["engine"]["started"])
        self.assertIn({"output": "Gray 1", "does": "Cylinder #01 ignition", "kind": "coil", "on": False, "fault": False}, told["outputs"])
        tps = next(one for one in told["inputs"] if one["measures"] == "TPS")
        self.assertEqual((tps["input"][:6], tps["state"], tps["unit"]), ("White ", "ok", "%"))
        self.assertIsNone(told["testing"])
        self.stopped(session)
        session.bench.arm(True)
        session.bench.beat(self.output(session, "coil")["number"])
        self.assertEqual(app.inputs_outputs()["testing"], "Gray 1")
        self.assertEqual([name for name in dir(agent.App) if "test" in name.lower() or "beat" in name or "arm" in name], [])


if __name__ == "__main__":
    unittest.main()
