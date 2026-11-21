// fttune, part of the page
// The tuning view of the Logs view: beside the strips, a table of the tune with the place the engine was at the moment
// looked at, its path over the part of the log on show, and for the main fuel table what the log says its cells should
// hold (Autotune's rules over the log's readings: logtune.py), to be applied to the tune on show. On the layer that
// shows the table as it is, the map is a table to work on, with the Tables view's own tools for the cells chosen.

import { $, api, app, decimalsNeeded, esc, fmt, FONT, inkOn, MAC, post, prefs, rampAt, sized, store, withUnit } from './core.js';
import { t } from './i18n.js';
import { afterEdit, blockOver, pick } from './editing.js';
import { tableOff } from './tables.js';
import { busyWith, notify } from './menu.js';
import { redraw } from './app.js';
import { openAutotuneSettings } from './autotune.js';
import { logs, refitLogs } from './logs.js';

const KEPT = 'fttune-log-tune';        // whether the panel is open, kept in this browser as the tab of the logs is
const KEPT_VOLTS = 'fttune-log-tune-volts';      // whether readings at a battery voltage the tune does not cover are counted
const LAYERS = ['table', 'coverage', 'error', 'suggested'];       // the last two for the main fuel table only
const SMALLEST = 6.5;                  // the smallest figures drawn in a cell, px; below it a cell shows its colour alone
const SPAN = 30;                       // seconds of readings at which the coverage ramp ends
const FULL = 5;                        // per cent at which the ramp of an error or a change ends, at the least

// on: the panel is open. file: the log it is of. tables: those the log can be followed on. parameter: the one on show.
// place: what the app said of it over the part of the log on show (the table, the engine's path, seconds in each
// cell). suggest: what the log says the main fuel table should hold (whole: from the whole log, else from the part on
// show), by: its cells by "row,column". chosen: cells chosen on the map, as "row,column" (anchor: the two ends of
// what a Shift-press reaches back to; cursor: the cell an arrow key moves on from). keys: the map has the keys, from
// a press on it until one beside the panel, or Escape. over: the cell under the pointer. geometry: where the map is
// drawn. armed, last: which of set, add, subtract and multiply Enter carries out with the number typed. working:
// a change is on its way. toolSaid: what there is to tell about the last one.
export const panel = { on: store.get(KEPT) === '1', file: null, tables: null, parameter: null, layer: 'table', place: null,
  suggest: null, by: new Map(), whole: true, chosen: new Set(), anchor: null, cursor: null, keys: false, over: null, geometry: null,
  asked: 0, suggested: 0, timer: 0, said: '', busy: false, moment: null, armed: null, last: 'set', working: false, toolSaid: null,
  volts: store.get(KEPT_VOLTS) === '1' };

const tableNow = () => (panel.tables || []).find((one) => one.parameter === panel.parameter) || null;
const KEPT_SHARE = 'fttune-log-tune-share';      // how much of the stage the panel takes, where a person dragged it
const LIMIT = 1, HELD = 2, SCATTERED = 4;        // a cell's flags, as Autotune gives them (autotune.py)
/** Autotune's settings as the app has them: what the suggestions go by. */
const tuning = () => (app.info && app.info.prefs && app.info.prefs.autotune) || {};

/** A cell's error as it counts: as the log read it, or, where the tune on show holds something else in that cell than
 *  the log ran on, as it would read with what the cell holds now. */
const errorOf = (cell) => (cell.error_now != null ? cell.error_now : cell.error);

/** What a cell of the suggestions has of its own: 'read' (readings enough to count, by Autotune's "evidence"), 'few'
 *  (some, too few to count: what is suggested for it, if anything, is what the cells around it were given), 'none'. */
function own(cell) {
  if (!cell || cell.error == null) return 'none';
  if (cell.how === 'measured' || cell.how === 'guard') return 'read';
  if (cell.how === 'carried') return 'few';
  return cell.seconds >= (tuning().evidence_s || 0) ? 'read' : 'few';
}
// Autotune's settings as the app has them now: what was suggested is worked out again whenever they are other ones
// than it was worked out with, whoever changed them (the settings' sheet, the Autotune view, an agent, another tab)
const settingsNow = () => JSON.stringify((app.info && app.info.prefs && app.info.prefs.autotune) || null);
const isFuel = () => { const now = tableNow(); return Boolean(now && now.tab === 'fuel'); };
const layerShown = () => (isFuel() || LAYERS.indexOf(panel.layer) < 2 ? panel.layer : 'table');
const ending = (text) => (/[.!?]$/.test(text) ? text : `${text}.`);
const signed = (value, decimals) => `${value > 0.5 * 10 ** -decimals ? '+' : ''}${fmt(value, decimals)}`;
const key = (r, c) => `${r},${c}`;

/** The value along an axis at a place on it with a fraction between two of its points. */
function along(axis, place) {
  const low = Math.max(0, Math.min(axis.length - 1, Math.floor(place))), high = Math.min(axis.length - 1, low + 1);
  return axis[low] + (axis[high] - axis[low]) * (place - low);
}

/** A place on the table as its headings write it: "3,180 rpm @ −0.38 bar"; a curve has only its columns. */
function placeSaid(table, r, c, exact = false) {
  // a place past the first or last value of an axis is said as that end, marked as lying at or beyond it (the battery
  // at 16.7 V on a table that ends at 16 V reads "≥ 16.00 V"): the table says nothing further out
  const beyond = (axis, at) => (exact || axis.length < 2 ? '' : at >= axis.length - 1 ? '≥ ' : at <= 0 ? '≤ ' : '');
  const column = beyond(table.columns, c) + withUnit(fmt(exact ? table.columns[c] : along(table.columns, c), exact ? decimalsNeeded(table.columns) : Math.max(2, decimalsNeeded(table.columns))), table.column_unit);
  if (table.rows.length < 2) return column;
  return `${beyond(table.rows, r)}${withUnit(fmt(exact ? table.rows[r] : along(table.rows, r), exact ? decimalsNeeded(table.rows) : 0), table.row_unit)} @ ${column}`;
}

// ---- asking the program ----------------------------------------------------------------------------------------

const query = (path, more = '') => api(`/api/log/${path}?file=${encodeURIComponent(panel.file)}${more}`);

async function loadTables() {
  const file = panel.file;
  panel.said = '';
  try {
    const answer = await query('tables');
    if (panel.file !== file) return;
    panel.tables = answer.tables;
  } catch (error) {
    if (panel.file !== file) return;
    panel.tables = [];
    panel.said = ending(error.message);
  }
  // the table that was on show stays, where this log has it; else the main fuel table, else the first there is
  const kept = panel.tables.find((one) => one.parameter === panel.parameter) || panel.tables.find((one) => one.tab === 'fuel') || panel.tables[0];
  panel.parameter = kept ? kept.parameter : null;
  if (!panel.tables.length && !panel.said) panel.said = t('This log cannot be followed on a table: it carries no tune, or did not record what runs along its tables’ axes.');
  panel.place = null;
  renderHead();
  loadPlace();
}

/** The table on show, the engine's path over it and the seconds spent in each cell, for the part of the log on show. */
async function loadPlace() {
  const range = logs.range, parameter = panel.parameter;
  if (!panel.on || !panel.file || parameter == null || !range) { render(); return; }
  const asked = panel.asked += 1, points = Math.max(300, Math.min(1500, Math.round(($('tp-canvas').clientWidth || 600) * 2)));
  try {
    const answer = await query('place', `&parameter=${parameter}&start=${range[0]}&end=${range[1]}&points=${points}`);
    if (asked !== panel.asked) return;
    panel.place = answer;
    panel.said = '';
    for (const one of [...panel.chosen]) {              // (the table may have another shape than the one they were chosen in)
      const [r, c] = one.split(',').map(Number);
      if (r >= answer.table.rows.length || c >= answer.table.columns.length) panel.chosen.delete(one);
    }
    if (isFuel()) {                                     // what is suggested is for what the table holds: asked again when that changed
      const held = `${answer.of}|${JSON.stringify(answer.table.cells)}`;
      if (panel.held !== held) Object.assign(panel, { held, suggest: null, by: new Map() });
    }
  } catch (error) {
    if (asked !== panel.asked) return;
    panel.place = null;
    panel.said = ending(error.message);
  }
  if (isFuel() && (!panel.suggest || !panel.whole) && LAYERS.indexOf(layerShown()) > 1) await loadSuggest(); else render();
}

