"""The installed app's own parts that run without a tray: its page, a second start, starting at login."""
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from fttune import app, autostart, desktop
from fttune.server import serve
from fttune.session import Session


class AppTest(unittest.TestCase):
    def test_the_page_names_a_port_other_than_fttunes_own(self):
        self.assertEqual(app.page_url(8765), "https://tuner.thums.com.br")
        self.assertEqual(app.page_url(8791), "https://tuner.thums.com.br/?port=8791")

    def test_a_running_fttune_is_found_on_its_port(self):
        session = Session(prefs=None, journal=tempfile.mkdtemp(), backups=tempfile.mkdtemp())
        server = serve(session, port=0)
        self.addCleanup(session.close)
        self.addCleanup(server.shutdown)
        self.assertTrue(app.answering(server.server_address[1]))
        server.shutdown()
        self.assertFalse(app.answering(server.server_address[1]))

    def test_waiting_for_a_process_ends_when_it_does(self):
        process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.5)"])
        threading.Thread(target=process.wait).start()          # (a child of this one stays until it is waited for)
        started = time.monotonic()
        app.wait_gone(process.pid, timeout_s=10)
        self.assertLess(time.monotonic() - started, 5)

    def test_a_second_start_opens_the_page_of_the_first_and_leaves(self):
        session = Session(prefs=None, journal=tempfile.mkdtemp(), backups=tempfile.mkdtemp())
        server = serve(session, port=0)
        self.addCleanup(session.close)
        self.addCleanup(server.shutdown)
        opened = []
        was, desktop.open_url = desktop.open_url, opened.append
        self.addCleanup(setattr, desktop, "open_url", was)
        self.assertEqual(app.main(["--port", str(server.server_address[1]), "--no-update-check"]), 0)
        self.assertEqual(opened, [app.page_url(server.server_address[1])])
        self.assertEqual(app.main(["--port", str(server.server_address[1]), "--background"]), 0)
        self.assertEqual(len(opened), 1)


class AutostartTest(unittest.TestCase):
    def test_only_the_installed_app_starts_at_login(self):
        self.assertIsNone(autostart.command("source"))
        self.assertEqual(autostart.command("deb"), ["/usr/bin/fttuner", "--background"])

    def test_a_desktop_entry_quotes_what_has_spaces(self):
        entry = autostart.desktop_entry(["/home/a b/fttuner", "--background"], autostart=True)
        self.assertIn('Exec="/home/a b/fttuner" --background\n', entry)
        self.assertIn("X-GNOME-Autostart-enabled=true", entry)

    def test_a_desktop_entry_goes_where_the_desktop_reads_it(self):
        self.assertEqual(autostart._desktop_path({"XDG_CONFIG_HOME": "/c"}),
                         os.path.join("/c", "autostart", "fttuner.desktop"))


class LanguageTest(unittest.TestCase):
    def test_the_language_chosen_wins_over_the_systems(self):
        self.assertEqual(desktop.language("pt"), "pt")
        self.assertIn(desktop.language("auto"), desktop.LANGUAGES)


if __name__ == "__main__":
    unittest.main()
