"""What a person may send to fttuner's developer when an ECU does not connect, or something failed.

A report says what this computer has on its USB bus (every device, as the system lists it: nothing is opened), which
fttune, Python, libusb and system it is, what the ECU said of itself, the failures fttune met since it started, and
the end of its log (the installed app's fttuner.log). It never holds a tune, nor the ECU's serial number, and the
person's home folder is written "~". The page shows all of it before anything is sent, adds what the browser knows
and a note of the person's own, and sends it (web/send-report.js); fttune itself sends nothing anywhere.
"""
import collections
import os
import platform
import sys
import threading
import time

from . import __version__, places
from .i18n import english, said

KEPT = 50                       # the failures kept: the latest distinct ones
LOG_TAIL = 64 * 1024            # bytes of the end of fttuner.log
SERIAL = slice(20, 37)          # where the serial number lies in the ECU's answer to "who are you" (model.StatusInfo)


def _when(seconds):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(seconds))


class Failures:
    """The latest distinct failures fttune met, with when each was first and last met and how often; kept in memory
    while it runs. ``count`` goes up with each failure not met before, so that the page can offer a report once for
    it, however often it comes again."""

    def __init__(self, kept=KEPT):
        self._lock = threading.Lock()
        self._kept = kept
        self._seen = collections.OrderedDict()      # (kind, text) -> the failure, the latest met last
        self.count = 0
        self.since = time.time()                    # fttune's start: what a page tells this fttune's failures by

    def note(self, kind, problem):
        """Write down a failure: ``problem`` is what was said of it (a text, one kept for later, or an exception),
        kept in English."""
        if problem is None:
            return
        text = english(lambda: said(problem))
        if not text:
            return
        now = time.time()
        with self._lock:
            failure = self._seen.pop((kind, text), None)
            if failure is None:
                failure = {"kind": kind, "text": text, "first": now, "times": 0}
                self.count += 1
            failure["times"] += 1
            failure["last"] = now
            self._seen[(kind, text)] = failure
            while len(self._seen) > self._kept:
                self._seen.popitem(last=False)

    def brief(self):
        """For the page: how many there were, and since when (fttune's start)."""
        return {"count": self.count, "since": round(self.since)}

    def listed(self):
        """The failures kept, the latest met first."""
        with self._lock:
            failures = list(self._seen.values())
        return [dict(failure, first=_when(failure["first"]), last=_when(failure["last"])) for failure in reversed(failures)]


def status_answer(payload):
    """The ECU's answer to "who are you" in hex, its serial number written "xx" byte for byte."""
    if not payload:
        return None
    shown = ["%02x" % byte for byte in payload]
    if len(payload) >= SERIAL.stop:
        shown[SERIAL] = ["xx"] * (SERIAL.stop - SERIAL.start)
    return "".join(shown)


def _usb():
    from ftflash import usb                                     # (made importable by fttune's link)
    from ftflash.transport import TransportError
    try:
        lib = usb.load_libusb()
    except TransportError as exc:
        return {"libusb": None, "error": str(exc), "devices": []}
    seen = {"libusb": "%s (%s)" % (usb.libusb_version(lib) or "version unknown", getattr(lib, "_name", "?")),
            "error": None, "devices": []}
    try:
        seen["devices"] = usb.list_devices(lib)
    except TransportError as exc:
        seen["error"] = str(exc)
    return seen


def _log_tail(folder):
    """The end of fttuner.log in ``folder``: {"lines", "text"}, or None where there is none (fttune run from the
    repository writes to its terminal)."""
    if folder is None:
        return None
    try:
        with open(os.path.join(folder, "fttuner.log"), "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - LOG_TAIL))
            data = fh.read()
    except OSError:
        return None
    if size > LOG_TAIL:
        data = data[data.find(b"\n") + 1:]                      # from the first whole line
    text = data.decode("utf-8", "replace")
    return {"lines": text.count("\n"), "text": text}


def _hidden(value, words):
    """``value`` with each of ``words`` (text) replaced by what stands for it, in every string it holds."""
    if isinstance(value, str):
        for word, instead in words:
            value = value.replace(word, instead)
        return value
    if isinstance(value, dict):
        return {key: _hidden(item, words) for key, item in value.items()}
    if isinstance(value, list):
        return [_hidden(item, words) for item in value]
    return value


def build(session, log_folder=None, home=None):
    """The report of this fttune and computer, as the page shows it and may send it. ``log_folder``: where the
    installed app writes fttuner.log (by default its own folder; none when run from the repository)."""
    from .session import PAGE
    if log_folder is None and places.installed():
        log_folder = places.user_folder()
    ecu, serials = session.report_facts()
    report = {
        "report": 1,
        "made": _when(time.time()),
        "fttune": {"version": __version__, "page": PAGE, "installed": places.how_installed(),
                   "python": platform.python_version(), "frozen": bool(getattr(sys, "frozen", False))},
        "system": {"platform": platform.platform(), "machine": platform.machine()},
        "usb": _usb(),
        "ecu": ecu,
        "failures": session.failures.listed(),
        "log": _log_tail(log_folder),
    }
    home = home or os.path.expanduser("~")
    # (a serial number of one or two characters over, as an ECU never numbered may have, would mangle every number)
    words = [(serial, "<serial>") for serial in serials if serial and len(set(serial.replace(".", ""))) > 2]
    if home and home not in ("/", "\\"):
        words += [(form, "~") for form in sorted({home, home.replace("\\", "/"), home.replace("/", "\\")}, key=len, reverse=True)]
    return _hidden(report, words)
