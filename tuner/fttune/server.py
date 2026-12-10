"""The local web server: the UI's pages, the data behind them, and the stream of live values.

Listens on this machine only. Nothing here decides to change anything on an ECU: what does (the edit_, agent_ and
autotune_ methods of the session) is only reached by JSON from this computer, sent by its own page, its tools, or
the same page as served from the web (SITES).
"""
import json
import mimetypes
import os
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

from . import __version__, catalog, computed, edit, finding, i18n, logtune, report
from .i18n import said, tr
from .logfile import CUTS, EVERY, Shelf

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
# Windows takes these from its registry, which can say text/plain for .js; a browser then refuses the page's modules
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("application/json", ".json")
mimetypes.add_type("font/woff2", ".woff2")
LIVE_HZ = 20.0
LARGEST_LOG = 256 * 1024 * 1024         # bytes; FT Manager's sample logs are under half a megabyte
# where fttune's page is served from the web (tuner/deploy): opened there, it uses the fttune on the computer it is
# opened on, and is answered as this computer's own page is
SITES = ("https://tuner.thums.com.br",)


def _bounds(query):
    """The bounds a channel laid over a table is kept within, as a request gives them: every=1 for every reading,
    low and high (either alone for one bound), else None (logfile.reading_bounds then chooses). ValueError if not numbers."""
    one = lambda name: query.get(name, [""])[0].strip()
    if one("every") in ("1", "true"):
        return EVERY
    if one("low") or one("high"):
        return (float(one("low")) if one("low") else None, float(one("high")) if one("high") else None)
    return None


