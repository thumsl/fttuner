# fttune — a FuelTech tune, live values and logs on a Mac

A local app with a web page for looking at what is in a FuelTech ECU: the tables of its tune, the
engine's live values, and FT Manager log files, with a dash of gauges to leave running full screen.
It also offers the same data to AI agents (MCP).

A tune *file* can be changed (switches, numbers, table cells) and saved as a new file. Towards a real
unit it only reads, unless it is started with `--allow-writes`. Then the tables of the tune the unit
runs can be changed while it runs ("Changing the tune a unit runs"), by hand or by an agent within
limits, and a tune file can be sent into a map slot that is not in use ("Sending a tune to a unit").
It is not made or approved by FuelTech. It has been used on one real ECU so far, for a few changes to one
table with the engine stopped: **most of what writes has never been tried on a real unit**. See "What is
checked, and what is not".

Needs macOS and the system Python 3 (no packages). The real USB link needs libusb
(`brew install libusb`); the agent tools need [uv](https://docs.astral.sh/uv/).

## Start it

```sh
cd ~/personal/ftmanager/tuner
./bin/fttune --demo            # no ECU needed: a simulated unit with a sample map and a made-up engine
./bin/fttune --map FILE.ftm    # a map file on its own: tables, no live values
./bin/fttune                   # the ECU on the USB cable (picked up as soon as it answers)
```

It prints an address (`http://127.0.0.1:8765`) and opens it in the browser. Ctrl-C stops it.
`--logs FOLDER` chooses the folder of log files to list (default: FT Manager's sample logs),
`--port N` another port, `--no-browser` keeps the browser shut. `--allow-writes` unlocks writing to a
real unit: changing the tune it runs, and sending it a tune file. Read those two sections before using it.

Only one program can hold the ECU's USB interface. A second `./bin/fttune` (or FT Manager in a virtual
machine) started while one is connected is refused by the system and says so.

The page is served on this computer only (127.0.0.1). A request that calls this computer by another name,
or that the browser says was sent by a page from somewhere else, is refused, so a web page open in your
browser cannot reach the unit through fttune. Programs on this computer can: the agent tools do.

## The page

- **Top bar, always in view**: what is connected (a real unit, a simulated one, a file, nothing), its
  firmware, which map slot is in use, and twelve engine values. With a tune file open it names the file.
  The button beside the name is the menu: open a tune or a log file, save, check, undo, discard,
  send a tune to the unit.
  Changes that are not saved yet are counted there too.
- **Tables**: every table of the tune, grouped the way FT Manager's menu groups them (Injection,
  Ignition, Other Functions, Drag Race Features, …) into features such as "Active traction control",
  the six main fuel and ignition tables first. A feature the tune has switched off, and a table the
  tune does not use, is greyed, tagged "off" and listed last; nothing is hidden. Menus and features
  only fold. A feature that has settings gets a "Settings" entry: its page, with those settings as the
  tune stores them and its tables. FT Manager's own help text for a feature is folded away at the bottom
  of that page and of each of its tables; it is FuelTech's wording and not checked.
- **Search** (⌘K, Ctrl+K or /) looks through tables, features, settings, live values, logs and those
  help texts at once. "extra" and "off" work as search words there and in the filters.
- **A table** can be shown as a grid coloured by value (cool colours for low, hot for high), as lines
  (one per row) or as a 3D surface that turns when dragged. The grid and one of the two charts can be
  shown side by side. In all of them a ring marks where the engine is right now. The grid always shares
  the width it has between its columns: a table with many columns gets smaller numbers (down to 6.5 px)
  before it scrolls sideways. The list on the left can be dragged wider. One-row tables are drawn as
  curves; with a tune file open, the points of such a curve can be dragged up and down. "Read again"
  re-reads from the unit; "Swap axes" turns the table.
