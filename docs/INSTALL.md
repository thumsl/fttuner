# Installing fttuner

Most people install **the fttuner app** and use the page at **https://tuner.thums.com.br**. The app is fttune,
the program that talks to the ECU over USB, running in the background with an icon in the tray (the menu bar on a
Mac). It starts when you log in, and the page finds it by itself. Those who would rather run fttune from the
repository can: see [From the repository](#from-the-repository).

## The app

Download it for your system (always the latest release, from
[github.com/thumsl/fttuner/releases](https://github.com/thumsl/fttuner/releases)):

| System | File |
|---|---|
| Windows 10 or 11 (64-bit) | [fttuner-windows-x64-setup.exe](https://github.com/thumsl/fttuner/releases/latest/download/fttuner-windows-x64-setup.exe) |
| macOS 11 or newer, Apple silicon | [fttuner-macos-arm64.dmg](https://github.com/thumsl/fttuner/releases/latest/download/fttuner-macos-arm64.dmg) |
| Ubuntu, Debian, Mint | [fttuner-linux.deb](https://github.com/thumsl/fttuner/releases/latest/download/fttuner-linux.deb) |
| Fedora, openSUSE | [fttuner-linux.rpm](https://github.com/thumsl/fttuner/releases/latest/download/fttuner-linux.rpm) |

The page at https://tuner.thums.com.br offers the right one while it does not find fttune on your computer.

- **Windows**: run the installer. It installs for you alone (no administrator), adds fttuner to the Start menu and
  starts it. The files are not signed yet, so Windows may say it protected your PC: choose *More info*, then *Run
  anyway*. The app carries libusb and libusbK, through which it reaches the ECU on the USB driver FT Manager
  installs, so FT Manager keeps working. On a PC that never had FT Manager, install FT Manager once for its driver,
  or give the ECU the WinUSB driver with Zadig (see [Windows](#windows) below). Not yet tried with a real ECU.
- **macOS**: open the .dmg and drag fttuner to Applications. It is not signed by Apple yet: the first time you open
  it, macOS refuses; open *System Settings → Privacy & Security* and choose *Open Anyway*. fttuner then sits in the
  menu bar, with no Dock icon. Intel Macs: run it [from the repository](#from-the-repository).
- **Linux**: install the package (open it, or `sudo apt install ./fttuner-linux.deb`, `sudo dnf install
  ./fttuner-linux.rpm`), then start *fttuner* from your applications. The package lets the user at the computer
  reach the ECU over USB (a udev rule), and uses the system's Python. Its icon needs a tray that shows
  AppIndicator icons: KDE, Cinnamon, XFCE and Ubuntu's GNOME have one; on Fedora's GNOME, add the *AppIndicator
  and KStatusNotifierItem Support* extension. Without one, fttuner runs all the same, and starting it again from
  your applications opens the page.

The icon's menu says what is connected and offers:

- **Open fttuner**: the page;
- **Allow writing to the ECU**: what `--allow-writes` does (see [tuner/README.md](../tuner/README.md#writing-to-an-ecu)).
  It asks first, and is off again at every start;
- **Start at login**: on from the first start;
- **Update to fttune X**, once a newer release is out (or **Check for updates**);
- **Quit fttuner**.

The app keeps your preferences, the journal of changes made to an ECU, slot backups, notes and the logs read out of
an ECU in your own folder: `%LOCALAPPDATA%\fttuner` on Windows, `~/Library/Application Support/fttuner` on a Mac,
`~/.local/share/fttuner` on Linux; what it says goes to `fttuner.log` there. Installing again or updating keeps them.

**Updates**: fttune asks GitHub for the latest release when it starts and every six hours, sending nothing but its
version. When there is a newer one, the page says so with *Update now*, and so does the icon's menu. Update now
downloads it, checks it against the release's SHA-256 sums and installs it; fttune starts again by itself and the
page reconnects. It is refused while Autotune runs, a tune is being sent or a log is read out of the ECU. On Linux
the system asks for your password. Nothing is installed without your click.

## From the repository

fttune is a Python program with nothing to install from pip. It needs:

- **Python 3.9 or newer**
- **libusb 1.0**, to reach the ECU over USB (not needed for `--demo` or `--map`)
- **git**, or download the repository as a ZIP from GitHub
- **[uv](https://docs.astral.sh/uv/)**, only for AI agents (see [AI agents](#ai-agents-mcp))

Start it from the repository's folder. It prints an address (http://127.0.0.1:8765) and opens it in your browser.
`--demo` without a file needs FT Manager's sample tune, unpacked into `installer-payload/` (see [FT Manager's
data](#ft-managers-data-made-once)); `--demo FILE.ftm` takes any tune file.

```sh
./tuner/bin/fttune --demo        # a simulated ECU, to check that everything works
./tuner/bin/fttune               # the ECU on the USB cable: ignition on, cable plugged in
```

| Option | What it does |
|---|---|
| `--demo [FILE.ftm]` | a simulated ECU running a made-up engine |
| `--map FILE.ftm` | a tune file on its own: its tables and settings, no live data |
| `--logs FOLDER` | the folder of `.ftml` log files to list |
| `--port N` | serve on another port (default 8765) |
| `--no-browser` | don't open the browser |
| `--allow-writes` | allow writing to a real ECU. Read [tuner/README.md](../tuner/README.md) first |
| `--no-update-check` | don't ask GitHub whether a newer fttune is out |
| `--version` | say fttune's version |

`tuner/bin/fttune-app` starts the same with the app's tray icon, given pystray and Pillow (and, on Linux,
PyGObject with AyatanaAppIndicator3) where your Python finds them.

Only one program at a time can hold the ECU's USB connection. Close FT Manager (or a second fttune, the app among
them) first.

### macOS

```sh
xcode-select --install                     # Python 3 and git (skip if you have them)
brew install libusb                        # needs Homebrew: https://brew.sh
git clone https://github.com/thumsl/fttuner.git
cd fttuner
./tuner/bin/fttune --demo
```

No driver is needed. Apple Silicon and Intel Macs both work.

### Linux

Install Python, libusb and git:

```sh
sudo apt install python3 libusb-1.0-0 git    # Debian, Ubuntu, Mint
sudo dnf install python3 libusb1 git         # Fedora
sudo pacman -S python libusb git             # Arch
```

To let your user reach the ECU without `sudo`, add a udev rule for FuelTech's USB vendor ID, then unplug and
replug the ECU:

```sh
echo 'SUBSYSTEM=="usb", ATTR{idVendor}=="1c5e", MODE="0660", TAG+="uaccess"' |
  sudo tee /etc/udev/rules.d/70-fueltech.rules && sudo udevadm control --reload
```

Then:

```sh
git clone https://github.com/thumsl/fttuner.git
cd fttuner
./tuner/bin/fttune --demo
```

`tuner/bin/fttune` runs `/usr/bin/python3`. If your Python is somewhere else (NixOS, for example), run
`python3 -I tuner/bin/fttune` instead.

### Windows

Windows support is new and has not yet been tried with a real ECU. There are two ways to run it. The native
way is simpler; WSL is the fallback if the native one gives you trouble.

#### Native

1. **Python**: install Python 3 from [python.org](https://www.python.org/downloads/windows/). It comes with the
   `py` launcher.
2. **libusb**: download the latest release archive from
   [github.com/libusb/libusb/releases](https://github.com/libusb/libusb/releases) and extract it (7-Zip opens
   it). Copy `VS2022\MS64\dll\libusb-1.0.dll` (on an ARM PC: `VS2025\ARM64\dll\libusb-1.0.dll`) into
   `C:\Windows\System32`, or into any folder on your `PATH`.
3. **USB driver**: libusb needs the WinUSB driver on the ECU.
   - Plug in the ECU, ignition on, and run [Zadig](https://zadig.akeo.ie/).
   - Choose *Options → List All Devices*, then pick the device with USB ID `1C5E 1002`.
   - Choose **WinUSB** and press *Replace Driver*.

   This replaces the driver FT Manager installed for the ECU, so FT Manager on this PC won't see the ECU until
   you switch back. To switch back, use Zadig again and choose **libusb-win32** for the same device.
4. **fttuner**: in PowerShell or the Command Prompt:

   ```bat
   git clone https://github.com/thumsl/fttuner.git
   cd fttuner
   py tuner\bin\fttune --demo
   ```

   With no git, download the ZIP from GitHub, extract it, and run the last line from inside the extracted folder.

#### WSL (alternative)

Run the Linux version inside WSL 2, and pass the ECU's USB connection into it with
[usbipd-win](https://github.com/dorssel/usbipd-win). FT Manager's driver stays as it is.

```powershell
winget install --exact dorssel.usbipd-win
usbipd list                              # find the device with VID:PID 1c5e:1002 and note its BUSID
usbipd bind --busid <BUSID>              # once, from an administrator PowerShell
usbipd attach --wsl --busid <BUSID>      # each time the ECU is plugged in
```

Then follow the [Linux](#linux) steps inside WSL, and open http://127.0.0.1:8765 in your Windows browser.

## FT Manager's data, made once

What fttune knows of FuelTech's formats (channels and tables, FT Manager's screens and texts, how each map format
keeps a tune's settings) is read out of FT Manager 5.72 by the generators in `tuner/tools/` into
`tuner/fttune/data/`, which is in the repository: running fttune needs none of what follows. It is for making the
data again, for a new FT Manager or a map format not yet covered. That needs FT Manager unpacked and .NET
(`dotnet`).

1. Unpack FT Manager 5.72's installer (`SetupFTManager_v5.72.exe`) into `installer-payload/`, and copy its
   `FTManager_Bll.dll` and `FTManager_USB.dll` into `flasher/tools/oracle/lib/`. Two of the generators
   (`gen_tables.py`, `gen_table_names.py`) read FT Manager's code as C#: its assemblies are packed inside
   `FTManager.exe`, and have to be unpacked and decompiled (with ILSpy) into `decompiled/`.
2. Install .NET and build the harness that runs FuelTech's code for the generators:

   ```sh
   cd flasher/tools/oracle/Oracle && DOTNET_NOLOGO=1 dotnet build -c Release -o ../build-tuner
   ```

3. From `tuner/`, run the generators (each says at its top what it needs):
   `gen_tables.py`, `gen_measures.py`, `gen_names.py`, `gen_table_names.py`, `gen_screens.py`, `gen_texts.py`,
   `gen_help.py`, `gen_log_fixups.py`, `gen_logdecode.py` (how a log read out of an ECU is made into a file),
   `gen_tidy.py` (FT Manager's starting tables), and `gen_layout.py N` for a map format N (how it keeps a
   tune's settings, checked against FuelTech's converter: about 20 minutes a format). Without a checked layout
   of its format, fttune shows an ECU's tables but neither reads nor writes its settings, and says so. Where the
   system's temporary folder is small, point `TMPDIR` and `FTTUNE_LAYOUT_WORK` at a larger one.
   `python3 -I tuner/packaging/check_data.py` says whether everything a release carries is there.

## AI agents (MCP)

`tuner/bin/fttune-mcp` is an MCP server (stdio) that gives an AI agent the same tune, live data and logs as the
page. It talks to the running backend, so start `fttune` first.

1. Install uv: `brew install uv` (macOS), `curl -LsSf https://astral.sh/uv/install.sh | sh` (Linux) or
   `winget install astral-sh.uv` (Windows). uv fetches the one package the server needs on first run.
2. Add the server to your agent. In Claude Code:

   ```sh
   claude mcp add fttune -- /full/path/to/fttuner/tuner/bin/fttune-mcp
   ```

   On Windows, use `claude mcp add fttune -- uv run --script C:\full\path\to\fttuner\tuner\bin\fttune-mcp`.
   Other MCP clients take the same command in their configuration.

An agent can always read. It can change the tune only after you switch that on in the page (menu → *Let an
agent change tables…*), and then only within the limits set there. If the backend runs on another port, pass
`--url http://127.0.0.1:PORT` or set `FTTUNE_URL`.

## Updating

The app updates itself (see [The app](#the-app)). From the repository:

```sh
git pull
```

Your preferences, the journal of changes made to an ECU, and the logs read out of it stay in `tuner/` and are
not touched by an update.

## Making a release

```sh
python3 -I tuner/tools/release.py 0.2.0      # sets the version, commits, tags v0.2.0
git push origin main v0.2.0
```

The tag runs `.github/workflows/release.yml`: it checks that the tag is fttune's version and that
`tuner/fttune/data` is complete, runs the tests, builds the Windows installer, the Mac app and the Linux packages
(`tuner/packaging/`, each buildable by hand on its own system), and publishes them with `SHA256SUMS` as the release.
Every fttune running then offers the update. Run by hand from the Actions tab, the workflow builds without
publishing.
