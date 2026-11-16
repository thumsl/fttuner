# fttune — a FuelTech tune, live values and logs on a Mac

A local app with a web page for looking at what is in a FuelTech ECU: the tables of its tune, the
engine's live values, the logs it keeps in its own memory and FT Manager log files, with a dash of gauges to
leave running full screen.
It also offers the same data to AI agents (MCP).

A tune *file* can be changed (switches, numbers, table cells) and saved as a new file. Towards a real
ECU it only reads, unless it is started with `--allow-writes`. Then the tables of the tune the ECU
runs can be changed while it runs ("Changing the tune an ECU runs"), by hand or by an agent within
limits, and a tune file can be sent into a map slot that is not in use ("Sending a tune to an ECU").
It is not made or approved by FuelTech. It has been used on one real ECU so far, for a few changes to one
table with the engine stopped: **most of what writes has never been tried on a real ECU**. See "What is
checked, and what is not".

Needs macOS and the system Python 3 (no packages). The real USB link needs libusb
(`brew install libusb`); the agent tools need [uv](https://docs.astral.sh/uv/).

## Start it

```sh
cd ~/personal/ftmanager/tuner
./bin/fttune --demo            # no ECU needed: a simulated ECU with a sample map and a made-up engine
./bin/fttune --map FILE.ftm    # a map file on its own: tables, no live values
./bin/fttune                   # the ECU on the USB cable (picked up as soon as it answers)
```

It prints an address (`http://127.0.0.1:8765`) and opens it in the browser. Ctrl-C stops it.
`--logs FOLDER` chooses the folder of log files to list (default: FT Manager's sample logs),
`--port N` another port, `--no-browser` keeps the browser shut. `--allow-writes` unlocks writing to a
real ECU: changing the tune it runs, and sending it a tune file. Read those two sections before using it.

Every start opens the page in one more tab. The tabs of earlier starts go on with the program now running
and do no harm: a tab that is not on show holds no connection to fttune, and takes the live values up again
when it is looked at. (A browser keeps six connections to fttune for all its tabs together. Each tab's live
values used to hold one of them, and with six tabs open none of them was answered any more.) After fttune
itself was brought up to date, load such a tab again: it still runs the page as it was.

Only one program can hold the ECU's USB interface. A second `./bin/fttune` (or FT Manager in a virtual
machine) started while one is connected is refused by the system and says so.

The page is served on this computer only (127.0.0.1). A request that calls this computer by another name,
or that the browser says was sent by a page from somewhere else, is refused, so a web page open in your
browser cannot reach the ECU through fttune. Programs on this computer can: the agent tools do.

## The page

- **Top bar, always in view**: what is connected (a real ECU, a simulated one, a file, nothing), its
  firmware, which map slot is in use, and twelve engine values. With a tune file open it names the file.
  The button beside the name is the menu, in parts: files (open a tune or a log, save, check), changes
  (show them, undo, put back), the ECU (send a tune, what an agent may do) and the preferences.
  "N changes not saved" opens a sheet that lists them, each setting by what FT Manager calls it with
  its value before and after, each table with its changed cells; undo, put back and save are there too.
  "Agent on" opens the agent's panel (its switch and its limits); a click on it switches nothing off.
- **The list**: every table and every page of settings of the tune. The entries are FT Manager's own
  (its menu is read out of its program), under headings of ours: Main, Fuel, Ignition, Idle,
  Engine, Boost, Limits and alerts, Cooling and pumps, Camshaft, Transmission, Traction and launch,
  Nitrous and water-methanol, Outputs, Sensors and inputs, Display and logging, Electric drive.
  Main holds the main tables and "Features" (FT Manager's Map options), the page that switches each
  feature on or off.
  An entry with more than one thing under it folds; one that holds a single thing opens it directly.
  Fewer entries than FT Manager has: a feature's settings and its tables are one page (FT Manager opens each
  table on a screen of its own), and small features that are set up or tuned together are one page of ours,
  each under its own name with FT Manager's blocks: "Fans and pumps" (the thermatic fans, the fuel pump, the cold
  start pump), "Starting" (prime pulse, engine start, post start enrichment), "Temperature compensation", and so
  on (`TOGETHER` in `fttune/screens.py`). Pages are kept short: a table of more than 100 cells keeps its own entry
  unless it is its page's only one (the O2 closed loop's 32 by 32 tables, the VVT targets), a feature with more
  than six small tables in use keeps them as entries (the time based compensations), and a page of ours whose
  parts in use come to more than 40 fields or six tables is split back into them. The pages put together are
  this project's choice, not FT Manager's.