- **Changing a tune file**: when a tune file is being browsed, its on/off settings are switches, numbers
  can be clicked and typed over, and a table cell is changed by double-clicking it. A value the unit
  could not hold is refused; a cell is kept at the nearest value it can hold. Changed numbers are
  underlined. "Save tune file…" in the menu (⌘S) downloads the result as a new `.ftm`; the file you
  opened is never changed. "Check with FuelTech's code" has FuelTech's own loader read the changed tune
  and reports what a unit would be sent differently and whether FT Manager's own tidying-up before a
  write would alter anything. Settings with named choices cannot be changed yet.
- **Several cells at once**: drag over cells to choose them; Shift-click takes the block from the last
  cell pressed, ⌘-click or Ctrl-click adds or drops one, a row or column heading takes its whole line,
  ⌘A all of them, Escape none. The bar over the grid then works on the chosen cells, each with its key:

  | key | what it does |
  |---|---|
  | `I` | interpolate over the chosen region from the cells at its four corners (one row or column: a straight line between its ends) |
  | `V`, `H` | interpolate vertically or horizontally: in each column, or row, a straight line between its outermost chosen cells |
  | `S` | smooth: each cell moves towards the cells above, below, left and right of it |
  | `=` `+` `-` `*` | set, add, subtract, multiply: type the number, then Enter |
  | ⌘Z / Ctrl+Z | take the latest change back (any change, one at a time) |

  Interpolation measures along the table's real axis values, so unevenly spaced breakpoints give the
  right slope. Either every chosen cell is changed or, if one result would not fit, none.
- **Open tune file…** in the menu (⌘O, or drop a `.ftm` on the page) browses any tune. With a unit
  connected it is shown in place of the unit's tune until you go back (the top row says so and has the
  way back); live values carry on.
- **Live data**: everything the unit is sending, each with its range since the page was opened and
  the last twelve seconds as a small line. "Add channels" asks the unit for more than the 47 values
  FT Manager always asks for. Values FT Manager's own display list leaves out are tagged "extra".
- **Logs**: FT Manager log files (`.ftml`). Pick one from the folder, use "Open log file…" in the menu,
  or drop files on the page. Tick channels to stack them over one time axis; drag across to zoom, double-click
  for the whole log, "The run" for the stretch FT Manager shows first.
- **Dash**: the live values as gauges over the whole window, to leave running on a laptop or a screen in
  the car. Six designs: three plain ones (Sweep, Race, Minimal) and three drawn after instrument clusters
  people know by heart, from photographs of the real ones: the 1992 to 1995 Civic's ("EG"), the S2000's
  digital one ("AP1") and the five dials of the air-cooled 911. Those three follow the look and carry no
  maker's badge; what a tuner wants to see and those clusters never showed (lambda, boost, timing) stands
  where the odometer, the fuel gauge or the clock was. Keys: `1` to `6` choose the design, `F` full
  screen, arrow up and down move the shift point (kept in the browser), Escape leaves. The tachometer's
  scale and red line come from the tune's main fuel table. The controls disappear when the mouse rests,
  and the screen is kept awake. The dash shows what the unit sends and nothing else: it does not know the
  tune's own alert settings, so it warns of nothing but the shift point you set.

## Changing the tune a unit runs

With no tune file open, the tables on show are the unit's own, and the same tools work on them: double-click
a cell, choose several and use the bar over the grid, drag the points of a curve, ⌘Z. Each change goes to
the unit at once, the way FT Manager's own screens send one while connected:

1. The table is read from the unit as bytes. If it is not what fttune last wrote there (changed on the
   unit's own screen, or the ignition was cycled), nothing is written and what fttune remembered of its
   changes to that table is dropped.
2. The two bytes of each changed cell are replaced in those bytes; nothing else in them is touched.
3. The table goes to the unit's **working memory** (FT Manager's `Device.WriteRam`), which the engine runs
   on. The unit's flash is not written.
4. The table is read back and compared. Most tables come back byte for byte. Some the unit keeps in a form
   of its own and gives back what it makes of them (the acceleration pulse, table 48, on an FT550): then the
   change stands if every cell that was changed holds what was sent, to within the unit's rounding (0.5 % or
   two counts), what is shown is what the unit holds, and a cell the unit moved along is listed with the
   others. If a changed cell does not hold what was sent, fttune puts back what was there and says which
   cells the unit holds differently.

