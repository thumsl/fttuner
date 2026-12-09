# ftflash — update an FT550 from macOS

A small command-line tool that installs FuelTech's own `.ftfw` firmware on an FT550 (or FT550 LITE)
over USB, without FT Manager or Windows. It does what FT Manager's "ECU Updater" does, in the same
order, and it comes with a simulated ECU so the whole procedure can be rehearsed first.

It is **not** made or approved by FuelTech, and it has **never yet been run against a real ECU**.
Read "What is and is not verified" before using it on one.

> **Open findings, 14 November 2026.** A third independent review found ways `ftflash update` can
> still leave a processor without a bootloader when something goes wrong in the middle of an update
> (for one of them it is enough that the USB link takes more than about two seconds to come back).
> None happens in an undisturbed run on the simulator, and none is fixed yet. Some statements further
> down and in `docs/UPDATE-SEQUENCE.md` section 7 are contradicted by it. Until they are dealt with,
> do not run `update` on a real unit; `probe` and `backup` only read. The report and the scripts that
> show each case are in `../analysis/flasher-review-3/`.

Needs: macOS, the system Python 3 (no packages), and libusb for the real link (`brew install libusb`).

## Use

```sh
cd flasher                                    # from the repository's folder
FW=/path/to/FT550.ftfw                        # a firmware file for the ECU

bin/ftflash inspect  $FW                      # what is in the file
bin/ftflash simulate $FW                      # rehearse on the virtual ECU (old unit: everything gets updated)
bin/ftflash simulate $FW --unit current       # unit whose bootloaders and USB bridge are already current
bin/ftflash simulate $FW --pull-cable-at 60   # rehearse a pulled cable at 60 %, then the second run
bin/ftflash simulate $FW --cut-power-at 70    # same with a power cut
bin/ftflash simulate $FW --firmware 5.60 --bootloader 1.95 --bridge 2.35 --language PT
bin/ftflash simulate $FW --active-map 4       # map in use in slot 4: shows the refusal described below
```

In a terminal `simulate` animates the virtual unit about 15x faster than real time (`--speed N`,
`--fast` for no waiting). The box at the top is the unit's screen: in update mode it shows the
processor, step and percentage that the updater sends to the display processor, which is all the
real screen has to go on as well. The normal dashboard is not simulated (the firmware itself cannot
be run; see below).

With the ECU connected by USB, **ignition on, engine off**:

```sh
bin/ftflash probe            # read-only: identity, versions, map slot in use, USB bridge, USB voltage
bin/ftflash probe $FW        # read-only: what an update with this file would do, or why it would be refused
bin/ftflash backup           # read-only: copy the settings memory (all map slots) to backups/
bin/ftflash update $FW       # the update; asks for confirmation after a rehearsal on a virtual copy of your unit
```

Every session with a real unit writes a trace of all USB traffic to `logs/`. Keep those files: if
anything looks odd on first contact they show exactly what was sent and what came back. While a
session with a real unit runs, the Mac is kept from sleeping (`caffeinate`).

`update` shows what it found and what it would do, rehearses exactly that on a virtual copy of the
unit, and asks. When you confirm it looks at the unit once more and only starts if nothing that
matters has changed in the meantime. It then watches the unit for 25 seconds before the first reset
(see "interrupted updates" below), so do not be surprised by the pause.

`update` refuses, without touching the unit, when

- the file is for another product or locked to one serial number, or the unit already runs that
  version (`--reinstall` overrides),
- FT Manager would reset the unit to factory defaults and erase the maps: downgrade, beta firmware on
  the unit, different product variant (`--allow-factory-reset` does what FT Manager does),
- the map in use is in slot 4 or 5 (see "Maps" below),
- the bootloaders are older than 1.60, USB voltage at the unit is below 4.5 V
  (`--accept-low-usb-voltage`), or the ECU answers nothing (usually: ignition off;
  `--force-recover` only for a unit that is powered and stuck after an interrupted update).

### Interrupted updates

If an update is interrupted (cable, laptop, Ctrl-C, a failed check), **read what the tool says about
the unit's state** and run the same command again: the unit is normally left in update mode with the
new firmware not started, and the tool resumes. Do not switch the unit off in between unless the
message says to. If the USB bridge itself was left without firmware, the next run repairs the bridge
and stops; the run after that is an ordinary update.

The one thing nobody can recover from by USB is a processor being reset or losing power while it
rewrites its own bootloader. FT Manager has the same exposure. Those rewrites only happen if the
unit's bootloaders are older than the ones in the file. The tool

- announces the phase ("do not switch off"),
- never repeats the request that starts such a rewrite unless the processor proves that it never
  started, and never writes an image again once its rewrite program was started,
- resets nothing during the first 25 seconds after it first sees a unit, and keeps asking all three
  processors whether a rewrite is under way (one may still be running from a run that was stopped a
  moment ago, behind a firmware that answers normally).

### Maps

