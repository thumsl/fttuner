"""A tune file of the current file version and of a map format fttune has a layout of, to test with.

It is the sample tune the simulated ECU holds by default (FT Manager's, map format 172, file version 124) as FT
Manager's loader leaves it (tidy.on_load: file version 137), said to be of map format 182: a tune file of any format
is read as one model, and is encoded for whichever format it says.
"""
import os
import tempfile
import xml.etree.ElementTree as ET

from fttune import edit, layout, mapfile, tidy

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SAMPLE = os.path.join(ROOT, "installer-payload", "C:", "Fueltech", "_SAMPLE START MAPS", "Import Drag Race",
                      "FT550 VQ35DE 60-2 VVT.ftm")
FORMAT = 182
_made = {}


def there(compat=FORMAT):
    """Whether such a tune can be made here: the sample tune, and a checked layout of the format."""
    return os.path.exists(SAMPLE) and layout.known(compat)


def made_from():
    """What it is made from: FT Manager's sample tune, as its file is."""
    return mapfile.MapFile(SAMPLE)


def data(compat=FORMAT):
    """The bytes of its tune file."""
    if compat not in _made:
        root = tidy.on_load(made_from())._root
        root.find("Versao_COMPAT").text = str(compat)
        _made[compat] = edit.saved(mapfile.MapFile("made", text=ET.tostring(root)))
    return _made[compat]


def path(compat=FORMAT):
    """Where its tune file is (written once for the tests' run)."""
    where = os.path.join(tempfile.gettempdir(), "fttune-test-current-%d-%d.ftm" % (compat, os.getpid()))
    if not os.path.exists(where):
        with open(where, "wb") as fh:
            fh.write(data(compat))
    return where


def tune(compat=FORMAT):
    """The tune, a MapFile."""
    return mapfile.MapFile(path(compat))
