// fttune, part of the page
// The tables view: the list of tables and features, a feature's page, and a table drawn as a grid.

import { $, api, app, ascending, CHART_BARE, CHART_LEAST, decimalsNeeded, esc, fmt, HEAT, inkOn, isDark, locate, rampAt, READABLE, SMALLEST, TRAIL, valueAt, withUnit } from './core.js';
import { liveIsFresh } from './connection.js';
import { drawSurface, ordinalColour, pull, renderLines } from './charts.js';
import { dropPick, paintTools, pick, settingValue } from './editing.js';
import { working } from './menu.js';
import { matches } from './search.js';

export const TAGS = {
  off: (why) => `<span class="tag" title="${esc(why || 'Not in use in this tune')}">off</span>`,
  extra: '<span class="tag" title="FT Manager’s own display list leaves this value out">extra</span>',
};

export function tableButton(table, label) {
  const off = table.in_use === false;
  return `<button type="button" data-parameter="${table.parameter}"${off ? ' class="unused"' : ''} title="${esc(off ? table.why : table.key)}"` +
    `${table.parameter === app.parameter ? ' aria-current="true"' : ''}>${esc(label)}${off ? TAGS.off(table.why) : ''}</button>`;
}

/** The tables the way FT Manager's menu groups them. Menus and features only fold; tables and overviews open. */
export function buildTableList() {
  const filter = $('table-search').value.trim().toLowerCase();
  const info = app.info, tables = info ? info.tables : [], features = info ? info.features : [];
  const wanted = tables.filter((t) => String(t.parameter) === filter ||
    matches(filter, [t.title, t.key, t.feature, t.group], t.in_use === false ? ['off'] : []));
  const offLast = (list) => list.slice().sort((a, b) => Number(a.in_use === false) - Number(b.in_use === false));
  const menu = (name, count, inner, holds) => {
    const open = Boolean(filter) || !app.closedGroups.has(name);
    // folded with the open item inside: the label carries the mark, so one still sees where one is
    return `<button type="button" class="group${!open && holds ? ' holds' : ''}" data-group="${esc(name)}" aria-expanded="${open}"><span class="name">${esc(name)}</span><span class="quiet">${count}</span><span class="twist"></span></button>` +
      (open ? `<div class="inside">${inner}</div>` : '');
  };
  let html = '';
  const main = wanted.filter((t) => t.main);
  if (main.length) html += menu('Main tables', main.length, offLast(main).map((t) => tableButton(t, t.title)).join(''), main.some((t) => t.parameter === app.parameter));
  const members = new Map();
  for (const table of wanted) {
    const key = table.bundle || '';
    if (!members.has(key)) members.set(key, []);
    members.get(key).push(table);
  }
  const menus = new Map(), alone = new Map();          // alone: how many features with tables each menu has
  for (const feature of features) if (members.has(feature.key || '')) alone.set(feature.group, (alone.get(feature.group) || 0) + 1);
  for (const feature of features) {
    const key = feature.key || '', inside = members.get(key);
    if (!inside) continue;
    if (!menus.has(feature.group)) menus.set(feature.group, { html: '', count: 0, holds: false });
    const into = menus.get(feature.group);
    into.count += inside.length;
    const holds = inside.some((t) => t.parameter === app.parameter) || (app.feature === key && app.parameter == null);
    into.holds = into.holds || holds;
    if (feature.tables === 1 && !feature.settings) { into.html += tableButton(inside[0], feature.name); continue; }   // one table and nothing else: it is that table
    if (alone.get(feature.group) === 1) {              // the only feature of its menu: no second level with the same name
      const here = app.feature === key && app.parameter == null;
      into.html += (key && feature.settings ? `<button type="button" data-feature="${esc(key)}"${here ? ' aria-current="true"' : ''}>Settings</button>` : '') +
        offLast(inside).map((t) => tableButton(t, t.title)).join('');
      continue;
    }
    const off = feature.on === false;
    const open = Boolean(filter) || app.openBundles.has(key);
    into.html += `<button type="button" class="bundle${off ? ' unused' : ''}${!open && holds ? ' holds' : ''}" data-fold="${esc(key)}" title="${esc(feature.name)}" aria-expanded="${open}">` +
      `<span class="name">${esc(feature.name)}</span><span class="quiet">${inside.length}</span>${off ? TAGS.off('Switched off in this tune') : ''}<span class="twist"></span></button>`;
    if (open) {
      const here = app.feature === key && app.parameter == null;
      // a page of its own only where there are settings to show; a feature that is just tables is just its tables
      const overview = key && feature.settings ? `<button type="button" data-feature="${esc(key)}"${here ? ' aria-current="true"' : ''}>Settings</button>` : '';
      into.html += `<div class="members">${overview}${offLast(inside).map((t) => tableButton(t, t.title)).join('')}</div>`;
    }
  }
  for (const [name, into] of menus) html += menu(name, into.count, into.html, into.holds);
  if (!wanted.length) {
    html = `<p class="none">${tables.length ? 'No table or feature matches.' : 'No tune is open, so there are no tables to show.'}</p>`;
  }
  $('table-list').innerHTML = html;
}