- **What is off**: FT Manager shows an entry of its menu only when the tune uses it: the ignition table
  by MAP or the one by TPS, never both; a feature's pages and tables only while the feature is switched
  on. fttune applies the same rules (read out of FT Manager's code, see "Inside"). What is off is left
  out of the list and of the search, and a line under the search box says how many things that is.
  Features are switched on where FT Manager has it: the page **Map options** (under Engine), one switch
  for each; the list follows at once. The preferences can have what is off listed and found all the
  same, greyed and tagged "off". A table that is off is greyed and is not changed, by a person or an
  agent, unless the preferences allow that too.
- **A page of settings** is FT Manager's own screen for it: the same blocks, labels and
  units, each field showing the setting FT Manager shows there. The blocks are set in rows that fill
  the width, the blocks of a row one height; a wide block sets its fields in columns. A switch is a switch, a number is a box
  to type in (Enter or leaving the box sends it), one of a few choices is a row of buttons. A block
  with its own "Enabled" has that as a switch in its heading. A field FT Manager would not let be used
  with the tune as it is (the stepper motor's steps while the idle actuator is a PWM valve) is greyed,
  and says what it waits for. A change shows at once and is sent in turn; with an ECU each takes a
  second or two, because FuelTech's own code works out the bytes. FT Manager's help text for the page is
  folded away at its bottom; it is FuelTech's wording and not checked.
  The page's tables in use are drawn under its blocks, one card each, two to a row where
  each can be read in half the width, and are changed there as anywhere: one of them is the table worked on (a thin ring), and the tools
  over the page, the keys and the live mark are its; a press on another makes that one the table and chooses
  the cell pressed (a point of a curve is pulled with a second press, so picking a table changes nothing). Grid, Lines, 3D
  and Swap axes are for all of the page's tables, and Read again reads them all.
- **Search** (⌘K on a Mac, Ctrl+K elsewhere, or /) looks through pages, tables, settings, live values, logs,
  the views and the menu at once: by their names, by FT Manager's own names for them (a page's key such as
  `nodeInjFastDecayPulse`, a setting's path such as `Config/FastInjDeltaMaxTps_0`, a channel's key: whole, by a
  piece or by the words they are made of), by where they are and by FT Manager's help texts. A word in a name
  counts most and one in the help least; a word found nowhere is taken for a slip of the keyboard. The best
  dozen come first, a few of each kind, and "Show all" adds the rest under them. The words found are marked,
  and a thing found by what its name does not say tells what that was (the piece of help, FT Manager's name).
  A page that puts several entries together is found by the words of each of them, and a table on a page
  opens that page at the table. The list's own filter finds an entry by FT Manager's key too.
- **Languages**: English, Spanish and Brazilian Portuguese. The page starts in the language the computer
  is set to (English when it is none of the three); the preferences can choose one. FT Manager's own
  words (names of channels, tables and menu entries, the labels of its screens, its help pages) are
  FT Manager's own translations, made from its program by `tools/gen_texts.py` and `tools/gen_help.py`;
  where FT Manager has no translation of a text, it stays as FT Manager has it. Everything of ours (the
  page, the headings of the list, our table titles, what the program says to a person) is translated in
  `fttune/web/lang/es.json` and `pt.json`. The agent tools stay in English. Numbers keep the decimal point.
- **A table** can be shown as a grid coloured by value (cool colours for low, hot for high), as lines
  (one per row) or as a 3D surface that turns when dragged. The grid and one of the two charts can be
  shown side by side. In all of them a ring marks where the engine is right now. The grid always shares
  the width it has between its columns: a table with many columns gets smaller numbers (down to 6.5 px)
  before it scrolls sideways. The list on the left can be dragged wider. One-row tables are drawn as
  curves; with a tune file open, the points of such a curve can be dragged up and down. "Read again"
  re-reads from the ECU; "Swap axes" turns the table.
- **Changing a tune file**: when a tune file is being browsed, its pages of settings work as described
  above, and a table cell is changed by double-clicking it. A value the ECU could not hold is refused;
  a cell is kept at the nearest value it can hold. Changed numbers are underlined. "Save tune file…" in
  the menu (⌘S) downloads the result as a new `.ftm`; the file you opened is never changed. "Check with
  FuelTech's code" has FuelTech's own loader read the changed tune and reports what an ECU would be sent
  differently and whether FT Manager's own tidying-up before a write would alter anything. A choice
  with names takes one of FuelTech's own names for it only.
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
- **Open tune file…** in the menu (⌘O, or drop a `.ftm` on the page) browses any tune. With an ECU
  connected it is shown in place of the ECU's tune until you go back (the top row says so and has the
  way back); live values carry on.
- **Live data**: everything the ECU is sending, each with its range since the page was opened and
  the last twelve seconds as a small line. The twelve values of the top row come first, in its order
  (the row itself is left out on this view); then the values you starred, which stay there over
  restarts; then the rest. "Add channels" asks the ECU for more than the 47 values FT Manager always
  asks for. Values FT Manager's own display list leaves out are tagged "extra".
- **Scope**: the ECU's own oscilloscope: its crank trigger and cam sync inputs. Choose the samples a
  second and the length, press Capture: both inputs are drawn while the samples come, then with what
  was found in each (range, teeth, gaps, engine speed). Drag a plot to move along the capture, scroll
  (or `+` `−`) to look closer or wider around the pointer, double-click to look closer, Shift-drag to
  pick a stretch; `←` `→` move, `0` shows all of it. The strip underneath is the whole capture with the
  part shown marked: drag the mark, pull its edges, or click beside it. The live values stop for
  the time of a capture. On a real ECU fttune has to be started with `--allow-writes`, and the first
  capture is taken with the engine stopped.
- **Preferences** (in the menu), kept in `tuner/prefs.json` over restarts: list and find what is off;
  change what is off; let an agent change the tune whenever an ECU is connected (otherwise that is off
  at every start); how far an agent moves a cell at a time; the starred live values.
- **Logs**: FT Manager log files (`.ftml`). Pick one from the folder, use "Open log file…" in the menu,
  or drop files on the page; "Save log file…" in the menu saves the log on show as the very bytes it is, an
  `.ftml`. A log opens showing all of it, its channels stacked over one time axis, each in a colour of its own
  (six cool hues, in an order in which neighbours are far apart, also for eyes that do not tell red from green;
  the warm hues are the cuts'), which its tick in the list wears too and which it keeps for as long as it is
  shown. The strips share the height the window has: every channel ticked is in sight and nothing there scrolls
  up or down, so a turn of the wheel over a strip only ever looks closer or wider. With many ticked the strips
  are low, and in the lowest a name lies over its line. The moment under the pointer is said once, on the time
  axis, and each strip says its value then. It is moved about in as a
  capture of the Scope is: drag a strip to move, scroll to look closer or wider about the pointer (sideways
  to move), double-click to look closer (with Shift wider), Shift-drag to pick a stretch; `←` `→` (with Shift
  a whole screen), `+` `−`, `0` for the whole log, Home and End; the same as buttons beside "The run" (the
  stretch FT Manager shows first). Under the time axis a strip of the whole log (engine speed) frames the part
  shown: drag the frame, pull its edges, press beside it, scroll on it. What is drawn comes from the whole
  log's readings at once and finer for the part looked at a moment after it was moved. **Cuts**, at the top
  of the channels, is everything that cut the engine as one strip: each cause in a hue of its own, a band for
  as long as it cut with its per cent filled in, the causes that cut named in the strip's head with how long
  each cut in all; while it is ticked the other strips carry the same bands faintly, and the strip of the whole
  marks them. A cut by the safe mode is told with what set the safe mode off, where the ECU noted that: the
  event it logged in the reading the cut began in, by FT Manager's name for it ("Overboost"), in the strip's
  head, beside the band and under the pointer (see "Cuts" under "What is checked, and what is not"). A log
  that is being opened lies under a layer that says how far it is and has Cancel (Escape):
  the log on show stays until the new one can be shown, and stays if it is cancelled. With an ECU connected the list starts
  with **On the ECU**: the logs the ECU keeps in its own memory, newest first (five, and "Show all"), each with
  its size, its share of the memory and the map it was recorded on. A press reads that log out of the ECU and
  opens it (see "Reading the logs an ECU keeps"), under the layer, whose Cancel stops the reading out. A log
  read out before is marked "already read" and opens at once; one pressed while the tune of the last is still
  being read is read out next. "Read newest" (key `R`) reads the newest;
  ↻ reads the ECU's list again. "Logs on the ECU…" in the menu leads there.
- **Dash**: the live values as gauges over the whole window, to leave running on a laptop or a screen in
  the car. Six designs: three plain ones (Sweep, Race, Minimal) and three drawn after instrument clusters
  people know by heart, from photographs of the real ones: the 1992 to 1995 Civic's ("EG"), the S2000's
  digital one ("AP1") and the five dials of the air-cooled 911. Those three follow the look and carry no
  maker's badge; what a tuner wants to see and those clusters never showed (lambda, boost, timing) stands
  where the odometer, the fuel gauge or the clock was. Keys: `1` to `6` choose the design, `F` full
  screen, arrow up and down move the shift point (kept in the browser), Escape leaves. The tachometer's
  scale and red line come from the tune's main fuel table. The controls disappear when the mouse rests,
  and the screen is kept awake. The dash shows what the ECU sends and nothing else: it does not know the
  tune's own alert settings, so it warns of nothing but the shift point you set.

## Changing the tune an ECU runs

With no tune file open, the tables on show are the ECU's own, and the same tools work on them: double-click
a cell, choose several and use the bar over the grid, drag the points of a curve, ⌘Z. Each change goes to
the ECU at once, the way FT Manager's own screens send one while connected:

1. The table is read from the ECU as bytes. If it is not what fttune last wrote there (changed on the
   ECU's own screen, or the ignition was cycled), nothing is written and what fttune remembered of its
   changes to that table is dropped.
2. The two bytes of each changed cell are replaced in those bytes; nothing else in them is touched.
3. The table goes to the ECU's **working memory** (FT Manager's `Device.WriteRam`), which the engine runs
   on. The ECU's flash is not written.
4. The table is read back and compared. Most tables come back byte for byte. Some the ECU keeps in a form
   of its own and gives back what it makes of them (the acceleration pulse, table 48, on an FT550): then the
   change stands if every cell that was changed holds what was sent, to within the ECU's rounding (0.5 % or
   two counts), what is shown is what the ECU holds, and a cell the ECU moved along is listed with the
   others. If a changed cell does not hold what was sent, fttune puts back what was there and says which
   cells the ECU holds differently.

The top row counts the changes that are on the ECU and not saved, and has a **Save to ECU** button beside
the count (also ⌘S, and in the menu): each changed table or block of settings is written to flash with the
request a tune write uses, and read back. It does not wait for the engine to stop (the owner's decision: a
FuelTech saves while it runs). The menu has **Put the ECU back as it was** (everything changed gets back
what it held before the changes, or when they were last saved) and undo. Changes that were never saved are
not forgotten when fttune is closed, the ECU goes away for a moment or its settings are read again: fttune
finds them in the journal and counts again those the ECU still holds, to be saved or put back (single steps
of undo do not come back); what the ECU no longer holds is noted in the journal as lost. A table the ECU keeps under a
password, and a table that repeats an axis value, is left alone. Every change to a real ECU is written to
`journal/` (one file per ECU and day): what, who, when, each cell or setting before and after, and engine
speed, MAP, throttle, lambda and temperature at that moment.

**Settings** of the ECU's tune (numbers and switches; not yet those with named choices) are changed the same
way, on a feature's page. They are not worked out by fttune: some seconds after an ECU connects, FT Manager's
own `Device.ReadAdjust` reads the whole tune out of it (through a stand-in: fttune itself asks the ECU for
each parameter, nothing FuelTech's code sends reaches the ECU, and the tuner's password is never asked
for), which is what the page then shows as the ECU's settings. To change one, FuelTech's own code encodes
the tune before and after; the bytes that differ (one or two, in one block of settings) are put into the
block as the ECU holds it now, and the block goes to working memory and is read back. If the ECU does not
hold what was expected there (the setting was changed on its own screen), nothing is written and the
settings are read again. A setting the ECU keeps in two blocks is written in both, or in neither. This needs dotnet and the built harness; without them only tables can be changed.

For a real ECU all of this is locked unless fttune was started with `--allow-writes`. On one real FT550
(firmware 5.31) changes to tables were taken into working memory and read back the same on 14 November 2026,
with the engine stopped: that much is known. Not tried on a real ECU yet: saving (the write to flash),
changing a setting, anything with the engine running, and whether switching the ignition off drops what was
not saved (the simulated ECU does, because that is what FuelTech's code suggests). So the first time: with
the engine stopped, change one setting by one step, look at it on the ECU's own screen, and save.

### An agent changing tables

The agent tools (see "For agents") can make the same changes, with more in their way:

- It is off at every start, and off again whenever the ECU was away. A person switches it on in the menu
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

## Sending a tune to an ECU

"Send this tune to the ECU…" in the menu sends the tune file that is open, with the changes made to it,
into a map slot of the ECU that is **not** the one in use. The entry is always in the menu; with no tune
file open it says what is missing and offers to open one, because what is sent is a file: the tune an ECU
holds is only read so far and cannot be changed and sent back.

1. FT Manager's own code turns the tune into what is sent (its conversion for the ECU's firmware, its
   tidying-up before a write, its order of some 350 parameters). It writes to a stand-in for the ECU
   that only records; those recorded requests are the plan. fttune never works out itself what to send.
2. The plan is refused unless every request goes to the chosen slot (and that slot's name), none to the
   slot in use, and none changes which map is in use.
3. What the chosen slot holds is read and saved to a file in `backups/`, named after the ECU's serial
   number. Nothing is written before that is complete.
4. The write is opened, the parameters are sent one by one, each must be acknowledged, the write is
   closed. A parameter the firmware says it does not have is left out, as FT Manager leaves it out; any
   other refusal, or silence, stops everything, and the result says where it stopped.
5. Everything written is read back and compared, byte for byte.
6. The ECU goes on running the map it ran. Only a slot that was just written and read back the same can
   then be made the map in use from the page, and that asks twice.

A real ECU is refused with its engine running (or when the engine speed cannot be seen), for sending and
for selecting a map.

**Rehearse (reads only)** in the same dialog does all of that except write: FT Manager's code prepares the
plan, what the chosen slot holds is read as a sending would read it, and the map in use is compared with
the tune, parameter by parameter. It is not locked, because it only reads; a real ECU's engine has to be
stopped for it all the same. If the file is the tune the ECU runs, every parameter should be the same;
one that is not would also read back different after a real sending, so it is worth understanding first.
It also says so when the slot the tune would go to reads exactly like the map in use: then either both
slots hold the same tune, or the ECU does not keep its slots apart the way fttune takes it to, and a
sending could land on the map in use. Settle which on the ECU's own screen before sending anything.

All of this has only ever run against the simulated ECU. What a real ECU does when written to is taken
from reading FuelTech's code, not from trying. So, for the first sending to a real ECU:

- Have the ECU's present tune as a `.ftm` file somewhere safe, and a way to put the ECU right with
  FT Manager on a Windows machine if this goes wrong. fttune cannot put back what a slot held: the file
  in `backups/` is a record (each parameter as the ECU gave it), there is nothing yet that sends it back.
- Ignition on, engine stopped, battery healthy, cable where nobody will pull it.
- Without `--allow-writes`, open the tune file and run **Rehearse** for the slot you mean to use. Check
  that the ECU's own screen shows the same map in use as the page does. Go on only if the rehearsal
  read everything and what it found different, if anything, makes sense.
- Choose a slot whose contents you do not need.
- Then restart fttune with `--allow-writes` and send. When it says the slot was written and read back
  the same, look at that map on the ECU's own screen before selecting it.

## Reading the logs an ECU keeps

A FuelTech ECU records logs into a memory of its own (its internal datalogger); FT Manager reads them out with
its "download log" dialog. fttune does the same, and only reads: it never erases that memory, and never starts
or stops a recording.

- **The list.** The first ten pages of that memory are a list of where logs start. fttune reads it the way FT
  Manager's `Device.ReadDataloggerDir` does (the same requests, checked against it) and calls the logs "Log 1",
  "Log 2" and so on, as FT Manager does; the last is the newest. A log carries no clock time, so that order is
  all that says which is newest. For each it also reads the first page: the map slot it was recorded on, and a
  mark of its content by which a log read out before is known again. The list is read whenever it is asked
  for, also with the engine running.
- **Reading one out.** fttune asks the ECU for the log's bytes in pieces of 2048, as FT Manager's
  `Device.ReadMemory` does: thousands of requests for a long drive, each one on its own, so that live values
  and tables carry on in between. On a real ECU the engine has to be stopped for it: while it runs the ECU may
  still be writing its newest log, and what the list says of a log that is not closed is not known. Nothing
  is kept of a log that was stopped or whose reading failed, and an ECU that stops answering ends it with the
  reason. A sending of a tune and the oscilloscope wait until it is over, and it waits for them.
- **Who decodes.** Not fttune. FuelTech's own converter for the ECU's map format reads the bytes, with the tune
  of the map slot the log names, which FuelTech's own `Device.ReadAdjust` reads from the ECU (as for the ECU's
  settings); FuelTech's own `DataloggerFile.Save` writes the `.ftml`, the same way FT Manager's dialog does
  (harness operation `log_from_memory`). So it needs dotnet and the built harness; without them the list is
  read and a log is not, and an older harness is told to be built again. A log whose tune is under a tuner's
  password is not read: the tune cannot be. The file says it was made by "fttune" where FT Manager writes its
  own version, and its time is when it was read out.
- **Looked at early.** Reading the tune of the slot takes long (some 400 requests, and FuelTech's code to
  start: reckoned from the two logs read out of the real ECU, some 12 s that do not depend on the log's size).
  Where fttune holds that slot's tune already (the
  ECU's settings, read when it connected), FuelTech's code makes the log file with it at once and the page
  opens it, saying quietly that the tune is still being read, with Stop. The tune is then read fresh and the
  file made again with it, in the first one's place; the page reads the log again where it is, keeping the
  part looked at. If reading the fresh tune fails or is stopped, the first file stays, and the page, the
  journal and `fetch_ecu_log` say that it holds the tune as read when the ECU connected, and why. If the first
  file cannot be made, the log is read out without it, as it was before there was one.
- **Stopping.** Cancel on the layer (or Escape), and Stop once the early file is open, end the reading out
  after the piece of the log it is at; stopped before there is a file, nothing is kept and the log on show
  stays. FuelTech's code reads the tune in one go: stopped during that, it ends when the tune is read, and the
  page says "stopping…" until then.
- **Where it goes.** From a real ECU, into `logs/`, named after the ECU's serial number with the log's number
  and its mark (`550XXXX-log3-1a2b3c4d5e.ftml`), and listed with the log files; every reading out is a line in
  the ECU's journal (which log, how many bytes, how long, how it ended). When FuelTech's code cannot make a
  file of a real ECU's log, its bytes are kept there as `.bin`: none has been seen yet, so they are worth having.
  From a simulated ECU nothing is written to disk: the log is kept in memory, like a log dropped on the page.

FT Manager checks the ECU's own password, where its owner set one that locks FT Manager, before it offers the
logs. fttune does not look at that password, here or for the tune. The simulated ECU's log memory is made up
here, laid out as FuelTech's reading code expects and as the one real log seen was (`fttune/demolog.py` says
what is seen and what is assumed); its engine cuts on the rev limiter now and then.

On a real ECU this has run four times, from the page, one log each time (an FT550, firmware 5.31, map format 182,
15 November 2026, engine stopped): 365,056 bytes read out in 17.8 s all told, 25.8 s of 78 channels; and
3,018,496 bytes in 56.5 s, 205 s of 81 channels. FuelTech's code made a file of each. Both were whole pages
with the marks FuelTech's reading code expects. That was as it was first built. Two more were read out after
the early file and the layer with Cancel were built (27,648 bytes in 14.4 s, 1,218,816 bytes in 33.5 s, one
right after the other); the journal does not say whether an early file was made of them. Not yet on a real ECU:
stopping midway, saving a log file, and the agent tools. Nothing it showed has been compared with the ECU's own
screen.

## For agents

`bin/fttune-mcp` is an MCP server (stdin/stdout) that questions the running app, so start the app
first. In Claude Code:

```sh
claude mcp add fttune -- ~/personal/ftmanager/tuner/bin/fttune-mcp
```

Tools that read: `status`, `search`, `list_tables`, `list_pages` and `read_page` (the tune the way FT
Manager's own screens show it: which settings belong together, what each is called, its choices, and what
is in use and what is off; the pages are the page's own, and `read_page` of a page that puts several of FT
Manager's entries together gives each of them under `parts`), `list_features`, `read_feature` (an older view of the same), `read_table`,
`live_values`, `sample_live`, `live_on_table` (where on a table the engine has been in the last seconds, and
what lambda or another channel read in each cell: one call, for reacting while driving), `list_channels`,
`list_logs`, `read_log`, `log_readings`, `log_on_table` (the same from a log), `list_ecu_logs` (the logs in
the ECU's own memory) and `edit_status`. `watch_channels` only changes which live values the ECU reports.
`fetch_ecu_log` reads one of the ECU's logs out (the newest unless told which; engine stopped on a real ECU),
waits for it, and answers with the file and what `read_log` says of it, so that `log_readings` and
`log_on_table` can follow at once; a log read out before is answered from its file. It waits for the file made
with the tune read fresh, and says which tune the file holds. It is marked as a tool that asks and changes
nothing. `read_log` gives `cuts`: for each cause that cut the engine, FT Manager's name, how long it cut in all,
when first and last, the highest per cent, and for the safe mode `why`: the events the ECU noted as such a cut
began; `log_readings` with the channel `"cuts"` gives every cut of a stretch with its cause, and as `why` the
moment each cut by the safe mode began with those events.

`find_settings` searches every setting of the tune by the words in its name, also the many that no feature
lists; with `fresh` it has the ECU's settings read again first, which is how a setting changed on the ECU's
own screen comes to be seen. `read_notes` and `add_note` carry what one session learned about a car over to the next: a file per ECU in
`notes/`, which the server's instructions tell every session to read first.

`scope` takes a capture with the ECU's own oscilloscope (FT Manager's oscilloscope screen: command 273, see
`fttune/scope.py`): its trigger inputs as the ECU samples them, for up to five seconds at 1,000 to 500,000
samples a second. It says what each of the two channels shows of a toothed wheel (teeth counted, how tall,
the weakest ones, the teeth between two gaps of the wheel, the rpm of each turn); `scope_window` gives the
samples of a stretch. For the time of a capture the ECU is in another mode and sends no live values, so:
fttune must have been started with `--allow-writes`, an agent must have been switched on, and on a real ECU
the first capture is refused unless the engine is stopped, to see the ECU go into the mode and come out of
it. Which input is on which channel is a guess, and none of it had been tried on a real ECU when it was
written. The page has it too: the Scope view.

Tools that change the tune the ECU runs: `change_table` (set, add, subtract, multiply, interpolate or
smooth cells of one table, named by cell or by a range of engine speed and load), `change_setting` (a
number, a switch or one of a setting's named choices, by the path `read_feature` lists; FuelTech's own code
says whether there is such a name), `undo_change` and `put_back_changes`. They do nothing until a person has
switched that on in the app, and then only what "An agent changing tables" above allows; `edit_status`
says whether, which tables and how far. A table that is not in use in the tune as it is (FT Manager would
not show it) is refused, unless the person allowed changing what is off in the preferences. They are marked as destructive for the agent's host, so a host
that asks before such tools will ask.

`--url` or `$FTTUNE_URL` points it at an app on another port.

## What is checked, and what is not

Checked against FuelTech's own code (the DLLs FT Manager ships, run through `../flasher/tools/oracle`):

- **Tables**: 1,199 tables with 46,926 cells from four sample maps decode exactly as FuelTech's
  converter decodes them. The list of tables and their scaling is generated from FuelTech's code.
- **Live values**: the list of 1,350 channels and their scaling is generated from FuelTech's code, and
  the request for live values is byte for byte the one FT Manager sends. The scaling is compared with
  FuelTech's code for the newest map format and for seven older ones (among them 182, a real ECU's).
  That second check exists because of a mistake it would have caught: until 14 November 2026 every map
  format from 129 to 188 was given the lambda scaling of formats 126 to 128, so lambda read ten times too
  high on such an ECU. The simulated ECU could not show it, because it uses the same scaling both ways. The unit of a channel is the one
  FT Manager's own screens write beside it (800 channels have one): its function for that is run and
  asked for the units it converts nothing from, so the unit belongs to the value as the ECU sends it.
  A channel FT Manager writes no unit beside has none here; nothing is guessed from a name.
- **Logs**: all 141 channels of FT Manager's three sample logs read the same here and through
  FuelTech's loader (count, sum, lowest, highest, first, last, and times), as do date, unit and tune name.
- **The ECU's log memory**: run against the simulated ECU, FuelTech's own `Device.ReadDataloggerDir` lists
  the same logs as fttune and sends the very same requests for it (also for a list that is out of order: an
  erased first page, a page that starts no log), and its `Device.ReadMemory` gives the same bytes. Every log of the simulated ECU, read out and made into a file by FuelTech's converter, reads back here
  as what the simulated ECU recorded (channels, periods, counts, values to the scaling's rounding, the fuel cut
  switch), and so does a log in each of the ten header layouts of map formats 134 to 189. The file FuelTech's
  `DataloggerFile.Save` writes on dotnet is read by `fttune/logfile.py` unchanged, and FuelTech's own loader
  reads a log file fttune made of the simulated ECU's memory exactly as `fttune/logfile.py` does (channels,
  periods, counts, lowest, highest, first, last). The cut channel's word (the cause in its high byte, the per
  cent in its low byte) comes out of FuelTech's converter as that cause's channel holding the per cent. A log
  saved from the page is byte for byte what fttune was given or holds in its folder, and opens again as the
  same log. What is not checked: what a real ECU's log memory holds beyond the two logs seen, and whether FT
  Manager itself opens a log file fttune saved.
