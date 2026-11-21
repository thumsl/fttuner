// fttune, part of the page
// Autotune: the main fuel table corrected from lambda as the engine runs. The program does the work, on every live
// packet, whether this view is open or not; the view starts and stops it, sets it, and shows on the table what is
// being changed right now, what was changed already and which way.

import { $, api, app, decimalsNeeded, esc, fmt, FONT, HEAT, inkOn, isDark, locate, niceTicks, post, rampAt, sized, store, TRAIL, withUnit } from './core.js';
import { t } from './i18n.js';
import { liveIsFresh, refresh } from './connection.js';
import { notify } from './menu.js';
import { sheetKind, showSheet } from './dialogs.js';

const LAYERS = ['changed', 'error', 'coverage', 'table'];
// the mark of the gate row that stands for what holds learning back, for each reason the program gives
const BLOCKS = { stopped: 'engine', lambda: 'lambda', rpm: 'rpm', load: 'load', cold: 'temp', cut: 'steady', throttle: 'steady',
  settling: 'steady', target: 'target', moving: 'follows' };
const FRESH_WRITE = 1.4;         // seconds the edge of a cell just written takes to fade
const SMALLEST = 6.5;            // the smallest figures drawn in a cell, px; below it the cell shows its colour alone
const SPAN = 30;                 // seconds of the trace, and of readings at which the coverage ramp ends
const RPM = 24, MAP = 1, TPS = 0;     // the live channels the ring is drawn from

const at = {
  on: false,                     // the view is on screen
  state: null,                   // the program's latest answer (/api/autotune)
  got: 0,                        // when it came (performance.now())
  old: false,                    // the program behind the page does not know autotune
  timer: 0, asking: false, version: 0,
  table: null, tableKey: '',     // with no run: the fuel table as /api/table gives it, for the picture
  layer: LAYERS.includes(store.get('fttune-autotune-layer')) ? store.get('fttune-autotune-layer') : 'changed',
  looks: null,                   // what each cell of the map looks like on the layer shown
  layout: null,                  // where the map's cells are, as last drawn
  base: null, baseKey: '',       // the cells drawn once for every answer, under what moves
  colours: {}, theme: '',
  hover: null,                   // [row, column] under the pointer
  sensed: null,                  // where the dashed ring is drawn: eased towards where the program says
  trail: [],
  sure: false, sureTimer: 0,     // "Put back" was pressed once and asks to be pressed again
};

const running = () => Boolean(at.state && at.state.state === 'running');
const said = (error) => (/[.!?]$/.test(error.message) ? error.message : `${error.message}.`);
const signed = (value, decimals) => (value == null ? '–' : `${value > 0.5 * 10 ** -decimals ? '+' : ''}${fmt(value, decimals)}`);
const percentOf = (base, value) => (base > 0 && value != null ? (value - base) / base * 100 : null);
const elapsed = () => (running() ? (performance.now() - at.got) / 1000 : 0);
const since = () => (performance.now() - at.got) / 1000;      // seconds since the program's latest answer

/** The value along an axis at a fractional place on it. */
function along(axis, place) {
  const low = Math.max(0, Math.min(axis.length - 1, Math.floor(place))), high = Math.min(axis.length - 1, low + 1);
  return axis[low] + (axis[high] - axis[low]) * (place - low);
}

function clock(seconds) {
  const s = Math.max(0, Math.round(seconds || 0)), h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60;
  return h ? `${h}:${String(m).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}` : `${m}:${String(s % 60).padStart(2, '0')}`;
}

function readColours() {
  const css = getComputedStyle(document.documentElement), colour = (name) => css.getPropertyValue(name).trim();
  at.colours = { surface: colour('--surface'), ink1: colour('--ink-1'), ink2: colour('--ink-2'), ink3: colour('--ink-3'),
    line: colour('--line'), axis: colour('--axis'), wash: colour('--wash'), lam: colour('--series-1'), now: colour('--series-2'),
    corr: colour('--series-3'), good: colour('--good'), serious: colour('--serious') };
  const hex = at.colours.surface.replace('#', '');
  at.surfaceRgb = hex.length === 6 ? [0, 2, 4].map((i) => parseInt(hex.slice(i, i + 2), 16)) : [252, 252, 251];
  at.theme = isDark() ? 'dark' : 'light';
}

const mix = (rgb, share) => rgb.map((channel, i) => Math.round(channel * share + at.surfaceRgb[i] * (1 - share)));

// ---- what the map is drawn from --------------------------------------------------------------------------------

/** The table the map draws: its axes and units, the values it holds now, and the run's cells where there is a run. */
function grid() {
  const s = at.state;
  if (!s || !s.table) return null;
  if (s.cells && s.cells.now) return { ...s.table, now: s.cells.now, cells: s.cells };
  const read = at.table && at.table.parameter === s.table.parameter ? at.table : null;
  return { ...s.table, rows: read ? read.rows : s.table.rows, columns: read ? read.columns : s.table.columns, now: read ? read.cells : null, cells: null };
}

/** The layer drawn: with no run there is nothing but the table to show. */
const layerShown = (g) => (g && g.cells ? at.layer : 'table');

/** Whether a cell lies inside the window of engine speed and load the run may change. */
function inside(g, r, c) {
  const settings = at.state.settings || {}, rpm = g.rows[r], load = g.columns[c];
  return !(settings.rpm_min != null && rpm < settings.rpm_min) && !(settings.rpm_max != null && rpm > settings.rpm_max) &&
    !(settings.load_min != null && load < settings.load_min) && !(settings.load_max != null && load > settings.load_max);
}

/** How each cell looks on the layer shown: its fill (null: the plain surface), its text, and its marks. One scale for
 *  the whole map, symmetric round nought where a layer goes both ways. */
function looksOf(g) {
  const layer = layerShown(g), cells = g.cells, R = g.rows.length, C = g.columns.length;
  const raw = [], plain = { share: null, text: '' };
  let most = 0, low = Infinity, high = -Infinity;
  for (let r = 0; r < R; r += 1) {
    const line = [];
    for (let c = 0; c < C; c += 1) {
      let one = plain;
      if (layer === 'table') {
        const value = g.now ? g.now[r][c] : null;
        if (value != null) { one = { value, text: fmt(value, g.decimals) }; low = Math.min(low, value); high = Math.max(high, value); }
      } else if (layer === 'changed') {
        const base = cells.base[r][c], proposed = cells.proposed ? cells.proposed[r][c] : null, kind = cells.kind[r][c];
        const percent = proposed != null ? percentOf(base, proposed) : kind ? percentOf(base, cells.now[r][c]) : null;
        if (percent != null) {
          one = { value: percent, hollow: proposed != null, carried: kind === 2 && proposed == null, arrow: percent >= 0 ? '▲' : '▼',
            text: fmt(Math.abs(percent), Math.abs(percent) < 9.95 ? 1 : 0) };
          most = Math.max(most, Math.abs(percent));
        }
      } else if (layer === 'error') {
        const error = cells.error[r][c];
        if (error != null) { one = { value: error, text: signed(error, Math.abs(error) < 9.95 ? 1 : 0) }; most = Math.max(most, Math.abs(error)); }
      } else {
        const seen = cells.seen[r][c];
        if (seen > 0) one = { value: seen, text: fmt(seen, seen < 9.95 ? 1 : 0) };
      }
      line.push(one);
    }
    raw.push(line);
  }
  const scale = Math.max(5, Math.ceil((most - 0.05) / 5) * 5);      // (25.0004 % is a rounding of 25 %)
  const span = high - low;
  for (const line of raw) {
    for (const one of line) {
      if (one.value == null) continue;
      one.share = layer === 'table' ? (span ? (one.value - low) / span : 0)
        : layer === 'coverage' ? Math.log1p(one.value) / Math.log1p(SPAN)
          : 0.5 + 0.5 * Math.max(-1, Math.min(1, one.value / scale));
      one.fill = rampAt(one.share);
    }
  }
  return { layer, cells: raw, scale, low, high };
}

// ---- asking the program --------------------------------------------------------------------------------------

async function ask() {
  if (!at.on || at.asking) return;
  at.asking = true;
  clearTimeout(at.timer);
  try {
    take(await api('/api/autotune'));
  } catch (error) {
    if (error.status === 404) { at.old = true; render(); }
  } finally {
    at.asking = false;
    if (at.on) at.timer = setTimeout(ask, running() ? 250 : 1000);
  }
}

