"""Where fttune keeps what it writes, and how it was installed.

Run from the repository (bin/fttune), what it writes stays beside its code, in the tuner folder: prefs.json,
journal/, backups/, notes/ and logs/ (session.py, cli.py). Run as the installed app, its code is replaced by every
update and may not be writable, so the same go to the user's own data folder: %LOCALAPPDATA%\\fttuner on Windows,
~/Library/Application Support/fttuner on a Mac, $XDG_DATA_HOME/fttuner (~/.local/share/fttuner) elsewhere.
"""
import os
import sys

NAME = "fttuner"


def frozen():
    """Whether this is the installed app (PyInstaller's build), not Python running the repository's code."""
    return bool(getattr(sys, "frozen", False))


def how_installed(is_frozen=None, platform=None, environ=None, executable=None):
    """How this fttune was installed, which is also how it is updated:

    "windows"  the Windows installer's app
    "macos"    a Mac's fttuner.app
    "appimage" Linux's AppImage (the file $APPIMAGE names is the app)
    "deb"      Linux's deb (the app in /opt/fttuner)
    "source"   the repository's code, run by Python (bin/fttune, bin/fttune-app): updated with git
    """
    if not (frozen() if is_frozen is None else is_frozen):
        return "source"
    platform = platform or sys.platform
    environ = os.environ if environ is None else environ
    executable = executable or sys.executable or ""
    if platform == "win32":
        return "windows"
    if platform == "darwin":
        return "macos" if ".app/Contents/MacOS/" in executable else "source"
    if environ.get("APPIMAGE"):
        return "appimage"
    return "deb" if executable.startswith("/opt/%s/" % NAME) else "source"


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
    """What fttune writes, under one folder: {"prefs": the preferences file, "journal", "backups", "notes", "logs"}."""
    return {"prefs": os.path.join(base, "prefs.json"), "journal": os.path.join(base, "journal"),
            "backups": os.path.join(base, "backups"), "notes": os.path.join(base, "notes"),
            "logs": os.path.join(base, "logs")}