/** What the log says the main fuel table should hold: from the whole log, or from the part of it on show. */
async function loadSuggest() {
  if (!panel.on || !panel.file || !isFuel()) return;
  const asked = panel.suggested += 1, range = logs.range;
  panel.settings = settingsNow();
  try {
    const answer = await query('suggest', `${panel.whole || !range ? '' : `&start=${range[0]}&end=${range[1]}`}${panel.volts ? '&volts=all' : ''}`);
    if (asked !== panel.suggested) return;
    panel.suggest = answer;
    panel.by = new Map(answer.cells.map((cell) => [key(cell.row, cell.column), cell]));
  } catch (error) {
    if (asked !== panel.suggested) return;
    panel.suggest = null;
    panel.by = new Map();
    panel.said = ending(error.message);
  }
  render();
}

// ---- what each cell shows ---------------------------------------------------------------------------------------

/** What applying a suggestion would give a cell of the table on show, and by how much that moves it, in per cent. */
function change(table, r, c) {
  const cell = panel.by.get(key(r, c));
  if (!cell || cell.to == null) return null;
  const now = table.cells[r][c];
  if (!(now > 0) || Math.abs(cell.to - now) < 0.5 * 10 ** -table.decimals) return null;
  return { to: cell.to, now, percent: (cell.to - now) / now * 100, how: cell.how };
}

/** How each cell looks on the layer shown: its fill (none: the plain surface), its figure, and whether it is carried. */
function looks(table) {
  const layer = layerShown(), R = table.rows.length, C = table.columns.length, raw = [];
  const seconds = new Map((panel.place ? panel.place.cells : []).map(([r, c, spent]) => [key(r, c), spent]));
  let most = 0, low = Infinity, high = -Infinity;
  for (let r = 0; r < R; r += 1) {
    const line = [];
    for (let c = 0; c < C; c += 1) {
      let one = { value: null, text: '' };
      if (layer === 'table') {
        const value = table.cells[r][c];
        one = { value, text: fmt(value, table.decimals) };
        low = Math.min(low, value);
        high = Math.max(high, value);
      } else if (layer === 'coverage') {
        const spent = seconds.get(key(r, c));
        if (spent > 0) one = { value: spent, text: fmt(spent, spent < 9.95 ? 1 : 0) };
      } else if (layer === 'error') {
        const cell = panel.by.get(key(r, c));           // (readings too few to count say nothing of a cell)
        if (own(cell) === 'read') {
          const error = errorOf(cell);
          one = { value: error, text: signed(error, Math.abs(error) < 9.95 ? 1 : 0) };
          most = Math.max(most, Math.abs(error));
        }
      } else {
        // the table as it is, and in the cells with a suggestion by how much that would move them
        const found = change(table, r, c), holds = fmt(table.cells[r][c], table.decimals);
        if (found) {
          one = { value: found.percent, text: signed(found.percent, Math.abs(found.percent) < 9.95 ? 1 : 0), carried: found.how === 'carried', holds };
          most = Math.max(most, Math.abs(found.percent));
        } else one = { value: null, text: '', plain: holds };
      }
      line.push(one);
    }
    raw.push(line);
  }
  const scale = Math.max(FULL, Math.ceil((most - 0.05) / 5) * 5), span = high - low;
  for (const line of raw) {
    for (const one of line) {
      if (one.value == null) continue;
      const share = layer === 'table' ? (span ? (one.value - low) / span : 0.5)
        : layer === 'coverage' ? Math.log1p(one.value) / Math.log1p(SPAN) : 0.5 + 0.5 * Math.max(-1, Math.min(1, one.value / scale));
      one.fill = rampAt(share);
    }
  }
  return { layer, cells: raw, scale, low, high };
}

// ---- what is said around the map --------------------------------------------------------------------------------

function renderHead() {
  const tables = panel.tables || [], names = { fuel: t('Fuel'), ignition: t('Ignition'), target: t('Lambda target') };
  const main = tables.filter((one) => one.tab), others = tables.filter((one) => !one.tab), now = tableNow();
  $('tp-tabs').innerHTML = main.map((one) => `<button type="button" data-table="${one.parameter}" aria-pressed="${one.parameter === panel.parameter}" data-tip="${esc(one.title)}">${esc(names[one.tab])}</button>`).join('');
  const more = $('tp-more');
  more.hidden = !others.length;
  more.innerHTML = `<option value="">${esc(t('More…'))}</option>${others.map((one) => `<option value="${one.parameter}">${esc(one.title)}</option>`).join('')}`;
  more.value = now && !now.tab ? String(now.parameter) : '';
  more.classList.toggle('on', Boolean(now && !now.tab));
  const fuel = isFuel(), shown = layerShown();
  const layers = [['table', t('Table')], ['coverage', t('Coverage')], ...(fuel ? [['error', t('Error')], ['suggested', t('Suggested')]] : [])];
  $('tp-layers').innerHTML = layers.map(([layer, label], at) => `<button type="button" data-layer="${layer}" aria-pressed="${layer === shown}">${esc(label)}<kbd>${at + 1}</kbd></button>`).join('');
}

/** The scale of the layer on show, in words and a ramp. */
function legend(table, look) {
  const ramp = `<i class="tp-ramp" style="background:linear-gradient(90deg, ${[0, 0.25, 0.5, 0.75, 1].map((share) => `rgb(${rampAt(share).join(',')})`).join(', ')})"></i>`;
  if (look.layer === 'table') return `${esc(fmt(look.low, table.decimals))} ${ramp} ${esc(fmt(look.high, table.decimals))}`;      // (its unit is said above)
  if (look.layer === 'coverage') return `<span data-tip="${esc(t('Seconds the engine was nearest to each cell, in the part of the log on show'))}">0 ${ramp} ${SPAN} s</span>`;
  const tip = look.layer === 'error' ? t('How far lambda was off its target in each cell, the ECU’s own correction counted: warm is lean, cool is rich')
    : t('What applying would change in each cell: warm is fuel added, cool is fuel removed. A dashed cell follows the cells read around it');
  return `<span data-tip="${esc(tip)}">−${look.scale} % ${ramp} +${look.scale} %</span>`;
}

/** The line under the map: where the engine was at the moment looked at, what the table gives there and what the ECU
 *  recorded of the same thing. */
function momentLine(table) {
  const place = panel.place, at = indexAt(panel.moment);
  if (at == null) return `<span class="quiet">${esc(t('Put the pointer on a strip, or the cursor, to see where the engine was.'))}</span>`;
  const r = place.row[at], c = place.column[at];
  const r0 = Math.floor(r), c0 = Math.floor(c), r1 = Math.min(r0 + 1, table.rows.length - 1), c1 = Math.min(c0 + 1, table.columns.length - 1);
  const top = table.cells[r0][c0] * (1 - (c - c0)) + table.cells[r0][c1] * (c - c0), bottom = table.cells[r1][c0] * (1 - (c - c0)) + table.cells[r1][c1] * (c - c0);
  const gives = top * (1 - (r - r0)) + bottom * (r - r0);
  const recorded = place.recorded && place.value ? `<span><small>${esc(t('Recorded'))}</small><b>${esc(withUnit(fmt(place.value[at], table.decimals), place.recorded.unit))}</b></span>` : '';
  return `<span><small>${esc(fmt(place.t[at], 2))} s</small><b>${esc(placeSaid(table, r, c))}</b></span>` +
    `<span><small>${esc(t('Table'))}</small><b>${esc(withUnit(fmt(gives, table.decimals), table.value_unit))}</b></span>${recorded}`;
}

