# The page's rules

What the page (`fttune/web/`) holds to. Each rule came from the person who tunes with it, most more than once.
A change to the page keeps all of them.

## Still

- Nothing moves when state changes (a view switched, cells chosen, a message, a capture starting). Reserve the
  room, or lay it over the page.
- A view fits its window. Scrolling happens only at the page's edge, never inside a component. A table fits
  its room: check with about 30 columns by 26 rows, not only the 11-column sample.
- The top row holds in a small window: words become icons or counts, and the theme switch and search button
  go before anything wraps or overlaps. The table and its charts stay in view there too.

## Quiet

- Marks are quiet: an edited cell marks its number, not its box; tags ("off", "extra") are small. FT Manager's
  help sits folded at the bottom, because it is often wrong.
- Text sits in the middle of its box: a label in a button, a placeholder in a field, the state in its pill. The
  page has its own face (Inter, `web/fonts/`), the same on every system, since a system's own can set capitals
  high (Linux's Nimbus Sans); what is drawn on a canvas uses it too (`FONT` in `core.js`).
- Chrome is small: file actions live in the menu beside the logo; what is open (ECU or tune file) is told in
  the top row; the sidebar holds the list and nothing else (no notes, banners, big buttons).
- What is used all the time is a visible button (Save to ECU), not a menu entry.
- Colour separates values clearly: several hues, never a single-hue ramp.

## The list

- What is off is left out of the list and the search. The preferences can list it, marked "off", and allow
  changing it. A feature switched on shows everywhere at once.
- An entry that folds is only a label; one holding a single thing opens it. An entry's count counts everything
  under it, pages too.
- Our headings replace FT Manager's "Other functions". "Main" comes first, with the main tables and "Features
  (Map options)"; Idle is a heading of its own.
- Few entries, each worth opening. A feature is one page, settings and tables together: never "Settings"
  beside an entry per table. Small features set up or tuned together are one page of ours (fans and fuel pump;
  prime pulse, engine start and post start), each part under its own name with FT Manager's blocks (`TOGETHER`
  in `screens.py`).
- Pages stay short: a table over 100 cells keeps its own entry unless it is the page's only table; a feature
  with more than six small tables in use keeps them as entries; a page of ours holds at most 40 fields and six
  tables in use, or its parts are listed apart again. The main tables are always alone.
- Search finds a page by the words of everything on it: its parts' and tables' names, its settings, FT
  Manager's help for each part. A table on a page is found as itself and opens the page at it.
- Anything can be searched for: names, FT Manager's own names (InjFastDecayPulse, a setting's path, a
  channel's key), where things are, the views and the menu. The best dozen come first, a few of each kind;
  "Show all" adds the rest below without moving them. A word in a name counts more than one in the help.
- A channel is found by its name in each of the three languages, as FT Manager's program says it, and by its key:
  FT Manager's names are not alike from one language to another (the O2 target is "Sonda objetivo" in Spanish and
  "Alvo do malha fechada" in Portuguese; "S Cil. 01" beside "Sonda cil 02"), so that "sonda" or "o2" finds them all.
- A view is found by its name, and by the words of what it is for where its name does not say it (Diagnostics by
  "test", "output", "injector", "chicote": `ALSO` in `search.js`), a little behind what is called so.
- What the view on show shows comes first, then a few of the rest: the Tables view's pages, tables and
  settings; Live data's live values; the Logs view's log files. The views and the menu rank among the view's own.

## Pages of settings

- The blocks are FT Manager's. A field looks like what it is: a switch, a box to type in, side-by-side buttons
  for a few choices, a list for many. What does not apply is greyed and says what it waits for.
- Rows of blocks fill the width with one gap everywhere; the blocks of a row are one height. A block that fits
  beside another goes there (`pages.js` packs them; a wide block sets its fields in columns).
- Fields of one kind are one width, whatever they offer.
- Side-by-side buttons never wrap: where they don't fit, the field becomes a list (`pages.js` measures, also
  on resize).
- Every number box has room for a unit, whether or not it has one, so a block's boxes line up. A box waiting on
  a switch beside it is greyed while the switch is off.
