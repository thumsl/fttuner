"""Starting the installed app when the user logs in, the usual way of each system.

- Windows: a value in HKEY_CURRENT_USER\\Software\\Microsoft\\Windows\\CurrentVersion\\Run (the installer's uninstaller
  removes it);
- Mac: a launch agent, ~/Library/LaunchAgents/br.com.thums.fttuner.plist, that opens fttuner.app;
- Linux: ~/.config/autostart/fttuner.desktop (the XDG autostart folder every desktop reads).

Each starts the app with --background: no browser opens, the icon says it runs.
"""
import os
import plistlib
import subprocess
import sys

from . import places

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
AGENT = "br.com.thums.fttuner"


def command(kind=None):
    """The command that starts this app: [program, arguments…]; None where it is not an installed app."""
    kind = kind or places.how_installed()
    if kind == "windows":
        return [sys.executable, "--background"]
    if kind == "macos":
        from .updates import app_bundle
        return ["/usr/bin/open", "-a", app_bundle(), "--args", "--background"]
    if kind in ("deb", "rpm"):
        from .updates import LAUNCHER
        return [LAUNCHER, "--background"]
    return None


def _agent_path(home=None):
    return os.path.join(home or os.path.expanduser("~"), "Library", "LaunchAgents", AGENT + ".plist")


def _desktop_path(environ=None, home=None):
    environ = os.environ if environ is None else environ
    config = environ.get("XDG_CONFIG_HOME") or os.path.join(home or os.path.expanduser("~"), ".config")
    return os.path.join(config, "autostart", places.NAME + ".desktop")


def desktop_entry(argv, autostart=False):
    """A .desktop file's text that starts ``argv`` (the launcher's, or the autostart folder's with ``autostart``)."""
    quoted = " ".join('"%s"' % part.replace("\\", "\\\\").replace('"', '\\"') if " " in part or '"' in part else part
                      for part in argv)
    lines = ["[Desktop Entry]", "Type=Application", "Name=fttuner",
             "Comment=FuelTech ECU tuning: the program behind tuner.thums.com.br", "Exec=%s" % quoted,
             "Icon=fttuner", "Terminal=false", "Categories=Utility;Development;"]
    if autostart:
        lines += ["X-GNOME-Autostart-enabled=true", "NoDisplay=true"]
    else:
        lines += ["StartupNotify=false"]
    return "\n".join(lines) + "\n"


def enabled():
    """Whether the app starts at login."""
    if sys.platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
                winreg.QueryValueEx(key, places.NAME)
            return True
        except OSError:
            return False
    return os.path.exists(_agent_path() if sys.platform == "darwin" else _desktop_path())


def enable(argv=None):
    """Start the app at login from now on (or keep the entry up to date with where the app is now)."""
    argv = argv or command()
    if not argv:
        raise ValueError("only the installed app starts at login")
    if sys.platform == "win32":
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.SetValueEx(key, places.NAME, 0, winreg.REG_SZ, subprocess.list2cmdline(argv))
        return
    if sys.platform == "darwin":
        path = _agent_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            plistlib.dump({"Label": AGENT, "ProgramArguments": argv, "RunAtLoad": True,
                           "LimitLoadToSessionType": "Aqua"}, fh)
        return
    path = _desktop_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(desktop_entry(argv, autostart=True))


def disable():
    """Start the app at login no more."""
    if sys.platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, places.NAME)
        except OSError:
            pass
        return
    path = _agent_path() if sys.platform == "darwin" else _desktop_path()      # (read at the next login only)
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
