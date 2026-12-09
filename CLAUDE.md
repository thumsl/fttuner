# fttuner

Our own tuner for FuelTech ECUs (used on an FT550), on macOS, Linux and Windows. `tuner/` (fttune): a Python
backend and a browser page for the tune, live values, logs, scope and dash, plus MCP tools for agents.
`flasher/` (ftflash): firmware and maps over USB. Read the README of the part you touch. Before saying
something works on a real ECU, read `tuner/README.md` "What has run on a real ECU".

## Rules that always hold

- **FuelTech's own files stay out of git**: its installer, DLLs, firmware and decompiled code. So does what reads
  them: the generators, the checks against FuelTech's code and the flasher's reference harness are in the private
  lab, `lab/` (thumsl/fttuner-lab, ignored here, its own git; read `lab/README.md`). Nothing in this repository
  reads, needs or sends a person to FuelTech's files. What the generators (`lab/tuner/tools/gen_*.py`) make of them
  for fttune to read, `tuner/fttune/data/*.json`, is committed, since the installed app carries it, and so is the
  demo tune `tuner/fttune/data/demo.ftm` (`lab/tuner/tools/make_demo_tune.py`); anything else made from FT Manager
  is not. Look at every new file before a commit.
- **Commit with this repository's own identity** (`git config --local user.email`); if empty, ask. Commit and
  push when asked.
- **A real ECU may be plugged in.** A test instance is `./bin/fttune --demo` or `--map FILE`, on port 8791 to
  8793, with `--prefs` on a scratch file, stopped afterwards. Port 8765 is the user's own instance: read its
  `/api/state`, change nothing.
- **fttune and ftflash work with our own code.** Nothing under `tuner/fttune/` runs FuelTech's code, starts
  dotnet or reads FT Manager's program (a test in `tests/test_sending.py` searches for it). FuelTech's DLLs are
  only what the lab's generators (`lab/tuner/tools/gen_*.py`) read and what its tests compare with
  (`lab/tuner/tools/yardstick.py`).
- **The write switches are the user's**: `--allow-writes`, the page's "An agent may change the tune" and "Test
  outputs", and `ftflash update`. Build and rehearse on the simulator, and say in one line what has not yet run on a real ECU.
  What the simulator shows is not a measurement.
- **What a setting means comes from FT Manager's program**, as do what is in use, a page's layout and a table's
  axes (`lab/tuner/tools/gen_screens.py`, or by hand with `lab/tuner/tools/ui_look.py`), never from a name. Where FT
  Manager says nothing, the thing stays unnamed and the README says so. (`IdleEnabled` is "idle by timing
  limits", not idle control's switch.)

## Open work

- The installed app has had no release yet. Its data is all in the repository; the steps left are in
  `docs/superpowers/specs/2026-11-18-desktop-app-design.md` ("Status"). Remove this note once released.

## How to work here

- Build what was asked, check it once, hand over. For the page, one round with `tuner/tools/shoot.mjs`; for
  Python, the test file of what changed, in the background. No whole-suite run before a commit.
- A short line now and then on what is being done.
- Before changing anything under `tuner/fttune/web/`, read `tuner/UI.md`.
- From `tuner/`, one test file: `/usr/bin/python3 -I -B -m unittest discover -s tests -t . -p "test_x.py"`. The
  public tests work on the demo tune (`tests/current.py`) and on logs fttune writes; a test that needs FuelTech's
  files or code goes in the lab (`lab/tuner/tests/test_*_against_fueltech.py`, run the same way from `lab/tuner/`;
  the flasher's from `lab/flasher/`).
- When the page needs something new from the backend, raise `PAGE` in `fttune/session.py` and
  `fttune/web/core.js` together, so that a page ahead of its backend says so.
- Before landing a change to how an ECU's bytes are read, compared or written, run `tests/test_recorded_ecu.py`:
  it replays what a real ECU gave (`tools/record_ecu.py` records one). The simulated ECU only holds what our
  own encoder made, and the first real start of such a change failed on a difference only the real one has.