The top row counts the changes that are on the unit and not saved, and has a **Save to unit** button beside
the count (also ⌘S, and in the menu): each changed table or block of settings is written to flash with the
request a tune write uses, and read back. It does not wait for the engine to stop (the owner's decision: a
FuelTech saves while it runs). The menu has **Put the unit back as it was** (everything changed gets back
what it held before the changes, or when they were last saved) and undo. A table the unit keeps under a
password, and a table that repeats an axis value, is left alone. Every change to a real unit is written to
`journal/` (one file per unit and day): what, who, when, each cell or setting before and after, and engine
speed, MAP, throttle, lambda and temperature at that moment.

**Settings** of the unit's tune (numbers and switches; not yet those with named choices) are changed the same
way, on a feature's page. They are not worked out by fttune: some seconds after a unit connects, FT Manager's
own `Device.ReadAdjust` reads the whole tune out of it (through a stand-in: fttune itself asks the unit for
each parameter, nothing FuelTech's code sends reaches the unit, and the tuner's password is never asked
for), which is what the page then shows as the unit's settings. To change one, FuelTech's own code encodes
the tune before and after; the bytes that differ (one or two, in one block of settings) are put into the
block as the unit holds it now, and the block goes to working memory and is read back. If the unit does not
hold what was expected there (the setting was changed on its own screen), nothing is written and the
settings are read again. A setting the unit keeps in two blocks is written in both, or in neither. This needs dotnet and the built harness; without them only tables can be changed.

For a real unit all of this is locked unless fttune was started with `--allow-writes`. On one real FT550
(firmware 5.31) changes to tables were taken into working memory and read back the same on 14 November 2026,
with the engine stopped: that much is known. Not tried on a real unit yet: saving (the write to flash),
changing a setting, anything with the engine running, and whether switching the ignition off drops what was
not saved (the simulated unit does, because that is what FuelTech's code suggests). So the first time: with
the engine stopped, change one setting by one step, look at it on the unit's own screen, and save.

### An agent changing tables

The agent tools (see "For agents") can make the same changes, with more in their way:

- It is off at every start, and off again whenever the unit was away. A person switches it on in the menu
  (**Let an agent change tables…**, which asks twice); the top row then says so, and one click there stops it.
- Any table of the tune. (The app can keep an agent to tables that are named when it is switched on; the
  menu does not offer that yet.)
- How far it may move things is a level, set in the menu (**Agent limits**, one click to the next):
  *Careful* 5 % a change and 25 % in all (ignition 1° and 5°), *Normal* 15 % and 60 % (3° and 10°; the
  default), *Free* no limit. For the main fuel and ignition tables the percent is of the cell itself; for
  every other table it is of the table's largest value, so that a table of small numbers (injector dead
  time) can be moved at all. "In all" counts from what the table held before the changes or when they were
  last saved. A larger change is refused before anything is sent.
- Settings too: a number moves by the level's percent of itself at a time, or by one step of its last digit
  if that is more; switches are left alone at the careful level.
- In working memory only. An agent cannot save a change to flash, send a tune or select a map; it can take
  changes back. Its changes show on the page as they are made, in the same list as yours.

These limits bound how far a mistake goes; they do not make an agent a tuner. Whether a mixture or a
timing value is safe for an engine is not something fttune checks.

## Sending a tune to a unit

"Send this tune to the unit…" in the menu sends the tune file that is open, with the changes made to it,
into a map slot of the unit that is **not** the one in use. The entry is always in the menu; with no tune
file open it says what is missing and offers to open one, because what is sent is a file: the tune a unit
holds is only read so far and cannot be changed and sent back.

1. FT Manager's own code turns the tune into what is sent (its conversion for the unit's firmware, its
   tidying-up before a write, its order of some 350 parameters). It writes to a stand-in for the unit
   that only records; those recorded requests are the plan. fttune never works out itself what to send.
