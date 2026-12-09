"""Whether fttune/data holds everything the installed app has to carry; a release is not built without it.

    python3 -I tuner/packaging/check_data.py         (exits 1 and says what is missing)

The files are made from FT Manager by generators kept in a private lab, out of this repository, and committed here;
demo.ftm is the tune the simulated ECU holds when --demo is given no map. Each map format's layout must have passed
its checks against FuelTech's converter (its "checked"), as fttune reads and writes an ECU's settings only with such
a layout.
"""
import json
import os
import sys

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fttune", "data")
FILES = ("tables.json", "measures.json", "names.json", "table_names.json", "screens.json", "texts.json",
         "help_en.json", "help_es.json", "help_pt.json", "log_fixups.json", "log_channels.json", "tidy.json", "demo.ftm")
LAYOUTS = (127, 156, 157, 168, 182, 189)        # the map formats whose layouts passed (tuner/README.md)


def problems(data=DATA):
    found = []
    for name in FILES:
        if not os.path.isfile(os.path.join(data, name)):
            found.append("%s is missing" % name)
    for compat in LAYOUTS:
        path = os.path.join(data, "layout_%d.json" % compat)
        try:
            with open(path) as fh:
                checked = json.load(fh).get("checked")
        except OSError:
            found.append("layout_%d.json is missing" % compat)
            continue
        except ValueError:
            found.append("layout_%d.json cannot be read" % compat)
            continue
        if not checked:
            found.append("layout_%d.json did not pass its checks" % compat)
    return found


def main():
    found = problems()
    for problem in found:
        print("fttune/data: %s" % problem, file=sys.stderr)
    if not found:
        print("fttune/data holds all %d files and %d checked layouts" % (len(FILES), len(LAYOUTS)))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
