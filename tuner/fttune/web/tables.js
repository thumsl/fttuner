// fttune, part of the page
// The tables view: the list of tables and features, a feature's page, and a table drawn as a grid.

import { $, api, app, ascending, CHART_BARE, CHART_LEAST, decimalsNeeded, esc, fmt, HEAT, inkOn, isDark, locate, prefs, rampAt, READABLE, SMALLEST, TRAIL, valueAt, withUnit } from './core.js';
import { t } from './i18n.js';
import { liveIsFresh } from './connection.js';
import { drawSurface, ordinalColour, pull, renderLines } from './charts.js';
import { dropPick, paintTools, pick } from './editing.js';
import { working } from './menu.js';
import { matches } from './search.js';

// (both made when shown, so that they are in the page's language)
export const TAGS = {
  off: (why) => `<span class="tag off" data-tip="${esc(why || t('Not in use in this tune'))}">${t('off')}</span>`,
  get extra() { return `<span class="tag" data-tip="${esc(t('FT Manager’s own display list leaves this value out'))}">${t('extra')}</span>`; },
};

/** Whether a table of the tune on show is in use (what is not is listed and changed only when a person chose so). */
export const tableOff = (parameter) => Boolean(app.info && (app.info.tables.find((one) => one.parameter === parameter) || {}).in_use === false);

/** The list as the app gives it, or, from a program older than this page, the tables alone under their old headings
 *  (each heading's id is its English name, which folding goes by). */
function menuOf(info) {
  if (info.menu && info.menu.length) return info.menu;
  const headings = new Map();
  for (const table of info.tables) {
    const id = table.main ? 'Main' : table.group || 'Other';
    if (!headings.has(id)) headings.set(id, { id, name: table.main ? t('Main') : table.group || t('Other'), items: [] });
    headings.get(id).items.push({ id: `t${table.parameter}`, name: table.title, table: table.parameter, off: table.in_use === false, why: table.why });
  }
  return [...headings.values()];
}

/** What of an entry is listed: itself with what is under it, leaving out what is off (unless that is to be listed)
 *  and what the filter does not match. Null if nothing of it is left. */
function listed(item, filter, offToo, above) {
  if (item.off && !offToo) return null;
  // a page is found by what is on it too: the tables drawn there, and the entries of FT Manager it puts together
  const on = [...(item.tables || []), ...(item.parts || [])].filter((thing) => offToo || !thing.off).map((thing) => thing.name);
  // ... and by FT Manager's own name for it (nodeInjFastDecayPulse), without the "node" all of them begin with
  const key = /^node[A-Z]/.test(item.id || '') ? item.id.slice(4) : '';
  const hit = !filter || matches(filter, [item.name, above || '', ...on, key], item.off ? ['off', t('off').toLowerCase()] : []);      // the tag's word, also as shown
  const under = (item.items || []).map((inner) => listed(inner, hit ? '' : filter, offToo, item.name)).filter(Boolean);
  const own = item.table != null || item.page;
  if (!under.length && !(own && hit)) return null;
  return { ...item, items: under, shown: own && hit };
}

/** How many things to open an entry holds: its page, its table, and those of what is under it. */
const count = (item) => (item.shown && (item.page || item.table != null) ? 1 : 0) + item.items.reduce((sum, inner) => sum + count(inner), 0);

/** Whether an entry of the list stands for a table: its own, or one its page holds. */
export const holdsTable = (item, parameter) => item.table === parameter || (item.tables || []).some((table) => table.table === parameter);

const holdsCurrent = (item) => (app.entry == null && app.parameter != null && holdsTable(item, app.parameter)) ||
  (item.page && item.id === app.entry) || item.items.some(holdsCurrent);

/** The page that draws a table, if one does (a table that is off is not drawn: it is opened on its own). */
export function pageOf(parameter) {
  const walk = (items) => {
    for (const item of items) {
      if (item.page && (item.tables || []).some((table) => table.table === parameter && !table.off)) return item.id;
      const found = walk(item.items || []);
      if (found) return found;
    }
    return null;
  };
  for (const heading of app.info ? menuOf(app.info) : []) {
    const found = walk(heading.items);
    if (found) return found;
  }
  return null;
}