- FT Manager's note on a field is a small ⓘ after its name, the note its tip; never a paragraph among fields.
- What is shown but not changed here, and FT Manager's notes on a block, sit quietly at the block's foot; a
  long note is cut to two lines, its tip holds the whole.
- Tips are the page's own (`data-tip`, `tips.js`), not the browser's `title`; a leftover `title` moves over
  when next touched.
- A page draws its tables under its blocks, one card each, rows of one height: two to a row where each grid
  reads in half the width (one without a partner, or a wider one, takes the row); one per row under 720 px. One
  is the table worked on (a quiet ring): the tools, keys and live mark are its. The others show a copy; a press
  on one makes it the table and chooses the cell pressed, and never pulls a curve point (picking a table changes
  nothing). A table that is off is not drawn; with the preferences it is a button that opens it alone.

## Tables

- Every table says what its rows, columns and cells are, with units.
- A place on a table is told with its units, as the headings write them: "6,000 rpm @ 0.6 bar", never bare
  numbers. A cell's value has its unit too ("7.747 → 6.972 ms").
- Every tool has a button and a key, and the key is shown on the button (I, V, H, S, =, +, -, *, undo,
  select all).
- The arrow keys move the chosen cell over the grid as it is drawn, Shift with them takes the block from where it
  began (with nothing chosen, the first cell is). On a page of settings they scroll it until a cell is chosen.

## Words

- "ECU", never "unit": a unit is a unit of measurement.
- Plain names, no hedging: "Crank trigger", not "taken to be the crank trigger". Doubts belong in the README.
- Key labels follow the platform: ⌘ on a Mac, Ctrl elsewhere.
- Every text exists in English, Spanish and Brazilian Portuguese (`web/lang/`; FT Manager's own words from its
  program). A label fits in all three: Portuguese and Spanish run longest, so check the narrow window in one.

## What lies over the page

- A modal sits in the middle of the window and blurs what is behind.
- While fttune does not answer, nothing empty is shown: the page lies blurred under a card that says how to start
  fttune and that the page connects by itself, looking for it meanwhile; for the page served from the web, what the
  browser asks first, or that it keeps the page out, and while it has not let it in, to allow it if asked (a
  question closed unanswered refuses nothing, and looks like an fttune not running). The page from the web that
  has not yet found an fttune offers the app for the visitor's system first (a button for each of its files, and
  how to open it the first time); the commands of the repository are folded under Advanced. An fttune that was the
  installed app is started again from the system, not by a command; one being updated says so. The layer is there from the first paint, so the page is never
  seen sharp and then blurred; only the card fades in. The port of an fttune started with --port is set under
  Advanced on the card (kept in the browser), not only in the address.
- "N changes not saved" opens the list of those changes. "Agent on" opens the agent's panel: one click there
  switches the agent on; a click on the label itself switches nothing off.
- An ECU that goes away takes nothing off the page: its tune stays on show and can be changed, the top row says *ECU
  away* and since when the tune is known, and the count reads "N changes for the ECU". When it is back with something
  to decide, its sheet lies over the page by itself, once: three groups, each with its tick and its count, a
  difference a line (a table with how many cells and where, in the table's own units; a setting with what it holds
  and what it would hold). What would be written is ticked; what the ECU changed itself is not. *Write N to the ECU*
  says how many; *Take the ECU's tune* asks once more in place. Closed with *Not now*, the top row keeps *Write to
  the ECU…*, which opens it again. A tune file gets the same sheet from the menu, never by itself.
- What a person chose is kept over restarts (`prefs.json`).

## Live data and recordings

- Live data begins with the top row's values in its order (the row itself is hidden there), then the starred
  cards (a slight yellow star), then the rest.
- A live value the search finds opens Live data with all its cards, that one brought into sight and ringed for a
  moment; one the ECU does not send opens the list to ask for it.
- A page takes live values in only while it is on show. A tab behind another, or a window put away, lets go of
  its connection and takes it up again when looked at: its traces begin again, and what changed meanwhile is
  drawn. A browser keeps six connections to fttune across all its tabs, so nothing on the page holds one
  longer than an answer takes, except the live values of a page on show.
- A recording is moved about directly: drag to move, zoom around the pointer, a strip of the whole underneath
  with the part shown marked. It is drawn as it comes in. A log is a recording like a Scope capture, with the
  same moves, keys and buttons (`timeline.js` holds what both share).