/** The second line: the cell under the pointer on the map, else what is chosen. */
function cellLine(table) {
  const one = panel.over || (panel.chosen.size === 1 ? [...panel.chosen][0].split(',').map(Number) : null);
  if (!one) {
    if (!panel.chosen.size) return `<span class="quiet">${esc(t('Press a cell to see the moments behind it; drag to choose several.'))}</span>`;
    // several chosen: how many, and what they hold together, as the Tables view says it over its grid
    const shown = (value) => fmt(value, table.decimals);
    let sum = 0, low = Infinity, high = -Infinity;
    for (const chosen of panel.chosen) {
      const [r, c] = chosen.split(',').map(Number), value = table.cells[r][c];
      sum += value;
      low = Math.min(low, value);
      high = Math.max(high, value);
    }
    return `<span><b>${esc(t('{count} cells chosen', { count: panel.chosen.size }))}</b></span>` +
      `<span><small>${esc(t('average {value}', { value: withUnit(shown(sum / panel.chosen.size), table.value_unit) }))}</small></span>` +
      `<span><small>${esc(t('{low} to {high}', { low: shown(low), high: shown(high) }))}</small></span>`;
  }
  const [r, c] = one, cell = panel.by.get(key(r, c)), now = table.cells[r][c], said = [];
  said.push(`<span><small>${esc(panel.over ? t('Cell') : t('Chosen'))}</small><b>${esc(placeSaid(table, r, c, true))}</b></span>`);
  const then = (panel.place.then || []).find(([row, column]) => row === r && column === c);
  const fuel = isFuel(), suggesting = fuel && layerShown() === 'suggested', found = fuel ? change(table, r, c) : null;
  if (found && suggesting) {
    said.push(`<span><b>${esc(fmt(now, table.decimals))} → ${esc(withUnit(fmt(found.to, table.decimals), table.value_unit))}</b></span>`);
    said.push(`<span><b class="${found.percent > 0 ? 'warm' : 'cool'}">${esc(signed(found.percent, 1))} %</b></span>`);
  } else said.push(`<span><b>${esc(withUnit(fmt(now, table.decimals), table.value_unit))}</b></span>`);
  if (then) said.push(`<span><small>${esc(t('in this log'))}</small><b>${esc(fmt(then[2], table.decimals))}</b></span>`);
  if (!fuel || !cell) return said.join('');
  // where what is suggested comes from: the cell's own readings, where they are enough to count, else the cells around
  // it; and where it was read and nothing is suggested, why
  const has = own(cell);
  if (has === 'read') {
    const error = errorOf(cell), moved = cell.error_now != null;       // (moved: the cell holds something else than the log ran on)
    const why = found || !suggesting ? '' : cell.flags & HELD ? t('held: with boost fuel is only added') : cell.flags & SCATTERED ? t('its readings disagree')
      : cell.flags & LIMIT ? t('at its limit') : Math.abs(error) < (tuning().deadband || 0) ? t('within the deadband') : '';
    said.push(`<span><small>${esc(error > 0 ? t('lean by') : t('rich by'))}</small><b>${esc(fmt(Math.abs(error), 1))} %</b>` +
      `<small>${moved ? ` ${esc(t('now'))} · ${esc(t('in this log: {error} %', { error: signed(cell.error, 1) }))}` : ''} · ${esc(fmt(cell.seconds, 1))} s${why ? ` · ${esc(why)}` : ''}</small></span>`);
  } else if (cell.how === 'carried') {
    said.push(`<span><small>${esc(t('follows the cells read around it'))}${has === 'few'
      ? ` · ${esc(t('its own {seconds} s of readings are too few to count', { seconds: fmt(cell.seconds, 2) }))}` : ''}</small></span>`);
  } else if (has === 'few') {
    said.push(`<span><small>${esc(t('{seconds} s of readings: too few to count', { seconds: fmt(cell.seconds, 2) }))}</small></span>`);
  }
  return said.join('');
}

/** What to know before applying, and what the suggestions rest on: a line each, cut where it is too long, whole in its
 *  tip. First what stands in the way or needs a look (the tune was changed since the log, fuel taken off with boost,
 *  no tune on show to apply to), then the sensor and how much of the log was used. */
function suggestSaid(table, place) {
  const found = panel.suggest;
  if (!found) return '';
  if (!found.sensor.ok) return `<p class="bad" data-tip="${esc(found.sensor.said)}">${esc(found.sensor.said)}</p>`;
  const names = { cold: t('cold'), enrichment: t('enrichment'), throttle: t('throttle'), lambda: t('lambda'), cut: t('cuts'), settling: t('settling'),
    moving: t('moving'), rpm: t('engine speed'), load: t('load'), target: t('no target'), stopped: t('stopped'), voltage: t('battery voltage'),
    starting: null };
  const left = Object.entries(found.left_out).filter(([gate, share]) => names[gate] && share >= 0.005).sort((a, b) => b[1] - a[1])
    .map(([gate, share]) => `${names[gate]} ${fmt(share * 100, 0)} %`).join(', ');
  const sensor = t('Lambda sensor answers: {low} to {high}.', { low: fmt(found.sensor.low, 2), high: fmt(found.sensor.high, 2) });
  const used = t('Readings used: {share} %', { share: fmt(found.used * 100, 0) }) + (left ? ` · ${t('left out: {what}', { what: left })}` : '');
  const cautions = [];
  if (!found.tune.ok) cautions.push(found.tune.said);
  // the battery at a voltage the tune's own compensation for it does not cover: those readings are left out, unless a
  // person says to count them (the button after it)
  const battery = found.voltage, beyond = battery && battery.covered && battery.outside >= 0.02;
  if (beyond) {
    const facts = { low: fmt(battery.low, 1), high: fmt(battery.high, 1), from: fmt(battery.covered[0], 1), to: fmt(battery.covered[1], 1),
      share: fmt(battery.outside * 100, 0), edge: signed(battery.edge || 0, 2) };
    cautions.push(battery.counted
      ? t('Battery at {low} to {high} V: the tune’s compensation for it covers {from} to {to} V. The readings beyond ({share} %) are counted all the same: what they say holds at that voltage alone. The compensation ends at {edge} ms a pulse.', facts)
      : t('Battery at {low} to {high} V: the tune’s compensation for it covers {from} to {to} V. The readings beyond ({share} %) are left out: there a wrong mixture need not be the fuel table’s. The compensation ends at {edge} ms a pulse.', facts));
  }
  const above = tuning().boost_above;
  const leaned = found.load !== 'map' || above == null ? 0 : found.cells.filter((cell) => {
    const one = change(table, cell.row, cell.column);
    return one && one.percent < 0 && table.columns[cell.column] > above;
  }).length;
  if (leaned) {
    cautions.push(leaned === 1 ? t('{count} suggestion takes fuel off a cell with boost: look at its readings before applying it.', { count: 1 })
      : t('{count} suggestions take fuel off cells with boost: look at their readings before applying them.', { count: leaned }));
  }
  const elsewhere = place.of === 'now' ? '' : t('These are for this log’s own tune, which is not the one on show: Apply opens it as a tune file and puts them there.');
  const choice = beyond ? `<button type="button" class="ghost" data-do="volts">${esc(battery.counted ? t('Leave them out') : t('Count them'))}</button>` : '';
  const first = cautions.length ? `<p class="bad${choice ? ' with-choice' : ''}"><span data-tip="${esc(cautions.join(' '))}">${esc(cautions.join(' '))}</span>${choice}</p>`
    : elsewhere ? `<p data-tip="${esc(elsewhere)}">${esc(elsewhere)}</p>` : '';
  return `${first}<p data-tip="${esc(`${sensor} ${used}.`)}"><i class="dot good"></i>${esc(sensor)} ${esc(used)}.</p>`;
}

/** The suggestions that applying would write: those of the cells chosen, where any is, else all of them. */
function toApply() {
  const place = panel.place;
  if (!place || !isFuel() || !panel.suggest) return [];
  const table = place.table, found = [];
  for (const cell of panel.suggest.cells) {
    if (panel.chosen.size && !panel.chosen.has(key(cell.row, cell.column))) continue;
    const one = change(table, cell.row, cell.column);
    if (one) found.push([cell.row, cell.column, one.to]);
  }
  return found;
}