/** FT Manager's help page for a feature: FuelTech's words, shown as such. */
export function helpHtml(text) {
  return '<p class="caution">FuelTech’s own words, copied as they are and not checked. They are known to be wrong in places.</p>' +
    text.split('\n').map((line) => `<p>${esc(line)}</p>`).join('');
}

export function markCurrentTable() {
  buildTableList();
}

/** Clear the stage: whatever was on it (a table, a feature page) is taken down. */
export function clearStage() {
  app.trail = [];
  app.track = false;
  app.geometry = null;
  app.chart = null;
  app.now = null;
  app.nowRow = app.nowColumn = null;
  $('cursor').setAttribute('visibility', 'hidden');
  $('trail').innerHTML = '';
  $('table-readout').textContent = '';
  $('table-crumb').textContent = '';
  $('table-note').hidden = true;
  $('table-sub').hidden = true;                       // only a feature's page has a line under its name
  $('table-sub').textContent = '';
  $('table-title').removeAttribute('title');
  $('table-help').hidden = true;
  $('table-help').open = false;
  $('grid-wrap').hidden = $('table-tools').hidden = $('cell-tools').hidden = $('feature-page').hidden = $('table-empty').hidden = true;
  hideTooltip();
}

export async function showFeature(key) {
  app.feature = key;
  app.parameter = null;
  app.table = null;
  dropPick();
  app.openBundles.add(key);
  buildTableList();
  let page = null;
  try { page = await api(`/api/feature?item=${encodeURIComponent(key)}`); } catch { /* said below */ }
  if (app.feature !== key || app.parameter != null) return;          // something else was picked meanwhile
  clearStage();
  if (!page) {
    $('table-title').textContent = 'Tables';
    $('table-sub').textContent = '';
    $('table-empty').hidden = false;
    $('table-empty').textContent = 'This tune has no such feature.';
    return;
  }
  const rests = page.switches.map((s) => `${s.setting} is ${s.value}`).join(', ');
  $('table-crumb').textContent = page.group;
  $('table-title').innerHTML = `${esc(page.name)}${page.on === false ? TAGS.off('Switched off in this tune') : ''}`;
  $('table-sub').hidden = false;
  $('table-sub').textContent = [`${page.tables.length} tables`, page.settings.length ? `${page.settings.length} settings` : null,
    page.on === false ? `switched off in this tune (${rests})` : page.on === true ? `switched on (${rests})` : null].filter(Boolean).join(' · ');
  const settings = page.settings.length
    ? `<h2>Settings, as the tune stores them</h2><div class="settings">${page.settings.map((s) =>
      `<div><span title="${esc(s.setting)}">${esc(s.label || s.setting)}</span>${settingValue(s)}</div>`).join('')}</div>`
    : `<p class="sub">${page.settings_known ? 'fttune does not know yet which settings belong to this feature.' : 'Settings are read from tune files only so far, not from a unit.'}</p>`;
  const cards = `<h2>Tables</h2><div class="cards">${page.tables.map((t) =>
    `<button type="button" data-parameter="${t.parameter}"${t.in_use === false ? ' class="unused"' : ''} title="${esc(t.in_use === false ? t.why : t.key)}">${esc(t.title)}${t.in_use === false ? TAGS.off(t.why) : ''}</button>`).join('')}</div>`;
  const help = page.help ? `<details class="ft-help"><summary>FT Manager\u2019s own help text</summary><div>${helpHtml(page.help)}</div></details>` : '';
  $('feature-page').innerHTML = settings + cards + help;       // FuelTech's help last: it is not what the page is for
  $('feature-page').hidden = false;
}

