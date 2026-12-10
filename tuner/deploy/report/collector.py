"""Where the reports sent from fttune's page are kept (tuner/fttune/report.py, tuner/fttune/web/send-report.js).

Its own small service beside the page (tuner/deploy), at https://tuner.thums.com.br/report. Python's own library
only. It answers whether or not the proxy in front of it strips /report from the path. The proxy sends it every
path that begins with /report, /report.js too: no file of the page may be called so (web/send-report.js).

  POST /report         a report: JSON, at most LARGEST bytes; at most PER_HOUR from one address in an hour (the
                       address is held in memory for that, never written); at most KEPT kept, then it refuses more.
                       Answers {"id"}: what the person who sent it can name it by.
  GET  /report/        the reports, the latest first, and what each says in brief      } HTTP basic auth: any user,
  GET  /report/<id>    one report, as it was sent                                       } $REPORT_PASSWORD
  GET  /report/health  "ok"

Each report is a file <id>.json in $REPORTS (default /data): {"id", "received", "origin", "report"}; index.jsonl
there holds what the list says of each. To remove a report, delete its file.
"""
import base64
import collections
import hmac
import html
import json
import os
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

LARGEST = 512 * 1024
PER_HOUR = 10
KEPT = 1000
PREFIX = "/report"
# the pages that may send one: the page from the web, and the page an fttune serves itself on this computer
ORIGINS = re.compile(r"^(https://tuner\.thums\.com\.br|http://(127\.0\.0\.1|localhost|\[::1\])(:\d{1,5})?)$")
NAMED = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")


def _brief(report):
    """What the list says of a report: when, why, which system and fttune, which ECU, what went wrong, the note."""
    report = report if isinstance(report, dict) else {}
    fttune = report.get("fttune") if isinstance(report.get("fttune"), dict) else {}
    page = report.get("page") if isinstance(report.get("page"), dict) else {}
    pick = lambda where, *path: _pick(where, path)
    said = pick(fttune, "ecu", "said") or {}
    ecu = ""
    if isinstance(said, dict) and said:
        ecu = "%s %s, firmware %s, map format %s" % (said.get("name") or "product", said.get("product"),
                                                     said.get("firmware"), said.get("map_format"))
    failures = pick(fttune, "failures") or []
    devices = pick(fttune, "usb", "devices") or []
    fueltech = [d.get("id") for d in devices if isinstance(d, dict) and d.get("name")]
    return {"why": str(report.get("why") or ""), "note": str(report.get("note") or "")[:300],
            "system": str(pick(fttune, "system", "platform") or pick(page, "browser") or ""),
            "fttune": str(pick(fttune, "fttune", "version") or pick(fttune, "version") or ("not reached" if not fttune else "")),
            "ecu": ecu, "fueltech_usb": ", ".join(str(one) for one in fueltech),
            "problem": str(pick(fttune, "ecu", "problem") or ""),
            "failure": str(failures[0].get("text", ""))[:300] if failures and isinstance(failures[0], dict) else ""}


def _pick(where, path):
    for step in path:
        if not isinstance(where, dict):
            return None
        where = where.get(step)
    return where


