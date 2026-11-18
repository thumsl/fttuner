# fttune

The backend and page of fttuner: a FuelTech ECU's tune, live data, logs, scope and dash in the browser, and the
same data for AI agents over MCP. Python standard library only; the page is plain HTML, CSS and JavaScript
modules, with no framework and no build step. Not made or approved by FuelTech.

Installation for each system: [../docs/INSTALL.md](../docs/INSTALL.md).

## Start it

```sh
./bin/fttune --demo            # a simulated ECU with a sample map and a made-up engine
./bin/fttune --map FILE.ftm    # a tune file on its own: tables and settings, no live data
./bin/fttune                   # the ECU on the USB cable, picked up as soon as it answers
```

Without a file, `--demo` holds FT Manager's sample tune (map format 172) as FT Manager would send it to an ECU of
map format 182, so the simulated ECU has settings as well as tables. It serves the page at `http://127.0.0.1:8765`
and opens it. `--logs FOLDER` sets the folder of log files,
`--port N` the port, `--no-browser` keeps the browser shut, `--prefs FILE` sets where preferences are kept, and
`--allow-writes` unlocks writing to a real ECU (see [Writing to an ECU](#writing-to-an-ecu)).
`--demo --share` answers requests from elsewhere, so the simulator can be shown through a tunnel
(`cloudflared tunnel --url http://127.0.0.1:8765`); shared, preferences are kept only while it runs and the logs read
out of your ECU are not offered. Without `--share`, and always for a real ECU or a map file, only this computer is answered.

Each start opens one more tab. Tabs from earlier starts keep working with the new run: a tab not on show
holds no connection to fttune and resumes its live values when looked at (a browser keeps only six
connections to fttune across all its tabs). After updating fttune, reload such a tab: it still runs the old
page.

One program at a time can hold the ECU's USB connection; a second one is refused and says so. The server
listens on 127.0.0.1 only. It refuses requests addressed to another host name, or sent by a page from another
origin, so a website open in your browser cannot reach the ECU. Programs on this computer can, the MCP server
among them.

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
  with the tune as it is gets greyed out, and says what it waits for. FT Manager's help text is folded at the
  bottom. It is FuelTech's wording, not checked. The page's tables are drawn under the blocks. One of them is
  the table being worked on (a thin ring), and a press on another selects it without changing anything.
- **Search** (⌘K or Ctrl+K, or /): pages, tables, settings, live values, logs, views and the menu. It searches
  names, FT Manager's internal names (`nodeInjFastDecayPulse`, `Config/FastInjDeltaMaxTps_0`, a channel's key),
  where things are, and FT Manager's help texts. Name matches rank highest and help-text matches lowest, and
  typos are tolerated. The best dozen come first, with "Show all" for the rest.
- **Languages**: English, Spanish and Brazilian Portuguese, following the computer's language unless the
  preferences choose one. FT Manager's own words use FT Manager's translations. Ours are in `fttune/web/lang/`
  and override FT Manager's where it is wrong. The agent tools stay in English.
- **A table** is shown as a coloured grid, lines, or a turning 3D surface. The grid can sit beside a chart, and
  a ring marks where the engine is right now. One-row tables are drawn as curves. "Swap axes" turns the table,
  and "Read again" re-reads it from the ECU.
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
- **Tune files**: *Open tune file…* (⌘O, or drop a `.ftm`). With an ECU connected, the file is shown in place of
  the ECU's tune until you go back. *Save tune file…* (⌘S) downloads the result as a new `.ftm`; the opened
  file is never changed.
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
  ticked ones listed first. Every ticked channel stays in view. Drag a channel in the list to move its strip,
  onto another channel to draw both in one strip (one scale where they share a unit, each its own where not), up
  among those shown to show it, out of them to stop; ⊕ draws it in the strip of its kind (each cylinder's EGT,
  spark, injection). A channel resting at 0 (a correction) is filled where it is off 0. *Views* keeps the
  channels shown, strips and all, under a name; the next log opens with what the last showed. Drag to move,
  scroll or `+` `−` to zoom around the pointer, Shift-drag to pick a stretch, `←` `→`, `0`, Home and End. The
  strip of the whole log underneath frames the part shown. **Cuts** combines every cause that cut the engine
  on one strip, with how long and how hard each cut, and for the safe mode, the event that set it off. *Save
  log file…* saves the log byte for byte, under its name.
- **Scope**: the ECU's oscilloscope on its crank and cam inputs, moved about like a log. It reports teeth,
  gaps and rpm per turn. Live values pause during a capture. On a real ECU it needs `--allow-writes`, and the
  first capture must be taken with the engine stopped.
- **Dash**: full-screen gauges in six designs. Three are plain; three are drawn after the 1992–95 Civic, the
  S2000 and the air-cooled 911 (no badges). Keys: `1`–`6` choose the design, `F` goes full screen, ↑ ↓ move the
  shift point, Escape leaves. The rev scale comes from the main fuel table. It warns of nothing but the shift
  point.
- **Preferences** (kept in `prefs.json`): list and change what is off, let an agent change the tune whenever
  an ECU is connected, the agent's step size, starred live values, and the language.

## Writing to an ECU

A real ECU is only read unless fttune was started with `--allow-writes`.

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
  the sample tune is made somewhat wrong for it, so a run can be watched converging. It measures nothing.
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

## For agents

`bin/fttune-mcp` is an MCP server (stdio) that questions the running app; setup is in
[../docs/INSTALL.md](../docs/INSTALL.md#ai-agents-mcp).

- **Read**: `status`, `search`, `list_tables`, `read_table`, `list_pages`, `read_page` (the tune as FT Manager's
  screens group it, with what is in use and what is off), `list_features`, `read_feature`, `find_settings`
  (`fresh` re-reads the ECU), `live_values`, `sample_live`, `list_channels`, `watch_channels`, `list_logs`,
  `read_log` (with `cuts`), `log_readings`, `list_ecu_logs`, `fetch_ecu_log`, `edit_status`.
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

fttune does its work with its own code and never runs FuelTech's. FuelTech's code is what the generators in
`tools/` read (`gen_layout.py N`: how map format N keeps a tune's settings; `gen_logdecode.py`: logs read out of an
ECU; `gen_tidy.py`: FT Manager's starting tables; see [INSTALL](../docs/INSTALL.md#ft-managers-data-made-once)),
and what the tests compare with (`tools/yardstick.py`, skipped where dotnet and the harness are missing).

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
  harness has no stand-in that answers command 528. FT Manager's own order of the parameters there (built from its
  table menu, the audit's section 1) is not copied: fttune writes what differs in `WriteAdjust`'s order.
- **Refused, with the reason**: any other map format (`gen_layout.py N` makes its layout; 133, 135, 172 and 173
  did not pass), sending to format 127 (FT Manager's own write fails there), older tune files, a tune for another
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
midway; saving a log file; the agent's log tools; the settings pages and what is "off".
Nothing fttune showed has been compared with the ECU's own screen. Compare a few live values and one table with
it before trusting anything.

Where nothing more is known, fttune assumes, and these are the assumptions:

- the simulated ECU's behaviour, where nothing says what a real one does;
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
ECU's log memory or starting and stopping its recording; sending a slot's backup back; alarms on the dash.

## Inside

```
bin/fttune, bin/fttune-mcp      launchers
fttune/catalog.py               channels, tables, names, menu groups (from data/*.json)
fttune/screens.py               FT Manager's menu, screens and rules applied to the tune: the list, a page, what is off
fttune/features.py              our rules where FT Manager's don't reach (bank B, simple mode)
fttune/finding.py               search and ranking
fttune/i18n.py                  languages: ours (web/lang/) over FT Manager's (data/texts.json)
fttune/tables.py, mapfile.py    tables on the wire and in .ftm files
fttune/edit.py                  changes to a tune file, the multi-cell tools, undo
fttune/link.py, unit.py         the USB conversation (framing and USB from ../flasher)
fttune/onunit.py                changing the tune an ECU runs; the agent's limits
fttune/autotune.py              Autotune: readings to corrections, no I/O of its own; the session runs it
fttune/sending.py               a tune and an ECU: reading it out, a setting's bytes, sending and rehearsing
fttune/layout.py                a map format's settings as an ECU's bytes and back (data/layout_N.json)
fttune/tidy.py                  what FT Manager does to a tune on loading a file, before a write, after a read
fttune/logdecode.py             a log in an ECU's memory made into an FT Manager log file
fttune/logmemory.py             the logs in an ECU's memory
fttune/demo.py, demolog.py      the simulated ECU and its log memory
fttune/session.py, server.py    what is open; the local web server and its JSON API
fttune/nrbf.py, logfile.py      .NET binary format; FT Manager log files and their cuts
fttune/scope.py                 the ECU's oscilloscope
fttune/agent.py, mcp_server.py  the agent tools
fttune/prefs.py                 preferences (prefs.json)
fttune/web/                     the page (UI.md: the rules it holds to)
tools/                          generators for data/*.json, ui_look.py, shoot.mjs (drives the page in headless Chrome),
                                yardstick.py (FuelTech's code, for tests to compare with)
journal/, backups/, logs/, notes/   written while running, per ECU (not in git)
```

The page's modules: `app.js` (start, routing, the live loop), `core.js`, `i18n.js`, `connection.js`,
`tables.js`, `pages.js`, `editing.js`, `charts.js`, `dialogs.js`, `menu.js`, `sending.js`, `live.js`,
`autotune.js`, `logs.js`, `ecu-logs.js`, `scope.js`, `timeline.js` (what Scope and Logs share), `search.js`,
`tips.js`, and for the dash `dash.js`, `dash-kit.js`, `dash-designs.js`, `dash-cars.js`. A dash design draws on
two layers, the static one behind the moving one, so a frame redraws only needles and digits.

Bundled, not ours: the Michroma typeface (`web/fonts/`, SIL Open Font License 1.1) and a surface texture from
Poly Haven (`web/textures/`, CC0). The grid's colour scale is ColorBrewer's "Spectral".

## Tests

```sh
/usr/bin/python3 -I -B -m unittest discover -s tests -t .
uv run --no-project --python 3.14 --with "mcp>=2.3,<3" python -I -B -m unittest discover -s tests -t .   # with the MCP tests
```

No test touches this computer's USB: every ECU in them is the simulated one. The tests that compare with
FuelTech's code need dotnet and the built harness and are skipped without them (`FTORACLE_DIR` on an empty
folder makes it count as missing). The page has no automatic tests.

The simulated ECU holds what fttune's own encoder made, and a real one holds what its firmware keeps: where the
two differ, only a real ECU's bytes show it. `tools/record_ecu.py` records what the ECU on the cable gives for
every parameter of its slots, with their hashes (it only reads; fttune must not be running), into `logs/ecu/`,
which git ignores: a recording is its owner's data. `tests/test_recorded_ecu.py` reads every recording found
there as an ECU is read, compares with FuelTech's code, and changes settings, saves and sends on a simulated ECU
that holds those bytes. Without a recording it is skipped. Run it before landing a change to how an ECU's bytes
are read, compared or written.
It is checked by driving it in headless Chrome with `tools/shoot.mjs` (see `UI.md`). With eight tabs open in
one browser, only the one on show took live values in, and every one was answered.
