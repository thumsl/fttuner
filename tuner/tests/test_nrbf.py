"""Reading .NET "binary formatter" streams, the format FT Manager saves its logs in."""
import os
import struct
import unittest
import zlib

from fttune import nrbf

SAMPLES = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                       "installer-payload", "C:", "Fueltech", "Samples")
SAMPLE = os.path.join(SAMPLES, "660ft - Street LS E85 single turbo 5.037s.ftml")

HEADER = b"\x00" + struct.pack("<iiii", 1, -1, 1, 0)
END = b"\x0b"


def text(value):
    raw = value.encode()
    assert len(raw) < 128
    return bytes([len(raw)]) + raw


def i32(value):
    return struct.pack("<i", value)


class HandMadeStreamTest(unittest.TestCase):
    """Small streams put together by hand from Microsoft's description of the format."""

    def test_string_on_its_own(self):
        self.assertEqual(nrbf.load(HEADER + b"\x06" + i32(1) + text("hello") + END), "hello")

    def test_object_with_numbers_text_and_a_reference_to_something_later(self):
        stream = (HEADER + b"\x0c" + i32(2) + text("Demo, Version=1.0.0.0") +
                  b"\x05" + i32(1) + text("Demo.Thing") + i32(5) +
                  text("<Count>k__BackingField") + text("ratio") + text("on") + text("name") + text("other") +
                  bytes([0, 0, 0, 1, 2]) + bytes([8, 6, 1]) + i32(2) +
                  i32(7) + struct.pack("<d", 1.5) + b"\x01" +
                  b"\x06" + i32(3) + text("abc") +
                  b"\x09" + i32(4) +
                  b"\x06" + i32(4) + text("later") + END)
        thing = nrbf.load(stream)
        self.assertEqual(thing.class_name, "Demo.Thing")
        self.assertEqual((thing["Count"], thing["ratio"], thing["on"], thing["name"], thing["other"]),
                         (7, 1.5, True, "abc", "later"))

    def test_array_of_numbers(self):
        stream = HEADER + b"\x0f" + i32(1) + i32(3) + b"\x06" + struct.pack("<ddd", 1.0, -2.5, 3.25) + END
        self.assertEqual(list(nrbf.load(stream)), [1.0, -2.5, 3.25])

    def test_array_of_bytes_comes_as_bytes(self):
        self.assertEqual(nrbf.load(HEADER + b"\x0f" + i32(1) + i32(3) + b"\x02" + b"\x01\x02\xff" + END), b"\x01\x02\xff")

    def test_list_keeps_only_the_items_it_holds(self):
        stream = (HEADER + b"\x04" + i32(1) + text("System.Collections.Generic.List`1[[System.Double, mscorlib]]") + i32(3) +
                  text("_items") + text("_size") + text("_version") + bytes([7, 0, 0]) + bytes([6, 8, 8]) +
                  b"\x09" + i32(2) + i32(2) + i32(5) +
                  b"\x0f" + i32(2) + i32(4) + b"\x06" + struct.pack("<dddd", 1.0, 2.0, 0.0, 0.0) + END)
        self.assertEqual(list(nrbf.load(stream)), [1.0, 2.0])

    def test_enum_becomes_its_number(self):
        stream = (HEADER + b"\x0c" + i32(2) + text("Demo") + b"\x05" + i32(1) + text("Demo.Colour") + i32(1) +
                  text("value__") + bytes([0]) + bytes([8]) + i32(2) + i32(42) + END)
        self.assertEqual(nrbf.load(stream), 42)

    def test_second_object_of_a_class_reuses_its_description(self):
        stream = (HEADER + b"\x10" + i32(1) + i32(2) +
                  b"\x0c" + i32(5) + text("Demo") +
                  b"\x05" + i32(2) + text("Demo.Point") + i32(1) + text("x") + bytes([0]) + bytes([8]) + i32(5) + i32(10) +
                  b"\x01" + i32(3) + i32(2) + i32(20) + END)
        first, second = nrbf.load(stream)
        self.assertEqual((first["x"], second["x"], second.class_name), (10, 20, "Demo.Point"))

    def test_run_of_empty_slots_in_an_array(self):
        stream = HEADER + b"\x10" + i32(1) + i32(4) + b"\x06" + i32(2) + text("a") + b"\x0d\x02" + b"\x0a" + END
        self.assertEqual(nrbf.load(stream), ["a", None, None, None])

    def test_stream_that_does_not_start_like_one_is_refused(self):
        with self.assertRaises(ValueError):
            nrbf.load(b"<?xml version")

    def test_stream_cut_short_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            nrbf.load(HEADER + b"\x06" + i32(1) + b"\x05he")
        self.assertIn("ends", str(caught.exception))

    def test_object_without_type_information_is_refused_rather_than_guessed(self):
        with self.assertRaises(ValueError):
            nrbf.load(HEADER + b"\x03" + i32(1) + text("Demo.Thing") + i32(1) + text("x") + i32(2) + i32(5) + END)