function leaf(item, label) {
  const here = item.table != null ? item.table === app.parameter && app.entry == null : item.id === app.entry;
  const target = item.table != null ? `data-parameter="${item.table}"` : `data-page="${esc(item.id)}"`;
  return `<button type="button" ${target}${item.off ? ' class="unused"' : ''} title="${esc(item.off ? item.why || t('Not in use in this tune') : label)}"` +
    `${here ? ' aria-current="true"' : ''}><span class="name">${esc(label)}</span>${item.off ? TAGS.off(item.why) : ''}</button>`;
}

function entryHtml(item, filter) {
  const things = count(item);
  // one thing to open and nothing else: the entry is that thing, with nothing to unfold
  if (!item.items.length) return leaf(item, item.name);
  if (things === 1) {
    const only = item.shown ? item : (function find(at) { return at.shown && (at.page || at.table != null) ? at : at.items.map(find).find(Boolean); })(item);
    return leaf({ ...only, off: only.off }, item.name);
  }
  const open = Boolean(filter) || app.openBundles.has(item.id), holds = holdsCurrent(item);
  let html = `<button type="button" class="bundle${item.off ? ' unused' : ''}${!open && holds ? ' holds' : ''}" data-fold="${esc(item.id)}" title="${esc(item.off ? item.why || '' : item.name)}" aria-expanded="${open}">` +
    `<span class="name">${esc(item.name)}</span><span class="quiet">${things}</span>${item.off ? TAGS.off(item.why) : ''}<span class="twist"></span></button>`;
  if (open) {
    const own = item.shown && item.page ? leaf({ ...item, items: [] }, t('Settings')) : item.shown && item.table != null ? leaf({ ...item, items: [] }, item.name) : '';
    html += `<div class="members">${own}${item.items.map((inner) => entryHtml(inner, filter)).join('')}</div>`;
  }
  return html;
}

/** The list: our headings, under them FT Manager's entries. Headings and entries with more than one thing fold;
 *  what is not in use in this tune is left out unless the preferences say to list it. */
export function buildTableList() {
  const filter = $('table-search').value.trim().toLowerCase();
  const info = app.info, offToo = prefs().show_off;
  let html = '';
  for (const heading of info ? menuOf(info) : []) {
    const items = heading.items.map((item) => listed(item, filter, offToo)).filter(Boolean);
    if (!items.length) continue;
    const fold = heading.id || heading.name;              // a heading folds by its English name, kept over a change of language
    const open = Boolean(filter) || !app.closedGroups.has(fold), holds = items.some(holdsCurrent);
    html += `<button type="button" class="group${!open && holds ? ' holds' : ''}" data-group="${esc(fold)}" aria-expanded="${open}"><span class="name">${esc(heading.name)}</span><span class="quiet">${items.reduce((sum, item) => sum + count(item), 0)}</span><span class="twist"></span></button>` +
      (open ? `<div class="inside">${items.map((item) => entryHtml(item, filter)).join('')}</div>` : '');
  }
  if (!html) {
    html = `<p class="none">${info && info.tables.length ? t('No table or page matches.') : t('No tune is open, so there is nothing to list.')}</p>`;
  }
  $('table-list').innerHTML = html;
}

/** FT Manager's help page for a feature: FuelTech's words, shown as such. */
export function helpHtml(text) {
  return `<p class="caution">${t('FuelTech’s own words, copied as they are and not checked. They are known to be wrong in places.')}</p>` +
    text.split('\n').map((line) => `<p>${esc(line)}</p>`).join('');
}

export function markCurrentTable() {
  buildTableList();
}

/** Take down the table that is drawn, wherever it is: alone on the stage or in a card of a page. */
export function clearTable() {
  app.trail = [];
  app.track = false;
  app.geometry = null;
  app.chart = null;
  app.now = null;
  app.nowRow = app.nowColumn = null;
  $('cursor').setAttribute('visibility', 'hidden');
  $('trail').innerHTML = '';
  $('table-readout').textContent = '';
  $('grid-wrap').hidden = $('table-tools').hidden = $('cell-tools').hidden = true;
  $('grid-wrap').classList.remove('unused');
  hideTooltip();
}

/** Clear the stage: whatever was on it (a table, a page of settings) is taken down. */
export function clearStage() {
  undock();
  clearTable();
  $('table-crumb').textContent = '';
  $('table-note').hidden = true;
  $('table-sub').hidden = true;                       // only a page of settings has a line under its name
  $('table-sub').textContent = '';
  $('table-title').removeAttribute('title');
  $('table-help').hidden = true;
  $('table-help').open = false;
  $('feature-page').hidden = $('table-empty').hidden = true;
}

