"""Whether a newer fttune is out, and putting it in place with one click.

fttune asks GitHub for the repository's latest release a few seconds after it starts and every six hours. The
request carries nothing but fttune's version (in its User-Agent); --no-update-check stops it. What it finds is in
/api/state ("update"): the page says so, with Update now, and so does the tray.

Update now (``install``) downloads the release's file for the way this fttune was installed
(places.how_installed), checks it against the release's SHA256SUMS, and hands over to it:

- windows:  the installer runs silently and starts the app again once it is done (its [Run] section);
- macos:    the new fttuner.app takes the place of this one once this one has stopped, and is opened;
- deb, rpm: the package is installed through pkexec (which asks for the password), and the app started again.

This fttune then stops (``quit``). The new one waits until it is gone (--after), so that the ECU's USB connection and
the port are free for it. Nothing is installed without a person asking, and not while ``busy`` says something is
going on that stopping would break (Autotune, a tune being sent, a log being read out). Run from the repository,
fttune is updated with git, and the page says so.
"""
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

from . import __version__, places
from .i18n import later, reason, said, tr

REPOSITORY = "thumsl/fttuner"
LATEST = "https://api.github.com/repos/%s/releases/latest" % REPOSITORY
RELEASES = "https://github.com/%s/releases" % REPOSITORY
FIRST_AFTER_S = 5.0                     # after fttune starts, the first question to GitHub
EVERY_S = 6 * 3600.0                    # and then
# the file of a release for each way of being installed; the names never change, so that
# RELEASES/latest/download/<name> is always the newest (the page's download buttons use that too)
ASSETS = {"windows": "fttuner-windows-x64-setup.exe", "macos": "fttuner-macos-arm64.zip",
          "deb": "fttuner-linux.deb", "rpm": "fttuner-linux.rpm"}
LAUNCHER = "/usr/bin/fttuner"           # what the Linux packages start the app with
SUMS = "SHA256SUMS"
LEFTOVERS = "fttune-update-"            # the folders downloads are made in: what is left of them goes at the next start
CHUNK = 256 * 1024
OVER = ("failed",)                      # the stages of an update after which another may be asked for


def parse_version(text):
    """(major, minor, patch) of "v1.2.3" or "1.2.3"; None for anything else, a pre-release among them."""
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", (text or "").strip()) if isinstance(text, str) else None
    return tuple(int(part) for part in match.groups()) if match else None


def newer(candidate, current):
    """Whether version ``candidate`` comes after ``current`` (any version comes after one that cannot be read)."""
    a, b = parse_version(candidate), parse_version(current)
    return a is not None and (b is None or a > b)


def _open(url, timeout=30.0):
    request = urllib.request.Request(url, headers={"User-Agent": "fttune/%s" % __version__,
                                                   "Accept": "application/vnd.github+json, */*"})
    return urllib.request.urlopen(request, timeout=timeout)


def fetch_latest():
    """GitHub's answer about the repository's latest release (drafts and pre-releases are never the latest)."""
    with _open(LATEST) as reply:
        return json.load(reply)


def download(url, path=None, progress=None):
    """The file at ``url``: its bytes, or written to ``path`` with ``progress(done, total)`` told as it comes."""
    with _open(url, timeout=60.0) as reply:
        if path is None:
            return reply.read()
        total, done = int(reply.headers.get("Content-Length") or 0), 0
        with open(path, "wb") as fh:
            while True:
                piece = reply.read(CHUNK)
                if not piece:
                    break
                fh.write(piece)
                done += len(piece)
                if progress:
                    progress(done, total)
    return path


def release_of(data):
    """What is kept of GitHub's answer about a release. ValueError if it is not a release of a version."""
    version = parse_version(data.get("tag_name")) if isinstance(data, dict) else None
    if version is None or data.get("draft") or data.get("prerelease"):
        raise ValueError("not a release of a version")
    assets = {asset["name"]: asset["browser_download_url"] for asset in data.get("assets") or []
              if isinstance(asset, dict) and asset.get("name") and asset.get("browser_download_url")}
    return {"version": "%d.%d.%d" % version, "url": data.get("html_url") or RELEASES,
            "published": data.get("published_at"), "assets": assets}


def sums_of(text):
    """{file name: its SHA-256 in hex} from the lines of a SHA256SUMS file ("<hex>  <name>", or "<hex> *<name>")."""
    found = {}
    for line in text.splitlines():
        match = re.fullmatch(r"([0-9a-fA-F]{64}) [ *](.+)", line.strip())
        if match:
            found[match.group(2).strip()] = match.group(1).lower()
    return found


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for piece in iter(lambda: fh.read(CHUNK), b""):
            digest.update(piece)
    return digest.hexdigest()