def _handler(session, shelf, anyone=False, updates=None):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):               # keep the terminal quiet
            pass

        def end_headers(self):
            # the page from fttune's site may read what it is answered (the browser keeps it from reading it otherwise)
            asked = getattr(self, "headers", None)          # (not there for a request too broken to be read)
            origin = (asked.get("Origin") or "").strip().lower() if asked is not None else ""
            if origin in SITES:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
            super().end_headers()

        def _json(self, data, status=200):
            if status >= 500 and isinstance(data, dict) and data.get("error"):     # the ECU, or fttune, failed it
                session.failures.note("request %s" % urlparse(self.path).path, data["error"])
            body = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _file(self, relative):
            path = os.path.normpath(os.path.join(WEB, relative.lstrip("/") or "index.html"))
            if not path.startswith(WEB + os.sep) or not os.path.isfile(path):
                return self._json({"error": tr("not found")}, 404)
            with open(path, "rb") as fh:
                body = fh.read()
            kind = mimetypes.guess_type(path)[0] or "application/octet-stream"
            self.send_response(200)
            self.send_header("Content-Type", kind + ("; charset=utf-8" if kind.startswith("text/") or
                                                     kind == "application/javascript" else ""))
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _frame(self):
            frame = session.frame()
            frame["values"] = {str(k): v for k, v in frame["values"].items()}
            return frame

        def _log(self, path, query):
            one = lambda name: query.get(name, [""])[0]
            try:
                log = shelf.open(one("file"))
            except KeyError:
                return self._json({"error": tr("no such log")}, 404)
            except ValueError as exc:
                return self._json({"error": said(exc)}, 422)
            computed.attach(log, session.prefs.get("computed_channels"), session.prefs.get("power_estimate"))
            if path == "/api/log":
                return self._json(dict(log.describe(), name=shelf.title(one("file")), display=computed.display(log.tune),
                                       estimate=computed.effective(log, session.prefs.get("power_estimate"))))
            if path == "/api/log/tables":           # the tables of its tune the log can be followed on
                try:
                    return self._json({"tables": logtune.tables(log)})
                except ValueError as exc:
                    return self._json({"error": said(exc)}, 422)
            try:
                numbers = [CUTS if number.strip() == CUTS else int(number) for number in one("channels").split(",")
                           if number.strip()]
                start = float(one("start")) if one("start") else None
                end = float(one("end")) if one("end") else None
                points = min(5000, max(2, int(one("points") or 600)))
                parameter, channel = int(one("parameter") or 0), int(one("channel") or 0)
                bounds = _bounds(query)
            except ValueError:
                return self._json({"error": tr("channels and tables are numbers, start and end are seconds")}, 400)
            if path == "/api/log/place":            # where the engine was on a table, along the log (logtune.py)
                try:
                    shown = session.table_like(log.tune, parameter) if log.tune is not None else None
                    return self._json(logtune.place(log, parameter, shown, start, end, points))
                except KeyError as exc:
                    return self._json({"error": tr("the log has no table or channel %s") % exc.args[0]}, 404)
                except ValueError as exc:
                    return self._json({"error": said(exc)}, 422)
            if path == "/api/log/suggest":          # what the log says the main fuel table should hold
                try:                                # for what the tune on show holds now, where it is this log's still
                    fuel = logtune.main_tables(log)["fuel"]
                    shown = session.table_like(log.tune, fuel) if fuel is not None else None
                    return self._json(logtune.suggest(log, session.prefs.get("autotune"), start, end, shown,
                                                      "all" if one("volts") == "all" else "covered"))
                except ValueError as exc:
                    return self._json({"error": said(exc)}, 422)
            if path == "/api/log/table":
                try:
                    return self._json(log.on_table(parameter, channel, start, end, bounds, session.lambda_bounds()))
                except KeyError as exc:
                    return self._json({"error": tr("the log has no table or channel %s") % exc.args[0]}, 404)
                except ValueError as exc:
                    return self._json({"error": said(exc)}, 422)
            try:
                series = log.series(numbers, start, end, points)
            except KeyError as exc:
                return self._json({"error": tr("the log has no channel %s") % exc.args[0]}, 404)
            return self._json({"file": one("file"), "start_s": round(log.start_s, 4), "end_s": round(log.end_s, 4),
                               "series": series})

        def _download(self, name, data):
            """Bytes to be saved as a file of this name."""
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''%s" % quote(name))
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _live(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            try:
                while not self.server.stopping.is_set():
                    self.wfile.write(b"data: " + json.dumps(self._frame()).encode() + b"\n\n")
                    self.wfile.flush()
                    time.sleep(1.0 / LIVE_HZ)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass

        def _from_elsewhere(self):
            """Whether to turn the request away because it was not made by this computer's own page or tools.

            Any web page can make the browser send requests here, and some requests here change what an engine
            runs on. Two things give such a request away: the name it calls this computer by (a page that had its
            own name pointed at 127.0.0.1 uses that name), and, when the browser says so, where the page that sent
            it came from. Tools on this computer (the agent tools, curl) name 127.0.0.1 and send no origin. fttune's
            page as served from the web (SITES) names 127.0.0.1 too, and is answered as this computer's own page.
            Started with --share, which only a simulated ECU can be, anyone who reaches the port is answered.
            """
            if anyone and session.source == "demo":     # --share: a simulated ECU shown to friends, through a tunnel
                return False
            here = {"%s:%d" % (name, self.server.server_address[1]) for name in ("127.0.0.1", "localhost", "[::1]")}
            origin = self.headers.get("Origin")
            if (self.headers.get("Host") or "").strip().lower() in here and \
                    (origin is None or origin.strip().lower() in {"http://" + name for name in here}.union(SITES)):
                return False
            self._json({"error": "this request did not come from fttune's own page on this computer"}, 403)
            return True

        def do_OPTIONS(self):
            """What the browser asks before the page from fttune's site sends JSON or its language here."""
            if self._from_elsewhere():
                return
            self.send_response(204)
            self.send_header("Access-Control-Allow-Methods", "GET, POST")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Language")
            if self.headers.get("Access-Control-Request-Private-Network"):     # a site reaching this computer (Chrome)
                self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Access-Control-Max-Age", "600")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self):
            if self._from_elsewhere():
                return
            i18n.use(self.headers.get("X-Language"))      # the page says its language; anything else is answered in English
            url = urlparse(self.path)
            query = parse_qs(url.query)
            if url.path == "/api/state":
                # with this fttune's version, and what is known of a newer one (updates.py)
                return self._json(dict(session.state(), version=__version__,
                                       update=said(updates.state()) if updates is not None else None))
            if url.path == "/api/report":                   # what a report to fttuner's developer would say (report.py)
                return self._json(report.build(session))
            if url.path == "/api/autotune":
                return self._json(session.autotune_state(brief=query.get("brief", [""])[0] in ("1", "true")))
            if url.path == "/api/table":
                try:
                    parameter = int(query.get("parameter", [""])[0])
                except ValueError:
                    return self._json({"error": tr("which table?")}, 400)
                try:
                    table = session.table(parameter, fresh=query.get("fresh", ["0"])[0] == "1")
                except IOError as exc:
                    return self._json({"error": said(exc)}, 502)
                return self._json(table) if table is not None else self._json({"error": tr("no such table")}, 404)
            if url.path == "/api/channels":
                compat = session.compat
                known = catalog.channels(compat) if compat is not None else {}
                return self._json([c.describe() for c in sorted(known.values(), key=lambda c: (c.group, c.order, c.id))])
            if url.path == "/api/frame":
                return self._json(self._frame())
            if url.path == "/api/live/table":
                try:
                    wanted = [int(number) for number in query.get("channels", [""])[0].split(",") if number.strip()]
                    return self._json(session.live_on_table(int(query.get("parameter", ["0"])[0]), wanted,
                                                            float(query.get("seconds", ["30"])[0]), _bounds(query)))
                except KeyError:
                    return self._json({"error": tr("no such table")}, 404)
                except ValueError as exc:
                    return self._json({"error": said(exc)}, 422)
            if url.path == "/api/unit/slots":
                try:
                    return self._json({"slots": session.unit_slots()})
                except ValueError as exc:
                    return self._json({"error": said(exc)}, 422)
            if url.path == "/api/unit/sending":
                return self._json({"sending": session.state()["sending"]})
            if url.path == "/api/unit/logs":                # the logs in the ECU's own memory: its list is read for it
                try:
                    return self._json(session.ecu_logs())
                except ValueError as exc:
                    return self._json({"error": said(exc)}, 422)
            if url.path == "/api/unit/logs/fetching":
                return self._json({"fetching": session.logbook.state()})
            if url.path == "/api/edit/check":
                try:
                    return self._json(session.edit_check())
                except ValueError as exc:
                    return self._json({"error": said(exc)}, 409)
            if url.path == "/api/edit/save":            # the tune on show, with its changes, as a tune file
                try:
                    name, data = session.edit_save()
                except ValueError as exc:
                    return self._json({"error": said(exc)}, 409)
                return self._download(name, data)
            if url.path == "/api/differences":          # what sets the tune on show apart from the ECU's own
                try:
                    return self._json(session.differences())
                except ValueError as exc:
                    return self._json({"error": said(exc)}, 409)
            if url.path == "/api/search":
                try:
                    limit = max(1, min(200, int(query.get("limit", [str(finding.LIMIT)])[0])))
                except ValueError:
                    limit = finding.LIMIT
                here = tuple(kind for kind in query.get("here", [""])[0].split(",") if kind in finding.KINDS)
                return self._json(session.search(query.get("q", [""])[0], limit, logs=[entry["file"] for entry in shelf.list()],
                                                 here=here))
            if url.path == "/api/notes":
                return self._json(session.notes())
            if url.path == "/api/scope":
                if query.get("coming"):                     # a capture that is being taken: what came of it so far
                    return self._json(session.scope_coming() or {"capturing": False})
                if session._scope is None:                  # nothing taken yet: said plainly, it is no failure
                    return self._json({"none": True})
                try:
                    length = query.get("length", [""])[0]
                    return self._json(session.scope_seen(float(query.get("start", ["0"])[0]), float(length) if length else None,
                                                         int(query.get("points", ["1200"])[0])))
                except ValueError as exc:
                    return self._json({"error": said(exc)}, 422)
            if url.path == "/api/io":                   # the ECU's inputs and outputs, and what is being tested
                return self._json(said(session.bench.state()))
            if url.path == "/api/settings":
                try:
                    return self._json(session.find_settings(query.get("search", [""])[0],
                                                            fresh=query.get("fresh", [""])[0] in ("1", "true")))
                except ValueError as exc:
                    return self._json({"error": said(exc)}, 422)
            if url.path == "/api/feature":
                page = session.feature(query.get("item", [""])[0])
                return self._json(page) if page is not None else self._json({"error": tr("no such feature")}, 404)
            if url.path == "/api/page":
                page = session.page(query.get("entry", [""])[0])
                return self._json(page) if page is not None else self._json({"error": tr("no such page")}, 404)
            if url.path == "/api/prefs":
                return self._json(dict(session.prefs.values))
            if url.path == "/api/logs":
                return self._json({"folder": shelf.folder, "ecu_folder": shelf.ecu_folder, "logs": shelf.list()})
            if url.path == "/api/log/file":                 # a log file as it is, to be saved where a person chooses
                name = query.get("file", [""])[0]
                try:
                    data = shelf.data(name)
                except KeyError:
                    return self._json({"error": tr("no such log")}, 404)
                # saved as the log is called (a log read out of an ECU without the mark its file name carries)
                safe = "".join(ch for ch in os.path.basename(shelf.title(name).replace("\\", "/"))
                               if ch.isprintable() and ch not in '"/\\:*?<>|')
                return self._download("%s.ftml" % safe if safe else "log.ftml", data)
            if url.path in ("/api/log", "/api/log/series", "/api/log/table", "/api/log/tables", "/api/log/place",
                            "/api/log/suggest"):
                return self._log(url.path, query)
            if url.path == "/api/live":
                return self._live()
            if url.path.startswith("/api/"):
                return self._json({"error": tr("not found")}, 404)
            return self._file(url.path)

        def do_POST(self):
            if self._from_elsewhere():
                return
            i18n.use(self.headers.get("X-Language"))
            url = urlparse(self.path)
            length = int(self.headers.get("Content-Length") or 0)
            if url.path == "/api/update":                 # put the latest release in place of this fttune, which stops
                self.rfile.read(length)
                if updates is None:
                    return self._json({"error": tr("This fttune was started without looking for updates.")}, 409)
                try:
                    return self._json({"update": said(updates.install(busy=session.busy))})
                except ValueError as exc:
                    return self._json({"error": said(exc)}, 409)
            if url.path == "/api/tune/close":
                session.close_tune()
                return self._json({"viewing": session.state()["viewing"]})
            if url.path == "/api/tune/open":
                if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/octet-stream":
                    return self._json({"error": tr("send the file's bytes as application/octet-stream")}, 415)
                if length > LARGEST_LOG:
                    return self._json({"error": tr("that file is too large to be a tune")}, 413)
                try:
                    session.open_tune(parse_qs(url.query).get("name", [""])[0], self.rfile.read(length))
                except ValueError as exc:
                    return self._json({"error": said(exc)}, 422)
                state = session.state()
                return self._json({"viewing": state["viewing"], "map": state["map"]}, 201)
            if url.path == "/api/logs/add":
                # only as plain bytes: a form on some other web page cannot send that without the browser asking us first
                if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/octet-stream":
                    return self._json({"error": tr("send the file's bytes as application/octet-stream")}, 415)
                if length > LARGEST_LOG:
                    return self._json({"error": tr("that file is too large to be a log")}, 413)
                try:
                    entry = shelf.add(parse_qs(url.query).get("name", [""])[0], self.rfile.read(length))
                except ValueError as exc:
                    return self._json({"error": said(exc)}, 422)
                return self._json(entry, 201)
            if url.path.startswith("/api/autotune/") or url.path in ("/api/logs/rename", "/api/log/formula", "/api/log/computed",
                                                                     "/api/log/power", "/api/log/tune"):
                # only as JSON, as the changes below: a form on another web page cannot send that unasked
                if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                    return self._json({"error": tr("send JSON")}, 415)
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                return self._json({"error": tr("not JSON")}, 400)
            if url.path == "/api/logs/rename":            # a log called something else: its file is renamed
                asked = body if isinstance(body, dict) else {}
                old = str(asked.get("file", ""))
                try:
                    entry = shelf.rename(old, str(asked.get("name", "")))
                except KeyError:
                    return self._json({"error": tr("no such log")}, 404)
                except ValueError as exc:
                    return self._json({"error": said(exc)}, 422)
                session.logbook.renamed(old, entry["file"])
                return self._json(entry)
            if url.path == "/api/log/tune":               # a log's own tune becomes the tune on show, to work on
                asked = body if isinstance(body, dict) else {}
                try:
                    name = str(asked.get("file", ""))
                    log = shelf.open(name)
                    if log.tune is None:
                        raise ValueError(tr("this log does not carry a readable tune"))
                    session.open_tune("%s.ftm" % shelf.title(name), edit.saved(log.tune))
                except KeyError:
                    return self._json({"error": tr("no such log")}, 404)
                except ValueError as exc:
                    return self._json({"error": said(exc)}, 422)
                state = session.state()
                return self._json({"viewing": state["viewing"], "map": state["map"]}, 201)
            if url.path in ("/api/log/formula", "/api/log/computed", "/api/log/power"):
                asked = body if isinstance(body, dict) else {}
                try:
                    if url.path == "/api/log/power":        # the estimate's settings: what is wrong is said, not left out
                        settings = computed.clean_power(asked.get("changes"), session.prefs.get("power_estimate"), strict=True)
                        return self._json(session.set_prefs({"power_estimate": settings})["power_estimate"])
                    if url.path == "/api/log/computed":     # a person's channel added, changed or dropped
                        kept = computed.change_custom(session.prefs.get("computed_channels"), asked.get("channel"), asked.get("drop"))
                        return self._json(session.set_prefs({"computed_channels": kept})["computed_channels"])
                    log = shelf.open(str(asked.get("file", "")))       # what a formula gives over a log
                    computed.attach(log, session.prefs.get("computed_channels"), session.prefs.get("power_estimate"))
                    before = asked.get("id")
                    return self._json(computed.check(log, str(asked.get("formula", "")), int(before) if before is not None else None))
                except KeyError:
                    return self._json({"error": tr("no such log")}, 404)
                except (ValueError, TypeError) as exc:
                    return self._json({"error": said(exc)}, 422)
            if url.path.startswith("/api/autotune/"):
                action = url.path[len("/api/autotune/"):]
                try:
                    if not isinstance(body, dict):
                        raise ValueError(tr("Autotune's settings are given as names with their values."))
                    if action == "start":
                        return self._json(session.autotune_start(body.get("settings")))
                    if action == "stop":
                        return self._json(session.autotune_stop())
                    if action == "reset":
                        return self._json(session.autotune_reset())
                    if action == "settings":
                        return self._json(session.autotune_settings(body))
                    if action == "apply":
                        return self._json(session.autotune_apply())
                    if action == "put_back":
                        return self._json(session.autotune_put_back())
                except (ValueError, IndexError) as exc:
                    return self._json({"error": said(exc)}, 422)
                return self._json({"error": tr("not found")}, 404)
            if url.path in ("/api/prefs", "/api/scope"):
                if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                    return self._json({"error": tr("send JSON")}, 415)
                try:
                    if url.path == "/api/prefs":            # what a person chose once: kept over restarts
                        return self._json(session.set_prefs(body))
                    return self._json(session.scope(float(body.get("seconds", 1.0)), int(body.get("rate", 50000))))
                except (ValueError, TypeError) as exc:
                    return self._json({"error": said(exc)}, 422)
            if url.path in ("/api/io/arm", "/api/io/test", "/api/io/stop", "/api/demo/engine"):
                # an output of the ECU switched on to try its wiring, for as long as these keep coming. Only as JSON,
                # as every request that has the ECU do something.
                if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                    return self._json({"error": tr("send JSON")}, 415)
                asked = body if isinstance(body, dict) else {}
                try:
                    if url.path == "/api/io/arm":
                        return self._json(session.bench.arm(bool(asked.get("on"))))
                    if url.path == "/api/io/test":
                        return self._json(session.bench.beat(int(asked.get("output"))))
                    if url.path == "/api/io/stop":
                        return self._json(session.bench.stop())
                    session.demo_engine(bool(asked.get("running")))
                    return self._json({})
                except (ValueError, TypeError) as exc:
                    return self._json({"error": said(exc) if isinstance(exc, ValueError) else tr("say which output")}, 422)
            if url.path in ("/api/differences/write", "/api/copy/drop", "/api/demo/cable"):
                # only as JSON, as every request that changes something
                if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                    return self._json({"error": tr("send JSON")}, 415)
                asked = body if isinstance(body, dict) else {}
                try:
                    if url.path == "/api/differences/write":
                        items = asked.get("items")
                        answer = session.write_differences(items if isinstance(items, list) else [])
                    elif url.path == "/api/copy/drop":
                        session.drop_copy()
                        answer = {}
                    else:
                        session.demo_cable(bool(asked.get("plugged")), bool(asked.get("cycled")))
                        answer = {}
                except ValueError as exc:
                    return self._json({"error": said(exc)}, 422)
                state = session.state()
                return self._json(dict(answer, copy=state["copy"], edit=state["edit"], demo=state["demo"]))
            if url.path in ("/api/unit/send", "/api/unit/rehearse", "/api/unit/activate"):
                # only as JSON, for the same reason as the changes below
                if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                    return self._json({"error": tr("send JSON")}, 415)
                try:
                    if url.path == "/api/unit/send":
                        return self._json({"sending": session.send_tune(body["slot"])}, 202)
                    if url.path == "/api/unit/rehearse":
                        return self._json({"sending": session.rehearse_send(body["slot"])}, 202)
                    return self._json({"in_use": session.activate_slot(body["slot"])})
                except (ValueError, KeyError, TypeError) as exc:
                    return self._json({"error": said(exc) if isinstance(exc, ValueError) else tr("say which slot")}, 422)
            if url.path in ("/api/unit/logs/fetch", "/api/unit/logs/stop"):
                # reading logs out of the ECU only reads; only as JSON all the same, as everything that asks the ECU
                if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                    return self._json({"error": tr("send JSON")}, 415)
                if url.path.endswith("/stop"):
                    return self._json({"fetching": session.stop_ecu_logs()})
                try:
                    logs = body.get("logs")
                    return self._json({"fetching": session.fetch_ecu_logs(logs if isinstance(logs, list) else None,
                                                                          who=str(body.get("who") or "page"))}, 202)
                except ValueError as exc:
                    return self._json({"error": said(exc)}, 422)
            if url.path.startswith("/api/agent/"):
                # what an agent may change of the unit's tune, and the switch for it. Only as JSON, as below.
                if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                    return self._json({"error": tr("send JSON")}, 415)
                try:
                    limits = {name: body[name] for name in ("level", "step", "total", "degrees", "degrees_total") if name in body}
                    if url.path == "/api/agent/allow":
                        if "tables" in body:
                            limits["tables"] = body["tables"]
                        return self._json({"agent": session.agent_allow(bool(body.get("on")), **limits)})
                    if url.path == "/api/agent/limits":
                        return self._json({"agent": session.agent_limits(**limits)})
                    if url.path == "/api/agent/apply":
                        answer = session.agent_apply(body["parameter"], body.get("cells"), body["operation"], body.get("value"),
                                                     body.get("along"), rows=body.get("rows"), columns=body.get("columns"))
                    elif url.path == "/api/agent/setting":
                        answer = session.agent_setting(str(body["path"]), body["value"])
                    elif url.path == "/api/agent/note":
                        answer = session.add_note(body["text"])
                    elif url.path == "/api/agent/scope":
                        answer = session.agent_scope(body.get("seconds", 1.0), body.get("rate", 50000))
                    elif url.path == "/api/agent/undo":
                        answer = {"undone": session.agent_undo()}
                    elif url.path == "/api/agent/revert":
                        answer = {"put_back": session.agent_revert()}
                    elif url.path.startswith("/api/agent/autotune/"):
                        answer = session.agent_autotune(url.path[len("/api/agent/autotune/"):], body)
                    else:
                        return self._json({"error": tr("not found")}, 404)
                except (ValueError, IndexError) as exc:
                    return self._json({"error": said(exc)}, 422)
                except (KeyError, TypeError) as exc:
                    return self._json({"error": tr("the tune has no such thing: %s") % exc}, 422)
                return self._json(dict(answer, not_kept=len(session.state()["edit"]["changes"])))
            if url.path.startswith("/api/edit/"):
                # only as JSON: a form on some other web page cannot send that without the browser asking us first
                if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                    return self._json({"error": tr("send JSON")}, 415)
                kept, more = None, {}
                try:
                    if url.path == "/api/edit/setting":
                        session.edit_setting(str(body["path"]), body["value"])
                    elif url.path == "/api/edit/cell":
                        kept = session.edit_cell(body["parameter"], body["row"], body["column"], float(body["value"]))
                    elif url.path == "/api/edit/apply":
                        more["done"] = session.edit_apply(body["parameter"], body["cells"], body["operation"],
                                                          body.get("value"), body.get("along"))
                    elif url.path == "/api/edit/undo":
                        more["undone"] = session.edit_undo()
                    elif url.path == "/api/edit/revert":
                        session.edit_revert()
                    elif url.path == "/api/edit/keep":
                        more["kept_on_unit"] = session.edit_keep()
                    else:
                        return self._json({"error": tr("not found")}, 404)
                except (ValueError, IndexError) as exc:
                    return self._json({"error": said(exc)}, 422)
                except (KeyError, TypeError) as exc:
                    return self._json({"error": tr("the tune has no such thing: %s") % exc}, 422)
                state = session.state()["edit"]
                answer = dict(more, changes=state["changes"], edit=state)
                if kept is not None:
                    answer["kept"] = kept
                return self._json(answer)
            if url.path == "/api/watch":
                try:
                    session.watch(body.get("ids", []))
                except (TypeError, ValueError):
                    return self._json({"error": tr("ids must be channel numbers")}, 400)
                return self._json({"watching": [c["id"] for c in session.state()["watching"]]})
            return self._json({"error": tr("not found")}, 404)

    return Handler


def serve(session, port=8765, host="127.0.0.1", shelf=None, anyone=False, updates=None):
    """Start serving in a background thread; returns the server (``shutdown()`` stops it).

    ``shelf`` is the folder of log files to offer (a logfile.Shelf); without one, only the logs read out of an ECU.
    The session puts the logs it reads out of a simulated ECU on it. ``anyone``: requests are answered whatever
    name they call this computer by and wherever the page that sent them came from, while the ECU is a simulated one.
    ``updates`` (updates.Updates): what is known of fttune's latest release, and putting it in place; without it, the
    page is told of none.
    """
    shelf = shelf or Shelf(None)
    shelf.ecu_folder = shelf.ecu_folder or session.shelf.ecu_folder      # the logs read out of a real ECU are listed too
    session.shelf = shelf
    class Server(ThreadingHTTPServer):
        def handle_error(self, request, client_address):
            """A request that fttune's own code failed on: written down for a report, then said as ever (stderr)."""
            failed = sys.exc_info()[1]
            if not isinstance(failed, (ConnectionError, TimeoutError)):     # (a page that went away meanwhile)
                session.failures.note("program", traceback.format_exc(limit=-4).strip())
            super().handle_error(request, client_address)

    server = Server((host, port), _handler(session, shelf, anyone, updates))
    server.daemon_threads = True
    server.stopping = threading.Event()
    stop = server.shutdown

    def shutdown():
        server.stopping.set()
        if updates is not None:
            updates.stop()
        stop()
        server.server_close()

    server.shutdown = shutdown
    threading.Thread(target=server.serve_forever, name="fttune-http", daemon=True).start()
    return server