- **Cuts**: the combined strip is fttune's: the cut channels FT Manager keeps one for each cause, read as one.
  FT Manager's turbo sample log has its 2-step cut 0.62 s (up to 78 %), which is what fttune counts. Two things
  in it are read off four logs of the owner's FT550, and are not something FuelTech's code says:
  - A cut that is the log's first reading and no more is left out. Two of the four logs begin with the engine
    running (2,617 and 2,270 rpm) and hold "Rev limiter (Burnout)" at 2 % and at 3 % in the first reading of
    the cut channel and nothing in the second, the burnout switch off all log long; the two that begin with the
    engine stopped hold 0 there. FuelTech's converter takes that word as any other, so FT Manager's own channel
    for that cause holds it, and so does fttune's when it is ticked by itself: only the combined view leaves it
    out. What the ECU means by that word is not known.
  - A cut by the safe mode is told with the events noted in the reading it began in. FT Manager's program says
    this much: an alert has an action, one of them "Safe mode" (`AlertTypeEnum.LimitaRPM`); the cut the safe
    mode makes is "Ign Cut - Safe mode"; and a log holds what the ECU noted as events (`StatusEventIndex`:
    numbers of `RealTimeStatusEvents.StatusEventEnum`, which FT Manager's log window lists by its own texts,
    `tools/gen_names.py`). That the alert's event comes in the very reading the cut begins in is seen, not
    read: the one log with such cuts has two, each beginning in a reading that holds the event of an alert its
    tune sets to "Safe mode" ("Overboost" at 6.66 s, the pressure at its highest, 1.44 bar; "EGT Cyl. #1 - High
    Temperature" at 10.26 s), while an alert that tune sets to "Warning only" ("O2 closed loop: correction
    limits exceeded") came every 0.1 s before both and cut nothing. A cut by the safe mode that begins in a
    reading without an event is shown without a reason, and so is every other cause. The other events of a log
    (trigger errors, a CAN device lost) are not shown on the page.

Taken from FuelTech's own files, so right by construction: the names of 1,278 of the 1,350 channels
and of the menu's features (FT Manager's English texts), which feature each table belongs to (the
list FT Manager writes into its log files; 61 tables it leaves out are placed by their name), which
channels FT Manager's display list switches off, and its help pages (103 of its menu's items have
one, in each of the three languages; a page is matched to an item by their having the same name in
the same part of the menu).

