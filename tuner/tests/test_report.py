"""A report to fttuner's developer: the failures fttune keeps, what a report says and leaves out, and what the session
counts as a failure (an ECU found and not taken up) and not (no ECU on the bus yet)."""
import json
import os
import tempfile
import unittest
import urllib.request

from fttune import demo, mapfile, report
from fttune.report import Failures
from fttune.server import serve
from fttune.session import Session
from ftflash.transport import TransportError
from ftflash.usb import NotFound

from tests.test_session import SAMPLE, wait_for


class FailuresTest(unittest.TestCase):
    def test_a_failure_met_again_is_counted_once_and_said_how_often(self):
        failures = Failures()
        for _ in range(3):
            failures.note("connection", "The ECU was found but could not be opened: LIBUSB_ERROR_ACCESS")
        failures.note("settings", "block 296 has 8 bytes")
        self.assertEqual(failures.count, 2)
        listed = failures.listed()
        self.assertEqual([(f["kind"], f["times"]) for f in listed], [("settings", 1), ("connection", 3)])

    def test_only_the_latest_are_kept(self):
        failures = Failures(kept=3)
        for number in range(5):
            failures.note("request", "failure %d" % number)
        self.assertEqual([f["text"] for f in failures.listed()], ["failure 4", "failure 3", "failure 2"])
        self.assertEqual(failures.count, 5)

    def test_nothing_said_is_no_failure(self):
        failures = Failures()
        failures.note("connection", None)
        failures.note("connection", "")
        self.assertEqual((failures.count, failures.listed()), (0, []))


class ReportTest(unittest.TestCase):
    def setUp(self):
        self.session = Session()
        self.addCleanup(self.session.close)

    def test_the_ecus_answer_is_given_without_its_serial_number(self):
        self.session.open_demo(SAMPLE)
        self.assertTrue(wait_for(lambda: self.session.state()["connected"], 5.0))
        serial = self.session.status.serial
        made = report.build(self.session, log_folder=None)
        self.assertEqual((made["ecu"]["said"]["name"], made["ecu"]["said"]["map_format"]), ("FT550", self.session.status.compat))
        answer = made["ecu"]["status_answer"]
        self.assertEqual(answer[40:74], "xx" * 17)
        self.assertNotIn(serial.replace(".", "").encode("ascii").hex(), answer)
        self.assertNotIn(serial, json.dumps(made))

    def test_the_home_folder_and_the_serial_number_are_left_out_of_every_text(self):
        self.session.open_demo(SAMPLE)
        self.assertTrue(wait_for(lambda: self.session.state()["connected"], 5.0))
        serial = self.session.status.serial
        bare = "".join(ch for ch in serial if ch.isalnum())
        self.session.failures.note("ECU logs", "could not write /home/someone/fttuner/logs/%s-1.ftml (%s)" % (bare, serial))
        made = report.build(self.session, log_folder=None, home="/home/someone")
        self.assertEqual(made["failures"][0]["text"], "could not write ~/fttuner/logs/<serial>-1.ftml (<serial>)")

    def test_the_end_of_the_log_is_given_from_a_whole_line(self):
        with tempfile.TemporaryDirectory() as folder:
            with open(os.path.join(folder, "fttuner.log"), "w") as fh:
                for number in range(4000):
                    fh.write("line %05d of what fttune said\n" % number)
            made = report.build(self.session, log_folder=folder)
        self.assertTrue(made["log"]["text"].startswith("line "))
        self.assertTrue(made["log"]["text"].endswith("line 03999 of what fttune said\n"))
        self.assertLessEqual(len(made["log"]["text"]), report.LOG_TAIL)

    def test_a_report_without_an_ecu_says_what_fttune_looks_for(self):
        made = report.build(self.session, log_folder=None)
        self.assertEqual((made["ecu"]["source"], made["ecu"]["said"], made["log"]), ("none", None, None))
        self.assertIn("devices", made["usb"])
        json.dumps(made)                                    # (all of it can be sent)


class _UnknownProduct(demo.DemoUnit):
    """A simulated ECU that says it is product 999."""

    def _status(self):
        said = super()._status()
        return said[:12] + (999).to_bytes(2, "big") + said[14:]


class WhatFailsTest(unittest.TestCase):
    def setUp(self):
        self.session = Session()
        self.addCleanup(self.session.close)

    def test_no_ecu_on_the_bus_is_waiting_and_no_failure(self):
        self.session.follow(lambda: (_ for _ in ()).throw(NotFound("No FuelTech ECU found on USB.")), "usb")
        self.assertIn("No FuelTech ECU found", self.session.state()["problem"])
        self.assertEqual(self.session.state()["failures"]["count"], 0)

    def test_an_ecu_that_cannot_be_opened_is_one_failure_however_often_it_is_tried(self):
        def plug():
            raise TransportError("The ECU was found but could not be opened: LIBUSB_ERROR_ACCESS")

        self.session._check_every_s = 0.05
        self.session.follow(plug, "usb")
        self.assertTrue(wait_for(lambda: self.session.failures.listed() and self.session.failures.listed()[0]["times"] > 2, 3.0))
        self.assertEqual(self.session.state()["failures"]["count"], 1)

    def test_an_ecu_answering_as_a_product_fttune_does_not_know_is_said_so_and_reported(self):
        self.session.follow(lambda: _UnknownProduct(mapfile.MapFile(SAMPLE)), "usb")
        state = self.session.state()
        self.assertFalse(state["connected"])
        self.assertIn("answered as product 999", state["problem"])
        self.assertEqual(state["failures"]["count"], 1)
        made = report.build(self.session, log_folder=None)
        self.assertEqual((made["ecu"]["said"]["product"], made["ecu"]["said"]["name"]), (999, None))
        self.assertIn("xx" * 17, made["ecu"]["status_answer"])


class ServedTest(unittest.TestCase):
    def test_the_page_is_given_the_report(self):
        session = Session()
        self.addCleanup(session.close)
        session.open_demo(SAMPLE)
        server = serve(session, port=0)
        self.addCleanup(server.shutdown)
        with urllib.request.urlopen("http://127.0.0.1:%d/api/report" % server.server_address[1], timeout=10) as reply:
            made = json.load(reply)
        self.assertEqual((made["report"], made["ecu"]["source"]), (1, "demo"))
        self.assertIn("failures", session.state())


if __name__ == "__main__":
    unittest.main()