function take(state) {
  at.old = false;
  at.state = state;
  at.got = performance.now();
  at.version += 1;
  if (!state.cells && state.table) {                     // no run: the table itself, read once for the picture
    const key = `${state.table.parameter}|${app.revision}|${app.signature}`;
    if (key !== at.tableKey) {
      at.tableKey = key;
      api(`/api/table?parameter=${state.table.parameter}`).then((table) => { at.table = table; at.version += 1; render(); }, () => { at.tableKey = ''; });
    }
  }
  render();
}

/** Send something to the program; what it answers is the state, and a refusal is said. */
async function act(path, body = {}) {
  try {
    take(await post(path, body));
  } catch (error) {
    notify(said(error));
  }
  refresh();                                             // the top row's pill
}

const startStop = () => act(running() ? '/api/autotune/stop' : '/api/autotune/start');

function applyProposals() {
  const stats = at.state && at.state.stats;
  if (stats && stats.proposed > 0) act('/api/autotune/apply');
}

function putBack() {
  if (!at.sure) {                                        // every cell the run changed would be put back: once more, in place
    at.sure = true;
    clearTimeout(at.sureTimer);
    at.sureTimer = setTimeout(() => { at.sure = false; render(); }, 5000);
    render();
    return;
  }
  at.sure = false;
  act('/api/autotune/put_back');
}

function chooseLayer(layer) {
  const g = grid();
  if (!g || !g.cells || !LAYERS.includes(layer)) return;
  at.layer = layer;
  store.set('fttune-autotune-layer', layer);
  at.version += 1;
  render();
}

// ---- the words of the screen -----------------------------------------------------------------------------------

/** "2400 rpm × −0.40 bar": a place on the table, in its axes' units. */
function placeText(g, rpm, load) {
  if (rpm == null || load == null) return '';
  return `${withUnit(fmt(rpm, 0), g.row_unit || 'rpm')} × ${withUnit(fmt(load, Math.max(decimalsNeeded(g.columns), g.load === 'tps' ? 0 : 2)), g.column_unit)}`;
}

function gateSentence(s, g) {
  const now = s.now || {}, settings = s.settings || {};
  if (s.state === 'stopped') return s.said ? t('Stopped: {why}', { why: s.said }) : t('Stopped');
  if (s.state !== 'running') return s.can === false && s.why ? `${t('Not running')} · ${s.why}` : t('Not running');
  const where = g && now.sensed ? placeText(g, along(g.rows, now.sensed[0]), along(g.columns, now.sensed[1])) : g ? placeText(g, now.rpm, now.load) : '';
  return {
    ok: () => t('Learning {where}', { where }),
    stopped: () => t('The engine is not running'),
    starting: () => t('Gathering the first readings'),
    lambda: () => t('Lambda reads outside {low} to {high}', { low: fmt(settings.lambda_min, 2), high: fmt(settings.lambda_max, 2) }),
    rpm: () => t('Outside the engine speed window'),
    load: () => t('Outside the load window'),
    cold: () => t('Engine below {temp} °C', { temp: fmt(settings.temp_min, 0) }),
    cut: () => t('Fuel cut'),
    throttle: () => t('The throttle is moving'),
    settling: () => t('Settling after the throttle moved'),
    target: () => t('No lambda target'),
    moving: () => t('The engine is moving across the table faster than the sensor follows'),
    idle: () => t('Not running'),
  }[now.gate || 'idle']?.() || '';
}

/** The line of facts under the name, as HTML: the table, the target, the dead time (marked when it is not known). */
function headLine(s) {
  if (!s.table) return esc(s.why || t('This tune has no main fuel table for autotune to work on.'));
  const target = s.target || {}, dead = s.dead_time || {};
  const aim = target.setting === 'ecu' || target.setting == null
    ? (target.table ? t('target: the ECU’s, else its {table}', { table: target.table.title }) : t('target: the ECU’s'))
    : t('target: λ {value}', { value: fmt(target.setting, 2) });
  const deadText = dead.from === 'unknown' ? t('dead time unknown, taken as 0 ms')
    : dead.from === 'ecu' ? t('dead time {ms} ms, the ECU’s', { ms: fmt(dead.ms, 2) }) : t('dead time {ms} ms', { ms: fmt(dead.ms, 2) });
  const dead_ = dead.from === 'unknown'      // the whole pulse is scaled then: it has to stand out
    ? `<span class="at-warn" data-tip="${esc(t('The dead time is not known, so the whole pulse is scaled: give it in the settings.'))}">${esc(deadText)}</span>` : esc(deadText);
  return [esc(s.table.title), esc(aim), dead_].join(' · ');
}

/** What Start will do, with no run: in a few words, from the settings. */
function startWillDo(s) {
  const settings = s.settings || {}, table = s.table ? s.table.title : t('the main fuel table');
  const speeds = settings.rpm_max != null ? t('{low} to {high} rpm', { low: fmt(settings.rpm_min, 0), high: fmt(settings.rpm_max, 0) })
    : t('from {low} rpm', { low: fmt(settings.rpm_min, 0) });
  const parts = settings.mode === 'propose'
    ? [t('Start learns {table} and only proposes: nothing is written until Apply proposals is pressed. It runs on an ECU that is locked for writing too.', { table })]
    : [t('Start changes {table} in the ECU’s working memory as it learns, at most {step} % a cell at a time and {total} % altogether. Nothing is saved to the ECU’s flash.',
      { table, step: fmt(settings.step_max, 1).replace(/\.0$/, ''), total: fmt(settings.total_max, 0) })];
  parts.push(t('Cells {speeds}, with the engine at {temp} °C or warmer.', { speeds, temp: fmt(settings.temp_min, 0) }));
  return parts.join(' ');
}

// ---- painting the parts that are not the map --------------------------------------------------------------------

function render() {
  if (!at.on) return;
  const s = at.state, g = grid();
  const there = Boolean(s && s.table), live = running(), stats = s && s.stats;
  $('at-sub').innerHTML = at.old ? esc(t('The fttune running behind this page is older than the page: start it again.')) : s ? headLine(s) : '';
  $('at-sub').dataset.tip = $('at-sub').textContent;
  const settings = (s && s.settings) || {};
  for (const button of $('at-level').children) {
    button.setAttribute('aria-pressed', String(settings.level === button.dataset.levelAt));
    button.disabled = !s;
  }
  $('at-level').dataset.tip = settings.level === 'custom' ? t('Custom: the controller’s numbers were set by hand in the settings') : '';
  for (const button of $('at-mode').children) {
    button.setAttribute('aria-pressed', String(settings.mode === button.dataset.modeAt));
    button.disabled = !s;
  }
  const go = $('at-go');
  go.classList.toggle('running', live);
  go.classList.toggle('cannot', !live && Boolean(s) && s.can === false);     // pressable all the same: the refusal says why
  go.disabled = !s || (!live && !there);
  go.dataset.tip = live ? t('Stop autotune; what it changed stays (Space)') : s && s.can === false ? (s.why || '') : t('Start autotune (Space)');
  $('at-settings').disabled = !s;

  // the gate row: a mark for each condition, lit while it holds; the one that holds learning back is marked
  const now = (s && s.now) || {}, gates = now.gates || {}, blocking = live ? BLOCKS[now.gate] : null;
  for (const mark of $('at-gates').querySelectorAll('[data-gate]')) {
    const state = gates[mark.dataset.gate];
    mark.dataset.on = state === true ? 'yes' : state === false ? 'no' : '';
    mark.classList.toggle('blocking', blocking === mark.dataset.gate);
  }
  const sentence = s ? gateSentence(s, g) : '';
  $('at-said').textContent = sentence;
  $('at-said').dataset.tip = sentence;
  $('at-said').className = `at-said${live && now.gate === 'ok' ? ' ok' : ''}`;

  // the layer switch: with no run only the table itself has something to show
  const shown = layerShown(g);
  for (const button of $('at-layers').children) {
    button.setAttribute('aria-pressed', String(button.dataset.layer === shown));
    button.disabled = !g || (!g.cells && button.dataset.layer !== 'table');
  }
  at.looks = g && g.now ? looksOf(g) : null;
  legend(g);
  const empty = at.old ? t('The fttune running behind this page is older than the page: start it again.')
    : !s ? '' : !s.table ? (s.why || t('This tune has no main fuel table for autotune to work on.')) : !g.now ? t('Reading the table…') : '';
  $('at-empty').textContent = empty;
  $('at-empty').hidden = !empty;

  renderNow(s);
  renderRun(s, g, stats);
  renderLog(s, g);
  readout();
  paintAutotune();
}

