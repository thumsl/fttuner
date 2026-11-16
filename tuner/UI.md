# The page's rules

What the page (`fttune/web/`) holds to. Each rule came from the person who tunes with it, most of them more
than once; a change to the page keeps all of them.

## Still

- Nothing moves when state changes: a view switched, cells chosen, a message, a capture starting. Reserve the
  room for what may appear, or lay it over the page.
- A view fits its window. Scrolling happens at the edge of the page only, never inside a component. A table
  fits the room it has: check with about 30 columns by 26 rows, not only the 11-column sample.
- The top row holds in a small window: words become icons or counts, and the theme switch and the search
  button go before anything wraps or overlaps. The table and its charts stay in view there too.

## Quiet

- Marks are quiet: an edited cell marks its number, not its box; tags ("off", "extra") are small. FT Manager's
  help text sits folded at the bottom, because it is often wrong.
- Chrome is small: file actions live in the menu beside the logo, what is open (an ECU or a tune file) is told
  in the top row, and the sidebar holds the list and nothing else: no notes, no banners, no big buttons.
- What is used all the time is a visible button (Save to ECU), not a menu entry.
- Colour separates values clearly: several hues, never one ramp of a single hue.

## The list

- What is off is left out of the list and of the search. The preferences can list it, marked "off", and can
  allow changing it. A feature that is switched on shows everywhere at once.
- An entry that folds is only a label; one that holds a single thing opens that thing. The count beside an
  entry counts everything under it, pages too.
- Headings of ours in place of FT Manager's "Other functions". "Main" comes first, with the main tables and
  "Features (Map options)", the page that switches features on; Idle is a heading of its own.
- Few entries, each worth opening. A feature is one page: its settings and its tables together, never "Settings"
  beside an entry for each table. Small features that are set up or tuned together are one page of ours (fans and
  the fuel pump; prime pulse, engine start and post start), each part under its own name with FT Manager's blocks
  (`TOGETHER` in `screens.py`).
- A page stays short: a table of more than 100 cells keeps its own entry unless it is the page's only table; a
  feature with more than six small tables in use keeps them as entries; a page of ours holds at most 40 fields
  and six tables in use, or its parts are listed apart again. The main tables are always alone.
- The search finds a page by the words of everything on it: the names of its parts and tables, its settings,
  FT Manager's help for each part. A table on a page is found as itself and opens the page at it.
- Anything can be searched for: names, FT Manager's own names for things (InjFastDecayPulse, a setting's path,
  a channel's key), where things are, the views and the menu. It does not overwhelm: the best dozen come first,
  a few of each kind, and "Show all" adds the rest under them without moving them. A word in a name counts
  more than one in FT Manager's help.

## Pages of settings

- The blocks are FT Manager's. A field looks like what it is: a switch, a box to type in, buttons side by
  side for a few choices, a list for many. What does not apply is greyed and says what it waits for.
- Rows of blocks fill the width with one gap everywhere, and the blocks of a row are one height. A block that
  fits beside another goes beside it (`pages.js` packs them; a wide block sets its fields in columns).
- Fields of one kind are one width, whatever they offer.
- Buttons side by side never wrap one over another: where they do not fit that width, the field is a list
  (`pages.js` measures it, also when the window changes).
- Every box to type in has the room for a unit beside it, whether it has one or not, so that the boxes of a
  block line up. A box that waits for a switch beside it is greyed while that switch is off.
- FT Manager's note on a field is a small ⓘ after its name, the note its tip; never a paragraph among the
  fields.
- What is shown and not changed from here, and FT Manager's notes on a block, sit quietly at the foot of the
  block, as low as it reaches; a long note is cut to two lines, its tip holds the whole.
- A tip is the page's own (`data-tip`, `tips.js`), not the browser's `title`; what still has a `title` moves
  over when it is next touched.