function render() {
  if (!panel.on) return;
  const place = panel.place, table = place ? place.table : null, now = tableNow();
  renderHead();
  $('tp-said').textContent = panel.said;
  $('tp-said').hidden = !panel.said;
  $('tp-map').hidden = !table;
  if (!table) {
    $('tp-sub').textContent = now ? now.title : '';
    for (const id of ['tp-legend', 'tp-facts', 'tp-foot', 'tp-notes']) $(id).innerHTML = '';
    $('tp-bench').hidden = true;
    $('tp-notes').hidden = $('tp-foot').hidden = false;
    return;
  }
  const look = looks(table);
  panel.look = look;
  // which tune the table is of: the one on show, as it is now, or the log's own where they are not the same table
  const changed = (place.then || []).length;
  const which = place.of === 'now'
    ? (changed ? (changed === 1 ? t('your tune now · {count} cell has changed since this log', { count: changed }) : t('your tune now · {count} cells have changed since this log', { count: changed }))
      : t('your tune now, as this log has it'))
    : t('this log’s own tune, not the one on show');
  $('tp-sub').innerHTML = `<b>${esc(table.title)}</b>${table.value_unit ? ` · ${esc(table.value_unit)}` : ''} · <span class="quiet">${esc(which)}</span>`;
  $('tp-legend').innerHTML = legend(table, look);
  $('tp-facts').innerHTML = `<div>${momentLine(table)}</div><div>${cellLine(table)}</div>`;
  const fuel = isFuel(), advising = fuel && LAYERS.indexOf(look.layer) > 1, tooling = look.layer === 'table';
  // the table as it is: a table to work on, with the Tables view's tools in the room of the notes and the foot
  $('tp-map').classList.toggle('keys', panel.keys);
  $('tp-bench').hidden = !tooling;
  $('tp-notes').hidden = $('tp-foot').hidden = tooling;
  if (tooling) paintTools();
  $('tp-notes').innerHTML = advising ? suggestSaid(table, place) : '';
  const writes = advising && look.layer === 'suggested' ? toApply() : [], chosen = panel.chosen.size;
  const from = `<span class="seg" role="group"><button type="button" data-from="whole" aria-pressed="${panel.whole}">${esc(t('Whole log'))}</button>` +
    `<button type="button" data-from="part" aria-pressed="${!panel.whole}">${esc(t('Part on show'))}</button></span>`;
  // (with no tune on show that is this log's, applying opens the log's own tune as a tune file and puts them there)
  const label = place.of === 'now'
    ? (chosen ? t('Apply {count} chosen', { count: writes.length })
      : writes.length === 1 ? t('Apply {count} suggestion', { count: 1 }) : t('Apply {count} suggestions', { count: writes.length }))
    : (chosen ? t('Apply {count} chosen to this log’s tune', { count: writes.length }) : t('Apply {count} to this log’s tune', { count: writes.length }));
  const apply = `<button class="primary" type="button" data-do="apply"${writes.length && !panel.busy ? '' : ' disabled'}>${esc(label)}<kbd>⏎</kbd></button>`;
  const open = chosen === 1 && place.of === 'now' ? `<button class="ghost" type="button" data-do="tables">${esc(t('Open in Tables'))} ↗</button>` : '';
  $('tp-foot').innerHTML = advising
    ? `${from}<button class="ghost" type="button" data-do="settings">${esc(t('Settings'))}<kbd>S</kbd></button><span class="gap"></span>${look.layer === 'suggested' ? apply : open}`
    : `${open}${place.of === 'now' ? '' : `<span class="gap"></span><button class="ghost" type="button" data-do="open-tune">${esc(t('Open this log’s tune'))}</button>`}`;
  draw();
}

// ---- the map ---------------------------------------------------------------------------------------------------

/** The point of the path nearest to a moment of the log; null where there is none in the part on show. */
function indexAt(moment) {
  const place = panel.place;
  if (moment == null || !place || !place.t.length || moment < place.t[0] - 0.5 || moment > place.t[place.t.length - 1] + 0.5) return null;
  let low = 0, high = place.t.length - 1;
  while (low < high) { const middle = (low + high) >> 1; if (place.t[middle] < moment) low = middle + 1; else high = middle; }
  return low > 0 && moment - place.t[low - 1] < place.t[low] - moment ? low - 1 : low;
}

function draw() {
  const canvas = $('tp-canvas'), place = panel.place;
  if (!panel.on || !place || $('tp-map').hidden || !canvas.clientWidth) return;
  const table = place.table, look = panel.look || looks(table), colours = app.colours;
  const { ctx, width, height } = sized(canvas);
  const R = table.rows.length, C = table.columns.length, curve = R < 2;
  ctx.font = `500 10.5px ${FONT}`;
  const rowText = table.rows.map((value) => fmt(value, decimalsNeeded(table.rows))), columnText = table.columns.map((value) => fmt(value, decimalsNeeded(table.columns)));
  const lead = curve ? 0 : Math.ceil(Math.max(...rowText.map((text) => ctx.measureText(text).width))) + 10, top = 17;
  const cw = (width - lead) / C, ch = Math.min((height - top) / R, curve ? 54 : Infinity);
  panel.geometry = { lead, top, cw, ch, R, C };
  const at = indexAt(panel.moment), here = at == null ? null : [place.row[at], place.column[at]];
  // the headings: as many as fit, and always the row and the column the engine is nearest to
  ctx.textBaseline = 'middle';
  const widest = Math.max(...columnText.map((text) => ctx.measureText(text).width)), every = Math.max(1, Math.ceil((widest + 8) / cw));
  ctx.textAlign = 'center';
  for (let c = 0; c < C; c += 1) {
    const near = here && Math.round(here[1]) === c;
    if (!near && (c % every || (here && Math.abs(c - Math.round(here[1])) < every))) continue;
    ctx.fillStyle = near ? colours.ink : colours.muted;
    ctx.font = `${near ? 700 : 500} 10.5px ${FONT}`;
    ctx.fillText(columnText[c], lead + cw * (c + 0.5), 8);
  }
  ctx.textAlign = 'right';
  const rowsEvery = Math.max(1, Math.ceil(13 / ch));
  for (let r = 0; r < R && !curve; r += 1) {
    const near = here && Math.round(here[0]) === r;
    if (!near && (r % rowsEvery || (here && Math.abs(r - Math.round(here[0])) < rowsEvery))) continue;
    ctx.fillStyle = near ? colours.ink : colours.muted;
    ctx.font = `${near ? 700 : 500} 10.5px ${FONT}`;
    ctx.fillText(rowText[r], lead - 7, top + ch * (r + 0.5));
  }
  // the cells: a fill where the layer says something of the cell, the plain surface where not, the figure where it fits
  // Its figures are all of one size: the largest at which the longest of them fits its cell, down to SMALLEST; under
  // that a cell shows its colour alone. Where a cell has room for both, it says what it holds and by how much a
  // suggestion would move it, side by side.
  const gap = Math.min(1.5, cw * 0.08);
  if (look.unit === undefined) {                        // how wide the longest is for each px of its size: measured once
    ctx.font = `600 10px ${FONT}`;
    const all = look.cells.flat(), wide = (text) => ctx.measureText(text).width / 10;
    look.unit = Math.max(0, ...all.flatMap((one) => [one.text, one.plain]).filter(Boolean).map(wide));
    look.both = Math.max(0, ...all.filter((one) => one.holds && one.text).map((one) => wide(`${one.holds}  ${one.text}`)));
  }
  const size = look.unit ? Math.min(11.5, ch * 0.62, (cw - gap - 3) / look.unit) : 0, figures = size >= SMALLEST;
  const paired = figures && look.both > 0 && look.both * size <= cw - gap - 4;
  const then = new Set((place.then || []).map(([r, c]) => key(r, c)));
  // cells changed and not saved, on the table as it is: each marks its number, as the Tables view's grid does
  const edited = new Set(look.layer === 'table' && place.of === 'now' && app.info
    ? app.info.edit.changes.filter((one) => one.kind === 'cell' && one.parameter === table.parameter).map((one) => key(one.row, one.column)) : []);
  ctx.textAlign = 'center';
  for (let r = 0; r < R; r += 1) {
    for (let c = 0; c < C; c += 1) {
      const one = look.cells[r][c], x = lead + cw * c + gap / 2, y = top + ch * r + gap / 2, w = cw - gap, h = ch - gap;
      if (!one.fill) {
        ctx.fillStyle = colours.wash;
        ctx.fillRect(x, y, w, h);
        if (figures && one.plain) {                     // what the cell holds, quietly: nothing is suggested for it
          ctx.fillStyle = colours.muted;
          ctx.font = `500 ${size}px ${FONT}`;
          ctx.fillText(one.plain, x + w / 2, y + h / 2 + 0.5);
        }
      } else {
        ctx.globalAlpha = one.carried ? 0.55 : 1;
        ctx.fillStyle = `rgb(${one.fill.join(',')})`;
        ctx.fillRect(x, y, w, h);
        ctx.globalAlpha = 1;
        if (one.carried) {                              // carried from the cells around it, not read itself: a dashed edge
          ctx.save();
          ctx.setLineDash([2, 2]);
          ctx.strokeStyle = `rgb(${one.fill.join(',')})`;
          ctx.strokeRect(x + 0.5, y + 0.5, w - 1, h - 1);
          ctx.restore();
        }
        if (figures && one.text) {
          ctx.fillStyle = one.carried ? colours.ink : inkOn(one.fill);
          if (paired) {                                 // what it holds, and by how much that would change
            ctx.font = `500 ${size}px ${FONT}`;
            ctx.textAlign = 'left';
            ctx.globalAlpha = 0.75;
            ctx.fillText(one.holds, x + 3, y + h / 2 + 0.5);
            ctx.globalAlpha = 1;
            ctx.font = `700 ${size}px ${FONT}`;
            ctx.textAlign = 'right';
            ctx.fillText(one.text, x + w - 3, y + h / 2 + 0.5);
            ctx.textAlign = 'center';
          } else {
            const marked = edited.has(key(r, c));
            ctx.font = `${marked ? 700 : 600} ${size}px ${FONT}`;
            ctx.fillText(one.text, x + w / 2, y + h / 2 + 0.5);
            if (marked) {
              const wide = ctx.measureText(one.text).width;
              ctx.fillRect(x + w / 2 - wide / 2, y + h / 2 + size * 0.56, wide, Math.max(1, size * 0.12));
            }
          }
        }
      }
      if (then.has(key(r, c))) {                        // it held something else when the log was recorded: a quiet corner
        ctx.fillStyle = colours.ink;
        ctx.beginPath();
        const corner = Math.min(6, w * 0.3, h * 0.45);
        ctx.moveTo(x + w - corner, y);
        ctx.lineTo(x + w, y);
        ctx.lineTo(x + w, y + corner);
        ctx.fill();
      }
    }
  }
  const px = (c) => lead + cw * (c + 0.5), py = (r) => top + ch * (r + 0.5);
  // where the engine went in the part of the log on show
  if (place.t.length > 1) {
    ctx.save();
    ctx.beginPath();
    ctx.rect(lead, top, width - lead, ch * R);
    ctx.clip();
    ctx.strokeStyle = colours.ink;
    ctx.globalAlpha = 0.34;
    ctx.lineWidth = 1;
    ctx.lineJoin = 'round';
    ctx.beginPath();
    for (let i = 0; i < place.t.length; i += 1) { if (i) ctx.lineTo(px(place.column[i]), py(place.row[i])); else ctx.moveTo(px(place.column[i]), py(place.row[i])); }
    ctx.stroke();
    ctx.restore();
  }
  // the cells chosen, and the cell under the pointer
  for (const one of panel.chosen) {                     // (the grid's own ring: dark, with a light line inside it)
    const [r, c] = one.split(',').map(Number);
    if (r >= R || c >= C) continue;
    ctx.lineWidth = Math.min(cw, ch) < 9 ? 1 : 2;       // (thin on cells too small for it, which it would fill)
    ctx.strokeStyle = colours.ink;
    ctx.strokeRect(lead + cw * c + 1, top + ch * r + 1, cw - 2, ch - 2);
    if (cw > 14 && ch > 12) {
      ctx.lineWidth = 1;
      ctx.strokeStyle = colours.surface;
      ctx.strokeRect(lead + cw * c + 2.5, top + ch * r + 2.5, cw - 5, ch - 5);
    }
  }
  ctx.strokeStyle = colours.ink;
  if (panel.over) { ctx.lineWidth = 1; ctx.strokeRect(lead + cw * panel.over[1] + 0.5, top + ch * panel.over[0] + 0.5, cw - 1, ch - 1); }
  // and where it was at the moment looked at: the ring the Tables view marks the engine with
  if (here) {
    const radius = Math.max(7, Math.min(13, Math.min(cw, ch) * 0.6));
    ctx.lineWidth = 6;                                  // a dark edge round it, so that it reads on any fill
    ctx.strokeStyle = colours.surface;
    ctx.beginPath();
    ctx.arc(px(here[1]), py(here[0]), radius, 0, Math.PI * 2);
    ctx.stroke();
    ctx.lineWidth = 2.6;
    ctx.strokeStyle = colours.now;
    ctx.beginPath();
    ctx.arc(px(here[1]), py(here[0]), radius, 0, Math.PI * 2);
    ctx.stroke();
  }
}

