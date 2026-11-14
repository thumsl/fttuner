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


if __name__ == "__main__":
    unittest.main()
