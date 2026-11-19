"""Talking to an ECU: status, tables, and the live values it broadcasts.

The ECU here is the simulated one (fttune.demo), running in real time, so these tests
take a few tenths of a second each.
"""
import os
import time
import unittest

from fttune import catalog, demo, mapfile
from fttune.link import BROADCAST, BROADCAST_CONFIG, NACK, READ_RAM, SEND_RAM_EEPROM, STATUS, Link
from fttune.unit import ERROR_BUSY, Live, Refused, Unit, broadcast_request, write_request
from ftflash import packet

SAMPLE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                      "installer-payload", "C:", "Fueltech", "_SAMPLE START MAPS", "Import Drag Race",
                      "FT550 VQ35DE 60-2 VVT.ftm")


class RequestTest(unittest.TestCase):
    def test_channels_are_asked_for_with_one_bit_each_after_an_identifier(self):
        request = packet.parse(broadcast_request(0x1234, [24, 0, 1, 8]))
        self.assertEqual(request.command, BROADCAST_CONFIG)
        self.assertEqual(request.payload, bytes.fromhex("1234" "03010001"))

    def test_asking_twice_for_a_channel_is_the_same_as_asking_once(self):
        self.assertEqual(broadcast_request(7, [0, 24, 24, 0]), broadcast_request(7, [24, 0]))

    def test_bit_field_always_has_room_for_one_more_channel_than_the_highest(self):
        # Device.ConfigBroadcast: ((highest + 1) / 8 + 1) bytes, so 7 needs two bytes
        self.assertEqual(len(packet.parse(broadcast_request(1, [7])).payload), 2 + 2)
        self.assertEqual(len(packet.parse(broadcast_request(1, [6])).payload), 2 + 1)


class LiveValuesTest(unittest.TestCase):
    @staticmethod
    def broadcast(ident, values):
        body = ident.to_bytes(2, "big") + b"".join(v.to_bytes(2, "big", signed=True) for v in values)
        return packet.parse(packet.build(1, BROADCAST, body))

    def test_values_belong_to_the_channels_in_ascending_order_of_their_numbers(self):
        live = Live()
        live.expect(0x0101, [24, 0, 1])
        live.broadcast(self.broadcast(0x0101, [450, -650, 3000]))
        self.assertEqual(live.snapshot()[0], {0: 450, 1: -650, 24: 3000})

    def test_broadcast_of_an_earlier_selection_is_ignored(self):
        live = Live()
        live.expect(0x0101, [0, 1])
        live.broadcast(self.broadcast(0x0999, [1, 2]))
        self.assertEqual(live.snapshot()[0], {})

    def test_nothing_is_taken_from_a_broadcast_before_anything_was_asked_for(self):
        live = Live()
        live.broadcast(self.broadcast(0, [1, 2]))
        self.assertEqual(live.snapshot()[0], {})

    def test_packets_since_a_count_come_once_and_in_order(self):
        import collections
        live = Live()
        live.expect(5, [24])
        self.assertEqual(live.since(0), (0, []))
        for rpm in (1000, 1100, 1200):
            live.broadcast(self.broadcast(5, [rpm]))
        count, packets = live.since(0)
        self.assertEqual((count, [raw[24] for _, raw in packets]), (3, [1000, 1100, 1200]))
        self.assertTrue(packets[0][0] <= packets[1][0] <= packets[2][0])
        self.assertEqual(live.since(count), (3, []))
        live.broadcast(self.broadcast(5, [1300]))
        count, packets = live.since(count)
        self.assertEqual((count, [raw[24] for _, raw in packets]), (4, [1300]))
        live.recent = collections.deque(live.recent, maxlen=2)          # only so many are kept
        live.broadcast(self.broadcast(5, [1400]))
        self.assertEqual([raw[24] for _, raw in live.since(0)[1]], [1300, 1400])

    def test_broadcast_shorter_than_the_selection_fills_what_it_has(self):
        live = Live()
        live.expect(5, [0, 1, 24])
        live.broadcast(self.broadcast(5, [10, 20]))
        self.assertEqual(live.snapshot()[0], {0: 10, 1: 20})