function legend(g) {
  const looks = at.looks, layer = looks ? looks.layer : 'table';
  $('at-ramp').style.background = `linear-gradient(to right, ${HEAT.join(', ')})`;
  $('at-legend').style.visibility = looks ? 'visible' : 'hidden';
  if (!looks) return;
  if (layer === 'changed') {
    $('at-low').textContent = `−${looks.scale} %`;
    $('at-high').textContent = `+${looks.scale} %`;
    $('at-key').textContent = t('▲ fuel added · ▼ fuel removed');
  } else if (layer === 'error') {
    $('at-low').textContent = t('rich {value}', { value: `−${looks.scale} %` });
    $('at-high').textContent = t('{value} lean', { value: `+${looks.scale} %` });
    $('at-key').textContent = t('the mean error each cell reads now');
  } else if (layer === 'coverage') {
    $('at-low').textContent = '0 s';
    $('at-high').textContent = `${SPAN} s`;
    $('at-key').textContent = t('seconds of readings');
  } else {
    const unit = g ? g.value_unit : '';
    $('at-low').textContent = Number.isFinite(looks.low) ? withUnit(fmt(looks.low, g.decimals), unit) : '';
    $('at-high').textContent = Number.isFinite(looks.high) ? withUnit(fmt(looks.high, g.decimals), unit) : '';
    $('at-key').textContent = g && g.cells ? t('the values the table holds now') : t('the table as the ECU holds it');
  }
  $('at-legend').dataset.tip = $('at-key').textContent;      // (in a narrow window the key itself is left out)
}

function renderNow(s) {
  const now = (s && s.now) || {};
  $('at-lam').textContent = fmt(now.lam, 3);
  const aim = now.target > 0 ? now.target : null;            // 0: the ECU's closed loop is not running, so no target
  $('at-target').textContent = fmt(aim, 3);
  $('at-target-from').textContent = aim == null ? '' : { live: t('the ECU’s'), table: t('from its table'), fixed: t('fixed') }[now.target_from] || '';
  $('at-corr').textContent = now.correction == null ? '–' : `${signed(now.correction, 1)} %`;
  const error = now.error;
  $('at-error').textContent = error == null ? '–' : `${signed(error, 1)} %`;
  $('at-error-way').textContent = error == null || Math.abs(error) < 0.05 ? '' : error > 0 ? t('lean') : t('rich');
  const mark = $('at-meter').querySelector('i');
  if (error == null) mark.style.visibility = 'hidden';
  else {
    const share = 0.5 + 0.5 * Math.max(-1, Math.min(1, error / 10));
    mark.style.visibility = 'visible';
    mark.style.left = `${(share * 100).toFixed(1)}%`;
    mark.style.background = `rgb(${rampAt(share).join(',')})`;
  }
  $('at-delay').textContent = now.delay == null ? '–' : `${fmt(now.delay, 2)} s`;
}

function renderRun(s, g, stats) {
  const live = running(), record = Boolean(stats);
  $('at-run-title').textContent = s && s.who === 'agent' ? t('This run · started by an agent') : t('This run');
  const body = $('at-run-body');
  if (!record) {
    body.className = 'at-run-body at-will';
    const why = s && s.can === false && s.why ? `<span class="at-why">${esc(s.why)}</span> ` : '';
    body.innerHTML = s ? `${why}${esc(startWillDo(s))}` : '';
  } else {
    body.className = 'at-run-body';
    const rows = [
      [t('Cells changed'), `<small data-tip="${esc(t('{measured} from readings · {carried} from neighbours', { measured: stats.measured, carried: stats.carried }))}">${stats.measured} + ${stats.carried} =</small><b>${stats.changed}</b>`],
      [t('Writes · time'), `<b>${stats.writes}</b><small>·</small><b>${clock(s.seconds)}</b>`],
      [t('Mean error'), stats.error_before == null ? '<b>–</b>'
        : `<b>${fmt(stats.error_before, 1)} %</b><small>→</small><b>${stats.error_now == null ? '–' : `${fmt(stats.error_now, 1)} %`}</b>`],
      [t('Proposed · at limit · not answering'), `<b>${stats.proposed}</b><small>·</small><b>${stats.at_limit}</b><small>·</small>${stats.stuck > 0
        ? `<b class="at-stuck" data-tip="${esc(t('Cells whose lambda did not answer to two corrections. Look for a misfire, the sensor, the fuel supply.'))}">${stats.stuck}</b>`
        : `<b>${stats.stuck == null ? '–' : stats.stuck}</b>`}`],
    ];
    body.innerHTML = rows.map(([label, value]) => `<div><span>${label}</span><span class="v">${value}</span></div>`).join('');
  }
  const apply = $('at-apply');
  apply.disabled = !(stats && stats.proposed > 0) || !s.can_write;
  apply.dataset.tip = s && !s.can_write && stats && stats.proposed ? (s.why_write || '') : t('Write the proposals into the ECU’s working memory now (Enter)');
  const back = $('at-back'), changed = stats ? stats.changed : 0;
  back.disabled = !changed || !s.can_write;
  if (back.disabled) at.sure = false;
  back.classList.toggle('sure', at.sure);
  back.textContent = at.sure ? (changed === 1 ? t('Put back {count} cell? Press again', { count: changed }) : t('Put back {count} cells? Press again', { count: changed })) : t('Put back');
  back.dataset.tip = s && !s.can_write && changed ? (s.why_write || '') : t('Stop, and give every cell the run changed what it held when the run began');
  $('at-reset').disabled = !(s && s.state === 'stopped');
  $('at-reset').dataset.tip = t('Forget this run’s record, so that Start begins a new one');
}

function renderLog(s, g) {
  const list = $('at-log'), log = (s && s.log) || [];
  if (!g || !log.length) {
    list.innerHTML = `<li class="none">${esc(s && s.state === 'running' ? t('No cell changed yet.') : t('The cells autotune changes are listed here, the newest first.'))}</li>`;
    return;
  }
  const room = list.clientHeight ? Math.max(1, Math.floor(list.clientHeight / 24)) : 10;
  const scale = at.looks && at.looks.layer === 'changed' ? at.looks.scale : Math.max(5, Math.ceil(Math.max(...log.map((one) => Math.abs(one.percent || 0))) / 5 - 1e-9) * 5);
  const rowDecimals = decimalsNeeded(g.rows), columnDecimals = Math.max(decimalsNeeded(g.columns), g.load === 'tps' ? 0 : 2);
  const kinds = { measured: '', carried: t('from its neighbours'), guard: t('lean under boost: fuel added at once'), back: t('put back') };
  list.innerHTML = log.slice(0, room).map((one) => {
    const share = 0.5 + 0.5 * Math.max(-1, Math.min(1, (one.percent || 0) / scale)), fill = rampAt(share);
    const ago = one.ago + since();
    const tip = [t('{ago} s ago', { ago: fmt(ago, 0) }), kinds[one.kind] || '',
      one.lam != null ? t('lambda {lam} against {target}, ECU correction {correction} %', { lam: fmt(one.lam, 3), target: fmt(one.target, 3), correction: signed(one.correction, 1) }) : '']
      .filter(Boolean).join(' · ');
    return `<li class="k-${esc(one.kind)}" data-tip="${esc(tip)}"><i class="sw" style="background:rgb(${fill.join(',')})"></i>` +
      `<span class="where">${fmt(one.row, rowDecimals)} × ${fmt(one.column, columnDecimals)}</span>` +
      `<span class="vals"><s>${fmt(one.before, g.decimals)}</s> → <b>${fmt(one.after, g.decimals)}</b></span>` +
      `<span class="pct ${one.percent >= 0 ? 'up' : 'down'}">${one.percent >= 0 ? '▲' : '▼'} ${fmt(Math.abs(one.percent), 1)} %</span>` +
      `<span class="kind">${one.kind === 'carried' ? '≈' : one.kind === 'guard' ? '!' : one.kind === 'back' ? '↺' : ''}</span></li>`;
  }).join('');
}