// ---- a table on a page ------------------------------------------------------------------------------------------
// A page draws its tables in cards. One of them at a time is the table: drawn by the code that draws a table alone,
// with everything that works on one (choosing cells, the tools, the live mark). The others show a copy of how it
// was drawn, which a press turns into the table.

/** Draw the table into a card of the page from now on. */
export function dock(card) {
  card.querySelector('.t-slot').replaceChildren($('grid-wrap'));
  app.card = card;
}

/** The table goes back to the stage, to be drawn there alone. */
export function undock() {
  if (!app.card) return;
  $('feature-page').before($('grid-wrap'));
  app.card = null;
}

/** The card the table is drawn in keeps a copy of how it looks, without what belongs to the table being worked on. */
export function leaveCopy() {
  const wrap = $('grid-wrap'), copy = wrap.cloneNode(true);
  for (const node of copy.querySelectorAll('.overlay, #lines-now, #lines-dot')) node.remove();     // the live mark
  for (const node of [copy, ...copy.querySelectorAll('[id]')]) node.removeAttribute('id');
  for (const node of copy.querySelectorAll('.sel, .hover, th.now')) node.classList.remove('sel', 'hover', 'now');
  const drawn = wrap.querySelector('canvas'), into = copy.querySelector('canvas');
  if (drawn && into && !drawn.hidden && drawn.width) {        // a canvas is copied blank: what it shows is drawn again
    into.width = drawn.width;
    into.height = drawn.height;
    into.getContext('2d').drawImage(drawn, 0, 0);
  }
  copy.inert = true;
  copy.classList.add('copy');
  wrap.before(copy);
}

/** What a table's rows, columns and cells are, in FT Manager's words. */
export function axesOf(table) {
  const axis = (name, unit) => (name ? `${name}${unit && unit.toLowerCase() !== name.toLowerCase() ? ` (${unit})` : ''}` : unit || '');
  const rowsAre = table.rows.length > 1 ? axis(table.row_name, table.row_unit) : '';
  const columnsAre = axis(table.column_name, table.column_unit), cellsAre = axis(table.value_name, table.value_unit);
  return [rowsAre ? t('rows: {what}', { what: rowsAre }) : '', columnsAre ? t('columns: {what}', { what: columnsAre }) : '',
    cellsAre ? t('cells: {what}', { what: cellsAre }) : ''].filter(Boolean).join(' · ');
}

export async function showTable(parameter, fresh = false) {
  if (parameter !== app.parameter) dropPick();           // chosen cells belong to the table they were chosen in
  if (parameter !== app.parameter || app.entry != null) openTo((item) => holdsTable(item, parameter));
  app.parameter = parameter;
  app.entry = null;
  app.page = null;
  markCurrentTable();
  let table = null, problem = null;
  working.count += 1;
  $('busy').hidden = false;
  try {
    table = await api(`/api/table?parameter=${parameter}${fresh ? '&fresh=1' : ''}`);
  } catch (error) {
    problem = error.status === 404 ? t('This tune has no such table.') : t('The table could not be read: {error}.', { error: error.message });
  } finally {
    working.count -= 1;
    if (!working.count) $('busy').hidden = true;
  }
  if (app.parameter !== parameter || app.entry != null) return;           // another table or a page was picked meanwhile
  app.table = table;
  undock();                                          // (from a card of the page that was on screen)
  renderTable(problem);
}

/** Unfold the list down to the entry that holds something, so that one sees where one is. */
export function openTo(holds) {
  const walk = (items, path) => {
    for (const item of items) {
      if (holds(item)) { for (const id of path) app.openBundles.add(id); return true; }
      if (item.items && walk(item.items, [...path, item.id])) return true;
    }
    return false;
  };
  for (const heading of app.info ? menuOf(app.info) : []) if (walk(heading.items, [])) break;
}

/** Where in the list a table is: "Heading › entry", or just the heading. */
export function placeOf(holds) {
  const walk = (items, path) => {
    for (const item of items) {
      if (holds(item)) return path;
      const found = item.items ? walk(item.items, [...path, item]) : null;
      if (found) return found;
    }
    return null;
  };
  for (const heading of app.info ? menuOf(app.info) : []) {
    const found = walk(heading.items, []);
    if (found) return { heading: heading.name, above: found };
  }
  return null;
}