export async function showTable(parameter, fresh = false) {
  const entry = app.info ? app.info.tables.find((t) => t.parameter === parameter) : null;
  if (entry && parameter !== app.parameter) app.openBundles.add(entry.bundle || '');
  if (parameter !== app.parameter) dropPick();           // chosen cells belong to the table they were chosen in
  app.parameter = parameter;
  app.feature = null;
  markCurrentTable();
  let table = null, problem = null;
  working.count += 1;
  $('busy').hidden = false;
  try {
    table = await api(`/api/table?parameter=${parameter}${fresh ? '&fresh=1' : ''}`);
  } catch (error) {
    problem = error.status === 404 ? 'This tune has no such table.' : `The table could not be read: ${error.message}.`;
  } finally {
    working.count -= 1;
    if (!working.count) $('busy').hidden = true;
  }
  if (app.parameter !== parameter) return;           // another table was picked meanwhile
  app.table = table;
  renderTable(problem);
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

export function renderTable(problem = null) {
  const table = app.table;
  clearStage();
  if (!table || !table.rows.length || !table.columns.length) {
    const nothing = app.info && app.info.tables.length ? 'Pick a table on the left.' : 'Tables appear here once a unit answers or a tune file is open.';
    $('table-empty').hidden = false;
    $('table-empty').textContent = problem || (table ? 'This table is empty in this tune.' : nothing);
    $('table-title').textContent = table ? table.title : 'Tables';
    if (table) $('table-title').title = `${table.key}, parameter ${table.parameter}`;
    return;
  }
  const listed = app.info.tables.find((t) => t.parameter === table.parameter) || {};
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

  const single = listed.feature && (app.info.features.find((f) => f.key === listed.bundle) || {}).tables === 1;
  const owner = app.info.features.find((f) => f.key === listed.bundle) || {};
  const named = single || !listed.bundle ? '' : ` \u203a ${owner.settings ? `<a href="#feature/${encodeURIComponent(listed.bundle)}">${esc(listed.feature)}</a>` : esc(listed.feature)}`;
  $('table-crumb').innerHTML = listed.group ? `${esc(listed.group)}${named}` : '';
  $('table-title').textContent = single ? listed.feature : table.title;
  $('table-title').title = `${table.key}, parameter ${table.parameter}`;      // FuelTech's internal name, on hover
  if (listed.in_use === false) {
    $('table-note').textContent = listed.why;
    $('table-note').hidden = false;
  }
  const lines = on.lines && !curve && !on.grid && !on.surface;       // only then does the scale stand for the rows
  const rowUnit = shape.rowUnit ? ` ${shape.rowUnit}` : '';
  $('scale-low').textContent = lines ? `${fmt(shape.rows[0], rowDecimals)}${rowUnit}` : withUnit(fmt(low, table.decimals), table.value_unit);
  $('scale-high').textContent = lines ? `${fmt(shape.rows[shape.rows.length - 1], rowDecimals)}${rowUnit}` : withUnit(fmt(high, table.decimals), table.value_unit);
  const steps = lines ? [0, 0.25, 0.5, 0.75, 1].map((share) => `rgb(${ordinalColour(share, dark).join(',')})`) : HEAT;
  $('scale-ramp').style.background = `linear-gradient(to right, ${steps.join(', ')})`;
  $('table-scale').style.visibility = span === 0 && !lines ? 'hidden' : 'visible';      // kept in place, so nothing shifts
  const feature = app.info.features.find((f) => f.key === listed.bundle);
  $('table-help').hidden = !(feature && feature.help);
  $('table-help').dataset.item = listed.bundle || '';
  $('table-help').querySelector('div').innerHTML = '';
  $('table-swap').hidden = curve;
  $('table-view').hidden = curve;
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
  $('curve').classList.toggle('can-pull', curve && app.info.edit.can);      // its points can be pulled up and down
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
  $('table-readout').innerHTML = `<span class="key"></span>Engine now at <b>${withUnit(fmt(rowValue, rowChannel.decimals), rowChannel.unit)}</b> and ` +
    `<b>${withUnit(fmt(columnValue, columnChannel.decimals), columnChannel.unit)}</b>: this table gives ` +
    `<b>${withUnit(fmt(value, table.decimals), table.value_unit)}</b> there`;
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