FT Manager's Spanish and Portuguese are its own: one text has the same name in its English, Spanish and
Portuguese resources, and `tools/gen_texts.py` pairs them by that name (6,339 English texts have a
Portuguese one, 5,772 a Spanish one). The page then looks each English text up. Where FT Manager says one
English text in several ways on different screens ("Enabled": "Habilitado", "Habilitada", "Ativado"), the
way it uses most is taken, so a label can differ in a word from the one on that screen of FT Manager. A
few of FT Manager's translations are wrong ("Timer" as "Stage"); those of ours in `web/lang/` count over
them.

What is "off" (a feature that is switched off, a table that is not used) is FT Manager's own rule for
showing the entry, read out of its program (`tools/gen_screens.py`, applied in `fttune/screens.py`) and
shown with the setting and value it turns on. Ours, not FuelTech's, are only the few rules for what its
rules do not cover (`fttune/features.py`: bank B, simple mode).

Saving tune files is checked against FuelTech's loader: a file saved without changes is read exactly like
the original (all 352 parameters, byte for byte), and after a change only the changed parameters differ.

Sending a tune is checked against FuelTech's code as far as that can be done without an ECU: the write
requests fttune builds are byte for byte the 354 FT Manager's own `Device.WriteAdjust` sends for a
sample tune, and when FuelTech's code writes to the simulated ECU directly it leaves the same bytes in
it as fttune's carrying-out of the plan does.