@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample logs are not here")
class SampleLogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(SAMPLE, "rb") as fh:
            cls.root = nrbf.load(zlib.decompress(fh.read(), -15))

    def test_root_is_ft_managers_log_object(self):
        self.assertEqual(self.root.class_name, "FTManager_Bll.FTDatalogger.DataloggerFile")
        self.assertIsInstance(self.root["FileVersion"], int)

    def test_channels_are_a_list_of_objects_with_their_readings(self):
        channels = self.root["Channels"]
        self.assertGreater(len(channels), 10)
        for channel in channels:
            self.assertEqual(channel.class_name, "FTManager_Bll.FTDatalogger.DataloggerChannel")
            self.assertIsInstance(channel["ChannelType"], int)
            self.assertGreater(channel["SampleRate"], 0)
        self.assertTrue(any(len(channel["Values"]) > 100 for channel in channels))

    def test_text_fields_are_text(self):
        self.assertIn("Street LS E85", self.root["FileInfo"]["Nome"])


LIBRARY = "Demo, Version=1.0.0.0"
POINT = nrbf.Class("Demo.Point", [("x", nrbf.INT32)], LIBRARY)
COLOUR = nrbf.Class.enum("Demo.Colour", LIBRARY)
POINTS = nrbf.Class("System.Collections.Generic.List`1[[Demo.Point, Demo]]",
                    [("_items", nrbf.Class.ref("Demo.Point[]", LIBRARY)), ("_size", nrbf.INT32), ("_version", nrbf.INT32)])
THING = nrbf.Class("Demo.Thing", [
    ("<Count>k__BackingField", nrbf.INT32), ("ratio", nrbf.DOUBLE), ("on", nrbf.BOOLEAN), ("name", nrbf.STRING),
    ("again", nrbf.STRING), ("colour", nrbf.Class.ref(COLOUR.name, LIBRARY)), ("raw", nrbf.Primitives.of(nrbf.BYTE)),
    ("numbers", nrbf.Primitives.of(nrbf.DOUBLE)), ("points", nrbf.Class.ref(POINTS.name)), ("nothing", nrbf.STRING),
    ("when", nrbf.DATETIME), ("big", nrbf.UINT32)], LIBRARY)


def a_thing(points=3):
    items = [nrbf.Instance(POINT, [index * 10]) for index in range(points)]
    return nrbf.Instance(THING, [7, 1.5, True, "abc", "abc", nrbf.Instance(COLOUR, [42]), nrbf.Primitives(nrbf.BYTE, b"\x01\xff"),
                                 nrbf.Primitives(nrbf.DOUBLE, [1.0, -2.5, float("inf")]),
                                 nrbf.Instance(POINTS, [nrbf.ArrayOf("Demo.Point", LIBRARY, items), points, points]),
                                 None, -8584068238325881218, 4000000000])


