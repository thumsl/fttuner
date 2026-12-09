"""Starting the app from the command line."""
import io
import json
import os
import shutil
import tempfile
import unittest
import urllib.request
import xml.etree.ElementTree as ET
from contextlib import redirect_stderr, redirect_stdout

from fttune import cli, edit, mapfile
from fttune.session import Session
from tests import current

SAMPLE = current.SAMPLE


def named(name, folder):
    """The demo tune, called something else, in a file of its own."""
    root = current.made_from()._root
    root.find("Name").text = name
    path = os.path.join(folder, "named.ftm")
    with open(path, "wb") as fh:
        fh.write(edit.saved(mapfile.MapFile(path, text=ET.tostring(root))))
    return path


class NoUsbSession(Session):
    """A session that notes it was asked for the ECU on USB instead of touching this machine's USB."""

    asked_for_usb = False

    def open_usb(self):
        self.asked_for_usb = True


class StartTest(unittest.TestCase):
    def start(self, *arguments):
        out = io.StringIO()
        logs = tempfile.mkdtemp(prefix="fttune-test-")         # what is read out of an ECU: nothing yet
        self.addCleanup(shutil.rmtree, logs, True)
        with redirect_stdout(out):
            session, server = cli.start(list(arguments) + ["--port", "0", "--no-browser", "--no-update-check"],
                                        session=NoUsbSession(ecu_logs=logs))
        self.addCleanup(session.close)
        self.addCleanup(server.shutdown)
        self.said = out.getvalue()
        self.url = "http://127.0.0.1:%d" % server.server_address[1]
        with urllib.request.urlopen(self.url + "/api/state", timeout=5) as reply:
            return session, json.loads(reply.read())

    def test_demo_serves_a_simulated_unit_holding_the_given_map(self):
        folder = tempfile.mkdtemp(prefix="fttune-test-")
        self.addCleanup(shutil.rmtree, folder, True)
        _, state = self.start("--demo", named("given map", folder))
        self.assertEqual((state["source"], state["map"]["name"]), ("demo", "given map"))

    def test_demo_without_a_map_uses_fttunes_own_demo_tune(self):
        _, state = self.start("--demo")
        self.assertEqual((state["source"], state["connected"], state["map"]["name"]), ("demo", True, current.NAME))

    def test_map_serves_the_file_on_its_own(self):
        _, state = self.start("--map", SAMPLE)
        self.assertEqual((state["source"], state["connected"]), ("file", False))

    def test_without_a_source_it_goes_for_the_unit_on_usb(self):
        session, _ = self.start()
        self.assertTrue(session.asked_for_usb)

    def logs(self, session_and_state):
        with urllib.request.urlopen(self.url + "/api/logs", timeout=5) as reply:
            return json.loads(reply.read())

    def test_logs_come_from_the_folder_named(self):
        folder = current.log_folder()
        listed = self.logs(self.start("--map", SAMPLE, "--logs", folder))
        self.assertEqual((listed["folder"], len(listed["logs"])), (folder, current.DRIVES))

    def test_without_a_folder_named_only_the_logs_read_out_of_an_ecu_are_offered(self):
        listed = self.logs(self.start("--map", SAMPLE))
        self.assertEqual((listed["folder"], listed["logs"]), (None, []))

    def test_it_says_where_the_page_is_and_that_a_real_unit_is_only_read(self):
        session, _ = self.start("--demo", SAMPLE)
        self.assertIn("http://127.0.0.1:", self.said)
        self.assertIn("simulated", self.said.lower())
        self.assertIn("a real ecu is only read, never written to", self.said.lower())
        self.assertFalse(session.allow_writes)

    def test_writing_to_a_real_unit_has_to_be_asked_for_and_is_said_loudly(self):
        session, _ = self.start("--demo", SAMPLE, "--allow-writes")
        self.assertTrue(session.allow_writes)
        self.assertIn("WRITING TO THE UNIT IS UNLOCKED", self.said)

    def from_elsewhere(self):
        request = urllib.request.Request(self.url + "/api/state", headers={"Host": "friends.trycloudflare.com",
                                                                           "Origin": "https://friends.trycloudflare.com"})
        try:
            with urllib.request.urlopen(request, timeout=5) as reply:
                return reply.status
        except urllib.error.HTTPError as exc:
            exc.close()
            return exc.code

    def test_a_shared_demo_is_answered_from_elsewhere(self):
        self.start("--demo", SAMPLE, "--share")
        self.assertEqual(self.from_elsewhere(), 200)
        self.assertIn("SHARED", self.said)

    def test_without_share_a_demo_is_answered_only_on_this_computer(self):
        self.start("--demo", SAMPLE)
        self.assertEqual(self.from_elsewhere(), 403)


class RefusalTest(unittest.TestCase):
    def refused(self, *arguments):
        err = io.StringIO()
        with redirect_stderr(err), redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as caught:
            session, server = cli.start(list(arguments) + ["--port", "0", "--no-browser", "--no-update-check"],
                                        session=NoUsbSession())
            server.shutdown()
            session.close()
        return caught.exception.code, err.getvalue()

    def test_share_is_only_for_a_simulated_ecu(self):
        for arguments in (("--map", SAMPLE, "--share"), ("--share",)):
            code, said = self.refused(*arguments)
            self.assertEqual(code, 2)
            self.assertIn("--share is only for --demo", said)

    def test_missing_map_file_is_refused_in_plain_words(self):
        code, said = self.refused("--map", "/nonexistent/tune.ftm")
        self.assertEqual(code, 2)
        self.assertIn("/nonexistent/tune.ftm", said)
        self.assertNotIn("Traceback", said)

    def test_file_that_is_not_a_map_is_refused_in_plain_words(self):
        code, said = self.refused("--demo", __file__)
        self.assertEqual(code, 2)
        self.assertIn("not a FuelTech map file", said)

    def test_logs_folder_that_does_not_exist_is_refused(self):
        code, said = self.refused("--demo", "--logs", "/nonexistent/logs")
        self.assertEqual(code, 2)
        self.assertIn("/nonexistent/logs", said)

    def test_demo_and_map_together_are_refused(self):
        code, _ = self.refused("--demo", __file__, "--map", __file__)
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