2. The plan is refused unless every request goes to the chosen slot (and that slot's name), none to the
   slot in use, and none changes which map is in use.
3. What the chosen slot holds is read and saved to a file in `backups/`, named after the unit's serial
   number. Nothing is written before that is complete.
4. The write is opened, the parameters are sent one by one, each must be acknowledged, the write is
   closed. A parameter the firmware says it does not have is left out, as FT Manager leaves it out; any
   other refusal, or silence, stops everything, and the result says where it stopped.
5. Everything written is read back and compared, byte for byte.
6. The unit goes on running the map it ran. Only a slot that was just written and read back the same can
   then be made the map in use from the page, and that asks twice.

A real unit is refused with its engine running (or when the engine speed cannot be seen), for sending and
for selecting a map.

**Rehearse (reads only)** in the same dialog does all of that except write: FT Manager's code prepares the
plan, what the chosen slot holds is read as a sending would read it, and the map in use is compared with
the tune, parameter by parameter. It is not locked, because it only reads; a real unit's engine has to be
stopped for it all the same. If the file is the tune the unit runs, every parameter should be the same;
one that is not would also read back different after a real sending, so it is worth understanding first.
It also says so when the slot the tune would go to reads exactly like the map in use: then either both
slots hold the same tune, or the unit does not keep its slots apart the way fttune takes it to, and a
sending could land on the map in use. Settle which on the unit's own screen before sending anything.

All of this has only ever run against the simulated unit. What a real unit does when written to is taken
from reading FuelTech's code, not from trying. So, for the first sending to a real unit:

- Have the unit's present tune as a `.ftm` file somewhere safe, and a way to put the unit right with
  FT Manager on a Windows machine if this goes wrong. fttune cannot put back what a slot held: the file
  in `backups/` is a record (each parameter as the unit gave it), there is nothing yet that sends it back.
- Ignition on, engine stopped, battery healthy, cable where nobody will pull it.
- Without `--allow-writes`, open the tune file and run **Rehearse** for the slot you mean to use. Check
  that the unit's own screen shows the same map in use as the page does. Go on only if the rehearsal
  read everything and what it found different, if anything, makes sense.
- Choose a slot whose contents you do not need.
- Then restart fttune with `--allow-writes` and send. When it says the slot was written and read back
  the same, look at that map on the unit's own screen before selecting it.

## For agents

`bin/fttune-mcp` is an MCP server (stdin/stdout) that questions the running app, so start the app
first. In Claude Code:

```sh
claude mcp add fttune -- ~/personal/ftmanager/tuner/bin/fttune-mcp
```

Tools that read: `status`, `search`, `list_tables`, `list_features`, `read_feature`, `read_table`,
`live_values`, `sample_live`, `live_on_table` (where on a table the engine has been in the last seconds, and
what lambda or another channel read in each cell: one call, for reacting while driving), `list_channels`,
`list_logs`, `read_log`, `log_readings`, `log_on_table` (the same from a log) and `edit_status`.
`watch_channels` only changes which live values the unit reports.

`find_settings` searches every setting of the tune by the words in its name, also the many that no feature
lists. `read_notes` and `add_note` carry what one session learned about a car over to the next: a file per unit in
`notes/`, which the server's instructions tell every session to read first.

Tools that change the tune the unit runs: `change_table` (set, add, subtract, multiply, interpolate or
smooth cells of one table, named by cell or by a range of engine speed and load), `change_setting` (a
number or a switch, by the path `read_feature` lists), `undo_change` and `put_back_changes`. They do nothing until a person has
switched that on in the app, and then only what "An agent changing tables" above allows; `edit_status`
says whether, which tables and how far. They are marked as destructive for the agent's host, so a host
that asks before such tools will ask.

`--url` or `$FTTUNE_URL` points it at an app on another port.

## What is checked, and what is not

Checked against FuelTech's own code (the DLLs FT Manager ships, run through `../flasher/tools/oracle`):

- **Tables**: 1,199 tables with 46,926 cells from four sample maps decode exactly as FuelTech's
  converter decodes them. The list of tables and their scaling is generated from FuelTech's code.
- **Live values**: the list of 1,350 channels and their scaling is generated from FuelTech's code, and
  the request for live values is byte for byte the one FT Manager sends. The scaling is compared with
  FuelTech's code for the newest map format and for seven older ones (among them 182, a real unit's).
  That second check exists because of a mistake it would have caught: until 14 November 2026 every map
  format from 129 to 188 was given the lambda scaling of formats 126 to 128, so lambda read ten times too
  high on such a unit. The simulated unit could not show it, because it uses the same scaling both ways. The unit of a channel is the one
  FT Manager's own screens write beside it (800 channels have one): its function for that is run and
  asked for the units it converts nothing from, so the unit belongs to the value as the unit sends it.
  A channel FT Manager writes no unit beside has none here; nothing is guessed from a name.
