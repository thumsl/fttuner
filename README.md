# fttuner

A tuner for FuelTech ECUs that runs in the browser, on macOS, Linux and Windows.

FuelTech's own software, FT Manager, runs only on Windows. It is also slow, hard to find your way around in, and
lacks features. fttuner is a replacement built from scratch. It has a web page for the tune, live data and logs,
and a small backend you run on your own computer to talk to the ECU over USB.

![The main fuel table as a coloured grid beside its 3D surface, with a ring where the engine is running right now](docs/screenshots/tables.webp)

## Features

- **Live data**: every value the ECU sends, with its range and a short trend line.
- **Logs**: open `.ftml` log files or read the logs out of the ECU's memory. All channels share one time axis,
  and every engine cut (rev limiter, 2-step, safe mode…) is marked with what set it off.
- **Tables** as a grid, lines or a 3D surface, with a ring where the engine is running right now. Select cells
  and interpolate, smooth, set, add or multiply; every change can be undone.
- **Editing the tune**: in a tune file, or live in the ECU.
- **Autotune**: corrects the main fuel table from measured lambda while the engine runs, or only proposes the
  changes for you to apply.
- **AI integration (MCP)**: an agent such as Claude reads the tune, live data and logs, and tunes within limits
  you set.
- **Search everything** (Ctrl+K or ⌘K): any page, table, setting, live value or log.
- **Dash** and **Scope**: full-screen gauges, and the ECU's oscilloscope for crank and cam signals.
- **Simulated ECU** (`--demo`): try all of it without a car.
- English, Portuguese and Spanish.

| Autotune | Logs |
|---|---|
| ![Autotune: the main fuel table as a heat map of the cells corrected so far, lambda against its target below, and the latest changes listed](docs/screenshots/autotune.webp) | ![A drag-race log with engine speed, throttle, boost, lambda, timing and injection, and the 2-step cut marked](docs/screenshots/logs.webp) |

| Live data | Dash |
|---|---|
| ![Live data: a card per channel with its value, range and trend](docs/screenshots/live.webp) | ![The dash: tachometer with gear and speed, boost, oil, lambda and water gauges](docs/screenshots/dash.webp) |

## How it works

The **page** runs in your browser. The **backend** (`tuner/`) is a small Python program on your computer that
talks to the ECU over USB and, for now, also serves the page at http://127.0.0.1:8765. It listens on your
computer only, and only reads from a real ECU unless started with `--allow-writes`.

## Quick start

You need Python 3.9 or newer (no packages) and libusb 1.0. [docs/INSTALL.md](docs/INSTALL.md) has the steps for
macOS, Linux and Windows, the one-time data setup a fresh copy needs before it starts, and the setup for AI
agents.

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