- A log opens showing all of it; "The run" is a button.
- The logs on the ECU and on this computer are two tabs over one list, so that the channels under it keep the
  room; the ECU's is greyed while there is none, and the tab chosen is remembered.
- The channels ticked are listed first, in the order of their strips, whatever is looked for; a tick moves its row
  there, and the rows under it stay where they are. A row ticked or let go of keeps its place while the pointer is
  on it (a channel is shown and hidden again to see what it does); it moves once the pointer leaves it, and the
  row then under the pointer stays where it is.
- What the tables of the log's own tune give at each moment are channels too, listed under *From the tune* after
  *Computed*, folded until asked for (a tune has many tables; looked for, they are listed), each called *Tune:* and
  the table's name, with the fuel's or the timing's said where two are called the same. Past the end of a table's
  axis a place is said as that end with ≥ or ≤ ("≥ 16.00 V").
- Channels worked out from the log's are listed under *Computed*, after the cuts: FT Manager's math channels, the
  power estimate and channels of one's own (✎ with the pointer on the row). Its heading holds *⚙ Estimate* (the
  estimate's settings, a sheet laid out as autotune's), and so does each of the estimate's rows with the pointer on
  it; its last row is *＋ New channel from a formula* (a sheet: name, unit, decimals, the formula, the log's channels
  offered after `[` in a room of fixed height, and what it gives over the log, said as it is typed). Where a channel
  worked out has no number, its line has a gap and the pointer's value is "–".
- Values are shown in the units chosen in their own sheet (menu, *Units…*): a kind on each line, one list of one
  width each, first *Same as the ECU* (what its own screen shows; a log follows its tune). Live data, logs, the top
  row and the dash convert; tables and settings stay in the ECU's units.
- An option or button that takes something from the ECU or the tune says so plainly: "Same as the ECU (bar)", "Same
  as the tune (Ethanol)"; a box that may be left blank says what is used then ("Left blank, …"), never "Empty:".
- A log's strips share the window's height: every ticked channel is in sight, nothing scrolls vertically, so
  the wheel over a strip only ever zooms. A line takes its strip's whole height: its name, unit and range lie over
  it, each on a little of the surface. With many ticked the strips are low and names say less. Never a strip out
  of sight.
- A strip is drawn on the scale of the part shown, and its range is that part's lowest and highest reading: looked
  at closer, a lambda of 0.7 to 0.8 fills its strip though the whole log reaches 9.99 where the fuel was cut. A scale
  spans at least ten steps of the last decimal shown, widened within what the whole log reaches, so that a reading
  that hardly moves stays calm and a closed throttle lies low; a switch or a state keeps the whole log's. Lines
  sharing a scale say its lowest and highest, each in the colour of the channel that read it; lines each on their
  own say each one's after its name.
- A channel that rests at nought (a third of its readings or more, as a correction does) has a dashed nought line
  and is filled faintly in its colour where it is off nought: where it acts stands out in the lowest strip. One
  going either side of nought has the line.
- Any channels can share a strip: a channel dragged onto another in the list is drawn in its strip, on one scale
  where they share a unit, each line on its own where not (each name then says its unit). Dragged between the rows
  of those shown it moves there, up among them it is shown, out of them it is not. Nothing in the list moves while
  dragging: a line says where it would go, a ring which strip it would join, words beside the pointer what the
  drop does. Joining takes the middle of a row and holds while the pointer stays well inside it, so that joining
  and moving do not flicker. ⊕ (with the pointer on its row) draws a channel in the strip of its kind: of its
  unit, the one FT Manager lists nearest (each cylinder's EGT, spark, injection; a unit alone does not tell, the
  engine's and the air's temperature are °C too); ⊖ gives it its own again. One drawn in another's strip is
  listed under that strip's first; under the pointer each says its value in its colour.
- Channels FT Manager's keys make one family but for a number (each cylinder's EGT, spark, injection; each bank's;
  #1 and #2), of one unit and kind, are one row of the list, called as most of them are with their numbers as a
  range ("Sonda cil 1–16"): ticked, all of them are shown in one strip; ▸ lists each under it, ▾ folds them again;
  dragged, all of them go. A strip that is a whole family is one row among those shown too, and a member ticked
  alone joins its family's strip. A strip of more than four of one family says the family's name, and under the
  pointer how far apart they are: the lowest and the highest, each in its colour.
