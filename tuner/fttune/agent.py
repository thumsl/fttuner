"""What an agent can ask of the running app: what the page shows, as plain answers.

These go through the app's local HTTP interface, because the app is what holds the connection
to the ECU. Almost everything here reads. Four tools change the tune the ECU runs (change_table,
change_setting, undo_change, put_back_changes): only after a person has switched that on in the app,
only within limits, and only in the ECU's working memory; any table and any setting, unless that person
kept them to some tables. Autotune's tools (autotune_start, autotune_apply, autotune_put_back) change the
main fuel table the same way and under the same switch. Nothing here writes the ECU's flash, sends a tune
file or selects a map.

The docstrings of the tool methods are what an agent is told about each tool.
"""
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from .tables import Table

DEFAULT_URL = "http://127.0.0.1:8765"
LONGEST_SAMPLE_S = 60.0
FRESH_S = 2.0
FETCH_WAIT_S = 240.0                    # how long fetch_ecu_log waits for a log to be read out before it says how far it is
_OVER = ("done", "failed", "stopped")   # the stages of reading a log out of the ECU in which it no longer runs

_SOURCES = {"none": "nothing open", "file": "map file", "demo": "simulated ECU", "usb": "unit on USB"}
_NOTES = {
    "none": "Nothing is open. fttune has to be started with an ECU, with --demo, or with --map FILE.",
    "file": "A map file on its own: its tables can be read, there are no live values.",
    "demo": "This is a simulated ECU running a made-up engine: its live values are not measurements. "
            "edit_status says whether its tables can be changed.",
    "usb": "A real engine control unit. edit_status says whether its tables can be changed; everything else only reads.",
}


def _bounds_query(low, high, every):
    """The part of a request that says which readings of a channel laid over a table are kept (server._bounds)."""
    if every:
        return "&every=1"
    return "".join("&%s=%r" % (name, float(bound)) for name, bound in (("low", low), ("high", high)) if bound is not None)


class ToolError(Exception):
    """A tool cannot give an answer; the text says why, in words meant for whoever asked."""


