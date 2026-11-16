# fttuner

A tuner for FuelTech ECUs that runs in the browser, on macOS, Linux and Windows.

FuelTech's own software, FT Manager, runs only on Windows. It is also slow, hard to find your way around in, and
lacks features. fttuner is a replacement built from scratch. It has a web page for the tune, live data and logs,
and a small backend you run on your own computer to talk to the ECU over USB.

![The main fuel table as a coloured grid beside its 3D surface, with a ring where the engine is running right now](docs/screenshots/tables.webp)

## Features

- **Live data**: every value the ECU sends, each with its range and a short trend line.
- **Logs**: open FT Manager log files (`.ftml`), or read out the logs the ECU keeps in its own memory. All
  channels share one time axis, with drag, zoom and a strip of the whole log. Every engine cut (rev limiter,
  2-step, safe mode…) shows on one strip, along with what set it off.
- **Tables** as a grid, lines or a 3D surface, with a ring where the engine is running right now. You can select
  cells and interpolate, smooth, set, add or multiply, and undo any change.
- **Editing the tune**: change a tune file and save it. Or change the tune the ECU is running, live, and save it
  to the ECU.
- **Auto-tune**: compare the measured lambda with its target cell by cell, from a drive or a log, and correct
  the fuel table to match.
- **AI integration (MCP)**: an AI agent such as Claude can read the tune, live data and logs, and tune the car
  within limits you set.
- **Fewer menus**: a feature's settings and tables are on one page, and small features that are set up together
  share a page. You browse far less than in FT Manager.
- **Search everything** (Ctrl+K or ⌘K): find any page, table, setting, live value, log or menu entry. Search by
  its name, by FT Manager's internal name, or by any word in its help text.
- **English, Portuguese and Spanish.**
- **Dash**: full-screen gauges for a laptop or a screen in the car.
- **Scope**: the ECU's oscilloscope, to look at the crank and cam signals.
- **Simulated ECU** (`--demo`): try all of it without a car.

| Logs | Live data | Dash |
|---|---|---|
| ![A drag-race log with engine speed, throttle, boost, lambda, timing and injection, and the 2-step cut marked](docs/screenshots/logs.webp) | ![Live data: a card per channel with its value, range and trend](docs/screenshots/live.webp) | ![The dash: tachometer with gear and speed, boost, oil, lambda and water gauges](docs/screenshots/dash.webp) |

## How it works

fttuner has two parts:

- the **page**, which runs in your browser;
- the **backend** (`tuner/`), a small Python program on your computer that talks to the ECU over USB.

For now the backend also serves the page, at http://127.0.0.1:8765. A hosted version of the page is on its way.
Once it is up, the backend is the only thing you install.

The backend listens on your computer only. It only reads from a real ECU, unless you start it with
`--allow-writes`.

fttuner does all of its work with code of its own and never runs FuelTech's software. What it knows of
FuelTech's formats (channels, tables, screens, how each map format keeps a tune's settings) is data read once out
of your own copy of FT Manager by the generators in `tuner/tools/`; that data is not in the repository
([docs/INSTALL.md](docs/INSTALL.md#ft-managers-data-made-once)).

## Quick start

You need Python 3.9 or newer (no packages) and libusb 1.0. [docs/INSTALL.md](docs/INSTALL.md) has the steps for
macOS, Linux and Windows, plus the setup for AI agents.

```sh
git clone https://github.com/thumsl/fttuner.git
cd fttuner
./tuner/bin/fttune --demo        # a simulated ECU: nothing to plug in
./tuner/bin/fttune               # the ECU on the USB cable
./tuner/bin/fttune --map T.ftm   # a tune file on its own
```

The backend opens the page in your browser. Ctrl-C stops it.

## Safety

fttuner is not made or approved by FuelTech. So far it has been used on one FT550. Writing to an ECU (changing
its tune, sending a tune file, flashing) is new, and most of it has run only against the simulated ECU. Before
you write anything:

- keep a copy of your tune, and a way to restore it with FT Manager;
- read [tuner/README.md](tuner/README.md), which lists what has and has not run on a real ECU.

## Repository

```
tuner/      fttune: the backend, the page and the AI tools (see tuner/README.md)
flasher/    ftflash: firmware updates and maps over USB, with a simulated ECU (see flasher/README.md)
docs/       installation, screenshots
analysis/, usb-bridge/, tune-poc/, firmware/, run-ftmanager.sh
            early research, from before fttuner: kept for reference
```