/** Where a table alone on the stage sits in the list: the entries above it, and the page that holds it, if one does. */
function tablePlace(parameter) {
  const walk = (items, path) => {
    for (const item of items) {
      if (holdsTable(item, parameter)) return item.table === parameter ? path : [...path, item];
      const found = item.items ? walk(item.items, [...path, item]) : null;
      if (found) return found;
    }
    return null;
  };
  for (const heading of app.info ? menuOf(app.info) : []) {
    const above = walk(heading.items, []);
    if (above) return { heading: heading.name, above };
  }
  return null;
}

/** The table on screen the way it is drawn: as stored, or with its axes swapped. */
export function shapeOf(table, swapped) {
  if (!swapped) {
    return { rows: table.rows, columns: table.columns, cell: (r, c) => table.cells[r][c],
      rowUnit: table.row_unit, columnUnit: table.column_unit, rowChannel: table.row_channel, columnChannel: table.column_channel };
  }
  return { rows: table.columns, columns: table.rows, cell: (r, c) => table.cells[c][r],
    rowUnit: table.column_unit, columnUnit: table.row_unit, rowChannel: table.column_channel, columnChannel: table.row_channel };
}

/** Whether the table on screen can be changed: the tune can, and the table is in use (or a person chose to change what is off). */
export function canChange() {
  return Boolean(app.info && app.info.edit.can && app.table && (!tableOff(app.table.parameter) || prefs().edit_off));
}