- A page draws its tables under its blocks, one card each, with rows of one height: two to a row where each one's
  grid can be read in half the width (one without a partner, and a wider one, take the row), one to a row on a
  page narrower than 720 px. One of them is the table worked on (a quiet ring): the tools over the page, the keys and the live
  mark are its. The others show a copy of how they are drawn, and a press on one makes it the table and chooses
  the cell pressed. It never pulls a point of a curve: a press that picks a table changes nothing. A table that is
  off is not drawn: with the preferences it is a button that opens it alone.

## Tables

- Every table says what its rows, columns and cells are, with their units.
- A place on a table is told with its units, the way the headings write them: "6,000 rpm @ 0.6 bar", never bare
  numbers, which say nothing of what they are. A cell's value has its unit as well ("7.747 → 6.972 ms").
- Every tool has a button and a key, and the key is shown on the button (I, V, H, S, =, +, -, *, undo,
  select all).

## Words

- "ECU", never "unit": a unit is a unit of measurement.
- Plain names, no hedging: "Crank trigger", not "taken to be the crank trigger". A doubt belongs in the README.
- Key labels follow the platform: ⌘ on a Mac, Ctrl elsewhere.
- Every text is said in English, Spanish and Brazilian Portuguese (`web/lang/`, FT Manager's own words from its
  program). A label fits in all three: Portuguese and Spanish run longest, so the narrow window is checked in one.

## What lies over the page

- A modal sits in the middle of the window and blurs what is behind it.
- "N changes not saved" opens the list of those changes. "Agent on" opens the agent's panel: one click there
  switches the agent on, and a click on the label itself switches nothing off.
- What a person chose is kept over restarts (`prefs.json`).

## Live data and recordings

- Live data begins with the top row's values in the top row's order (the row itself is left out there), then
  the starred cards, marked with a slight yellow star, then the rest.
- A page takes the live values in only while it is on show. A tab behind another, or a window put away, lets
  go of its connection, and takes it up again when it is looked at: its traces begin again, and what was
  changed meanwhile is drawn. A browser keeps six connections to fttune for all its tabs together, so nothing
  on the page holds one for longer than an answer takes, but the live values of a page on show.
- A recording is moved about in directly: drag to move, zoom in and out around the pointer, a strip of the
  whole underneath with the part shown marked. It is drawn while it comes in. A log is a recording like the
  Scope's capture, moved about in the same way, with the same keys and buttons (`timeline.js` holds what both
  share).
- A log opens showing all of it; "The run" is a button.
- A log's strips share the height the window has: every channel ticked is in sight, and nothing there scrolls up
  or down, so the wheel over a strip only ever means closer or wider. With many ticked the strips are low: a
  name then says less, and in the lowest it lies over its line. Never a strip out of sight.
- Each channel shown has a colour of its own, the same on its strip and on its tick in the list, kept for as
  long as it is shown: a few cool hues, never the whole spectrum. The warm hues are the cuts'.
- The moment under the pointer is said once, on the time axis; each strip says only its value there.
- What takes long lies over the part it replaces, blurred, in a card that says what is being done and how far,
  with a way to stop it (Cancel, Escape). What was on show stays under it, and stays if it is stopped; as soon
  as there is something to look at, the layer goes, and what is still being done is said quietly in place.
- Cuts are one strip: every cause in a hue of its own, a band for as long as it cut (never thinner than 2 px, so
  one reading shows), its per cent filled in; the causes that cut are named in its head. Where the ECU noted
  what set a cut off (the safe mode), that is said in FT Manager's words: in the head, beside the band, and
  under the pointer. The other strips carry
  the same bands faintly, so that what the engine did when it cut is seen at once. A log in which nothing cut
  says so and draws no empty strip.

## Looking at a change

One scenario for `tools/shoot.mjs`, run once: a wide window (about 1512 by 900) and a narrow one (760 to 1000
wide), a dark and a light shot among them, with real presses and keys. Measure overflow
(`document.documentElement.scrollWidth` against `window.innerWidth`, a block's `getBoundingClientRect()`)
rather than judging it by eye. A second round only for what the first showed broken.
