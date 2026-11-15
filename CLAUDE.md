# ftmanager

Tools of our own for a FuelTech FT550, on a Mac or Linux: `flasher/` (ftflash: firmware and maps over USB) and
`tuner/` (fttune: a local web page and MCP tools for the tune, live values, logs and the oscilloscope). Each has
a README that says what it does, what is checked against FuelTech's own code, and what has run on a real ECU.
Read the README of the part you touch, and `tuner/README.md` "What is checked, and what is not" before saying
that something works on a real ECU.

## Rules that always hold

- **FuelTech's material stays out of git.** Only what was written here is committed. What is unpacked, decompiled
  or generated from FT Manager is made again on the spot (`.gitignore` lists the places, the top README says
  why). Before a commit, look at every new file: generated from FT Manager, or quoting its decompiled code? Then
  it is ignored, and the script that makes it is what gets committed.
- **Commit with this repository's own identity** (`git config --local user.email`). If that is empty, ask.
  Commit and push when asked.
- **A real ECU may be plugged in.** A test instance is `./bin/fttune --demo` or `--map FILE`, on port 8791 to
  8793, with `--prefs` pointing at a scratch file, and is stopped afterwards. Port 8765 is the user's own
  instance: read its `/api/state`, change nothing.
- **The write switches are the user's**: `--allow-writes`, the page's "An agent may change the tune", and
  `ftflash update`. Build and rehearse on the simulator, and say in one line what has not yet run on a real ECU.
  What the simulator shows is not a measurement.
- **What a setting means comes from FT Manager's program**, as do what is in use, a page's layout and a
  table's axes: read by `tuner/tools/gen_screens.py`, or by hand with `tuner/tools/ui_look.py`. Where FT Manager
  says nothing, the thing stays unnamed and the README says so. A rule guessed from a name was wrong once
  (`IdleEnabled` is "idle by timing limits", not idle control's switch).

## How to work here

- Build what was asked straight away, check it once, hand over. For the page that is one round with
  `tuner/tools/shoot.mjs`; for Python it is the test file of what changed, run in the background. The whole
  suite takes 17 minutes: once, in the background, before a commit.
- A short line now and then on what is being done.
- Before changing anything under `tuner/fttune/web/`, read `tuner/UI.md`: the rules the page holds to.

## From `tuner/`

- One test file: `/usr/bin/python3 -I -B -m unittest discover -s tests -t . -p "test_x.py"`. `-I` because the
  tests read files unpacked from FuelTech's installer. The whole suite and the MCP tests: end of the README.
- FT Manager's data again, after a change to a generator: `/usr/bin/python3 -I -B tools/gen_screens.py` (about
  20 seconds; needs dotnet and the harness, `cd ../flasher/tools/oracle/Oracle && DOTNET_NOLOGO=1 dotnet build
  -c Release -o ../build-tuner`).
- When the page comes to need something new of the program behind it, raise `PAGE` in `fttune/session.py` and
  in `fttune/web/core.js` together: a page that is ahead of its program then says so.
