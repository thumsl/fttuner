"""The ECU's own oscilloscope: what it sends read as scans, what a toothed wheel looks like in them, and a capture
taken through a session, by a person and by an agent."""
import json
import math
import os
import tempfile
import unittest

from fttune import demo, mapfile, scope
from fttune.session import Session

from tests.test_session import SAMPLE, wait_for

SCOPE = scope.COMMAND


def block(mark, number, stamp, samples, size, first=None):
    head = mark.to_bytes(2, "big") + number.to_bytes(2, "big") + stamp.to_bytes(4, "big")
    if first is not None:
        head += size.to_bytes(4, "big") + (8).to_bytes(4, "big") + first.to_bytes(4, "big") + bytes(8)
    body = b"".join(a.to_bytes(2, "big") + b.to_bytes(2, "big") for a, b in samples)
    return head + body + bytes(size - len(head) - len(body))


class ReaderTest(unittest.TestCase):
    def scan(self, stamp=0, size=48):
        first = [(8190, 16380)] * ((size - 28) // 4)
        more = [(0, 8190)] * ((size - 8) // 4)
        return (block(scope.FIRST, 0, stamp, first, size, first=50000) + block(scope.MORE, 1, stamp + 5, more, size) +
                block(scope.LAST, 2, stamp + 15, [], size))

    def test_scans_are_made_of_their_blocks_and_what_is_no_block_is_stepped_over(self):
        reader = scope.Reader()
        stream = b"\xaa\x00noise" + self.scan(7) + b"\xa0\x00\x00\x00junk that is no block at all......" + self.scan(99)
        for at in range(0, len(stream), 13):                    # as it comes off the cable: in pieces
            reader.feed(stream[at:at + 13])
        self.assertEqual([(s.stamp, s.size, s.rate, len(s.parts)) for s in reader.scans], [(7, 48, 50000, 2), (99, 48, 50000, 2)])
        first, second = reader.scans[0].volts()
        self.assertEqual((len(first), len(second)), (15, 15))
        self.assertEqual([round(v, 2) for v in (first[0], second[0], first[-1], second[-1])], [0.0, 25.0, -25.0, 0.0])
        self.assertEqual((reader.received, reader.unfinished), (len(stream), False))
        self.assertGreater(reader.skipped, 30)

    def test_block_out_of_turn_ends_the_scan_in_hand_and_the_next_one_is_still_read(self):
        reader = scope.Reader()
        broken = self.scan(1)[:48] + block(scope.MORE, 1, 6, [], 48) + block(scope.MORE, 3, 9, [], 48)   # the third is missing
        reader.feed(broken + self.scan(50))
        self.assertEqual([s.stamp for s in reader.scans], [50])

    def test_ft450_samples_are_fourteen_bits_over_1023(self):
        reader = scope.Reader()
        reader.feed(block(scope.FIRST, 0, 0, [(0xC000 | 1023, 0)] * 5, 48, first=1000) + block(scope.LAST, 1, 0, [], 48))
        first, second = reader.scans[0].volts(fourteen_bits=True)
        self.assertEqual((round(first[0], 2), round(second[0], 2)), (25.0, -25.0))

    def test_request_is_the_packet_ft_manager_sends(self):
        on, off = scope.request(True, 50000), scope.request(False)
        self.assertEqual(on[3:7], bytes([1, 17, 0, 14]))        # command 273, fourteen bytes
        self.assertEqual(on[7:21], bytes([0, 1]) + (50000).to_bytes(4, "big") + bytes(8))
        self.assertEqual(off[7:21], bytes(14))


def wheel(rpm, rate, seconds, weak=None, lost=None):
    """A 60-2 wheel on an inductive sensor; tooth ``weak`` of every turn gives a third, tooth ``lost`` nothing."""
    out = []
    for i in range(int(rate * seconds)):
        tooth = rpm / 60.0 * i / rate * 60.0 % 60.0
        height = 0.0 if tooth >= 58 or int(tooth) == lost else 1.3 if int(tooth) == weak else 4.0
        out.append(height * math.sin(2 * math.pi * tooth))
    return out


class DescribeTest(unittest.TestCase):
    def test_wheel_shows_its_teeth_its_gap_and_its_speed(self):
        seen = scope.describe([wheel(1200, 50000, 0.4)], 50000)
        self.assertEqual(set(seen["teeth_between_gaps"]), {58})
        self.assertEqual({turn["rpm"] for turn in seen["turns"]}, {1200})
        self.assertAlmostEqual(seen["tooth_period_ms"]["median"], 60000.0 / 1200 / 60, places=1)
        self.assertEqual((seen["tooth_peak"]["median"], seen["tooth_trough"]["median"]), (4.0, -4.0))
        self.assertGreaterEqual(seen["gaps"], 7)

    def test_weak_tooth_is_pointed_at_and_a_lost_one_shows_in_the_count(self):
        seen = scope.describe([wheel(1200, 50000, 0.4, weak=20)], 50000)
        self.assertEqual(set(seen["teeth_between_gaps"]), {58})
        self.assertLess(seen["weakest_teeth"][0]["peak"], 1.4)
        self.assertEqual(seen["tooth_peak"]["lowest"], 1.3)
        lost = scope.describe([wheel(1200, 50000, 0.4, lost=20)], 50000)
        self.assertNotIn(58, lost["teeth_between_gaps"])

    def test_flat_line_and_too_little_are_said_to_be_so(self):
        self.assertIn("flat", scope.describe([[0.01, 0.02] * 500], 1000)["signal"])
        self.assertEqual(scope.describe([], 1000), {"samples": 0})

    def test_thinning_for_drawing_keeps_the_peaks(self):
        values = [0.0] * 1000
        values[517] = 9.0
        lows, highs, step = scope.envelope(values, 100)
        self.assertEqual((step, len(highs), max(highs), min(lows)), (10, 100, 9.0, 0.0))
        self.assertEqual(scope.envelope([1.0, 2.0], 100), ([1.0, 2.0], [1.0, 2.0], 1))


@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample maps are not here")
class CaptureTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.device = demo.DemoUnit(mapfile.MapFile(SAMPLE))

    def real(self, **more):
        session = Session(journal=self.folder, check_every_s=0.1, **more)
        self.addCleanup(session.close)
        session.follow(lambda: self.device, "usb")
        wait_for(lambda: session._rpm_now() is not None and session.frame()["slot"] is not None, seconds=20)
        return session

    def commands(self):
        return [command for command, _ in self.device.requests]

    def test_capture_of_a_simulated_unit_shows_the_wheel_and_the_live_values_come_back(self):
        session = Session(check_every_s=0.1)
        self.addCleanup(session.close)
        session.open_demo(SAMPLE)
        wait_for(lambda: session._rpm_now() is not None, seconds=20)
        asked = len(session.demo.requests)
        seen = session.scope(0.4, 50000)
        during = [c for c, _ in session.demo.requests[asked:]]
        self.assertEqual((during[0], during.count(SCOPE)), (SCOPE, 2))
        self.assertEqual(during[1:during.index(SCOPE, 1)], [])              # nothing else was asked of it meanwhile
        self.assertTrue(seen["left"])
        self.assertGreater(seen["scans"], 5)
        self.assertEqual((seen["unbroken_runs"], seen["bytes_not_understood"]), (1, 0))
        crank, cam = [channel["seen"] for channel in seen["channels"]]
        self.assertEqual(set(crank["teeth_between_gaps"]), {58})
        self.assertGreaterEqual(cam["highest"], 4.9)
        wait_for(lambda: session.frame()["age"] is not None and session.frame()["age"] < 0.5, seconds=10)
        window = session.scope_seen(start_ms=10, length_ms=2, points=500)["window"]
        self.assertEqual((window["start_ms"], window["length_ms"], len(window["channels"][0]["values"])), (10.0, 2.0, 100))
        wide = session.scope_seen(points=200)["window"]["channels"][0]
        self.assertLessEqual(len(wide["high"]), 200)
        self.assertGreater(max(wide["high"]), 3.0)

    def test_real_unit_is_not_switched_into_the_mode_unless_fttune_may_write_to_it(self):
        session = self.real()
        with self.assertRaises(ValueError) as caught:
            session.scope(0.2, 50000)
        self.assertIn("--allow-writes", str(caught.exception))
        self.assertNotIn(SCOPE, self.commands())

    def test_first_capture_on_a_real_unit_is_one_with_the_engine_stopped(self):
        session = self.real(allow_writes=True)
        with self.assertRaises(ValueError) as caught:
            session.scope(0.2, 50000)
        self.assertIn("engine stopped", str(caught.exception))
        self.assertNotIn(SCOPE, self.commands())
        self.device.engine.stopped = True
        wait_for(lambda: session._rpm_now() == 0, seconds=20)
        seen = session.scope(0.2, 50000)
        self.assertEqual((seen["engine_stopped"], seen["left"], seen["channels"][0]["seen"]["signal"][:4]), (True, True, "flat"))
        with open(os.path.join(self.folder, os.listdir(self.folder)[0])) as fh:
            noted = [json.loads(line) for line in fh][-1]
        self.assertEqual((noted["what"], noted["left"], noted["stopped"], noted["rate"]), ("scope", True, True, 50000))
        self.device.engine.stopped = False
        wait_for(lambda: (session._rpm_now() or 0) > 500, seconds=20)
        self.assertGreater(session.scope(0.3, 50000)["channels"][0]["seen"]["teeth"], 50)      # and now with it running

    def test_unit_that_turns_the_mode_down_is_left_as_it_was(self):
        session = self.real(allow_writes=True)
        self.device.engine.stopped, self.device.scope_refused = True, 2
        wait_for(lambda: session._rpm_now() == 0, seconds=20)
        with self.assertRaises(ValueError) as caught:
            session.scope(0.2, 50000)
        self.assertIn("turned the oscilloscope down", str(caught.exception))
        wait_for(lambda: session.frame()["age"] is not None and session.frame()["age"] < 0.5, seconds=10)

    def test_unit_that_does_not_confirm_leaving_the_mode_is_reported(self):
        session = self.real(allow_writes=True)
        self.device.engine.stopped, self.device.scope_sticks = True, True
        wait_for(lambda: session._rpm_now() == 0, seconds=20)
        seen = session.scope(0.2, 50000)
        self.assertFalse(seen["left"])
        self.assertIn("ignition", session.state()["problem"])
        self.assertFalse(session._scope_tried())                # and that does not count as having been tried

    def test_only_what_the_screen_offers_is_asked_for(self):
        session = self.real(allow_writes=True)
        for seconds, rate in ((0.2, 44100), (9, 50000), (0.01, 50000)):
            with self.assertRaises(ValueError):
                session.scope(seconds, rate)
        with self.assertRaises(ValueError):
            session.scope_seen()
        self.assertNotIn(SCOPE, self.commands())

    def test_agent_takes_a_capture_over_http_once_switched_on_and_reads_a_stretch_of_it(self):
        from fttune import agent
        from fttune.server import serve
        session = self.real(allow_writes=True)
        self.device.engine.stopped = True
        wait_for(lambda: session._rpm_now() == 0, seconds=20)
        server = serve(session, port=0)
        self.addCleanup(server.shutdown)
        app = agent.App("http://127.0.0.1:%d" % server.server_address[1])
        with self.assertRaises(agent.ToolError) as caught:
            app.scope(0.2, 50000)
        self.assertIn("switched on", str(caught.exception))
        session.agent_allow(True)
        first = app.scope(0.2, 50000)
        self.assertEqual((first["unit_left_the_mode"], first["engine_was_stopped"], first["samples_a_second"]), (True, True, 50000))
        self.device.engine.stopped = False
        wait_for(lambda: (session._rpm_now() or 0) > 500, seconds=20)
        session.agent_allow(True)
        taken = app.scope(0.4, 50000)
        self.assertEqual(set(taken["channels"][0]["seen"]["teeth_between_gaps"]), {58})
        self.assertEqual(taken["channels"][0]["channel"], "crank trigger input")
        stretch = app.scope_window(start_ms=20, length_ms=4, points=400)
        self.assertEqual(len(stretch["window"]["channels"][1]["values"]), 200)
        with self.assertRaises(agent.ToolError):
            app.scope(60, 50000)


if __name__ == "__main__":
    unittest.main()