/** What is known of one cell, in words: the one under the pointer, else the one the engine is in. */
function cellWords(g, r, c, html) {
  const where = placeText(g, g.rows[r], g.columns[c]), b = (text) => (html ? `<b>${esc(text)}</b>` : text);
  const unit = g.value_unit, parts = [];
  const cells = g.cells;
  if (!cells) {
    if (g.now) parts.push(b(withUnit(fmt(g.now[r][c], g.decimals), unit)));
    return { where, parts };
  }
  const base = cells.base[r][c], now = cells.now[r][c], percent = percentOf(base, now), kind = cells.kind[r][c];
  parts.push(kind ? `${fmt(base, g.decimals)} → ${b(withUnit(fmt(now, g.decimals), unit))} (${signed(percent, 1)} %)` : b(withUnit(fmt(now, g.decimals), unit)));
  if (cells.proposed && cells.proposed[r][c] != null) parts.push(t('proposed {value} ({percent} %)', { value: fmt(cells.proposed[r][c], g.decimals), percent: signed(percentOf(base, cells.proposed[r][c]), 1) }));
  parts.push(t('{seconds} s read', { seconds: fmt(cells.seen[r][c] || 0, 1) }));
  if (cells.error[r][c] != null) parts.push(t('error {error} %', { error: signed(cells.error[r][c], 1) }));
  const flags = cells.flags[r][c];
  if (kind === 2) parts.push(t('carried from its neighbours'));
  if (flags & 1) parts.push(t('at its limit'));
  if (flags & 2) parts.push(t('leaner held back under boost'));
  if (flags & 4) parts.push(t('readings scattered'));
  if (flags & 8) parts.push(t('settling after a change'));
  if (flags & 16) parts.push(t('two corrections did not move its lambda: left alone'));
  if (!inside(g, r, c)) parts.push(t('outside the window'));
  return { where, parts };
}

function readout() {
  const g = grid(), box = $('at-readout');
  if (!g || !g.now) { box.innerHTML = ''; return; }
  let cell = at.hover;
  if (!cell) {
    const p = enginePlace(g);
    if (p) cell = [Math.round(p[0]), Math.round(p[1])];
  }
  if (!cell) { box.textContent = t('Point at a cell to see what autotune knows of it.'); return; }
  const words = cellWords(g, cell[0], cell[1], true);
  box.innerHTML = `${at.hover ? '' : '<span class="key"></span>'}<b>${esc(words.where)}</b> · ${words.parts.join(' · ')}`;
}

// ---- the map ----------------------------------------------------------------------------------------------------

function widest(ctx, texts) {
  let most = 0;
  for (const text of texts) if (text) most = Math.max(most, ctx.measureText(text).width);
  return most;
}

function layoutOf(ctx, g, width, height) {
  const R = g.rows.length, C = g.columns.length;
  const rowDecimals = decimalsNeeded(g.rows), columnDecimals = decimalsNeeded(g.columns);
  const rowsText = g.rows.map((value) => fmt(value, rowDecimals)), columnsText = g.columns.map((value) => fmt(value, columnDecimals));
  const corner = [g.column_unit ? `${g.column_unit} →` : '', g.row_unit ? `${g.row_unit} ↓` : ''];
  const top = 30;
  const ch = Math.max(4, Math.min(48, (height - top - 2) / R));
  const rowFont = Math.max(7, Math.min(11.5, ch - 3));
  ctx.font = `500 ${rowFont}px ${FONT}`;
  let head = widest(ctx, rowsText) + 12;
  ctx.font = `500 10px ${FONT}`;
  head = Math.ceil(Math.max(head, widest(ctx, corner) + 10, 30));
  const cw = Math.max(4, (width - head - 2) / C);
  ctx.font = `500 11.5px ${FONT}`;
  const wide = widest(ctx, columnsText) || 1;
  const columnFont = Math.max(7, Math.min(11.5, 11.5 * (cw - 4) / wide));
  const columnStep = Math.max(1, Math.ceil((wide * columnFont / 11.5 + 4) / cw));
  const rowStep = Math.max(1, Math.ceil((rowFont + 1) / ch));
  const gap = cw > 22 && ch > 15 ? 2 : 1;
  return { R, C, x0: head, y0: top, cw, ch, gap, rowsText, columnsText, corner, rowFont, columnFont, columnStep, rowStep, width, height };
}

const cellBox = (L, r, c) => [L.x0 + c * L.cw + L.gap / 2, L.y0 + r * L.ch + L.gap / 2, L.cw - L.gap, L.ch - L.gap];

function roundRect(ctx, x, y, w, h, radius) {
  const k = Math.max(0, Math.min(radius, w / 2, h / 2));
  ctx.beginPath();
  ctx.moveTo(x + k, y);
  ctx.arcTo(x + w, y, x + w, y + h, k);
  ctx.arcTo(x + w, y + h, x, y + h, k);
  ctx.arcTo(x, y + h, x, y, k);
  ctx.arcTo(x, y, x + w, y, k);
  ctx.closePath();
}

/** The cells, drawn once for every answer of the program: fills, numbers, the veil and the marks that stay. */
function drawBase(g, width, height) {
  const ratio = window.devicePixelRatio || 1;
  const base = at.base || (at.base = document.createElement('canvas'));
  base.width = Math.round(width * ratio);
  base.height = Math.round(height * ratio);
  const ctx = base.getContext('2d');
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.clearRect(0, 0, width, height);
  const L = at.layout = layoutOf(ctx, g, width, height), looks = at.looks, colours = at.colours;
  const cells = g.cells, radius = L.gap > 1 ? 3 : 1.5;
  // the size of the figures: one for the whole map, the largest that fits the widest of them; the arrows go first
  const texts = [], bare = [];
  for (const line of looks.cells) for (const one of line) if (one.text) { texts.push(one.arrow ? `${one.arrow}${one.text}` : one.text); bare.push(one.text); }
  ctx.font = `600 10px ${FONT}`;
  const fit = (list) => (list.length ? Math.min(12, L.ch * 0.62, 10 * (L.cw - L.gap - 4) / Math.max(1, widest(ctx, list))) : 0);
  let size = fit(texts), arrows = looks.layer === 'changed';
  if (size < SMALLEST && arrows) { arrows = false; size = fit(bare); }
  const numbers = size >= SMALLEST;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.font = `${looks.layer === 'table' ? 500 : 600} ${size}px ${FONT}`;
  for (let r = 0; r < L.R; r += 1) {
    for (let c = 0; c < L.C; c += 1) {
      const one = looks.cells[r][c], [x, y, w, h] = cellBox(L, r, c);
      let ink = colours.ink3;
      if (!one.fill) {
        ctx.fillStyle = colours.wash;
        roundRect(ctx, x, y, w, h, radius);
        ctx.fill();
      } else if (one.hollow) {                          // a proposal not yet written: its colour as an edge, the cell plain
        ctx.fillStyle = colours.wash;
        roundRect(ctx, x, y, w, h, radius);
        ctx.fill();
        const edge = Math.min(2.5, Math.max(1.2, Math.min(w, h) / 6));
        ctx.strokeStyle = `rgb(${one.fill.join(',')})`;
        ctx.lineWidth = edge;
        roundRect(ctx, x + edge / 2, y + edge / 2, w - edge, h - edge, Math.max(0, radius - edge / 2));
        ctx.stroke();
        ink = colours.ink1;
      } else if (one.carried) {                          // carried from its neighbours: lighter, its own colour as a dashed edge
        const fill = mix(one.fill, 0.42);
        ctx.fillStyle = `rgb(${fill.join(',')})`;
        roundRect(ctx, x, y, w, h, radius);
        ctx.fill();
        ctx.save();
        ctx.setLineDash([3, 2]);
        ctx.strokeStyle = `rgb(${one.fill.join(',')})`;
        ctx.lineWidth = 1.5;
        roundRect(ctx, x + 0.75, y + 0.75, w - 1.5, h - 1.5, radius);
        ctx.stroke();
        ctx.restore();
        ink = inkOn(fill);
      } else {
        ctx.fillStyle = `rgb(${one.fill.join(',')})`;
        roundRect(ctx, x, y, w, h, radius);
        ctx.fill();
        ink = inkOn(one.fill);
      }
      if (numbers && one.text) {
        ctx.fillStyle = ink;
        ctx.fillText(arrows && one.arrow ? `${one.arrow}${one.text}` : one.text, x + w / 2, y + h / 2 + 0.5);
      }
      if (cells && cells.flags[r][c] & 1) {             // at its limit: a small mark in its corner
        const k = Math.max(3, Math.min(7, Math.min(w, h) / 3));
        ctx.fillStyle = one.fill && !one.hollow ? inkOn(one.carried ? mix(one.fill, 0.42) : one.fill) : colours.ink1;
        ctx.beginPath();
        ctx.moveTo(x + w - k, y);
        ctx.lineTo(x + w - radius / 2, y);
        ctx.lineTo(x + w, y + radius / 2);
        ctx.lineTo(x + w, y + k);
        ctx.closePath();
        ctx.fill();
      }
      if (cells && cells.flags[r][c] & 16) {            // its corrections do not move its lambda: a mark of its own, low left
        const k = Math.max(4, Math.min(9, Math.min(w, h) / 2.4));
        ctx.save();
        ctx.beginPath(); ctx.rect(x, y, w, h); ctx.clip();
        ctx.beginPath();
        ctx.moveTo(x - 1, y + h - k - 1);
        ctx.lineTo(x + k + 1, y + h + 1);
        ctx.lineTo(x - 1, y + h + 1);
        ctx.closePath();
        ctx.fillStyle = colours.serious;
        ctx.fill();
        ctx.strokeStyle = colours.surface;                // outlined, so that it shows on a warm fill too
        ctx.lineWidth = 1.5;
        ctx.stroke();
        ctx.restore();
      }
      if (!inside(g, r, c)) {                            // outside the window of the run: under a veil
        ctx.save();
        ctx.globalAlpha = 0.68;
        ctx.fillStyle = colours.surface;
        ctx.fillRect(x - L.gap / 2, y - L.gap / 2, w + L.gap, h + L.gap);
        ctx.restore();
      }
    }
  }
}

