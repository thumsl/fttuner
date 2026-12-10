"""The service that keeps the reports sent from fttune's page (deploy/report/collector.py): what it takes, what it
turns away, and that reading them needs its password."""
import base64
import importlib.util
import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location("collector", os.path.join(HERE, "deploy", "report", "collector.py"))
collector = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(collector)

PAGE = "https://tuner.thums.com.br"
A_REPORT = {"report": 1, "why": "waiting", "note": "<b>FT450</b> on firmware 5.72",
            "page": {"browser": "Chrome"},
            "fttune": {"fttune": {"version": "0.1.0"}, "system": {"platform": "Windows-11"},
                       "usb": {"devices": [{"id": "1c5e:1002", "name": "PowerFT ECU"}, {"id": "046d:c52b", "name": None}]},
                       "ecu": {"problem": "The ECU answered as product 451, which fttune does not know.", "said": None},
                       "failures": [{"text": "The ECU answered as product 451, which fttune does not know."}]}}


class CollectorTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.server = collector.serve(0, self.folder, "sesame")
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]

    def ask(self, method, path, body=None, headers=None, password=None):
        headers = dict(headers or {})
        if body is not None:
            body = body if isinstance(body, bytes) else json.dumps(body).encode()
            headers.setdefault("Content-Type", "application/json")
        if password is not None:
            headers["Authorization"] = "Basic " + base64.b64encode(b"me:" + password.encode()).decode()
        request = urllib.request.Request(self.base + path, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=5) as reply:
                return reply.status, dict(reply.headers), reply.read()
        except urllib.error.HTTPError as error:
            with error:
                return error.code, dict(error.headers), error.read()

    def send(self, report=A_REPORT, origin=PAGE, address="203.0.113.5"):
        return self.ask("POST", "/report", report, {"Origin": origin, "X-Forwarded-For": address})

    def test_a_report_from_the_page_is_kept_and_named(self):
        status, headers, body = self.send()
        self.assertEqual(status, 201)
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), PAGE)
        name = json.loads(body)["id"]
        with open(os.path.join(self.folder, name + ".json"), encoding="utf-8") as fh:
            kept = json.load(fh)
        self.assertEqual((kept["report"], kept["origin"]), (A_REPORT, PAGE))
        self.assertNotIn("203.0.113.5", json.dumps(kept))

    def test_the_page_an_fttune_serves_itself_may_send_one_too(self):
        status, headers, _ = self.ask("OPTIONS", "/report", headers={"Origin": "http://127.0.0.1:8765",
                                                                     "Access-Control-Request-Method": "POST"})
        self.assertEqual((status, headers.get("Access-Control-Allow-Origin")), (204, "http://127.0.0.1:8765"))
        self.assertEqual(self.send(origin="http://localhost:8792")[0], 201)

    def test_another_site_is_turned_away(self):
        self.assertEqual(self.send(origin="https://example.com")[0], 403)
        self.assertEqual(self.ask("OPTIONS", "/report", headers={"Origin": "https://example.com"})[0], 403)

    def test_what_is_not_a_report_is_turned_away(self):
        self.assertEqual(self.send(report={"note": "hello"})[0], 400)
        self.assertEqual(self.ask("POST", "/report", b"not json", {"Origin": PAGE})[0], 400)
        self.assertEqual(self.send(report=dict(A_REPORT, note="x" * (collector.LARGEST + 1)))[0], 413)
        self.assertEqual(os.listdir(self.folder), [])

    def test_one_address_sends_at_most_so_many_an_hour(self):
        for _ in range(collector.PER_HOUR):
            self.assertEqual(self.send(address="198.51.100.7")[0], 201)
        self.assertEqual(self.send(address="198.51.100.7")[0], 429)
        self.assertEqual(self.send(address="198.51.100.8")[0], 201)

    def test_reading_needs_the_password(self):
        name = json.loads(self.send()[2])["id"]
        self.assertEqual(self.ask("GET", "/report/")[0], 401)
        self.assertEqual(self.ask("GET", "/report/", password="wrong")[0], 401)
        self.assertEqual(self.ask("GET", "/report/" + name)[0], 401)
        self.assertEqual(self.ask("GET", "/report/health")[0], 200)

    def test_the_list_says_each_in_brief_and_escapes_what_was_sent(self):
        name = json.loads(self.send()[2])["id"]
        status, headers, body = self.ask("GET", "/report/", password="sesame")
        page = body.decode()
        self.assertEqual(status, 200)
        self.assertIn("default-src 'none'", headers.get("Content-Security-Policy"))
        self.assertIn('href="/report/%s"' % name, page)
        self.assertIn("&lt;b&gt;FT450&lt;/b&gt;", page)
        self.assertNotIn("<b>FT450</b>", page)
        self.assertIn("1c5e:1002", page)
        self.assertIn("product 451", page)

    def test_one_report_is_given_as_it_was_kept_and_only_by_its_name(self):
        name = json.loads(self.send()[2])["id"]
        status, headers, body = self.ask("GET", "/report/" + name, password="sesame")
        self.assertEqual((status, json.loads(body)["report"]), (200, A_REPORT))
        self.assertEqual(self.ask("GET", "/report/../../etc/passwd", password="sesame")[0], 404)
        self.assertEqual(self.ask("GET", "/report/index", password="sesame")[0], 404)

    def test_a_proxy_that_strips_the_path_is_answered_the_same(self):
        self.assertEqual(self.ask("POST", "/", A_REPORT, {"Origin": PAGE})[0], 201)
        self.assertEqual(self.ask("GET", "/", password="sesame")[0], 200)

    def test_without_a_password_the_reports_cannot_be_read(self):
        server = collector.serve(0, self.folder, "")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        request = urllib.request.Request("http://127.0.0.1:%d/report/" % server.server_address[1])
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request, timeout=5)
        with caught.exception:
            self.assertEqual(caught.exception.code, 403)


if __name__ == "__main__":
    unittest.main()