export function renderTable(problem = null) {
  const table = app.table, inCard = Boolean(app.card);       // in a card of a page, the page has the stage's head
  if (inCard) clearTable(); else clearStage();
  if (!table || !table.rows.length || !table.columns.length) {
    if (inCard) return;                                      // (the page says so in the card)
    const nothing = app.info && app.info.tables.length ? t('Pick a table on the left.') : t('Tables appear here once an ECU answers or a tune file is open.');
    $('table-empty').hidden = false;
    $('table-empty').textContent = problem || (table ? t('This table is empty in this tune.') : nothing);
    $('table-title').textContent = table ? table.title : t('Tables');
    if (table) $('table-title').title = t('{key}, parameter {parameter}', { key: table.key, parameter: table.parameter });
    return;
  }
  const listed = app.info.tables.find((one) => one.parameter === table.parameter) || {};
  const curve = table.rows.length === 1;
  // a one-row table is always its curve over its row of numbers; any other shows the views that are switched on
  const on = app.on = { grid: curve || app.views.has('grid'), lines: curve || app.views.has('lines'), surface: !curve && app.views.has('surface') };
  const shape = app.shape = shapeOf(table, app.swapped && !curve);
  const dark = isDark();
  let low = Infinity, high = -Infinity;
  for (const line of table.cells) for (const value of line) { low = Math.min(low, value); high = Math.max(high, value); }
  app.low = low;
  app.high = high;
  const span = high - low;
  const rowDecimals = decimalsNeeded(shape.rows), columnDecimals = decimalsNeeded(shape.columns);

  app.gridShown = on.grid && !curve;
  const turned = app.swapped && !curve;
  for (const key of [...pick.cells]) {                    // the table may have been read again with another shape
    const [row, column] = key.split(',').map(Number);
    if (row >= table.rows.length || column >= table.columns.length) pick.cells.delete(key);
  }
  // cells changed in this session, in the table's own row and column numbers whichever way it is drawn
  const edited = new Set(app.info.edit.changes.filter((change) => change.kind === 'cell' && change.parameter === table.parameter)
    .map((change) => (app.swapped && !curve ? `${change.column},${change.row}` : `${change.row},${change.column}`)));
  if (on.grid) {
    // both axes are named in the one corner cell, stacked, so the cell is no wider than the row values under it
    const corner = `${shape.columnUnit ? `<span>${esc(shape.columnUnit)} \u2192</span>` : ''}${shape.rowUnit ? `<span>${esc(shape.rowUnit)} \u2193</span>` : ''}`;
    const written = app.gridTexts = { cells: [], columns: shape.columns.map((value) => fmt(value, columnDecimals)),
      rows: curve ? [] : shape.rows.map((value) => fmt(value, rowDecimals)),
      corner: curve ? [] : [shape.columnUnit, shape.rowUnit].filter(Boolean).map((unit) => `${unit} \u2192`) };
    let html = `<thead><tr>${curve ? '' : `<th class="corner">${corner}</th>`}`;
    written.columns.forEach((value, c) => { html += `<th data-c="${c}">${value}</th>`; });
    html += '</tr></thead><tbody>';
    shape.rows.forEach((_, r) => {
      html += `<tr>${curve ? '' : `<th data-r="${r}">${written.rows[r]}</th>`}`;
      shape.columns.forEach((__, c) => {
        const cell = shape.cell(r, c), shown = fmt(cell, table.decimals);
        written.cells.push(shown);
        const fill = rampAt(span ? (cell - low) / span : 0);
        const marks = [edited.has(`${r},${c}`) ? 'edited' : '', pick.cells.has(turned ? `${c},${r}` : `${r},${c}`) ? 'sel' : ''].filter(Boolean).join(' ');
        html += `<td data-r="${r}" data-c="${c}"${marks ? ` class="${marks}"` : ''} style="background:rgb(${fill.join(',')});color:${inkOn(fill)}">${shown}</td>`;
      });
      html += '</tr>';
    });
    $('grid').innerHTML = `${html}</tbody>`;
  }

  const place = inCard ? null : tablePlace(table.parameter);
  const off = listed.in_use === false;
  if (!inCard) {
    const above = place ? place.above.map((item) => (item.page ? `<a href="#page/${encodeURIComponent(item.id)}">${esc(item.name)}</a>` : esc(item.name))) : [];
    $('table-crumb').innerHTML = place ? [esc(place.heading), ...above].join(' \u203a ') : esc(listed.group || '');
    $('table-title').innerHTML = `${esc(table.title)}${off ? TAGS.off(listed.why) : ''}`;
    $('table-title').title = t('{key}, parameter {parameter}', { key: table.key, parameter: table.parameter });      // FuelTech's internal name, on hover
    const told = axesOf(table);                 // what the rows, the columns and the cells are, in FT Manager's words
    $('table-sub').hidden = !told;
    $('table-sub').textContent = told;
    if (off) {
      $('table-note').textContent = `${listed.why || t('Not in use in this tune.')} ${prefs().edit_off ? t('It can be changed all the same, as the preferences say.') : t('It is shown as it is and is not changed from here.')}`;
      $('table-note').hidden = false;
    }
  }
  $('grid-wrap').classList.toggle('unused', off);
  const lines = on.lines && !curve && !on.grid && !on.surface;       // only then does the scale stand for the rows
  const rowUnit = shape.rowUnit ? ` ${shape.rowUnit}` : '';
  $('scale-low').textContent = lines ? `${fmt(shape.rows[0], rowDecimals)}${rowUnit}` : withUnit(fmt(low, table.decimals), table.value_unit);
  $('scale-high').textContent = lines ? `${fmt(shape.rows[shape.rows.length - 1], rowDecimals)}${rowUnit}` : withUnit(fmt(high, table.decimals), table.value_unit);
  const steps = lines ? [0, 0.25, 0.5, 0.75, 1].map((share) => `rgb(${ordinalColour(share, dark).join(',')})`) : HEAT;
  $('scale-ramp').style.background = `linear-gradient(to right, ${steps.join(', ')})`;
  $('table-scale').style.visibility = span === 0 && !lines ? 'hidden' : 'visible';      // kept in place, so nothing shifts
  if (!inCard) {                              // on a page, the page has the help texts
    const home = place && place.above.length ? place.above[0] : null;    // the entry whose help page tells about this table
    $('table-help').hidden = !home;
    $('table-help').dataset.item = home ? home.id : '';
    $('table-help').querySelector('div').innerHTML = '';
  }
  // on a page these are for all of its tables: there whenever one of them has rows and columns
  const flat = inCard ? !app.cardsTurn : curve;
  $('table-swap').hidden = flat;
  $('table-view').hidden = flat;
  for (const button of $('table-view').children) button.setAttribute('aria-pressed', String(app.views.has(button.dataset.mode)));
  $('table-reload').hidden = app.info.source === 'file' || Boolean(app.info.viewing);
  $('grid-wrap').hidden = $('table-tools').hidden = false;
  $('cell-tools').hidden = !on.grid;                      // the tools for chosen cells belong to the grid
  paintTools();

  $('pane-grid').hidden = !on.grid;
  $('pane-charts').hidden = !(on.lines || on.surface);
  $('panes').classList.toggle('one-row', curve);        // not "curve": that is the chart's own class
  $('panes').classList.toggle('both', !curve && on.grid && (on.lines || on.surface));
  $('overlay').toggleAttribute('hidden', !app.gridShown);          // SVG elements have no .hidden of their own
  $('curve').toggleAttribute('hidden', !on.lines);
  $('curve').classList.toggle('many', on.lines && !curve);
  $('curve').classList.toggle('can-pull', curve && canChange());      // its points can be pulled up and down
  $('surface').hidden = !on.surface;
  app.track = !curve && shape.rowChannel != null && shape.columnChannel != null && ascending(shape.rows) && ascending(shape.columns);
  fitColumns();
  fitRows();
  if (on.lines) renderLines(shape, table, low, high);
  if (on.surface) drawSurface();
  if (app.track && app.gridShown) {
    $('trail').innerHTML = '<line visibility="hidden"></line>'.repeat(TRAIL - 1);      // shown once the engine is somewhere
    measureGrid();
  }
}