class WritingTest(unittest.TestCase):
    """dump(): what it writes is read back as it was given, and laid out the way BinaryFormatter lays a stream out."""

    def test_what_is_written_reads_back_the_same(self):
        thing = nrbf.load(nrbf.dump(a_thing()))
        self.assertEqual(thing.class_name, "Demo.Thing")
        self.assertEqual((thing["Count"], thing["ratio"], thing["on"], thing["name"], thing["again"], thing["colour"],
                          thing["raw"], list(thing["numbers"]), thing["nothing"], thing["when"], thing["big"]),
                         (7, 1.5, True, "abc", "abc", 42, b"\x01\xff", [1.0, -2.5, float("inf")], None,
                          -8584068238325881218, 4000000000))
        self.assertEqual([point["x"] for point in thing["points"]], [0, 10, 20])

    def test_it_begins_with_the_header_and_the_library_and_ends_with_the_end_mark(self):
        data = nrbf.dump(a_thing())
        self.assertEqual(data[:17], HEADER)
        self.assertEqual(data[17:22], b"\x0c" + i32(2))                     # the library, before the first of its classes
        self.assertEqual(data[22:22 + 1 + len(LIBRARY)], text(LIBRARY))
        self.assertEqual(data[-1:], END)

    def test_a_class_is_described_once_and_after_that_named_by_its_first_object(self):
        data = nrbf.dump(a_thing(points=4))
        self.assertEqual(data.count(text("Demo.Point")), 2)                 # the array's item kind, the class itself
        reader = nrbf._Reader(data)
        reader.take(17)
        while reader.record() is not nrbf._STOP:
            pass
        self.assertEqual(sorted(name for name, _, _, _ in reader.classes.values()),
                         sorted([THING.name, COLOUR.name, POINTS.name, POINT.name]))
        self.assertEqual(sum(1 for made in reader.objects.values() if getattr(made, "class_name", None) == POINT.name), 4)

    def test_a_text_that_comes_again_is_a_reference_to_the_first(self):
        data = nrbf.dump(a_thing())
        self.assertEqual(data.count(text("abc")), 1)

    def test_a_small_object_is_byte_for_byte_what_microsofts_description_says(self):
        point = nrbf.Instance(POINT, [5])
        self.assertEqual(nrbf.dump(point), HEADER + b"\x0c" + i32(2) + text(LIBRARY)
                         + b"\x05" + i32(1) + text("Demo.Point") + i32(1) + text("x") + bytes([0]) + bytes([8]) + i32(2)
                         + i32(5) + END)

    def test_long_texts_say_their_length_seven_bits_at_a_time(self):
        long = "x" * 300
        holder = nrbf.Class("Demo.Holder", [("text", nrbf.STRING)], LIBRARY)
        data = nrbf.dump(nrbf.Instance(holder, [long]))
        self.assertIn(b"\x06" + i32(3) + b"\xac\x02" + long.encode(), data)        # 300 = 0x2c + 0x80, 2
        self.assertEqual(nrbf.load(data)["text"], long)

    def test_a_class_given_the_wrong_number_of_values_is_refused(self):
        with self.assertRaises(ValueError):
            nrbf.Instance(POINT, [1, 2])


@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample logs are not here")
class WritingAgainItsOwnLogTest(unittest.TestCase):
    def test_a_log_object_written_again_reads_as_fueltechs_file_does(self):
        """FuelTech's own file, read, written by dump() with the same classes, and read again: the same channels."""
        from fttune import logdecode
        with open(SAMPLE, "rb") as fh:
            theirs = nrbf.load(zlib.decompress(fh.read(), -15))
        channels = [nrbf.Instance(logdecode._CHANNEL, [
            nrbf.Instance(logdecode._VALUE_KIND, [c["ChannelValueType"]]), nrbf.Instance(logdecode._MEASURE, [c["ChannelType"]]),
            c["SampleRate"], nrbf.Instance(logdecode._VALUES, [nrbf.Primitives(nrbf.DOUBLE, c["Values"]), len(c["Values"]), 0])]
            + [c[name] for name in ("Enable", "Visible", "MinAuto", "MaxAuto", "ColorR", "ColorG", "ColorB", "Smooth",
                                    "Group", "Order", "MaxValue", "MinValue", "FixScale", "Dividend", "Divider",
                                    "ValOffset")]) for c in theirs["Channels"]]
        holder = nrbf.Class("Demo.Log", [("Channels", nrbf.Class.ref(logdecode._CHANNELS.name))], LIBRARY)
        again = nrbf.load(nrbf.dump(nrbf.Instance(holder, [nrbf.Instance(logdecode._CHANNELS, [
            nrbf.ArrayOf(logdecode._CHANNEL.name, logdecode._LIBRARY, channels), len(channels), 0])])))
        self.assertEqual([(c["ChannelType"], c["SampleRate"], list(c["Values"]), c["ColorG"]) for c in again["Channels"]],
                         [(c["ChannelType"], c["SampleRate"], list(c["Values"]), c["ColorG"]) for c in theirs["Channels"]])


if __name__ == "__main__":
    unittest.main()
