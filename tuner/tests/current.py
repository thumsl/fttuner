"""fttune's demo tune (fttune/data/demo.ftm), to test with, and log files fttune writes itself.

The demo tune is of the current file version (137) and of map format 182, which fttune has a checked layout of. Said
to be of another map format, it is encoded for that one: a tune file of any format is read as one model, and is
encoded for whichever format it says. Its tables are worked out for a made-up engine (a naturally aspirated
six-cylinder with a 60-2 wheel).

The logs are those of the simulated ECU's log memory (demolog.py) holding the demo tune, made into log files by
fttune's own code (logdecode.log_file) as when they are read out of it.
"""
import atexit
import datetime
import os
import shutil
import tempfile
import xml.etree.ElementTree as ET

from fttune import demo, demolog, edit, layout, logdecode, mapfile

SAMPLE = demo.TUNE
FORMAT = 182
NAME = "fttune demo"            # what the demo tune is called
_made = {}
_logs = {}


def there(compat=FORMAT):
    """Whether such a tune can be made here: a checked layout of the format."""
    return layout.known(compat)


def made_from():
    """What it is made from: the demo tune, as its file is."""
    return mapfile.MapFile(SAMPLE)


def data(compat=FORMAT):
    """The bytes of its tune file."""
    if compat not in _made:
        root = made_from()._root
        root.find("Versao_COMPAT").text = str(compat)
        _made[compat] = edit.saved(mapfile.MapFile("made", text=ET.tostring(root)))
    return _made[compat]


def path(compat=FORMAT):
    """Where its tune file is (written once for the tests' run)."""
    where = os.path.join(tempfile.gettempdir(), "fttune-test-current-%d-%d.ftm" % (compat, os.getpid()))
    if not os.path.exists(where):
        with open(where, "wb") as fh:
            fh.write(data(compat))
        atexit.register(os.remove, where)
    return where


def tune(compat=FORMAT):
    """The tune, a MapFile."""
    return mapfile.MapFile(path(compat))


OTHER = "another tune"          # what other_data's tune is called


def other_data():
    """The bytes of another tune file: the demo tune called "another tune", its main fuel table 5 % richer."""
    if "other" not in _made:
        root = made_from()._root
        root.find("Name").text = OTHER
        draft = edit.Draft(mapfile.MapFile("other.ftm", text=ET.tostring(root)))
        fuel = draft.tune.table(42)
        draft.apply(42, [(row, column) for row in range(len(fuel.rows)) for column in range(len(fuel.columns))],
                    "multiply", 1.05)
        _made["other"] = draft.save()
    return _made["other"]


DRIVES = len(demolog.DRIVES)    # the logs there are: 1 (180 s), 2 (300 s) and 3 (40 s), newest last
# when each was read out, as its file says
RECORDED = {number: datetime.datetime(2026, 11, 20, 9 + number, 30) for number in range(1, DRIVES + 1)}


def log_data(number=DRIVES, software="fttune"):
    """The bytes of a log file (.ftml) fttune writes of one of the simulated ECU's logs, named "Simulated ECU, log N".
    ``software``: what the file says made it; "fttune" marks a log as read out of an ECU (logfile.LogFile.from_ecu)."""
    if (number, software) not in _logs:
        held = made_from()
        memory = demolog.Memory(demo.Engine(held), held.compat, 0)
        made = memory.logs[number - 1]
        raw = bytes(memory.data[made["start"]:made["end"]])
        _logs[(number, software)] = logdecode.log_file(raw, held.compat, held, "Simulated ECU, log %d" % number,
                                                       made["start"], made["end"], software=software,
                                                       when=RECORDED[number])[0]
    return _logs[(number, software)]


def log_folder():
    """A folder holding the three logs as "demo drive 1.ftml" to "demo drive 3.ftml" (written once for the tests' run)."""
    where = os.path.join(tempfile.gettempdir(), "fttune-test-logs-%d" % os.getpid())
    if not os.path.isdir(where):
        os.makedirs(where)
        atexit.register(shutil.rmtree, where, True)
        for number in range(1, DRIVES + 1):
            with open(os.path.join(where, "demo drive %d.ftml" % number), "wb") as fh:
                fh.write(log_data(number))
    return where