- **Logs**: all 141 channels of FT Manager's three sample logs read the same here and through
  FuelTech's loader (count, sum, lowest, highest, first, last, and times), as do date, unit and tune name.

Taken from FuelTech's own files, so right by construction: the names of 1,278 of the 1,350 channels
and of the menu's features (FT Manager's English texts), which feature each table belongs to (the
list FT Manager writes into its log files; 61 tables it leaves out are placed by their name), which
channels FT Manager's display list switches off, and its help pages (103 of its menu's items have
one; a page is matched to an item by their having the same name in the same part of the menu).

Ours, not FuelTech's: the rules for "this feature is switched off" and "this table is not used"
(`fttune/features.py`). Each names one setting of the tune and is shown with that setting and its
value, so it can be checked on the unit's screen; FT Manager's own logic for this could not be read.

Saving tune files is checked against FuelTech's loader: a file saved without changes is read exactly like
the original (all 352 parameters, byte for byte), and after a change only the changed parameters differ.

Sending a tune is checked against FuelTech's code as far as that can be done without a unit: the write
requests fttune builds are byte for byte the 354 FT Manager's own `Device.WriteAdjust` sends for a
sample tune, and when FuelTech's code writes to the simulated unit directly it leaves the same bytes in
it as fttune's carrying-out of the plan does.

Changing a table on a unit is checked the same way: the request for a write to working memory is byte
for byte what FuelTech's `Device.WriteRam` sends, as is the single-table write to flash, and the bytes
that go back to the unit differ from the ones that came from it in the changed cells only.

Checked only against this project's own simulated unit: reading tables from a unit, the live stream,
staying connected through ignition off and on, the map slot in use, and everything a unit answers to
a write (that it acknowledges, that it keeps what it is sent, that another slot can be read and is
kept apart from the one in use, that writing parameter 281 selects the map, that a write to working
memory is what a read then gives and is gone after the ignition was cycled).

A real unit, so far: fttune was connected to one FT550 (firmware 5.31, map format 182, three map slots)
on 14 November 2026. It was recognised, reported which map slot is in use, and sent live values twenty
times a second. A rehearsal of a sending then read all 397 parameters of another map slot, found that
slot different from the one in use in 106 of them (so the unit keeps its slots apart when read), and found
no table under a password. The same day, with writing allowed, eleven changes to the main fuel table
(three from the page, eight by an agent) went to its working memory and read back the same, engine
stopped. That is all that is known from a real unit. Nothing it showed has yet been compared here with
the unit's own screen; nothing has been written to its flash, and no tune file has been sent to it.

The page itself has no automatic tests. It was driven in a headless browser with real mouse and key
events (choosing cells, every tool and key, undo, the menu), and what the tools did was compared with
the expected numbers; the maths behind them is in the test suite (`tests/test_edit.py`).

