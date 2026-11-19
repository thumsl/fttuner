"""The installed app's icon in the tray (the menu bar on a Mac), and its menu.

The icon is fttune's logo, greyed while no ECU answers; its tip and the menu's first line say what is connected.
The menu: Open fttuner (the page; a click on the icon on Windows), Allow writing to the ECU (off at every start, as
fttune is without --allow-writes: switching it on asks first), Start at login, Update to X (once a newer fttune is
out) or Check for updates, Quit. Its words are in the page's language (its preferences, else the system's).

pystray draws it: through Windows' own tray, macOS's status bar (PyObjC) and, on Linux, the desktop's
AppIndicator (GTK, through the system's PyGObject). Where there is none, ``Tray`` cannot be made and the app runs
without an icon.
"""
import os
import sys
import threading

from . import __version__, autostart, desktop, i18n, places
from .i18n import said
from .session import _product

ICON = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons", "fttuner.png")
EVERY_S = 2.0                           # how often what is connected is looked at again


class Tray:
    def __init__(self, session, updates, page, quit, language="en"):
        import pystray                  # (only the app needs these: bin/fttune runs on the standard library alone)
        from PIL import Image, ImageEnhance

        self.session, self.updates, self.page, self._quit, self.language = session, updates, page, quit, language
        self._words = i18n.words(language) if language != "en" else {}
        on = Image.open(ICON).convert("RGBA")
        off = ImageEnhance.Color(on).enhance(0.0)
        off.putalpha(on.getchannel("A").point(lambda a: a * 55 // 100))
        self._images = {True: on, False: off}
        self._shown = None                      # (whether connected, the status said, the update offered) on show
        self._told = None                       # the version a notification said is out
        self._failed = None                     # the update (its attempt) a message said failed
        self._stopping = threading.Event()
        item, separator = pystray.MenuItem, pystray.Menu.SEPARATOR
        menu = pystray.Menu(
            item(lambda _: self.status(), None, enabled=False),
            separator,
            item(lambda _: self.t("Open fttuner"), self._open, default=True),
            item(lambda _: self.t("Allow writing to the ECU"), self._writes, checked=lambda _: self.session.allow_writes),
            item(lambda _: self.t("Start at login"), self._autostart, checked=lambda _: autostart.enabled(),
                 visible=places.installed()),
            item(lambda _: self._update_label(), self._update, visible=lambda _: self._offered() is not None,
                 enabled=lambda _: not self._installing()),
            item(lambda _: self.t("Check for updates"), self._check,
                 visible=lambda _: self.updates is not None and self._offered() is None),
            separator,
            item("fttune %s" % __version__, None, enabled=False),
            item(lambda _: self.t("Quit fttuner"), self._quit_chosen))
        self.icon = pystray.Icon("fttuner", on, "fttuner", menu)
        if updates is not None:
            updates.listeners.append(self._updated)

    def t(self, text):
        return self._words.get(text, text)

    # ---- running -------------------------------------------------------------------------------------------------

    def run(self):
        """Show the icon until ``stop``: on the thread that called (on a Mac, it has to be the main one)."""
        threading.Thread(target=self._watch, name="fttune-tray", daemon=True).start()
        if not self._stopping.is_set():
            self.icon.run(setup=self._setup)

    def _setup(self, icon):
        icon.visible = True
        self.refresh()

    def stop(self):
        self._stopping.set()
        self._on_main(self.icon.stop)

    @staticmethod
    def _on_main(work):
        """Do ``work`` to the icon on the thread that drew it: a Mac's AppKit takes it from no other (pystray's Mac
        part does not see to that; its Windows and Linux parts do)."""
        if sys.platform == "darwin":
            from PyObjCTools import AppHelper
            AppHelper.callAfter(work)
        else:
            work()

    def _watch(self):
        while not self._stopping.wait(EVERY_S):
            self.refresh()

    def refresh(self):
        """Show what is connected now, and any update."""
        try:
            connected = bool(self.session.connected) or self.session.source == "demo"
            shown = (connected, self.status(), self._offered(), self._installing(), self.session.allow_writes)
            if shown == self._shown:
                return
            self._shown = shown
            self._on_main(lambda: self._show(self._images[connected], "fttuner: %s" % shown[1]))
        except Exception as exc:                # (the icon may be gone while fttune stops)
            print("fttuner: the tray icon was not brought up to date (%s)" % exc)

    def _show(self, image, title):
        try:
            self.icon.icon = image
            self.icon.title = title
            self.icon.update_menu()
        except Exception as exc:
            print("fttuner: the tray icon was not brought up to date (%s)" % exc)

    def status(self):
        session = self.session
        if session.source == "demo":
            return self.t("Simulated ECU")
        if session.source == "file":
            return self.t("Tune file")
        if session.connected and session.status is not None:
            return self.t("{product} connected").replace("{product}", _product(session.status.product_id))
        return self.t("No ECU connected")

    # ---- the menu's entries -------------------------------------------------------------------------------------

    def _in_thread(self, work):
        """Do ``work`` in a thread of its own, in the menu's language: a message box waits, the menu must not."""
        def doing():
            i18n.use(self.language)
            work()
        threading.Thread(target=doing, daemon=True).start()

    def _open(self, icon=None, item=None):
        self._in_thread(lambda: desktop.open_url(self.page))

    def _writes(self, icon, item):
        if self.session.allow_writes:
            self.session.allow_writes = False
            self.refresh()
            return

        def ask():
            if desktop.confirm(self.t("Allow writing to the ECU?"),
                               self.t("Until fttuner stops, the page may change the tune the ECU runs, send a tune to "
                                      "one of its map slots and take oscilloscope captures, and so may an agent once "
                                      "you let it. A real ECU is only read otherwise."),
                               yes=self.t("Allow writing"), no=self.t("Cancel")):
                self.session.allow_writes = True
                self.refresh()
        self._in_thread(ask)

    def _autostart(self, icon, item):
        try:
            autostart.disable() if autostart.enabled() else autostart.enable()
        except (OSError, ValueError) as exc:
            self._in_thread(lambda: desktop.alert(self.t("Start at login"), str(exc)))
        self.refresh()

    def _offered(self):
        state = self.updates.state() if self.updates is not None else None
        return state["latest"] if state and state["available"] else None

    def _installing(self):
        state = self.updates.state() if self.updates is not None else None
        return bool(state and state["installing"] and state["installing"]["stage"] != "failed")

    def _update_label(self):
        version = self._offered() or ""
        return (self.t("Updating to fttune {version}…") if self._installing()
                else self.t("Update to fttune {version}")).replace("{version}", version)

    def _update(self, icon, item):
        def update():
            state = self.updates.state()
            if not state["can_install"]:
                desktop.open_url(state["url"])          # (no file for this computer: the release's page)
                return
            try:
                self.updates.install(busy=self.session.busy)
            except ValueError as exc:
                desktop.alert(self.t("fttuner was not updated"), said(exc))
            self.refresh()
        self._in_thread(update)

    def _check(self, icon, item):
        def check():
            state = self.updates.check()
            if state["available"]:
                return
            desktop.alert("fttuner", said(state["problem"]) if state["problem"] else
                          self.t("fttune {version} is the latest.").replace("{version}", state["version"]))
        self._in_thread(check)

    def _updated(self):
        """What is known of updates changed: the menu says so, a newly found version once in a notification, and an
        update that failed in a message."""
        self.refresh()
        state = self.updates.state()
        if state["available"] and state["latest"] != self._told and getattr(self.icon, "HAS_NOTIFICATION", False):
            self._told = state["latest"]
            told = self.t("fttune {version} is out. Update from this menu, or from the page.").replace(
                "{version}", state["latest"])
            self._on_main(lambda: self._notify(told))
        installing = state["installing"]
        if installing and installing["stage"] == "failed" and installing["attempt"] != self._failed:
            self._failed, problem = installing["attempt"], installing["problem"]
            self._in_thread(lambda: desktop.alert(self.t("fttuner was not updated"), said(problem)))

    def _notify(self, text):
        try:
            self.icon.notify(text, "fttuner")
        except Exception:
            pass

    def _quit_chosen(self, icon, item):
        self._quit()