/** Where the engine is on the table now, as fractional row and column: from the live values twenty times a second,
 *  else from the program's latest answer. */
function enginePlace(g) {
  const values = app.frame ? app.frame.values : null;
  if (values && liveIsFresh()) {
    const rpm = values[RPM], load = values[g.load === 'tps' ? TPS : MAP];
    if (rpm != null && load != null) return [locate(g.rows, rpm), locate(g.columns, load)];
  }
  const now = at.state && at.state.now;
  return now && now.at ? now.at : null;
}

function ring(ctx, x, y, dashed) {
  const colours = at.colours;
  ctx.save();
  ctx.beginPath();
  ctx.arc(x, y, 7, 0, Math.PI * 2);
  ctx.strokeStyle = colours.surface;
  ctx.lineWidth = dashed ? 5 : 7;
  ctx.globalAlpha = dashed ? 0.85 : 1;
  ctx.stroke();
  ctx.globalAlpha = 1;
  ctx.beginPath();
  ctx.arc(x, y, 7, 0, Math.PI * 2);
  ctx.strokeStyle = colours.now;
  ctx.lineWidth = dashed ? 2 : 3;
  if (dashed) ctx.setLineDash([3, 2.6]);
  ctx.stroke();
  ctx.restore();
}

/** The map as it is now: the cells, then what moves over them (the headings of the engine's cell, the edges of
 *  cells just written, the rings). Drawn for every live frame. */
function drawMap() {
  const canvas = $('at-map');
  if (!canvas.clientWidth || !canvas.clientHeight) return;
  const g = grid();
  const { ctx, width, height } = sized(canvas);
  if (!g || !g.now || !at.looks) { at.layout = null; return; }
  const key = [width, height, at.version, at.theme, window.devicePixelRatio].join('|');
  if (key !== at.baseKey) { drawBase(g, width, height); at.baseKey = key; }
  ctx.drawImage(at.base, 0, 0, width, height);
  const L = at.layout, colours = at.colours;
  const place = enginePlace(g), here = place ? [Math.round(place[0]), Math.round(place[1])] : null;

  // the headings, as the Tables view has them: the engine's row and column marked
  ctx.textBaseline = 'middle';
  ctx.fillStyle = colours.ink3;
  ctx.font = `500 10px ${FONT}`;
  ctx.textAlign = 'right';
  if (L.corner[0]) ctx.fillText(L.corner[0], L.x0 - 6, 8);
  if (L.corner[1]) ctx.fillText(L.corner[1], L.x0 - 6, 21);
  for (let c = 0; c < L.C; c += 1) {
    const now = here && here[1] === c;
    if (c % L.columnStep && !now) continue;
    const x = L.x0 + (c + 0.5) * L.cw;
    ctx.font = `${now ? 700 : 500} ${L.columnFont}px ${FONT}`;
    ctx.fillStyle = now ? colours.ink1 : colours.ink2;
    ctx.textAlign = 'center';
    ctx.fillText(L.columnsText[c], x, L.y0 - 11);
    if (now) { ctx.fillStyle = colours.now; ctx.fillRect(x - L.cw / 2 + 2, L.y0 - 3, L.cw - 4, 2); }
  }
  for (let r = 0; r < L.R; r += 1) {
    const now = here && here[0] === r;
    if (r % L.rowStep && !now) continue;
    const y = L.y0 + (r + 0.5) * L.ch;
    ctx.font = `${now ? 700 : 500} ${L.rowFont}px ${FONT}`;
    ctx.fillStyle = now ? colours.ink1 : colours.ink2;
    ctx.textAlign = 'right';
    ctx.fillText(L.rowsText[r], L.x0 - 7, y + 0.5);
    if (now) { ctx.fillStyle = colours.now; ctx.fillRect(L.x0 - 3, y - L.ch / 2 + 1, 2, L.ch - 2); }
  }

  // a cell just written: a bright edge that fades, in the colour of what happens now (the ring's)
  const cells = g.cells;
  if (cells && cells.age) {
    const later = since();
    for (let r = 0; r < L.R; r += 1) {
      for (let c = 0; c < L.C; c += 1) {
        const age = cells.age[r][c];
        if (age == null || age + later >= FRESH_WRITE) continue;
        const [x, y, w, h] = cellBox(L, r, c), fade = 1 - (age + later) / FRESH_WRITE;
        ctx.save();
        ctx.globalAlpha = fade;
        ctx.strokeStyle = colours.now;
        ctx.lineWidth = 2;
        ctx.strokeRect(x, y, w, h);
        ctx.strokeStyle = colours.surface;
        ctx.lineWidth = 1;
        ctx.strokeRect(x + 1.5, y + 1.5, w - 3, h - 3);
        ctx.restore();
      }
    }
  }
  if (at.hover) {                                        // the cell under the pointer, as a cell of a grid is marked
    const [x, y, w, h] = cellBox(L, at.hover[0], at.hover[1]);
    ctx.strokeStyle = colours.surface;
    ctx.lineWidth = 1;
    ctx.strokeRect(x + 1.5, y + 1.5, w - 3, h - 3);
    ctx.strokeStyle = colours.ink1;
    ctx.strokeRect(x + 0.5, y + 0.5, w - 1, h - 1);
  }

  const px = (p) => L.x0 + (p[1] + 0.5) * L.cw, py = (p) => L.y0 + (p[0] + 0.5) * L.ch;
  // the dashed ring: where the reading on the sensor now belongs (the engine was there a moment ago)
  const sensed = running() && at.state.now && at.state.now.sensed;
  if (sensed) {
    at.sensed = at.sensed ? [at.sensed[0] + (sensed[0] - at.sensed[0]) * 0.3, at.sensed[1] + (sensed[1] - at.sensed[1]) * 0.3] : sensed.slice();
    ring(ctx, px(at.sensed), py(at.sensed), true);
  } else at.sensed = null;
  // the ring: where the engine is now, with the way it came, as on a table
  if (place) {
    at.trail.push(place);
    if (at.trail.length > TRAIL) at.trail.shift();
    ctx.save();
    ctx.strokeStyle = colours.now;
    ctx.lineWidth = 2;
    ctx.lineCap = 'round';
    for (let i = 1; i < at.trail.length; i += 1) {
      ctx.globalAlpha = 0.55 * i / (at.trail.length - 1);
      ctx.beginPath();
      ctx.moveTo(px(at.trail[i - 1]), py(at.trail[i - 1]));
      ctx.lineTo(px(at.trail[i]), py(at.trail[i]));
      ctx.stroke();
    }
    ctx.restore();
    ring(ctx, px(place), py(place), false);
  } else at.trail = [];
}