/** How wide a text is at some size in the grid's own figures at their heaviest, as the browser really draws it. */
export function widthOf(written, size) {
  const probe = $('grid-probe');
  probe.style.fontSize = `${size}px`;
  probe.textContent = written;
  return probe.getBoundingClientRect().width;
}

/** The widest of some texts. */
export function widestOf(texts) {
  let most = 0, widest = '';
  for (const written of [...new Set(texts)].sort((x, y) => y.length - x.length).slice(0, 4)) {
    const width = widthOf(written, 12);
    if (width > most) { most = width; widest = written; }
  }
  return widest;
}

/** Columns share the width there is. Where that is not enough for the numbers, they are drawn smaller, down to a
 *  size that can still be read; only then is the grid made wider than its room, to be scrolled sideways.
 *  Beside a chart, a table with many columns first takes more of the width, as long as the chart keeps a useful share. */
export function fitColumns() {
  const grid = $('grid'), panes = $('panes'), shape = app.shape, written = app.gridTexts;
  if (!shape || !written || !app.on.grid) return;
  grid.style.minWidth = '';
  panes.style.removeProperty('--grid-width');
  const columns = shape.columns.length;
  const cell = widestOf(written.cells.concat(written.columns)), row = widestOf(written.rows), corner = widestOf(written.corner);
  const headAt = (size) => (written.rows.length ? Math.max(widthOf(row, size) + 10, widthOf(corner, size * 0.84) + 10, 30) : 0);
  const needs = new Map();
  const need = (size) => {
    if (!needs.has(size)) {
      needs.set(size, headAt(size) + columns * (widthOf(cell, size) + (size > 10 ? 8 : 3)) + (columns + 2) * (size > 10 ? 2 : 1));
    }
    return needs.get(size);
  };
  let room = $('pane-grid').clientWidth;
  if (panes.classList.contains('both') && need(READABLE) > room) {
    const all = panes.clientWidth - 14;                      // 14: the line between the two and the room beside it
    // readable numbers if the chart can keep a good width; else smaller numbers; else a narrower chart; only then scrolling
    const wanted = need(READABLE) <= all - CHART_LEAST ? need(READABLE)
      : need(SMALLEST) <= all - CHART_LEAST ? all - CHART_LEAST : Math.min(need(SMALLEST), all - CHART_BARE);
    room = Math.max(room, Math.ceil(wanted));
    panes.style.setProperty('--grid-width', `${room}px`);
  }
  let size = 12;
  while (size > SMALLEST && need(size) > room) size -= 0.5;
  grid.style.setProperty('--cell-font', `${size}px`);
  grid.style.setProperty('--gap', `${size > 10 ? 2 : 1}px`);
  grid.style.setProperty('--head', `${Math.ceil(headAt(size))}px`);
  if (need(size) > room) grid.style.minWidth = `${Math.ceil(need(size))}px`;
}