**Not checked: what a real ECU's numbers mean, and anything that writes.** What the simulated unit does
where FuelTech's code leaves it open is a guess. Compare a few live values and one table with the unit's
own screen before trusting anything. A table's title is the one FT Manager's own screen for it carries,
where that could be found: the name of each screen is matched to its table through FT Manager's code
(`tools/gen_table_names.py`), which names 278 of the 357 tables of map format 182. The six main tables
have hand-written titles; 79 tables still carry FuelTech's internal names (a feature with a single table
shows the feature's name instead), and thirteen of FT Manager's screens could not be placed.
Of the tables only the six main ones and "Cold start auxiliary" have units: FT Manager keeps no list of
table units, each of its screens labels its own table, so a unit is added here (`_TABLE_UNITS` in
`fttune/catalog.py`) only once that screen's code has been read.

Settings, and with them "off" and the feature pages' settings, are read from tune files only. From a
unit over USB only tables and live values are read so far, so there nothing is marked "off".

Not built yet: reading settings and the internal log memory from a unit, a page for settings that
belong to no feature with tables (engine setup, sensors), parts of a tune its owner locked with a
password, changing a unit's settings, sending back what a slot held from its file in `backups/`,
setting an agent's limits or its tables from the page (the app takes them, the menu does not offer them yet),
and alarms on the dash. Tune files in FT Manager's newer wrapping open like any other; that reading is
checked by the data itself (it only decrypts to valid, checksummed XML with the right key), but could
not be compared with FuelTech's loader, which fails on those files inside the test harness.

## Inside

```
bin/fttune, bin/fttune-mcp    launchers
fttune/catalog.py             channels, tables, names and menu groups (data/*.json, generated by tools/gen_*.py)
fttune/features.py            which features are on and which tables are in use, from the tune's settings
fttune/tables.py, mapfile.py  tables on the wire and in .ftm files
fttune/edit.py                changes to a tune file: cells, settings, the tools for several cells, undo
fttune/link.py, unit.py       the USB conversation (framing and USB code come from ../flasher)
fttune/onunit.py              changing the tables of the tune a unit runs, in its working memory; an agent's limits
fttune/sending.py             sending a tune to a unit, and rehearsing that: the plan from FuelTech's code, carrying it out
fttune/demo.py                the simulated unit
fttune/session.py, server.py  what is open; the local web server and its JSON interface
fttune/nrbf.py, logfile.py    .NET binary format and FT Manager's log files
fttune/agent.py, mcp_server.py  the agent tools
fttune/web/                   the page: plain HTML, CSS and JavaScript modules, no framework, no build step
tools/gen_*.py, fueltech.py   make data/*.json from FuelTech's code and files
backups/                      what a map slot held before a tune was sent to it (made on the first sending)
journal/                      every change made to the tune a real unit runs (made on the first change)
```

The page's modules: `core.js` (helpers, colours), `app.js` (start, routing, the loop that paints live
values), `connection.js`, `tables.js`, `charts.js`, `editing.js`, `menu.js`, `sending.js`, `live.js`,
`logs.js`, `search.js`, and for the dash `dash.js` (the view), `dash-kit.js` (what designs are drawn
with), `dash-designs.js` (the plain designs) and `dash-cars.js` (the three after real clusters). A dash
design is drawn on two sheets, what never moves behind what moves, so that a frame redraws only hands
and digits.

Not ours, and bundled: the typeface Michroma (`web/fonts/`, SIL Open Font License 1.1) for the figures
of the car designs, and a photographed surface grain from Poly Haven (`web/textures/`, CC0). The grid's
colour scale is ColorBrewer's "Spectral". The photographs the car designs were drawn from are not part
of this project; nothing of them is in it.

Tests (494; the thirteen for MCP need the second command, and one is skipped everywhere: see the end of the section above):

```sh
/usr/bin/python3 -I -B -m unittest discover -s tests -t .
uv run --no-project --python 3.14 --with "mcp>=2.3,<3" python -I -B -m unittest discover -s tests -t .
```

The tests that compare with FuelTech's code need `dotnet` and the built harness, and are skipped
without them; those and several others need FT Manager's sample files in `../installer-payload`.
No test touches this computer's USB: every unit in them is the simulated one, also where the app is
made to take it for a real one.