Changing a table on an ECU is checked the same way: the request for a write to working memory is byte
for byte what FuelTech's `Device.WriteRam` sends, as is the single-table write to flash, and the bytes
that go back to the ECU differ from the ones that came from it in the changed cells only.

Checked only against this project's own simulated ECU: reading tables from an ECU, the live stream,
staying connected through ignition off and on, the map slot in use, and everything an ECU answers to
a write (that it acknowledges, that it keeps what it is sent, that another slot can be read and is
kept apart from the one in use, that writing parameter 281 selects the map, that a write to working
memory is what a read then gives and is gone after the ignition was cycled).

A real ECU, so far: fttune was connected to one FT550 (firmware 5.31, map format 182, three map slots)
on 14 November 2026. It was recognised, reported which map slot is in use, and sent live values twenty
times a second. A rehearsal of a sending then read all 397 parameters of another map slot, found that
slot different from the one in use in 106 of them (so the ECU keeps its slots apart when read), and found
no table under a password. The same day, with writing allowed, eleven changes to the main fuel table
(three from the page, eight by an agent) went to its working memory and read back the same, engine
stopped. Later that evening, by the ECU's journal and the tuning agent's reports: three tables were saved
to its flash with the engine running at about 920 rpm and read back the same; one setting (`IdlePID_KD`)
was changed, read back the same and outlasted a save; and the pump shot table (48) turned out to be kept
by the ECU in a form of its own, so a write to it is accepted when the changed cells hold what was sent
to within rounding. On 15 November four logs were read out of its
log memory, one at a time (see "Reading the logs an ECU keeps"). That is all that is known from a real ECU. Not yet on one: sending a tune file, the
oscilloscope, what an ignition cycle does to changes that were not saved, and
everything built on 15 November (the pages of settings and their fields, what is "off", the Scope view). Nothing it showed
has been compared here with the ECU's own screen.