/** Rows as tall as the room allows, within reason: the table fills the height it has and need not scroll inside. */
export function fitRows() {
  const rows = app.shape && app.on.grid ? app.shape.rows.length + 1 : 0;
  if (!rows) return;
  if (app.card) { $('grid').style.setProperty('--row', '26px'); return; }      // on a page, among others: rows of one height
  const wrap = $('grid-wrap'), stage = wrap.parentElement;
  const others = [...stage.children].filter((child) => child !== wrap && !child.hidden)
    .reduce((sum, child) => sum + child.offsetHeight + 12, 0);
  const each = Math.floor((stage.clientHeight - 28 - others - 18) / rows) - 2;
  $('grid').style.setProperty('--row', `${Math.min(34, Math.max(16, each))}px`);
}

/** Where the centres of the cells are, so the live mark can be put between them. */
export function measureGrid() {
  const shape = app.shape;
  if (!app.track || !shape) return;
  const first = $('grid').querySelector('td[data-r="0"][data-c="0"]');
  const last = $('grid').querySelector(`td[data-r="${shape.rows.length - 1}"][data-c="${shape.columns.length - 1}"]`);
  if (!first || !last) return;
  const inner = $('pane-grid').getBoundingClientRect(), a = first.getBoundingClientRect(), b = last.getBoundingClientRect();
  app.geometry = {
    x0: a.left - inner.left + a.width / 2,
    y0: a.top - inner.top + a.height / 2,
    dx: shape.columns.length > 1 ? (b.left - a.left) / (shape.columns.length - 1) : 0,
    dy: shape.rows.length > 1 ? (b.top - a.top) / (shape.rows.length - 1) : 0,
  };
}

export function setNow(axis, index) {
  const key = axis === 'r' ? 'nowRow' : 'nowColumn';
  if (app[key] === index) return;
  const header = (i) => $('grid').querySelector(`th[data-${axis}="${i}"]`);
  if (app[key] != null) { const old = header(app[key]); if (old) old.classList.remove('now'); }
  if (index != null) { const next = header(index); if (next) next.classList.add('now'); }
  app[key] = index;
}

/** Put the mark where the engine is on the table right now, whichever way the table is drawn. */
export function paintCursor() {
  const cursor = $('cursor'), shape = app.shape, table = app.table, on = app.on;
  const values = app.frame ? app.frame.values : {};
  const rowValue = shape ? values[shape.rowChannel] : undefined, columnValue = shape ? values[shape.columnChannel] : undefined;
  if (!app.track || !table || !liveIsFresh() || rowValue === undefined || columnValue === undefined) {
    if (app.now || cursor.getAttribute('visibility') !== 'hidden') {
      app.now = null;
      cursor.setAttribute('visibility', 'hidden');
      for (const line of $('trail').children) line.setAttribute('visibility', 'hidden');
      setNow('r', null);
      setNow('c', null);
      $('table-readout').textContent = '';
      const mark = document.getElementById('lines-now');
      if (mark) mark.setAttribute('visibility', 'hidden');
      if (on.surface) drawSurface();
    }
    return;
  }
  const r = locate(shape.rows, rowValue), c = locate(shape.columns, columnValue);
  const value = valueAt(shape, r, c);
  app.now = { r, c, rowValue, columnValue, value };
  const geometry = app.geometry;
  if (app.gridShown && geometry) {
    app.trail.push([r, c]);
    if (app.trail.length > TRAIL) app.trail.shift();
    const x = (point) => geometry.x0 + point[1] * geometry.dx, y = (point) => geometry.y0 + point[0] * geometry.dy;
    const lines = $('trail').children, points = app.trail;
    for (let i = 0; i < lines.length; i += 1) {
      const line = lines[i], from = points[i], to = points[i + 1];
      if (!to) { line.setAttribute('visibility', 'hidden'); continue; }
      line.setAttribute('visibility', 'visible');
      line.setAttribute('x1', x(from)); line.setAttribute('y1', y(from));
      line.setAttribute('x2', x(to)); line.setAttribute('y2', y(to));
      line.setAttribute('opacity', (0.55 * (i + 1) / (points.length - 1)).toFixed(3));
    }
    cursor.setAttribute('transform', `translate(${x([r, c])} ${y([r, c])})`);
    cursor.setAttribute('visibility', 'visible');
    setNow('r', Math.round(r));
    setNow('c', Math.round(c));
  }
  if (on.lines && app.chart) {
    const mark = document.getElementById('lines-now'), chart = app.chart;
    if (mark) {
      const x = chart.px(Math.min(chart.x1, Math.max(chart.x0, columnValue))), y = chart.py(value);
      mark.setAttribute('visibility', 'visible');
      mark.querySelector('line').setAttribute('x1', x);
      mark.querySelector('line').setAttribute('x2', x);
      for (const circle of mark.querySelectorAll('circle')) { circle.setAttribute('cx', x); circle.setAttribute('cy', y); }
    }
  }
  if (on.surface) drawSurface();
  const channel = (id) => app.channels.get(id) || { decimals: 0, unit: '' };
  const rowChannel = channel(shape.rowChannel), columnChannel = channel(shape.columnChannel);
  $('table-readout').innerHTML = `<span class="key"></span>${t('Engine now at <b>{row}</b> and <b>{column}</b>: {table} gives <b>{value}</b> there', {
    row: withUnit(fmt(rowValue, rowChannel.decimals), rowChannel.unit), column: withUnit(fmt(columnValue, columnChannel.decimals), columnChannel.unit),
    table: app.card ? esc(table.title) : t('this table'), value: withUnit(fmt(value, table.decimals), table.value_unit) })}`;
}