// ---- the trace: lambda against the target, and the ECU's correction ------------------------------------------

/** The trace as columns of numbers (the contract's shape), also from a list of points. */
function traceOf(trace) {
  if (!trace) return null;
  if (!Array.isArray(trace)) return trace;
  const columns = { ago: [], lam: [], target: [], correction: [], used: [], writes: [] };
  for (const point of trace) for (const name of ['ago', 'lam', 'target', 'correction', 'used']) columns[name].push(point[name]);
  return columns;
}

function drawTrace() {
  const canvas = $('at-trace');
  if (!canvas.clientWidth || !canvas.clientHeight) return;
  const { ctx, width, height } = sized(canvas);
  const colours = at.colours, trace = traceOf(at.state && at.state.trace);
  const LEFT = 40, RIGHT = 44, TOP = 4, BOTTOM = 16, wide = width - LEFT - RIGHT;
  const deep = height - TOP - BOTTOM, upper = Math.round(deep * 0.62), lower = deep - upper - 8;
  const lamTop = TOP, corrTop = TOP + upper + 8, shift = elapsed();
  const x = (ago) => LEFT + (1 - (ago + shift) / SPAN) * wide;
  ctx.font = `11px ${FONT}`;
  ctx.lineWidth = 1;
  ctx.textBaseline = 'top';
  ctx.textAlign = 'center';
  for (const ago of [30, 20, 10, 0]) {
    const at0 = Math.round(LEFT + (1 - ago / SPAN) * wide) + 0.5;
    ctx.strokeStyle = colours.line;
    ctx.beginPath(); ctx.moveTo(at0, lamTop); ctx.lineTo(at0, corrTop + lower); ctx.stroke();
    ctx.fillStyle = colours.ink3;
    ctx.fillText(ago ? `−${ago} s` : t('now'), Math.min(width - RIGHT - 10, Math.max(LEFT + 14, at0)), height - BOTTOM + 3);
  }
  const ago = trace && trace.ago ? trace.ago : [];
  // the scale of lambda: from the lowest target on show less 0.10 to the highest plus 0.15, so that a fuel cut (1.45)
  // does not flatten what matters; a reading beyond leaves the plot at its edge
  let low = Infinity, high = -Infinity;
  for (const value of (trace && trace.target) || []) if (value != null && value > 0) { low = Math.min(low, value); high = Math.max(high, value); }
  if (!Number.isFinite(low)) {                             // no target on show: round what was read
    for (const value of (trace && trace.lam) || []) if (value != null && value > 0) { low = Math.min(low, value); high = Math.max(high, value); }
    if (!Number.isFinite(low)) { low = 0.95; high = 0.95; }
    low = Math.min(low, 1.3); high = Math.max(Math.min(high, 1.3), low);
  }
  low -= 0.10; high += 0.15;
  const ly = (value) => lamTop + upper * (1 - (value - low) / (high - low));
  const ticks = niceTicks(low, high, Math.max(2, Math.floor(upper / 28)));
  ctx.textAlign = 'right';
  ctx.textBaseline = 'middle';
  for (const value of ticks.ticks) {
    if (value < low || value > high) continue;
    const y = Math.round(ly(value)) + 0.5;
    ctx.strokeStyle = colours.line;
    ctx.beginPath(); ctx.moveTo(LEFT, y); ctx.lineTo(width - RIGHT, y); ctx.stroke();
    ctx.fillStyle = colours.ink3;
    ctx.fillText(fmt(value, Math.max(2, ticks.decimals)), LEFT - 6, y);
  }
  // the scale of the correction: symmetric round nought, at least 5 %
  let most = 0;
  for (const value of (trace && trace.correction) || []) if (value != null) most = Math.max(most, Math.abs(value));
  const reach = Math.max(5, Math.ceil(most / 5 - 1e-9) * 5);
  const cy = (value) => corrTop + lower * (1 - (value + reach) / (2 * reach));
  ctx.textAlign = 'left';
  for (const value of [reach, 0, -reach]) {
    const y = Math.round(cy(value)) + 0.5;
    ctx.strokeStyle = value ? colours.line : colours.axis;
    ctx.beginPath(); ctx.moveTo(LEFT, y); ctx.lineTo(width - RIGHT, y); ctx.stroke();
    ctx.fillStyle = colours.ink3;
    ctx.fillText(`${value > 0 ? '+' : ''}${fmt(value, 0)} %`, width - RIGHT + 6, y);
  }
  if (!ago.length) return;
  ctx.save();
  ctx.beginPath(); ctx.rect(LEFT, 0, wide, height); ctx.clip();
  // the readings learnt from: a band under the lambda line
  if (trace.used) {
    ctx.fillStyle = colours.lam;
    ctx.globalAlpha = 0.45;
    for (let i = 0; i < ago.length; i += 1) {
      if (!trace.used[i]) continue;
      const from = x(ago[i]), to = i + 1 < ago.length ? x(ago[i + 1]) : x(0);
      ctx.fillRect(from, lamTop + upper + 2, Math.max(1, to - from + 0.5), 3);
    }
    ctx.globalAlpha = 1;
  }
  // each write to the ECU: a quiet line through both, and a small mark on top
  for (const when of trace.writes || []) {
    const wx = Math.round(x(when)) + 0.5;
    ctx.strokeStyle = colours.ink3;
    ctx.globalAlpha = 0.5;
    ctx.beginPath(); ctx.moveTo(wx, lamTop); ctx.lineTo(wx, corrTop + lower); ctx.stroke();
    ctx.globalAlpha = 1;
    ctx.fillStyle = colours.ink2;
    ctx.beginPath(); ctx.moveTo(wx - 3, lamTop); ctx.lineTo(wx + 3, lamTop); ctx.lineTo(wx, lamTop + 4); ctx.closePath(); ctx.fill();
  }
  const line = (values, y, colour, width, dash) => {
    ctx.save();
    ctx.strokeStyle = colour;
    ctx.lineWidth = width;
    ctx.lineJoin = 'round';
    if (dash) ctx.setLineDash(dash);
    ctx.beginPath();
    let open = false;
    for (let i = 0; i < ago.length; i += 1) {
      const value = values[i];
      if (value == null || (y === ly && value <= 0)) { open = false; continue; }
      if (open) ctx.lineTo(x(ago[i]), y(value)); else ctx.moveTo(x(ago[i]), y(value));
      open = true;
    }
    ctx.stroke();
    ctx.restore();
  };
  if (trace.correction) {
    ctx.save();
    ctx.fillStyle = colours.corr;
    ctx.globalAlpha = 0.16;
    ctx.beginPath();
    let open = false, first = 0;
    for (let i = 0; i < ago.length; i += 1) {
      const value = trace.correction[i];
      if (value == null) continue;
      if (!open) { ctx.moveTo(x(ago[i]), cy(0)); first = i; open = true; }
      ctx.lineTo(x(ago[i]), cy(value));
      if (i === ago.length - 1) ctx.lineTo(x(ago[i]), cy(0));
    }
    if (open) { ctx.lineTo(x(ago[first]), cy(0)); ctx.fill(); }
    ctx.restore();
    line(trace.correction, cy, colours.corr, 1.3);
  }
  ctx.save();
  ctx.beginPath(); ctx.rect(LEFT, lamTop, wide, upper); ctx.clip();     // lambda stays in its own band
  if (trace.target) line(trace.target, ly, colours.ink2, 1.2, [4, 3]);
  if (trace.lam) line(trace.lam, ly, colours.lam, 1.6);
  ctx.restore();
  ctx.restore();
}

// ---- the view -------------------------------------------------------------------------------------------------

/** Draw what moves: the map and the trace. With ``fresh`` the colours are read again and the cells drawn anew. */
export function paintAutotune(fresh = false) {
  if (!at.on) return;
  if (fresh || at.theme !== (isDark() ? 'dark' : 'light') || !at.colours.surface) { readColours(); at.baseKey = ''; }
  drawMap();
  drawTrace();
}

export function openAutotune() {
  const was = at.on;
  at.on = true;
  if (!was) { at.trail = []; at.sensed = null; render(); }
  ask();
}

export function closeAutotune() {
  if (!at.on) return;
  at.on = false;
  clearTimeout(at.timer);
  at.hover = null;
  $('tooltip').hidden = true;
}

// ---- the settings, in the sheet -------------------------------------------------------------------------------

