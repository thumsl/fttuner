"""Knowing of a newer fttune, putting it in place, and where the installed app keeps its files."""
import hashlib
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

from fttune import __version__, places, updates
from fttune.server import serve
from fttune.session import Session

NEW = b"the new fttune"
SUMS = ("%s  fttuner-windows-x64-setup.exe\n%s *fttuner-linux.deb\n" % (
    hashlib.sha256(NEW).hexdigest(), "0" * 64)).encode()


def release(tag="v9.0.0", names=("fttuner-windows-x64-setup.exe", "fttuner-linux.deb", "SHA256SUMS"), **more):
    return dict({"tag_name": tag, "html_url": "https://github.com/thumsl/fttuner/releases/tag/%s" % tag,
                 "published_at": "2026-11-18T00:00:00Z",
                 "assets": [{"name": name, "browser_download_url": "https://example.invalid/" + name} for name in names]},
                **more)


class Fake:
    """What an Updates is given in place of GitHub, the download, and the handing over."""

    def __init__(self, answer=None, body=NEW, refuse=None):
        self.answer, self.body, self.refuse = answer if answer is not None else release(), body, refuse
        self.handed, self.quits = [], 0
        self.done = threading.Event()

    def fetch(self):
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def get(self, url, path=None, progress=None):
        if url.endswith("SHA256SUMS"):
            return SUMS
        with open(path, "wb") as fh:
            fh.write(self.body)
        progress(len(self.body), len(self.body))
        return path

    def start_new(self, kind, path, pid, idle):
        if self.refuse:
            raise ValueError(self.refuse)
        idle()
        with open(path, "rb") as fh:
            self.handed.append((kind, fh.read(), pid))

    def quit(self):
        self.quits += 1
        self.done.set()

    def updates(self, kind="windows", version="1.0.0"):
        made = updates.Updates(version=version, kind=kind, fetch=self.fetch, get=self.get,
                               make_ready=lambda kind, path, folder: path, start_new=self.start_new, quit=self.quit)
        made.listeners.append(lambda: self.done.set() if (made.installing or {}).get("stage") == "failed" else None)
        return made


class VersionTest(unittest.TestCase):
    def test_versions_compare_as_numbers(self):
        self.assertTrue(updates.newer("v0.10.0", "0.9.9"))
        self.assertTrue(updates.newer("1.0.0", "v0.99.0"))
        self.assertFalse(updates.newer("v0.1.0", "0.1.0"))
        self.assertFalse(updates.newer("v0.1.0", "0.2.0"))

    def test_a_pre_release_or_anything_else_is_no_version(self):
        for text in ("v1.0.0-rc1", "1.0", "latest", "", None, 3):
            self.assertIsNone(updates.parse_version(text))
        self.assertFalse(updates.newer("v2.0.0-rc1", "1.0.0"))

    def test_this_fttune_has_a_version(self):
        self.assertIsNotNone(updates.parse_version(__version__))

    def test_a_release_keeps_its_version_page_and_files(self):
        kept = updates.release_of(release("v1.2.3"))
        self.assertEqual(kept["version"], "1.2.3")
        self.assertEqual(kept["assets"]["SHA256SUMS"], "https://example.invalid/SHA256SUMS")
        for wrong in (release("v1.2.3", prerelease=True), release("v1.2.3", draft=True), release("nightly"), [], None):
            with self.assertRaises(ValueError):
                updates.release_of(wrong)

    def test_sums_are_read_in_both_of_their_forms(self):
        self.assertEqual(updates.sums_of(SUMS.decode() + "not a line\n"),
                         {"fttuner-windows-x64-setup.exe": hashlib.sha256(NEW).hexdigest(),
                          "fttuner-linux.deb": "0" * 64})