The page itself has no automatic tests. It was driven in a headless browser with real mouse and key
events (choosing cells, every tool and key, undo, the menu), and what the tools did was compared with
the expected numbers; the maths behind them is in the test suite (`tests/test_edit.py`). With eight tabs
of the page open in one browser, only the one on show took live values in and every one of them was
answered; one brought to the front again took them up again and showed a cell changed meanwhile.

**Not checked: what a real ECU's numbers mean, and anything that writes.** What the simulated ECU does
where FuelTech's code leaves it open is a guess. Compare a few live values and one table with the ECU's
own screen before trusting anything. A table's title is the one FT Manager's own screen for it carries,
where that could be found: the name of each screen is matched to its table through FT Manager's code
(`tools/gen_table_names.py`), which names 278 of the 357 tables of map format 182. The six main tables
have hand-written titles; 79 tables still carry FuelTech's internal names (a feature with a single table
shows the feature's name instead), and thirteen of FT Manager's screens could not be placed.
Every table says what its rows, columns and cells are, with their units. Most of that is FT Manager's own
(the kinds its main table view gives each entry, read by `tools/gen_screens.py`). About forty tables it
never shows in that view: it shows them as fields or in a small grid on a feature's screen (the pump shot
as "Inj. time [ms] for [RPM]"), and for those the units are kept by hand in `_TABLE_UNITS` and
`_TABLE_NAMES` in `fttune/catalog.py`, each with the place on FT Manager's screen it was read from. Three
things rest on what the table holds, because FT Manager shows nothing there: the rows of the pump shot
tables (20 and 80, taken as engine temperature in °C), the line lock's pressures (taken as psi), and which
row of the Pro-Nitrous RPM window is the upper one. One table of the newest format
(`EV_TorquePWMOut_Table`) FT Manager shows nowhere, and nothing is said of it. `tools/ui_look.py` prints
what FT Manager's screens say of a table or a screen, for reading more of this by hand.

