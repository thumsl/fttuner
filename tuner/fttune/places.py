"""Where fttune keeps what it writes, and how it was installed.

Run from the repository (bin/fttune), what it writes stays beside its code, in the tuner folder: prefs.json,
journal/, backups/, notes/ and logs/ (session.py, cli.py). Installed, its code is replaced by every update and may
not be writable, so the same go to the user's own data folder: %LOCALAPPDATA%\\fttuner on Windows,
~/Library/Application Support/fttuner on a Mac, $XDG_DATA_HOME/fttuner (~/.local/share/fttuner) elsewhere.

How it was installed is written by the build that made the installed app (tuner/packaging), into the file
``installed_by`` beside this code.
"""
import os
import sys

NAME = "fttuner"
HERE = os.path.dirname(os.path.abspath(__file__))
# how fttune can have been installed, which is also how it is updated (updates.py):
#   windows  the Windows installer's app (PyInstaller)       macos  a Mac's fttuner.app (PyInstaller)
#   deb      a Debian or Ubuntu package (/opt/fttuner)       rpm    a Fedora or openSUSE package (/opt/fttuner)
KINDS = ("windows", "macos", "deb", "rpm")


def how_installed(here=None):
    """One of KINDS, or "source": the repository's code run by Python (bin/fttune, bin/fttune-app), updated with git."""
    try:
        with open(os.path.join(here or HERE, "installed_by")) as fh:
            kind = fh.read().strip()
    except OSError:
        return "source"
    return kind if kind in KINDS else "source"


def installed():
    return how_installed() != "source"


def user_folder(platform=None, environ=None, home=None):
    """The user's own folder for fttune's files (not made here)."""
    platform = platform or sys.platform
    environ = os.environ if environ is None else environ
    home = home or os.path.expanduser("~")
    if platform == "win32":
        return os.path.join(environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local"), NAME)
    if platform == "darwin":
        return os.path.join(home, "Library", "Application Support", NAME)
    return os.path.join(environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share"), NAME)


def folders(base):
    """What fttune writes, under one folder: {"prefs": the preferences file, "journal", "backups", "notes", "logs",
    "offline"}."""
    return {"prefs": os.path.join(base, "prefs.json"), "journal": os.path.join(base, "journal"),
            "backups": os.path.join(base, "backups"), "notes": os.path.join(base, "notes"),
            "logs": os.path.join(base, "logs"), "offline": os.path.join(base, "offline")}