class App:
    def __init__(self, url=DEFAULT_URL, timeout_s=5.0):
        self.url, self.timeout_s = url.rstrip("/"), timeout_s

    # ---- talking to the app ------------------------------------------------------------------------

    def _ask(self, path, body=None, timeout_s=None):
        request = urllib.request.Request(self.url + path)
        if body is not None:
            request = urllib.request.Request(self.url + path, data=json.dumps(body).encode(),
                                             headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=timeout_s or self.timeout_s) as reply:
                return json.loads(reply.read())
        except urllib.error.HTTPError as exc:
            try:
                reason = json.loads(exc.read()).get("error", "")
            except ValueError:
                reason = ""
            finally:
                exc.close()
            raise ToolError(reason or "the app answered with error %d" % exc.code)
        except (urllib.error.URLError, OSError, ValueError):
            raise ToolError("fttune is not running at %s. Someone has to start it first (bin/fttune for the ECU on USB, "
                            "bin/fttune --demo for a simulated ECU, bin/fttune --map FILE for a map file)." % self.url)

    def _connected(self):
        state = self._ask("/api/state")
        if not state["connected"]:
            raise ToolError("No ECU is connected, so there are no live values. %s"
                            % (state["problem"] or _NOTES[state["source"]]))
        return state

    # ---- the tools ---------------------------------------------------------------------------------

    def status(self):
        """What fttune has open right now: an ECU on USB, a simulated ECU, or a map file on its own.

        Gives the ECU's product, firmware version and number of map slots, the map file if there is
        one, which map slot is in use (counted from 1, as on the ECU's screen), and how many live
        values arrive per second. Call this first: the note says whether the live values are real
        measurements or come from a simulation.
        """
        state, frame = self._ask("/api/state"), self._ask("/api/frame")
        return {
            "source": _SOURCES[state["source"]], "connected": state["connected"], "problem": state["problem"],
            "unit": state["unit"], "map": state["map"],
            "map_in_use": None if frame["slot"] is None else frame["slot"] + 1,
            "live_updates_per_second": frame["rate"],
            "live_values_being_sent": len(state["watching"]) if state["connected"] else 0,
            "tables": len(state["tables"]),
            "note": _NOTES[state["source"]],
        }

    def list_tables(self, search=""):
        """The tables of the map: parameter number, title and section, the six main fuel and ignition tables first.

        ``search`` narrows the list to tables whose title or feature contains that text. Use the parameter
        number with read_table. ``feature`` and ``menu`` say where FT Manager's menu puts the table.
        ``in_use`` is false when FT Manager's own rules say the table is not used with the tune as it is
        (``why`` names the setting): changing such a table changes nothing the engine does, and change_table
        refuses it unless the person allowed it in fttune's preferences. It is true when the rules say the
        table is used, and null when that is not known. Titles and the units of the axes are FT Manager's own,
        read out of its program; a few tables it shows only in grids of a feature's screen have titles of ours.
        """
        wanted = search.strip().lower()
        tables = []
        for t in self._ask("/api/state")["tables"]:
            if wanted and not any(wanted in text.lower() for text in (t["title"], t["key"], t["feature"])):
                continue
            entry = {"parameter": t["parameter"], "title": t["title"], "main": t["main"], "feature": t["feature"],
                     "menu": t["group"], "in_use": t["in_use"]}
            if t["in_use"] is False:
                entry["why"] = t["why"]
            tables.append(entry)
        return {"count": len(tables), "tables": tables}

    def search(self, query):
        """Find anything to do with some words, the best first: pages (FT Manager's help text for them is searched
        too), tables, settings of the tune, live values and log files.

        Every word has to be found. A word counts most in a thing's name, then in FT Manager's own names for it
        (a page's key such as "nodeInjFastDecayPulse", a setting's path, a table's or a channel's key: whole, by
        the words they are made of, or by a piece of one), then in where it is, then in FT Manager's help text. A
        word found nowhere is taken for a slip of the keyboard. "extra" finds live values FT Manager's own display
        list leaves out. What is not in use in the tune as it is (FT Manager would not show it) is left out,
        unless the person chose to have it listed in fttune's preferences: ``off`` counts what was left out so.
        ``more`` counts what was found beyond these results; more words narrow it. Each result says what kind of
        thing it is, its name, a line of context, and the key to read it with (a table's parameter for
        read_table, a page's key for read_page, a channel's number, a log's file name).
        """
        answer = self._ask("/api/search?limit=30&q=%s" % urllib.parse.quote(str(query)))
        found = []
        for result in answer["results"]:
            where = urllib.parse.unquote(result["go"].split("/", 1)[1])
            on_page = None
            if result["kind"] == "table" and result["go"].startswith("#page/"):    # a table its page draws: "page/parameter"
                on_page, where = where.rsplit("/", 1)
            key = int(where) if result["kind"] in ("table", "channel") else where
            name = {"table": "parameter", "channel": "channel", "log": "file", "page": "page", "setting": "page"}.get(result["kind"], "feature")
            found.append(dict({"kind": result["kind"], "name": result["title"], "context": result["detail"], name: key},
                              **({"page": on_page} if on_page else {})))
        return dict({"results": found}, **{told: answer[told] for told in ("more", "off") if answer.get(told)})

    def list_features(self):
        """An older view of the tune's features, kept for the keys it gives; list_pages and read_page show the
        same things the way FT Manager's own screens do, and say reliably what is on.

        The features of the tune the way FT Manager's menu groups them (for example "Active traction control"),
        with how many tables each has and whether the tune has it switched on.

        ``on`` is true or false where a setting of the tune says so, and null where fttune has no rule for
        the feature or the settings are not known. An ECU's settings are read from it in the background after
        it connects, which takes some seconds; ``settings_known`` says whether they are there yet. Use the
        ``feature`` key with read_feature.
        """
        state = self._ask("/api/state")
        return {"settings_known": state["features_known"],
                "features": [{"feature": f["key"], "name": f["name"], "menu": f["group"], "tables": f["tables"],
                              "on": f["on"]} for f in state["features"] if f["key"]]}

    def read_feature(self, feature):
        """One feature by its key from list_features: whether it is switched on and which setting says so, its
        other settings as the tune stores them, and its tables with whether each is in use.

        Setting names and values are FuelTech's internal ones (some are Portuguese: Avancado is advanced,
        Simples is simple). Which settings belong to a feature is worked out from their names. Each setting
        has a ``path``: that is what change_setting takes.
        """
        try:
            page = self._ask("/api/feature?item=%s" % urllib.parse.quote(str(feature)))
        except ToolError as exc:
            if str(exc) == "no such feature":
                raise ToolError("This tune has no feature %s. list_features gives the keys." % feature)
            raise
        return {"feature": page["key"], "name": page["name"], "menu": page["group"], "on": page["on"],
                "switched_by": page["switches"], "settings_known": page["settings_known"], "settings": page["settings"],
                "tables": [{"parameter": t["parameter"], "title": t["title"], "in_use": t["in_use"], "why": t["why"]}
                           for t in page["tables"]]}

    def list_pages(self, include_off=False):
        """The tune the way FT Manager lays it out: every entry of its menu that has settings or tables, sorted
        under plain headings (Fuel, Ignition, Idle, Engine, Boost, ...).

        Each entry: ``page`` (the key for read_page, where it has settings), ``name``, ``heading``, ``under`` (the
        entry it sits under, if any: the tables a page shows are listed under it), ``table`` (a parameter for
        read_table, where it is a table), ``parts`` (the entries of FT Manager a page of fttune's own puts
        together), and ``on``.
        ``on`` is FT Manager's own rule for whether it shows the entry with the tune as it is: an entry that is
        off does nothing in the engine (a table by TPS while the main map is by MAP, the pages of a feature
        that is switched off). Entries that are off are left out unless ``include_off``; then ``why`` says which
        setting keeps them off. Features are switched on and off on the page "nodeConfigMapOptions" (Map options).
        """
        listed = []

        def walk(entries, heading, above=None):
            for entry in entries:
                if entry["off"] and not include_off:
                    continue
                found = {"name": entry["name"], "heading": heading, "on": not entry["off"]}
                if above:
                    found["under"] = above
                if entry.get("page"):
                    found["page"] = entry["id"]
                if entry.get("parts"):
                    found["parts"] = [part["name"] for part in entry["parts"] if include_off or not part["off"]]
                if entry.get("table") is not None:
                    found["table"] = entry["table"]
                if entry["off"]:
                    found["why"] = entry.get("why")
                if "page" in found or "table" in found:
                    listed.append(found)
                for table in entry.get("tables", []):           # the tables its page shows
                    if include_off or not table["off"]:
                        listed.append(dict({"name": table["name"], "heading": heading, "under": entry["name"], "table": table["table"],
                                            "on": not table["off"]}, **({"why": table.get("why")} if table["off"] else {})))
                walk(entry.get("items", []), heading, entry["name"])

        state = self._ask("/api/state")
        for heading in state.get("menu") or []:
            walk(heading["items"], heading["name"])
        return {"settings_known": state["features_known"], "count": len(listed), "entries": listed}

    def read_page(self, page):
        """One page of settings by its key from list_pages, as FT Manager's own screen for it: its blocks, and in
        each block the fields with FT Manager's label, the value in the tune, the ECU, and the choices where
        it is one of several.

        Each field has a ``path``: that is what change_setting takes, with the value written as ``value`` is
        (true or false, a number, or the ``value`` of one of ``choices``). ``usable`` is false where FT Manager
        would not let the field be changed with the tune as it is, and ``why`` names the setting it waits for:
        such a field does nothing until then. ``tables`` are the page's tables with whether each is in use.
        ``on`` false means the whole feature is off; ``switch`` is the setting that switches it on. A page whose key
        begins "our:" puts several of FT Manager's entries together (``parts`` in list_pages): it gives each of them,
        as one page is given, under ``parts``.
        """
        try:
            found = self._ask("/api/page?entry=%s" % urllib.parse.quote(str(page)))
        except ToolError as exc:
            if str(exc) == "no such page":
                raise ToolError("This tune has no page %s. list_pages gives the keys." % page)
            raise

        def fields(block, off, why):
            rows = ([dict(block["switch"], label="Enabled")] if block.get("switch") else []) + block["rows"]
            out = []
            for row in rows:
                field = {"label": row["label"], "path": row["path"], "value": row["value"]}
                if row.get("unit"):
                    field["unit"] = row["unit"]
                if row.get("options"):
                    field["choices"] = [{"label": option["label"], "value": option["value"]} for option in row["options"]]
                for limit in ("min", "max"):
                    if limit in row:
                        field[limit] = row[limit]
                if row.get("fixed"):
                    field["usable"], field["why"] = False, "It is shown here and not changed from here."
                elif row.get("disabled") or off:
                    field["usable"], field["why"] = False, row.get("why") or why
                else:
                    field["usable"] = True
                out.append(field)
            return out

        def blocks(found_blocks, off, why, above=""):
            out = []
            for block in found_blocks:
                now_off = off or bool(block.get("disabled"))
                reason = block.get("why") or why
                title = " \u203a ".join(part for part in (above, block["title"]) if part)
                out.append({"block": title or "General", "fields": fields(block, now_off, reason)})
                out += blocks(block.get("blocks", []), now_off, reason, title)
            return out

        def told(part):
            answer = {"page": part["id"], "name": part["name"], "heading": found["heading"], "on": not part["off"],
                      "blocks": blocks(part["blocks"], part["off"], part.get("why")),
                      "tables": [{"parameter": t["parameter"], "title": t["title"], "in_use": not t["off"], "why": t["why"]}
                                 for t in part["tables"]]}
            if part["off"]:
                answer["why"] = part.get("why")
            if part.get("switch"):
                answer["switch"] = {"path": part["switch"]["path"], "value": "true" if part["switch"]["on"] else "false"}
            return answer

        if not found.get("parts"):
            return told(found)
        # a page of fttune's own that puts several of FT Manager's entries together: each of them, as read_page gives one
        return {"page": found["id"], "name": found["name"], "heading": found["heading"], "on": not found["off"],
                "parts": [told(part) for part in found["parts"]]}

    def find_settings(self, search, fresh=False):
        """Find settings anywhere in the tune by the words in their names: every setting is looked at, also the many
        that no feature lists (injector data, sensors, outputs). Names are FuelTech's internal ones, often
        Portuguese or abbreviated (Bico or Inj for injector, TempoMorto or DeadTime for dead time, Vazao for
        flow, Bobina for coil, Avanco for advance), so try several short words, one at a time. Gives each
        setting's ``path`` (what change_setting takes) and its value as stored. An empty search lists the first ones.

        The values are the ECU's settings as fttune last read them. A setting somebody changed on the ECU's own
        screen since is not seen until they are read again: pass ``fresh=True`` for that (it takes some
        seconds), whenever a value may have been changed on the ECU or does not fit what the engine does."""
        answer = self._ask("/api/settings?search=%s%s" % (urllib.parse.quote(str(search)), "&fresh=1" if fresh else ""),
                           timeout_s=90.0 if fresh else None)
        return {"settings": answer["settings"], "more_not_shown": answer["more"]}

    def read_table(self, parameter, fresh=False):
        """One table of the map, by its parameter number: both axes and every cell, in engineering units.

        ``cells[i][j]`` belongs to row ``row_axis.values[i]`` and column ``column_axis.values[j]``.
        A table with a single row is a curve over its column axis (its one row value means nothing).
        For the main tables, while live values arrive, ``engine_now`` says where on the table the
        engine is: the live values along both axes, the nearest breakpoints and their cell, and
        ``table_value``, the table read at exactly that point (interpolated between the four cells
        around it; the ECU applies its own corrections on top, so this is not the final injection
        time or advance). A table read from an ECU is remembered; ``fresh`` reads it again, which
        matters if the map was changed on the ECU's own screen.
        """
        try:
            table = self._ask("/api/table?parameter=%d%s" % (int(parameter), "&fresh=1" if fresh else ""))
        except ToolError as exc:
            if "no such table" in str(exc):
                raise ToolError("This map has no table %s. list_tables gives the parameter numbers." % parameter)
            raise
        answer = {
            "parameter": table["parameter"], "title": table["title"], "internal_name": table["key"],
            "section": table["section"], "value_unit": table["value_unit"], "decimals": table["decimals"],
            "row_axis": {"unit": table["row_unit"], "live_channel": table["row_channel"], "values": table["rows"]},
            "column_axis": {"unit": table["column_unit"], "live_channel": table["column_channel"],
                            "values": table["columns"]},
            "cells": table["cells"],
        }
        if "slot" in table:
            answer["map"] = table["slot"] + 1
            answer["read_at"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(table["read_at"]))
        now = self._engine_on(table)
        if now:
            answer["engine_now"] = now
        return answer

    def _engine_on(self, table):
        if table["row_channel"] is None or table["column_channel"] is None or not table["rows"] or not table["columns"]:
            return None
        frame = self._ask("/api/frame")
        row_value = frame["values"].get(str(table["row_channel"]))
        column_value = frame["values"].get(str(table["column_channel"]))
        if frame["age"] is None or frame["age"] > FRESH_S or row_value is None or column_value is None:
            return None
        shaped = Table(None, table["rows"], table["columns"], table["cells"])
        r, c = shaped.locate(row_value, column_value)
        i, j = int(round(r)), int(round(c))
        return {"row_value": row_value, "column_value": column_value,
                "nearest_row": table["rows"][i], "nearest_column": table["columns"][j],
                "nearest_cell": table["cells"][i][j],
                "table_value": round(shaped.at(row_value, column_value), table["decimals"] + 1)}

    def live_values(self, search=""):
        """The engine's live values as the ECU is sending them right now: name, value and unit of each.

        ``search`` narrows them to names containing that text. ``age_seconds`` is how old the newest
        values are; more than a second or two means the ECU stopped sending. The ECU sends 47
        standard values; list_channels and watch_channels add others.
        """
        state, frame = self._connected(), self._ask("/api/frame")
        wanted = search.strip().lower()
        values = [{"channel": c["id"], "name": c["label"], "value": frame["values"][str(c["id"])], "unit": c["unit"]}
                  for c in sorted(state["watching"], key=lambda c: (c["group"], c["order"], c["id"]))
                  if str(c["id"]) in frame["values"] and (not wanted or wanted in c["label"].lower()
                                                          or wanted in c["key"].lower())]
        answer = {"source": _SOURCES[state["source"]], "age_seconds": frame["age"],
                  "map_in_use": None if frame["slot"] is None else frame["slot"] + 1, "values": values}
        if frame["age"] is None or frame["age"] > FRESH_S:
            answer["note"] = "No live values are arriving at the moment; these are the last ones received."
        return answer

    def sample_live(self, seconds=5.0, channels=None, series=False):
        """Watch live values for a while (60 seconds at most) and sum up what each did: lowest, highest, mean, first, last.

        ``channels`` are channel numbers (from live_values or list_channels); without them the main
        engine values are watched (engine speed, manifold pressure, throttle, lambda, injection
        time, injector duty, ignition advance, temperatures, battery, oil and fuel pressure).
        ``series`` adds every reading taken, with its time in seconds from the start. Readings are
        taken about twenty times a second. The call takes as long as ``seconds``.
        """
        seconds = float(seconds)
        if not 0 < seconds <= LONGEST_SAMPLE_S:
            raise ToolError("A sample can be at most %d seconds long (and longer than nothing)." % LONGEST_SAMPLE_S)
        state = self._connected()
        described = {c["id"]: c for c in state["watching"]}
        wanted = [int(i) for i in channels] if channels else state["vitals"]
        unknown = [i for i in wanted if i not in described]
        if unknown:
            raise ToolError("The ECU is not sending channel %s. live_values lists what it sends; watch_channels adds more."
                            % ", ".join(str(i) for i in unknown))
        times, readings, last_age = [], {i: [] for i in wanted}, None
        started = time.monotonic()
        while True:
            frame = self._ask("/api/frame")
            elapsed = time.monotonic() - started
            fresh = frame["age"] is not None and frame["age"] < 0.5
            if fresh and all(str(i) in frame["values"] for i in wanted):
                times.append(round(elapsed, 3))
                for i in wanted:
                    readings[i].append(frame["values"][str(i)])
            last_age = frame["age"]
            if elapsed >= seconds:
                break
            time.sleep(0.05)
        if not times:
            raise ToolError("No live values arrived in %.1f seconds (the newest are %s seconds old)."
                            % (seconds, "?" if last_age is None else round(last_age, 1)))
        answer = {"source": _SOURCES[state["source"]], "seconds": round(times[-1] - times[0], 3), "samples": len(times),
                  "channels": [{"channel": i, "name": described[i]["label"], "unit": described[i]["unit"],
                                "min": min(readings[i]), "max": max(readings[i]),
                                "mean": round(sum(readings[i]) / len(readings[i]), described[i]["decimals"] + 1),
                                "first": readings[i][0], "last": readings[i][-1]} for i in wanted]}
        if series:
            answer["series"] = dict({"seconds": times}, **{str(i): readings[i] for i in wanted})
        return answer

    def list_channels(self, search="", limit=60):
        """Every live value this firmware can send (about 1,350), with number, name, unit and whether it is being sent now.

        ``search`` narrows by name; at most ``limit`` are returned and ``matching`` says how many there
        were. Most names are FuelTech's internal ones with the underscores removed.
        """
        wanted = search.strip().lower()
        sent = {c["id"] for c in self._ask("/api/state")["watching"]}
        found = [c for c in self._ask("/api/channels")
                 if not wanted or wanted in c["label"].lower() or wanted in c["key"].lower()]
        found.sort(key=lambda c: (c["id"] not in sent, c["label"].lower()))
        return {"matching": len(found),
                "channels": [{"channel": c["id"], "name": c["label"], "unit": c["unit"], "being_sent": c["id"] in sent}
                             for c in found[:max(1, int(limit))]]}

    def watch_channels(self, channels):
        """Ask the ECU to send these live values (channel numbers from list_channels) on top of the 47 standard ones.

        This replaces any earlier extra selection; an empty list goes back to the standard ones.
        It changes only what the ECU reports, not the tune. How many extra values a real ECU
        will send at once is not known yet.
        """
        state = self._connected()
        wanted = [int(i) for i in channels]
        known = {c["id"] for c in self._ask("/api/channels")}
        unknown = [i for i in wanted if i not in known]
        if unknown:
            raise ToolError("This firmware has no channel %s. list_channels gives the numbers."
                            % ", ".join(str(i) for i in unknown))
        now = self._ask("/api/watch", {"ids": wanted})["watching"]
        standard = set(state["standard"])
        return {"extra": sorted(i for i in now if i not in standard), "being_sent": len(now)}

    # ---- changing the tune the unit runs ---------------------------------------------------------------

    _WORKING_MEMORY = ("Changes go to the ECU's working memory: the engine runs on them at once. They are not in the "
                       "unit's flash; only a person can save them there, with the Save to unit button on fttune's page "
                       "(it shows whenever edit_status lists something as not kept). A change that is not saved is "
                       "taken to be gone when the ignition is switched off, but that has not been confirmed on a real ECU.")

    @staticmethod
    def _cell(change, row_unit, column_unit):
        """One changed cell the way a tool hands it over: its axis values under their units, before and after."""
        row_name = row_unit if row_unit and row_unit != column_unit else "row_value"
        column_name = column_unit if column_unit and column_unit != row_unit else "column_value"
        return {row_name: change["row_value"], column_name: change["column_value"], "row": change["row"],
                "column": change["column"], "before": change["before"], "after": change["after"]}

    def _vitals(self, state):
        frame = self._ask("/api/frame")
        if frame["age"] is None or frame["age"] > FRESH_S:
            return {}
        watched = {c["id"]: c for c in state["watching"]}
        return {"%s (%s)" % (watched[i]["label"], watched[i]["unit"]) if watched[i]["unit"] else watched[i]["label"]:
                frame["values"][str(i)] for i in state["vitals"] if i in watched and str(i) in frame["values"]}

    _SCOPE = ("Channel names are a guess (FT Manager asks the ECU for no particular inputs), and values are what FT "
              "Manager would show, taken to be volts. Times count through the scans as if they followed each other; "
              "whether they do is not known.")

    def scope(self, seconds=1.0, rate=50000):
        """Take a capture with the ECU's own oscilloscope: its trigger inputs as the ECU itself samples them, raw,
        before it makes teeth and rpm of them. This is FT Manager's oscilloscope screen. Use it to see why the
        unit loses sync: how tall each tooth is, whether teeth are missing between two gaps of the wheel, noise.

        ``seconds``: 0.05 to 5. ``rate``: samples a second, one of 1000, 2500, 5000, 10000, 25000, 50000, 100000,
        250000, 500000. Take ten or more samples a tooth: a 60-2 wheel gives 1000 teeth a second at 1000 rpm, so
        50000 is good up to about 5000 rpm.

        For the time of the capture the ECU is in another mode: no live values come, and fttune asks it nothing
        else. On a real ECU this had never been tried when the tool was written, so: the first capture is
        refused unless the engine is stopped (ignition on), to see the ECU go into the mode and come out of it;
        after that take them with the car standing, out of gear, never while it is driven. A person has to
        have switched agents on in fttune. If ``unit_left_the_mode`` is false, or live values do not come back,
        tell the person at once: the ignition has to be switched off and on.

        Returns, for each of the two channels, its range and what there is of a toothed wheel in it: teeth
        counted, the time from tooth to tooth, how tall the teeth are (peak and trough: lowest, median,
        highest), the five weakest teeth, where the wheel's gap came by, the teeth between two gaps (58 on a
        60-2 wheel when none is lost) and the rpm of each turn. The samples themselves: scope_window.
        If ``scans`` is 0 the ECU sent something fttune could not read as its oscilloscope's: pass
        ``first_bytes`` and the byte counts on, they are what is needed to work out why.
        """
        if not 0.05 <= float(seconds) <= 5.0:
            raise ToolError("A capture takes from 0.05 to 5 seconds.")
        answer = self._ask("/api/agent/scope", {"seconds": float(seconds), "rate": int(rate)}, timeout_s=float(seconds) + 30.0)
        return self._scope_answer(answer)

    def scope_window(self, start_ms=0.0, length_ms=50.0, points=400):
        """Samples of the latest oscilloscope capture: from ``start_ms`` for ``length_ms``, both channels.

        At most ``points`` places a channel (up to 4000). Where the stretch holds more samples than that, each
        place gives the lowest and the highest sample of its part (``low`` and ``high``), so that no peak is
        lost; otherwise ``values`` are the samples themselves, ``step_ms`` apart. Take a short stretch around a
        time that scope's summary points at (a weak tooth, a gap) to see single teeth."""
        points = max(10, min(4000, int(points)))
        answer = self._ask("/api/scope?start=%s&length=%s&points=%d" % (float(start_ms), float(length_ms), points))
        return dict(self._scope_answer(answer), window=answer.get("window"))

    def inputs_outputs(self):
        """What the ECU says of its inputs and outputs right now: its own diagnostic panel, read only.

        ``inputs``: each input in use: its wire ("White 3"), the live channel it feeds (``channel`` is that
        channel's number, as live_values has it), the voltage on the pin as the ECU measures it, and whether the
        ECU takes the reading for sound (``state`` "ok", "error" or "off"; ``flags`` of "overflow", "underflow",
        "wrong_sample" say what is wrong with it). A sensor that is unplugged or shorted shows here before its
        value looks odd: a voltage stuck at 0 or 5 V, or state "error".
        ``outputs``: each output that has a function: its wire ("Gray 1"), what it does in FT Manager's words,
        what kind of thing that is, whether its pin is on right now, and whether its driver reports a fault.
        ``engine``: whether it has been started, its speed, and whether the ECU is powered from USB alone (then
        no output has anything to switch).
        With no ECU connected, ``live`` is false and the lists are what the tune on show assigns, without readings.

        An output can be switched on to try its wiring (an injector, a coil, a fan relay), but only by a person:
        on the page's Diagnostics view, with the engine stopped, for as long as they hold its button. There is no
        tool for it. ``testing`` says which output a person is holding right now, if any.
        """
        answer = self._ask("/api/io")
        wire = {"blue": "Blue", "gray": "Gray", "yellow": "Yellow"}
        return {
            "live": answer["live"], "seconds_old": answer["age"], "engine": answer["engine"],
            "inputs": [{"input": "White %d" % one["number"], "measures": one["label"], "channel": one["measure"],
                        "unit": one["unit"], "volts": one["volts"], "state": one["state"], "flags": one["flags"]}
                       for one in answer["inputs"]],
            "outputs": [{"output": "%s %d" % (wire[one["colour"]], one["place"]), "does": one["label"], "kind": one["kind"],
                         "on": one["on"], "fault": one["fault"]} for one in answer["outputs"]],
            "outputs_without_a_function": answer["idle"],
            "testing": next(("%s %d" % (wire[one["colour"]], one["place"]) for one in answer["outputs"]
                             if answer["testing"] and one["number"] == answer["testing"]["output"]), None),
            "note": "An output's pin being on is the ECU's own word for it; whether the thing wired to it works is "
                    "seen at the engine." if answer["live"] else "No ECU says what its pins do right now."}

    def _scope_answer(self, answer):
        found = {"taken": answer["taken"], "samples_a_second": answer["rate"], "seconds": answer["seconds"],
                 "samples": answer["samples"], "scans": answer["scans"], "unit_left_the_mode": answer["left"],
                 "engine_was_stopped": answer["engine_stopped"], "channels": answer["channels"],
                 "bytes": answer["bytes"], "bytes_not_understood": answer["bytes_not_understood"], "note": self._SCOPE}
        found["unbroken_runs"] = answer["unbroken_runs"]        # scans whose time stamps follow on are read as one run
        found["first_scans"] = answer["first_scans"]
        if "first_bytes" in answer:
            found["first_bytes"] = answer["first_bytes"]
        return found

    def edit_status(self):
        """Whether the tools that change the tune (change_table, undo_change, put_back_changes) can be used right now.

        ``can_change`` is true only after a person has switched it on in fttune (it is off at every start, and
        off again whenever the ECU was away); ``why_not`` says what is missing. With ``any_table`` every table
        of the tune may be changed (list_tables gives them); otherwise ``tables`` are the only ones.
        ``limits`` says how far one cell may be moved (the person chooses the level): in one change, and in
        all, counted from
        what the table held before the changes (per cent of the cell's value; degrees for ignition tables).
        ``changes_not_kept`` lists every cell that differs from that, whoever changed it, and
        ``settings_not_kept`` every setting: what is in the ECU's working memory and not saved to its flash.
        Changes that were never saved are found again when fttune is restarted or the ECU comes back, as long
        as the ECU still holds them. Read this before changing anything, and again whenever a change is refused.
        """
        state = self._ask("/api/state")
        agent, titles = state["agent"], {t["parameter"]: t["title"] for t in state["tables"]}
        kept_to = agent["tables"]                       # None: any table
        why = None
        if not agent["can"]:
            why = agent["why"]
        elif not agent["on"]:
            why = ("Changing the ECU's tables is not switched on for agents. A person switches it on in fttune's menu "
                   "(Let an agent change tables).")
        elif state.get("viewing"):
            why = ("A tune file is open on the page, so the tables on show are that file's and not the ECU's. Someone "
                   "has to go back to the ECU's tune on the page first.")
        limits = agent["limits"]
        if limits.get("free"):
            how_far = {"level": "free", "how": "Nothing limits how far a cell is moved. Only a person can have chosen this."}
        else:
            how_far = {"level": limits.get("level", "custom"),
                       "percent_per_change": limits["step"], "percent_in_all": limits["total"],
                       "degrees_per_change": limits["degrees"], "degrees_in_all": limits["degrees_total"],
                       "how": "Ignition tables: degrees. Main fuel tables: per cent of what the cell itself holds. Every "
                              "other table: that per cent of the table's largest value, whatever the cell holds, so small "
                              "cells, cells at nought and cells below it can be moved. 'In all' counts from what the "
                              "table held before the changes, or when a person last kept them."}
        return {"can_change": why is None, "why_not": why,
                "any_table": kept_to is None,
                "tables": [{"parameter": p, "title": titles.get(p)} for p in kept_to or []],
                "limits": how_far,
                "changes_not_kept": [{"parameter": c["parameter"], "table": c["what"], "row_value": c["row_value"],
                                      "column_value": c["column_value"], "before": c["before"], "after": c["after"]}
                                     for c in state["edit"]["changes"] if c["kind"] == "cell"] if state["edit"]["live"] else [],
                "settings_not_kept": [{"setting": c["path"], "before": c["before"], "after": c["after"]}
                                      for c in state["edit"]["changes"] if c["kind"] == "setting"] if state["edit"]["live"] else [],
                "source": _SOURCES[state["source"]], "note": self._WORKING_MEMORY}

    def change_table(self, parameter, cells=None, operation=None, value=None, along=None, rows=None, columns=None):
        """Change cells of one table of the tune the engine is running on. The engine uses the new values at once.

        Name the cells one of two ways. By where they lie: ``rows`` and ``columns``, each a range [from, to] in the
        values of that axis, ends included (for a main table: engine speed and load, for example
        rows=[2000, 3000], columns=[-0.4, 0.0]; one value twice for a single line). Or as ``cells``, [row, column]
        pairs counted from 0 as in read_table's ``cells[row][column]``.
        ``operation``: "set", "add", "subtract" or "multiply" with ``value``; "interpolate" with ``along``
        "rows", "columns" or "both" (straight lines between the outermost chosen cells, measured along the
        table's real axis values); "smooth" (each chosen cell moves towards its four neighbours). Either every
        chosen cell is changed or none. The ECU is asked for the table again afterwards and what it holds is
        compared with what was sent.

        It is refused, with the reason, unless edit_status says ``can_change``; for a table outside the ones
        it is kept to, if it is kept to some; and when a cell would move further than the limits allow, in this
        change or in all (the refusal says how far it may go; edit_status explains the limits). A real engine
        runs on these values: when it runs lean under load, add fuel first and look for the cause afterwards.
        One call does it all: the answer lists every changed cell with its axis values, before and after, and
        what the engine was doing at that moment, so nothing has to be read again to check it.
        """
        if not operation:
            raise ToolError("Say what to do with the cells: set, add, subtract, multiply, interpolate or smooth.")
        answer = self._ask("/api/agent/apply", {"parameter": int(parameter), "cells": cells, "operation": operation,
                                                 "value": value, "along": along, "rows": rows, "columns": columns})
        moved = sum(1 for c in answer["changed"] if c.get("by_unit"))
        note = self._WORKING_MEMORY if not moved else (
            "The ECU keeps this table in a form of its own: %d cell%s you did not name moved with the ones you changed "
            "(marked moved_by_unit). ``after`` is what the ECU holds now. " % (moved, "" if moved == 1 else "s") + self._WORKING_MEMORY)
        return {"table": answer["table"], "parameter": int(parameter), "cells_changed": answer["cells"],
                "value_unit": answer.get("value_unit"),
                "changed": [dict(self._cell(c, answer.get("row_unit"), answer.get("column_unit")),
                                 **({"moved_by_unit": True} if c.get("by_unit") else {}))
                            for c in answer["changed"]],
                "cells_still_changed": answer["not_kept"], "engine_now": answer.get("engine", {}),
                "note": note}

    def live_on_table(self, parameter, channels=None, seconds=30.0, low=None, high=None, every=False):
        """Where on a table the engine has been in the last ``seconds`` (600 at most), and what live values read
        there. It answers at once, from the live values the app keeps: there is nothing to wait for, so this is
        the quick way to see where the engine runs lean or rich while it is being driven.

        Per visited cell: its axis values, what the table holds there, how many readings fell nearest to it and
        for how long, and the lowest, mean and highest of each channel. ``channels`` are channel numbers;
        without them: lambda as the closed loop sees it, the lambda it aims for, and its correction, where the
        unit sends them. ``engine_now`` is where the engine is at this moment. Works for the six main tables
        (parameters 42 to 47), whose axes are known. A cell with few readings says little, and a lambda sensor
        lags behind the engine: readings taken while speed or load were changing quickly belong partly to the
        cells before.

        A lambda sensor reads up to 9.99 while it measures nothing (engine stopped with the ignition on, just
        after a cut), so the readings of a lambda sensor's channel outside autotune's lambda_min and lambda_max
        (0.60 to 1.30 unless the owner changed them) are left out of the means by default, as autotune leaves
        them out. ``low`` and ``high`` give other bounds for them (either alone for one bound); ``every`` keeps
        every reading. The lambda target, the correction and other channels are never thinned. ``bounds`` and
        ``left_out`` say per channel what was kept and how many readings were left out; each cell's value has
        its own ``left_out``, and a mean of None where nothing was kept.
        """
        state = self._connected()
        if channels is None:
            numbers = {c["key"]: c["id"] for c in state["watching"]}
            channels = [numbers[key] for key in ("LambdaMF_Index", "LambdaTargetIndex", "LambdaCorrectionIndex") if key in numbers]
        try:
            seen = self._ask("/api/live/table?parameter=%d&channels=%s&seconds=%r" % (
                int(parameter), ",".join(str(int(number)) for number in channels), min(600.0, float(seconds)))
                + _bounds_query(low, high, every))
        except ToolError as exc:
            if "no such table" in str(exc):
                raise ToolError("The ECU has no table %s. list_tables gives the parameter numbers." % parameter)
            raise
        row_unit, column_unit = seen["row_axis"]["unit"], seen["column_axis"]["unit"]
        row_name = row_unit if row_unit and row_unit != column_unit else "row_value"
        column_name = column_unit if column_unit and column_unit != row_unit else "column_value"
        now = seen["engine_now"]
        return {"table": seen["table"]["title"], "parameter": seen["table"]["parameter"],
                "value_unit": seen["table"]["value_unit"], "seconds": seen["seconds"], "readings": seen["readings"],
                "bounds": seen["bounds"], "left_out": seen["left_out"],
                "cells": [{row_name: c["row"], column_name: c["column"], "table_value": c["table_value"],
                           "readings": c["readings"], "seconds": c["seconds"], "values": c["values"]} for c in seen["cells"]],
                "engine_now": None if now is None else {row_name: now["row_value"], column_name: now["column_value"],
                                                        "nearest_cell": {row_name: now["nearest_row"],
                                                                         column_name: now["nearest_column"]}},
                "source": _SOURCES[state["source"]],
                "note": "A lambda sensor lags behind the engine, and a cell with few readings says little."}

    def change_setting(self, setting, value):
        """Change one setting of the tune the engine is running on: a number, a switch (true or false), or one of
        a setting's named choices. The engine uses the new value at once.

        ``setting`` is the ``path`` of a setting as read_feature lists it (for example "Config/IdlePID_KP");
        ``value`` is given the way read_feature shows values. What goes to the ECU is worked out by fttune from
        the layout of the ECU's map format: a byte or two of one of the ECU's blocks of settings, the rest of the block as the ECU has
        it. The block is read back afterwards and compared. It takes a moment.

        A named choice is given by its name exactly as the tune writes it (FuelTech's own names, often
        Portuguese: "Subida" and "Descida" are a rising and a falling edge). The layout of the map format says whether
        there is such a name; the names a setting has are not listed anywhere here, so take them from settings
        of the same kind or from the person. Such settings mostly say how the engine is wired (sensor edges,
        types, outputs): only on the person's word, and with the engine stopped.

        If the answer has before equal to after, the ECU held that value already (it was set on the ECU's own
        screen) and nothing was written. If it says the setting was changed on the ECU meanwhile, fttune's copy
        was behind: it reads the settings again by itself, so look the setting up again and repeat the change.

        The limits level of edit_status applies: a number moves by that percent of itself at a time, or by one
        step of its last digit if that is more (so 3 can go to 4), and by the level's total from where it
        started; at the careful level switches and named choices are left alone; at the free level there is
        no limit. Returns the value before and after and the main engine values at that moment. undo_change
        and put_back_changes take it back.
        """
        if isinstance(value, bool):
            value = "true" if value else "false"
        answer = self._ask("/api/agent/setting", {"path": str(setting), "value": value}, timeout_s=30.0)
        return {"setting": str(setting), "before": answer["before"], "after": answer["after"],
                "engine_now": answer["engine"], "changes_not_saved": answer["not_kept"], "note": self._WORKING_MEMORY}

    def undo_change(self):
        """Take the latest change to the ECU's tune back, on the ECU (whoever made it: these tools or a person
        on the page). Says which table or setting it was, or that there was nothing to take back. Can be called
        again for the change before it."""
        answer = self._ask("/api/agent/undo", {})
        undone = answer["undone"]
        return {"taken_back": undone["what"] if undone else None, "cells": undone.get("cells", 0) if undone else 0,
                "cells_still_changed": answer["not_kept"]}

    def read_notes(self):
        """What earlier sessions wrote down about this car: what was found, what was changed and why, what to
        leave alone. Read it before changing anything. Empty if nobody has written anything yet."""
        answer = self._ask("/api/notes")
        return {"notes": answer["notes"] or "(nothing written down yet)", "kept_in": answer["file"]}

    def add_note(self, text):
        """Write down, for whoever works on this car next (a later session of yours included), one thing worth
        knowing: a finding with its numbers, a change and the reason for it, something that did not work. One or
        two sentences; the date is added. It needs no switch: it changes nothing on the ECU."""
        answer = self._ask("/api/agent/note", {"text": str(text)})
        return {"written": True, "kept_in": answer["file"]}

    def put_back_changes(self):
        """Put every changed table and setting of the ECU back as it was before the changes (or as a person last
        saved it), on the ECU, at once. Use it when the engine runs worse than before and it is not clear which change did it."""
        answer = self._ask("/api/agent/revert", {})
        return {"put_back": answer["put_back"], "cells_still_changed": answer["not_kept"]}

    # ---- autotune ----------------------------------------------------------------------------------

    _AUTOTUNE = ("Autotune changes only the main fuel table of bank A (by MAP or by TPS, whichever the tune uses), in "
                 "the ECU's working memory: the engine runs on it at once. Nothing is saved to the ECU's flash (a "
                 "person does that on the page), and a whole run is one step of undo (undo_change takes it back). "
                 "Bank B's fuel table is not changed. On a simulated ECU the engine is made up: what it shows measures "
                 "nothing.")

    def _autotune(self, answer):
        """A run of autotune the way the tools hand it over."""
        table = answer.get("table") or {}
        row_unit, column_unit = table.get("row_unit"), table.get("column_unit")
        row_name = row_unit if row_unit and row_unit != column_unit else "row_value"
        column_name = column_unit if column_unit and column_unit != row_unit else "column_value"
        found = {"state": answer["state"], "started_by": answer["who"], "stopped_because": answer["said"],
                 "can_start": answer["can"], "why_it_cannot_start": answer["why"],
                 "can_write": answer["can_write"], "why_it_cannot_write": answer["why_write"],
                 "table": {name: table[name] for name in ("parameter", "title", "value_unit", "load")}
                 if table else None,
                 "target": answer["target"], "dead_time": answer["dead_time"], "settings": answer["settings"],
                 "now": answer["now"]}
        for name in ("seconds", "stats"):
            if name in answer:
                found[name] = answer[name]
        cells = answer.get("cells")
        if cells and table:
            rows, columns, kinds = table["rows"], table["columns"], {0: "untouched", 1: "measured", 2: "carried"}
            place = lambda r, c: {row_name: rows[r], column_name: columns[c], "row": r, "column": c}
            changed = sorted(((abs(now - base) / base if base else 0.0, r, c)
                              for r, line in enumerate(cells["now"]) for c, now in enumerate(line)
                              for base in (cells["base"][r][c],) if now != base), reverse=True)
            found["changed_most"] = [dict(place(r, c), before=cells["base"][r][c], after=cells["now"][r][c],
                                          percent=round(100.0 * (cells["now"][r][c] / cells["base"][r][c] - 1), 2)
                                          if cells["base"][r][c] else None, kind=kinds[cells["kind"][r][c]])
                                     for _, r, c in changed[:12]]
            found["proposals"] = [dict(place(r, c), now=cells["now"][r][c], proposed=proposed)
                                  for r, line in enumerate(cells["proposed"]) for c, proposed in enumerate(line)
                                  if proposed is not None]
        if "not_kept" in answer:
            found["cells_still_changed"] = answer["not_kept"]
        found["note"] = self._AUTOTUNE
        return found

    def autotune_status(self):
        """What autotune is doing: whether it runs (``state``: idle, running or stopped), who started it, why it
        stopped by itself if it did, the fuel table it works on, its settings, and ``now``: the engine's values,
        the lambda target used, the error (per cent, positive is lean), the sensor's delay and ``gate``, why
        readings are or are not learnt from at this moment ("ok" is learning). With a run: ``stats`` (writes,
        cells changed, mean error of the measured cells when first measured and now), the twelve cells changed
        most (axis values, before, after, per cent, and whether from their own readings or carried from their
        neighbours), and the proposals not yet written. ``can_start`` and ``why_it_cannot_start`` say whether
        autotune_start would work now. ``stats.stuck`` counts cells left alone because two corrections of their own
        did not move their lambda: look for a misfire, the lambda sensor, or the fuel supply there. Watch this while
        a run goes on.
        """
        return self._autotune(self._ask("/api/autotune"))

    def autotune_start(self, mode=None, level=None, rpm_min=None, rpm_max=None, load_min=None, load_max=None,
                       temp_min=None, total_max=None, settings=None):
        """Start autotune: it corrects the main fuel table, cell by cell, from measured lambda against the ECU's
        lambda target, while the engine runs. Read edit_status and autotune_status first.

        ``mode`` "apply" writes its corrections to the ECU as it learns them (the engine runs on them at once);
        "propose" writes nothing and only works out what it would write (autotune_apply writes those). ``level``
        "gentle", "normal" or "fast" sets how hard it corrects. ``rpm_min``, ``rpm_max`` (rpm) and ``load_min``,
        ``load_max`` (the table's load: bar of MAP or per cent of TPS) are the window outside which no cell is
        touched; ``temp_min`` (degrees C) the engine temperature below which nothing is learnt; ``total_max`` the
        most per cent a cell moves in all. ``settings`` takes any other setting (autotune_configure lists them),
        and None there for rpm_max and the like means no limit. What is given is set, the rest stays as it was.

        It needs a person to have switched agents on in fttune. An agent's run is held to the agent's limits
        (edit_status): no cell moves more than they allow. A stopped run of yours goes on where it stopped; one a
        person started is not yours to go on with, and while a person's run is running you may only stop it.
        Watch autotune_status while it runs, and look at the engine's values; autotune_stop stops it at once.
        """
        given = dict(settings or {})
        for name, value in (("mode", mode), ("level", level), ("rpm_min", rpm_min), ("rpm_max", rpm_max),
                            ("load_min", load_min), ("load_max", load_max), ("temp_min", temp_min),
                            ("total_max", total_max)):
            if value is not None:
                given[name] = value
        return self._autotune(self._ask("/api/agent/autotune/start", {"settings": given}))

    def autotune_stop(self):
        """Stop autotune at once, whoever started it. Nothing it wrote is taken back (autotune_put_back does that,
        undo_change takes a whole run back); its record stays, for autotune_status. It needs no switch: stopping is
        always allowed."""
        return self._autotune(self._ask("/api/agent/autotune/stop", {}))

    def autotune_configure(self, settings):
        """Change some of autotune's settings, by name: {"setting": value}. A running autotune takes them at once;
        they are kept for the next run. A setting out of its range is refused, and the refusal names it.

        Where it acts: rpm_min (rpm, 0 to 20000; default 1200), rpm_max (rpm, above rpm_min, or null for no limit),
        load_min and load_max (the table's load: bar of MAP or per cent of TPS; null for no limit), temp_min (engine
        temperature, -40 to 150 degrees C; 70), total_max (the most a cell moves in all, 1 to 100 per cent; 25).
        What counts as a reading: lambda_min (0.4 to 1.0; 0.60) and lambda_max (1.0 to 2.0; 1.30), outside which a
        reading is not believed; tps_rate_max (1 to 1000 per cent a second; 30), faster than which the throttle is
        moving; settle_s (0 to 10 s; 1.0), the wait after the throttle moved, a fuel cut or a start; target ("ecu",
        the ECU's own target, or a fixed lambda from 0.5 to 1.5); dead_time ("ecu", the ECU's injector dead time, or
        0 to 5 ms). Under boost: boost_above (bar of MAP, or null; 0.10), above which the next two hold;
        boost_rich_only (true or false; true), fuel is only added there; lean_guard (true or false; true), a clearly
        lean reading there adds fuel at once; lean_trip (2 to 30 per cent; 8), how lean clearly is. The controller:
        level ("gentle", "normal", "fast" or "custom"; a level sets the next four), gain (0.05 to 1; 0.5), the share
        of a cell's error put into it at a time; evidence_s (0.2 to 30 s; 1.0), the readings a cell needs;
        deadband (0 to 20 per cent; 1.5), a smaller error changes nothing; step_max (0.5 to 25 per cent; 6), the most
        a cell moves at once; damping (true or false; true), halving a cell's gain when its corrections reverse;
        spread (0 to 1; 0.5), the share unvisited neighbouring cells follow; write_every_s (0.25 to 30 s; 1.0), at
        most one write to the ECU in that time; mode ("apply" or "propose"). The sensor's delay: delay_fixed_s (0 to
        2 s; 0.10) and delay_flow_s (0 to 5 s; 0.12, the exhaust's travel at 1000 rpm and 1 bar absolute); blur_max
        (0.1 to 2 cells; 0.5), how far the engine may move while the exhaust travels.

        It needs agents switched on, and is refused while a run a person started is running. step_max and
        total_max of an agent's run are held to the agent's limits whatever is set here.
        """
        if not isinstance(settings, dict):
            raise ToolError("Give the settings by name, as {\"setting\": value}.")
        return self._autotune(self._ask("/api/agent/autotune/settings", settings))

    def autotune_apply(self):
        """Write the corrections autotune proposes now (in "propose" mode it works them out and writes nothing until
        this is called) to the ECU's working memory: the engine runs on them at once. A run whose changes the ECU
        lost (switched off or restarted before a save) proposes them again once the ECU is back, and this writes
        them too. Same switch and limits as autotune_start; refused while a run a person started is running. Look
        at the engine's values afterwards."""
        return self._autotune(self._ask("/api/agent/autotune/apply", {}))

    def autotune_put_back(self):
        """Stop autotune and give every cell its run changed what it held when the run began, on the ECU, at once.
        Use it when the engine runs worse than before the run. Same switch as autotune_start; refused while a run a
        person started is running (stop it, or ask the person)."""
        return self._autotune(self._ask("/api/agent/autotune/put_back", {}))

    # ---- logs --------------------------------------------------------------------------------------

    def _log(self, path, file):
        try:
            return self._ask(path)
        except ToolError as exc:
            if str(exc) == "no such log":
                raise ToolError("There is no log %s. list_logs gives the file names." % file)
            raise

    def list_logs(self):
        """The log files fttune can show, newest first: FT Manager logs (.ftml) in its logs folder, and the logs read
        out of an ECU's own log memory (``from_ecu``; fetch_ecu_log reads one out).

        Use a file name with read_log, log_readings and log_on_table.
        """
        listed = self._ask("/api/logs")
        return {"folder": listed["folder"], "ecu_folder": listed.get("ecu_folder"),
                "logs": [{"file": entry["file"], "megabytes": round(entry["bytes"] / 1e6, 2),
                          "changed": time.strftime("%Y-%m-%d %H:%M", time.localtime(entry["modified"])),
                          "from_ecu": bool(entry.get("ecu"))}
                         for entry in listed["logs"]]}

    def read_log(self, file):
        """What one log holds: the ECU and firmware that recorded it, when, how long, the name of the tune stored
        with it, and every recorded channel with its unit, how often it was sampled, and its lowest and highest value.

        Times are seconds on the log's own clock. Zero is where FT Manager puts it (for a drag run, the
        launch), so a log usually starts at a negative time. ``run`` is the stretch FT Manager shows first.
        Channel kinds: analog is a measured value; digital, cut and gear are switches and states (0 or 1,
        or a gear number). ``cuts`` says what cut the engine, if anything did: for each cause (FT Manager's name and
        its cut channel's number) how long it cut in all, when it first and last cut, and its highest per cent.
        A cut by the safe mode ("Ign Cut - Safe mode") is what an alert set to "Safe mode" makes; its ``why`` names
        the events the ECU noted in the reading such a cut began in (FT Manager's names: "Overboost", "EGT Cyl. #1 -
        High Temperature"), which is the alert that set it off where the ECU noted one. A cut that is the log's
        first reading and no more is left out: it is no cut of the engine.
        log_readings with the channel "cuts" gives every cut of a stretch as [from s, to s, cause, per cent].
        Channels fttune works out from the recorded ones say so in ``computed`` ('ftmanager': FT Manager's math
        channels, such as base fuel pressure (differential); 'fttune': lambda error and the power estimate; 'custom':
        the owner's formula; 'tune': what a table of the log's own tune gives where the engine was, such as the
        battery voltage or engine temperature compensation, which the ECU records no channel for) and what each is in
        ``about``. A 'tune' channel is worked out when its readings are asked for (log_readings): until then its
        ``min`` and ``max`` are null. It is the table's own value, not what the ECU did with it. The power estimate (crank and wheel power, crank torque,
        air flow, power at best mixture and timing, what mixture and timing cost, best timing) is worked out from
        fuel flow, lambda and ignition timing with the owner's settings: an estimate, never a measurement. Power is in
        kW, torque in Nm and air flow in g/s, whatever units the page shows them in.
        """
        summary = self._log("/api/log?file=%s" % urllib.parse.quote(file), file)
        return {
            "file": summary["file"], "recorded": summary["recorded"], "unit": summary["unit"],
            "firmware": summary["firmware"], "tune": summary["tune"], "notes": summary["notes"],
            "starts_at_s": summary["start_s"], "ends_at_s": summary["end_s"], "duration_s": summary["duration_s"],
            "run": {"from_s": summary["run"][0], "to_s": summary["run"][1]},
            "cuts": summary.get("cuts", []),
            "channels": [dict({"channel": c["id"], "name": c["label"], "unit": c["unit"], "kind": c["kind"],
                               "every_ms": c["every_ms"], "samples": c["samples"], "min": c.get("min"), "max": c.get("max")},
                              **({"computed": c["computed"], "about": c.get("formula") or c.get("about")} if c.get("computed") else {}))
                         for c in summary["channels"] if c["samples"]],
        }

    def log_readings(self, file, channels, start=None, end=None, points=120):
        """Readings of some channels of a log (channel numbers from read_log) between two moments in seconds on the
        log's clock; without them, the whole log.

        Per channel: how many readings the stretch holds, their lowest, highest and mean (worked out from
        all of them), and the readings themselves thinned to at most ``points`` (2,000 at most). Every
        reading returned is a real one with its time; the thinning keeps the lowest and the highest of each
        slice of time, so peaks survive. Ask for a short stretch to get every reading. "cuts" in place of a
        channel number gives what cut the engine as ``runs``: [from s, to s, cause (its cut channel), per cent],
        and as ``why`` the moment each cut by the safe mode began with the events the ECU noted in that reading.
        """
        wanted = ",".join("cuts" if str(number).strip().lower() == "cuts" else str(int(number)) for number in channels)
        if not wanted:
            raise ToolError("Name at least one channel number; read_log lists them.")
        query = "/api/log/series?file=%s&channels=%s&points=%d" % (urllib.parse.quote(file), wanted,
                                                                  min(2000, max(2, int(points))))
        for name, moment in (("start", start), ("end", end)):
            if moment is not None:
                query += "&%s=%r" % (name, float(moment))
        answer = self._log(query, file)
        return {"file": answer["file"], "log_starts_at_s": answer["start_s"], "log_ends_at_s": answer["end_s"],
                "channels": [dict({"channel": s["id"], "name": s["label"], "unit": s["unit"], "samples": s["samples"]},
                                  **{key: s[key] for key in ("min", "max", "mean", "seconds", "values", "runs", "why") if key in s})
                             for s in answer["series"]]}

    def log_on_table(self, file, parameter, channel, start=None, end=None, low=None, high=None, every=False):
        """Where on a table the engine was during a log, and what one channel read there: the usual way to judge a
        fuel or ignition table against a log (for instance lambda over the main fuel table).

        The table is taken from the tune stored inside the log, which is the one that was in the ECU when it
        was recorded. For every reading of ``channel`` (between ``start`` and ``end`` seconds, if given) the
        nearest cell is found from the values along the table's two axes at that moment. Per visited cell:
        its row and column values, what the table holds there, how many seconds the engine spent there, how
        many readings were kept and how many left out, and the lowest, mean and highest of those kept. Works
        for the six main tables (parameters 42 to 47), whose axes are known. Cells with few readings say
        little; so do readings taken while the engine was changing quickly, since a sensor such as lambda lags
        behind.

        A lambda sensor reads up to 9.99 while it measures nothing (engine stopped with the ignition on, just
        after a cut), and such readings would make cells look very lean. So for a lambda sensor's channel the
        readings outside autotune's lambda_min and lambda_max (0.60 to 1.30 unless the owner changed them) are
        left out by default, as autotune leaves them out; for any other channel nothing is. ``low`` and
        ``high`` give other bounds (either alone for one bound), for any channel; ``every`` keeps every
        reading. ``bounds`` says which were used, ``left_out`` how many readings were left out in all; a cell
        where none was kept has a mean of None.
        """
        query = "/api/log/table?file=%s&parameter=%d&channel=%d" % (urllib.parse.quote(file), int(parameter), int(channel))
        for name, moment in (("start", start), ("end", end)):
            if moment is not None:
                query += "&%s=%r" % (name, float(moment))
        return self._log(query + _bounds_query(low, high, every), file)

    def list_ecu_logs(self):
        """The logs the connected ECU keeps in its own memory (its internal datalogger), newest first: number, name
        ("Log N", as FT Manager calls it), size, how much of the log memory it takes, the map slot it was recorded
        on (from 1), and the file it was put in if it was read out before (read_log works on that at once).

        This reads the ECU's list of logs (a few kilobytes), at any time, also with the engine running. The ECU's
        logs carry no clock time: which is newest is known only from their order. fetch_ecu_log reads one out.
        """
        listed = self._ask("/api/unit/logs", timeout_s=60.0)
        return {"logs": [{"log": entry["log"], "name": entry["name"], "kilobytes": round(entry["bytes"] / 1024.0, 1),
                          "percent_of_memory": entry["share"], "map_slot": entry["slot"], "file": entry["file"]}
                         for entry in reversed(listed["logs"])],
                "memory_kilobytes": round(listed["memory"] / 1024.0), "unusable_entries": listed["unusable"]}

    def fetch_ecu_log(self, log=None):
        """Read one log out of the connected ECU's own log memory (the newest when ``log`` is not given; numbers
        come from list_ecu_logs) and answer with its file name and what read_log gives for it, so that log_readings
        and log_on_table can follow at once.

        fttune asks the ECU for the log's bytes (thousands of requests: seconds to minutes) and FuelTech's own code
        makes the log file of them, with the tune of the map slot the log was recorded on, read from the ECU too.
        On a real ECU the engine has to be stopped for it. The log carries no clock time: its "recorded" is when it
        was read out. ``tune`` says which tune the file holds: normally the slot's, read just now; if reading that
        failed, the one read when the ECU connected, and why. A log read out before is not read again: its file is
        answered. If it takes longer than this tool waits, it says how far it is: call it again with the same log to
        wait on. Nothing is written to the ECU; its log memory is not erased.
        """
        listed = self._ask("/api/unit/logs", timeout_s=60.0)["logs"]
        if not listed:
            raise ToolError("The ECU holds no logs.")
        number = int(log) if log is not None else listed[-1]["log"]
        entry = next((one for one in listed if one["log"] == number), None)
        if entry is None:
            raise ToolError("The ECU has no log %d. list_ecu_logs gives the ones it has." % number)
        if entry["file"]:
            return {"file": entry["file"], "log": number, "read_before": True, "read_log": self.read_log(entry["file"])}
        fetching = self._ask("/api/unit/logs/fetching")["fetching"]
        if not (fetching is not None and fetching["stage"] not in _OVER and fetching["logs"] == [number]):
            fetching = self._ask("/api/unit/logs/fetch", {"logs": [number], "who": "agent"}, timeout_s=30.0)["fetching"]
        until = time.monotonic() + FETCH_WAIT_S
        while fetching["stage"] not in _OVER and time.monotonic() < until:
            time.sleep(0.5)
            fetching = self._ask("/api/unit/logs/fetching")["fetching"] or {"stage": "failed", "problem": "it is gone"}
        if fetching["stage"] in ("failed", "stopped") and fetching.get("file") and fetching.get("tune") == "connected":
            # the log is there, made with the tune as read when the ECU connected; reading that tune again did not end well
            return {"file": fetching["file"], "log": number, "read_before": False, "tune": fetching.get("problem"),
                    "read_log": self.read_log(fetching["file"])}
        if fetching["stage"] == "failed":
            raise ToolError("Log %d could not be read out: %s" % (number, fetching.get("problem") or "no reason given"))
        if fetching["stage"] == "stopped":
            raise ToolError("Reading log %d out was stopped on the page." % number)
        if fetching["stage"] != "done":
            return {"log": number, "still_reading": True, "stage": fetching["stage"],
                    "kilobytes_read": round(fetching["done"] / 1024.0, 1),
                    "kilobytes_in_all": round(fetching["total"] / 1024.0, 1),
                    "note": "Still being read out. Call fetch_ecu_log again with log=%d to wait for it." % number}
        return {"file": fetching["file"], "log": number, "read_before": False,
                "tune": "the tune of the map slot the log was recorded on, read from the ECU just now",
                "read_log": self.read_log(fetching["file"])}