/** The cell of the map under a mouse event, as [row, column]; null beside the cells. */
function cellAt(event) {
  const g = panel.geometry, box = $('tp-canvas').getBoundingClientRect();
  if (!g) return null;
  const c = Math.floor((event.clientX - box.left - g.lead) / g.cw), r = Math.floor((event.clientY - box.top - g.top) / g.ch);
  return r >= 0 && r < g.R && c >= 0 && c < g.C ? [r, c] : null;
}

/** The two ends, each [row, column], of what lies under a mouse event on the map: a cell, the whole row or column of
 *  a heading, the whole table at the corner between the headings; null beside them. */
function endsAt(event) {
  const g = panel.geometry, box = $('tp-canvas').getBoundingClientRect();
  if (!g) return null;
  const x = event.clientX - box.left, y = event.clientY - box.top;
  const c = Math.floor((x - g.lead) / g.cw), r = Math.floor((y - g.top) / g.ch);
  const row = r >= 0 && r < g.R, column = c >= 0 && c < g.C;
  if (row && column) return [[r, c], [r, c]];
  if (column && y >= 0 && y < g.top) return [[0, c], [g.R - 1, c]];
  if (row && x >= 0 && x < g.lead) return [[r, 0], [r, g.C - 1]];
  if (x >= 0 && x < g.lead && y >= 0 && y < g.top) return [[0, 0], [g.R - 1, g.C - 1]];
  return null;
}

// ---- the tools of the table as it is --------------------------------------------------------------------------------
// On the layer that shows the table as it is, the map is a table to work on as the Tables view's grid is: the same
// tools (their buttons are copies of that view's own, so that they are the same ones, with the same keys), the same
// ways of choosing cells, the same undo. What they change is the tune on show, as there.

/** Why the table on show is not changed from here; null where it is. */
function cannot() {
  const info = app.info, place = panel.place;
  if (!info || !place) return t('Read-only');
  if (place.of !== 'now') return t('This is the log’s own tune, not the tune on show: open it to change it here.');
  if (!info.edit.can) return info.edit.why || t('Read-only');
  if (tableOff(place.table.parameter) && !prefs().edit_off) return t('This table is not in use in this tune, so it is not changed from here. The preferences can allow it.');
  return null;
}

const numberBox = () => $('tp-tools').querySelector('input');

/** Tell something about a change that was asked for: over the tools where they are on show, else under the top bar. */
function toolSay(message) {
  if ($('tp-bench').hidden || $('tune-panel').hidden) { notify(message); return; }
  panel.toolSaid = message;
  paintTools();
  clearTimeout(panel.saidTimer);
  panel.saidTimer = setTimeout(() => { if (panel.toolSaid === message) { panel.toolSaid = null; paintTools(); } }, 8000);
}

/** One change to the tune on show, then what it holds now: in the app's state, and on the map. */
async function send(what, body) {
  if (panel.working) return;
  panel.working = true;
  try {
    await post(`/api/edit/${what}`, body);
    panel.toolSaid = null;
    await afterEdit();
    await loadPlace();
  } catch (error) {
    toolSay(ending(error.message));
  } finally {
    panel.working = false;
  }
}

/** Do one thing to the chosen cells of the table on show. */
function changeChosen(operation, more = {}) {
  const place = panel.place, why = cannot();
  if (!place || panel.working) return;
  if (why) { toolSay(why); return; }
  if (!panel.chosen.size) { toolSay(t('Choose the cells first: drag over them.')); return; }
  send('apply', { parameter: place.table.parameter, cells: [...panel.chosen].map((one) => one.split(',').map(Number)), operation, ...more });
}

/** The number typed for set, add, subtract and multiply: null if none is typed, undefined (having said why) if it is not one. */
function typedNumber() {
  const text = numberBox().value.trim();
  if (text === '') return null;
  if (/^[-+−]?(\d+\.?\d*|\.\d+)$/.test(text)) return Number(text.replace('−', '-'));
  toolSay(t('“{text}” is not a number fttune can read. Write it with a decimal point, like 1.05.', { text }));
  return undefined;
}

/** Have the number typed for one of set, add, subtract and multiply; Enter then carries it out. */
function armNumber(operation) {
  const why = cannot();
  if (why) { toolSay(why); return; }
  panel.armed = operation;
  numberBox().focus();
  numberBox().select();
  paintTools();
}

