# fttuner as an installed app, with releases and updates

2026-11-18. The page is served from https://tuner.thums.com.br; each person runs fttune on the computer the ECU is
plugged into. Most of them will not run `./tuner/bin/fttune` from a clone, and most are on Windows. So fttune is
also built into an app each system installs the usual way, that runs in the background with an icon in the tray
(menu bar on a Mac), starts at login, says when a new version is out, and updates with one click.
`tuner/bin/fttune` keeps working as it does, for those who run it from the repository.

## Decisions

- **FT Manager's derived data is committed** (`tuner/fttune/data/*.json`): an app anyone can install has to carry
  it. FuelTech's own files (the installer, its DLLs, decompiled code) stay out of git, and so does what reads them
  (the generators and the checks against FuelTech's code), kept in a private lab. The app carries a demo tune of
  fttune's own (`tuner/fttune/data/demo.ftm`) for `--demo`.
- **The repository is public**; releases are its GitHub Releases.
- **Unsigned** for now: Windows SmartScreen and macOS Gatekeeper ask once; the download text says how to go on.

## Pieces

1. **Version**: `fttune.__version__` is the one place. `--version`, `/api/state` (`version`) and the tray say it. A
   release is the tag `vX.Y.Z`, which has to match; `tuner/tools/release.py X.Y.Z` sets both.
2. **Where the app keeps its files** (`fttune/places.py`): run as the installed app, prefs, journal, backups, notes
   and logs read out of an ECU go to the user's data folder (`%LOCALAPPDATA%\fttuner`,
   `~/Library/Application Support/fttuner`, `$XDG_DATA_HOME/fttuner`); run from the repository, the `tuner/`
   folder as before.
3. **The app** (`fttune/app.py`, `bin/fttune-app`): the same session and server as `bin/fttune`, plus a
   tray icon (pystray) whose menu says what is connected and the version, and offers: Open fttuner, Allow
   writing to the ECU (off at every start, as without `--allow-writes`), Start at login, Update to X (when
   there is one), Quit. The icon is greyed while no ECU answers. A second start opens the page and leaves.
   Started at login it opens no browser. Without a tray (some Linux desktops) it runs all the same. Windows and
   macOS get it frozen with PyInstaller; the Linux packages run the system's Python instead, since pystray's tray
   needs the system's PyGObject and AppIndicator there (its plain X backend has no menu).
4. **Installers**, under names that never change so that `releases/latest/download/<name>` always gives the
   newest:
   - `fttuner-windows-x64-setup.exe`: Inno Setup, for the user alone (no administrator), Start menu, start at
     login. Carries libusb-1.0.dll and libusbK.dll: through libusbK, libusb reaches the ECU on FT Manager's own
     driver (libusb0.sys), so no Zadig and FT Manager keeps working. Not yet tried with a real ECU.
   - `fttuner-macos-arm64.dmg` (and `.zip`, which the updater uses): a menu-bar app carrying libusb. Apple
     silicon only: GitHub has no Intel runners left; an Intel Mac runs `bin/fttune`.
   - `fttuner-linux.deb` and `fttuner-linux.rpm`, for any processor: fttune and pystray in `/opt/fttuner`, run
     by the system's Python 3 with its PyGObject, Pillow and libusb; the launcher `/usr/bin/fttuner`, the
     applications' entry, and the udev rule that lets the user at the computer reach the ECU. No AppImage.
   - `SHA256SUMS`.
5. **Release workflow** (`.github/workflows/release.yml`): a tag `v*` checks the version and the data files,
   runs the tests, builds on Windows, macOS and Linux, and publishes the release. Run by hand, it builds without
   publishing.
6. **Updates** (`fttune/updates.py`): fttune asks GitHub for the latest release a few seconds after it starts
   and every six hours, sending nothing but its version; `--no-update-check` stops it. `/api/state` carries
   `update`. The page says so in its notice with *Update now* and *What's new*; the tray adds *Update to X*.
   Update now downloads the asset of this system, checks it against `SHA256SUMS`, and hands over: the Windows
   installer runs silently and starts the app again, a Mac's app is replaced and opened (the old one put back if
   that fails), a deb or rpm is installed through pkexec. It is refused while Autotune runs, a tune is being sent,
   a log is being read out or a capture is taken, and what begins during the download is waited for before
   fttune stops. Nothing is installed without a click. Run from the repository, the notice says to `git pull`
   instead.
7. **The card while fttune is away**: a download button for the visitor's system first; the commands for running
   from the repository folded under it.

## Status (2026-11-18)

Built and committed: everything above, and all the data the app carries: `tuner/packaging/check_data.py` (run by
`tuner/tools/release.py` and the workflow) finds the thirteen files (the demo tune among them, since 2026-12-09)
and the six checked layouts. No release yet.

The six layouts, `tuner/fttune/data/layout_{127,156,157,168,182,189}.json`, came from the Mac that had made them:
the generator of layouts (now kept in a private lab, out of this repository) peaks above 9 GB of memory, and on the
Linux machine (15 GB) the kernel killed it every time. The other twelve data files were added on the Linux machine,
from FT Manager 5.72. Eleven are the Mac's byte for byte, `screens.json` among them; `names.json` was of an older
form there, without the names of the events an ECU notes in a log, and the Mac's took its place.

What is left, in order:

1. make the repository public (until then GitHub answers update checks with 404, and the page's download
   buttons cannot fetch anything);
2. optionally run the workflow by hand (Actions, release, Run workflow): it builds everything without
   publishing, the first time the Windows and Mac builds run at all;
3. `python3 -I tuner/tools/release.py 0.1.0 --push`: tags the present version and publishes the first release.

Since the push of 2026-11-18, the page at tuner.thums.com.br offers downloads that do not exist until step 3, and
tells those running fttune from git that their fttune is older than the page (PAGE 15).

## Not checked here

Checked on the Linux machine: the tray from the repository (sway), the .deb installed and run on a clean Ubuntu
24.04, the .rpm installed on Fedora 41, a frozen PyInstaller build serving the page, the Inno Setup script
compiled (in Wine), the page's card and notes in headless Chrome, fttune's tests in a clean container. Windows
and macOS builds run only on GitHub's runners, and have not run yet. No installed app has met a real ECU: on
Windows libusb through libusbK on FT Manager's driver, on a Mac the bundled libusb.