def clean_leftovers():
    """Remove what earlier updates left in the temporary folder (an installer cannot delete itself)."""
    for folder in glob.glob(os.path.join(tempfile.gettempdir(), LEFTOVERS + "*")):
        shutil.rmtree(folder, ignore_errors=True)


def app_bundle(executable=None):
    """The fttuner.app this program runs in, on a Mac (…/fttuner.app/Contents/MacOS/fttuner). ValueError where this
    program is not inside an app bundle: nothing is then replaced (an update removes the bundle it names)."""
    executable = os.path.realpath(executable or sys.executable)
    bundle = os.path.dirname(os.path.dirname(os.path.dirname(executable)))
    if not (bundle.endswith(".app") and os.path.dirname(executable) == os.path.join(bundle, "Contents", "MacOS")
            and os.path.isfile(os.path.join(bundle, "Contents", "Info.plist"))):
        raise ValueError("fttune does not run inside an app bundle here (%s)" % executable)
    return bundle


def ready(kind, path, folder):
    """Make the file downloaded ready to take over; what ``hand_over`` needs of it. OSError or ValueError if it
    cannot (it is then not handed over, and this fttune keeps running)."""
    if kind == "macos":
        bundle = app_bundle()
        where = os.path.dirname(bundle)
        if not os.access(where, os.W_OK):
            raise ValueError(later(lambda: tr("fttuner.app cannot be replaced where it is (%s): move it to "
                                              "Applications, or download the new one.") % where))
        unpacked = os.path.join(folder, "unpacked")
        subprocess.run(["/usr/bin/ditto", "-x", "-k", path, unpacked], check=True, capture_output=True)
        new = os.path.join(unpacked, "fttuner.app")
        if not os.path.isdir(new):
            raise ValueError(later(lambda: tr("The download holds no fttuner.app.")))
        return new
    return path


# a Mac's app is replaced once this one has stopped: the old bundle set aside, the new one moved in, and the old one
# put back if that fails; whichever is there is then opened
SWAP = ('while kill -0 "$1" 2>/dev/null; do sleep 0.3; done; '
        'if mv "$2" "$2.old"; then '
        'if mv "$3" "$2"; then rm -rf "$2.old"; /usr/bin/xattr -dr com.apple.quarantine "$2"; '
        'else mv "$2.old" "$2"; fi; fi; '
        '/usr/bin/open "$2" --args --background')


def hand_over(kind, path, pid, idle=lambda: None):
    """Start what puts the new fttune in place of this one (process ``pid``), and the new one after it; this one has
    to stop next. ``idle()`` waits until nothing is going on that stopping would break, and is called last before
    anything starts that leads to this one stopping."""
    if kind == "windows":
        # the installer closes what is left of this app, installs, and starts the new one (--after this one)
        idle()
        subprocess.Popen([path, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS",
                          "/after=%d" % pid], creationflags=0x00000008 | 0x00000200, close_fds=True)
    elif kind == "macos":
        bundle = app_bundle()
        idle()
        subprocess.Popen(["/bin/sh", "-c", SWAP, "fttune-update", str(pid), bundle, path],
                         start_new_session=True, close_fds=True)
    elif kind in ("deb", "rpm"):
        done = subprocess.run(["pkexec", "dpkg", "-i", path] if kind == "deb" else ["pkexec", "rpm", "-U", path],
                              capture_output=True, text=True)
        if done.returncode != 0:
            told = (done.stderr.strip().splitlines() or [""])[-1]
            raise ValueError(later(lambda: tr("The package was not installed (%s).") % (told or tr("no password given"))))
        idle()                                  # (installed: the new one starts once this one may stop)
        subprocess.Popen([LAUNCHER, "--background", "--after", str(pid)], start_new_session=True, close_fds=True)
    else:
        raise ValueError("nothing hands over to a new fttune installed as %s" % kind)