/** Set, add, subtract or multiply with the number that is typed; with none typed yet, ask for it. */
function numberChosen(operation) {
  const number = typedNumber();
  if (number == null) { armNumber(operation); return; }
  panel.last = operation;
  changeChosen(operation, { value: number });
}

/** Take the latest change to the tune on show back, whatever it was. */
async function undoLatest() {
  const info = app.info, place = panel.place;
  if (!info || !info.edit.can || !place || place.of !== 'now' || panel.working) return;
  panel.working = true;
  try {
    const answer = await post('/api/edit/undo', {});
    if (!answer.undone) { toolSay(t('There is nothing to take back.')); return; }
    await afterEdit();
    await loadPlace();
    // what was taken back is said where the map does not show it: another table's cells, a setting, another layer
    const undone = answer.undone, values = { count: undone.cells, what: undone.what };
    if (!(undone.kind === 'cells' && undone.parameter === place.table.parameter && layerShown() === 'table')) {
      toolSay(undone.kind !== 'cells' ? t('Took back the change to {what}.', values)
        : undone.cells === 1 ? t('Took back the change to {count} cell of {what}.', values) : t('Took back the change to {count} cells of {what}.', values));
    }
  } catch (error) {
    toolSay(ending(error.message));
  } finally {
    panel.working = false;
  }
}

/** The tool row: copies of the Tables view's own sets of tools, made when first shown (by then that view's are in
 *  the page's language), so that both have the same tools, words and keys. */
function ensureTools() {
  const row = $('tp-tools');
  if (row.firstElementChild) return;
  for (const set of $('cell-tools').querySelectorAll('.tool-set')) row.append(set.cloneNode(true));
  for (const node of row.querySelectorAll('[id]')) node.removeAttribute('id');
  for (const node of row.querySelectorAll('button')) { node.disabled = false; node.classList.remove('armed'); }
  const undo = row.querySelector('button[data-do="undo"] kbd');
  if (undo) undo.textContent = MAC ? '⌘Z' : 'Ctrl+Z';
  const box = numberBox();
  box.value = '';
  box.addEventListener('focus', () => { if (!panel.armed) panel.armed = panel.last; panel.keys = true; paintTools(); });
  box.addEventListener('blur', () => { panel.armed = null; paintTools(); });
  box.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter' && event.key !== 'Escape') return;
    event.preventDefault();
    event.stopPropagation();                             // the page's own Enter and Escape are not meant
    const operation = panel.armed || panel.last, number = event.key === 'Enter' ? typedNumber() : null;
    if (event.key === 'Enter' && number === null) { toolSay(t('Type the number first.')); return; }
    if (number === undefined) return;                    // not a number: it was said, and the box is there to mend it
    box.blur();                                          // back to the map, whose keys work again
    if (event.key === 'Enter') { panel.last = operation; changeChosen(operation, { value: number }); }
  });
}

/** The tools on one row where they fit; where they do not, on one row without the marks of their keys (the line
 *  over them, which may say that a change goes to the ECU at once, keeps its room); then on two rows, in that line's
 *  room, with the marks if they fit so. Looked at again only when the panel has another width. */
function fitTools() {
  const bench = $('tp-bench'), row = $('tp-tools'), first = row.firstElementChild;
  if (!first || !row.clientWidth || panel.fitted === row.clientWidth) return;
  panel.fitted = row.clientWidth;
  const rows = () => Math.round((row.scrollHeight + 6) / (first.offsetHeight + 6));
  bench.className = 'tp-bench';
  if (rows() < 2) return;
  bench.className = 'tp-bench tight';
  if (rows() < 2) return;
  bench.className = 'tp-bench two';
  if (rows() > 2) bench.className = 'tp-bench two tight';
}

/** The tools under the map: which of them can be used right now, the line over them, and what there is to tell. */
function paintTools() {
  if ($('tp-bench').hidden) return;
  ensureTools();
  const info = app.info, why = cannot(), can = !why, any = panel.chosen.size > 0, box = numberBox(), typing = document.activeElement === box;
  for (const button of $('tp-tools').querySelectorAll('button')) {
    const what = button.dataset.do;
    button.disabled = what === 'undo' ? !(can && info.edit.undo > 0) : !(can && any);
    button.classList.toggle('armed', typing && panel.armed === what);
  }
  box.disabled = !can;
  // over them: what stands in the way of a change, or that a change goes to the ECU at once
  const live = can && info.edit.live, text = why || (live ? t('Live: each change goes to the ECU at once') : '');
  const elsewhere = Boolean(panel.place && panel.place.of !== 'now');
  const html = text ? `<span data-tip="${esc(text)}">${esc(text)}</span>${elsewhere ? `<button type="button" class="ghost" data-do="open-tune">${esc(t('Open this log’s tune'))}</button>` : ''}` : '';
  const note = $('tp-bench-note');
  if (panel.noted !== html) { note.innerHTML = html; panel.noted = html; }
  note.classList.toggle('live', Boolean(live));
  $('tp-tool-said').textContent = panel.toolSaid || '';
  $('tp-tool-said').hidden = !panel.toolSaid;
  fitTools();
}

// a step of each arrow key over the map: [rows down, columns right]
const ARROWS = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] };
// the keys of the tools, as the Tables view has them (V and H: in each column, in each row, of the table as it lies)
const TOOL_KEYS = {
  i: () => changeChosen('interpolate', { along: 'both' }), v: () => changeChosen('interpolate', { along: 'rows' }),
  h: () => changeChosen('interpolate', { along: 'columns' }), s: () => changeChosen('smooth'),
  '=': () => armNumber('set'), '+': () => armNumber('add'), '-': () => armNumber('subtract'), '*': () => armNumber('multiply'),
};

/** The strips mark the stretches behind what is chosen: a moment after the last change of it. */
function bandsSoon() {
  clearTimeout(panel.bandsTimer);
  panel.bandsTimer = setTimeout(refitLogs, 90);
}

/** Move the chosen cell a step over the map; ``wider`` (Shift): the block from where it began to the cell moved to. */
function stepChosen([down, right], wider) {
  const table = panel.place.table;
  let at = panel.cursor && panel.chosen.size ? panel.cursor : null;
  if (!at && panel.chosen.size) at = [...panel.chosen].map((one) => one.split(',').map(Number)).sort((a, b) => a[0] - b[0] || a[1] - b[1])[0];
  const next = !at ? [0, 0] : [Math.max(0, Math.min(table.rows.length - 1, at[0] + down)), Math.max(0, Math.min(table.columns.length - 1, at[1] + right))];
  panel.cursor = next;
  if (wider && at && panel.anchor) panel.chosen = new Set(blockOver(panel.anchor, [next, next]));
  else {
    panel.anchor = [next, next];
    panel.chosen = new Set([key(next[0], next[1])]);
  }
  render();
  bandsSoon();
}

/** A cell is given a number by typing it in place (a double press on it), as in the Tables view's grid. */
function typeInto([r, c]) {
  const place = panel.place, g = panel.geometry, map = $('tp-map');
  if (!place || !g || layerShown() !== 'table') return;
  const why = cannot();
  if (why) { toolSay(why); return; }
  for (const old of map.querySelectorAll('input.tp-type')) old.remove();
  const table = place.table, was = fmt(table.cells[r][c], table.decimals), typed = was.replace('\u2212', '-').replace(/,/g, '');
  const input = document.createElement('input');
  input.className = 'tp-type';
  input.value = typed;
  input.inputMode = 'decimal';
  input.autocomplete = 'off';
  input.spellcheck = false;
  input.setAttribute('aria-label', t('New value'));
  // over its cell, and wide enough to type in where the cell is not
  const wide = Math.max(g.cw, 72), high = Math.max(g.ch, 22);
  input.style.left = `${Math.max(0, Math.min(map.clientWidth - wide, g.lead + g.cw * c + (g.cw - wide) / 2))}px`;
  input.style.top = `${Math.max(0, Math.min(map.clientHeight - high, g.top + g.ch * r + (g.ch - high) / 2))}px`;
  input.style.width = `${wide}px`;
  input.style.height = `${high}px`;
  map.append(input);
  input.focus();
  input.select();
  let finished = false;
  const done = (keep) => {
    if (finished) return;
    finished = true;
    const text = input.value.trim().replace('−', '-'), value = Number(text);
    input.remove();
    if (keep && text !== '' && text !== typed && !Number.isNaN(value)) send('cell', { parameter: table.parameter, row: r, column: c, value });
  };
  input.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter' && event.key !== 'Escape') return;
    event.preventDefault();
    event.stopPropagation();                             // not the map's own Escape, which lets go of the chosen cells
    done(event.key === 'Enter');
  });
  input.addEventListener('blur', () => done(true));
}