class CheckTest(unittest.TestCase):
    def test_a_newer_release_is_available_and_can_be_installed(self):
        state = Fake().updates().check()
        self.assertEqual((state["latest"], state["available"], state["can_install"], state["problem"]),
                         ("9.0.0", True, True, None))

    def test_the_same_version_is_not_available(self):
        self.assertFalse(Fake(release("v1.0.0")).updates().check()["available"])

    def test_without_a_file_for_this_computer_it_is_available_but_not_installable(self):
        state = Fake().updates(kind="macos").check()
        self.assertEqual((state["available"], state["can_install"]), (True, False))

    def test_run_from_the_repository_it_is_never_installed(self):
        self.assertFalse(Fake().updates(kind="source").check()["can_install"])

    def test_github_not_answering_is_said_and_keeps_what_was_known(self):
        fake = Fake()
        made = fake.updates()
        made.check()
        fake.answer = urllib.error.URLError("no network")
        state = made.check()
        self.assertEqual(state["latest"], "9.0.0")
        self.assertIn("no network", state["problem"])


class InstallTest(unittest.TestCase):
    def test_the_file_is_checked_handed_over_and_this_fttune_stops(self):
        fake = Fake()
        made = fake.updates()
        made.check()
        made.install()
        self.assertTrue(fake.done.wait(5))
        self.assertEqual(fake.handed, [("windows", NEW, os.getpid())])
        self.assertEqual((fake.quits, made.state()["installing"]["stage"]), (1, "starting"))

    def test_a_file_unlike_its_sum_is_not_handed_over(self):
        fake = Fake(body=b"something else")
        made = fake.updates()
        made.check()
        made.install()
        self.assertTrue(fake.done.wait(5))
        state = made.state()["installing"]
        self.assertEqual((fake.handed, fake.quits, state["stage"]), ([], 0, "failed"))
        self.assertIn("SHA-256", state["problem"])

    def test_a_failed_handing_over_keeps_this_fttune_running_and_may_be_tried_again(self):
        fake = Fake(refuse="no password given")
        made = fake.updates()
        made.check()
        made.install()
        self.assertTrue(fake.done.wait(5))
        self.assertEqual((fake.quits, made.state()["installing"]["problem"]), (0, "no password given"))
        fake.done.clear()
        fake.refuse = None
        made.install()
        self.assertTrue(fake.done.wait(5))
        self.assertEqual(fake.quits, 1)

    def refused(self, made, busy=None):
        with self.assertRaises(ValueError) as caught:
            made.install(busy=busy)
        return str(caught.exception)

    def test_refused_when_up_to_date_unasked_from_source_without_a_file_or_busy(self):
        self.assertIn("up to date", self.refused(Fake().updates()))                     # GitHub not asked yet
        made = Fake(release("v1.0.0")).updates()
        made.check()
        self.assertIn("up to date", self.refused(made))
        made = Fake().updates(kind="source")
        made.check()
        self.assertIn("git pull", self.refused(made))
        made = Fake().updates(kind="macos")
        made.check()
        self.assertIn("no file for this computer", self.refused(made))
        made = Fake().updates()
        made.check()
        self.assertEqual(self.refused(made, busy=lambda: "Autotune is running: stop it first."),
                         "Autotune is running: stop it first.")
        self.assertIsNone(made.state()["installing"])


class WaitingTest(unittest.TestCase):
    def test_what_began_during_the_download_is_waited_for_before_handing_over(self):
        fake, going = Fake(), ["A tune is being sent to the ECU: wait until that is over."]
        made = fake.updates()
        made.check()
        made.install(busy=lambda: going[0] if len(going) > 1 else None)
        going.append(True)                      # a sending begins once the update is under way
        deadline = time.monotonic() + 5
        while (made.state()["installing"] or {}).get("waiting") is None and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual((made.state()["installing"]["waiting"], fake.handed), (going[0], []))
        going.pop()                             # it is over
        self.assertTrue(fake.done.wait(5))
        self.assertEqual((len(fake.handed), made.state()["installing"]["waiting"]), (1, None))

    def test_a_reply_cut_short_fails_the_update_instead_of_leaving_it_downloading(self):
        import http.client
        fake = Fake()
        made = fake.updates()
        made.check()

        def cut(url, path=None, progress=None):
            raise http.client.IncompleteRead(b"")
        made._get = cut
        made.install()
        self.assertTrue(fake.done.wait(5))
        self.assertEqual(made.state()["installing"]["stage"], "failed")

    def test_without_a_way_to_stop_itself_an_installed_fttune_is_not_updated(self):
        made = updates.Updates(version="1.0.0", kind="deb", fetch=lambda: release())
        made.check()
        with self.assertRaises(ValueError):
            made.install()


