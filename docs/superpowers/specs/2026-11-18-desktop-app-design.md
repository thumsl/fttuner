# fttuner as an installed app, with releases and updates

2026-11-18. The page is served from https://tuner.thums.com.br; each person runs fttune on the computer the ECU is
plugged into. Most of them will not run `./tuner/bin/fttune` from a clone, and most are on Windows. So fttune is
also built into an app each system installs the usual way, that runs in the background with an icon in the tray
(menu bar on a Mac), starts at login, says when a new version is out, and updates with one click.
`tuner/bin/fttune` keeps working as it does, for those who run it from the repository.

## Decisions

- **FT Manager's derived data is committed** (`tuner/fttune/data/*.json`): an app anyone can install has to carry
  it. FuelTech's own files (the installer, its DLLs, decompiled code) stay out of git.
- **The repository is public**; releases are its GitHub Releases.
- **Unsigned** for now: Windows SmartScreen and macOS Gatekeeper ask once; the download text says how to go on.

## Pieces

1. **Version**: `fttune.__version__` is the one place. `--version`, `/api/state` (`version`) and the tray say it. A
   release is the tag `vX.Y.Z`, which has to match; `tuner/tools/release.py X.Y.Z` sets both.
2. **Where the app keeps its files** (`fttune/places.py`): run as the installed app, prefs, journal, backups, notes
   and logs read out of an ECU go to the user's data folder (`%LOCALAPPDATA%\fttuner`,
   `~/Library/Application Support/fttuner`, `$XDG_DATA_HOME/fttuner`); run from the repository, the `tuner/`
   folder as before.
3. **The app** (`fttune/app.py`, frozen with PyInstaller): the same session and server as `bin/fttune`, plus a
   tray icon (pystray) whose menu says what is connected and the version, and offers: Open fttuner, Allow
   writing to the ECU (off at every start, as without `--allow-writes`), Start at login, Update to X (when
   there is one), Quit. The icon is greyed while no ECU answers. A second start opens the page and leaves.
   Started at login it opens no browser. Without a tray (some Linux desktops) it runs all the same.
4. **Installers**, under names that never change so that `releases/latest/download/<name>` always gives the
   newest:
   - `fttuner-windows-x64-setup.exe`: Inno Setup, for the user alone (no administrator), Start menu, start at
     login. Carries libusb-1.0.dll and libusbK.dll: through libusbK, libusb reaches the ECU on FT Manager's own
     driver (libusb0.sys), so no Zadig and FT Manager keeps working. Not yet tried with a real ECU.
   - `fttuner-macos-arm64.dmg` (and `.zip`, which the updater uses): a menu-bar app carrying libusb. Apple
     silicon only: GitHub has no Intel runners left; an Intel Mac runs `bin/fttune`.
   - `fttuner-linux-x86_64.AppImage` and `fttuner-linux-amd64.deb`: the deb sets the udev rule; the AppImage
     offers "Set up USB access" (pkexec) and adds itself to the launcher.
   - `SHA256SUMS`.
5. **Release workflow** (`.github/workflows/release.yml`): a tag `v*` checks the version and the data files,
   runs the tests, builds on Windows, macOS and Linux, and publishes the release. Run by hand, it builds without
   publishing.
6. **Updates** (`fttune/updates.py`): fttune asks GitHub for the latest release a few seconds after it starts
   and every six hours, sending nothing but its version; `--no-update-check` stops it. `/api/state` carries
   `update`. The page says so in its notice with *Update now* and *What's new*; the tray adds *Update to X*.
   Update now downloads the asset of this system, checks it against `SHA256SUMS`, and hands over: the Windows
   installer runs silently and starts the app again, a Mac's app is replaced and opened, an AppImage replaces
   itself, a deb is installed through pkexec. It is refused while Autotune runs, a tune is being sent, a log is
   being read out or a capture is taken. Nothing is installed without a click. Run from the repository, the
   notice says to `git pull` instead.
7. **The card while fttune is away**: a download button for the visitor's system first; the commands for running
   from the repository folded under it.

## Not checked here

Windows and macOS builds run only on GitHub's runners. libusb through FT Manager's driver on Windows, and the
bundled libusb on a Mac, have not met a real ECU.