// ---- what the Logs view asks of the panel -------------------------------------------------------------------------

/** The moment looked at changed (the pointer on a strip, or the cursor): the ring goes there. */
export function paintTunePanel(moment) {
  if (!panel.on) return;
  if (moment === panel.moment && panel.painted === panel.place) return;
  panel.moment = moment;
  panel.painted = panel.place;
  if (!panel.place) return;
  $('tp-facts').firstElementChild.innerHTML = momentLine(panel.place.table);
  draw();
}

/** The stretches of the log, as [from, to] in seconds, in which the engine was at a cell that is chosen: between it
 *  and the cells next to it, where its readings count for the cell (the four cells around a place share a reading).
 *  What the strips mark, so that what was read for a cell can be looked at. */
export function panelBands() {
  const place = panel.place;
  if (!panel.on || !place || !panel.chosen.size || place.t.length < 2) return [];
  const step = (place.t[place.t.length - 1] - place.t[0]) / (place.t.length - 1), found = [];
  const cells = [...panel.chosen].map((one) => one.split(',').map(Number));
  let from = null;
  for (let i = 0; i < place.t.length; i += 1) {
    const r = place.row[i], c = place.column[i];
    const inside = cells.some(([row, column]) => Math.abs(r - row) < 1 && Math.abs(c - column) < 1);
    if (inside && from == null) from = place.t[i] - step / 2;
    if (!inside && from != null) { found.push([from, place.t[i] - step / 2]); from = null; }
  }
  if (from != null) found.push([from, place.t[place.t.length - 1] + step / 2]);
  return found;
}

/** A log was opened (or the same one again): the panel is of that log from here on. */
export function tunePanelLog(file) {
  const same = panel.file === file;
  panel.file = file;
  if (!same) Object.assign(panel, { tables: null, place: null, suggest: null, by: new Map(), chosen: new Set(), anchor: null, cursor: null, over: null, said: '', settings: undefined });
  show();
  if (panel.on && file) { if (same && panel.tables) loadPlace(); else loadTables(); }
}

/** The app's state was fetched anew (connection.js): with other settings of Autotune than the suggestions were
 *  worked out with, they are worked out again where they are on show, and forgotten where they are not. */
export function tunePanelState() {
  if (!panel.on || !panel.file) return;
  if (panel.revision !== app.revision) {                // the tune on show may hold something else now: its table is asked again
    panel.revision = app.revision;
    if (!panel.working && !panel.busy) tunePanelRange();        // (after a change of the panel's own it is asked for anyway)
  }
  if (!$('tp-bench').hidden) paintTools();              // what can be changed, and taken back, as it is now
  if (panel.settings === undefined || panel.settings === settingsNow()) return;
  if (isFuel() && LAYERS.indexOf(layerShown()) > 1) loadSuggest();
  else { panel.suggest = null; panel.by = new Map(); panel.settings = undefined; }
}

/** The part of the log on show changed: its path and its coverage are asked for again, a moment after the last move. */
export function tunePanelRange() {
  if (!panel.on || !panel.file) return;
  clearTimeout(panel.timer);
  panel.timer = setTimeout(loadPlace, 160);
}

function show() {
  const on = panel.on && Boolean(logs.file);
  $('tune-panel').hidden = !on;
  $('tp-resizer').hidden = !on;
  $('log-body').classList.toggle('tuning', on);
  $('log-tune').setAttribute('aria-pressed', String(panel.on));
  const share = Number(store.get(KEPT_SHARE));          // as wide as it was left, else as the style sheet has it
  if (share >= 30 && share <= 85) $('log-body').style.setProperty('--tp-share', `${share}%`); else $('log-body').style.removeProperty('--tp-share');
}

/** Open the panel beside the strips, or put it away; the strips take what room is left. */
export function toggleTunePanel(on = !panel.on) {
  panel.on = on;
  store.set(KEPT, on ? '1' : '0');
  show();
  refitLogs();
  if (on && panel.file) { if (panel.tables) loadPlace(); else loadTables(); }
}

function chooseTable(parameter) {
  if (parameter === panel.parameter) return;
  Object.assign(panel, { parameter, place: null, chosen: new Set(), over: null, anchor: null, cursor: null });
  renderHead();
  loadPlace();
  refitLogs();                                          // (the strips no longer mark the cells that were chosen)
}

function chooseLayer(layer) {
  if (!LAYERS.includes(layer) || (LAYERS.indexOf(layer) > 1 && !isFuel())) return;
  panel.layer = layer;
  if (LAYERS.indexOf(layer) > 1 && !panel.suggest) { renderHead(); loadSuggest(); } else render();
}

async function apply() {
  if (!toApply().length || !panel.place || panel.busy) return;
  if (panel.place.of !== 'now') {
    // no tune on show that is this log's: its own becomes the tune on show, as a tune file, and takes them
    const chosen = new Set(panel.chosen);
    try { await post('/api/log/tune', { file: panel.file }); } catch (error) { notify(ending(error.message)); return; }
    await afterEdit();
    await loadPlace();
    panel.chosen = chosen;
    if (!panel.place || panel.place.of !== 'now') return;
  }
  const writes = toApply(), place = panel.place;
  if (!writes.length) { render(); return; }
  panel.busy = true;
  render();
  try {
    await busyWith(t('Applying the suggestions…'), () => post('/api/edit/apply', { parameter: place.table.parameter,
      cells: writes.map(([r, c]) => [r, c]), operation: 'put', value: writes.map((write) => write[2]) }));
    const live = Boolean(app.info && app.info.edit.live);
    notify(writes.length === 1
      ? (live ? t('{count} cell of {table} changed in the ECU’s working memory. Save to ECU keeps it.', { count: 1, table: place.table.title })
        : t('{count} cell of {table} changed.', { count: 1, table: place.table.title }))
      : (live ? t('{count} cells of {table} changed in the ECU’s working memory. Save to ECU keeps them.', { count: writes.length, table: place.table.title })
        : t('{count} cells of {table} changed.', { count: writes.length, table: place.table.title })));
  } catch (error) {
    notify(ending(error.message));
  }
  panel.busy = false;
  panel.chosen = new Set();
  await afterEdit();                                    // what is changed and not saved, as it is now
  loadPlace();                                          // and the table on show holds what was applied
  refitLogs();
}

/** The log's own tune becomes the tune on show, to work on (a tune file, as if it had been opened). */
async function openTune() {
  try {
    await post('/api/log/tune', { file: panel.file });
  } catch (error) {
    notify(ending(error.message));
    return;
  }
  await afterEdit();
  loadPlace();
}

/** The cell chosen, in the Tables view, where it is changed by hand. */
function openInTables() {
  const place = panel.place;
  if (!place || panel.chosen.size !== 1) return;
  const [r, c] = [...panel.chosen][0].split(',').map(Number), parameter = place.table.parameter;
  window.location.hash = `#tables/${parameter}`;
  let tries = 0;
  const choose = () => {                                // once that table is on show there: its cell chosen
    if (app.view === 'tables' && app.table && app.table.parameter === parameter) {
      pick.cells = new Set([`${r},${c}`]);
      pick.cursor = [r, c];
      pick.anchor = [[r, c], [r, c]];
      redraw();
      return;
    }
    tries += 1;
    if (tries < 40) setTimeout(choose, 60);
  };
  setTimeout(choose, 60);
}