- Views keep the channels shown, their order and shared strips, under a name (prefs); their list lies over the
  channels. A log opens with what the last one showed, as far as it has those channels.
- A log is called by its file's name, ".ftml" left out: one read out of an ECU is "Log 5, 2026-11-18 21h40" until
  renamed, the mark the ECU's list knows it by kept at the end of its file name and left out on the page. ✎ beside
  its name, F2 or a double-click renames it in place, and its file with it. In the list a log is its name on one
  line, its size and source under it.
- Each channel shown has its own colour, the same on its strip and its tick, kept while it is shown: a few cool
  hues, never the whole spectrum, and no two alike in one strip. Warm hues are the cuts'.
- The moment under the pointer is said once, on the time axis; each strip says only its value there.
- A press on a strip puts the cursor there, a press on a strip's lowest or highest reading where that was (the
  pointer resting on one shows where first); a press on the cursor, or Escape, takes it away (on its line the
  pointer is a hand and the line stands out). Its line is a little stronger than the pointer's and marked on the
  strip of the whole too; with the pointer off the strips, its moment and values are said. While it is in sight,
  zooming (the wheel, `+`, `−`) keeps it where it is; without it, zooming keeps the moment under the pointer.
- With the cursor put, `←` `→` move the cursor (Shift: ten times as far) and the part on show follows it; with none
  they move the part on show.
- The tune beside a log (*Tune*, `T`) is off until asked for, and stays as it was left: by default the strips have
  the whole width. Open, it sits beside the strips, which keep every ticked channel in sight in what is left; in a
  narrow window it lies above them. Its map keeps its room whatever is shown: the lines over and under it have fixed
  heights, a note too long for its two lines is cut. Three tables are one press each (*Fuel*, *Ignition*, *Lambda
  target*), the others a list (*More…*); the layers have the keys `1` to `4` as Autotune's have.
- On that map a ring is where the engine was at the moment looked at (the mark the Tables view puts where the engine
  is), a thin line its path over the part on show; the row and the column nearest to it are said in bold. Every cell
  says its number: the figures are all of one size, the largest at which the longest fits its cell, and only under
  6.5 px does a cell show its colour alone. The line between strips and panel is dragged for more room (70 % for the
  panel at first, never narrower than its tabs and tools need); a double press puts it back. Under the map, one line
  says the moment (where, what the table gives, what the ECU recorded), the next the cell under the pointer or what
  is chosen (several: how many, their average, from what to what).
- Cells are chosen there as on the Tables view's grid: a press, a drag or Shift for a block, ⌘ or Ctrl to add a cell
  or let go of one, a heading for its row or column, the corner for all, Escape to let go. Every strip marks the
  stretches behind what is chosen, in the ring's colour, faintly.
- *Table* is a table to work on, not a picture of one: under it the Tables view's own tools (copies of its buttons:
  the same words, tips and keys), a double press types a number into a cell, an edited cell marks its number. They
  have the room the other layers' notes and foot have, so the map keeps its own; in a narrow panel they lose the marks
  of their keys first, then take a second row. What stands in the way of a change is said in the line over them (the
  log's own tune is shown, with *Open this log's tune*; the tune is read-only), and so is that a change goes to the
  ECU at once.
- A press on the map gives it the keys, shown by a quiet ring as round the table worked on of a page: the arrows move
  the chosen cell (Shift: take the block), `+` `-` `=` `*` `I` `V` `H` `S` are the tools', ⌘A is all of the table. A
  press beside the panel, or Escape, gives them back to the log (its arrows, its zoom). ⌘Z takes the latest change
  back whenever the panel is open, and says what it was where the map does not show it.
