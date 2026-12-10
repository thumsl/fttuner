# fttune

The backend and page of fttuner: a FuelTech ECU's tune, live data, logs, scope and dash in the browser, and the
same data for AI agents over MCP. Python standard library only; the page is plain HTML, CSS and JavaScript
modules, with no framework and no build step. Not made or approved by FuelTech.

Installation for each system: [../docs/INSTALL.md](../docs/INSTALL.md). Most people install the app (Windows,
macOS, Linux): fttune in the background with an icon in the tray, started at login and updated with a click
(see [The app](#the-app)).

## Start it

```sh
./bin/fttune --demo            # a simulated ECU with fttune's demo tune and a made-up engine
./bin/fttune --map FILE.ftm    # a tune file on its own: tables and settings, no live data
./bin/fttune                   # the ECU on the USB cable, picked up as soon as it answers
```

Without a file, `--demo` holds fttune's own demo tune (`fttune/data/demo.ftm`): an FT550's tune of map format 182, so
the simulated ECU has settings as well as tables, and tables worked out for a made-up naturally aspirated
six-cylinder. A script kept in a private lab, out of this repository, makes it, with fttune's own encoder. It serves
the page at `http://127.0.0.1:8765` and opens it. `--logs FOLDER` shows a folder's log files beside those read out of
an ECU, `--port N` sets the port, `--no-browser` keeps the browser shut, `--prefs FILE` sets where preferences are
kept, and `--allow-writes` unlocks writing to a real ECU (see [Writing to an ECU](#writing-to-an-ecu)).
`--demo --share` answers requests from elsewhere, so the simulator can be shown through a tunnel
(`cloudflared tunnel --url http://127.0.0.1:8765`); shared, preferences are kept only while it runs and the logs read
out of your ECU are not offered. Without `--share`, and always for a real ECU or a map file, only this computer is answered.

The same page is served from the web at https://tuner.thums.com.br (`deploy/`, built again on every push to main).
Opened there, it uses the fttune running on the computer it is opened on, at `http://127.0.0.1:8765`
(for one started with `--port N`, its port is set under *Advanced* on the card shown while fttune does not
answer, or `?port=N` in the address), so fttune still has to be running there; it then works as the page
fttune serves itself. A page from the web that is newer than the fttune behind it says so, as a tab left open over an
update does.

Each start opens one more tab. Tabs from earlier starts keep working with the new run: a tab not on show
holds no connection to fttune and resumes its live values when looked at (a browser keeps only six
connections to fttune across all its tabs). After updating fttune, reload such a tab: it still runs the old
page.

One program at a time can hold the ECU's USB connection; a second one is refused and says so. The server
listens on 127.0.0.1 only. It refuses requests addressed to another host name, or sent by a page from another
origin than its own and https://tuner.thums.com.br (`SITES` in `fttune/server.py`), so a website open in your
browser cannot reach the ECU. Programs on this computer can, the MCP server among them.

## The app

`bin/fttune-app` (`fttune/app.py`) is fttune with an icon in the tray (`fttune/tray.py`, drawn by pystray): the
icon is greyed while no ECU answers, and its menu says what is connected and offers *Open fttuner* (the page at
tuner.thums.com.br), *Allow writing to the ECU*, *Start at login*, *Update to fttune X* and *Quit*. A second start
opens the page and leaves; started at login (`--background`) it opens nothing. It takes fttune's own options.

Installed, it is built from `packaging/`: PyInstaller makes the Windows app (an Inno Setup installer for the user
alone, carrying libusb and libusbK so that the ECU is reached on FT Manager's own driver) and the Mac app (menu bar
only, with libusb); the Linux .deb and .rpm run the system's Python, with its PyGObject for the tray, and set a udev
rule. The build writes how it was installed into `fttune/installed_by`; with that file, fttune keeps what it writes
in the user's data folder instead of the tuner folder (`fttune/places.py`) and starts at login from its first start
(`fttune/autostart.py`).

**Updates** (`fttune/updates.py`): fttune, the app or not, asks GitHub for the repository's latest release a few
seconds after it starts and every six hours, sending nothing but its version (`--no-update-check` stops it), and
`/api/state` says what it found (`version`, `update`). The page's note says when a newer one is out, with *Update
now*; the icon's menu too. Update now (`POST /api/update`) downloads the release's file for how this fttune was
installed, checks it against the release's `SHA256SUMS`, and hands over: the Windows installer runs silently, a
Mac's app is replaced, a Linux package is installed through pkexec. fttune then stops, and the new one starts once
it is gone (`--after PID`). Refused while Autotune runs, a tune is being sent, a log is read out or a capture is
taken. Run from the repository, the note says to `git pull`. A release is a tag `vX.Y.Z` made by
`tools/release.py`; `.github/workflows/release.yml` builds and publishes it.

## The page

- **Top bar**: what is connected (real ECU, simulated, file, nothing), its firmware, the map slot in use, and
  twelve engine values. Beside the logo is the menu: files, changes, the ECU, preferences. "N changes not saved"
  opens the list of changes, each with its value before and after, plus undo, put back and save. "Agent on"
  opens the agent's panel.
- **The list**: every table and settings page of the tune, under our headings (Main, Fuel, Ignition, Idle,
  Engine, Boost, …). The entries come from FT Manager's own menu, but there are fewer of them. A feature's
  settings and tables are one page, and small features set up together share a page ("Fans and pumps",
  "Starting", …; `TOGETHER` in `fttune/screens.py`). Pages stay short: a table over 100 cells, a feature with
  more than six small tables, and a combined page over 40 fields or six tables are listed separately again.
- **What is off**: FT Manager shows an entry only when the tune uses it (the ignition table by MAP or by TPS,
  never both; a feature's pages only while it is on). fttune applies the same rules, read from FT Manager's
  program, and leaves what is off out of the list and the search. Features are switched on under **Map
  options**. In the preferences, what is off can be listed (greyed, tagged "off") and allowed to change.
- **A settings page** follows FT Manager's own screen: its blocks, labels and units. Switches, number boxes
  (Enter or leaving the box sends the value), and button rows for choices. A field FT Manager would not allow
  with the tune as it is gets greyed out, and says what it waits for. Its help is folded at the bottom: fttune's
  own, written from what FT Manager's program and screens show. The page's tables are drawn under the blocks. One of them is
  the table being worked on (a thin ring), and a press on another selects it without changing anything.
- **Search** (⌘K or Ctrl+K, or /): pages, tables, settings, live values, logs, views and the menu. It searches
  names, FT Manager's internal names (`nodeInjFastDecayPulse`, `Config/FastInjDeltaMaxTps_0`, a channel's key),
  where things are, and the help texts. Name matches rank highest and help-text matches lowest, and
  typos are tolerated. The best dozen come first, with "Show all" for the rest.
- **Languages**: English, Spanish and Brazilian Portuguese, following the computer's language unless the
  preferences choose one. FT Manager's own words use FT Manager's translations. Ours are in `fttune/web/lang/`
  and override FT Manager's where it is wrong. The agent tools stay in English.
- **A table** is shown as a coloured grid, lines, or a turning 3D surface. The grid can sit beside a chart, and
  a ring marks where the engine is right now: on the main tables, and on every other table whose rows and columns
  FT Manager's own data says are engine speed, MAP or TPS. One-row tables are drawn as curves. "Swap axes" turns the
  table, and "Read again" re-reads it from the ECU.
- **Editing cells**: double-click a cell, or drag to select several. Shift-click selects a block, ⌘/Ctrl-click
  adds or drops a cell, a heading selects its line, ⌘A selects all. Then:

  | key | action |
  |---|---|
  | `I` | interpolate the region from its four corners (a single line: between its ends) |
  | `V`, `H` | interpolate each column, or each row, between its outermost selected cells |
  | `S` | smooth towards the neighbouring cells |
  | `=` `+` `-` `*` | set, add, subtract, multiply by the number typed |
  | ⌘Z / Ctrl+Z | undo the latest change |

  Interpolation follows the real axis values. Either every selected cell changes or, if one would not fit, none
  does. A value the ECU cannot hold is refused or rounded to the nearest one it can.
- **Tune files**: *Open tune file…* (⌘O, or drop a `.ftm`). With an ECU connected, or waited for, the file is shown
  in place of the ECU's tune until you go back, and an ECU that turns up meanwhile is picked up as ever. *Save tune
  file…* downloads the tune on show as a `.ftm`, whatever it is: a file that is open, changed or not (the opened
  file itself is never changed), the ECU's own tune as it is now, or the tune kept while the ECU is away. ⌘S does
  the same, but with the ECU's own tune on show it saves the changes to the ECU. *Compare with the ECU…* holds an
  open file against the ECU's tune (see [The tune while the ECU is away](#the-tune-while-the-ecu-is-away)).
- **Autotune**: the main fuel table as a heat map that fills in as [Autotune](#autotune) corrects it. One layer at a
  time, keys `1`–`4`: *Changed* (how far this run moved each cell), *Error* (each cell's mean error now),
  *Coverage* (seconds of readings) and *Table* (the values). Warm is fuel added or lean, cool is fuel removed or
  rich. A ring marks where the engine is, a dashed ring where the reading on the sensor belongs, a hollow cell a
  proposal. A row of eight marks says which conditions for learning hold; under the map, lambda against target
  over the last 30 s. Space starts and stops, `S` opens the settings, Enter writes the proposals. While it runs,
  the top bar says "Autotune N" on every view.
- **Live data**: everything the ECU sends, each with its range and the last twelve seconds as a line. The top
  bar's values come first, then starred ones, then the rest. "Add channels" asks the ECU for more than the
  default 47.
- **Logs**: `.ftml` files from the folder, from *Open log file…*, or dropped on the page, under the tab *This
  computer*; with an ECU connected, the tab *ECU* lists the logs in its own memory (see
  [below](#reading-the-logs-an-ecu-keeps)). A log is renamed with ✎ beside its name, F2 or a double-click: its
  file is renamed. A log opens whole, with its channels stacked over one time axis, each in its own colour, the
  ticked ones listed first: a row ticked keeps its place while the pointer is on it, so that a channel can be
  shown and hidden again where it is, and goes up once the pointer leaves it. Every ticked channel stays in view.
  Under **Computed** are channels worked out from the log's (see [below](#computed-channels-and-the-power-estimate)):
  FT Manager's math channels, the power estimate (*⚙ Estimate* in that heading, or ⚙ on any of its rows: fuel,
  compression ratio, BSFC, best timing, drivetrain loss) and channels of your own (*＋ A channel of your own*, the
  section's last row, *＋ New channel from a formula*). Drag a channel in the list to move its strip,
  onto another channel to draw both in one strip (one scale where they share a unit, each its own where not), up
  among those shown to show it, out of them to stop; ⊕ draws it in the strip of its kind (each cylinder's EGT,
  spark, injection). A channel resting at 0 (a correction) is filled where it is off 0. *Views* keeps the
  channels shown, strips and all, under a name; the next log opens with what the last showed. Drag to move,
  scroll or `+` `−` to zoom around the pointer, Shift-drag to pick a stretch, `←` `→`, `0`, Home and End. The
  strip of the whole log underneath frames the part shown. Each strip is scaled to the part shown and says its
  lowest and highest reading there: click one to put the cursor where it was, or click a strip to put it there;
  click the cursor or press Escape to take it away. While the cursor is in view, zooming keeps it in place
  instead of the pointer; with the pointer off the strips, each strip says its value at the cursor. **Cuts** combines every cause that cut the engine
  on one strip, with how long and how hard each cut, and for the safe mode, the event that set it off. *Save
  log file…* saves the log byte for byte, under its name. With the cursor put, `←` `→` move it (Shift: ten times as
  far). *Tune* (`T`) opens the tune beside the log: see [The tune beside a log](#the-tune-beside-a-log).
- **Scope**: the ECU's oscilloscope on its crank and cam inputs, moved about like a log. It reports teeth,
  gaps and rpm per turn. Live values pause during a capture. On a real ECU it needs `--allow-writes`, and the
  first capture must be taken with the engine stopped.
- **Diagnostics**: every input and output the ECU has in use, as the ECU itself says them several times a second:
  FT Manager's Diagnostic Panel. An input shows its wire (White 3), what it measures, the voltage on it, its
  reading where the ECU sends that channel, and whether the ECU takes it for sound (a warning mark, with what is
  wrong, where not). An output shows its wire (Blue, Gray, Yellow), what it does in FT Manager's words, whether
  its pin is on, and a fault its driver reports. *Test* switches an output on to try its wiring: see
  [Testing an output](#testing-an-output). With no ECU, it lists what the tune on show assigns.
- **Dash**: full-screen gauges in six designs. Three are plain; three are drawn after the 1992–95 Civic, the
  S2000 and the air-cooled 911 (no badges). Keys: `1`–`6` choose the design, `F` goes full screen, ↑ ↓ move the
  shift point, Escape leaves. The rev scale comes from the main fuel table. It warns of nothing but the shift
  point.
- **Preferences** (kept in `prefs.json`): list and change what is off, let an agent change the tune whenever
  an ECU is connected, the agent's step size, starred live values, and the language.
- **Units** (menu, *Units…*; also from the power estimate's settings): pressure (bar, psi, kPa), temperature (°C, °F), speed (km/h, mph), lambda (λ, or AFR
  with the fuel's stoichiometric ratio), power (kW, PS/cv, hp), torque (Nm, kgf·m, lb·ft), fuel flow (L/min, L/h,
  GPM, GPH, cc/min, lb/h; volumes by the fuel's density, or the tune's own where it sets one) and air flow (g/s,
  lb/min), FT Manager's choices for the ECU's screen, each a list of one width. Each is *Same as the ECU* until
  you choose: what the ECU's own screen is set to (its tune's measurement units); a log follows the tune it holds.
  With no ECU, or before its settings are read, that is not known, and values are shown as the ECU keeps them.
  Live data, logs, the top row and the dash show values in them;
  tables, settings, what is sent to the ECU and the agent tools stay in the ECU's units (bar, °C, km/h, λ,
  lb/h; the estimate's kW, Nm and g/s).

## Writing to an ECU

A real ECU is only read unless fttune was started with `--allow-writes`, or, in the app, *Allow writing to the ECU*
was chosen in its icon's menu (which asks first, and is off again at every start).

### Changing the tune it runs

With no tune file open, the tables and settings on show are the ECU's, and the same tools change them. Each
change goes to the ECU at once:

1. The table is read back as bytes. If it differs from what fttune last wrote (changed on the ECU's screen, or
   the ignition was cycled), nothing is written.
2. Only the changed cells' bytes are replaced.
3. The table goes to the ECU's **working memory**, which the engine runs on. Flash is not written.
4. It is read back and compared. A few tables come back in a form of the ECU's own (the acceleration pulse,
   table 48). For those, the change stands if every changed cell holds what was sent to within rounding;
   otherwise fttune puts back what was there.

Settings work the same way (numbers and switches; not yet those with named choices on the page). They are read
out of the ECU some seconds after it connects, and a change's bytes are worked out, by fttune's own code (see
[Our code and FuelTech's](#our-code-and-fueltechs)). A setting kept in two blocks is written to both, or to
neither; one fttune does not reproduce exactly (on format 182, the tuner's password) is shown with a fresh tune's
value and refused when changed. A table under a password, or one that repeats an axis
value, is left alone.

**Save to ECU** (top bar, ⌘S) writes each changed table or block of settings to flash and reads it back. It
does not wait for the engine to stop (the owner's choice: a FuelTech saves while running). *Put the ECU back as
it was* restores everything to what it held before the changes or the last save. Unsaved changes survive
closing fttune or a lost connection: fttune finds them in the journal and counts again those the ECU still
holds. Every change to a real ECU is logged in `journal/` (one file per ECU and day): what changed, who
changed it, when, before and after, and engine speed, MAP, throttle, lambda and temperature at that moment.

### The tune while the ECU is away

When the ECU goes away (the cable, the ignition), its tune stays on show as fttune last knew it: as it was read, with
every change made since. It can be changed further, tables and settings alike, as a tune file is. Those changes go to
a copy on this computer, not to an ECU, and the top row says so (*ECU away*, and *N changes for the ECU*). A setting
the ECU would not take is refused there and then.

- **Kept on disk**: a real ECU's copy is kept in `offline/`, per ECU and map slot (`<serial>-map<N>.ftm`, its tune
  as last known, and `.json`, what was changed since), so closing fttune loses nothing. fttune started with no ECU
  shows the tune of the ECU it saw last, with what was changed in it. A simulated ECU's copy lives only while fttune
  runs.
- **When the ECU is back** its tune is read, and held against the copy. What the copy has and the ECU has not is laid
  out, by itself, once: *changed here while it was away*; *lost by the ECU* (changed before that in its working
  memory, not saved, and gone with the ignition); *changed on the ECU meanwhile* (on its own screen, or by another
  program). The first two are ticked, the third is not: unticked, the ECU's own stands; ticked, what it held before
  is written back. With nothing in the first two there is nothing to ask, and the ECU's tune is simply on show again.
- **Write** makes each ticked difference the way any change to the ECU's tune is made: a table's cells in one write
  to its working memory, read back; a setting as a setting is changed. They are then changes like the rest: undo,
  *Put the ECU back as it was*, *Save to ECU*. What was not ticked is given up. A write the ECU does not take is
  said, and stays to be tried again. A real ECU started without `--allow-writes` is shown the differences and
  written nothing.
- ***Not now*** leaves the copy on show, with its changes, and *Write to the ECU…* in the top row. ***Take the ECU's
  tune*** gives the changes up. Until one or the other, Autotune and agents wait: what is on show is not what the
  ECU runs.
- A copy is of one ECU and one of its maps. Another ECU, or another map selected on it, shows its own tune; the copy
  stays on disk for when its own is back.
- **A tune file** is held against the ECU the same way, when asked (*Compare with the ECU…*): what differs is one
  group, to tick and write. The file stays open and is not changed. Only a file of the ECU's own map format (one
  fttune saved from it, say: a way back to an earlier state); a tune of another format is sent whole, with *Send*.
- On `--demo` the menu has *Unplug the simulated ECU*, *Plug the simulated ECU back in* and *Plug it back in,
  ignition cycled* (its working memory is then gone), to rehearse all of this.
- Not covered: tables whose rows or columns differ are named and not written cell by cell; agents cannot change the
  copy; nothing notices a change made on the ECU's screen while it stays connected (as before).

### An agent changing the tune

- Off at every start, and off again whenever the ECU went away. A person switches it on in the menu (*Let an
  agent change tables…*, which asks twice). The top bar then says so, and one click there stops it.
- Limits are set per level (*Agent limits*). *Careful*: 5 % per change and 25 % in total (ignition 1° and 5°).
  *Normal*, the default: 15 % and 60 % (3° and 10°). *Free*: no limit. For the main fuel and ignition tables
  the percentage is of the cell. For other tables it is of the table's largest value. The total counts from the
  last save. A larger change is refused before anything is sent.
- Settings: a number moves by the level's percentage, or by one step of its last digit if that is more.
  Switches are left alone at *Careful*.
- Working memory only. An agent cannot save to flash, send a tune or select a map, but it can take changes
  back. Its changes show on the page as they are made.

These limits bound how far a mistake goes. They don't make an agent a tuner: fttune does not check whether a
mixture or timing is safe for an engine.

### Autotune

Autotune moves the cells of the main fuel table (bank A, by MAP or by TPS, whichever the tune uses) until lambda
meets its target. It runs inside fttune on every live packet, page open or not, and writes to working memory like
any change to a table: a whole run is one step of undo, and nothing goes to flash. A person starts it on the
Autotune view, an agent once agents are switched on. How a reading becomes a correction (`fttune/autotune.py`):

1. The lambda read now was burnt a moment ago (the exhaust's travel and the sensor's delay, at most 2 s), so
   engine speed, load, target and the ECU's own correction are taken from then.
2. Nothing is learnt with the engine cold or stopped, in a fuel cut, outside the window set, with the throttle
   moving or just moved, with lambda outside its limits or no target, or while the engine crosses the table
   faster than the sensor follows.
3. The target is the ECU's live one, else its O2 closed loop target table (430 by MAP, 439 by TPS); a fixed
   lambda in the settings replaces both. The error, `ln((1 + correction/100) × lambda / target)`, counts the
   ECU's closed-loop correction too.
4. The four cells around that place share each reading. A cell with enough readings that agree moves by `gain` ×
   its mean error, at most `step_max` at a time and `total_max` in all, then waits until its new mixture reaches
   the sensor. Only the pulse above the injector dead time is scaled. With damping, a cell whose corrections
   reverse has its gain halved.
5. A cell whose lambda does not answer to two corrections (a misfire, a stuck sensor, a fuel supply at its end)
   is left alone and marked.
6. Under boost (above `boost_above`) fuel is only added, and a clearly lean reading adds it at once.
7. Unvisited cells within two of a measured one follow it by a share (`spread`), so the table keeps its shape.

The table itself is the integral: `gain` is the I of a PID. There is no P or D, because each correction waits
for the last to reach the sensor.

The settings are on the view, each with its tip; they are kept in `prefs.json` and take effect at once. A level
(*gentle*, *normal*, *fast*) sets gain, evidence, deadband and step together. Defaults: above 1,200 rpm and
70 °C, lambda believed from 0.60 to 1.30, 6 % a step and 25 % in all, at most one write a second, boost from
0.10 bar.

- **Propose only** writes nothing and needs no `--allow-writes`: proposals are hollow cells, and *Apply
  proposals* (Enter) writes them. **Put back** stops the run and gives every cell it changed what it held before.
- An agent's run is held to the agent's limits. An agent can stop a person's run but change nothing of it, and
  switching agents off stops an agent's run.
- A run stops, and says why, when the ECU goes away, another map slot is selected, a tune file is opened, the
  table is changed on the ECU's screen, or a write fails. On a real ECU, Start waits until the ECU's settings
  are read, since the dead time is one of them.
- A real ECU's run is kept next to its journal (`journal/<serial>-autotune.json`): a dropped cable or fttune
  closed loses none of it, and the next start takes it up, stopped. *Forget this run* deletes it. When the ECU
  comes back without the run's changes (switched off or restarted before a save: working memory is lost then),
  each cell that holds its start value again has the run's value proposed again, and *Apply proposals* writes
  them; a cell that holds anything else was changed meanwhile and keeps that. Nothing is written again by
  itself, and a run's changes outlast the ignition only once they are saved.
- On `--demo` the simulated engine's lambda follows its fuel table, with a delay and FuelTech's closed loop, and
  the tune it holds is made somewhat wrong for it, so a run can be watched converging. It measures nothing.
- Not covered: bank B's table (the closed loop corrects both banks alike, so a run converges through bank A's),
  the simple-mode fuel tables, ignition, learning the delay, keeping evidence over a restart, cell locks.

For the first run on a real ECU: *Propose only*, the engine warm, a window that leaves idle out (`rpm_min` above
idle), and a look at the proposals before applying any.

### Sending a tune file

*Send this tune to the ECU…* sends the open tune file, with its changes, into a map slot that is **not** in
use:

1. The tune is turned into a plan of write requests as FT Manager's own `Device.WriteAdjust` does: the file read
   as its loader reads it, tidied up and converted for the ECU's map format and racing class (what that changed
   is listed in the dialog), encoded in FT Manager's order, the slot's name last. For an ECU of map format 182 or
   above (the owner's FT550) the security settings' test block (16 bytes of block 856) is zeros, as FT Manager's
   own sending there writes it in a session where no tuner's password, enciphered tune or locked log was handled
   and no map was opened out of a log; below 182 it is the file's. The plan is refused
   unless every request goes to the chosen slot, none to the slot in use, and none changes which map is in use.
   It is also refused where FT Manager's send dialog refuses (the automatic gearbox on, for an ECU below format
   185), and where FT Manager's rules would give the idle actuator outputs that do something else: each is named,
   to be assigned by hand first. A tune locked to an ECU's serial number is not checked, as FT Manager compares
   the number enciphered with a key of its own.
2. What the chosen slot holds is read and saved to `backups/`, named after the ECU's serial number, before
   anything is written.
3. The write is opened. For an ECU of map format 182 or above the chosen slot's hashes are asked, thirty
   parameters to a request (command 528), and only the parameters whose hash is not the SHA-224 of the bytes to
   send are written, with the log channels' settings (460, 1116) and the slot's name always, as FT Manager does
   from 182 on. A hash of all zeros counts as "the same", and one the ECU gives none for is written, both as in FT
   Manager. Blocks the ECU keeps longer than the converter writes them (296 and 856 on the owner's FT550) never
   hash as what is sent, and are written every time, by FT Manager too. An ECU that refuses the request or answers
   none of it is written everything, and the result says so; below 182 everything is written, as `WriteAdjust`
   does. The result lists what was left out as the slot held it already.
4. The parameters are sent one by one, and each must be acknowledged. A parameter the firmware does not have is
   skipped, and so is a refusal of the security settings (856, error 11), as FT Manager does; the slot then keeps
   its own security settings. Any other refusal, or silence, stops everything, and the result says where.
5. Everything written is read back and compared, byte for byte.
6. The ECU keeps running its map. Only a slot that was just written and read back the same can be selected
   from the page, and that asks twice.

A running engine is refused, for sending and for selecting a map. **Rehearse** (no `--allow-writes` needed,
engine stopped) does everything but write. It also compares the tune with the map in use, parameter by
parameter, and warns when the target slot reads exactly like the map in use: settle why on the ECU's screen
before sending. For an ECU of map format 182 or above it also asks the slot's hashes (outside a write, where
FT Manager asks them inside one) and says how many parameters a sending would write and which it would leave out.
Rehearsed on the owner's FT550 on 16 November 2026 (reading only): its own tune, saved to a file, would be written
as 108 of 397 parameters to slot 2 and 222 to slot 3, which hold other tunes. Sent a second time to a slot that
holds it (a simulated ECU holding that FT550's recorded bytes), five are written: 296, 856, 460, 1116 and the name.

Sending has only run against the simulated ECU, hashes and all; command 528 has been asked of the real one only
outside a write, and never as part of a sending. For the first real one:

- keep the ECU's present tune as a `.ftm` somewhere safe, and a way to restore it with FT Manager on Windows.
  The file in `backups/` is a record; nothing sends it back yet;
- ignition on, engine stopped, healthy battery, a cable nobody will pull;
- run **Rehearse** for the slot first, and check that the ECU's screen shows the same map in use as the page;
- pick a slot whose contents you don't need, then restart with `--allow-writes` and send. Look at that map on
  the ECU's screen before selecting it.

### Testing an output

On the Diagnostics view, *Test* beside an output has the ECU switch it on, to try a new harness or to find a
fault: a fan or a pump relay, a solenoid, an injector, a coil. It is FT Manager's own test (the lightning bolt
of its outputs screen), asked the way FT Manager asks:

- one request (command 513 on parameter 207: the output's number and 500, read here as milliseconds), sent again
  every 240 ms for as long as the button is held, with the mouse or with Space. Nothing tells the ECU to stop: it
  stops when the requests stop coming. So letting go, leaving the view, fttune stopping and the cable falling out
  all end a test, within about half a second;
- nothing is asked when the output has no function, when it drives the motor of an electronic wastegate (FT
  Manager tests that with the wastegate's calibration), when the ECU is powered from USB alone, or when the
  engine has been started. fttune also wants the engine speed to read 0, and leaves alone the coils of an ECU
  that fires them through an FTSPARK (FT Manager tests those from another screen, which asks something else).

How the ECU drives an output during a test is its firmware's doing. The request has no pulse width and no dwell
in it and is the same for every kind of output, so nothing typed into fttune can hold a coil charged or an
injector open: that danger of a test screen is not in fttune's hands. What the firmware does is known here only
from FuelTech's own words: "The injectors will pulse when the test button is pressed" (its injectors' manual)
and "Added ignition output test (5 pulses)" (the notes of FT Manager 3.10). Neither was measured.

FT Manager's test asks nothing and has no limit. What fttune adds:

- testing is off until a person switches it on (*Test outputs*), after a sheet that says what a test does and
  what to know of each kind of output this ECU has: fuel pressure and injectors, a coil's heat and its spark, a
  starter that turns the engine, nitrous with the bottle open, what holds the car. It goes off again after ten
  minutes without a test, and when the ECU goes away;
- one output at a time, and a hold ends by itself: after 5 s for an injector, a coil or the starter, 3 s for
  nitrous, 10 s for what holds or moves the car, 30 s for pumps and 60 s for anything else. It then has to be
  let go of and pressed again. These numbers are fttune's, not FuelTech's (`HOLD_S` in `fttune/pins.py`);
- every test is written to the ECU's journal, with what the ECU said of the output meanwhile (its pin, its
  fault, its test flag);
- an agent reads the inputs and outputs (`inputs_outputs`) and has no tool to switch one on.

Other tuning programs were read for this: TunerStudio with MegaSquirt, Speeduino, rusEFI, Link's PCLink,
MaxxECU's MTune, ECUMaster's and Syvecs's. All refuse with the engine turning; injectors and coils are pulsed
and not held on, and where an output can be held the manual warns hardest; about half have a test mode to switch
on first; and their manuals warn of what the sheet warns of (fuel pressure while testing injectors, a coil left
charging, things that start to move). None says what becomes of a test when the computer goes away: here that
is the ECU's half second.

A real ECU needs `--allow-writes` for a test, as for everything that has it do something. **No test has run on a
real ECU.** For the first one, take an output that can do no harm (a fan, the shift light), press once, shortly,
and watch the output: its line in the journal then says whether the ECU showed the pin on and raised its test
flag.

## Reading the logs an ECU keeps

The ECU records logs into its own memory; fttune lists them and reads them out. It never erases that memory,
nor starts or stops a recording.

- **The list**: "Log 1", "Log 2", … as FT Manager names them, newest last (a log has no clock time). Each comes
  with its size, its share of the memory and the map slot it was recorded on. The list can be read with the
  engine running.
- **Reading one out**: the ECU is asked in pieces of 2048 bytes, and live values carry on in between. On a real
  ECU the engine must be stopped. fttune makes the log file itself (`fttune/logdecode.py`), with the tune of the
  map slot the log was recorded on, read from the ECU; that takes a few seconds. Logs of map formats before 134
  are laid out otherwise and refused. Where fttune already holds it,
  the log opens at once, and is made again once the fresh tune is in. Cancel (Escape) stops the read; nothing
  is kept of a stopped or failed read.
- **Where it goes**: from a real ECU into `logs/`, named `Log <N>, <date> <hour>h<minute> [<mark>].ftml` (when it
  was read out), with a line in the journal. The mark, which the page leaves out, is how the ECU's list knows a
  log was read out before: a log renamed keeps it, and reading it out again goes to that file. Files of before
  2026-11-18 (`<serial>-log<N>-<mark>.ftml`) are shown the same way. If the bytes cannot be made into a file, they are kept as `.bin`. From the simulated ECU nothing is
  written to disk. A log recorded on a password-locked tune cannot be read. fttune does not look at the ECU's
  own password.

## The tune beside a log

A log file carries the tune of the map it was recorded on. *Tune* (`T`) in the Logs view opens a panel beside the
strips, off until asked for, with a table of the tune and the engine's place on it (`fttune/logtune.py`):

- **Tables**: *Fuel*, *Ignition* and *Lambda target* (the main fuel and ignition tables and the O2 closed loop
  target table, those in use), and under *More…* every other table in use whose axes FT Manager's own data says are
  engine speed, MAP or TPS, where the log recorded them. FT Manager's kind of axis does not say which measured
  value a table by a temperature or a voltage is of ("Temperature" is one kind for the engine's and the air's). For
  nine one-row tables its program says it: its main window puts the live mark on the table of the menu entry on
  show from a measured value it names, entry by entry (`catalog.ENTRY_CHANNELS`, read there by hand). Those are
  offered too: the fuel and the timing compensation by engine temperature and by air temperature, the engine-start
  fuel and timing and the prime pulse by engine temperature, and the battery voltage compensation of the primary
  and the secondary injectors. A table it reads no value for (the coil's dwell by voltage, the post-start
  enrichment, the idle's by temperature) is not, whatever its name says.
- **Where the engine was**: a ring at the moment looked at (the pointer on a strip, else the cursor), a thin line for
  its path over the part of the log on show, and under the table the place in the table's own units, what the table
  gives there (between its four cells) and, for the three main tables, what the ECU recorded of the same thing:
  the injection time, the ignition timing, the lambda target. *Coverage* (`2`) shows the seconds spent nearest to
  each cell in the part on show.
- **Which tune**: the table of the tune on show (the ECU's, the copy kept while it is away, a tune file), where it
  has the rows and columns of the log's own; a cell that held something else when the log was recorded has a
  corner mark, and says both. Otherwise the log's own tune is shown, and *Open this log's tune* makes it the tune
  on show, as a tune file.
- **A cell**: cells are chosen as on the Tables view's grid (a press, a drag or Shift for a block, ⌘ or Ctrl to add
  or let go of one, a heading for its row or column, the corner for all; then the arrow keys), and every strip marks
  the stretches in which the engine was in what is chosen. A cell says what it holds: the figures shrink to fit, and
  only a cell too small for them shows its colour alone. The line between the strips and the panel is dragged to give
  either more room (70 % for the panel at first).
- **Changing it**: on *Table* (`1`) the map is a table to work on. Under it are the Tables view's own tools, with
  their keys (interpolate `I` `V` `H`, smooth `S`, set `=`, add `+`, subtract `-`, multiply `*` with the number typed,
  undo ⌘Z), a double press on a cell types a number into it, and a cell changed and not saved marks its number. What
  they change is the tune on show, as in the Tables view: an ECU's working memory at once where its tune is on show.
  A press on the map gives it the keys (a quiet ring), so that `+` `-` and the arrows are the table's; a press on the
  strips, or Escape, gives them back to the log. Where the table shown is the log's own and not the tune on show's,
  the tools are greyed and say so, beside *Open this log's tune*.

**What the log says the fuel table should hold** (*Error*, `3`, and *Suggested*, `4`, on the Fuel table) is Autotune
after the drive: the log's readings are fed to Autotune's own controller, with Autotune's own settings (*Settings*,
`S`: the window of engine speed and load, the least temperature, the lambda believed, the gain and the most a cell
moves), and what it would give each cell is what is suggested. So the rules are [Autotune's](#autotune): the sensor's
delay, the ECU's own closed-loop correction counted in the error, only the pulse above the dead time scaled, fuel
only added under boost, cells without readings following those around them (drawn dashed). Over a log three things
differ:

1. The ECU notes in a log what cut the engine and when it adds fuel the table does not hold (acceleration and
   post-start enrichment). Readings taken then, and until the engine has settled again, are left out. Live, Autotune
   can only tell from the throttle.
2. Every reading is of one and the same table, so a cell's evidence does not fade and a cell is moved once, by the
   gain's share of its mean error. Reading the next log after applying is the next step.
3. From the whole log, or only from the part on show.

Two checks come first. **The sensor**: a lambda outside what can be believed for most of the log, or one that does
not move at all, measures nothing, and nothing is suggested. **The tune**: a log read out of an ECU carries the tune
as it was when the log was read out, not when it was recorded. Where the lambda target the ECU recorded does not
follow the tune's own target table, the tune was changed in between, and the panel says that what is suggested may
not fit. (A change to the fuel table alone between the drive and the read-out does not show this way.)

**The battery**: the tune's *Battery voltage compensation - Primary* table holds a time, in ms, for each battery
voltage (that its columns are the battery's voltage is FT Manager's program's own word, above). On the one real log
looked at for it, the injection time recorded less what the fuel table and the O2 correction give stays within
about 0.05 ms of that table between 13 and 16 V (a few dozen readings: a look, not a measurement of the ECU).
Readings taken with the battery
at a voltage that table does not cover (under its first or over its last) are left out: what a pulse is made of there
is not the fuel table's doing, and a wrong mixture need not be its fault. The panel says how much of the log that is,
and *Count them* counts them all the same (kept in the browser), still saying so. Inside the table's voltages nothing
of the battery is looked at: a compensation that is wrong there shows as an error of the cells read at that voltage,
larger where the pulse is short, and is not told apart from the fuel table's own.

**A cell changed since the log** (the tune on show holds something else there than the log ran on: after *Apply*, or
by hand) is suggested for what it holds now. Its readings are taken as they would be with that much fuel
(`autotune.Tuner.holds_now`), and what it is given is still the gain's share of the error the log read, counted from
what it held then: so applying twice from one log changes nothing the second time, a smaller gain takes nothing back
that a larger one put in, a larger gain asks for the difference, and a cell given more than its readings ask for has
some of it taken off. A cell carried from its neighbours is only ever moved further the way it was changed. *Error*
shows such a cell's error as it would read now, and the line under the map says what it was in the log.

*Apply* (Enter) writes the suggestions, or only those of the cells chosen, into the tune on show as any change to
it: to the ECU's working memory when the ECU's own tune is on show, to the copy while it is away, to a tune file's
changes. Where the tune on show is not this log's (another, or none), *Apply* says "to this log's tune": it opens the
log's own tune as a tune file and puts them there. Nothing is changed before that. A suggestion that takes fuel off a
cell with boost is counted in a line of its own before applying.

Not covered: bank B, the simple-mode tables, ignition; advice on acceleration enrichment or idle (the log says when
each acts, and how much fuel the enrichment adds); several logs together; working out the battery compensation
itself (it takes the same cells read at different voltages).

## Computed channels and the power estimate

Beside what the ECU recorded, a log offers channels worked out from it (`fttune/computed.py`), listed under
**Computed** and seen by the agent tools too. They are worked out when a log is opened, and again when their
settings change. Where one has no number (lambda not read, a division by 0), its line has a gap.

- **FT Manager's math channels**, worked out as its own code does (`DataloggerFile.Create_*_MathChannel`), with
  its numbers and names: *Base fuel pressure (differential)*, fuel pressure less MAP on MAP's clock (both are
  relative to the atmosphere); *Fuel Flow Total*, banks A and B; *EGT average*, readings of 3,276.7 °C and up
  left out; *Speed difference*, traction less reference wheel; *Distance*, from the wheel speed, 0 at the log's
  zero. Each where the log has what it is made of and did not record it itself.
- **Lambda error**: (λ / target − 1) × 100 %; above 0 is lean.
- **What the tune's tables give** (*From the tune*, folded until asked for; each is called *Tune: …*): a channel
  for every table of the log's own tune the log can be followed on (the tables [the tune beside a log](#the-tune-beside-a-log)
  offers): the table read between its cells where the engine was, and past either end of an axis what it holds at
  that end. So the compensations can be looked at beside what was recorded: the battery voltage compensation in ms,
  the fuel compensation by engine temperature in %, the timing compensation by air temperature in degrees. FT
  Manager's logs have no channel for those; of what the ECU adds they record the O2 correction and the acceleration
  enrichment and decay, and note when the acceleration, decay and post-start enrichments act. A channel of this kind
  is the table's own value, not what the ECU did with it: how the ECU puts its corrections together is not read from
  anywhere. It is worked out when first looked at (a tune has many tables), and a formula may use it:
  `[Primary injection time] - [Tune: Main fuel table A (by MAP)]`.
- **Channels of your own**: *＋ New channel from a formula*, the last row under Computed. A channel is written between brackets by its name in any language or its
  key: `[Fuel pressure] - [MAP]`, `max([EGT Cyl #01], [EGT Cyl #02]) - min([EGT Cyl #01], [EGT Cyl #02])`. Then
  `+ - * / ^`, round brackets, comparisons and `and` `or` `not` (1 or 0), `abs min max avg sqrt log exp round`
  and `if(condition, then, else)`. A formula may use the computed channels listed before it. The log's channels
  are offered as a name is typed after `[`, and what the formula gives over the log on show is said as it is
  typed. It is worked out on the clock of its fastest channel; the others are read in between on the straight
  line from one reading to the next (a switch holds its reading). A formula is read by our own parser (Python's
  `ast`: numbers, channels, signs and those functions, nothing else), never run as code. Kept in `prefs.json`;
  ✎ on its row changes or deletes one.

### The power estimate

Eight channels: *Estimated crank power*, *Estimated wheel power*, *Estimated crank torque*, *Crank power at best
mixture and timing* (what the same air would make with both at their best: the gap to crank power is what they
cost), *Estimated air flow*, *Power lost to mixture*, *Power lost to timing* and *Best timing* (the timing the
estimate takes as best; dragged onto *Ignition timing*, the two share a strip). Each reading:

1. **Fuel**: the ECU's own fuel flow (lb/h; `FuelFlowBankA/B`, or `FlowBankA/B` in older logs; else the bank's
   total injector flow in the tune times its duty cycle), less the share of each pulse that is the injectors'
   dead time: × (pulse − dead time) / pulse, with the tune's *Primary injectors deadtime*. The ECU's fuel flow
   counts the whole pulse: in a log of the FT550 it follows total flow × duty cycle at every load.
2. **Air**: fuel × stoichiometric ratio × λ (the wideband: *O2 Closed Loop*, else *O2 General*; outside 0.5 to
   1.6 it measures nothing, and the estimate has a gap). This is the air the engine took in, boost, cams, VTEC
   and volumetric efficiency all in it, as far as the injector flow and dead time in the tune are right.
3. **Power** = fuel × (λ / λ_best) / BSFC × mixture(λ) × timing(Δθ), in hp.
   - fuel × λ / λ_best is the fuel this air takes at the best-power mixture: fuel the air cannot burn makes no
     power. At λ_best and best timing this is FuelTech's own estimate, fuel flow / BSFC (FT Manager's help for
     the engine setup), with the dead time left out.
   - mixture(λ): 1 at λ_best; richer, 1 − 1.33 (λ_best − λ)², 3 % less at 0.15 richer; leaner, down to 3.5 %
     less at λ 1; leaner still, as λ^−0.85 (fuel-limited). The usual shape of power against mixture at full
     throttle: most power about 10 to 15 % rich of stoichiometric, a flat top, a steeper fall lean.
   - timing(Δθ), Δθ = best timing − ignition timing: 1 − 0.0004 Δθ², 4 % less at 10° and 16 % at 20°. Torque
     models take torque as a quadratic of the timing about its best (MBT). Timing past the best costs nothing
     here: the best is a setting, and past it lies knock, which the estimate cannot see.
   - best timing = (the setting at full load − its drop per bar × boost) × (0.7 + 0.3 × min(1, (rpm − 1000) /
     3000)): less with boost, and less below 4,000 rpm, where the burn takes fewer crank degrees.
4. **BSFC**, when none is set: 1 / (η × heating value × λ_best), with η = 0.62 × (1 − CR^−0.3), the Otto
   cycle's efficiency at γ 1.3 times the share a real engine at full load keeps (heat lost to the walls, the
   burn's length, friction and pumping). At compression 9.5, η is 30 %: E100 0.88 lb/hp·h, E85 0.79, gasoline
   0.51, methanol 1.25. FT Manager's help gives 0.80 to 0.95 for ethanol in a turbocharged engine and 0.40 to
   0.50 for gasoline in an aspirated one, at the mixtures they run. A BSFC from a dyno run is the one setting
   that scales everything.
5. **Torque** = power / (2π × rpm / 60). **Wheel power** = crank power × (1 − drivetrain loss). They are kept in
   kW and Nm (as FuelTech's own *Estimated power* and *Estimated torque* are), air flow in g/s, and shown in the
   units chosen (see *Units* above).

The fuels are FT Manager's (`Config/FuelType`, the tune's by default), with E85: stoichiometric ratio, heating
value (MJ/kg), λ_best, best timing at full load and its drop per bar: gasoline 14.7, 43.4, 0.88, 30°, 6°;
race gasoline 14.6, 43.0, 0.88, 30°, 6°; E85 9.8, 29.2, 0.84, 32°, 6°; ethanol 9.0, 26.8, 0.82, 32°, 6°;
methanol 6.45, 19.9, 0.78, 34°, 6°. Per kilogram of air each releases about 3 MJ, so what the estimate rests on
is the air. At best mixture and timing it gives about 9 crank hp per lb/min of air, close to the turbo makers'
rule of 10 to 11.

Not in it, because a log does not say: knock, the wideband's delay (a fast change of load lags), injector flow at
another fuel pressure than its rating, a dead time moving with the battery's voltage, friction growing with rpm
(it is in the BSFC as one figure), exhaust back pressure. It has not been held against a dyno: the BSFC is
where a dyno's figure goes.

Sources: J. B. Heywood, *Internal Combustion Engine Fundamentals* (1988): efficiency against compression ratio
and mixture, MBT timing. L. Eriksson, L. Nielsen, *Modeling and Control of Engines and Drivelines* (2014), §7.9,
and J. Park, S. Choi, "Engine indicated torque estimation of a naturally aspired gasoline engine", *IJAT*
(2019), eq. 1 to 4: torque from fuel, heating value, efficiency and engine speed; fuel from air and lambda. R.
Stone, *Introduction to Internal Combustion Engines*: the maximum of power against mixture is flat. Garrett
Motion, "How to select a turbo, part 2": W_a = HP × A/F × BSFC / 60, 10 to 11 hp per lb/min. US patent
11,085,378: torque as a quadratic of ignition timing about MBT. FT Manager's help for its BSFC.

## A report to fttuner's developer

For an ECU that does not connect, or something that failed, on a computer we have no access to (an FT450, say): the
page offers *Send a report* in the top row while no ECU is found on USB and after fttune met a failure it did not
offer one for yet, and always in the menu; the card shown while fttune does not answer has it under Advanced. What
it holds comes from `/api/report` (`fttune/report.py`):

- every device on the USB bus as the system lists it (vendor and product, bus and ports; nothing is opened), and
  the libusb in use;
- fttune's version, how it was installed, the system and Python;
- what the ECU said of itself (its answer to "who are you" in bytes too, the serial number's 17 written `xx`), the
  problem on show, and why its settings could not be read;
- the latest 50 distinct failures since fttune started, each with how often and when: an ECU found and not taken
  up (it does not open, answers nothing, or as a product fttune does not know), a settings read, a sending, a log
  read out of the ECU, a capture, an answer of 500 or more to the page, a request fttune's own code failed on. No ECU
  on the bus at all is waiting, not a failure;
- the last 64 KB of the installed app's `fttuner.log`.

The person's home folder is written `~` and the ECU's serial number `<serial>` in every text; no tune goes in it.
The page adds the browser and what it allows, and the person's note, shows all of it, and sends it only when *Send*
is pressed, to `https://tuner.thums.com.br/report` (`deploy/report/collector.py`: at most 512 KB, ten an hour from
one address, a thousand kept; reading them needs its password). *Copy* gives the same text to send by hand.
fttune itself sends nothing anywhere.

## For agents

`bin/fttune-mcp` is an MCP server (stdio) that questions the running app; setup is in
[../docs/INSTALL.md](../docs/INSTALL.md#ai-agents-mcp).

- **Read**: `status`, `search`, `list_tables`, `read_table`, `list_pages`, `read_page` (the tune as FT Manager's
  screens group it, with what is in use and what is off), `list_features`, `read_feature`, `find_settings`
  (`fresh` re-reads the ECU), `live_values`, `sample_live`, `list_channels`, `watch_channels`, `list_logs`,
  `read_log` (with `cuts`, and the channels worked out from the log: `computed` and `about` say what each is),
  `log_readings`, `list_ecu_logs`, `fetch_ecu_log`, `edit_status`, `inputs_outputs` (the ECU's inputs and outputs
  as it says them: voltages, what is on, faults. No tool switches an output on).
- **Auto-tune**: an [Autotune](#autotune) run through `autotune_status` (where it stands, its proposals, why it
  stopped), `autotune_start`, `autotune_configure`, `autotune_apply`, `autotune_put_back` (these need the agent
  switched on, like the change tools) and `autotune_stop` (stops any run, and never waits for a host's question).
  By hand: `live_on_table` (where on a main table the engine ran in the last seconds, and what lambda, its target
  and its correction read in each cell) and `log_on_table` (the same from a log), followed by `change_table`.
- **Change** (marked destructive, so a host that asks before such tools will ask): `change_table` (set, add,
  subtract, multiply, interpolate or smooth, by cell or by an rpm and load range), `change_setting`,
  `undo_change`, `put_back_changes`. They do nothing until a person has switched the agent on, and then only
  within its limits. A table that is off is refused unless the preferences allow it.
- **Scope**: `scope` (up to 5 s at 1,000–500,000 samples a second; needs `--allow-writes` and the agent on) and
  `scope_window`.
- **Notes**: `read_notes` and `add_note` carry what one session learned about a car to the next, in a file per
  ECU in `notes/`. The server's instructions tell every session to read it first.

`--url` or `$FTTUNE_URL` points the server at an app on another port.

## Our code and FuelTech's

fttune does its work with its own code and never runs FuelTech's. FuelTech's code is what the generators of
`fttune/data` read (how each map format keeps a tune's settings, how a log read out of an ECU is made into a file, FT
Manager's starting tables, its screens, names and words), and what fttune's own code is checked against. The
generators and those checks are kept in a private lab, out of this repository; what the generators made is
committed in `fttune/data`, and nothing here needs FuelTech's files.

- **Covered**: the settings of map formats 127, 156, 157, 168, 182 and 189, whose layouts passed every check
  against FuelTech's converter (`fttune/layout.py`); FT Manager's own conduct around it (`fttune/tidy.py`) for
  tune files of file versions 123 to 137, before any write, and after a read from format 172 on. So an ECU's
  tune is read from formats 182 and 189 today. A tune read out of the simulated ECU holds every setting and table
  FuelTech's own `ReadAdjust` makes of it, but the serial number (enciphered by FT Manager with a key of its own)
  and `SW_Version`. Of 84 sendings (fourteen tunes for FT500, FT550 and FT600; formats 127 to 189; variations 0,
  401, 601, 700, 800), the 69 fttune plans are byte for byte FT Manager's own `WriteAdjust`, but for one thing
  allowed and nothing else: for formats 182 and 189 the 16 bytes of the security settings' test block are zeros
  in ours, as FT Manager's sending from 182 on writes them (`AdjustManager`, where the send begins). `WriteAdjust`
  is the routine FT Manager sends with below format 182. From 182 on it asks the ECU's hashes and writes only what
  differs, with the same bytes, and so does fttune now (`sending.carry_out`); which parameters that leaves out is
  FT Manager's rule copied from its code (the simulated ECU's tests), not compared with FT Manager running, as the
  harness that runs FuelTech's code for the checks has no stand-in that answers command 528. FT Manager's own order
  of the parameters there (built from its table menu) is not copied: fttune writes what differs in `WriteAdjust`'s
  order.
- **Refused, with the reason**: any other map format (the layouts of 133, 135, 172 and 173 did not pass their
  checks), sending to format 127 (FT Manager's own write fails there), older tune files, a tune for another
  kind of ECU, a tune lacking settings its format keeps, a table lacking a cell for an ECU below format 157 (FT
  Manager's converter stops there), a tune file with a digital input set to RisingPeriod or FallingPeriod
  (FuelTech's loader cannot read it), what FT Manager's send dialog refuses, an idle actuator FT Manager's rules
  would give outputs in use, and a value that does not fit its field. That last on purpose: the
  comparisons ran FuelTech's code on modern .NET on a Mac, which turns an out-of-range number into the nearest
  limit where FT Manager on Windows may wrap it, so fttune imitates neither.
- **Not checked**: a tune locked to an ECU's serial number. FT Manager compares the number enciphered with a key
  of its own, which fttune does not hold, so it is left to FT Manager.

## What has run on a real ECU

One FT550 (firmware 5.31, map format 182, three map slots):

- **14 November 2026**: recognised; reported the map slot in use; sent live values twenty times a second. A
  rehearsal read all 397 parameters of another slot (different from the slot in use in 106: the slots are kept
  apart) and found no table under a password. Eleven changes to the main fuel table (three from the page, eight
  by an agent) went to working memory and read back the same, engine stopped. That evening three tables were
  saved to flash with the engine idling (about 920 rpm) and read back the same. One setting (`IdlePID_KD`) was
  changed, read back, and outlasted a save. Table 48 turned out to be kept in a form of the ECU's own (see step
  4 above).
- **15 November 2026**: four logs were read out of its memory from the page, engine stopped (27 KB to 3 MB, 14 to
  57 s each).

- **16 November 2026**, the first day with fttune's own code doing the settings' work, ignition off and the ECU on
  USB power, reading only. The settings' read failed at first: this firmware keeps block 296 four bytes and block
  856 ten bytes longer than FT Manager's converter for map format 182 writes them. Read as the converter reads
  them (its own fields, nothing after), each of the three slots is, as a tune, what FuelTech's own `ReadAdjust`
  makes of the same bytes (but for the colour FT Manager makes up at random for a log channel it has no settings
  of). The 396 parameters of a slot are read in 3 to 5 s (7 ms a request, none answered late); in fttune the
  settings are known 5 s after it connects. A log of 1 MB was read out in 20 s, and is the file FuelTech's code
  makes of the same bytes. Command 528 was asked for the first time: 28 bytes of SHA-224 for each parameter, all
  396 in 1.7 s. In the slots not in use every hash is that of the bytes a read gives. In the slot in use three are
  not (inputs 13 and 14, the datalogger): a read gives the ECU's working copy there, and the hash is of the tune
  as it was sent. For the two inputs it is exactly the hash of what fttune's own rules and encoder make of the
  tune (FT Manager's 5 where the working copy has 5000), so fttune reproduces what FT Manager wrote there. A hash
  is therefore used for what a sending writes, and never as a check that what was read is current. A sending was
  rehearsed with the hashes (see "Sending a tune file").

- **17 November 2026**, 00:20 to 00:56, the owner's session with an agent, as the ECU's journal has it: 19 changes
  to settings by the agent, all in block 283 (the trigger's levels, idle's limits and gains), each written to
  working memory and read back the same; block 283 and three tables saved to flash and read back; 15 changes to
  tables by the agent and one from the page; Autotune made 9 changes to the main fuel table with the engine
  idling; five scope captures, three by the agent and two from the page. The journal says that these ran, not
  whether what Autotune and the scope showed was right.
- **17 November 2026**, 22:47 to 22:54, a drive with Autotune writing: 97 writes, 157 cells of the main fuel
  table changed (45 from readings, 116 carried). The USB link dropped at 22:54
  (4,224 rpm, full throttle; the run stopped for want of live values). When it was back at 22:57, engine
  stopped, the ECU held none of the run's changes: table 42 was as before the run. Whether the ignition was off
  meanwhile is not recorded. At 23:39, after fttune was started again, the run was taken up from disk with its 157
  cells proposed again; Apply proposals wrote them in one write, engine stopped, and table 42 was saved to flash.

The entries before 16 November ran with FuelTech's code doing the settings' work; those from 16 November on with
fttune's own. Sending a tune has only run on simulated ECUs, one of which holds the bytes recorded from this
FT550 (`tests/test_recorded_ecu.py`).

Not yet on a real ECU: sending a tune file; what an ignition cycle does to unsaved changes; stopping a log read
midway; saving a log file; the agent's log tools; the settings pages and what is "off"; the installed app on any
system (on Windows, libusb reaching the ECU through libusbK on FT Manager's driver; on a Mac, the libusb it carries);
the tune kept while the ECU is away and the writing of its differences when it is back (each write is the
working-memory write of any change, which has run; the rest only on the simulated ECU); *Save tune file…* of an ECU's
own tune, and whether FT Manager itself opens such a file (fttune opens it again; nothing else was tried). What a log
says the fuel table should hold was worked out over two logs read out of the FT550 (88 s and 161 s: 91 and 72 cells
with its owner's settings) and applied to nothing on the car: the numbers are not checked against the engine.
The Diagnostics view and the testing of an output have run on the simulated ECU alone: which layout of the
real-time packet a real ECU sends, whether the inputs' voltages and the outputs' states read right, and everything
a real ECU does with a test (see [Testing an output](#testing-an-output)).
Nothing fttune showed has been compared with the ECU's own screen. Compare a few live values and one table with
it before trusting anything.

Where nothing more is known, fttune assumes, and these are the assumptions:

- the simulated ECU's behaviour, where nothing says what a real one does;
- that the 500 FT Manager sends with the test of an output is milliseconds, and that an ECU stops a test by itself
  when no more is asked: FT Manager's code never asks it to stop, and holds a test by asking again every 240 ms;
- how a FuelTech applies its closed-loop correction to a pulse (to all of it, or to the part above the dead time):
  Autotune's error rests on it. It is taken from FT Manager's help text on the dead time, not measured;
- which scope channel is the crank input and which the cam;
- for about forty tables FT Manager only shows as fields, the units are kept by hand, each noting where on FT
  Manager's screen it came from (`_TABLE_UNITS`, `_TABLE_NAMES` in `fttune/catalog.py`). The pump shot rows
  (20, 80) are taken as engine temperature in °C, the line lock's pressures as psi, and one row of the
  Pro-Nitrous RPM window as the upper one;
- on the Cuts strip, a cut held only in a log's first reading is left out. Two of four real logs that began with
  the engine running showed one, which is not understood. A safe-mode cut is attributed to the alert event logged
  in the reading where it begins, as seen in one real log;
- 79 tables still carry FuelTech's internal names, and 13 of FT Manager's screens could not be placed.

Not built yet: what FT Manager's screens do beyond showing and enabling (a tick that sets another tick);
noticing a change made on the ECU's screen without re-reading; password-locked parts of a tune; erasing the
ECU's log memory or starting and stopping its recording; sending a slot's backup back; alarms on the dash; advice
from a log on acceleration enrichment or idle; following a table whose axis is a temperature or a voltage.

## Inside

```
bin/fttune, bin/fttune-mcp      launchers (bin/fttune-app: the app)
fttune/catalog.py               channels, tables, names, menu groups (from data/*.json)
fttune/screens.py               FT Manager's menu, screens and rules applied to the tune: the list, a page, what is off
fttune/features.py              our rules where FT Manager's don't reach (bank B, simple mode)
fttune/finding.py               search and ranking
fttune/i18n.py                  languages: ours (web/lang/) over FT Manager's (data/texts.json)
fttune/tables.py, mapfile.py    tables on the wire and in .ftm files
fttune/edit.py                  changes to a tune file, the multi-cell tools, undo
fttune/link.py, unit.py         the USB conversation (framing and USB from ../flasher)
fttune/onunit.py                changing the tune an ECU runs; the agent's limits
fttune/offline.py               an ECU's tune kept while the ECU is away, and what sets two tunes apart
fttune/autotune.py              Autotune: readings to corrections, no I/O of its own; the session runs it
fttune/sending.py               a tune and an ECU: reading it out, a setting's bytes, sending and rehearsing
fttune/layout.py                a map format's settings as an ECU's bytes and back (data/layout_N.json)
fttune/tidy.py                  what FT Manager does to a tune on loading a file, before a write, after a read
fttune/logdecode.py             a log in an ECU's memory made into an FT Manager log file
fttune/logmemory.py             the logs in an ECU's memory
fttune/demo.py, demolog.py      the simulated ECU and its log memory
fttune/session.py, server.py    what is open; the local web server and its JSON API
fttune/nrbf.py, logfile.py      .NET binary format; FT Manager log files and their cuts
fttune/computed.py              channels worked out from a log's: FT Manager's math, the power estimate, formulas
fttune/logtune.py               a log laid over its tune: the engine's place on a table, what it says of the fuel table
fttune/scope.py                 the ECU's oscilloscope
fttune/pins.py                  the ECU's inputs and outputs as it says them, and the testing of an output
fttune/agent.py, mcp_server.py  the agent tools
fttune/prefs.py                 preferences (prefs.json)
fttune/app.py, tray.py          the app: fttune with an icon in the tray, and its menu
fttune/updates.py               a newer release: asking GitHub, downloading, checking, handing over
fttune/places.py, autostart.py  how fttune was installed, where it then keeps its files, starting at login
fttune/desktop.py               the system's message boxes, language and browser, for the app
fttune/report.py                a report to fttuner's developer: USB devices, versions, the failures met
deploy/, deploy/report/         the page as served from the web; the service that keeps the reports sent
fttune/web/                     the page (UI.md: the rules it holds to)
fttune/data/                    what was read out of FT Manager (made in a private lab), and demo.ftm, the demo tune
tools/                          shoot.mjs (drives the page in headless Chrome), record_ecu.py, release.py
packaging/                      the app's builds: PyInstaller (Windows, Mac), Inno Setup, .deb and .rpm, icons
journal/, backups/, logs/, notes/, offline/   written while running, per ECU (not in git)
```

The page's modules: `app.js` (start, routing, the live loop), `core.js`, `i18n.js`, `connection.js`,
`tables.js`, `pages.js`, `editing.js`, `charts.js`, `dialogs.js`, `differences.js` (what sets the tune on show apart
from the ECU's, and writing it), `menu.js`, `sending.js`, `live.js`,
`autotune.js`, `logs.js`, `tune-panel.js` (the tune beside a log), `send-report.js` (a report to fttuner's developer), `computed.js` (a formula's sheet and the estimate's), `ecu-logs.js`, `scope.js`, `io.js` (the inputs and outputs, and an output held on), `timeline.js` (what Scope and Logs share), `search.js`, `update.js` (a newer fttune, and the app's downloads),
`tips.js`, and for the dash `dash.js`, `dash-kit.js`, `dash-designs.js`, `dash-cars.js`. A dash design draws on
two layers, the static one behind the moving one, so a frame redraws only needles and digits.

Bundled, not ours: the Inter and Michroma typefaces (`web/fonts/`, SIL Open Font License 1.1) and a surface texture from
Poly Haven (`web/textures/`, CC0). The grid's colour scale is ColorBrewer's "Spectral".

## Tests

```sh
/usr/bin/python3 -I -B -m unittest discover -s tests -t .
uv run --no-project --python 3.14 --with "mcp>=2.3,<3" python -I -B -m unittest discover -s tests -t .   # with the MCP tests
```

No test touches this computer's USB: every ECU in them is the simulated one. They need nothing of FuelTech's: their
tune is the demo tune (`tests/current.py`), and their logs are the simulated ECU's, made into files by fttune's own
code. The checks against FuelTech's code and files are kept in a private lab, out of this repository. The page has no
automatic tests.

The simulated ECU holds what fttune's own encoder made, and a real one holds what its firmware keeps: where the
two differ, only a real ECU's bytes show it. `tools/record_ecu.py` records what the ECU on the cable gives for
every parameter of its slots, with their hashes (it only reads; fttune must not be running), into `logs/ecu/`,
which git ignores: a recording is its owner's data. `tests/test_recorded_ecu.py` reads every recording found there
as an ECU is read, and changes settings, saves and sends on a simulated ECU that holds those bytes. Without a
recording it is skipped. Run it before landing a change to how an ECU's bytes are read, compared or written.
It is checked by driving it in headless Chrome with `tools/shoot.mjs` (see `UI.md`). With eight tabs open in
one browser, only the one on show took live values in, and every one was answered.
