"""What a person chose once and wants kept: in a small file, so that it outlasts a restart of fttune.

Nothing here is about a tune (autotune's settings say how it works, not what the tune holds). The file is the
user's own and stays out of the git repository.
"""
import json
import os

from . import autotune

DEFAULTS = {
    "show_off": False,          # list and find what is not in use in the tune on show, marked as off
    "edit_off": False,          # let tables and settings that are not in use be changed all the same
    "agent_at_start": False,    # an agent may change the ECU's tune as soon as an ECU is there, without being asked each time
    "agent_level": "normal",    # how far an agent may move a cell at a time: careful, normal or free
    "favourites": [],           # the live values kept at the front of the live data page (channel numbers)
    "language": "auto",         # the page's language: en, es or pt; auto is the system's (the browser says which)
    "autotune": autotune.clean({}),     # autotune's settings (autotune.DEFAULTS), as last set
}
_LEVELS = ("careful", "normal", "free")
_LANGUAGES = ("auto", "en", "es", "pt")


class Prefs:
    def __init__(self, path=None):
        """The choices kept in the file at ``path``; with no path they are kept only while fttune runs."""
        self.path, self.values = path, json.loads(json.dumps(DEFAULTS))
        if path and os.path.exists(path):
            try:
                with open(path) as fh:
                    self.update(json.load(fh), save=False)
            except (OSError, ValueError):
                pass                    # a file that cannot be read is as good as none: the usual choices hold

    def get(self, name):
        return self.values[name]

    def update(self, changes, save=True):
        """Take some choices over; what is not a choice known here, or not of its kind, is left out. Returns all of them."""
        for name, value in (changes or {}).items():
            if name not in DEFAULTS:
                continue
            if isinstance(DEFAULTS[name], bool):
                if isinstance(value, bool):
                    self.values[name] = value
            elif name == "agent_level":
                if value in _LEVELS:
                    self.values[name] = value
            elif name == "language":
                if value in _LANGUAGES:
                    self.values[name] = value
            elif name == "autotune":
                if isinstance(value, dict):
                    self.values[name] = autotune.clean(value, self.values[name])
            elif name == "favourites":
                try:
                    self.values[name] = list(dict.fromkeys(int(number) for number in value))[:200]
                except (TypeError, ValueError):
                    pass
        if save and self.path:
            try:
                with open(self.path + ".new", "w") as fh:
                    json.dump(self.values, fh, indent=1)
                    fh.write("\n")
                os.replace(self.path + ".new", self.path)
            except OSError:
                pass                    # they hold while fttune runs all the same
        return dict(self.values)