Settings are read from tune files and from an ECU (its whole tune, through FuelTech's own reading code,
some seconds after connecting), and "off" follows from them in both. A change to a setting on an ECU
takes about 2.5 seconds, nearly all of it the start of the dotnet harness that runs FuelTech's encoder
for that one change; a harness that stays running would make it immediate, and is not built.

Not built yet: what FT Manager's screens do beyond showing and enabling (a tick that sets another tick;
a field that sets several settings at once is shown and not changed), noticing a change made on the
ECU's own screen without reading the settings again, parts of a tune its owner locked with a password (and
so a log recorded on such a tune), erasing an ECU's log memory or starting and stopping its recording,
decoding an ECU's logs without dotnet, logs in the simulated ECU for map formats before 134, sending back what
a slot held from its file in `backups/`, and alarms on the dash. Tune files in FT Manager's newer wrapping open like any other; that reading is
checked by the data itself (it only decrypts to valid, checksummed XML with the right key), but could
not be compared with FuelTech's loader, which fails on those files inside the test harness.

## Inside

```
bin/fttune, bin/fttune-mcp    launchers
fttune/catalog.py             channels, tables, names and menu groups (data/*.json, generated by tools/gen_*.py)
fttune/screens.py             FT Manager's own menu, screens and rules applied to the tune on show: the list, a page, what is in use
fttune/features.py            the rules of ours for what FT Manager's do not cover (bank B, simple mode), and an older view of features
fttune/prefs.py               what a person chose once, kept in prefs.json
fttune/finding.py             how the search finds and ranks: names, FT Manager's own names, where things are, help texts
fttune/i18n.py                the language of a request, and the translations: ours (web/lang/) over FT Manager's (data/texts.json)
fttune/tables.py, mapfile.py  tables on the wire and in .ftm files
fttune/edit.py                changes to a tune file: cells, settings, the tools for several cells, undo
fttune/link.py, unit.py       the USB conversation (framing and USB code come from ../flasher)
fttune/onunit.py              changing the tables of the tune an ECU runs, in its working memory; an agent's limits
fttune/sending.py             sending a tune to an ECU, and rehearsing that: the plan from FuelTech's code, carrying it out
fttune/demo.py                the simulated ECU
fttune/demolog.py             the simulated ECU's log memory, laid out as FuelTech's reading code expects
fttune/logmemory.py           the logs in an ECU's own memory: its list, reading one out, FuelTech's code making the file
fttune/session.py, server.py  what is open; the local web server and its JSON interface
fttune/nrbf.py, logfile.py    .NET binary format and FT Manager's log files, the cuts in them as one
fttune/agent.py, mcp_server.py  the agent tools
fttune/web/                   the page: plain HTML, CSS and JavaScript modules, no framework, no build step
fttune/web/lang/              the translations of everything of ours, the page's and the program's: English text -> Spanish, Portuguese
tools/gen_*.py, fueltech.py   make data/*.json from FuelTech's code and files
tools/gen_screens.py          FT Manager's menu, screens, rules and table axes, read out of its program (data/screens.json)
tools/gen_texts.py            FT Manager's texts in Spanish and Portuguese, for each English one (data/texts.json)
tools/ui_code.py              follows the methods of FT Manager's scrambled program, for gen_screens.py
tools/ui_readable.py          writes its decompiled code out readably (beside the decompiled code, never in the repository)
tools/ui_look.py              prints what FT Manager's screens say of a screen or of a table, for reading by hand what the generator does not
tools/shoot.mjs               drives the page in a headless Chrome (presses, drags, keys, screenshots): how a change to the page is looked at
UI.md                         the rules the page holds to
backups/                      what a map slot held before a tune was sent to it (made on the first sending)
journal/                      every change made to the tune a real ECU runs (made on the first change)
logs/                         the logs read out of a real ECU's own memory (made on the first one)
```