// [setting, label, unit, what it does, kind]: kind "none" may be left empty (no limit), "ecu" may be the ECU's own
function blocks(s) {
  const loadUnit = (s.table && s.table.column_unit) || '';
  return [
    { title: t('Where it acts'), rows: [
      ['rpm_min', t('Lowest engine speed'), 'rpm', t('No cell below this engine speed is changed.')],
      ['rpm_max', t('Highest engine speed'), 'rpm', t('Nor above it. Left blank, no limit.'), 'none'],
      ['load_min', t('Lowest load'), loadUnit, t('No cell below this load is changed. Left blank, no limit.'), 'none'],
      ['load_max', t('Highest load'), loadUnit, t('Nor above it. Left blank, no limit.'), 'none'],
      ['temp_min', t('Engine at least'), '°C', t('Nothing is learnt while the engine is colder.')],
      ['total_max', t('Most a cell moves in all'), '%', t('From what it held when the run began.')],
    ] },
    { title: t('What counts as a reading'), rows: [
      ['lambda_min', t('Lambda at least'), 'λ', t('A reading under this is not believed (a sensor warming up reads 0).')],
      ['lambda_max', t('Lambda at most'), 'λ', t('Nor one over this.')],
      ['tps_rate_max', t('Throttle steady below'), '%/s', t('Faster than this the throttle is moving, and nothing is learnt.')],
      ['settle_s', t('Settle for'), 's', t('Wait so long after the throttle moved, a fuel cut or a start.')],
      ['target', t('Lambda target'), 'λ', t('The ECU’s own target (its closed loop target table where the live one reads 0), or a fixed lambda.'), 'ecu'],
      ['dead_time', t('Injector dead time'), 'ms', t('No fuel flows during it: only the time above it is scaled. The ECU’s is its own setting for the dead time of the primary injectors.'), 'ecu'],
    ] },
    { title: t('Under boost'), note: s.table && s.table.load === 'tps' ? t('This table is by TPS: these apply to a table by MAP only.') : '', rows: [
      ['boost_above', t('Boost begins at'), 'bar', t('Above this MAP a cell counts as under boost, and the two rules below hold. Left blank, never.'), 'none'],
      ['boost_rich_only', t('Only enrich, never lean'), '', t('Under boost a cell is never given less fuel: where lambda reads rich, it stays as it is.'), 'flag'],
      ['lean_guard', t('Enrich at once when clearly lean'), '', t('Under boost a clearly lean cell does not wait for all its seconds of readings: with half of them it is given the whole error at once, up to twice the largest step.'), 'flag'],
      ['lean_trip', t('Clearly lean from'), '%', t('How far over its target lambda has to read to count as clearly lean.')],
    ] },
    { title: t('Advanced: the controller and the delay'), folded: true, key: 'advanced',
      note: t('The table itself is the integral: the gain is the I of a PID. There is no P or D to set, because every correction waits until the last one has reached the sensor; damping is what keeps it from hunting.'),
      rows: [
        ['gain', t('Gain'), '×', t('The share of a cell’s mean error put into the table at a time.')],
        ['evidence_s', t('Evidence'), 's', t('Seconds of readings a cell needs before it is changed.')],
        ['deadband', t('Deadband'), '%', t('A smaller error changes nothing.')],
        ['step_max', t('Largest step'), '%', t('The most a cell moves at once.')],
        ['damping', t('Damping'), '', t('Halve a cell’s gain each time its corrections reverse.'), 'flag'],
        ['spread', t('Neighbours follow by'), '×', t('The share of a change cells nobody visited take from those measured near them. 0 leaves them alone.')],
        ['write_every_s', t('Write at most every'), 's', t('One write of the table to the ECU in this time, at most.')],
        ['delay_fixed_s', t('Sensor delay'), 's', t('The sensor and the controller, whatever the engine does.')],
        ['delay_flow_s', t('Exhaust travel'), 's', t('Added to it at 1000 rpm and 1 bar absolute; less as more gas flows.')],
        ['blur_max', t('Engine may move'), t('cells'), t('How far, while the exhaust travels, before a reading is not put on a cell.')],
      ] },
  ];
}

const shownNumber = (value) => (value == null || value === 'ecu' || typeof value !== 'number' ? '' : String(Number(value.toFixed(6))));

/** One setting on one line: its name with a mark whose tip says what it does, then the box (every box one width,
 *  with the room for a unit beside it whether it has one or not), a switch in the box's place, or a choice before it. */
function settingRow([key, label, unit, more, kind], settings, s) {
  const value = settings[key];
  let field;
  if (kind === 'flag') {
    field = `<span class="at-box"><button type="button" class="toggle${value ? ' on' : ''}" data-at-flip="${key}" aria-pressed="${Boolean(value)}" aria-label="${esc(label)}"><i></i></button></span><span class="unit"></span>`;
  } else {
    const ecu = kind === 'ecu', theirs = ecu && (value === 'ecu' || value == null);
    const hint = key === 'dead_time' && s.dead_time && s.dead_time.from === 'ecu' ? shownNumber(s.dead_time.ms) : kind === 'none' ? t('no limit') : '';
    field = `${ecu ? `<span class="seg"><button type="button" data-at-ecu="${key}" aria-pressed="${theirs}">${t('The ECU’s')}</button></span>` : ''}` +
      `<input class="num at-box" data-at="${key}" data-kind="${kind || 'num'}" inputmode="decimal" autocomplete="off" spellcheck="false" value="${esc(shownNumber(value))}" placeholder="${esc(hint)}" aria-label="${esc(label)}">` +
      `<span class="unit">${esc(unit)}</span>`;
  }
  return `<div class="at-row"><span class="at-name"><span>${esc(label)}</span><button type="button" class="info" data-tip="${esc(more)}" aria-label="${esc(more)}">i</button></span><span class="at-field">${field}</span></div>`;
}

/** The settings in the sheet: four blocks as cards in two columns. Advanced is folded at first; its room is kept
 *  whether it is folded or not, so that the sheet keeps its size. */
function openSettings() {
  const s = at.state;
  if (!s) return;
  const settings = s.settings || {};
  const card = (block) => {
    const rows = `${block.note ? `<p class="why">${esc(block.note)}</p>` : ''}${block.rows.map((row) => settingRow(row, settings, s)).join('')}`;
    return block.folded
      ? `<section class="at-block at-folds" data-open="false"><button type="button" class="at-unfold" aria-expanded="false"><span class="twist"></span>${esc(block.title)}</button><div class="at-folded">${rows}</div></section>`
      : `<section class="at-block"><h3>${esc(block.title)}</h3>${rows}</section>`;
  };
  const [where, reading, boost, advanced] = blocks(s);
  const body = `<p class="sheet-lead">${t('A change takes effect at once, also while autotune runs, and is kept by fttune on this computer.')}</p>` +
    `<div class="at-blocks"><div>${card(where)}${card(reading)}</div><div>${card(boost)}${card(advanced)}</div></div>`;
  showSheet('autotune', t('Autotune settings'), body, `<p class="at-sheet-said" id="at-sheet-said" role="status"></p><button class="primary" data-do="close" type="button">${t('Done')}</button>`);
}

/** Autotune's settings from another view: what a log says the fuel table should hold goes by the same ones
 *  (tune-panel.js). */
export async function openAutotuneSettings() {
  if (!at.state) {
    try { take(await api('/api/autotune')); } catch (error) { notify(said(error)); return; }
  }
  openSettings();
}

/** The settings as the program now has them, into the sheet: but never into the box being typed in. */
function fillSheet() {
  if (sheetKind() !== 'autotune' || !at.state) return;
  const settings = at.state.settings || {};
  for (const box of $('sheet-body').querySelectorAll('input[data-at]')) {
    if (box !== document.activeElement && !box.classList.contains('bad')) box.value = shownNumber(settings[box.dataset.at]);
  }
  for (const flip of $('sheet-body').querySelectorAll('[data-at-flip]')) {
    const on = Boolean(settings[flip.dataset.atFlip]);
    flip.classList.toggle('on', on);
    flip.setAttribute('aria-pressed', String(on));
  }
  for (const button of $('sheet-body').querySelectorAll('[data-at-ecu]')) {
    const value = settings[button.dataset.atEcu];
    button.setAttribute('aria-pressed', String(value === 'ecu' || value == null));
  }
}

function sheetSay(text) {
  const line = document.getElementById('at-sheet-said');
  if (line) line.textContent = text;
}

