"""The agent tools offered over MCP.

These need the mcp package (Python 3.10 or newer), which the rest of fttune does not, so the
plain test run skips them. Run them with:

    uv run --no-project --python 3.14 --with "mcp>=2.3,<3" python -I -B -m unittest discover -s tests -t . -k test_mcp
"""
import asyncio
import logging
import os
import shutil
import time
import unittest

try:
    from mcp import Client, StdioServerParameters
except ImportError:                                                 # the plain run, without the package
    Client = None

from fttune.logfile import Shelf
from fttune.server import serve
from fttune.session import Session

TUNER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLE = os.path.join(os.path.dirname(TUNER), "installer-payload", "C:", "Fueltech", "_SAMPLE START MAPS",
                      "Import Drag Race", "FT550 VQ35DE 60-2 VVT.ftm")
ECU_LOGS = ["list_ecu_logs", "fetch_ecu_log"]       # the ECU's own logs: listing them reads, reading one out asks the ECU
READING = ["status", "list_tables", "search", "list_features", "read_feature", "list_pages", "read_page", "find_settings", "read_table", "live_values", "sample_live",
           "live_on_table", "list_channels",
           "list_logs", "read_log", "log_readings", "log_on_table"]
CHANGING = ["change_table", "change_setting", "undo_change", "put_back_changes", "autotune_start", "autotune_apply",
            "autotune_put_back"]
AUTOTUNE = ["autotune_status", "autotune_start", "autotune_stop", "autotune_configure", "autotune_apply",
            "autotune_put_back"]
LOGS = os.path.join(os.path.dirname(TUNER), "installer-payload", "C:", "Fueltech", "Samples")


def text_of(result):
    return " ".join(block.text for block in result.content if getattr(block, "text", None))