**Where the pages of settings come from.** FT Manager's program is scrambled: its calls go through
delegates with unprintable names, its texts are numbers, its resources are packed. The harness reads it as
data (nothing of it is run except its own text decoder): which method each delegate stands for is in the
program's metadata; the resources unpack with the key the program has in its code; every method of a
screen is followed instruction by instruction (`tools/ui_code.py`), which gives, exactly and not by
likeness of names, "this box shows that setting" and "this block is enabled when that box is ticked".
`tools/gen_screens.py` puts it together: 494 entries of the menu, 164 screens with about 1,780 fields
tied to a setting, FT Manager's rules for when an entry is shown, and the names and units of the rows,
columns and cells of 329 tables. What FT Manager's screens do beyond showing and enabling (a tick that
sets another tick) is not carried over: such a field is shown as FT Manager would disable it, and the
other setting is yours to change.

The page's modules: `core.js` (helpers, colours), `i18n.js` (the language, `t()`, the texts of
`index.html`), `app.js` (start, routing, the loop that paints live values), `connection.js`, `tables.js` (the list and a table), `pages.js` (a page of settings),
`dialogs.js` (the changes, the preferences, the agent's panel), `charts.js`, `editing.js`, `menu.js`,
`sending.js`, `live.js`, `scope.js`, `logs.js`, `ecu-logs.js` (the ECU's own logs in the Logs view),
`timeline.js` (what the Scope and Logs views share for moving about a recording), `search.js`, and for the dash `dash.js` (the view), `dash-kit.js` (what designs are drawn
with), `dash-designs.js` (the plain designs) and `dash-cars.js` (the three after real clusters). A dash
design is drawn on two sheets, what never moves behind what moves, so that a frame redraws only hands
and digits.

Not ours, and bundled: the typeface Michroma (`web/fonts/`, SIL Open Font License 1.1) for the figures
of the car designs, and a photographed surface grain from Poly Haven (`web/textures/`, CC0). The grid's
colour scale is ColorBrewer's "Spectral". The photographs the car designs were drawn from are not part
of this project; nothing of them is in it.

Tests (612; the thirteen for MCP need the second command, and one is skipped everywhere: see the end of the section above):

```sh
/usr/bin/python3 -I -B -m unittest discover -s tests -t .
uv run --no-project --python 3.14 --with "mcp>=2.3,<3" python -I -B -m unittest discover -s tests -t .
```

The tests that compare with FuelTech's code need `dotnet` and the built harness, and are skipped
without them; those and several others need FT Manager's sample files in `../installer-payload`.
No test touches this computer's USB: every ECU in them is the simulated one, also where the app is
made to take it for a real one.