// hover readout for cells and curve points

export function hideTooltip() {
  $('tooltip').hidden = true;
  for (const marked of document.querySelectorAll('#grid .hover, #curve .hover')) marked.classList.remove('hover');
  const dot = document.getElementById('lines-dot');
  if (dot) dot.setAttribute('visibility', 'hidden');
}

export function showTooltip(event) {
  const shape = app.shape, table = app.table;
  const target = event.target.closest('[data-r][data-c]');
  let r, c;
  if (pull.at) return;                                   // a point is being pulled: its own readout is showing
  if (!shape || !table || pick.drag) { hideTooltip(); return; }
  if (target) {
    r = Number(target.dataset.r);
    c = Number(target.dataset.c);
  } else if (event.target.id === 'lines-hit' && app.chart) {      // many lines: the point nearest to the pointer
    const box = $('curve').getBoundingClientRect(), mx = event.clientX - box.left, my = event.clientY - box.top;
    let best = Infinity;
    shape.rows.forEach((_, i) => shape.columns.forEach((column, j) => {
      const distance = (app.chart.px(column) - mx) ** 2 + (app.chart.py(shape.cell(i, j)) - my) ** 2;
      if (distance < best) { best = distance; r = i; c = j; }
    }));
  } else {
    hideTooltip();
    return;
  }
  const curve = table.rows.length === 1;
  hideTooltip();
  const where = [curve ? null : withUnit(fmt(shape.rows[r], decimalsNeeded(shape.rows)), shape.rowUnit),
    withUnit(fmt(shape.columns[c], decimalsNeeded(shape.columns)), shape.columnUnit)].filter(Boolean).join(' · ');
  const tip = $('tooltip');
  tip.innerHTML = `<span class="where">${esc(where)}</span><br><b>${esc(withUnit(fmt(shape.cell(r, c), table.decimals), table.value_unit))}</b>`;
  tip.hidden = false;
  const box = tip.getBoundingClientRect();
  tip.style.left = `${Math.max(8, Math.min(window.innerWidth - box.width - 8, event.clientX + 14))}px`;
  tip.style.top = `${Math.max(8, event.clientY - box.height - 12)}px`;
  for (const selector of [`th[data-r="${r}"]`, `th[data-c="${c}"]`, `td[data-r="${r}"][data-c="${c}"]`]) {
    const node = $('grid').querySelector(selector);
    if (node) node.classList.add('hover');
  }
  if (curve) {
    const dot = $('curve').querySelector(`.dot[data-c="${c}"]`);
    if (dot) dot.classList.add('hover');
  } else if (app.chart) {
    const line = $('curve').querySelector(`.line[data-line="${r}"]`), dot = document.getElementById('lines-dot');
    if (line) line.classList.add('hover');
    if (dot) {
      dot.setAttribute('cx', app.chart.px(shape.columns[c]));
      dot.setAttribute('cy', app.chart.py(shape.cell(r, c)));
      dot.setAttribute('visibility', 'visible');
    }
  }
}

// ---- choosing cells of a table and changing them together ---------------------------------------