@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample maps are not here")
class UnitTest(unittest.TestCase):
    def setUp(self):
        self.tune = mapfile.MapFile(SAMPLE)
        self.demo = demo.DemoUnit(self.tune, active_slot=1)
        self.link = Link(self.demo, poll_ms=10).start()
        self.addCleanup(self.link.close)
        self.unit = Unit(self.link)

    def test_status_says_which_unit_and_firmware_this_is(self):
        status = self.unit.status()
        self.assertEqual((status.product_id, status.version, status.compat), (550, 49100, 172))

    def test_table_read_from_the_unit_is_the_table_of_its_map(self):
        kind = catalog.tables(172)[42]
        table, expected = self.unit.read_table(kind, slot=1), self.tune.table(42)
        self.assertEqual((table.rows, table.columns), (expected.rows, expected.columns))
        self.assertEqual(table.cells, expected.cells)
        asked = [payload for command, payload in self.demo.requests if command == READ_RAM]
        self.assertEqual(asked, [(42).to_bytes(2, "big")])

    def test_table_the_unit_does_not_have_reads_as_nothing(self):
        kind = next(k for k in catalog.tables(189).values() if k.parameter not in catalog.tables(172))
        self.assertIsNone(self.unit.read_table(kind))

    def test_live_values_arrive_once_channels_were_asked_for(self):
        self.assertTrue(self.unit.watch([catalog.RPM, catalog.MAP, catalog.TPS, 8]))
        raw, age, rate, slot = self.unit.live.snapshot()
        channels = catalog.channels(172)
        self.assertEqual(set(raw), {catalog.RPM, catalog.MAP, catalog.TPS, 8})
        self.assertTrue(500 <= channels[catalog.RPM].value(raw[catalog.RPM]) <= 9000)
        self.assertTrue(-1.0 <= channels[catalog.MAP].value(raw[catalog.MAP]) <= 3.0)
        self.assertTrue(13.0 <= channels[8].value(raw[8]) <= 15.0)
        self.assertLess(age, 0.5)

    def test_selecting_other_channels_replaces_the_earlier_selection(self):
        self.unit.watch([catalog.RPM, 8])
        self.unit.watch([catalog.TPS])
        time.sleep(0.15)
        self.assertEqual(set(self.unit.live.snapshot()[0]), {catalog.TPS})

    def test_map_slot_in_use_comes_from_what_the_firmware_sends_unasked(self):
        deadline = time.monotonic() + 2.0
        while self.unit.live.snapshot()[3] is None and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(self.unit.live.snapshot()[3], 1)
        self.assertNotIn(BROADCAST_CONFIG, [command for command, _ in self.demo.requests])

    def test_unit_that_answers_nothing_gives_no_status_and_no_exception(self):
        self.demo._answer = lambda request: None
        self.assertIsNone(self.unit.status(attempts=2))

    def test_live_packets_never_get_mistaken_for_the_answer_to_a_request(self):
        self.unit.watch([catalog.RPM])
        for _ in range(5):
            self.assertEqual(self.unit.status().product_id, 550)


class _Unhurried(demo.DemoUnit):
    """The simulated ECU taking its time: every answer about a parameter goes out ``every`` seconds after the request,
    the next answers about a parameter named in ``late`` so many seconds later still, and the next reads of one named
    in ``busy`` are refused as busy."""
    every = 0.03

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.late, self.busy = {}, {}

    def _answer(self, request):
        answer = super()._answer(request)
        if answer is None or request.command not in (READ_RAM, SEND_RAM_EEPROM):
            return answer
        parameter = int.from_bytes(request.payload[:2], "big")
        if request.command == READ_RAM and self.busy.get(parameter):
            self.busy[parameter] -= 1
            answer = bytes([NACK, ERROR_BUSY])
        waits = self.late.get(parameter)
        self._due.append((self._clock() + self.every + (waits.pop(0) if waits else 0.0), demo._frame(request.command, answer)))
        self._due.sort(key=lambda due: due[0])
        return None


