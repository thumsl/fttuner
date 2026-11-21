"""fttuner, the installed app: fttune in the background, with an icon in the tray (the menu bar on a Mac).

Started from the Start menu, the launcher or Applications, it opens fttune's page (tuner.thums.com.br); started at
login (--background) it opens nothing. A second start finds the first answering on its port, opens the page and
leaves. Installed, what it writes goes to the user's data folder (places.py), and what it says to fttuner.log
there, as an app started from an icon has no terminal. On its first start it sets itself to start at login.

Its own arguments: --background, and --after PID (wait until that process is gone first: the fttune an update
replaces). The rest are fttune's (cli.py): --port, --allow-writes, --demo, and the others.
"""
import argparse
import contextlib
import io
import json
import os
import sys
import threading
import time
import urllib.request

from . import autostart, cli, desktop, places, updates as updates_module
from .prefs import Prefs
from .session import Session

PAGE = "https://tuner.thums.com.br"
LOG_KEPT = 1024 * 1024                  # bytes of fttuner.log; the one before is kept as fttuner.log.1


def page_url(port):
    """The page from the web, looking for this fttune (one on another port than 8765 is named in the address)."""
    return PAGE if port == cli.DEFAULT_PORT else "%s/?port=%d" % (PAGE, port)


def answering(port):
    """Whether an fttune answers on this port of this computer."""
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/api/state" % port, timeout=3) as reply:
            return isinstance(json.load(reply), dict)
    except (OSError, ValueError):
        return False


def wait_gone(pid, timeout_s=60.0):
    """Wait until process ``pid`` has ended (or the time is up)."""
    if sys.platform == "win32":
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x00100000, False, pid)        # SYNCHRONIZE
        if handle:
            ctypes.windll.kernel32.WaitForSingleObject(handle, int(timeout_s * 1000))
            ctypes.windll.kernel32.CloseHandle(handle)
        return
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        except PermissionError:                 # (someone else's: it is there all the same)
            pass
        time.sleep(0.2)


def log_to(folder):
    """What fttune says goes to fttuner.log in ``folder``."""
    path = os.path.join(folder, "fttuner.log")
    try:
        if os.path.getsize(path) > LOG_KEPT:
            os.replace(path, path + ".1")
    except OSError:
        pass
    log = open(path, "a", buffering=1, encoding="utf-8", errors="replace")
    sys.stdout = sys.stderr = log
    print("\n---- fttuner started %s" % time.strftime("%Y-%m-%d %H:%M:%S"))


def first_start(folder):
    """On the first start of the installed app, start it at login from now on; later, keep that entry pointing at
    where the app is now."""
    marker = os.path.join(folder, "started-before")
    try:
        if not os.path.exists(marker):
            autostart.enable()
            with open(marker, "w") as fh:
                fh.write(time.strftime("%Y-%m-%d %H:%M:%S\n"))
        elif autostart.enabled():
            autostart.enable()
    except (OSError, ValueError) as exc:
        print("fttuner: starting at login was not set (%s)" % exc)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    own = argparse.ArgumentParser(add_help=False)
    own.add_argument("--background", action="store_true")
    own.add_argument("--after", type=int)
    mine, rest = own.parse_known_args(argv)
    installed = places.installed()
    folder = places.user_folder() if installed else None
    if installed:
        os.makedirs(folder, exist_ok=True)
        if sys.stdout is None:                      # (a windowed app on Windows has nowhere else to write to)
            log_to(folder)
    args = cli.parser().parse_args(rest)            # (--version and --help say their piece and leave here)
    if installed and not getattr(sys.stdout, "name", "").endswith("fttuner.log"):
        log_to(folder)
    if mine.after:
        wait_gone(mine.after)
    url = page_url(args.port)
    if answering(args.port):                        # already running: its page is what was asked for
        if not mine.background:
            desktop.open_url(url)
        return 0
    updates_module.clean_leftovers()                # (only now: a running one's update may be in there)

    stopped, tray = threading.Event(), []

    def quit():
        stopped.set()
        for icon in tray:
            icon.stop()

    session = None
    if installed:
        kept = places.folders(folder)
        session = Session(settings_from_unit=True, prefs=Prefs(kept["prefs"]), journal=kept["journal"],
                          backups=kept["backups"], notes=kept["notes"], ecu_logs=kept["logs"], offline=kept["offline"])
    updates = None if args.no_update_check or args.share else updates_module.Updates(quit=quit)
    told = io.StringIO()
    try:
        with contextlib.redirect_stderr(told):
            session, server = cli.start(rest + ["--no-browser"], session=session, updates=updates)
    except SystemExit as exc:
        print(told.getvalue(), file=sys.stderr)
        if exc.code:
            desktop.alert("fttuner", told.getvalue().strip().splitlines()[-1] if told.getvalue().strip()
                          else "fttuner could not start.")
        return exc.code or 0
    print(told.getvalue(), file=sys.stderr, end="")
    if installed:
        first_start(folder)
    if not mine.background:
        desktop.open_url(url)
    try:
        from .tray import Tray
        tray.append(Tray(session, updates, url, quit, desktop.language(session.prefs.get("language"))))
    except Exception as exc:                        # no tray on this computer: fttune runs all the same
        print("fttuner: no icon in the tray (%s: %s); running without one" % (type(exc).__name__, exc))
    try:
        if tray and not stopped.is_set():
            tray[0].run()
        else:
            while not stopped.wait(1.0):
                pass
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        session.close()
    return 0
