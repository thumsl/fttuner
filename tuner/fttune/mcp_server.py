"""fttune's agent tools as an MCP server, for Claude Code and other agent hosts.

It is a thin wrapper: every tool forwards to the running app (see agent.py), which is what holds
the connection to the unit, and which decides whether a tool that changes the tune may do so. Needs the ``mcp`` package (version 2) and Python 3.10 or newer; the
rest of fttune needs neither. bin/fttune-mcp starts it.
"""
import argparse
import inspect
import os
from typing import Any, Optional, Union

import anyio
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from . import agent

INSTRUCTIONS = (
    "fttune reads a FuelTech engine control unit: the tables of its tune (map), the engine's live values, and "
    "saved logs. Call status first: it says whether a real unit, a simulated unit (made-up engine, not "
    "measurements) or just a map file is open. The tools talk to the fttune app on this computer, which a "
    "person has to have started. Then call read_notes: it holds what earlier sessions learned about this car; "
    "write down with add_note what the next session should know. "
    "Most tools only read; watch_channels only changes which live values the unit reports. Four tools change "
    "the tune the engine is running on: change_table, change_setting, undo_change and put_back_changes. They "
    "work only after a person has switched that on in the app, and only within limits (any table and setting, "
    "unless that person kept them to some tables); call edit_status before using them. Their changes are in the "
    "unit's working memory and the engine runs on them at once, so change little at a time and look at the "
    "live values after every change. Settings that say how the engine is built or wired (trigger, firing "
    "order, outputs, injector and coil types) are changed only when the owner asks for exactly that. These "
    "tools cannot save a change to the unit's flash, send a tune file or select another map: a person does "
    "those in the app.")

READS = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
ASKS = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
# changes what a running engine runs on: not read-only, and doing it twice is not the same as doing it once
CHANGES = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False)


def _about(method):
    return inspect.cleandoc(method.__doc__)


def build(url=agent.DEFAULT_URL):
    """The MCP server whose tools question the app at ``url``."""
    app = agent.App(url)
    server = MCPServer("fttune", instructions=INSTRUCTIONS)

    async def answer(ask, *arguments):
        def run():
            try:
                return ask(*arguments)
            except agent.ToolError as exc:
                raise ToolError(str(exc))
        return await anyio.to_thread.run_sync(run)         # off the event loop: a sample can take a minute

    @server.tool(description=_about(agent.App.status), annotations=READS)
    async def status() -> dict[str, Any]:
        return await answer(app.status)

    @server.tool(description=_about(agent.App.list_tables), annotations=READS)
    async def list_tables(search: str = "") -> dict[str, Any]:
        return await answer(app.list_tables, search)

    @server.tool(description=_about(agent.App.search), annotations=READS)
    async def search(query: str) -> dict[str, Any]:
        return await answer(app.search, query)

    @server.tool(description=_about(agent.App.list_features), annotations=READS)
    async def list_features() -> dict[str, Any]:
        return await answer(app.list_features)

    @server.tool(description=_about(agent.App.read_feature), annotations=READS)
    async def read_feature(feature: str) -> dict[str, Any]:
        return await answer(app.read_feature, feature)

    @server.tool(description=_about(agent.App.find_settings), annotations=READS)
    async def find_settings(search: str = "") -> dict[str, Any]:
        return await answer(app.find_settings, search)

    @server.tool(description=_about(agent.App.read_table), annotations=READS)
    async def read_table(parameter: int, fresh: bool = False) -> dict[str, Any]:
        return await answer(app.read_table, parameter, fresh)

    @server.tool(description=_about(agent.App.live_values), annotations=READS)
    async def live_values(search: str = "") -> dict[str, Any]:
        return await answer(app.live_values, search)

    @server.tool(description=_about(agent.App.sample_live), annotations=READS)
    async def sample_live(seconds: float = 5.0, channels: Optional[list[int]] = None,
                          series: bool = False) -> dict[str, Any]:
        return await answer(app.sample_live, seconds, channels, series)

    @server.tool(description=_about(agent.App.live_on_table), annotations=READS)
    async def live_on_table(parameter: int, channels: Optional[list[int]] = None, seconds: float = 30.0) -> dict[str, Any]:
        return await answer(app.live_on_table, parameter, channels, seconds)

    @server.tool(description=_about(agent.App.list_channels), annotations=READS)
    async def list_channels(search: str = "", limit: int = 60) -> dict[str, Any]:
        return await answer(app.list_channels, search, limit)

    @server.tool(description=_about(agent.App.list_logs), annotations=READS)
    async def list_logs() -> dict[str, Any]:
        return await answer(app.list_logs)

    @server.tool(description=_about(agent.App.read_log), annotations=READS)
    async def read_log(file: str) -> dict[str, Any]:
        return await answer(app.read_log, file)

    @server.tool(description=_about(agent.App.log_readings), annotations=READS)
    async def log_readings(file: str, channels: list[int], start: Optional[float] = None, end: Optional[float] = None,
                           points: int = 120) -> dict[str, Any]:
        return await answer(app.log_readings, file, channels, start, end, points)

    @server.tool(description=_about(agent.App.log_on_table), annotations=READS)
    async def log_on_table(file: str, parameter: int, channel: int, start: Optional[float] = None,
                           end: Optional[float] = None) -> dict[str, Any]:
        return await answer(app.log_on_table, file, parameter, channel, start, end)

    @server.tool(description=_about(agent.App.watch_channels), annotations=ASKS)
    async def watch_channels(channels: list[int]) -> dict[str, Any]:
        return await answer(app.watch_channels, channels)

    @server.tool(description=_about(agent.App.edit_status), annotations=READS)
    async def edit_status() -> dict[str, Any]:
        return await answer(app.edit_status)

    @server.tool(description=_about(agent.App.change_table), annotations=CHANGES)
    async def change_table(parameter: int, operation: str, value: Optional[float] = None,
                           rows: Optional[list[float]] = None, columns: Optional[list[float]] = None,
                           cells: Optional[list[list[int]]] = None, along: Optional[str] = None) -> dict[str, Any]:
        return await answer(app.change_table, parameter, cells, operation, value, along, rows, columns)

    @server.tool(description=_about(agent.App.read_notes), annotations=READS)
    async def read_notes() -> dict[str, Any]:
        return await answer(app.read_notes)

    @server.tool(description=_about(agent.App.add_note), annotations=ASKS)
    async def add_note(text: str) -> dict[str, Any]:
        return await answer(app.add_note, text)

    @server.tool(description=_about(agent.App.change_setting), annotations=CHANGES)
    async def change_setting(setting: str, value: Union[float, bool, str]) -> dict[str, Any]:
        return await answer(app.change_setting, setting, value)

    @server.tool(description=_about(agent.App.undo_change), annotations=CHANGES)
    async def undo_change() -> dict[str, Any]:
        return await answer(app.undo_change)

    @server.tool(description=_about(agent.App.put_back_changes), annotations=CHANGES)
    async def put_back_changes() -> dict[str, Any]:
        return await answer(app.put_back_changes)

    return server


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="fttune-mcp",
        description="fttune's agent tools as an MCP server on stdin and stdout. Start the app itself first (bin/fttune).")
    parser.add_argument("--url", default=os.environ.get("FTTUNE_URL", agent.DEFAULT_URL),
                        help="where the running app is (default %s, or $FTTUNE_URL)" % agent.DEFAULT_URL)
    args = parser.parse_args(argv)
    build(args.url).run("stdio")
    return 0