@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample maps are not here")
class LateAnswersTest(unittest.TestCase):
    """An answer that comes late is the answer to the request it was late for, and to no other."""

    def setUp(self):
        self.tune = mapfile.MapFile(SAMPLE)
        self.demo = _Unhurried(self.tune, active_slot=1)
        self.link = Link(self.demo, poll_ms=5).start()
        self.addCleanup(self.link.close)
        self.unit = Unit(self.link)
        self.kinds = [kind for number, kind in sorted(catalog.tables(172).items()) if not self.tune.table(number).empty][:4]

    def asked(self, command, parameter):
        return sum(1 for asked, payload in self.demo.requests if asked == command and payload[:2] == parameter.to_bytes(2, "big"))

    def test_a_late_answer_to_one_read_is_not_taken_for_the_next(self):
        self.demo.late[self.kinds[0].parameter] = [0.25]        # later than the wait for an answer: it is asked again
        for kind in self.kinds:
            table = self.unit.read_table(kind, slot=1)
            self.assertEqual(table.cells, self.tune.table(kind.parameter).cells, kind.key)
        self.assertEqual(self.asked(READ_RAM, self.kinds[0].parameter), 2)
        self.assertEqual([self.asked(READ_RAM, kind.parameter) for kind in self.kinds[1:]], [1, 1, 1])

    def test_an_ecu_that_says_it_is_busy_is_asked_again(self):
        kind = self.kinds[0]
        self.demo.busy[kind.parameter] = 2
        self.assertEqual(self.unit.read_table(kind, slot=1).cells, self.tune.table(kind.parameter).cells)
        self.assertEqual(self.asked(READ_RAM, kind.parameter), 3)

    def test_an_ecu_that_stays_busy_is_refused(self):
        kind = self.kinds[0]
        self.demo.busy[kind.parameter] = 9
        with self.assertRaises(Refused):
            self.unit.read_table(kind, slot=1)

    def test_a_write_is_not_sent_twice_because_its_answer_took_a_moment(self):
        number = self.kinds[0].parameter
        held = self.unit.read_parameter(number, slot=1)
        self.demo.late[number] = [0.3]                          # longer than a read is waited for
        self.assertTrue(self.unit.acknowledged(write_request(number, held, 1)))
        self.assertEqual(self.asked(SEND_RAM_EEPROM, number), 1)

    def test_the_second_answer_to_a_write_sent_twice_is_not_taken_for_the_next_writes(self):
        first, second = self.kinds[0].parameter, self.kinds[1].parameter
        held = self.unit.read_parameter(first, slot=1), self.unit.read_parameter(second, slot=1)
        self.demo.late[first] = [1.1]                           # past the long wait: it is sent again, and answered twice
        self.assertTrue(self.unit.acknowledged(write_request(first, held[0], 1)))
        self.assertEqual(self.asked(SEND_RAM_EEPROM, first), 2)
        self.demo.refuse[second] = 5                            # the next write is refused, and is said to be
        with self.assertRaises(Refused):
            self.unit.acknowledged(write_request(second, held[1], 1))


class SimulatedEngineTest(unittest.TestCase):
    @unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample maps are not here")
    def test_simulated_injection_time_is_what_the_fuel_table_says_at_that_point(self):
        tune = mapfile.MapFile(SAMPLE)
        engine = demo.Engine(tune, closed_loop=False)
        for step in range(400):                                         # 16 s: the pull through the revs
            values = engine.at(step * 0.04, 0.04)
        fuel = tune.table(42)
        self.assertGreater(values[catalog.TPS], 1.0)                    # not on the overrun, where the fuel is cut
        self.assertAlmostEqual(values[25], fuel.at(values[catalog.RPM], values[catalog.MAP]), places=6)
        self.assertTrue(fuel.rows[0] <= values[catalog.RPM] <= fuel.rows[-1] * 1.05)


if __name__ == "__main__":
    unittest.main()