- What a log suggests is a layer like the others, never a change: *Suggested* shows what every cell holds, quietly,
  and in the cells with a suggestion by how much it would move them; *Apply* says how many cells it writes (those
  chosen, or all) and where to (this log's tune, when that is not the one on show), and is that layer's only button
  that changes the tune. A cell carried from its neighbours is lighter, with a dashed edge, as in Autotune; what is
  said of a cell says whether its own readings count ("lean by", with their seconds) or it only follows the cells
  around it. Why nothing is suggested, what was left out (a battery voltage the tune does not cover, with the button
  that counts it all the same) and what to look at before applying (fuel taken off cells with boost) are said in the
  panel, in place, one line each, cut where too long, whole in its tip.
- What takes long lies over the part it replaces, blurred, in a card saying what is being done and how far, with
  Cancel (and Escape). What was on show stays under it, and stays if cancelled. As soon as there is something
  to look at, the layer goes and what is still going on is said quietly in place.
- Cuts are one strip: each cause its own hue, a band for as long as it cut (never thinner than 2 px, so one
  reading shows), its per cent filled in; the causes are named in its head. Where the ECU noted what set a cut
  off (the safe mode), that is said in FT Manager's words: in the head, beside the band, under the pointer. The
  other strips carry the same bands faintly. A log where nothing cut says so and draws no empty strip.

## Inputs and outputs

- A card for the outputs of each wire colour (blue, gray, yellow) and one for the white inputs, side by side as far
  as the window has room; the cards of a row are one height. Only what is in use is listed: an output with no
  function and an input that measures nothing are left out.
- A pin is called as FuelTech's harness calls it, colour and number ("Gray 1", "Branco 3"), with a dot of the wire's
  colour; what it does is said in FT Manager's own words, cut where too long, whole in its tip.
- Every row keeps its height and its columns: a lamp for an output's pin (hollow off, filled on, a warning mark for
  a fault), a voltage and a reading for an input (the reading only where the ECU sends that channel; nothing where
  it does not). Numbers that change use tabular figures.
- *Test* acts only while it is held, with the mouse or with Space or Enter: it turns orange and its output's lamp
  goes on; letting go anywhere, Escape, another window or another view ends it. It never latches.
- Nothing is switched on until *Test outputs* is on, and that asks first, in a sheet: what a test does, then what
  to know of each kind of output this ECU has, with how long a hold of that kind lasts. The cautions are said
  there once and in each output's tip, never as banners on the view.
- One line under the head, of one height, says what counts right now: the output held, for how long and how long
  it has left; what ended the last test; why nothing can be tested (the engine runs, the ECU is on USB power);
  else what to do. The engine's state is said in the head, beside the switch.
- A simulated ECU's engine is stopped and started from a button in the head, shown for a simulated ECU only.

## Autotune

- The fuel table is the centre, drawn as the Tables view draws a table (headings, the engine's row and column,
  its ring). It fits its window at 32 by 32 cells: the figures go before a cell would need scrolling, the colour
  stays.
- One layer at a time (Changed, Error, Coverage, Table; keys 1 to 4). Changed and Error share one diverging ramp,
  symmetric round nought: warm is fuel added or lean, cool is fuel removed or rich. A cell with nothing to show
  is the plain surface, never the ramp's middle.
- A mark means the same on every layer: a ring where the engine is, a dashed ring where the sensor's reading
  belongs, a fading bright edge on a cell just written, a veil outside the window, a top-right corner mark at a
  cell's limit, an orange low-left mark where lambda did not answer to two corrections, lighter with a dashed
  edge when carried from neighbours, hollow for a proposal.
- The gate row's eight marks keep their places, lit while their condition holds, the one holding learning back
  ringed. Its sentence, the legend, the line under the map and the cards' rows keep their size; numbers that
  change several times a second use tabular figures.
- Start and Stop are one button as wide as the wider word; "Put back" asks once more in place.
- The settings fit a wide window without scrolling: blocks as cards in two columns, a setting per line (name, ⓘ
  with its tip, box, unit). Advanced is folded at first and keeps its room folded; in a narrow window the blocks
  stack.
- A dead time the ECU does not give is marked in the line of facts (the whole pulse is then scaled), its tip
  saying to give it in the settings.

## Looking at a change

One scenario for `tools/shoot.mjs` (`CHROME=/usr/bin/chromium` on Linux), run once: a wide window (about 1512
by 900) and a narrow one (760 to 1000 wide), a dark and a light shot among them, with real presses and keys.
Measure overflow (`document.documentElement.scrollWidth` against `window.innerWidth`, a block's
`getBoundingClientRect()`) rather than judging by eye. A second round only for what the first showed broken.
