"""What the installed app says and asks outside its page: the system's own message boxes, its language, its browser.

Every function here waits for the person (a message box stays until closed): call them from a thread of their own.
"""
import os
import re
import subprocess
import sys
import webbrowser

LANGUAGES = ("en", "es", "pt")


def language(chosen="auto"):
    """The language to speak in: the one chosen in the page's preferences, else the system's (English unless it is
    Spanish or Portuguese)."""
    if chosen in LANGUAGES:
        return chosen
    code = ""
    if sys.platform == "win32":
        import ctypes
        primary = ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF      # (the language without its country)
        code = {0x0A: "es", 0x16: "pt"}.get(primary, "en")
    elif sys.platform == "darwin":
        try:
            said = subprocess.run(["/usr/bin/defaults", "read", "-g", "AppleLanguages"], capture_output=True, text=True,
                                  timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            said = ""
        found = re.search(r"[a-z]{2}", said)
        code = found.group(0) if found else ""
    else:
        code = (os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES") or os.environ.get("LANG") or "")[:2]
    return code if code in LANGUAGES else "en"


def open_url(url):
    webbrowser.open(url)


def _run(command):
    try:
        return subprocess.run(command, capture_output=True, text=True)
    except OSError:
        return None


def _linux_tool():
    for tool in ("zenity", "kdialog"):
        for folder in os.environ.get("PATH", "/usr/bin").split(os.pathsep):
            if os.access(os.path.join(folder, tool), os.X_OK):
                return tool
    return None


def alert(title, text):
    """A message, until it is closed."""
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x40 | 0x10000 | 0x40000)    # information, to the front
    elif sys.platform == "darwin":
        _run(["/usr/bin/osascript", "-e", "on run argv", "-e",
              "display dialog (item 1 of argv) with title (item 2 of argv) buttons {\"OK\"} default button 1",
              "-e", "end run", text, title])
    else:
        tool = _linux_tool()
        if tool == "zenity":
            _run(["zenity", "--info", "--no-markup", "--title", title, "--text", text])
        elif tool == "kdialog":
            _run(["kdialog", "--title", title, "--msgbox", text])
        elif _run(["notify-send", title, text]) is None:
            print("%s: %s" % (title, text), file=sys.stderr)


def confirm(title, text, yes, no):
    """Whether the person answers ``yes``. Where the system has no way of asking (a Linux without zenity or kdialog),
    True: the menu entry chosen was the question."""
    if sys.platform == "win32":
        import ctypes
        return ctypes.windll.user32.MessageBoxW(None, text, title, 0x4 | 0x30 | 0x100 | 0x10000 | 0x40000) == 6
    if sys.platform == "darwin":
        done = _run(["/usr/bin/osascript", "-e", "on run argv", "-e",
                     "display dialog (item 1 of argv) with title (item 2 of argv) buttons {(item 3 of argv), "
                     "(item 4 of argv)} default button 1 cancel button 1 with icon caution", "-e",
                     "return button returned of result", "-e", "end run", text, title, no, yes])
        return done is not None and done.returncode == 0 and done.stdout.strip() == yes
    tool = _linux_tool()
    if tool == "zenity":
        done = _run(["zenity", "--question", "--no-markup", "--title", title, "--text", text, "--ok-label", yes,
                     "--cancel-label", no, "--default-cancel"])
        return done is not None and done.returncode == 0
    if tool == "kdialog":
        done = _run(["kdialog", "--title", title, "--yes-label", yes, "--no-label", no, "--warningyesno", text])
        return done is not None and done.returncode == 0
    return True
