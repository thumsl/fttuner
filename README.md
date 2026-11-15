# FuelTech FT Manager — running on macOS (Apple Silicon) + code study

Goal: run FuelTech's Windows-only **FT Manager** (FT450/FT550/FT550LITE/FT500/FT600
tuning software) on this Mac, and understand how it talks to the ECU so the
USB link can be bridged to macOS.

This folder is for **personal interoperability + study** of software you run and
hardware you own. It contains FuelTech's freely-downloaded files, a decompile of
their managed assemblies for understanding, and the glue code to run it under
Wine. Don't redistribute FuelTech's binaries or decompiled code.

## What's here

```
installer-payload/   Full unpacked SetupFTManager_v5.72.exe (NSIS). The real
                     shipped files: FTManager.exe, bundled firmware (FTFW/),
                     the libusb-win32 driver (driver/), updater notes, themes.
decompiled/          FuelTech's own assemblies decompiled to readable C#:
                       FTManager       - main app / UI shell / entry point
                       FTManager_Bll    - the bulk: maps, tables, config,
                                          datalogger, calibration, model
                       FTManager_USB    - ECU USB comms (the interop-critical part)
                       EcuManagerBLL    - older-gen ECU logic
                       FTManager_pCarsAPI - Project Cars sim telemetry input
                       CSharpIDW        - inverse-distance interpolation (map smoothing)
                     (Off-the-shelf libs — ComponentOne, Nevron, TeeChart,
                      BouncyCastle, Newtonsoft, Office interop, LibUsbDotNet —
                      are NOT decompiled; they're public packages.)
                     Decompiled (FuelTech only): FTManager 141, FTManager_Bll
                     343, FTManager_USB 52, EcuManagerBLL 137, FTManager_pCarsAPI
                     23, CSharpIDW 4  (.cs files). FuelTech's namespaces/types
                     keep real names; some internal helpers in FTManager.exe are
                     SmartAssembly-renamed (e.g. _0018, _003C_003Ec). Firmware
                     handling to read: FTManager_Bll/FTManager_Bll.FTBootloader/
                     BootloaderFTFW.cs.
analysis/            Notes: architecture, the USB wire protocol, firmware format.
usb-bridge/          libusb-1.0.dll shim (source) that lets the app's USB layer
                     work under Wine. See analysis/USB-AND-WINE.md.
firmware/            (notes only — see analysis/FIRMWARE.md)
flasher/             ftflash: a Mac-native reimplementation of FT Manager's ECU
                     updater for the FT550, with a simulated ECU to rehearse on.
                     See flasher/README.md. Not yet run against the real unit.
tuner/               fttune: reads a unit's tune, live values and logs on the Mac,
                     changes tables and settings on the unit, has a dash, and
                     MCP tools for an agent. See tuner/README.md.
tune-poc/            The first sketch of the tuner, kept for reference.
```

### What is not in the git repository

The repository holds what was written here: code, tests, scripts and notes. Nothing of
FuelTech's is in it, in any form (`.gitignore`):

- FuelTech's own files: `installer-payload/`, `decompiled/`, and the two FuelTech DLLs
  the test harness links against (`flasher/tools/oracle/lib/`).
- What our scripts make out of FuelTech's software, which is its content in another form:
  - `tuner/fttune/data/*.json`: FT Manager's channel and table definitions, its names and
    its help texts (in English, Spanish and Portuguese), its texts' translations
    (`texts.json`), and (`screens.json`) its menu, its screens with their labels and rules,
    and its tables' axes. Made by `tuner/tools/gen_*.py`. Likewise `decompiled/readable/`,
    which `tuner/tools/ui_readable.py` writes for reading FT Manager's code.
  - `flasher/tests/golden/` and `flasher/tests/fixtures/*.ftfw`: what FuelTech's USB code
    sends and expects, recorded for the tests, and two made-up firmware files it packed.
    Made by `flasher/tools/oracle/make_golden.py`.
  - `flasher/docs/reference/`: excerpts of the decompiled update form, which
    `flasher/docs/UPDATE-SEQUENCE.md` cites. Made by `flasher/tools/reverse/proxymap.py`.
- Build outputs, and what fttune writes while it runs (`tuner/journal/`, `tuner/backups/`,
  `tuner/notes/`, `tuner/logs/` with the logs read out of an ECU's own memory, `tuner/prefs.json`):
  they carry the unit's serial number or are your own choices, and belong to the car and to you.

So a fresh clone neither runs nor passes its tests until those are made again: unpack
`SetupFTManager_v5.72.exe` into `installer-payload/`, decompile `FTManager.exe` into
`decompiled/` (see below), copy `FTManager_Bll.dll` and `FTManager_USB.dll` into
`flasher/tools/oracle/lib/`, build the harness, and run the scripts named above (each
says at its top how).

What the code itself knows about FuelTech's formats stays in it, because the tools cannot
work without: command and parameter numbers, the layout of files and packets, and the
password built into FT Manager with which firmware files are wrapped
(`flasher/ftflash/ftfw.py`). Keep the repository private.

## On Linux

ftflash and fttune run on Linux as well as macOS: both test suites pass on Arch Linux. FT Manager
itself, the Wine launcher and the USB bridge are macOS-only. Install:

- `python3` (3.9 or newer), `libusb` 1.0, and OpenSSL's `libcrypto`, which ftflash uses to
  unwrap firmware files where macOS's CommonCrypto is missing. Most systems have it already.
- `uv`, for `tuner/bin/fttune-mcp`.
- `dotnet`, only for what runs FuelTech's own code: sending a tune, and the tests that check
  against it. Without it those are refused or skipped.

To reach a unit over USB as a normal user, allow its USB ID (`1c5e`) with a udev rule, then
plug it in again:

```sh
echo 'SUBSYSTEM=="usb", ATTR{idVendor}=="1c5e", MODE="0660", TAG+="uaccess"' |
  sudo tee /etc/udev/rules.d/70-fueltech.rules && sudo udevadm control --reload
```

## How it's packaged (why decompiling took work)

`FTManager.exe` is a thin **SmartAssembly** shell. FuelTech's real code is stored
as **individually DES-encrypted, deflate-compressed assemblies embedded as
resources** inside the exe, loaded at runtime by SmartAssembly's resolver. The
decompile under `decompiled/` is the result of unpacking those embedded
assemblies and running them through a C# decompiler (ILSpy). Type/method names
are intact; some method bodies show decompiler artifacts (that's normal for
obfuscated + decompiled code).

## Status (running under Wine)

- Wine 11.0 stable installed at `/Applications/Wine Stable.app`.
- Dedicated prefix: `~/Wine/FTManager` (64-bit), .NET Framework installed.
- The app connects to the ECU over **raw USB, not a COM/serial port**
  (VID `0x1C5E` / PID `0x1002`), via **LibUsbDotNet → libusb**. On Windows that
  normally uses a **kernel driver** (`libusb0.sys`), which Wine can't load — so
  we switch LibUsbDotNet to its user-space `libusb-1.0` backend and supply our
  own `libusb-1.0.dll` (the shim in `usb-bridge/`). See analysis/USB-AND-WINE.md
  for the fake-device test and the live-USB bridge plan.

See `analysis/` for the details.