async function setSettings(changes, box = null) {
  try {
    take(await post('/api/autotune/settings', changes));
    if (box) box.classList.remove('bad');
    sheetSay('');
    fillSheet();
    return true;
  } catch (error) {
    if (box) box.classList.add('bad');
    if (sheetKind() === 'autotune') sheetSay(said(error)); else notify(said(error));
    return false;
  }
}

/** A number typed in a box of the settings is sent on Enter or on leaving the box, if it changed. */
function sendBox(box) {
  const key = box.dataset.at, kind = box.dataset.kind, raw = box.value.trim().replace(/−/g, '-').replace(',', '.');
  const settings = (at.state && at.state.settings) || {};
  let value;
  if (raw === '') {
    if (kind === 'none') value = null;
    else if (kind === 'ecu') value = 'ecu';
    else { box.value = shownNumber(settings[key]); box.classList.remove('bad'); return; }      // left empty: as it was
  } else {
    value = Number(raw);
    if (!Number.isFinite(value)) { box.classList.add('bad'); sheetSay(t('{text} is not a number.', { text: box.value.trim() })); return; }
  }
  if (value === settings[key] && !box.classList.contains('bad')) return;
  setSettings({ [key]: value }, box);
}

// ---- wiring --------------------------------------------------------------------------------------------------

export function wireAutotune() {
  // the gate row: eight marks in fixed places, then what autotune is doing or waiting for
  const marks = [['engine', t('Engine'), t('The engine is turning')], ['rpm', t('RPM'), t('Engine speed inside the window')],
    ['load', t('Load'), t('Load inside the window')], ['temp', t('Temp'), t('The engine is warm enough')],
    ['lambda', t('Lambda'), t('Lambda reads a number that can be believed')], ['target', t('Target'), t('There is a lambda target to aim at')],
    ['steady', t('Steady'), t('No fuel cut, the throttle still, settled since it last moved')],
    ['follows', t('Sensor follows'), t('The engine stayed near one place while the exhaust travelled to the sensor')]];
  $('at-gates').innerHTML = `<span class="at-marks">${marks.map(([key, label, tip]) =>
    `<span class="at-gate" data-gate="${key}" data-tip="${esc(tip)}"><i></i>${esc(label)}</span>`).join('')}</span>` +
    '<span class="at-said" id="at-said"></span>';
  $('at-go').addEventListener('click', startStop);
  $('at-settings').addEventListener('click', openSettings);
  $('at-apply').addEventListener('click', applyProposals);
  $('at-back').addEventListener('click', putBack);
  $('at-reset').addEventListener('click', () => act('/api/autotune/reset'));
  $('at-level').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-level-at]');
    if (button && !button.disabled) setSettings({ level: button.dataset.levelAt });
  });
  $('at-mode').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-mode-at]');
    if (button && !button.disabled) setSettings({ mode: button.dataset.modeAt });
  });
  for (const [button, tip] of [[$('at-level').children[0], t('Gain 0.3, 2 s of evidence, 2 % deadband, 3 % a step at most')],
    [$('at-level').children[1], t('Gain 0.5, 1 s of evidence, 1.5 % deadband, 6 % a step at most')],
    [$('at-level').children[2], t('Gain 0.8, 0.5 s of evidence, 1 % deadband, 10 % a step at most')],
    [$('at-mode').children[0], t('Write each correction into the ECU’s working memory as it is learnt')],
    [$('at-mode').children[1], t('Write nothing: show what it would change, and write it when Apply proposals is pressed')],
    [$('at-settings'), t('Where it acts, what counts as a reading, boost, and the controller (S)')]]) button.dataset.tip = tip;
  $('at-layers').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-layer]');
    if (button && !button.disabled) chooseLayer(button.dataset.layer);
  });
  for (const [layer, tip] of [['changed', t('How far this run moved each cell, in per cent of what it held (1)')],
    ['error', t('The mean error each cell reads now: lean warm, rich cool (2)')], ['coverage', t('Seconds of readings each cell has (3)')],
    ['table', t('The values themselves, coloured as the Tables view colours them (4)')]]) {
    $('at-layers').querySelector(`[data-layer="${layer}"]`).dataset.tip = tip;
  }

  // the cell under the pointer: in the line under the map, and beside the pointer
  const canvas = $('at-map');
  canvas.addEventListener('mousemove', (event) => {
    const L = at.layout, g = grid();
    if (!L || !g) return;
    const box = canvas.getBoundingClientRect(), r = Math.floor((event.clientY - box.top - L.y0) / L.ch), c = Math.floor((event.clientX - box.left - L.x0) / L.cw);
    const cell = r >= 0 && r < L.R && c >= 0 && c < L.C ? [r, c] : null;
    const tip = $('tooltip');
    if (!cell) { at.hover = null; tip.hidden = true; readout(); paintAutotune(); return; }
    if (!at.hover || at.hover[0] !== r || at.hover[1] !== c) { at.hover = cell; readout(); paintAutotune(); }
    const words = cellWords(g, r, c, true);
    tip.innerHTML = `<span class="where">${esc(words.where)}</span><br>${words.parts.join('<br>')}`;
    tip.hidden = false;
    const size = tip.getBoundingClientRect();
    tip.style.left = `${Math.max(8, Math.min(window.innerWidth - size.width - 8, event.clientX + 14))}px`;
    tip.style.top = `${Math.max(8, event.clientY - size.height - 12)}px`;
  });
  canvas.addEventListener('mouseleave', () => { at.hover = null; $('tooltip').hidden = true; readout(); paintAutotune(); });

  // the settings in the sheet: a number on Enter or on leaving its box, a switch at once
  const sheet = $('sheet');
  sheet.addEventListener('keydown', (event) => {
    const box = event.target.closest && event.target.closest('input[data-at]');
    if (!box || sheetKind() !== 'autotune') return;
    if (event.key === 'Enter') { event.preventDefault(); sendBox(box); }
    else if (event.key === 'Escape') { box.value = shownNumber(((at.state && at.state.settings) || {})[box.dataset.at]); box.classList.remove('bad'); }
  });
  sheet.addEventListener('focusout', (event) => {
    const box = event.target.closest && event.target.closest('input[data-at]');
    if (box && sheetKind() === 'autotune') sendBox(box);
  });
  sheet.addEventListener('click', (event) => {
    if (sheetKind() !== 'autotune') return;
    const fold = event.target.closest('.at-unfold');
    if (fold) {
      const block = fold.closest('.at-folds'), open = block.dataset.open !== 'true';
      block.dataset.open = String(open);
      fold.setAttribute('aria-expanded', String(open));
      return;
    }
    const flip = event.target.closest('button[data-at-flip]');
    if (flip) { setSettings({ [flip.dataset.atFlip]: !flip.classList.contains('on') }); return; }
    const ecu = event.target.closest('button[data-at-ecu]');
    if (ecu) {
      const box = sheet.querySelector(`input[data-at="${ecu.dataset.atEcu}"]`);
      if (box) { box.value = ''; box.classList.remove('bad'); }
      setSettings({ [ecu.dataset.atEcu]: 'ecu' });
    }
  });

  // the keys, each shown on its button; not while typing, nor while the sheet, the search or the menu is open
  document.addEventListener('keydown', (event) => {
    if (app.view !== 'autotune' || event.metaKey || event.ctrlKey || event.altKey) return;
    if (!$('sheet').hidden || !$('spot').hidden || !$('send').hidden || !$('menu-list').hidden) return;
    const where = event.target instanceof Element ? event.target : null;
    if (where && where.closest('input, select, textarea, [contenteditable]')) return;
    const focused = document.activeElement instanceof HTMLButtonElement ? document.activeElement : null;
    if (event.key === 'Enter' && focused) return;          // Enter on a button presses that button
    const does = { ' ': startStop, 1: () => chooseLayer('changed'), 2: () => chooseLayer('error'), 3: () => chooseLayer('coverage'),
      4: () => chooseLayer('table'), s: openSettings, S: openSettings, Enter: applyProposals }[event.key];
    if (!does) return;
    event.preventDefault();
    if (focused) focused.blur();                            // so that letting go of Space does not press it as well
    if (!event.repeat) does();
  });
  window.addEventListener('resize', () => { if (at.on) { at.baseKey = ''; renderLog(at.state, grid()); paintAutotune(); } });
}