@unittest.skipIf(Client is None, "the mcp package is not installed")
@unittest.skipUnless(os.path.exists(SAMPLE), "FT Manager's sample maps are not here")
class McpTest(unittest.TestCase):
    def setUp(self):
        from fttune import mcp_server
        logging.disable(logging.CRITICAL)               # the server logs every refusal; that is not test output
        self.addCleanup(logging.disable, logging.NOTSET)
        self.session = Session()
        self.session.open_demo(SAMPLE)
        served = serve(self.session, port=0, shelf=Shelf(LOGS))
        self.addCleanup(self.session.close)
        self.addCleanup(served.shutdown)
        self.url = "http://127.0.0.1:%d" % served.server_address[1]
        self.server = mcp_server.build(self.url)
        deadline = time.monotonic() + 3
        while not self.session.frame()["values"] and time.monotonic() < deadline:
            time.sleep(0.02)

    def ask(self, conversation, server=None):
        async def go():
            async with Client(server or self.server) as client:
                return await conversation(client)
        return asyncio.run(go())

    def call(self, name, **arguments):
        return self.ask(lambda client: client.call_tool(name, arguments))

    def test_every_tool_is_offered_and_says_what_it_does(self):
        tools = self.ask(lambda client: client.list_tools()).tools
        self.assertEqual([tool.name for tool in tools], READING + ECU_LOGS + ["watch_channels", "scope", "scope_window", "inputs_outputs",
                                                                   "edit_status",
                                                                   "change_table", "read_notes", "add_note", "change_setting",
                                                                   "undo_change", "put_back_changes"] + AUTOTUNE)
        for tool in tools:
            self.assertGreater(len(tool.description), 80, tool.name)
        marks = {tool.name: tool.annotations for tool in tools}
        self.assertTrue(marks["list_ecu_logs"].read_only_hint)
        self.assertEqual((marks["fetch_ecu_log"].read_only_hint, marks["fetch_ecu_log"].destructive_hint), (False, False))

    def test_tools_that_only_read_are_marked_as_such(self):
        tools = {tool.name: tool for tool in self.ask(lambda client: client.list_tools()).tools}
        for name in READING:
            self.assertTrue(tools[name].annotations.read_only_hint, name)
        self.assertTrue(tools["edit_status"].annotations.read_only_hint)
        self.assertTrue(tools["inputs_outputs"].annotations.read_only_hint)
        self.assertTrue(tools["autotune_status"].annotations.read_only_hint)
        for name in ("watch_channels", "autotune_stop", "autotune_configure"):
            asking = tools[name].annotations
            self.assertEqual((asking.read_only_hint, asking.destructive_hint), (False, False), name)

    def test_tools_that_change_the_engines_tune_are_marked_as_such(self):
        tools = {tool.name: tool for tool in self.ask(lambda client: client.list_tools()).tools}
        for name in CHANGING:
            marks = tools[name].annotations
            self.assertEqual((marks.read_only_hint, marks.destructive_hint, marks.idempotent_hint), (False, True, False), name)

    def test_agent_is_told_up_front_what_it_may_change_and_what_it_may_not(self):
        instructions = self.ask(lambda client: asyncio.sleep(0, client.instructions))
        self.assertIn("status", instructions)
        self.assertIn("edit_status", instructions)
        self.assertIn("switched that on", instructions)
        self.assertIn("cannot save", instructions)
        self.assertIn("read_notes", instructions)
        self.assertIn("autotune_stop", instructions)

    def test_change_is_refused_in_plain_words_until_it_is_switched_on_and_then_made(self):
        deadline = time.monotonic() + 3
        while self.session.frame()["slot"] is None and time.monotonic() < deadline:    # it says so four times a second
            time.sleep(0.02)
        refused = self.call("change_table", parameter=42, cells=[[0, 0]], operation="multiply", value=1.04)
        self.assertTrue(refused.is_error)
        self.assertIn("switched on", text_of(refused))
        self.session.agent_allow(True)
        made = self.call("change_table", parameter=42, cells=[[0, 0]], operation="multiply", value=1.04)
        self.assertFalse(made.is_error, text_of(made))
        self.assertEqual(made.structured_content["cells_changed"], 1)
        self.assertEqual(self.call("undo_change").structured_content["taken_back"], "Main fuel table A (by MAP)")

    def test_status_answers_with_data_an_agent_can_use(self):
        result = self.call("status")
        self.assertFalse(result.is_error)
        self.assertEqual((result.structured_content["source"], result.structured_content["unit"]["product"]),
                         ("simulated ECU", "FT550"))

    def test_table_is_read_by_its_parameter_number(self):
        table = self.call("read_table", parameter=46).structured_content
        self.assertEqual((table["title"], len(table["cells"])), ("Main ignition table (by MAP)", 24))

    def test_live_values_can_be_sampled_for_named_channels(self):
        result = self.call("sample_live", seconds=0.5, channels=[24]).structured_content
        self.assertEqual(result["channels"][0]["name"], "RPM")

    def test_log_can_be_laid_over_a_table_of_its_tune(self):
        logs = self.call("list_logs").structured_content["logs"]
        turbo = next(entry["file"] for entry in logs if "single turbo" in entry["file"])
        found = self.call("log_on_table", file=turbo, parameter=46, channel=231, start=0, end=5).structured_content
        self.assertEqual((found["table"]["title"], found["readings"]), ("Main ignition table (by MAP)", 501))
        self.assertEqual(found["bounds"]["from"], "autotune")
        every = self.call("log_on_table", file=turbo, parameter=46, channel=231, start=0, end=5, every=True).structured_content
        self.assertEqual((every["bounds"]["from"], every["left_out"]), ("every", 0))
        given = self.call("log_on_table", file=turbo, parameter=46, channel=231, start=0, end=5, low=0.8).structured_content
        self.assertEqual(given["bounds"], {"low": 0.8, "high": None, "from": "given"})

    def test_refusal_reaches_the_agent_in_plain_words(self):
        result = self.call("read_table", parameter=9999)
        self.assertTrue(result.is_error)
        self.assertIn("no table 9999", text_of(result))

    def test_agent_is_told_when_the_app_is_not_running(self):
        from fttune import mcp_server
        result = self.ask(lambda client: client.call_tool("status", {}), mcp_server.build("http://127.0.0.1:9"))
        self.assertTrue(result.is_error)
        self.assertIn("fttune is not running", text_of(result))

    def test_long_sample_does_not_hold_up_other_questions(self):
        async def both(client):
            sampling = asyncio.ensure_future(client.call_tool("sample_live", {"seconds": 1.5}))
            await asyncio.sleep(0.1)
            started = time.monotonic()
            await client.call_tool("status", {})
            answered_after = time.monotonic() - started
            await sampling
            return answered_after
        self.assertLess(self.ask(both), 1.0)

    @unittest.skipUnless(shutil.which("uv"), "uv is not installed")
    def test_the_launcher_serves_the_tools_over_stdin_and_stdout(self):
        launcher = StdioServerParameters(command=os.path.join(TUNER, "bin", "fttune-mcp"), args=["--url", self.url])
        result = self.ask(lambda client: client.call_tool("status", {}), launcher)
        self.assertEqual(result.structured_content["source"], "simulated ECU")


if __name__ == "__main__":
    unittest.main()