class Updates:
    """What is known of fttune's latest release, asked of GitHub now and then, and an update being put in place."""

    def __init__(self, version=__version__, kind=None, fetch=fetch_latest, get=download, make_ready=ready,
                 start_new=hand_over, quit=None):
        self.version = version
        self.kind = kind or places.how_installed()
        self.quit = quit                        # stops this fttune, once the new one is on its way
        self._fetch, self._get, self._ready, self._start_new = fetch, get, make_ready, start_new
        self.latest = None                      # release_of() of the latest release, once asked
        self.checked = None                     # when GitHub was last asked (time.time())
        self.problem = None                     # why the last question to GitHub went unanswered
        self.installing = None                  # an update: its version, stage, how far, what went wrong
        self._attempts = 0
        self.listeners = []                     # told whenever any of that changes (the tray)
        self._busy = None                       # what says whether fttune may stop now (install's busy)
        self._lock = threading.Lock()
        self._stopping = threading.Event()

    # ---- asking GitHub ------------------------------------------------------------------------------------------

    def start(self, first_after_s=FIRST_AFTER_S, every_s=EVERY_S):
        """Ask GitHub in a thread of its own, from now on."""
        def asking():
            wait = first_after_s
            while not self._stopping.wait(wait):
                self.check()                    # (never raises: what goes wrong is its problem)
                wait = every_s
        threading.Thread(target=asking, name="fttune-updates", daemon=True).start()

    def stop(self):
        self._stopping.set()

    def check(self):
        """Ask GitHub for the latest release now. Returns ``state()``."""
        try:
            release = release_of(self._fetch())
        except Exception as exc:                # (http.client's exceptions too: a reply cut short)
            problem = later(lambda detail=reason(exc): tr("GitHub did not say which fttune is the latest (%s).") % said(detail))
            with self._lock:
                self.problem, self.checked = problem, time.time()
        else:
            with self._lock:
                self.latest, self.problem, self.checked = release, None, time.time()
        self._tell()
        return self.state()

    def state(self):
        """For the page and the tray: this version, the latest, and whether and how it can be put in place."""
        with self._lock:
            latest = self.latest
            available = latest is not None and newer(latest["version"], self.version)
            name = ASSETS.get(self.kind)
            return {"version": self.version, "installed": self.kind,
                    "latest": latest["version"] if latest else None, "available": available,
                    "url": latest["url"] if latest else RELEASES,
                    "can_install": bool(available and name and name in latest["assets"] and SUMS in latest["assets"]),
                    "installing": dict(self.installing) if self.installing else None,
                    "problem": self.problem}

    # ---- putting it in place ------------------------------------------------------------------------------------

    def install(self, busy=None):
        """Download the latest release for this computer and hand over to it, in a thread of its own; this fttune
        then stops. ValueError, with the reason, if that cannot be done now. Returns ``state()``."""
        why = busy() if busy else None
        if self.quit is None and self.kind != "source":
            raise ValueError(tr("This fttune was started from the command line: start the fttuner app to update it."))
        with self._lock:
            latest = self.latest
            if self.installing is not None and self.installing["stage"] not in OVER:
                raise ValueError(tr("fttune is being updated already."))
            if latest is None or not newer(latest["version"], self.version):
                raise ValueError(tr("fttune is up to date."))
            if self.kind == "source":
                raise ValueError(tr("This fttune runs from the repository's folder: update it with git pull, then "
                                    "start it again."))
            name = ASSETS.get(self.kind)
            if name not in latest["assets"] or SUMS not in latest["assets"]:
                raise ValueError(tr("fttune %s has no file for this computer: download it from %s.")
                                 % (latest["version"], latest["url"]))
            if why:
                raise ValueError(why)
            self._attempts += 1
            self._busy = busy
            self.installing = {"version": latest["version"], "stage": "downloading", "done": 0, "total": 0,
                               "problem": None, "attempt": self._attempts, "waiting": None}
        threading.Thread(target=self._install, args=(latest, name), name="fttune-update", daemon=True).start()
        self._tell()
        return self.state()

    def _install(self, release, name):
        folder = tempfile.mkdtemp(prefix=LEFTOVERS)
        path = os.path.join(folder, name)
        try:
            sums = sums_of(self._get(release["assets"][SUMS]).decode("utf-8", "replace"))
            if name not in sums:
                raise ValueError(later(lambda: tr("The release's SHA256SUMS does not list %s.") % name))
            self._get(release["assets"][name], path, self._progress)
            if sha256(path) != sums[name]:
                raise ValueError(later(lambda: tr("What was downloaded is not the file the release lists (its SHA-256 "
                                                  "differs): nothing was installed.")))
            self._stage("starting")
            self._start_new(self.kind, self._ready(self.kind, path, folder), os.getpid(), self._idle)
        except Exception as exc:                # (whatever it was, the update is over and may be tried again)
            shutil.rmtree(folder, ignore_errors=True)
            if isinstance(exc, urllib.error.URLError):
                why = exc.reason
                exc = ValueError(later(lambda: tr("The download failed (%s).") % why))
            self._stage("failed", problem=reason(exc))
            return
        if self.quit:
            self.quit()

    def _idle(self):
        """Wait until nothing is going on that stopping fttune would break (a person may have begun something while
        the update was downloaded, or while the system asked for a password); the update says what it waits for."""
        while True:
            why = self._busy() if self._busy else None
            with self._lock:
                changed = self.installing["waiting"] != why
                self.installing["waiting"] = why
            if changed:
                self._tell()
            if not why:
                return
            time.sleep(1.0)

    def _progress(self, done, total):
        with self._lock:
            self.installing.update(done=done, total=total)

    def _stage(self, stage, problem=None):
        with self._lock:
            self.installing.update(stage=stage, problem=problem)
        self._tell()

    def _tell(self):
        for listener in list(self.listeners):
            try:
                listener()
            except Exception:                   # a listener's trouble is its own
                pass