/** A key pressed in the Logs view: says whether the panel took it. */
export function tunePanelKey(event) {
  const pressed = event.key.length === 1 ? event.key.toLowerCase() : event.key;
  if (pressed === 't') { toggleTunePanel(); return true; }
  if (!panel.on || !panel.place) return false;
  if (['1', '2', '3', '4'].includes(pressed)) { const layer = LAYERS[Number(pressed) - 1]; if (LAYERS.indexOf(layer) < 2 || isFuel()) { chooseLayer(layer); return true; } return false; }
  if (pressed === 'Escape' && (panel.chosen.size || panel.keys)) {      // lets go of the cells, and the keys are the log's again
    Object.assign(panel, { chosen: new Set(), anchor: null, cursor: null, keys: false });
    render();
    refitLogs();
    return true;
  }
  if (panel.keys && panel.chosen.size) {
    // the map has the keys: the arrows move the chosen cell (Shift: take the block), and on the table as it is each
    // tool has its key, as in the Tables view
    const step = ARROWS[event.key], act = layerShown() === 'table' ? TOOL_KEYS[pressed] : null;
    if (step) { stepChosen(step, event.shiftKey); return true; }
    if (act) { if (!event.repeat) act(); return true; }
  }
  if (!isFuel() || LAYERS.indexOf(layerShown()) < 2) return false;
  if (pressed === 's') { openAutotuneSettings(); return true; }
  if (pressed === 'Enter' && layerShown() === 'suggested') { apply(); return true; }
  return false;
}

export function wireTunePanel() {
  $('log-tune').addEventListener('click', () => toggleTunePanel());
  $('tp-tabs').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-table]');
    if (button) chooseTable(Number(button.dataset.table));
  });
  $('tp-more').addEventListener('change', (event) => { if (event.target.value) chooseTable(Number(event.target.value)); else renderHead(); });
  $('tp-layers').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-layer]');
    if (button) chooseLayer(button.dataset.layer);
  });
  $('tp-foot').addEventListener('click', (event) => {
    const from = event.target.closest('button[data-from]'), button = event.target.closest('button[data-do]');
    if (from) { panel.whole = from.dataset.from === 'whole'; panel.suggest = null; loadSuggest(); return; }
    if (!button || button.disabled) return;
    if (button.dataset.do === 'apply') apply();
    else if (button.dataset.do === 'settings') openAutotuneSettings();
    else if (button.dataset.do === 'open-tune') openTune();
    else if (button.dataset.do === 'tables') openInTables();
  });
  $('tp-notes').addEventListener('click', (event) => {
    if (!event.target.closest('button[data-do="volts"]')) return;
    panel.volts = !panel.volts;                         // count the readings at a voltage the tune does not cover, or not
    store.set(KEPT_VOLTS, panel.volts ? '1' : '0');
    panel.suggest = null;
    loadSuggest();
  });
  // the tools of the table as it is
  $('tp-tools').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-do]');
    if (!button || button.disabled) return;
    panel.keys = true;
    const what = button.dataset.do, way = button.dataset.way;
    if (what === 'interpolate') changeChosen('interpolate', { along: way === 'both' ? 'both' : way === 'down' ? 'rows' : 'columns' });
    else if (what === 'smooth') changeChosen('smooth');
    else if (what === 'undo') undoLatest();
    else numberChosen(what);
  });
  $('tp-bench-note').addEventListener('click', (event) => { if (event.target.closest('button[data-do="open-tune"]')) openTune(); });
  // the keys that go with Command or Ctrl (the Logs view's own leave those alone): undo, and all of the table
  document.addEventListener('keydown', (event) => {
    if (app.view !== 'logs' || !panel.on || !panel.place || !(event.metaKey || event.ctrlKey) || event.altKey || event.shiftKey) return;
    if (/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) return;      // typing: the keys are the text's there
    if (['sheet', 'spot', 'picker'].some((id) => $(id) && !$(id).hidden)) return;       // behind something laid over the page
    const pressed = event.key.toLowerCase();
    if (pressed === 'z') {
      if (!app.info || !app.info.edit.can || panel.place.of !== 'now') return;
      event.preventDefault();
      if (!event.repeat) undoLatest();
    } else if (pressed === 'a' && panel.keys) {
      event.preventDefault();
      const table = panel.place.table, all = [[0, 0], [table.rows.length - 1, table.columns.length - 1]];
      panel.anchor = all;
      panel.chosen = new Set(blockOver(all, all));
      render();
      refitLogs();
    }
  });
  // a press beside the panel gives the keys back to the log
  document.addEventListener('mousedown', (event) => {
    if (!panel.keys || (event.target instanceof Element && event.target.closest('#tune-panel'))) return;
    panel.keys = false;
    $('tp-map').classList.remove('keys');
  }, true);
  // the map: cells are chosen as on the Tables view's grid. A press chooses what is under it (a cell, a heading's
  // row or column, the corner's whole table), dragged on a block; with Shift the block from what was pressed before;
  // with Command or Ctrl it adds to what is chosen, or lets go of a cell that is. The map then has the keys.
  const canvas = $('tp-canvas');
  let drag = null;
  canvas.addEventListener('mousedown', (event) => {
    const ends = event.button === 0 ? endsAt(event) : null;
    if (!ends) return;
    event.preventDefault();                             // nothing gets marked as text while dragging
    if (document.activeElement instanceof HTMLElement && document.activeElement.closest('#tune-panel')) document.activeElement.blur();   // a number being typed is finished
    panel.keys = true;
    const adding = event.metaKey || event.ctrlKey, cell = ends[0][0] === ends[1][0] && ends[0][1] === ends[1][1], one = key(ends[0][0], ends[0][1]);
    if (adding && !event.shiftKey && cell && panel.chosen.has(one)) {
      panel.chosen.delete(one);                         // pressed again with Command or Ctrl: let go of it
      render();
      refitLogs();
      return;
    }
    const from = event.shiftKey && panel.anchor ? panel.anchor : ends;
    panel.anchor = from;
    panel.cursor = ends[0];
    drag = { from, kept: adding ? [...panel.chosen] : [] };
    panel.chosen = new Set([...drag.kept, ...blockOver(from, ends)]);
    render();
  });
  window.addEventListener('mousemove', (event) => {
    if (!drag) return;
    const ends = endsAt(event);
    if (!ends) return;
    panel.cursor = ends[0];
    const chosen = new Set([...drag.kept, ...blockOver(drag.from, ends)]);
    if (chosen.size === panel.chosen.size && [...chosen].every((one) => panel.chosen.has(one))) return;
    panel.chosen = chosen;
    render();
  });
  window.addEventListener('mouseup', () => {
    if (!drag) return;
    drag = null;
    render();
    refitLogs();                                        // the strips mark the moments behind what is chosen
  });
  // Ctrl with a press chooses a cell; on a Mac it would open the menu as well
  canvas.addEventListener('contextmenu', (event) => { if (event.ctrlKey) event.preventDefault(); });
  canvas.addEventListener('dblclick', (event) => { const cell = cellAt(event); if (cell) typeInto(cell); });
  canvas.addEventListener('mousemove', (event) => {
    if (drag) return;
    const cell = cellAt(event), before = panel.over;
    if ((cell && before && cell[0] === before[0] && cell[1] === before[1]) || (!cell && !before)) return;
    panel.over = cell;
    if (panel.place) { $('tp-facts').lastElementChild.innerHTML = cellLine(panel.place.table); draw(); }
  });
  canvas.addEventListener('mouseleave', () => {
    if (!panel.over) return;
    panel.over = null;
    if (panel.place) { $('tp-facts').lastElementChild.innerHTML = cellLine(panel.place.table); draw(); }
  });
  new ResizeObserver(() => { if (panel.on && app.view === 'logs') { draw(); paintTools(); } }).observe($('tp-map'));
  // the divider between the strips and the panel: dragged, it gives one or the other more room (a table of many
  // columns needs width for its figures); a double press puts it back. Kept in this browser.
  const grip = $('tp-resizer');
  let sizing = null, share = null;
  grip.addEventListener('mousedown', (event) => {
    if (event.button !== 0) return;
    sizing = $('log-body').getBoundingClientRect();
    document.body.classList.add('grabbing');
    event.preventDefault();
  });
  window.addEventListener('mousemove', (event) => {
    if (!sizing) return;
    share = Math.max(30, Math.min(85, (sizing.right - event.clientX) / sizing.width * 100));
    $('log-body').style.setProperty('--tp-share', `${share.toFixed(1)}%`);
    refitLogs();
  });
  window.addEventListener('mouseup', () => {
    if (!sizing) return;
    sizing = null;
    document.body.classList.remove('grabbing');
    if (share != null) store.set(KEPT_SHARE, share.toFixed(1));
    refitLogs();
  });
  grip.addEventListener('dblclick', () => {
    store.set(KEPT_SHARE, '');
    $('log-body').style.removeProperty('--tp-share');
    refitLogs();
  });
  show();
}
