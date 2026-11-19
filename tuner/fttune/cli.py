"""fttune on the command line: start the app and say where its page is."""
import argparse
import os
import sys
import tempfile
import threading
import webbrowser

from . import __version__
from .logfile import Shelf
from .prefs import Prefs
from .server import serve
from .session import Session
from .updates import Updates

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_SAMPLE = os.path.join(ROOT, "installer-payload", "C:", "Fueltech", "_SAMPLE START MAPS", "Import Drag Race",
                              "FT550 VQ35DE 60-2 VVT.ftm")
SAMPLE_LOGS = os.path.join(ROOT, "installer-payload", "C:", "Fueltech", "Samples")
TUNER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # where prefs.json is kept: the tuner folder
DEFAULT_PORT = 8765


def parser():
    parser = argparse.ArgumentParser(
        prog="fttune",
        description="Look at a FuelTech tune and at the engine's live values, in the browser. "
                    "Without --demo or --map it uses the ECU on the USB cable. It only reads from a real ECU unless "
                    "started with --allow-writes.")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--demo", nargs="?", const=DEFAULT_SAMPLE, metavar="MAP",
                        help="no ECU needed: a simulated ECU holding this map file, running a made-up engine "
                             "(without MAP, one of FT Manager's sample maps)")
    source.add_argument("--map", metavar="FILE", help="a map file (.ftm) on its own: its tables, no live values")
    parser.add_argument("--logs", metavar="FOLDER",
                        help="the folder of FT Manager log files (.ftml) to show (default: FT Manager's sample logs)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT,
                        help="where the page is served on this computer (default %d)" % DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true", help="do not open the page in the browser")
    parser.add_argument("--prefs", metavar="FILE", default=os.path.join(TUNER, "prefs.json"),
                        help="the file what you choose under Preferences is kept in (default: prefs.json in the tuner folder)")
    parser.add_argument("--allow-writes", action="store_true",
                        help="unlock writing to a real ECU: changing the tables of the tune it runs, and sending a "
                             "tune file to a spare map slot. Neither has ever been tried on a real ECU: read "
                             "\"Changing the tune an ECU runs\" and \"Sending a tune to an ECU\" in the README first. "
                             "Without this a real ECU is only ever read.")
    parser.add_argument("--no-update-check", action="store_true",
                        help="do not ask GitHub whether a newer fttune is out (asked at start and every six hours, "
                             "sending nothing but this version)")
    parser.add_argument("--version", action="version", version="fttune %s" % __version__)
    parser.add_argument("--share", action="store_true",
                        help="with --demo only: answer requests that come from elsewhere, so the page can be shown "
                             "through a tunnel (cloudflared, ngrok). Your preferences file and the logs read out of "
                             "your ECU are kept out of it.")
    return parser


def _what(session):
    state = session.state()
    unit, tune = state["unit"], state["map"]
    if state["source"] == "file":
        return 'map file "%s" (%s, firmware %s)' % (tune["name"], tune["product"], tune["firmware"])
    if state["source"] == "demo":
        return 'simulated ECU holding "%s" (%s, firmware %s), with a made-up engine' % (
            tune["name"], unit["product"], unit["firmware"])
    if state["connected"]:
        return "%s on USB, firmware %s" % (unit["product"], unit["firmware"])
    return "no ECU yet: %s  (it is picked up as soon as it answers)" % (state["problem"] or "nothing found on USB")


def start(argv=None, session=None, updates=None):
    """Open what was asked for and start serving it. Returns (session, server); ``server.updates`` is what is known
    of fttune's latest release (``updates``, else one made here unless --no-update-check or --share), or None."""
    reader = parser()
    args = reader.parse_args(argv)
    if args.logs and not os.path.isdir(args.logs):
        reader.error("%s is not a folder" % args.logs)
    if args.share and not args.demo:
        reader.error("--share is only for --demo: a real ECU or a map file is answered only on this computer")
    # the app reads an ECU's settings too, and keeps what a person chose in a file. Shared, choices are kept only
    # while it runs, and logs it reads out go to an empty folder, so that the ones read out of the car are not offered.
    session = session or (Session(settings_from_unit=True, prefs=Prefs(None), ecu_logs=tempfile.mkdtemp(prefix="fttune-"))
                          if args.share else Session(settings_from_unit=True, prefs=Prefs(args.prefs)))
    # the folder's log files, and beside them those read out of an ECU's own log memory (tuner/logs)
    shelf = Shelf(args.logs or (SAMPLE_LOGS if os.path.isdir(SAMPLE_LOGS) else None), ecu_folder=session.shelf.ecu_folder)
    session.allow_writes = args.allow_writes        # a real unit is written to only when fttune was started so
    try:
        if args.demo:
            session.open_demo(args.demo)
        elif args.map:
            session.open_file(args.map)
        else:
            session.open_usb()
    except (OSError, ValueError) as exc:
        session.close()
        reader.error(str(exc) if isinstance(exc, ValueError) else "%s: %s" % (args.demo or args.map, exc.strerror or exc))
    if updates is None and not (args.no_update_check or args.share):
        updates = Updates()
    try:
        server = serve(session, port=args.port, shelf=shelf, anyone=args.share, updates=updates)
    except OSError as exc:
        session.close()
        reader.error("port %d cannot be used (%s). Is fttune already running? Try --port." % (args.port, exc.strerror or exc))
    server.updates = updates
    if updates is not None:
        updates.start()
    url = "http://127.0.0.1:%d" % server.server_address[1]
    print("fttune %s: %s" % (__version__, _what(session)))
    print("        %s" % url)
    print("        Ctrl-C stops it. %s" % ("WRITING TO THE UNIT IS UNLOCKED (--allow-writes)." if args.allow_writes
                                               else "A real ECU is only read, never written to."))
    if args.share:
        print("        SHARED: answered from anywhere, e.g. cloudflared tunnel --url %s" % url)
    if sys.stdout:                                  # (none in the installed app on Windows)
        sys.stdout.flush()
    if not args.no_browser:
        webbrowser.open(url)
    return session, server


def main(argv=None):
    session, server = start(argv)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        print()
    finally:
        server.shutdown()
        session.close()
    return 0