Older firmware has four or five map slots, current firmware three. FT Manager deals with that before
it updates: it saves every slot as an `.ftm` file and, if the map in use is in slot 4 or 5, moves it
into one of the first three. `ftflash` cannot rewrite maps. It saves a raw copy of the whole settings
memory instead (not a format FT Manager opens), and

- refuses to update while the map in use is in slot 4 or 5: copy it to slot 1, 2 or 3 on the unit
  and select it there first;
- warns that maps stored in slots 4 and 5 will not be selectable afterwards;
- if a unit with more than three slots does not report which one is in use, refuses until you have
  checked on its screen and say so with `--active-map-checked`.

## What is in a firmware file

A `.ftfw` is a .NET-serialized object wrapped in AES with a password that is built into FT Manager;
`ftflash` opens it the same way. Inside are the images, one per processor (engine computer, display,
USB bridge), plus small "bootloader updater" programs and one display image per language. The image
bytes themselves are scrambled for the processor's own bootloader. Nobody outside the ECU can read
them, and nothing needs to: they are passed on untouched, exactly as FT Manager does.

## What is and is not verified

Verified by running FuelTech's own code (a harness runs the unmodified `FTManager_USB.dll` and
`FTManager_Bll.dll` on .NET against a fake device). That harness (`tools/oracle`), its recordings
(`tests/golden`) and the tests that compare with them (`tests/test_conformance.py`,
`tests/test_sim_with_fueltech_code.py` and others) need FuelTech's files, so they are kept in a
private lab, out of this repository:

- **Every request** `ftflash` sends is byte-identical, USB transfer by USB transfer, to what
  FuelTech's code sends for the same operation, including retries after lost or refused requests
  (34 recorded scenarios).
- **Decoding what the unit says**: status, bootloader identity, bridge status, and the map slot in
  use for all 15 layouts of the real-time packet that FT Manager 5.72 knows, each compared with
  FuelTech's decoder.
- **Reading firmware files**: identical to FuelTech's loader for all 14 files shipped with FT Manager
  5.72 (every field, and hashes of every data block).
- **Writing test firmware files**: the synthetic files the tests here write
  (`tests/support/firmware.py`) are byte-identical to what FuelTech's own serializer and cipher
  write from the same description.
- **The simulator speaks the protocol**: FuelTech's code can enter update mode, write and verify
  images and restart the virtual unit, and reads the map slot in use from its real-time packets.

The tests in this repository check the same code without FuelTech's files: against standard check
values, packets and replies built by hand from the documented layouts, and those synthetic files.

Verified only against the simulator and by reading FuelTech's decompiled updater:

- **The order of operations** (which image when, boot-pin changes, waits, checks). The original is
  obfuscated user-interface code that cannot be run here; it was translated by hand
  (`docs/UPDATE-SEQUENCE.md`; the excerpts of FuelTech's code it cites as `reference/NN`, and
  `tools/reverse/proxymap.py` that makes them, are kept in a private lab, out of this repository).
  Tests pin the resulting request order and check that the update can be resumed after a pulled
  cable at any point without damage. Section 7 of that document lists every place where `ftflash`
  deliberately does something else than FT Manager.
- **Behaviour when things go wrong.** Independent reviews compared the result with the original and
  then tried to break it: lost and late answers, pulled cables, power cuts, a firmware that is slow
  to start, bootloader rewrites left running by an earlier run. Each problem they could demonstrate
  on the simulator is now a test (`tests/test_updater_state.py`, `tests/test_updater_faults.py`).

Not verified, because it needs the real unit:

- That the real ECU has the USB layout FT Manager's driver file describes. `probe` checks this before
  sending anything.
- Timing, and everything about how real bootloaders behave. The simulator is a model built from what
  FT Manager expects; where real behaviour is unknown it is marked `ASSUMPTION` in `ftflash/sim/ecu.py`.
- Whether the real firmware sends its real-time packets (the source of "which map slot is in use")
  without being asked. FT Manager never asks for them, so it should; `probe` shows whether it does.
- The update itself. The first run on a real unit is the first real test.

A sensible first contact: `probe`, then `backup`, then `probe` with the file, and read the output
before deciding on `update`. If you can borrow a Windows machine, FT Manager remains the supported
way to recover a unit that is stuck in update mode.

Not supported: FT450, FT500, FT600 (refused, their paths were not rehearsed) and the modules on the
CAN network (NanoPRO, injector drivers and so on), which FT Manager updates through the ECU with a
different set of commands.

## Layout

```
bin/ftflash            launcher
ftflash/               the tool
  packet.py crc.py     USB packet framing
  device.py            one method per request FT Manager's updater makes
  bootmap.py model.py  flash geometry, decoding of the unit's replies
  ftfw.py nrbf.py      firmware file reader
  updater.py           the update procedure and its safety checks
  usb.py               real USB link (libusb), trace logging
  sim/                 the virtual ECU and its text view
  cli.py               commands
tests/                 run:  python3 -I -m unittest discover -s tests -t .
tests/support/         a scripted fake device, and the writer of the tests' firmware files
docs/                  the update sequence as FT Manager runs it, and where ftflash differs
```