class BundleTest(unittest.TestCase):
    def test_only_an_app_bundle_is_ever_named_for_replacing(self):
        root = tempfile.mkdtemp()
        app = os.path.join(root, "fttuner.app")
        os.makedirs(os.path.join(app, "Contents", "MacOS"))
        program = os.path.join(app, "Contents", "MacOS", "fttuner")
        for path in (program, os.path.join(app, "Contents", "Info.plist")):
            open(path, "w").close()
        self.assertEqual(updates.app_bundle(program), os.path.realpath(app))
        os.makedirs(os.path.join(root, "bin"))
        for elsewhere in (os.path.join(root, "bin", "fttuner"), "/usr/bin/python3"):
            with self.assertRaises(ValueError):
                updates.app_bundle(elsewhere)


class PlacesTest(unittest.TestCase):
    def test_how_it_was_installed_is_what_the_build_wrote(self):
        here = tempfile.mkdtemp()
        self.assertEqual(places.how_installed(here), "source")
        for written, kind in (("deb\n", "deb"), ("windows", "windows"), ("something else", "source")):
            with open(os.path.join(here, "installed_by"), "w") as fh:
                fh.write(written)
            self.assertEqual(places.how_installed(here), kind)
        self.assertEqual(places.how_installed(), "source")          # this repository's code

    def test_the_users_own_folder(self):
        self.assertEqual(places.user_folder("win32", {"LOCALAPPDATA": r"C:\Users\a\AppData\Local"}, "/h"),
                         os.path.join(r"C:\Users\a\AppData\Local", "fttuner"))
        self.assertEqual(places.user_folder("darwin", {}, "/Users/a"),
                         os.path.join("/Users/a", "Library", "Application Support", "fttuner"))
        self.assertEqual(places.user_folder("linux", {}, "/home/a"), os.path.join("/home/a", ".local", "share", "fttuner"))
        self.assertEqual(places.user_folder("linux", {"XDG_DATA_HOME": "/x"}, "/home/a"), os.path.join("/x", "fttuner"))


class ServedTest(unittest.TestCase):
    def setUp(self):
        self.fake = Fake()
        self.updates = self.fake.updates(kind="source")
        self.updates.check()
        self.session = Session(prefs=None, journal=tempfile.mkdtemp(), backups=tempfile.mkdtemp())
        self.server = serve(self.session, port=0, updates=self.updates)
        self.addCleanup(self.session.close)
        self.addCleanup(self.server.shutdown)
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]

    def ask(self, path, body=None):
        request = urllib.request.Request(self.url + path, data=body, method="POST" if body is not None else "GET")
        try:
            with urllib.request.urlopen(request, timeout=5) as reply:
                return reply.status, json.loads(reply.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def test_the_state_says_this_version_and_the_latest(self):
        status, state = self.ask("/api/state")
        self.assertEqual((status, state["version"], state["update"]["latest"], state["update"]["available"]),
                         (200, __version__, "9.0.0", True))

    def test_updating_from_the_repository_is_refused_with_the_reason(self):
        status, answer = self.ask("/api/update", b"")
        self.assertEqual(status, 409)
        self.assertIn("git pull", answer["error"])


if __name__ == "__main__":
    unittest.main()