class Reports:
    """The folder of reports, and how many each address sent lately."""

    def __init__(self, folder):
        self.folder = folder
        self._lock = threading.Lock()
        self._sent = collections.defaultdict(collections.deque)     # address -> when it sent, within the hour

    def allowed(self, address, now=None):
        now = time.time() if now is None else now
        with self._lock:
            times = self._sent[address]
            while times and times[0] < now - 3600:
                times.popleft()
            if len(times) >= PER_HOUR:
                return False
            times.append(now)
            for gone in [key for key, kept in self._sent.items() if not kept]:
                del self._sent[gone]
            return True

    def count(self):
        return len([name for name in os.listdir(self.folder) if name.endswith(".json")])

    def keep(self, report, origin):
        """Write a report down; its id."""
        now = time.time()
        name = "%s-%s" % (time.strftime("%Y%m%d-%H%M%S", time.gmtime(now)), secrets.token_hex(3))
        kept = {"id": name, "received": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)), "origin": origin,
                "report": report}
        path = os.path.join(self.folder, name + ".json")
        with open(path + ".part", "w", encoding="utf-8") as fh:
            json.dump(kept, fh, ensure_ascii=False, indent=1)
        os.replace(path + ".part", path)
        with self._lock, open(os.path.join(self.folder, "index.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(dict(_brief(report), id=name, received=kept["received"]), ensure_ascii=False) + "\n")
        return name

    def listed(self):
        """What the list says of each report still there, the latest first."""
        try:
            with open(os.path.join(self.folder, "index.jsonl"), encoding="utf-8") as fh:
                lines = fh.read().splitlines()
        except OSError:
            return []
        there = {name[:-5] for name in os.listdir(self.folder) if name.endswith(".json")}
        found = []
        for line in reversed(lines):
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if entry.get("id") in there:
                found.append(entry)
        return found

    def read(self, name):
        if not NAMED.match(name):
            return None
        try:
            with open(os.path.join(self.folder, name + ".json"), "rb") as fh:
                return fh.read()
        except OSError:
            return None


def _page(entries):
    rows = []
    for entry in entries:
        cell = lambda key: html.escape(str(entry.get(key, "")))
        rows.append("<tr><td><a href=\"%s/%s\">%s</a></td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td>"
                    "<td>%s</td><td>%s</td></tr>" % (PREFIX, cell("id"), cell("received"), cell("why"), cell("system"),
                                                     cell("fttune"), cell("ecu") or cell("fueltech_usb"),
                                                     cell("problem"), cell("failure"), cell("note")))
    return ("<!doctype html><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width\">"
            "<title>fttune reports</title><style>body{font:13px system-ui,sans-serif;margin:16px}"
            "table{border-collapse:collapse}td,th{padding:4px 8px;border-bottom:1px solid #ddd;text-align:left;"
            "vertical-align:top;max-width:28em}@media(prefers-color-scheme:dark){body{background:#111;color:#ddd}"
            "a{color:#8bf}td,th{border-color:#333}}</style><h1>fttune reports (%d)</h1><table><tr><th>Received</th>"
            "<th>Why</th><th>System</th><th>fttune</th><th>ECU / FuelTech USB</th><th>Problem</th><th>Latest failure"
            "</th><th>Note</th></tr>%s</table>" % (len(entries), "".join(rows)))


def handler(reports, password):
    class Handler(BaseHTTPRequestHandler):
        server_version = "reports"
        sys_version = ""

        def log_message(self, form, *args):
            pass                                    # (addresses are not written down)

        def _path(self):
            path = urlparse(self.path).path
            if path == PREFIX or path.startswith(PREFIX + "/"):
                path = path[len(PREFIX):]
            return path or "/"

        def _origin(self):
            origin = (self.headers.get("Origin") or "").strip()
            return origin if ORIGINS.match(origin) else None

        def _send(self, status, body, kind="application/json", extra=()):
            if isinstance(body, (dict, list)):
                body = json.dumps(body).encode()
            elif isinstance(body, str):
                body = body.encode()
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            origin = self._origin()
            if origin:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
            for name, value in extra:
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def _address(self):
            forwarded = (self.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
            return forwarded or self.client_address[0]

        def do_OPTIONS(self):
            if self._path() != "/" or not self._origin():
                return self._send(403, {"error": "not from fttune's page"})
            self._send(204, b"", extra=(("Access-Control-Allow-Methods", "POST"),
                                        ("Access-Control-Allow-Headers", "Content-Type"),
                                        ("Access-Control-Max-Age", "600")))

        def do_POST(self):
            if self._path() != "/":
                return self._send(404, {"error": "not found"})
            if self.headers.get("Origin") and not self._origin():
                return self._send(403, {"error": "not from fttune's page"})
            try:
                length = int(self.headers.get("Content-Length") or "")
            except ValueError:
                return self._send(411, {"error": "length required"})
            if length > LARGEST:
                if length <= 8 * LARGEST:
                    self.rfile.read(length)             # (taken in, so that the sender hears why rather than a reset)
                self.close_connection = True
                return self._send(413, {"error": "a report is at most %d KB" % (LARGEST // 1024)})
            if not reports.allowed(self._address()):
                self.rfile.read(length)
                return self._send(429, {"error": "too many reports from here: try again in an hour"})
            try:
                report = json.loads(self.rfile.read(length).decode("utf-8"))
            except ValueError:
                return self._send(400, {"error": "not JSON"})
            if not isinstance(report, dict) or not isinstance(report.get("report"), int):
                return self._send(400, {"error": "not a report"})
            if reports.count() >= KEPT:
                return self._send(507, {"error": "no room for more reports"})
            return self._send(201, {"id": reports.keep(report, self._origin())})

        def _allowed(self):
            if not password:
                self._send(403, {"error": "reading reports is off: set REPORT_PASSWORD"})
                return False
            given = self.headers.get("Authorization") or ""
            if given.startswith("Basic "):
                try:
                    told = base64.b64decode(given[6:]).decode("utf-8").partition(":")[2]
                except ValueError:
                    told = ""
                if hmac.compare_digest(told.encode(), password.encode()):
                    return True
            self._send(401, {"error": "who are you?"}, extra=(("WWW-Authenticate", 'Basic realm="fttune reports"'),))
            return False

        def do_GET(self):
            path = self._path()
            if path == "/health":
                return self._send(200, "ok", "text/plain")
            if not self._allowed():
                return
            if path == "/":
                return self._send(200, _page(reports.listed()), "text/html; charset=utf-8",
                                  extra=(("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'"),))
            found = reports.read(path.strip("/"))
            if found is None:
                return self._send(404, {"error": "no such report"})
            return self._send(200, found, "application/json; charset=utf-8")

    return Handler


def serve(port, folder, password):
    os.makedirs(folder, exist_ok=True)
    server = ThreadingHTTPServer(("", port), handler(Reports(folder), password))
    server.daemon_threads = True
    return server


if __name__ == "__main__":
    serve(int(os.environ.get("PORT", "8000")), os.environ.get("REPORTS", "/data"),
          os.environ.get("REPORT_PASSWORD", "")).serve_forever()
